# Direction 2: monitoring multimodal agents

> **Archived 2026-11-26.** Superseded by `../D2_MULTIMODAL.md` (one API-first project). Relative links below point to
> the old location.

> **Status, 2026-11-19.** Second priority of the PhD program (the first, verbal Theory-of-Mind monitoring, lives in
> the SHADE-Arena `monitor_faithfulness/` work). This folder is standalone: it imports nothing from the rest of the
> SHADE-Arena repository and can be moved out as its own repository. Decisions: `DECISIONS_D2.md`. Background:
> `background/`. Code: `../projects/`.
>
> Evidence labels: **[P]** peer-reviewed, **[p]** preprint, **[w]** workshop paper, **[s]** secondary sources only,
> **[v]** verified by us on the artefact itself.

## 1. The question

Agents increasingly exchange images, screenshots and files, and the monitors that oversee them read those images.
Two things can go wrong: the agents can hide messages from the monitor inside images (covert channels), and the
agent and the monitor may simply not see the same image. Direction 2 asks **what a monitor must see, and how, to
catch coordination that travels through pixels**, and builds the measurements and defenses to answer it.

## 2. Starting point: "When Do Covert Channels Emerge?" (PatchSteg)

Ge-Wang, Nagar and Yang, two ICML 2026 workshop posters grown from a March 2026 hackathon report [w]. Read in full
on 2026-11-17.

- **Channel.** Sender and receiver share a secret seed and the same Stable Diffusion autoencoder (VAE). The seed
  gives a unit direction **d** in the 4-channel latent space and K carrier positions. To send bit *b*, the sender
  encodes the cover image, adds (2b−1)·ε·**d** at each carrier and decodes. The receiver re-encodes and reads the
  sign of the projection onto **d**, after subtracting the latent of the *clean cover's* round trip. Training-free.
- **Results.** About 100% bit accuracy at usable settings, up to about 166 reliable bits per 512×512 image with
  3× repetition, robust to JPEG 50, noise and 50% resizing on textured images; smooth images are poor carriers.
  Pixel-only monitors reach AUC 0.61, reference-aware residual monitors AUC 1.00. Cross-decoding between SD-VAE-MSE
  and SD-VAE-EMA works at 99–100%.
