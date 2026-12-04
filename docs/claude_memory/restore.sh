#!/usr/bin/env bash
# Copy this memory snapshot into Claude Code's auto-memory folder for this clone of the repository.
# Claude Code keeps per-project memory in ~/.claude/projects/<slug>/memory/, where <slug> is the project's absolute
# path with every character other than a letter or digit replaced by "-". Existing files are never overwritten.
#
# Usage, from anywhere:  bash docs/claude_memory/restore.sh
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(cd "$src/../.." && pwd -P)"
slug="$(printf '%s' "$root" | sed 's/[^A-Za-z0-9]/-/g')"
dest="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects/$slug/memory"

if [ ! -d "$(dirname "$dest")" ]; then
  echo "note: $(dirname "$dest") does not exist yet. Start 'claude' once in $root, then check that the folder name"
  echo "      under ~/.claude/projects/ matches '$slug'. Creating it now."
fi
mkdir -p "$dest"

copied=0; kept=0
for f in "$src"/*.md; do
  name="$(basename "$f")"
  [ "$name" = "README.md" ] && continue
  if [ -e "$dest/$name" ]; then
    kept=$((kept + 1)); echo "kept (exists): $name"
  else
    cp "$f" "$dest/$name"; copied=$((copied + 1))
  fi
done
echo "memory folder: $dest"
echo "copied $copied file(s), kept $kept existing file(s)"
