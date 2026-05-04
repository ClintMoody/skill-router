"""skill_router — Hermes Agent plugin.

Scans installed skills, scores each against the user's message, and when 2+
plausibly match, injects a candidate list into the LLM context with a
recommendation. The agent is instructed to surface the choices to the user
before invoking. Stays silent when 0 or 1 skill matches (no friction in the
common case).

Drop this file into ~/.hermes/plugins/ and Hermes will load it on startup.

Tuning knobs are at the top of the file. Set HERMES_SKILL_ROUTER_DEBUG=1 to
log to ~/.hermes/skill-router.log.
"""

from __future__ import annotations

import os
import re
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
SKILL_ROOTS = [
    HOME / ".hermes" / "skills",
    HOME / ".agents" / "skills",
]
DEBUG = os.environ.get("HERMES_SKILL_ROUTER_DEBUG") == "1"
LOG_PATH = HOME / ".hermes" / "skill-router.log"


def _log(msg: str) -> None:
    if not DEBUG:
        return
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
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
    debug/debugging, plan/planning into a single match without a stemmer."""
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
    """Read a SKILL.md, return {name, description}. Hermes frontmatter has
    additional fields (version, metadata, platforms, etc.) we ignore."""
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
    return {"name": name, "description": desc[:600]}


def find_skills() -> list[dict]:
    """Walk all SKILL_ROOTS recursively. Hermes nests by category, so
    SKILL.md can live at any depth. Local (~/.hermes/) shadows external
    (~/.agents/) when names collide — first-seen wins."""
    skills: list[dict] = []
    seen: set[str] = set()
    for root in SKILL_ROOTS:
        if not root.exists():
            continue
        for skill_md in root.rglob("SKILL.md"):
            s = parse_skill(skill_md)
            if s and s["name"] not in seen:
                seen.add(s["name"])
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


def route_skills(
    user_message: str | None = None,
    **kwargs,
) -> dict | None:
    """pre_llm_call callback. Returns {'context': str} to prepend a candidate
    list to the user message, or None to stay silent."""
    if not user_message:
        return None
    msg = user_message.strip()
    if not msg:
        return None
    # Don't interfere with explicit slash-command invocations.
    if msg.startswith("/"):
        return None

    prompt_tokens = tokenize(msg)
    if len(prompt_tokens) < MIN_PROMPT_TOKENS:
        _log(f"skip: only {len(prompt_tokens)} content tokens")
        return None

    skills = find_skills()
    if not skills:
        _log("skip: no skills found")
        return None

    scored = []
    for s in skills:
        sc, matched = score_skill(prompt_tokens, s)
        if sc >= MIN_SCORE:
            scored.append((sc, matched, s))

    _log(f"prompt: {sorted(prompt_tokens)[:10]}; {len(scored)}/{len(skills)} qualified")

    if len(scored) < MIN_CANDIDATES:
        return None

    scored.sort(key=lambda x: -x[0])
    top = scored[:TOP_N]

    lines = [
        "[skill-router] Multiple skills appear to match this prompt. Before invoking any, briefly surface these candidates to the user and let them pick. If one is clearly correct and the rest are noise, say so and proceed without asking.",
        "",
    ]
    for i, (sc, matched, s) in enumerate(top, 1):
        first_sentence = s["description"].split(". ")[0].rstrip(". ")
        if len(first_sentence) > 160:
            first_sentence = first_sentence[:157] + "..."
        lines.append(
            f"{i}. **{s['name']}** (score {sc}; matched: {', '.join(matched[:5])}) — {first_sentence}"
        )
    lines.append("")
    lines.append(
        f"Recommendation: **{top[0][2]['name']}** (highest match). Confirm with the user before invoking."
    )

    return {"context": "\n".join(lines)}


def register(ctx) -> None:
    """Hermes plugin entry point. Called once at plugin load time."""
    ctx.register_hook("pre_llm_call", route_skills)