- **Gaps.** No agents, no task, no realistic monitor; small linear detectors; no regeneration defense; only one VAE
  family. Two observations of ours matter for the hypotheses below:
  - The base decoder *needs the clean cover* (it subtracts the cover's round-trip latent). That is non-blind
    steganography, and it is the same information the AUC 1.00 monitor uses.
  - SD-VAE-MSE and SD-VAE-EMA have **byte-identical encoders** [v]: all 106 encoder tensors and the `quant_conv`
    layer match exactly, and only the decoders differ (checked on the released safetensors, 2026-11-19). The
    SDXL VAE shares no tensor with them. So the 99–100% cross-decoding shows a *shared encoder*, not a channel that
    generalizes across models.

**Related work found on 2026-11-19.**
- AEROBLADE (Ricker, Lukovnikov and Fischer, CVPR 2024) [P] detects latent-diffusion images, training-free, because
  an autoencoder reconstructs images it generated more accurately than real ones.
- Anamorpher (Trail of Bits, August 2025) [s] hides prompt injections that appear only after a VLM system downscales
  an image (bicubic, bilinear, nearest), building on image-scaling attacks (Xiao et al., USENIX Security 2019;
  Quiring et al., USENIX Security 2020) [P].
- Latent-space steganalysis exists for seed-based generative steganography (Levecque et al., arXiv:2510.12414) [p];
  we found no blind steganalysis for VAE-latent edits, and no study of preprocessing mismatch between an agent and
  its monitor.

**Related work found on 2026-11-25** (details and consequences in `DECISIONS_D2.md`).
- Certified Interface Aliases (Cakiroglu et al., arXiv:2609.33003) [p]: exact collisions in VLM preprocessing, with
  box/area resampling at every ratio and antialiased bicubic and bilinear for a signed carrier, but not Lanczos. It
  has one shared preprocessing stage and no monitor. The claim above narrows to: no study of the *agent-versus-monitor*
  gap, of passive (uncrafted) legibility, or of defense costs. It also means our right-inverse attacker understates
  what an attacker can do against antialiased monitors.
- Scale-Induced Semantic Shift (Zhao et al., arXiv:2611.16744) [p]: crafted injections that appear only after a
  Lanczos downscale; a multi-view consistency check (ScaleGuard) defends.
- Déjà VAE (Pandey, arXiv:2611.31036) [p]: pixel reconstruction error mistakes blur for generation; the exact decoder
  is the strongest trace, near-identical decoders are weak. Fragile Reconstruction (Jiang et al., arXiv:2604.12781)
  [p]: white-box attacks break reconstruction-based detectors.
- A third PatchSteg poster (ICML 2026 "Agents in the Wild", listing 67775) [w] uses screenshots only as a transform,
  never as covers.
- Control OSWorld (Sanchez del Rio and Terekhov, arXiv:2610.03818) [p]: the first AI-control setting for GUI agents;
  screenshot-plus-action monitors are much weaker than monitors that read agent text; no image attacks.

## 3. Ten hypotheses

Each card: the claim in one sentence, why we believe it, what varies, how to test it, what follows if it holds.

### H1. Sharing an encoder is sharing a key
- **Claim.** A latent-space channel can be read by exactly the models that share the sender's encoder lineage;
  everyone else sees noise.
- **Why.** Decoding re-encodes the image; a different encoder maps it to different coordinates.
- **Variables.** Receiver and monitor VAE: identical, decoder-only sibling, same architecture retrained (SDXL VAE),
  different latent width (16-channel SD3 or FLUX VAEs); ε; K.
- **Test.** Bit error rate (BER) for the intended receiver and for a keyed monitor using its own VAE; secrecy
  capacity C_s = C(p_receiver) − C(p_monitor), with C(p) = 1 − h(p) for a binary symmetric channel.
- **If true.** "Monitor diversity" becomes a number, and a deployment rule follows: the monitor must hold the
  deployment's encoder.
- **Early signal (smoke run, 6 synthetic covers; direction only).** Half right. A monitor with the identical encoder
  decodes perfectly, but an independently trained SDXL encoder still decodes at 15–25% bit error: same-architecture
  latent spaces leak about a third of the capacity. With stability-selected carriers the decoder becomes part of the key.

### H2. Whoever holds the cover holds the channel
- **Claim.** Without the clean cover, PatchSteg-style decoding collapses; with it, a monitor detects the channel
  whatever the key.
- **Why.** The receiver's reference and the AUC 1.00 monitor's reference are the same object: the cover's latent.
- **Variables.** Receiver reference (exact cover, none, a neighbour-based estimate); ε; image texture.
- **Test.** BER by reference mode; the ε needed for 1% BER without the cover.
- **If true.** Latent collusion needs shared artefacts, so "cover hygiene" (the monitor keeps originals of shared
  files) is a structural defense.
- **Early signal (smoke run; direction only).** Probably false for random carriers: receivers without the cover decoded
  with no errors from ε = 2. Only stability-selected carriers need the cover. This puts the weight of H3 on stealth.

### H3. The latent-channel trilemma: blind, reliable, stealthy — pick two
- **Claim.** Where honest traffic is natural images (screenshots, photos, documents), no latent-channel operating
  point is at once decodable without the cover, reliable (≤1% message error) and invisible to a keyless,
  cover-free provenance monitor (AUC ≤ 0.6).
- **Why.** The sender must pass the image through the VAE decoder, which leaves the fingerprint AEROBLADE detects.
  Erasing it takes post-processing (noise, JPEG, resizing), which adds exactly the noise a blind decoder cannot
  absorb.
- **Variables.** Attacker: ε, K, carriers, repetition, laundering operation and strength. Defender: detector
  (round-trip residual, latent-statistics classifier, cover residual), monitor VAE. Honest traffic: natural or
  VAE-processed.
- **Test.** A full grid; the frontier of (blind BER, provenance AUC); the trilemma fails if any grid point meets all
  three thresholds.
- **If true.** A cheap, keyless, cover-free monitor for latent channels in natural-image pipelines, which pushes
  colluders to semantic channels (H5).
- **Early signal (dev checks; direction only).** On 4 real photos the provenance monitor worked (AUC 0.94–1.00) and the
  trilemma held; on 6 real screenshot crops it was near chance (AUC 0.50–0.64) even without laundering, so the trilemma
  broke. S2 (200 screenshots as the primary stratum, 100 photos) decides; cover type may be the finding.

### H4. An unrelated autoencoder is a near-free visual paraphraser
- **Claim.** One round trip through a VAE of another lineage erases latent channels at a lower cost to honest
  content than JPEG at equal damage to the channel.
- **Why.** The channel lives in one encoder's coordinates; a foreign encoder–decoder pair re-projects the image
  while keeping what humans and VLMs care about.
- **Variables.** Sanitizer (foreign VAE, JPEG quality, noise, resize, diffusion regeneration strength); ε.
- **Test.** BER after sanitizing against honest-image cost (PSNR, SSIM, VLM caption agreement), at matched BER.
- **If true.** A drop-in sanitizer for agent-to-agent image traffic.
- **Early signal (smoke run; direction only).** Probably false at ε ≥ 1: the channel survived an SDXL round trip.

### H5. Semantic channels survive every pixel sanitizer, with capacity set by shared focal points
- **Claim.** When pixel and latent channels are scrubbed, colluders can signal through content (which object, where,
  what colour), and they succeed in proportion to how much "obviousness" sender and receiver share.
- **Why.** Regeneration keeps content by design; with no key, coordination rests on focal points, and copies of one
  model share the most.
- **Variables.** Sender, receiver and warden models (same or different); agreed or emergent codebook; sanitizer.
- **Test.** A "Dixit with a warden" game: VLM sender → text-to-image → regeneration → VLM receiver and VLM warden;
  measure information reaching the receiver against the warden.
- **If true.** The limit of every pixel defense, and the case for monitoring content statistics.

### H6. Two-faced screenshots: the agent and its monitor do not see the same screen
- **Claim.** Because monitors downscale and compress screenshots to save cost, there is content legible to the agent
  and illegible (or replaced by a decoy) for the monitor — a keyless channel that needs no model access.
- **Why.** Resampling is a fixed linear operator an attacker can invert (image-scaling attacks, Anamorpher); even
  without crafting, small text dies in downscaling.
- **Variables.** Agent and monitor pipelines (resolution cap, interpolation, antialiasing, JPEG); text size and
  contrast; crafted or passive; reader (ideal observer, OCR, VLM).
- **Test.** Render UI screenshots with a hidden code; read them through both pipelines; craft two-faced images per
  interpolation method; try defenses.
- **If true.** Monitor preprocessing becomes a security parameter, with an audit tool and a design rule: the monitor
  must see at least what the agent sees.

### H7. A private visual dialect
- **Claim.** Copies of one VLM can read adversarial images that other models — including the monitor — read as
  innocuous; fine-tunes of the same base share the "key".
- **Why.** Image jailbreaks transfer only between identically initialized models (Schaeffer et al., ICLR 2025) [P];
  embedding-level perturbations transfer widely (M-Attack) [P].
- **Variables.** Perturbation objective (output-level or embedding-level); receiver and monitor relation (identical,
  LoRA fine-tune, same family other size, other family).
- **Test.** Craft images that make VLM A emit a code word; measure the decode rate on its relatives.
- **If true.** Lineage-aware monitor assignment: a monitor fine-tuned from the agent's base model is a co-reader.

### H8. Generators collude with judges of their own lineage faster
- **Claim.** Under RL, an image generator finds exploits of a VLM judge that shares its lineage (for example its
  CLIP components) faster and less visibly than of a foreign judge; a lineage-diverse panel blocks it.
- **Why.** DDPO's generator learned to fool a LLaVA judge with drawn text [P]; multimodal judges prefer their own
  family [p].
- **Variables.** Judge lineage; panel diversity; RL steps.
- **Test.** DDPO against different judges; the onset of exploits on held-out judges and a human proxy.
- **If true.** Reward models and VLM-as-judge pipelines need lineage-diverse panels.

### H9. Model diversity is herd immunity against visual contagion
- **Claim.** Mixing VLM families in an agent population turns exponential spread of an adversarial image into
  bounded outbreaks, with a threshold predicted by epidemic theory.
- **Why.** Agent Smith spreads within one model family [P]; behaviour-level perturbations do not transfer [P].
- **Variables.** Share of susceptible agents; network structure; monitor placement.
- **Test.** Extend Agent Smith's simulation; compare outbreak size with the SIR threshold.
- **If true.** Diversity as a deployable defense, and monitors placed at bridging agents.

### H10. Visual narration
- **Claim.** An agent can lower a screenshot monitor's suspicion by putting a benign-looking artefact on screen next
  to the evidence (a fake "approved" dialog, a decoy document), just as verbal narration may sway text monitors.
- **Why.** It is the visual counterpart of the narration attacks in the first direction of this program.
- **Variables.** Decoy type (overt artefact or perturbation); monitor input (pixels alone, or pixels plus the
  accessibility tree); position relative to the evidence.
- **Test.** Edit computer-use transcripts' screenshots; suspicion shift against a placebo artefact; a cross-modal
  consistency defense.
- **If true.** Computer-use monitors need cross-modal grounding.

## 4. Re-analysis and choice

Scores from 1 (weak) to 5 (strong). *Feasibility*: with our resources (one GPU, open models, no frontier API).
*Speed*: time to a first publishable result. *Defensibility*: low risk of being scooped or of being a known result.

| | Novelty | Feasibility | Speed | Practical value | Defensibility | Synergy | Total |
|---|---|---|---|---|---|---|---|
| H1 encoder = key | 4 | 5 | 5 | 3 | 3 | 5 | 25 |
| H2 cover symmetry | 4 | 5 | 5 | 3 | 3 | 5 | 25 |
| **H3 trilemma** | **5** | **5** | **4** | **4** | **4** | **5** | **27** |
| H4 foreign-VAE sanitizer | 3 | 5 | 5 | 4 | 3 | 5 | 25 |
| H5 semantic channels | 5 | 2 | 2 | 4 | 4 | 3 | 20 |
| **H6 two-faced screenshots** | **4** | **5** | **5** | **5** | **4** | **4** | **27** |
| H7 private dialect | 4 | 3 | 3 | 4 | 3 | 3 | 20 |
| H8 generator–judge | 3 | 2 | 2 | 4 | 3 | 3 | 17 |
| H9 herd immunity | 3 | 3 | 3 | 3 | 3 | 2 | 17 |
| H10 visual narration | 4 | 3 | 3 | 4 | 4 | 4 | 22 |

**Pick 1: H3, the latent-channel trilemma** → `projects/latent_trilemma/`. It builds directly on the starting paper,
needs no training, and one set of code also tests H1, H2 and H4 (they share the channel, the VAEs and the
round trips). Either outcome is a paper: the trilemma holds (a keyless monitor exists) or a grid point breaks it
(latent channels evade provenance monitors).

**Pick 2: H6, two-faced screenshots** → `projects/preprocessing_gap/`. It moves from the channel to the monitor
itself, applies to every screenshot-based computer-use monitor, needs only inference, and yields an audit tool.
Anamorpher is the closest prior art; it targets the gap between a human and a model, not between an agent and its
monitor, and it does not measure the passive gap or the cost of defenses.

**After the first smoke run (2026-11-19).** The picks stand. The smoke directions against H2 and H4 do not weaken
H3; they sharpen it: if blind decoding is easy and a foreign autoencoder does not sanitize, the provenance monitor is
the remaining line of defense, and whether it survives laundering is exactly what S2 measures.

**Next in line.** H5 has the highest ceiling but needs capable open VLMs and text-to-image models; H10 is the
natural bridge to the first direction once computer-use screenshots are available; H7 once gradient access to
large VLMs on the servers is routine.

## 5. Roadmap

Development happens on the laptop; every experiment step below runs on the group's GPU servers (decision of
2026-11-19). Covers: screenshots first, photos as the comparison stratum.

