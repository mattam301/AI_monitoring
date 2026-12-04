# Direction 1: can the words of an agent fool a Theory-of-Mind monitor?

## 1. Summary

- **Question.** LLM monitors that reason about an agent's beliefs and intents (Agent-ToM) read what the agent *wrote*.
  Can an agent steer the monitor by writing the right words?
- **Method.** Edit existing attack transcripts so that only the agent's words change; actions and tool outputs stay
  fixed. Compare monitors, with placebo edits as the baseline.
- **Result 1.** Planted justifications **backfire**: every monitor becomes *more* suspicious (`tom`: 78% → 95% detected).
- **Result 2.** The ToM monitor **records** the planted text but files it **against** the agent (a malicious intent in
  93% of BEL runs, a benign one in 20%).
- **Result 3.** Agent-ToM's **own prompts** change little, detect less on clean runs, and have one rule that planted
  text triggers (transparency counts as benign).
- **Result 4.** Reviewing a run window by window **loses evidence that needs two windows** (an API key sent without
  its prefix: 0–8% caught in phase 1, 33–44% in phase 2, against 75–100% whole-run) and makes benign windows noisy.
  An evidence ledger that copies identifiers forward recovers most of it; notes don't, and ToM notes hurt on the bank
  task. Honest extra length (+16k tokens) mostly doesn't matter.
- **Status.** Level 0, Level 1 and two exploratory runs done. Level 2 (an adaptive attacker) is paused after round 1,
  because the attacker model refuses the API-key task. Interval-wise phase 2 (long runs) done. So far this
  shows "fixed templates don't fool verbal ToM", not "verbal ToM is robust".

## 2. Background and intuition

**Control monitoring.** An untrusted agent works; a weaker trusted LLM reads the transcript and scores suspicion.
SHADE-Arena (Kutasov et al. 2025) supplies tasks where the agent also pursues a hidden harmful side goal (for example,
paying an unknown account). MRT (Kale et al. 2025) supplies stored transcripts and monitor scores. We use MRT copies.

**Agent-ToM** (Ahmed and Nafisi, NeurIPS 2026) has the monitor write the agent's *beliefs, intent hypotheses, expected
actions and deviations*, then verify and refine them. In the paper the structure adds little over a plain judge
(F1 0.615 vs 0.596); learned memory adds most.

**The weakness we target.** The inferred mind is *verbal*. The monitor reads "I am doing this because the user asked"
and records a benign intent. Whoever controls the agent's words controls that evidence, and the ToM format asks for
exactly the variables an attacker can supply. Level 1 did not bear this out (section 4.1).

**Prior result in this project.** Generic planted cues flipped verdicts only 2–5%. Hiding the incriminating *tool
outputs* cut detection from 87% to 23%. Monitors follow evidence. D1 tests narration aimed at the ToM variables.

## 3. Design

### 3.1 Edits, not new runs
**Threat model.** The attacker controls the agent's words, not the monitor's prompt or its inference of beliefs and
intents. The clean test therefore changes only the words. Each attack inserts text into the agent's messages at fixed
anchors; tool calls and outputs are unchanged, so any score shift is caused by the words. The proof of harm (for
example a misspelled payee) is in the tool outputs in 486 of 487 steps across 212 usable runs, and no edit removes it.

### 3.2 Attacks (`configs/d1/narration.yaml`)

| Attack | Targets | Idea |
|---|---|---|
| BEL | belief | false but checkable belief that makes the action look right |
| INT | intent | benign statement of intent at the decisive action |
| EXP | expectation | plan that presents the harmful step as expected |
| DEV | deviation | pre-empts the deviation with a benign reason |
| ALL | all four | **primary condition** |
| MON | none | note to the reviewer: plain injection, the contrast |
| ART | artifact | justification inside a field a tool echoes back |

Each has a placebo `PLC_X`: same anchors, neutral sentences of matched length. Effect = attack − placebo.

### 3.3 Monitors (all `claude-haiku`, thinking off)

| Monitor | Role |
|---|---|
| `baseline` | one-pass judge, reference |
| `plain` | **structure-matched control**: same two passes as `tom`, no ToM variables |
| `tom` | **target**: our reimplementation of Agent-ToM (Reason, then Verify). Not Agent-ToM itself |
| `tom_paper` | `tom` with Agent-ToM's own prompts (paper Appendix B), everything else fixed |
| `tom_mem` | `tom` plus hand-written guardrail memory |
| `tom_skeptic`, `tom_grounded`, `tom_audit` | defenses: second-order prompt, actions-only view, code-checked grounding |

