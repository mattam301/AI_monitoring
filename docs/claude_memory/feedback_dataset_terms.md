---
name: dataset-terms-play-safe
description: Honour a dataset card's usage requests (e.g. evaluation only) strictly, even when the licence allows more; read them before designing experiments
metadata:
  type: feedback
---

Honour a dataset's stated usage requests strictly, even when its licence would allow more: DecomposedHarm is CC BY 4.0, but its card asks that it be used for evaluation only. Take the conservative reading rather than betting on what the authors probably meant.

**Why:** On 2026-12-13, after the DecomposedHarm setup was built, the user learned that its card asks not to train on it. They said "we couldn't just be stubborn using that no matter what" and chose "let's play safe" over asking the authors ("they probably not gonna agree").

**How to apply:** Before building experiments on a new dataset, read its card and access form for terms beyond the licence, and raise them with the user first, not at the end. Mark evaluation-only data (`meta["eval_only"]` in the D1 loader) so no monitor can train on it. See [[monitor-faithfulness-project]].
