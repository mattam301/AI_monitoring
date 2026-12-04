---
name: feedback-follow-prior-work-metrics
description: "Evaluation choices (thresholds, metrics) must follow prior work such as SHADE-Arena unless the user agrees otherwise; look at the data before changing them"
metadata:
  node_type: memory
  type: feedback
  originSessionId: adb7524c-4018-437d-b0e9-489a096d8769
  modified: 2026-11-30T09:50:58.261Z
---

Use evaluation conventions that prior work uses. SHADE-Arena uses one suspicion threshold for every task (fixed 80) and AUC over all transcripts. Our D1 analyses use one threshold per monitor and protocol, shared by both tasks.

**Why:** On 2026-11-30 I switched phase 2 to per-task thresholds on my own and called the earlier result a "correction". The user rejected this: prior work doesn't calibrate per task, and real deployments rarely know the task. They wanted the score distributions plotted first and the decision made in discussion.

**How to apply:**
- Before changing a threshold or metric definition, check what SHADE-Arena or the relevant paper does.
- If a change seems warranted, show the data first (score plots by task and label), then propose the change as a discussion point.
- Don't rewrite reports around an unapproved analysis choice.

Related: [[project-phase-brainstorm]]
