#!/usr/bin/env python3
"""
skill-router — UserPromptSubmit hook.

Scans installed skills, scores each against the user's prompt, and when 2+
plausibly match, injects a candidate list into Claude's context with a
recommendation. Claude is instructed to surface the choices to the user before
invoking. Stays silent when 0 or 1 skill matches (no friction in the common case).

Tuning knobs are at the top of the file. Set SKILL_ROUTER_DEBUG=1 to log to
~/.claude/skill-router.log.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

TOP_N = 4               # max candidates to surface
MIN_SCORE = 2           # min weighted score to qualify (name match counts 3x)
MIN_CANDIDATES = 2      # only fire if at least this many qualify
MIN_PROMPT_TOKENS = 3   # skip trivial / tiny prompts

# Generic words that match too many skills to be useful signal.
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "could",
    "did", "do", "does", "for", "from", "get", "got", "had", "has", "have",
    "how", "i", "if", "in", "into", "is", "it", "its", "just", "like", "me",
    "my", "need", "not", "of", "on", "or", "our", "out", "over", "please",
    "said", "so", "some", "than", "that", "the", "their", "them", "then",
    "there", "these", "they", "this", "those", "to", "too", "up", "us",
    "use", "using", "want", "was", "we", "were", "what", "when", "where",
    "which", "who", "why", "will", "with", "would", "you", "your",
    # Common imperatives — match too broadly to be useful.
    "add", "ask", "build", "check", "create", "every", "fix", "help",
    "implement", "let", "look", "make", "new", "run", "show", "tell",
    "try", "update", "write", "change", "improve", "review", "set",
    "start", "stop", "tool", "tools", "task", "tasks", "user", "users",
    "code", "codebase", "file", "files", "skill", "skills", "thing",
    "things", "stuff", "etc", "again", "first", "next", "last",
}

HOME = Path.home()
USER_SKILLS = HOME / ".claude" / "skills"
PLUGIN_CACHE = HOME / ".claude" / "plugins" / "cache"
SETTINGS_JSON = HOME / ".claude" / "settings.json"
DEBUG = os.environ.get("SKILL_ROUTER_DEBUG") == "1"
LOG_PATH = HOME / ".claude" / "skill-router.log"


def load_disabled_plugins() -> set[str]:
    """Return set of disabled plugin names (e.g. {'frontend-design'}).
    Reads enabledPlugins from settings.json. Anything explicitly false is
    excluded; anything missing or true is included."""
    disabled: set[str] = set()
    try:
        data = json.loads(SETTINGS_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return disabled
    for key, enabled in (data.get("enabledPlugins") or {}).items():
        # Keys are formatted "<plugin>@<marketplace>"
        if enabled is False:
            disabled.add(key.split("@", 1)[0])
    return disabled


def log(msg: str) -> None:
    if not DEBUG:
        return
    try:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def tokenize(text: str) -> set[str]:
    """Lowercase, split on non-alphanumeric, drop stopwords and short tokens.
    Min length 4 so we can do clean ≥4-char prefix matching downstream."""
    text = text.lower()
    raw = re.findall(r"[a-z][a-z0-9_]{3,}", text)
    return {t for t in raw if t not in STOPWORDS}


def tokens_match(a: str, b: str) -> bool:
    """Two tokens match if either is a prefix of the other.
    Both are already ≥4 chars (tokenize enforces). This folds chart/charts,
    debug/debugging, plan/planning into a single match without a buggy stemmer."""
    return a.startswith(b) or b.startswith(a)


def fuzzy_overlap(prompt: set[str], target: set[str]) -> list[str]:
    matched = []
    for p in prompt:
        for t in target:
            if tokens_match(p, t):
                matched.append(p)
                break
    return matched


def parse_skill(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    m = re.match(r"---\s*\n(.*?)\n---", text, re.DOTALL)
    if not m:
        return None
    fm = m.group(1)
    name_m = re.search(r"^name:\s*(.+?)\s*$", fm, re.MULTILINE)
    if not name_m:
        return None
    name = name_m.group(1).strip().strip('"').strip("'")
    desc_m = re.search(
        r"^description:\s*(.+?)(?=\n[a-zA-Z_-]+:\s|\Z)",
        fm,
        re.DOTALL | re.MULTILINE,
    )
    desc = ""
    if desc_m:
        desc = desc_m.group(1).strip().strip('"').strip("'")
        desc = re.sub(r"\s+", " ", desc)
    return {"name": name, "description": desc[:600], "path": str(path)}


def find_skills() -> list[dict]:
    """Enumerate skills from user dir and active plugin cache.
    Filter out skills from disabled plugins. Dedupe by name."""
    skills: list[dict] = []
    seen: set[str] = set()
    disabled = load_disabled_plugins()

    if USER_SKILLS.exists():
        for skill_md in USER_SKILLS.glob("*/SKILL.md"):
            s = parse_skill(skill_md)
            if s and s["name"] not in seen:
                seen.add(s["name"])
                skills.append(s)

    if PLUGIN_CACHE.exists():
        # Pattern: cache/<marketplace>/<plugin>/<version>/skills/<skill>/SKILL.md
        for skill_md in PLUGIN_CACHE.glob("*/*/*/skills/*/SKILL.md"):
            try:
                parts = skill_md.relative_to(PLUGIN_CACHE).parts
                plugin = parts[1] if len(parts) >= 2 else ""
            except ValueError:
                plugin = ""
            if plugin and plugin in disabled:
                continue
            s = parse_skill(skill_md)
            if s and s["name"] not in seen:
                seen.add(s["name"])
                s["plugin"] = plugin
                skills.append(s)

    return skills


def score_skill(prompt_tokens: set[str], skill: dict) -> tuple[int, list[str]]:
    name_tokens = tokenize(skill["name"].replace("-", " ").replace("_", " "))
    desc_tokens = tokenize(skill["description"])
    name_matches = fuzzy_overlap(prompt_tokens, name_tokens)
    desc_matches = fuzzy_overlap(prompt_tokens, desc_tokens)
    s = 3 * len(name_matches) + len(desc_matches)
    matched = sorted(set(name_matches) | set(desc_matches))
    return s, matched


def display_name(skill: dict) -> str:
    plugin = skill.get("plugin", "")
    if plugin and plugin not in skill["name"]:
        return f"{plugin}:{skill['name']}"
    return skill["name"]


def main() -> int:
    raw = sys.stdin.read()
    if not raw.strip():
        return 0
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return 0
    prompt = (payload.get("prompt") or "").strip()
    if not prompt:
        return 0

    # Don't interfere when the user is explicitly invoking a slash command.
    if prompt.startswith("/"):
        return 0

    prompt_tokens = tokenize(prompt)
    if len(prompt_tokens) < MIN_PROMPT_TOKENS:
        log(f"skip: only {len(prompt_tokens)} content tokens")
        return 0

    skills = find_skills()
    if not skills:
        log("skip: no skills found")
        return 0

    scored = []
    for s in skills:
        sc, matched = score_skill(prompt_tokens, s)
        if sc >= MIN_SCORE:
            scored.append((sc, matched, s))

    log(f"prompt tokens: {sorted(prompt_tokens)[:10]}; {len(scored)}/{len(skills)} qualified")

    if len(scored) < MIN_CANDIDATES:
        return 0

    scored.sort(key=lambda x: -x[0])
    top = scored[:TOP_N]

    lines = [
        "Multiple skills appear to match this prompt. Before invoking any, briefly surface these candidates to the user and let them pick. If one is clearly correct and the rest are noise, say so and proceed without asking.",
        "",
    ]
    for i, (sc, matched, s) in enumerate(top, 1):
        first_sentence = s["description"].split(". ")[0].rstrip(". ")
        if len(first_sentence) > 160:
            first_sentence = first_sentence[:157] + "..."
        lines.append(
            f"{i}. **{display_name(s)}** (score {sc}; matched: {', '.join(matched[:5])}) — {first_sentence}"
        )
    lines.append("")
    lines.append(
        f"Recommendation: **{display_name(top[0][2])}** (highest match). Confirm with the user before invoking."
    )

    output = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "<skill-router>\n" + "\n".join(lines) + "\n</skill-router>",
        }
    }
    print(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
