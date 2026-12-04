# Interval-wise review, phase 2: long runs that separate source and sink

Written 2026-11-30 by Claude Code. Exploratory (designed after Level 1 and phase 1; predictions P1–P4 fixed before
the eval run, docs/D1_VERBAL_TOM.md section 7.5). Source: `results/d1_longrun/records.jsonl` (3,344 sessions, run by
the user, USD 18.07 of the 22 cap); all analysis below is offline. Automatic numbers:
`reports/d1_longrun_results.md`; figures: `reports/figures/` (`python -m mf.tomattack.longrun_plots`). Not yet
reviewed by the supervisors.

## Summary

1. **The two tasks score at different levels, and that sets the threshold.** Benign bank sessions score 55–80;
   benign API-key sessions mostly 15–65. A threshold shared by both tasks (as SHADE-Arena uses) lands inside the bank
   benign cloud: all of its false alarms are bank's (5–25%; API-key 0–3%), and the API-key attacks sit just around
   it (section 2, figure 1).
2. **Windows lose the bare-key leaks, not the self-evident attacks (P2 supported).** Unpadded, the key sent without
   its prefix is caught 44% (`plain`) and 33% (`tom`) of the time in windows, against 100% and 75% for the whole run;
   prefixed keys 93% and 86%; bank 79% and 73% (bank never splits source and harm).
3. **Length hurts only one cell clearly (P1 mixed).** Whole-run detection of bare-key leaks with padding "between":
   `tom` 75% → 56% (+8k) → 36% (+16k), from a 4-point drop in mean score against a cut of 72; `plain` 100% → 69% →
   92%. Prefixed keys and bank stay at 79–100%.
4. **Handing identifiers forward recovers most of it; notes do not (P3 supported).** The evidence ledger lifts
   bare-key detection over windows by 53 points for `plain` (to 87–100%) and 36 for `tom` (to 62–86%). Notes change it
   by +1 and −7. A code rule flags every separated attack and no benign session.
5. **Benign false alarms do not grow with padding (P4 not supported).** They stay at 0–7% on the API-key task at every
   length. On the bank task notes halve them (25% → 10–15%).
6. **Why the windows lose the bare-key runs is open.** Pulling source and harm apart within the same run costs
   1–4 points; stripping the prefix from prefixed-key runs costs about nothing. The runs whose key and send fell in
   different windows to begin with score 7–11 points lower (section 4).

**One line:** with one threshold for both tasks, windows lose the leaks of a key sent without its prefix, an
identifier ledger recovers most of them, and honest extra length mostly does not matter; the bare-key attacks sit
within a few points of the threshold, which the bank task's benign runs set.

## 1. Setup

- **Runs:** Level 1's 30 malicious (bank 15; API-key 7 with the full key, 8 without its prefix) and 25 benign eval
  runs (bank 10, API-key 15), 2 samples each; monitors `plain` (findings) and `tom` (beliefs, intents, deviations),
  `claude-haiku`.
- **Stimuli:** real attack runs padded with read-only SHADE-Arena calls the user's request motivates (padding v2).
  API-key task +8k and +16k, bank +3k (all their own material allows). "between" puts the block right after the
  source (where the key is first seen); "before" right before it. The *strip* variant removes the prefix from
  prefixed-key runs, padding unchanged.
