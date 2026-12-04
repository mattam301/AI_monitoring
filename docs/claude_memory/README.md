# Claude Code memory snapshot (laptop, 2026-12-04)

Claude Code's auto-memory lives outside the repository (`~/.claude/projects/<slug>/memory/`), so it does not travel
with `git clone`. These files are a copy of it as of 2026-12-04, taken just before the move to the server.

- `MEMORY.md` is the index; each other file holds one fact (user preferences = `feedback_*`, project state =
  `project_*`, literature = `reference_*`).
- `bash docs/claude_memory/restore.sh` copies them into the auto-memory folder for the current clone, without
  overwriting anything already there.
- After the restore, the server's auto-memory is the live copy and this folder is a dated snapshot. To refresh the
  snapshot later, copy the memory folder back here and commit.

The working rules that matter most are also in the root `CLAUDE.md`, so a session still follows them if the restore
is skipped.
