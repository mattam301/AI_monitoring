---
name: feedback-docs-easy-to-follow
description: "Documents others read must be easy to follow and comprehensive; plain language, descriptive names over codes, takeaway first, figures"
metadata:
  node_type: memory
  type: feedback
  originSessionId: ccede91d-264e-41c9-ab91-405b93b6079f
  modified: 2026-12-07T00:10:48.666Z
---

On 2026-12-07 the user found the E5–E8 write-up hard to follow: "writing style and presentation are hard to follow, it
should be easier to follow and more comprehensive". It was dense, used internal codes (P0, P2, S1, W2, Δ) as names,
packed several numbers into each sentence, was ordered by experiment number, and had no pictures or overview.

**Why:** readers (supervisors, researchers) do not share the session's vocabulary; a draft written like a decision log
loses them.

**How to apply** (every document a person reads: write-ups, reports, and also the decision log and EXPERIMENTS.md — the user had both rewritten this way on 2026-12-07):
- Lead each section with its takeaway in plain words, then the evidence.
- Name things descriptively ("the monitor with strips"); give internal codes only in parentheses or tables.
- Define every term once, and add a glossary.
- One idea per paragraph; put numbers in tables, not stacked in sentences.
- Organise by the reader's questions, not by run order; open with a one-page summary.
- Include an example figure of the phenomenon, an overview of the methods compared, and summary tables.
- Be comprehensive: context, design rationale, metrics explained, limitations, next steps.
- Keep only current and finished work in docs and code: remove paused or parked experiments rather than marking them (user, 2026-12-14: "remove every traces of parked and paused experiments"); git keeps the history. Never edit a frozen file (hash in a decision log) to do it.
- When rewriting registered text, snapshot the old wording byte for byte first (with checksums), keep prompts verbatim, and check mechanically that no number was dropped.

Related: [[feedback-academic-slides]], [[project-phase-brainstorm]]
