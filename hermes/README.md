# skill-router for Hermes Agent

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that surfaces ambiguous skill matches before each LLM call. See the [top-level README](../README.md) for the design rationale.

## Install

```bash
mkdir -p ~/.hermes/plugins
cp skill_router.py ~/.hermes/plugins/skill_router.py
```

That's it — Hermes auto-discovers Python files in `~/.hermes/plugins/` on startup. Restart Hermes (or run `/reload`) and the plugin's `pre_llm_call` hook will fire once per turn.

## What you'll see

When two or more installed skills plausibly match your message, Hermes receives a `[skill-router]` block prepended to the user message listing the candidates. Hermes is instructed to surface them and ask you to pick before invoking. When the match is unambiguous, the router stays silent.

## Skill discovery

The Hermes version reads `SKILL.md` files recursively under:

- `~/.hermes/skills/` (local, read-write — primary)
- `~/.agents/skills/` (external, read-only — shared)

Local skills shadow external ones with the same name (first-seen wins).

This matches Hermes' own [skill loading layout](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills) and walks the tree recursively, so category-nested skills (`~/.hermes/skills/devops/deploy-k8s/SKILL.md`) are picked up correctly.

## Hook integration

The plugin uses Hermes' `pre_llm_call` hook, which fires once per turn before the tool-calling loop. The router returns `{"context": "..."}` to prepend its candidate list to the user message, or `None` to stay silent. If multiple plugins return context for the same turn, Hermes joins them with double newlines automatically — no conflicts.

Reference: [Hermes hooks documentation](https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks).

## Debugging

Set `HERMES_SKILL_ROUTER_DEBUG=1` in your Hermes environment and the plugin will log scoring decisions to `~/.hermes/skill-router.log`.

## Uninstall

```bash
rm ~/.hermes/plugins/skill_router.py
```
