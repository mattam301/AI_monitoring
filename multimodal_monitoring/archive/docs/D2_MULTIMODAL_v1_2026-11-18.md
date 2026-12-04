# Direction 2: monitoring multimodal agents, starting from covert channels in images

> **Moved 2026-11-19** from `monitor_faithfulness/docs/D2_MULTIMODAL.md (first version)` in the SHADE-Arena repository, as background for this standalone
> work; kept as written except for links. The current plan is `../D2_MULTIMODAL.md`.
>
> **Status, 2026-11-18: priority 2, planning only. No code, no runs.** Decisions in `../DECISIONS_D2.md`.
> Field status and entry options: `MULTIMODAL_COLLUSION.md` (beside this file). The earlier VLM brainstorm is retired.

## 1. Starting point: "When Do Covert Channels Emerge?" (PatchSteg)

Checked against the full PDF on the first author's site, 2026-11-17.

**What it is.** Ge-Wang, Nagar and Yang. Two ICML 2026 *workshop* posters (Trustworthy AI for Good:
"When Do Covert Channels Emerge? Probing Steganographic Capacity in Multimodal Agents via Diffusion VAE Latents";
Mechanistic Interpretability: "Round-Trip Latent Geometry in Diffusion VAEs Enables Covert Channels"), grown from a
March 2026 hackathon report. No arXiv version found. A code repository `J0YY/patchsteg` is reported.

**Method.** Sender and receiver share a secret seed and the *same* Stable Diffusion VAE (`sd-vae-ft-mse`; also
SD-VAE-EMA and SDXL-VAE). The seed gives a unit direction **d** in the 4-channel latent space and K carrier
positions on the latent grid. To send bit *b*, the sender encodes the image, adds (2b−1)·ε·**d** at each carrier and
decodes. The receiver re-encodes the received image and reads the sign of the projection onto **d**, against the
latent of a clean round trip. Carriers are chosen by a stability heuristic (positions whose perturbation survives
a round trip). Training-free.

**Reported results.** Bit accuracy around 100% at usable settings; up to about 166 reliable bits per 512×512 image
with 3× repetition; survives JPEG quality 50, Gaussian noise and 50% resizing on textured images; smooth images
(gradients) are poor carriers. A stealth–capacity trade-off: at ε = 1 the channel is not separable by a
logistic-regression detector but unreliable, at ε = 5 reliable but detectable. A distribution-matching variant
(CDF-PatchSteg) evades detectors built on marginal latent statistics, with no claim against joint or spatial ones.
The workshop abstract reports pixel-only monitors at AUC 0.61 and reference-aware residual monitors at AUC 1.00.

**What it does not have.** No agents, no task and no realistic monitor: CIFAR-10-scale images, logistic-regression
and small MLP detectors. Untested against diffusion regeneration, the one defense with a provable claim against
pixel-level signals. Only SD-family VAEs. Its strong assumptions (shared exact VAE, shared key, a receiver that
re-encodes) describe a *designed* channel, far from emergent collusion.

**Why start here.** It is cheap to reproduce (one GPU, no training), the field around it is thin, and the missing
experiments are exactly the measurement-and-defense questions this project is equipped for. Competing on channel
engineering is not the plan: cryptographic work (Codetta; Vaikuntanathan and Zamir) already shows provably
undetectable text channels.

## 2. Questions

- **Q1, reproduction.** Do the reported accuracy, PSNR and robustness reproduce, and does the released code match
  the paper?
- **Q2, regeneration as a defense.** Does regenerating an image (noise, then diffusion denoising: Zhao et al. 2024;
  DiffPure) erase the latent channel, and what does it cost honest use (semantic and perceptual fidelity of benign
  images, and a VLM's answers about them)?
- **Q3, who can read it.** Can a monitor decode or detect the channel when it has the same VAE, a sibling checkpoint,
  a different VAE family (SDXL, FLUX), or only a VLM looking at the image? This puts a number on "monitor diversity",
  in the spirit of the wiretap channel: secrecy without a key needs the monitor's view to be worse than the
  receiver's.
- **Q4, semantic channels.** When pixel and latent channels are stripped, can colluders signal through content
  (which object, where, what colour) that survives regeneration? A "Dixit with a warden" game is the testbed: the
  storyteller scores when its partner decodes the clue and the monitor does not.
- **Q5, agents.** Do computer-use agents sharing an environment pass signals through images that a screenshot
  monitor misses? Later; this is where the work meets SHADE-Arena's computer-use version.

## 3. Phases and gates

| Phase | Work | Output | Gate |
|---|---|---|---|
| A | Reproduce PatchSteg (Q1) on CIFAR-10 and an ImageNet subset, three VAEs | Table matching or correcting theirs | Accuracy and detectability within the paper's ranges, or documented differences |
| B | Regeneration and purification defenses (Q2), swept over strength | Channel accuracy and honest-use cost against defense strength | A defense curve worth reporting: a short paper either way |
| C | Cross-VAE and VLM monitors (Q3) | Detection and decoding by monitor tier | Decide whether to pursue Q4 or Q5 |
| D | Semantic channels (Q4) or agents (Q5) | First agentic or game-based result | Supervisor review |

**First four weeks (suggested).** Read the PDF, the OpenReview forums of both posters (reviews may list known
weaknesses) and the code; reproduce Table 1 (round-trip accuracy) and the robustness table; add one regeneration
defense at three strengths. This builds the infrastructure every later phase needs.

## 4. Feasibility

- **Compute.** SD-VAE encode/decode at 256–512 px runs on a V100; regeneration with a diffusion model and VLM
  monitors (Qwen-VL, InternVL, Gemma 3) fit on A100 or B200. No API budget is needed for phases A to C.
- **Data.** CIFAR-10, Caltech-101 and an ImageNet subset are public. No SHADE-Arena data is needed until Q5.
- **Tools.** `diffusers` VAEs; the regeneration attack's public code; open VLMs on the group's servers.

## 5. Risks

- **Dual use.** Every channel result is reported with the monitor access level that catches it, and disclosure is
  discussed with the supervisors before the first public result.
- **A thin base.** Workshop posters without an arXiv version; numbers may not reproduce. Phase A exists for this.
- **Code mismatch.** The repository adds unpublished variants (CapacityPatchSteg, AdaptivePatchSteg) that the paper
  explicitly excludes from its claims. Reproduce the paper's baseline channel, not the extensions.

## 6. Links to the other directions

- A VLM that reads screenshots is a verbal monitor of a visual channel: Direction 1's monitors and defenses apply to
  computer-use transcripts (Direction 1, Level 2).
- Probes and sparse autoencoders on VLM vision encoders are Direction 3's tools applied to images.

## 7. Key references

- Ge-Wang, Nagar and Yang. ICML 2026 workshop posters ([listing](https://icml.cc/virtual/2026/76923),
  [companion](https://icml.cc/virtual/2026/79567)); full report on the first author's site.
- Zhao et al. *Invisible Image Watermarks Are Provably Removable Using Generative AI.* NeurIPS 2024. arXiv:2306.01953.
- Nie et al. *Diffusion Models for Adversarial Purification* (DiffPure). ICML 2022. arXiv:2205.07460.
- Schaeffer et al. *Failures to Find Transferable Image Jailbreaks Between Vision-Language Models.* ICLR 2025. arXiv:2407.15211.
- Motwani et al. *Secret Collusion among AI Agents.* NeurIPS 2024. arXiv:2402.07510.
- Wyner. *The Wire-Tap Channel.* Bell System Technical Journal, 1975.
- Pang, Smith and Zheng. *Codetta.* IACR ePrint 2026/2218.