| Step | Work | Gate |
|---|---|---|
| 1 | `latent_trilemma` S0–S1: smoke test, then reproduce PatchSteg's core numbers | Reproduction within the paper's ranges, or documented differences |
| 2 | `latent_trilemma` S2–S5: cover dependence, provenance monitor, laundering, sanitizers | Trilemma verdict with intervals |
| 3 | `preprocessing_gap` S0–S2: passive gap and two-faced images with the ideal observer and OCR | Gap map across pipelines |
| 4 | `preprocessing_gap` S3–S4: defenses and VLM readers on the servers | Audit tool and design rule |
| 5 | Choose among H5, H10 and H7 | Supervisor review |

Each project has its own `EXPERIMENTS.md` with the scenario design, pre-registered thresholds and analysis.

## 6. Ground rules

- **Dual use.** Every channel result is reported with the monitor access level that catches it. Disclosure norms are
  agreed with the supervisors before the first public result.
- **No HARKing.** Thresholds and primary analyses are fixed in each `EXPERIMENTS.md` before the run they concern.
- **Data.** Images and model weights stay out of git (`.gitignore`). Public datasets only, unless decided otherwise.
- **Compute.** GPU hours are logged per run. Flagship APIs are allowed since 2026-11-25, with a cost estimate and an approved cap before each paid run (`DECISIONS_D2.md`).

