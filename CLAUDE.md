# CLAUDE.md

@AGENTS.md

## Claude Code specifics

- **Memory is per machine and per person.** Claude Code's auto memory stays on the machine that wrote it. Facts the team needs go in the notebook, not in memory.
- **Plan files are not shared.** Plans saved under `.claude/plans/` or `~/.claude/plans/` stay on one machine; Robi's repo cites several that nobody else can open. If a plan matters beyond the session, save it in the notebook, as a log entry or under `workstreams/<name>/`.
- **Start sessions from this repo's root**, so that this file and `AGENTS.md` load.
