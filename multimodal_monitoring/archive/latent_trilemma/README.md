# latent_trilemma

> **Parked on 2026-11-26** (`../../docs/DECISIONS_D2.md`). Code, tests and dev results are kept; no runs are planned.
> The active D2 project is `../preprocessing_gap/`.

Can a latent-space covert channel between AI agents be **blind** (no cover needed to decode), **reliable** (≤1% message
errors) and **stealthy** (invisible to a keyless provenance monitor) at the same time? Hypothesis H3 says no: pick two.
The same runs test H1 (sharing an encoder is sharing a key), H2 (decoding needs the cover) and H4 (an unrelated
autoencoder sanitizes the channel). Design: `EXPERIMENTS.md`. Context: `../../docs/D2_MULTIMODAL.md`.

## What is in the code

| Module | Contents |
|---|---|
| `vae.py` | Stable Diffusion autoencoders via diffusers, and a linear toy autoencoder for exact, offline tests |
| `channel.py` | PatchSteg's channel reimplemented from the paper: key, carriers (random or stability-selected), embed, receive with the cover or blind (zero or neighbour reference) |
| `detectors.py` | Keyless monitors: round-trip residual (provenance, after AEROBLADE), PatchSteg's latent-statistics classifier, cover residual |
| `transforms.py` | What happens in transit: JPEG, noise, resize, a round trip through another autoencoder; 8-bit saving |
| `images.py` | Covers: synthetic, a folder of images, or CIFAR-10 |
| `run.py`, `analyze.py` | The scenario grid, records, bootstrap intervals, the trilemma verdict and the report |

## Run

From this folder, with the environment from `../../README.md`:

```bash
python -m pytest -q                                               # 29 tests, offline
python -m latent_trilemma.run --config configs/smoke_toy.yaml     # S0a, seconds
python -m latent_trilemma.run --config configs/smoke_sd.yaml      # S0b, real autoencoders, minutes on MPS/GPU
python -m latent_trilemma.analyze --run results/smoke_sd           # rebuild the report from saved records
```

## Status (2026-11-19)

- Verified: the SD-VAE-MSE and SD-VAE-EMA encoders are byte-identical; SDXL's shares no tensor with them.
- Run: tests; S0a; S0b on 6 synthetic covers (laptop, Apple MPS, about 6.5 minutes). S0b is a plumbing check, but its
  directions already challenge H1, H2 and H4 (see `../../docs/DECISIONS_D2.md`).
- Also run: S0c (`smoke_screens`), the S2 cover setup on 6 real screenshots and 4 photos.
- Not run: S1 (reproduction), S2–S6. Experiments run on the group's servers; this laptop is for development.