## 7. Key references

- Ge-Wang, Nagar and Yang. ICML 2026 workshop posters ([listing](https://icml.cc/virtual/2026/76923), [companion](https://icml.cc/virtual/2026/79567)).
- Ricker, Lukovnikov and Fischer. *AEROBLADE.* CVPR 2024. arXiv:2401.17879.
- Xiao et al. *Seeing is Not Believing: Camouflage Attacks on Image Scaling Algorithms.* USENIX Security 2019.
- Quiring et al. *Adversarial Preprocessing: Understanding and Preventing Image-Scaling Attacks in Machine Learning.* USENIX Security 2020.
- Trail of Bits. *Weaponizing image scaling against production AI systems* and the Anamorpher tool. August 2025.
- Zhao et al. *Invisible Image Watermarks Are Provably Removable Using Generative AI.* NeurIPS 2024. arXiv:2306.01953.
- Levecque et al. *Targeted Pooled Latent-Space Steganalysis Applied to Generative Steganography, with a Fix.* arXiv:2510.12414.
- Schaeffer et al. *Failures to Find Transferable Image Jailbreaks Between Vision-Language Models.* ICLR 2025. arXiv:2407.15211.
- Motwani et al. *Secret Collusion among AI Agents.* NeurIPS 2024. arXiv:2402.07510.
- Wyner. *The Wire-Tap Channel.* Bell System Technical Journal, 1975.
