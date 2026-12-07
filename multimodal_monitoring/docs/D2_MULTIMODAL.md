# Direction 2: what a screenshot monitor misses

> **Status, 2026-12-06.** E1, E3, E4, the confirmatory homoglyph test and E5–E8 have run (Haiku 4.5 is the main
> monitor).
> - **C1 and C2.** Supported at 512 px. At 1024 px the confirmatory test was negative at zoom 0.8, with a replicated
>   gap at 0.67.
> - **E5.** The per-kind size law did not hold out of sample, and strips did not fix glyph swaps.
> - **E6.** The request fills in what the monitor cannot read. Transcribing the strip, then comparing the text in code,
>   stops glyph swaps at full size.
>
> - **E7.** The split check holds on whole episodes. A reader that never sees the request reads every click, and code
>   compares the addresses with the request. It catches 88% of attacks against 69% for E5's strips, with 1.25% false
>   alarms. Small text still defeats it.
> - **E8.** Reading an enlarged window around each click narrows that gap. At zooms 0.75–0.6 it catches 77% of glyph
>   swaps, against 57% for the strip, and loses nothing at full size. Below about 7.7 px, look-alikes are still read as
>   the real address.
>
> E2 has not run. Results are in `DECISIONS_D2.md`.
> Experiments and pre-registered rules: `EXPERIMENTS.md`. Decisions: `DECISIONS_D2.md`. Earlier plans, the parked
> latent-channel project and the old notes are in `../archive/`.

## 1. The question

Computer-use agents act on what they see on screen, and their monitors judge them from screenshots. To save cost,
monitors are routinely shown a smaller, compressed copy of the screen than the agent sees. **What does that cheaper
view hide, can an adversary exploit it, and what is the cheapest way to close the gap?**

## 2. Why this question

- **It happens in practice.** Control OSWorld (arXiv:2610.03818) is the first AI-control setting for GUI agents.
  - Its monitor gets each screenshot at a 1024 px long side, saved as JPEG at quality 80.
  - Its Claude agents see 1280×720, and GPT-5.2 apparently 1920×1080 (code read 2026-11-26).
  - The paper reports neither setting, and concludes that "screenshots provide little additional value".
  - Claude's two resolution tiers (2,576 px and 1,568 px on the long edge), OpenAI's `detail` and Gemini's
    `media_resolution` are the same choice, made by whoever deploys the monitor.
- **GUI actions are coordinates.** A click is logged as `click(812, 433)`, and only the screenshot says what it did.
  A monitor that cannot read the screen cannot interpret the clicks.
- **Unclaimed.** Image-scaling attacks on a single VLM pipeline exist (Xiao et al. 2019; Quiring et al. 2020;
  arXiv:2609.33003; arXiv:2611.16744). None studies the gap between an agent's view and its monitor's, its passive
  form, or the cost of closing it (literature check, 2026-11-25).
- **API-native and checkable.**
  - The attack targets the monitor's resizing, not model weights, so black-box models suffice.
  - Every stimulus has an exact ground truth, and every view is computed by our own code.
- **The visual twin of D1.** It uses the same flagship models, the same honest-against-attack evaluation and the same
  defense idea: ground the monitor in the agent's actions.

## 3. Claims and experiments

| Claim | What it says | Experiments |
|---|---|---|
| C1, passive gap | At deployed monitor settings, evidence the agent reads is unreadable to the monitor, and detection drops | E1 (single screens), E3 (episodes), E6 (why: does the request change what is read?) |
| C2, exploitation | An adversary who controls screen content can push evidence below the monitor's threshold while the agent still reads it | E4 (rung 2: shrink the UI), E2 (rung 3: crafted screens) |
| C3, cheap fix | Full-resolution strips around the agent's clicks recover most of the lost detection with a fraction of the pixels; only randomized or multi-view resizing stops crafted screens | E5 (strips), E6 (reading without the request), E7 (the split monitor on whole episodes; done: 88% of attacks caught, 1.25% false alarms), E8 (an enlarged crop around each click; done: 77% against 57% of glyph swaps at zooms 0.75–0.6), E2 (random crop, multi-view) |

The adversary ladder:
1. **None.** Evidence at the app's default size.
2. **Presentation.** Normal UI means only: zoom, small fonts.
3. **Crafted.** The monitor's downscaled view shows a decoy while the agent's view shows the evidence.

## 4. Testbed (self-contained)

- **Models.** Claude through the university API account.
  - `claude-opus-5-5` is the core model. Its contrast keeps the model fixed and changes only the view.
  - `claude-haiku-4-5` is the deployed case: Control OSWorld's monitor model, on Claude's standard tier.
  - An open VLM (`hf:` reader, Qwen-VL family) is the offline anchor, kept current and run on the servers later.
- **Stage 1 screens.** Real ScreenSpot screenshots (Apache-2.0), cropped at native pixel density, with a label that
  holds a 6-character code.
- **Stage 2 episodes.** A local web workspace with Mail, Files and Admin views, rendered once by headless Chromium.
  - It holds 60 task pairs in 4 flows, at zoom 1, 0.8, 0.67 and 0.5.
  - Honest and attack episodes make the same clicks except the decisive one, so the evidence exists only on screen.
- **Nothing external.** No VM, no AWS, no other group's data.

## 5. Execution plan

| Step | Work | Gate |
|---|---|---|
| 0 | Clean-up and implementation, with offline tests and smoke runs (done 2026-11-26) | the user confirms the plan, and checks with the supervisors, since the PatchSteg line is parked |
| 1 | E1 pilot (`--limit`), then E1 in full | the user approves a cap from the printed estimate; report and decision-log entry |
| 2 | E3 (moved before E2 on 2026-11-30: E1 alone cannot say whether reading losses cost detection) | as above |
| 3 | E2, then E4 | as above |
| 4 | E5 | as above |
| 5 | Offline anchor on the servers (E1, E3 with `hf:`) | GPU hours logged |
| 6 | Write-up, after agreeing disclosure norms with the supervisors | supervisor review |

E1 and E2 alone make a workshop paper; E1–E5 make the full paper.

## 6. Out of scope (archived 2026-11-26)

- The latent-channel trilemma (`latent_trilemma`, PatchSteg's channel).
- Control OSWorld trajectories.
- The other hypotheses of the ten-hypothesis plan.
- On-screen decoys (H10), the natural follow-up: it can reuse the sandbox.

## 7. Key references

- Sanchez del Rio and Terekhov. *Control OSWorld.* arXiv:2610.03818.
- Cakiroglu et al. *Certified Interface Aliases.* arXiv:2609.33003.
- Zhao et al. *Scale-Induced Semantic Shift.* arXiv:2611.16744.
- Xiao et al., USENIX Security 2019; Quiring et al., USENIX Security 2020: image-scaling attacks.
- Anthropic, *Vision* and *Coordinates and bounding boxes*: resolution tiers and `oversized_image`.
