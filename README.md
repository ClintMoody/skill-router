# skill-router

A small hook/plugin for AI coding agents that **surfaces ambiguous skill matches before the agent acts**, instead of silently auto-routing.

Versions:
- [`claude-code/`](claude-code/) — `UserPromptSubmit` hook for Claude Code
- [`hermes/`](hermes/) — `pre_llm_call` plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent)

## Why

Modern coding agents auto-route to skills based on description matching. That's fine when one skill clearly applies — but when two or three plausibly do (e.g., a UI task that could go to `frontend-design`, `ui-ux-pro-max`, *or* a meta-orchestration skill), the agent picks one silently and you only find out which after it commits to an approach.

skill-router watches every prompt, scores each installed skill, and **only fires when ≥2 skills plausibly match**. When it fires, it injects a short candidate list into the agent's context so the agent can ask you to pick before invoking.

When one skill is the obvious fit, or none match strongly, the router stays silent. No friction tax on routine prompts.

## How it works

1. Reads `SKILL.md` frontmatter (`name`, `description`) from the agent's skills directories.
2. Tokenizes the prompt and each skill's name/description, drops a curated stopword list.
3. Scores skills via prefix-fuzzy overlap (folds plurals, `-ing`, `-ed` without a stemmer). Name matches count 3×, description matches count 1×.
4. If ≥2 skills score ≥`MIN_SCORE`, surfaces the top `TOP_N` with a recommendation. Otherwise silent.

The whole thing is ~250 lines of standard-library Python with no dependencies. Per-prompt overhead is roughly 30–50 ms on a few dozen skills.

## Tuning

Both versions expose the same knobs at the top of the script:

| Knob | Default | What it controls |
| --- | --- | --- |
| `TOP_N` | 4 | Max candidates to surface |
| `MIN_SCORE` | 2 | Min weighted score for a skill to qualify |
| `MIN_CANDIDATES` | 2 | Hook stays silent unless this many qualify |
| `MIN_PROMPT_TOKENS` | 3 | Skip very short prompts |
| `STOPWORDS` | curated set | Words too generic to be useful signal |

If you find the router too chatty, raise `MIN_SCORE` or trim `STOPWORDS`. If it stays silent when you wanted help, lower `MIN_SCORE`.

## Comparison

| | Claude Code | Hermes Agent |
| --- | --- | --- |
| Mechanism | Shell hook (JSON over stdin/stdout) | In-process Python plugin (`pre_llm_call`) |
| Fires on | `UserPromptSubmit` | `pre_llm_call` (once per turn) |
| Skill source | `~/.claude/skills/` + `~/.claude/plugins/cache/*/*/*/skills/` | `~/.hermes/skills/` + `~/.agents/skills/` (recursive) |
| Disabled-plugin filtering | Reads `enabledPlugins` from `settings.json` | Hermes manages plugin enablement directly |
| Install | `chmod +x` + edit `settings.json` | Drop file in `~/.hermes/plugins/` |

See [`claude-code/README.md`](claude-code/README.md) and [`hermes/README.md`](hermes/README.md) for install steps.

## Known limitations

- **Built-in skills are invisible.** Skills baked into the agent binary (e.g., Claude Code's `loop`, `schedule`, `claude-api`, `update-config`) don't have on-disk `SKILL.md` files, so the router can't see them. A future version could ship a small registry of built-in names and descriptions to close this gap.
- **No semantic understanding.** Matching is keyword-based. A prompt that's semantically about authentication but never uses the word "auth" won't match an `auth` skill. For the friction-budget the router targets, this is the right trade-off; an LLM-powered router would be slower and more expensive per turn.
- **Slash commands not surfaced.** Commands (`/foo`) are intentionally excluded — the user is being explicit.

## License

MIT — see [`LICENSE`](LICENSE).
