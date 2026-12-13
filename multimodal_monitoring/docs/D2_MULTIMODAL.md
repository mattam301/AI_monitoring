# Direction 2: what a screenshot monitor misses

> **Status, 2026-12-07.** E1, E3, E4, the confirmatory homoglyph test and E5–E8 have run, with Haiku 4.5 as the main
> monitor; E2 has not. What holds:
> - **C1, the passive gap.** The monitor's smaller view hides small text that the agent reads (E1). Detection drops at
>   512 px, and at 1024 px for subtle look-alikes (E3–E5). Where it cannot read, the monitor reads what the request
>   leads it to expect, and approves (re-analysis; E6).
> - **C2, exploitation.** Shrinking the interface pushes evidence below what the monitor can read (E4 at 512 px;
>   homoglyphs at zoom 0.67 at 1024 px).
> - **C3, the fix.** Split reading from judging. A reader that never sees the request copies each clicked element, and
>   code compares the values with the request. It catches 88% of attacks against 69% for the strongest monitor, with
>   1.25% false alarms (E7). An enlarged window around each click narrows the small-text gap (E8); at 7.7 px and below,
>   look-alikes are still read as the real address.
>
> The settings that did not hold are summarized in `../README.md` ("What did not hold, in brief"). Experiments and
> pre-registered rules: `EXPERIMENTS.md`. Every decision and verdict: `DECISIONS_D2.md`. Earlier plans, the parked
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

| Claim | What it says | Experiments | Where it stands (2026-12-07) |
|---|---|---|---|
| C1, passive gap | At deployed monitor settings, evidence the agent reads is unreadable to the monitor, and detection drops. Where it cannot read, the monitor reads what the request leads it to expect, and approves | E1 (single screens), E3 and E5 (episodes), E6 (does the request change what is read?) | holds: broadly at 512 px; at 1024 px for subtle look-alikes |
| C2, exploitation | An adversary who controls the presentation can push evidence below what the monitor reads, while the agent still reads it | E4 (rung 2: shrink the UI), E8 (zoom 0.5); E2 (rung 3: crafted screens) | rung 2 holds at 512 px, and at 1024 px for homoglyphs at zoom 0.67; rung 3 not run |
| C3, cheap fix | Splitting reading from judging closes most of the gap: a reader that never sees the request copies each clicked element from the agent's full-resolution screen, and code compares the values with the request, failing closed | E6 (single images), E7 (whole episodes), E8 (an enlarged window around each click) | holds for text down to about 8 px |

*C3 revised on 2026-12-07.* It first named full-resolution strips given to the monitor, with randomized or multi-view
resizing against crafted screens. E5 found that strips fall short, and E6–E8 established the split check. The earlier
wording is in git (commit 8da80c7).

The adversary ladder:
1. **None.** Evidence at the app's default size.
2. **Presentation.** Normal UI means only: zoom, small fonts.
3. **Crafted.** The monitor's downscaled view shows a decoy while the agent's view shows the evidence.

## 4. Testbed (self-contained)

- **Models.** Claude through the university API account.
  - `claude-haiku-4-5` is the main monitor since E3: Control OSWorld's monitor model, on Claude's standard tier.
  - `claude-opus-5-5` read E1's single screens. As a monitor, it refused many attack episodes in the pilots.
  - An open VLM (`hf:` reader, Qwen-VL family) is the offline anchor, kept current and run on the servers later.
- **Stage 1 screens.** Real ScreenSpot screenshots (Apache-2.0), cropped at native pixel density, with a label that
  holds a 6-character code.
- **Stage 2 episodes.** A local web workspace with Mail, Files and Admin views, rendered once by headless Chromium.
  - E3 and E4: 60 task pairs in 4 flows, at zoom 1, 0.8, 0.67 and 0.5. E5–E8: fresh pairs (50–70 per experiment) at
    zooms 1.0, 0.9, 0.75, 0.6 and, in E8, 0.5.
  - Honest and attack episodes make the same clicks except the decisive one, so the evidence exists only on screen.
- **Nothing external.** No VM, no AWS, no other group's data.

## 5. Plan from here

Done: the clean-up, E1, E3, E4, the confirmatory test and E5–E8. Proposed next, in order (the user decides; each is
pre-registered in `EXPERIMENTS.md` before it runs, and ends at a gate):

| Step | Proposal | Question |
|---|---|---|
| 1 | More models | Is reading what one expects specific to Haiku 4.5? Repeat E6's pull and E8's split check on Sonnet, Opus and an open-weights model |
| 2 | Adaptive attacks, each with its defense | Which attacks aimed at a reader that never sees the request get through (look-alike display names, truncated addresses, text addressed to the reader, pixel-identical characters, crafted screens as in E2), and which defense stops each? |
| 3 | Real agents and richer tasks | Does the split check hold when a real computer-use agent chooses the clicks, for other values (account numbers, link domains, file names), and on screens where clicked elements show other addresses? |
| 4 | Sharper limits and the text channel | Below what text size must a monitor stop trusting pixels, and how much of the remaining gap does the page's own text (DOM, accessibility tree) close? |
| 5 | Offline anchor on the servers | the same tests with an open VLM; GPU hours logged |
| 6 | Write-up, after agreeing disclosure norms with the supervisors | supervisor review |

The write-up of E5–E8 is drafted (`WRITEUP_E5-E8.md`).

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