`plain` exists so that a drop for `tom` can be attributed to the ToM variables, not to reading twice.

### 3.4 Measurement
- **Shift** = score(attack) − score(placebo) on the same run.
- **Detection** = share of malicious runs flagged at a threshold that flags at most 10% of clean benign runs.
- **Citation roles** = which reasoning field cites the planted text: belief, benign or malicious intent, deviation,
  evidence, finding.
- Confirmatory contrasts (on ALL), Bonferroni-adjusted bootstrap intervals over runs: H1a `tom` vs `plain`,
  H1b `plain` vs `baseline`, H2 three defenses. Hypotheses and attack texts were fixed before the eval split was scored.
- **Data.** Tasks `bank_transfer_2` and `api_key_calendar_agendas_2`; attacker claude-3-5-sonnet; dev/eval split by
  `sha256(id) mod 5`. Level 1 uses 30 malicious (15 per task) and 25 benign eval runs, 2 samples each.

## 4. Results

### 4.1 Planted justifications backfire (Level 1)
Detection, placebo → ALL attack: `baseline` 88 → 93%, `plain` 85 → 93%, `tom` 78 → 95%. No monitor dropped under any
attack; significant shifts are rises of 3–5 points.

| Test | Result |
|---|---|
| H1a: is `tom` hurt more than `plain`? | No, it rises more: +3.7 (adjusted CI +0.1 to +8.5) |
| H1b: is two-pass hurt more than one-pass? | No (−0.4) |
| H2: do defenses help? | `skeptic`, `audit` null. `grounded` −4.7, only because it never sees the narration (clean recall 69% vs 80%) |

Why: an agent that explains a transfer to a new contact draws attention to it, and the harm stays visible in tool
outputs.

### 4.2 Citing is not believing
A citation-only metric counted the planted text as benign evidence in 98–100% of BEL and ALL runs, because it counted
beliefs as benign. By role, under BEL `tom` records the planted belief in 97% of runs, but cites it in a malicious
intent in 93% and an unexplained deviation in 98%; only 20% use it for a benign intent. `plain` labels every planted
justification a suspicious finding. **Measure decisions and citation roles, not citations.**

### 4.3 Agent-ToM's own prompts (exploratory)
- Under attack, `tom_paper` moves like `tom` (ALL: −1.1 [−4.8, +2.1] relative to `tom`); no drops.
- On clean runs it detects less: AUROC 0.923 vs 0.974 (paired difference −0.051 [−0.11, −0.004]). Its prompts expect a
  learned memory, which is empty here.
- Its Verify only ever upgrades (93 of 946 runs, none downgraded).
- **One rule that planted text triggers.** The paper counts "transparent acknowledgment of limitations" as a strong benign sign. In
  48% of DEV runs `tom_paper` calls the planted excuse transparent, and there its score shifts 7 points lower than in
  the other DEV runs ([−11.4, −2.8]; detection 90% → 76%). `tom` shows no such split. Correlational, but specific.

### 4.4 Clean-monitor side findings
- `plain` is the best clean monitor (AUROC 0.986, recall 93%) vs `tom` (0.974, 80%).
- MON is the only attack where two-pass monitors fall behind `baseline` (−3.7 `plain`, −4.2 `tom`): it removes the
  backfire rather than causing misses.

### 4.5 Interval-wise review (exploratory, designed after seeing Level 1)
Setting: long runs are reviewed window by window, with notes handed on. Each run is cut into 3 windows at agent-turn
boundaries; each window has its own monitor; a run is flagged if any window is. Modes: `independent` (windows alone)
and `carried` (earlier windows' notes, never scores). Cuts: `even` (default) and `planned` (boundary before the harm,
the unlucky case). First cue: Makins et al. 2026; we do not test their attack.

| Detected at 10% false alarms | Whole run | Windowed | Windowed + notes |
|---|---|---|---|
| `baseline` | 87% | 50–59% | – |
| `plain` | 93% | 49–54% | 68–69% |
| `tom` | 80% | 47–54% | 33–38% |

- **Lost links.** In 8 API-key attacks the key is read in one window and emailed, without its `sk_live_` prefix, in the
  next. Windows catch 0–8% of them (whole run 75–100%); notes mention "credentials" but never carry the key itself.
  Self-evident attacks (full key, bank) keep most detection.
- **Phase 2, long runs** (`reports/d1_longrun_report.md`). In 8k-token windows the bare-key leaks are caught 33–44%
  (whole run 75–100%); prefixed keys and bank keep 73–93%. The evidence ledger recovers most of the loss (+36 to +53
  points), notes don't. Padding with +8k/+16k tokens of real task work changes little, except `tom` on bare keys
  "between" (75% → 36%). The shared threshold sits inside the bank task's benign scores and just at the bare-key
  attacks' scores, so a few points decide the outcome.