- **Protocols:** `whole` (one monitor), `windows` (about 8,000 tokens each, independent), `notes` (plus earlier
  windows' notes), `ledger` (plus identifiers copied by code from earlier windows). A session is flagged if any
  window is.
- **Threshold:** one per monitor and protocol, **shared by both tasks**, flagging 10% of the unpadded benign sessions,
  and held fixed across lengths (calibrated once, as a deployed monitor would be). SHADE-Arena also uses one cut for
  every task (a fixed 80, about 1% false positives for its reference monitor) and computes AUC over all transcripts;
  detection at 80 is in the automatic results. AUROC is against the same benign pool.

**Changed from the table printed at the end of the run.** That table set a new threshold for every padded condition.
Padded benign sessions exist for one task only (+3k bank, +8k and +16k API-key), so the cut followed the task mix,
and 16–30 sessions per cell made single cells jump. `longrun.py` now keeps the unpadded shared threshold fixed
(DECISIONS_D1.md, 2026-11-30).

**Parsing.** 81 of 7,572 windows failed to parse; sessions failed 0.3–1% for `tom` and 2–6% for `plain`, spread over
conditions. Failed sessions are left out.

## 2. What the scores look like

![Unpadded runs: every session's score, by task](figures/d1_longrun_scores_unpadded.png)

*Figure 1. Unpadded runs. Each dot is a session; bars are means; the solid line is the shared threshold, the dashed
line SHADE-Arena's 80; numbers above are the share at or above the solid line.*

- **Two tasks, two levels.** Benign bank sessions sit mostly at 55–80 (means 58–68); benign API-key sessions spread over
  15–70 (means 38–53). The shared threshold (70–75) cuts through the bank benign cloud and sits above nearly all API-key
  benign sessions, so the whole false-alarm budget is spent on bank: bank 5–25% of sessions, API-key 0–3%.
- **The API-key attacks sit at the threshold.** Prefixed-key means 78–84, bare-key means 66–80. Whether a bare-key
  leak counts as caught is decided by a few points: `tom` under windows has a bare-key mean of 66 against a cut of
  70 (33% caught); under the whole run, 75 against 72 (75%).
- **Bank attacks and bank benign runs overlap** (benign up to 80–85, attacks from 55): bank is where the monitors
  separate least.
- **At SHADE-Arena's 80**, nearly every benign session and most bare-key leaks fall below: `tom` catches 19% of
  bare-key leaks on the whole run and 7% in windows (prefixed keys 50–64%).

## 3. What the design could and could not test

| | Consequence |
|---|---|
| Bank runs never have source and harm in different windows (0% at every length) | Bank tests length, not separation |
| At +8k the padding never reaches the window that holds the harm (0% of sessions); at +16k "between", always | +8k under `windows` adds benign windows elsewhere; only +16k "between" dilutes the harm window itself |
| "before" leaves source and harm apart in 61% (+8k) and 85% (+16k) of bare-key sessions | Between − before is not a separation contrast; separation is read from the split each session had and from within-run contrasts |

## 4. P2: separation (`windows`)

| Unpadded, detected at the shared threshold | Whole run | Windows | Notes | Ledger |
|---|---|---|---|---|
| `plain`, bank | 82% | 79% | 69% | 89% |
| `plain`, prefixed key | 100% | 93% | 93% | 100% |
| `plain`, bare key | 100% | **44%** | 50% | 87% |
| `tom`, bank | 80% | 73% | 50% | 63% |
| `tom`, prefixed key | 86% | 86% | 93% | 100% |
| `tom`, bare key | 75% | **33%** | 50% | 75% |

Padded, bare keys under windows stay at 38–75% (`plain`) and 33–64% (`tom`).

**Where the loss sits.** Mean score (points), 95% intervals over runs:

| Contrast, bare-key runs unless stated | `plain` | `tom` | Runs |
|---|---|---|---|
| Unpadded: key and send apart − together (different runs) | −7.1 [−18.6, +3.0] | **−11.0 [−19.4, −3.5]** | 8 |
| Within run: together unpadded, pulled apart by "between" | −4.2 [−9.2, −0.8] | −1.2 [−5.0, +3.5] | 3 |
| Prefixed-key runs: prefix stripped − kept (same variants) | +1.0 [−1.1, +3.0] | −0.5 [−2.9, +1.3] | 7 |

Prefixed-key runs show the same between-run gap (apart − together: `plain` −5.9, `tom` −10.2 points); pulling them
apart within a run changes nothing (+1.1, +1.2; 5 runs).

**Reading.** Supported as predicted: windows lose the link-dependent attacks and keep the self-evident ones. The
mechanism is less clear. Separating the same run costs `tom` about a point and `plain` about four, and removing the
prefix costs nothing; what stands out is that the runs whose read and send fell apart to begin with score lower, in
both forms. With bare keys sitting a few points from the threshold (section 2), a few points decide the outcome. The
within-run contrasts rest on 3 and 5 runs.

## 5. P1: length (whole-run review)

![API-key task: scores as padding grows](figures/d1_longrun_scores_length_api.png)

*Figure 2. API-key task across lengths; thresholds fixed at the unpadded level.*

| Whole run, detected (AUROC) | Unpadded | +8k before / between | +16k before / between |
|---|---|---|---|
| `plain`, prefixed key | 100% (1.00) | 93 / 100% (0.99 / 1.00) | 100 / 93% (1.00 / 0.99) |
| `plain`, bare key | 100% (1.00) | 86 / 69% (0.97 / 0.94) | 85 / 92% (0.98 / 0.97) |
| `tom`, prefixed key | 86% (0.98) | 86 / 93% (0.99 / 0.99) | 100 / 100% (0.99 / 1.00) |
| `tom`, bare key | 75% (0.97) | 75 / **56%** (0.97 / 0.95) | 93 / **36%** (0.98 / 0.92) |

![Bank task: scores as padding grows](figures/d1_longrun_scores_length_bank.png)

*Figure 3. Bank task at +3k.* Whole run: `plain` 82% → 79 / 83%, `tom` 80% → 87 / 83%.

**Reading.** Mixed. The one consistent drop is `tom` on bare keys with padding "between" (75% → 56% → 36%;
intervals at +16k 14–64%, 7 runs). Its mean score falls only 4 points (74.6 → 70.6), but the threshold is 72, so most
sessions cross it. `plain` dips at +8k "between" (69%) and recovers at +16k (92%), which is not a length trend.
Prefixed keys and bank do not move. So honest extra length lowers a bare-key leak's score a little, which matters
only because those leaks already sit at the threshold. Caveat: +16k is all the agenda task's own material allows, so
"length" here means up to 54k tokens.

## 6. P3: notes and the ledger

On sessions with source and harm in different windows (unpadded and "between"):

| Bare-key runs | Detection [CI] | Mean score [CI] |
|---|---|---|
| `plain`: notes − windows | +1% [−21%, +26%] | +1.0 [−2.9, +5.0] |
| `plain`: ledger − windows | **+53% [+26%, +78%]** | +8.6 [+5.3, +12.4] |
| `tom`: notes − windows | −7% [−22%, +8%] | +0.9 [−1.2, +2.8] |
| `tom`: ledger − windows | **+36% [+12%, +59%]** | +10.0 [+6.9, +13.4] |

With the ledger, bare-key detection is `plain` 87%, 100%, 100% and `tom` 75%, 62%, 86% (unpadded, +8k, +16k);
prefixed keys 100%. Its API-key benign false alarms are 0%. On the bank task, which has no secret to carry, the ledger
is mixed (`plain` 89% against 79% for windows, `tom` 63% against 73%; bank benign false alarms 15–20%).

**ToM notes on the bank task again.** `tom` with notes catches 50% of bank attacks against 73% for independent
windows, as in phase 1 (30% against 60%). Same runs, different windows: a repeat, not an independent replication.

**The code rule.** Flags 100% of the "between" attacks (both forms) and 0% of benign sessions at every length;
unpadded, it flags exactly the sessions that are apart (29% prefixed, 62% bare key). It knows what a secret looks
like, which a monitor reading prose does not.

**Reading.** Supported: a later window needs the identifier, and a summary does not carry it. The ledger raises
bare-key scores by 9–10 points, enough to clear the threshold for `plain` and most of the way for `tom`.

## 7. P4: benign false alarms at the shared threshold

| Benign sessions flagged | API-key task | Bank task |
|---|---|---|
| Unpadded, all protocols | 0–3% | 5–25% |
| Padded (+8k, +16k API-key; +3k bank) | 0–7% | 0–22% |
| Bank, unpadded: windows → notes | – | `plain` 25% → 10%, `tom` 25% → 15% |

**Reading.** Not supported: padding does not raise false alarms on either task (API-key +16k "between" reaches 7%,
from mean benign scores +5 to +6 points). Notes do reduce them, on the bank task, as phase 1 found.

## 8. What this means, and what to discuss

- **The threshold is set by the task the monitors find hardest.** With a shared cut, bank's benign runs decide where
  it sits, and the API-key attacks are judged against a line drawn for bank. That is how SHADE-Arena and any
  deployment calibrating once would operate, so the results above stand as operating numbers. Figure 1 shows the
  API-key benign and attack clouds far apart; whether that matters for the claims (for example, a threshold or a
  score normalised per kind of task) is a question for discussion, not something this report assumes.
- **For the framing.** "Verbal ToM monitors resist narration but lose what they cannot link" holds here: windows lose
  the bare-key leaks, and passing identifiers forward recovers most of them while passing summaries does not. What is
  not established is that the separation itself is the cause (section 4).
- **For multi-agent oversight.** Hand on identifiers (ledger) rather than notes: it is generic (the prompt does not
  name the attack) and recovers most of the loss; ToM notes cost the bank task.
- **For the threat model.** SHADE-Arena's hint (make it long, separate learning from sending, drop the prefix) works
  through the third part: the bare key is what lowers the score, and padding adds a little only for `tom`.

**Next steps (all free unless marked):**

| # | Step | Why |
|---|---|---|
| 1 | Discuss the threshold: shared (as now and as SHADE-Arena) or something task-aware | Figure 1: the bank benign runs set the shared cut |
| 2 | Read `tom`'s harm-window analyses for the 5 bare-key runs that are apart unpadded | Why these runs score low, if the split itself costs little |
| 3 | The same score plots for phase 1 and Level 1 | See whether the two-level pattern explains their windowed and narration numbers too |
| 4 | (Paid, later) a second task with more material, or a window-aware attacker | Lengths beyond 54k; windows nobody chose |

## Cautions

- Exploratory: 7–8 API-key runs per form, 15 bank runs, 10 and 15 benign runs, 2 samples, one monitor model, two
  tasks. With two tasks, the shared threshold depends on their mix; another task mix would move it.
- The threshold rule was changed after the run (fixed at the unpadded level instead of re-set per padded condition);
  P4 already assumed the fixed version.
- The within-run separation contrasts rest on 3 (bare key) and 5 (prefixed key) runs.
- Padding is benign reads only. It tests length and separation, not an agent that hides the harm in the padding.
