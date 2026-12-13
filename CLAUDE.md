# CLAUDE.md

Project guidance for all coding agents is in [AGENTS.md](AGENTS.md):

@AGENTS.md

## Claude Code setup

- `/regen-contracts` (`.claude/skills/`): the checklist for changing a service contract.
- `/benchmark`: running the performance comparison and citing its CI result in a PR.
- Hooks (`.claude/settings.json`, scripts in `.claude/hooks/`):
  - block edits to generated, secret and lock files
  - format each edited file
  - run `./lint.sh` before finishing when code changed
- Claude Code asks before running `./test.sh`, `./bench.sh`, `./deploy.sh`, `git push` and `docker compose down`.

## Pull requests

Every PR an agent opens needs an **Evidence** section in its description that shows the change
works, not only that it passes lint. Include what you actually ran and its real output (a log,
the command and its result), and list what you could not verify. Don't claim a result you didn't
see. Unit tests alone aren't enough for a change that touches Docker, Caddy, the database or
another service: run it against the real thing, in a throwaway stack, never the dev stack or
production.
