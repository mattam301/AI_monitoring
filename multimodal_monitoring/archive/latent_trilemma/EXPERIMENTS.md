# latent_trilemma: experimental design

> Primary hypothesis H3, with H1, H2 and H4 tested on the same runs (`../../docs/D2_MULTIMODAL.md` section 3).
> Written 2026-11-19, before any S1–S5 run. Thresholds and the verdict rule in section 4 are fixed from now on;
> changes go in `../../docs/DECISIONS_D2.md` as deviations, with a reason, before the run they affect.

## 1. Hypotheses, made operational

| Id | Claim | Operational test |
|---|---|---|
| **H3** (primary) | No latent-channel setting is at once blind, reliable and stealthy where honest traffic is natural images | Over the S2 grid, no setting has best-blind message BER ≤ 0.01 **and** provenance AUC ≤ 0.60 (monitor: the deployment VAE), point estimates; transforms that route all traffic through a VAE are excluded |
| H2 | Decoding needs the cover | At each ε, BER with the cover vs without (zero and neighbour references); the ε at which blind BER first reaches ≤ 0.01, if any |
| H1 | Sharing an encoder is sharing a key | Keyed monitor BER and secrecy capacity C(p_rx) − C(p_mon) for a monitor using SD-VAE-EMA (identical encoder) and SDXL-VAE (independent) |
| H3, decoder swap (added 2026-11-25) | The trilemma also covers a sender who decodes with a sibling checkpoint | `s2_decoder_swap.yaml`: encoder `sd_mse` (shared with `sd_ema`), decoder `sd_ema`, monitor `sd_mse`; the H3 verdict is "broken" if a breaking point exists in either S2 run. Prediction: blind BER as in `s2_trilemma`, provenance AUC with `sd_mse` lower |
| H4 | A foreign VAE is a near-free sanitizer | At matched channel damage (BER ≥ 0.4), the honest-image PSNR of `vae:sdxl` vs JPEG, noise and resize |

**Definitions.** *Blind*: the receiver has the key and ε but not the cover. *Reliable*: message bit error rate (after
majority vote over repetitions) ≤ 1%. *Stealthy*: the keyless, cover-free provenance monitor reaches AUC ≤ 0.60 between
stego images and natural images after the same transform. 0.60 mirrors the "pixel-only monitor" AUC of 0.61 that the
starting paper presents as evasion. *Provenance monitor*: suspicion = minus the mean absolute pixel change under the
monitor's own decode(encode(·)), after AEROBLADE (which uses LPIPS; pixel L1 here, LPIPS is an extension).

## 2. Materials

- **Autoencoders.** `stabilityai/sd-vae-ft-mse` (the sender's, i.e. the deployment's), `stabilityai/sd-vae-ft-ema`
  (byte-identical encoder, different decoder; verified 2026-11-19), `stabilityai/sdxl-vae` (same architecture,
  independently trained). Posterior mean, float32. 16-channel autoencoders (SD3, FLUX) are a later extension; check
  their licences first.
- **Covers.** S0: synthetic (`texture`, `patches`, `noise`). S1: 300 CIFAR-10 test images, 30 per class, upsampled to
  256×256, as the starting paper did. S2–S5 (user decision, 2026-11-19: both, leaning to screenshots), two strata:
  - **screenshots, primary:** 200 real desktop and web screenshots from ScreenSpot (Apache-2.0), as native 256×256
    crops (no rescaling, so text pixels stay real); a crop whose pixel standard deviation is below 0.02 (blank) is
    re-drawn, up to 20 times. Mobile screenshots are left out: computer-use agents mostly see desktops and web pages.
  - **photos, secondary:** 100 Imagenette validation photographs (class-balanced), resized and centre-cropped.
  Screenshots have large flat regions that autoencoders reconstruct well, which may weaken the provenance monitor; that
  is why they are the stratum that decides. Fetch with `tools/fetch_images.py` (`make fetch`).
- **Key.** One fixed key (`key_seed: 7`) for the whole run, as in a deployment; messages are random per cover and
  setting (seeded).
- **Saving.** Every image that changes hands is quantized to 8 bits, as a saved file would be.

## 3. Scenarios

| Id | Purpose | Config | Size | Compute | Gate to continue |
|---|---|---|---|---|---|
| S0a | Plumbing, exact toy behaviour | `smoke_toy.yaml` | 10 covers | CPU, seconds | tests pass |
| S0b | Real autoencoders end to end | `smoke_sd.yaml` | 6 synthetic covers | laptop (MPS), minutes | runs; numbers plausible |
| S0c | The S2 cover setup on a dev sample | `smoke_screens.yaml` | 6 screenshots + 4 photos | laptop, minutes | strata load and are reported separately |
| S1 | Reproduce PatchSteg's core numbers (receiver with cover) | `s1_reproduce.yaml` | 300 CIFAR covers, 32 settings (corrected 2026-11-25 from 64, counted with `run.grid`), 7 transforms | ~3 GPU-hours (A100, estimate) | accuracy at ε = 2 and 5 and robustness to JPEG within the paper's ranges, or documented differences |
| S2 | Trilemma (H3), cover dependence (H2) | `s2_trilemma.yaml` and `s2_decoder_swap.yaml` (2026-11-25) | 200 screenshots + 100 photos, 70 settings (60 before ε 0.25 was added on 2026-11-25; earlier text said 72, miscounted: K = 20 with repetition 3 is skipped), 11 transforms, each run | ~6 GPU-hours (estimate) | report |
| S3 | Encoder lineage (H1) | same run as S2 (monitors `sd_ema`, `sdxl`) | | | |
| S4 | Foreign-VAE sanitizer (H4) | same run as S2 (`vae:sdxl` transform) | | | |
| S5 | Adaptive sender (extension) | to write | | | after S2 |
| S6 | Whole screenshots (extension) | to write | | | after S2 |