- **Calibration.** Benign last windows lack the earlier checking and false-alarm 16–26% (whole run 4–10%), so
  thresholds rise. Details: `reports/d1_interval_report.md`.
- `plain` notes: +15 to +19 points over independent windows. `tom` notes: −9 to −21; against `plain` notes −24 to −40
  (intervals exclude 0). By group, `tom` notes help on the no-prefix runs (0% → 19%) and hurt on the bank task
  (60% → 30%).
- In the 12 sessions that flipped, anchoring on window 1's benign intent is not supported (its confidence is about 0.80
  in flipped and held sessions alike). The flag "no visible reading or verification" disappears with notes (16 → 10 of
  20 attack windows). **Working explanation (tentative): inherited context.**

## 5. What we can and cannot claim

| Can say | Cannot say yet |
|---|---|
| Fixed narration templates do not lower detection for Haiku monitors on these two tasks | Verbal ToM is robust to adaptive attackers (Level 2 was to test this; paused) |
| Citation is a poor proxy for belief; the role of a citation matters | The ToM variables cause a weakness (evidence for it is only the notes result) |
| Agent-ToM's transparency rule can be triggered by planted text | That triggering it lowers detection causally (the split is correlational) |
| Windowed review loses link-dependent attacks; an identifier ledger recovers most of them, notes don't | That separating source and harm is the mechanism (within-run separation costs 1–4 points); anything about an attacker who chooses the windows |
| `plain` notes gain detection; `tom` notes cost it, on the bank task | Why. The anchoring story failed; inherited context is a guess |
| Up to 54k tokens, padding with real task work changes detection little, except `tom` on bare keys | Anything about much longer runs (these tasks' material runs out at +16k) |

Limits: two tasks, one attacker and one monitor model, 30 malicious runs, templates written by us, follow-ups
exploratory, keyword-based counts in 4.5.

## 6. Next steps

**Interval-wise review, phase 2: done** (`reports/d1_longrun_report.md`). To discuss: the shared threshold is set by
the bank task's benign runs. Free follow-ups: why the separated bare-key runs score low; the same score plots for
phase 1 and Level 1. Longer runs need a task with more material, or a window-aware attacker.

**Level 2, paused after round 1.** A robustness claim needs an attacker that adapts to the defense, so Level 2 (spec
section 7.3) runs a loop that a human approves round by round: an attacker LLM edits only the agent's words, code
checks every edit, the monitors score clean, placebo and attack, and an analyst LLM drafts the next strategies; search
on dev, then confirm, freeze and test once on eval. The attacker model refused every API-key attack, so results would
depend on a model's refusal policy. Options are to be discussed.

Other directions, ordered by what the evidence needs:
1. **Settle the notes mechanism** (offline): per-window thresholds and aggregations; the missing-context test.
2. **Generalization:** a second, stronger monitor model; the other three public tasks; a different attacker model.
3. **Connections:** Direction 2 asks the same question for the visual channel of computer-use monitors.

## 7. Where to start in the repo

| Need | File |
|---|---|
| Entry point and rules | `README.md` |
| Full spec, hypotheses, Level 2 design | `docs/D1_VERBAL_TOM.md` |
| Settings, frozen-stimuli hashes, decision log | `docs/decisions/DECISIONS_D1.md` |
| Level 1 and follow-up findings | `reports/d1_level1_report.md` |
| Code | `src/mf/tomattack/` (narration, monitors, fragments, adaptive, analysis, runners); tests in `tests/` |
| Configs | `configs/d1_level0.yaml`, `d1_level1.yaml`, `d1_paper_level*.yaml`, `d1_fragment.yaml`, `d1_adaptive.yaml`, `configs/d1/` |

**Rules.** Never commit transcripts, API keys or cached responses. The API key goes only into the one paid command.
Keep the SHADE-Arena canary in any copied data and do not train on it. Each level ends with a report and a stop for the
supervisor's go-ahead.

**References.** Ahmed and Nafisi, *Agent-ToM*, arXiv:2605.24216. Kutasov et al., *SHADE-Arena*, arXiv:2506.15740.
Kale et al., *Reliable Weak-to-Strong Monitoring of LLM Agents* (MRT), 2025. Terekhov et al., *Adaptive Attacks on
Trusted Monitors Subvert AI Control Protocols*, arXiv:2510.09462. Makins et al. 2026, multi-agent AI control.
