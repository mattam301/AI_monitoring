---
name: compute-resources
description: "Laptop is for development only; experiments (open-weight models, GPU runs) go to the group's V100/A100/B200 servers"
metadata:
  node_type: memory
  type: project
  originSessionId: cde47f9f-ee89-4c0f-8210-8910586ba4d3
  modified: 2026-12-04T00:50:42.219Z
---

"Small and open-weight models" does not mean laptop-runnable. Open-weight work can run on the group's servers (V100, A100 up to B200), so 70B dense models, large mixture-of-experts models, LoRA fine-tuning and RL on 7–32B models are in scope. The laptop (Apple M1 Pro, 16 GB, LM Studio) is only for quick tests up to about 8B.

**Why:** The user corrected this on 2026-11-15, after the brainstorm had limited open-model work to about 8B locally.

On 2026-11-19 the user added: this environment (the laptop where Claude Code runs) is for development only; experiments run on the group's servers, whose GPUs are mostly A100 and B200. Whether jobs go through a scheduler is not yet known.

On 2026-12-04 the user committed the project to their own private repository (fresh history, branch `main`) to move it to a remote server by `git clone` and continue there with Claude Code. Data, results and venvs are not in git; `HANDOFF.md` at the repo root says how they move. A Claude Code session on the server is therefore in the experiment environment, not on the laptop. Default until the user says otherwise: ask before launching GPU jobs or long runs there (shared machines, scheduler unknown); paid `--yes` calls stay the user's.

**How to apply:** On the laptop, run only tests, smoke runs and small dev checks; prepare configs and runbooks for experiments, never launch experiment-scale runs locally. Design experiment code for multi-GPU A100/B200 nodes (sharding, one process per GPU) and keep numerics comparable with the laptop (e.g. TF32 off by default). Judge open-model feasibility against server hardware. Remember V100s lack native bf16 and FlashAttention-2. Training on SHADE-Arena data is a separate, unresolved question (its canary forbids training use; see monitor_faithfulness/docs/decisions/DECISIONS_D3.md). Related: [[monitor-faithfulness-project]].