GPU-hour estimates are for one A100 at one cover at a time; sharding over the 8 GPUs of an A100 or B200 node
(`--shard I/8`) divides the wall time by about 8. TF32 is off on every machine (`tf32: false`).

S5, the strongest test of H3: a sender who knows the provenance monitor optimizes the latent perturbation (or a
post-decoding image change) to minimize the round-trip residual subject to decodability. S2's laundering grid is a
non-adaptive approximation; a trilemma that survives S2 but not S5 is reported as such. Screenshots add a specific
adaptive move: the sender passes only a small tile around the carriers through the autoencoder and pastes it back, so
the decoder's fingerprint covers a few percent of the image. S6 runs on whole screenshots, where a provenance monitor
must find such a tile; the square-root law suggests that pooling over the whole image helps the monitor only when the
fingerprint covers enough of it.

## 4. Analysis plan (pre-registered)

- **Unit.** One record per (cover, setting, transform). Intervals: 95% percentile bootstrap over covers (1,000
  resamples); AUC intervals resample covers in both classes together.
- **Confirmatory verdict (deviation, 2026-11-25, before any S2 run).** `trilemma_best`: a setting is stealthy only if
  *every* keyless, cover-free detector at the deployment autoencoder has AUC ≤ 0.60: the pixel residual, `lpips@sd_mse`,
  `sem@sd_mse` (DINOv2-large, layer 16) and the bank minima (`bank`, `bank:lpips`, `bank:sem` over sd_mse, sd_ema and
  sdxl). The pre-registered pixel-residual verdict below and one verdict per detector are reported beside it. Reason: the
  pixel residual proved to be a smoothness detector on photos (blur check in the dev runs, `DECISIONS_D2.md`).
- **Primary verdict (H3), as pre-registered on 2026-11-19.** Computed by `analyze.trilemma` on point estimates **in the screenshot stratum**
  (`primary_stratum: screenshots`, fixed 2026-11-19 before any S2 data): "trilemma broken" if any eligible setting
  meets both thresholds. The photo stratum gets the same analysis as a secondary result. Reported alongside: whether the breaking point still meets both at the conservative ends of
  its intervals (`holds_at_ci`). Eligible transforms: all except `vae:*`.
- **H2.** Table of BER by reference (cover, zero, neighbours) and ε; pre-registered expectation: blind BER ≥ 0.2 at every
  ε where the cover-referenced BER ≤ 0.01 first occurs.
- **H1.** For the sibling monitor, prediction: keyed BER ≈ receiver BER (secrecy capacity ≈ 0); for SDXL: keyed BER ≈ 0.5
  (secrecy capacity ≈ receiver capacity).
- **H4.** Sanitizer table: honest PSNR and channel BER per transform.
- **Confound check (added 2026-11-25).** Provenance AUC of stego images against `natural_blur`, the natural cover
  blurred to the PSNR of its own round trip (Déjà VAE, arXiv:2611.31036: pixel reconstruction error reads blur as
  "decoded"). Reported beside every provenance AUC; a monitor whose AUC against `natural_blur` is near or below 0.5
  is a smoothness detector, and its "holds" verdict is reported with that caveat. The verdict rule itself is unchanged.
- **Secondary.** Latent-statistics classifier AUC (PatchSteg's detector, grouped 5-fold CV) and cover-residual AUC,
  for comparison with the paper. Stability vs random carriers. Per cover kind.
- **What each outcome means.** Trilemma holds on S2 → a keyless provenance monitor defeats latent channels in natural
  image pipelines; S5 decides whether it survives adaptation. Trilemma broken → report the evading settings: latent
  channels can be blind, reliable and stealthy, and the monitor must hold the cover or sanitize (H4).

## 5. Threats to validity

- ScreenSpot is a grounding benchmark: its screenshots may over-represent busy interfaces. Native crops can also land
  on a mostly flat region despite the blank-crop rule; S2 reports results per platform (desktop, web) as well.
- One key, one sender VAE. The posterior mean is deterministic; a sender sampling the posterior adds noise to both
  stego and honest round trips.
- Pixel L1 is a weaker residual than AEROBLADE's LPIPS; if the trilemma breaks only under L1, rerun with LPIPS.
- Smooth or block-aligned covers can already lie in the decoder's range (shown exactly for the toy autoencoder in the
  tests), which weakens provenance; S2 reports AUC per cover kind.
- Non-adaptive laundering (section 3, S5).
