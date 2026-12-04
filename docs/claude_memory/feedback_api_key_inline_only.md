---
name: api-key-inline-only
description: "API key must exist only for the one paid command (inline env var); never stored in files, rc files, .env or configs"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 9db3a4ef-f55d-4a1c-9487-4682d4e03208
  modified: 2026-11-22T04:41:41.588Z
---

The user supplies the API key to the shell only at the moment a paid command runs. Never write it to a file, `.env`, config, rc file or memory, and never run a paid (`--yes`) call myself.

**Why:** the user switched to a university API account (2026-11) and wants the key to exist only for the one command. Stated 2026-11-22.

**How to apply:** document paid runs as an inline pattern (`read -rs` prompt, then `ANTHROPIC_API_KEY=$K ... --yes; unset K`). The code reads only `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` from the process environment. See [[project-compute]] for where experiments run.
