# skill-router for Claude Code

Adds a `UserPromptSubmit` hook that surfaces ambiguous skill matches before Claude Code auto-routes. See the [top-level README](../README.md) for the design rationale.

## Install

```bash
# 1. Drop the script in your Claude Code hooks directory and make it executable.
mkdir -p ~/.claude/hooks
cp skill-router.py ~/.claude/hooks/skill-router.py
chmod +x ~/.claude/hooks/skill-router.py

# 2. Wire it into ~/.claude/settings.json under hooks.UserPromptSubmit.
```

Add this entry to `hooks.UserPromptSubmit` in `~/.claude/settings.json`:

```json
{
  "type": "command",
  "command": "python3 \"$HOME/.claude/hooks/skill-router.py\"",
  "timeout": 5
}
```

Full example (merge with any existing `UserPromptSubmit` hooks rather than replacing):

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"$HOME/.claude/hooks/skill-router.py\"",
            "timeout": 5
          }
        ]
      }
    ]
  }
}
```

If the hook doesn't fire on your next prompt, open `/hooks` once (this nudges Claude Code's settings watcher) or restart the session.

## What you'll see

When two or more installed skills plausibly match your prompt, Claude Code receives a `<skill-router>` block in its context listing the candidates. Claude is instructed to surface them and ask you to pick before invoking. When the match is unambiguous (one skill or none), the router stays silent.

## Skill discovery

The Claude Code version reads:

- `~/.claude/skills/<skill-name>/SKILL.md` (user skills)
- `~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/skills/<skill-name>/SKILL.md` (active plugin skills)

Skills from disabled plugins (per `enabledPlugins` in `settings.json`) are excluded.

## Debugging

Set `SKILL_ROUTER_DEBUG=1` and the hook logs scoring decisions to `~/.claude/skill-router.log`. To set this for the hook specifically, prefix the command in `settings.json`:

```json
{
  "type": "command",
  "command": "SKILL_ROUTER_DEBUG=1 python3 \"$HOME/.claude/hooks/skill-router.py\"",
  "timeout": 5
}
```

You can also pipe a synthesized prompt to the hook directly to test scoring:

```bash
echo '{"prompt":"plan and design a new admin panel"}' \
  | python3 ~/.claude/hooks/skill-router.py | jq .
```

## Uninstall

Remove the entry from `~/.claude/settings.json` and delete `~/.claude/hooks/skill-router.py`.
