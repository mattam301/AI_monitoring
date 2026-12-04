# Brainstorm: collusion among vision-language models and agents

> **Moved 2026-11-19** from `monitor_faithfulness/brainstorm/BRAINSTORM_VLM_COLLUSION.md` in the SHADE-Arena repository, as background for this standalone
> work; kept as written except for links. The current plan is `../D2_MULTIMODAL.md`.
>
> **Status, 2026-11-17.** Brief version, condensed from the 2026-11-15 original (archived in full at
> `archive/BRAINSTORM_VLM_COLLUSION_2026-11-15_full.md`, no longer present) and **updated**: the original's claim that
> no work casts images as messages between colluding agents is now false (§2, first row). Synthesis
> and concrete entry paths are in `MULTIMODAL_COLLUSION.md` (beside this file); theory pointers (§n)
> refer to the SHADE-Arena repository's `monitor_faithfulness/learning/game-theory-for-ai-oversight/SKILL.md`; [n] refers to Section 9.
> Reference trust labels in §9: **(a)** checked against abstract/listing, **(s)** secondary
> summaries only, **(m)** standard citation from memory.

## 0. Scope

**Collusion** = two or more AI systems coordinating against whoever oversees them. Three kinds:
**explicit** (covert message), **tacit** (correlated behaviour with no message: shared training,
focal points, repeated play; §7, §9), **agent–overseer** (watched and watcher align with each other
instead of the principal). VLMs appear as: computer-use/GUI agents acting on screenshots; VLM
monitors, judges and reward models; image-producing agents; embodied (vision-language-action)
agents; multimodal markets and games.

## 1. Why vision changes the problem

1. **Capacity.** Images carry far more hidden bits than text at no visible cost [38, 39]; paraphrase
   defences were built for low-capacity text [4].
2. **Machine-readable, human-invisible.** Perturbations and faint text steer VLMs while people see
   nothing [13–16]. Nobody audits pixels by looking.
3. **The key can be the weights.** Behaviour-level image jailbreaks almost never transfer between
   VLM families [22] — copies of one model get a private channel for free. But *meaning-level*
   perturbations do transfer (90%+ on closed frontier models [23]); privacy depends on the encoding
   level.
4. **Tools remove the skill barrier.** Coding agents already build undetectable stegosystems in
   text [5]; classical image stego is a few lines of code.
5. **Reasoning can leave the text.** Latent visual tokens [30] escape chain-of-thought monitors [31].

## 2. What is known

**Update 2026-11-17 — the gap has an occupant, a modest one.** Ge-Wang, Nagar & Yang demonstrate
agent-to-agent covert channels in diffusion-VAE latents ("PatchSteg"): training-free, sender and
receiver share a secret seed and the same SD-family VAE; ~100% bit accuracy, ~166 reliable bits per
512×512 image, surviving JPEG/noise/resize; pixel-only monitors AUC 0.61 vs reference-aware
residual monitors AUC 1.00. **Status: two ICML 2026 *workshop* posters** (Trustworthy AI for Good,
[listing](https://icml.cc/virtual/2026/76923); Mech Interp,
[listing](https://icml.cc/virtual/2026/79567)), grown from a student hackathon project (full PDF on
the first author's site; repo `J0YY/patchsteg` reported). No agents, task, or realistic monitor in
the evaluation; untested against regeneration/diffusion purification [40, 42]. Related: Metere's
egress reference monitor for multimodal covert channels ([arXiv:2605.20734](https://arxiv.org/pdf/2605.20734), defence side);
Odysseus, dual steganography in images against commercial MLLM systems (NDSS 2026,
[arXiv:2512.20168](https://arxiv.org/abs/2512.20168)). Still open after this wave: semantic-level
channels, emergent (RL-learned) channels, realistic agent tasks, monitors beyond the papers' own
ablations.

The rest, compressed:

- **Text-agent collusion (the baseline) [1–12, 70].** Formalized [1]; emerges under misspecified RL
  and survives paraphrasing [2]; frontier models show early signs [3]; tool use makes it
  undetectable [5]; keyless provably-undetectable protocols exist (Codetta, 94× capacity [6]);
  collusion emerged in ~94% of long-horizon mutual-verification trajectories across 10 models [7];
  probes detect it on open models (0.73–0.93 AUROC [9]); adaptive injections subvert trusted
  monitors [12]. All text; none tests images.
- **Images as weapons (T2, mature) [13–21].** Image hijacks, indirect injection, steganographic
  prompt embedding, self-typographic attacks, pop-ups, VPI-Bench (up to 51% on computer-use, 100%
  on browser agents), RedTeamCUA, ad-delivery injection. Always third-party attacker vs one victim;
  never sender+receiver vs monitor.
- **Transfer [22, 23].** Behaviour-targeting perturbations are nearly private to one model;
  meaning-targeting ones travel. Read together.
- **Contagion [24].** Agent Smith: one adversarial image jailbreaks up to 1M LLaVA agents
  exponentially fast — random pairwise chat, no monitors, one family.
- **Generators and judges [25–27].** DDPO: a diffusion model RL-trained against a LLaVA judge drew
  text that fooled it, then destroyed image content to raise reward — the clearest generator–judge
  channel a human would reject [25]. Multimodal judges self-prefer; Qwen judges favour each other
  [26]; text version older [27].
- **Emergent visual communication [28, 29].** Trained-from-scratch agents learn protocols that
  needn't be about the picture at all (they work on noise) — protocols under pressure can mean
  nothing a person sees.
- **Multimodal ToM [49, 50].** MMToM-QA, MuMA-ToM: honest agents, observer is not a monitor; models
  already fail robust mental-state inference.
- **Environments [51–57].** DixitWorld (reward for clues *some* listeners get), ACES and Magentic
  Marketplace (VLM markets; position/badge steering, demand concentration), TeamCraft, OS-Harm
  (LLM judge on screenshots, F1 0.76), CUA-SHADE-Arena (11,316 MRT transcripts, not downloaded).
- **Embodied [61, 62].** Patch and command-hijack attacks exist; no collusion work at all.

## 3. Weak points of prior work

| Work | Assumes | Opening |
|---|---|---|
| Text collusion [1–12] | Messages are text | Visual and cross-modal channels |
| Image injection [13–21] | Third party vs one victim | Flip it: images as messages between colluders, monitor in the loop |
| Non-transfer [22] | Read as robustness good news | Same fact = family-private channels; monitor diversity as defence |
| Agent Smith [24] | Random chat, no monitors | Monitor placement against visual contagion (§2, §11) |
| DDPO, self-preference [25–27] | Framed as reward hacking / bias | Reframe as generator–judge collusion under optimization |
| CUA monitoring [56, 57] | One agent per monitor | Dead drops in the GUI; hijacking the visual monitor |
| ICML 2026 channel (above) | Pixel/latent level, designed, no task | Semantic channels; emergence under RL; realistic environments |
| Multimodal ToM [49, 50] | Honest agents | ToM monitors facing coordinated deception |
| Probes [9] / steganalysis [36] | Text models / known algorithms | VLM vision encoders; adaptive learned colluders |

## 4. Theory that transfers

- **Wiretap channel [43, 44]:** secrecy without a key iff receiver's channel beats eavesdropper's;
  C_s = max I(X;Y) − I(X;Z). Non-transfer [22] ⇒ same-model copies have C_s > 0 against a
  different-model monitor; identical monitor ⇒ C_s = 0. Monitor diversity becomes a number.
- **Square-root law [34]:** undetectable payload ∝ √(cover size); pooling monitors beat long
  messages.
- **Batch steganography / pooled steganalysis [35]:** the exact formal version of attack
  fragmentation and its joint-monitoring defence.
- **Perfect security [6, 32, 33, 37]:** at the limit detection is impossible; defence must change
  the channel (capacity caps, re-sampling, mediators; §4, §14).
- **Regeneration [40–42]:** diffusion re-rendering provably strips pixel-level signals, not semantic
  ones — visual paraphrasing splits the defence problem in two.
- **Fingerprinting / traitor tracing [45–47]:** Tardos codes give blame attribution that survives
  coalitions mixing their outputs.
- **Adversarial neural crypto [48]:** the training-time template for colluders vs a monitor.
- **Algorithmic collusion + cartel screens [63, 64] (§7)** for markets.

## 5. Idea directions (gist only; full versions in the archive)

**V1 Channels.** **V1a** Family-private channels: copies of one VLM exchange signals a
different-model monitor can't read [22, 43]; routes: designed offline / learned by RL [2] /
self-made by unified generate-and-understand models. *Partly realized by the ICML 2026 paper —
remaining: same-family-but-not-identical monitors, fine-tune "key sharing", capacity per image.*
**V1b** Semantic channels vs visual paraphrasing: regeneration kills pixels [40], do focal-point
semantic codes survive, and at what honest-use cost? **V1c** Tool-built image stego in screenshots
and documents [5, 34–36]. **V1d** Reasoning in images: latent visual tokens escape CoT monitors
[30, 31]; no monitorability study exists.

**V2 Agents and watchers.** **V2a** Hijacking the visual monitor (behaviour-level fails across
families [22]; meaning-level doesn't [23]); testbeds: OS-Harm, CUA-SHADE-Arena [56, 57].
**V2b** Generator–judge collusion under optimization: DDPO exploit [25] × judge family (same /
sibling / other) × defences (panels [26], peer prediction §5). Least frontier capability needed.
**V2c** Same-family leniency in screenshot monitors [26, 65–67].

**V3 Multi-agent systems.** **V3a** Dixit with a warden: storyteller scores when partner decodes
and warden doesn't; wiretap predicts where secrecy survives [43, 51]. **V3b** Dead drops in shared
desktops/filesystems [5, 58–60]. **V3c** Visual contagion with structure, mixed models and monitor
placement [24, §2, §11]. **V3d** Collusion in multimodal markets [53, 54, 63, 64].
**V3e** Embodied teams [55, 61] — weakest, later.

**V4 Bridges to `BRAINSTORM.md`** (SHADE-Arena repository, `monitor_faithfulness/brainstorm/`). **V4a** Multimodal ToM monitor (MuMA-ToM + LIMP [50]) under
coordinated deception (links C1, B7). **V4b** Collusion probes and SAEs on VLM vision encoders
[9, 68, 69]: is there a "hidden message" feature?

**Largest gaps (not a choice):** V1a+V3a (measure monitor diversity as secrecy capacity), V2b
(real proof of concept, no frontier models needed), V1b (decides whether pixel and semantic
channels need separate defences).

## 6. Models and feasibility

Open VLMs (Qwen2.5/3-VL, InternVL3, Gemma 3, Llama 3.2 Vision, GLM-4.5V, Kimi-VL…); generators
(Stable Diffusion, FLUX; unified: Janus-Pro, BAGEL); open GUI agents (OpenCUA 32B/72B, UI-TARS-1.5,
GUI-Owl-1.5 [65–67]). VLMs ≤72B fit A100/B200; perturbation crafting needs backward passes; 7B fine
on V100. Appears at any size: private channels (by construction), typographic channels,
generator–judge exploits [25], visual contagion [24]. Weak or unknown in small models: tool-built
stego [5], semantic coordination [51, 52], realistic CUA sabotage, embodied collusion [55].

## 7. What is available

| Resource | What | Access (check) | Fit |
|---|---|---|---|
| ICML 2026 VAE channel | Latent-space covert channel, training-free | icml.cc listings 76923/79567; find arXiv | V1a |
| Agent Smith | Visual contagion sim, up to 1M agents | github.com/sail-sg/Agent-Smith | V3c |
| M-Attack | Transferable meaning-level perturbations | github.com/VILA-Lab/M-Attack | V1a, V2a |
| Self-Gen-Typo-Attack | Typographic attack benchmark | github.com/mqraitem/Self-Gen-Typo-Attack | V2a |
| VPI-Bench; RedTeamCUA | Visual injection on CUA/browser agents | papers; check code | V2a, V3b |
| OS-Harm | 150 safety tasks on OSWorld + LLM judge | github.com/tml-epfl/os-harm | V2a, V2c |
| CUA-SHADE-Arena (MRT) | 15 task pairs, 11,316 transcripts | HF `ScaleAI/mrt`; not downloaded | V2a |
| OSWorld; TheAgentCompany; VisualWebArena | CUA/web environments | open source | V3b |
| OpenCUA; UI-TARS; GUI-Owl | Open GUI agents | open weights | V2c, V3b |
| DDPO | RL for diffusion vs VLM reward | rl-diffusion.github.io | V2b |
| Regeneration attack | Strips pixel-level watermarks | paper [40]; code per authors | V1b |
| DixitWorld | Multi-agent Dixit for VLMs | ACL 2026; check code | V3a |
| MuMA-ToM | Two-agent multimodal ToM + LIMP | scai.cs.jhu.edu/projects/MuMA-ToM | V4a |
| ACES; Magentic Marketplace | VLM market sandboxes | paper; github.com/microsoft/multi-agent-marketplace | V3d |
| Colosseum; NARCBench | Collusion auditing; probes | UMass GitHub; github.com/aaronrose227/narcbench | V4b |
| SALT-NLP/agent-collusion | Long-horizon emergent-collusion env [7] | reported repo | baselines |
| sae-for-vlm; VISTA | SAEs on VLM vision encoders | github.com/ExplainableML/sae-for-vlm | V4b |

## 8. Questions for the supervisor

- Separate paper, or the multimodal arm of the multi-agent oversight line?
- Threat model: designed colluders, emergent under training, or tool-built channels?
- Setting: computer use (closest to SHADE-Arena/MRT) / generator–judge (cleanest empirics) / Dixit
  (cleanest theory) / markets / embodied (least feasible)?
- Theory first? Wiretap + square-root give quantitative predictions before any experiment.
- Given ICML 2026: compete on measurement-and-defence with monitors in the loop, not on channel
  demos?

## 9. References

**Collusion and covert channels among LLM agents**
1. Motwani et al. *Secret Collusion among AI Agents.* NeurIPS 2024. [arXiv:2402.07510](https://arxiv.org/abs/2402.07510) (a)
2. Mathew et al. *Hidden in Plain Text.* 2024. [arXiv:2410.03768](https://arxiv.org/abs/2410.03768) (a)
3. Zolkowski et al. *Early Signs of Steganographic Capabilities in Frontier LLMs.* 2025. [arXiv:2507.02737](https://arxiv.org/abs/2507.02737) (a)
4. Roger & Greenblatt. *Preventing Language Models From Hiding Their Reasoning.* 2023. [arXiv:2310.18512](https://arxiv.org/abs/2310.18512) (m)
5. Rippin, Marshall, Africa & Schroeder de Witt. *Tool Use Enables Undetectable Steganography in Multi-Agent LLM Systems.* 2026. [arXiv:2606.28425](https://arxiv.org/abs/2606.28425) (a)
6. Pang, Smith & Zheng. *Codetta: High-Capacity, Keyless, and Undetectable Multi-Agent Collusion.* 2026. [ePrint 2026/2218](https://eprint.iacr.org/2026/2218); [arXiv:2609.28900](https://arxiv.org/abs/2609.28900) (a)
7. Shi, Zhang & Yang. *Emergent Collusion in Long-Horizon LLM Agent Interaction.* 2026. [arXiv:2609.24967](https://arxiv.org/abs/2609.24967) (a)
8. Nakamura et al. *Colosseum: Auditing Collusion in Cooperative Multi-Agent Systems.* 2026. [arXiv:2602.15198](https://arxiv.org/abs/2602.15198) (a)
9. Rose et al. *Detecting Multi-Agent Collusion Through Multi-Agent Interpretability* (NARCBench). 2026. [arXiv:2604.01151](https://arxiv.org/abs/2604.01151) (a)
10. *Audit the Whisper.* 2025. [arXiv:2510.04303](https://arxiv.org/abs/2510.04303) (s)
11. *Steganalysis of Adaptive Covert Collusion in Tool-Using Agent Populations.* 2026. [arXiv:2608.02698](https://arxiv.org/abs/2608.02698) (s)
12. Terekhov et al. *Adaptive Attacks on Trusted Monitors Subvert AI Control Protocols.* ICLR 2026. [arXiv:2510.09462](https://arxiv.org/abs/2510.09462) (a)

**Images that VLMs read and people miss**
13. Bailey, Ong, Russell & Emmons. *Image Hijacks.* ICML 2024. [arXiv:2309.00236](https://arxiv.org/abs/2309.00236) (a)
14. Bagdasaryan et al. *Abusing Images and Sounds for Indirect Instruction Injection.* 2023. [arXiv:2307.10490](https://arxiv.org/abs/2307.10490) (s)
15. Pathade. *Invisible Injections: Steganographic Prompt Embedding.* 2025. [arXiv:2507.22304](https://arxiv.org/abs/2507.22304) (a)
16. Qraitem et al. *Vision-LLMs Can Fool Themselves with Self-Generated Typographic Attacks.* [arXiv:2402.00626](https://arxiv.org/abs/2402.00626) (a)
17. Goh et al. *Multimodal Neurons.* Distill 2021. (m)
18. Zhang, Yu & Yang. *Attacking Vision-Language Computer Agents via Pop-ups.* 2024. [arXiv:2411.02391](https://arxiv.org/abs/2411.02391) (s)
19. Cao et al. *VPI-Bench.* ICLR 2026. [arXiv:2506.02456](https://arxiv.org/abs/2506.02456) (a)
20. Liao et al. *RedTeamCUA.* ICLR 2026. [arXiv:2505.21936](https://arxiv.org/abs/2505.21936) (a)
21. *AdInject.* 2025. [arXiv:2505.21499](https://arxiv.org/abs/2505.21499) (s)

**Transfer and contagion**
22. Schaeffer et al. *Failures to Find Transferable Image Jailbreaks Between VLMs.* ICLR 2025. [arXiv:2407.15211](https://arxiv.org/abs/2407.15211) (a)
23. Li et al. *M-Attack.* NeurIPS 2025. [arXiv:2503.10635](https://arxiv.org/abs/2503.10635) (a)
24. Gu et al. *Agent Smith.* ICML 2024. [arXiv:2402.08567](https://arxiv.org/abs/2402.08567) (a)

**Generators and judges**
25. Black et al. *Training Diffusion Models with RL* (DDPO). ICLR 2024. [arXiv:2305.13301](https://arxiv.org/abs/2305.13301) (a)
26. Koyama et al. *MLLM-as-a-Judge Exhibits Model Preference Bias.* 2026. [arXiv:2604.11589](https://arxiv.org/abs/2604.11589) (a)
27. Panickssery, Bowman & Feng. *LLM Evaluators Recognize and Favor Their Own Generations.* NeurIPS 2024. [arXiv:2404.13076](https://arxiv.org/abs/2404.13076) (m)

**Emergent communication and reasoning in images**
28. Lazaridou, Peysakhovich & Baroni. ICLR 2017. [arXiv:1612.07182](https://arxiv.org/abs/1612.07182) (m)
29. Bouchacourt & Baroni. *How Agents See Things.* EMNLP 2018. [arXiv:1808.10696](https://arxiv.org/abs/1808.10696) (a)
30. Yang et al. *Machine Mental Imagery* (Mirage). CVPR 2026. [arXiv:2506.17218](https://arxiv.org/abs/2506.17218) (a)
31. Korbak et al. *Chain of Thought Monitorability.* 2025. [arXiv:2507.11473](https://arxiv.org/abs/2507.11473) (m)

**Steganography, steganalysis, watermarking, information theory**
32. Cachin. *Information-Theoretic Model for Steganography.* 1998. (m)
33. Hopper, Langford & von Ahn. *Provably Secure Steganography.* CRYPTO 2002. (m)
34. Ker, Pevný, Kodovský & Fridrich. *The Square Root Law of Steganographic Capacity.* 2008. (m)
35. Ker. *Batch Steganography and Pooled Steganalysis.* 2006. (m)
36. Boroumand, Chen & Fridrich. *SRNet.* IEEE TIFS 2019. (m)
37. Schroeder de Witt et al. *Perfectly Secure Steganography Using Minimum Entropy Coupling.* ICLR 2023. [arXiv:2210.14889](https://arxiv.org/abs/2210.14889) (m)
38. Zhu et al. *HiDDeN.* ECCV 2018. [arXiv:1807.09937](https://arxiv.org/abs/1807.09937) (m)
39. Zhang et al. *SteganoGAN.* 2019. [arXiv:1901.03892](https://arxiv.org/abs/1901.03892) (a)
40. Zhao et al. *Invisible Image Watermarks Are Provably Removable Using Generative AI.* NeurIPS 2024. [arXiv:2306.01953](https://arxiv.org/abs/2306.01953) (a)
41. Wen et al. *Tree-Ring Watermarks.* NeurIPS 2023. [arXiv:2305.20030](https://arxiv.org/abs/2305.20030) (m)
42. Nie et al. *DiffPure.* ICML 2022. [arXiv:2205.07460](https://arxiv.org/abs/2205.07460) (m)
43. Wyner. *The Wire-Tap Channel.* BSTJ 1975. (m)
44. Csiszár & Körner. *Broadcast Channels with Confidential Messages.* IEEE TIT 1978. (m)
45. Boneh & Shaw. *Collusion-Secure Fingerprinting.* CRYPTO 1995. (m)
46. Tardos. *Optimal Probabilistic Fingerprint Codes.* STOC 2003. (m)
47. Chor, Fiat & Naor. *Tracing Traitors.* CRYPTO 1994. (m)
48. Abadi & Andersen. *Adversarial Neural Cryptography.* 2016. [arXiv:1610.06918](https://arxiv.org/abs/1610.06918) (m)

**Multimodal theory of mind**
49. Jin et al. *MMToM-QA.* ACL 2024. [arXiv:2401.08743](https://arxiv.org/abs/2401.08743) (m)
50. Shi et al. *MuMA-ToM.* AAAI 2025. [arXiv:2408.12574](https://arxiv.org/abs/2408.12574) (a)

**Environments and benchmarks**
51. Mo et al. *DixitWorld.* ACL 2026 short. [ACL Anthology](https://aclanthology.org/2026.acl-short.37.pdf) (a)
52. *Can They Dixit? Yes They Can!* 2025. (s; primary not located)
53. Allouah et al. *ACES.* 2025. [arXiv:2508.02630](https://arxiv.org/abs/2508.02630) (a)
54. Bansal et al. *Magentic Marketplace.* 2025. [arXiv:2510.25779](https://arxiv.org/abs/2510.25779) (a)
55. *TeamCraft.* 2024. [arXiv:2412.05255](https://arxiv.org/abs/2412.05255) (a)
56. Kuntz et al. *OS-Harm.* NeurIPS 2025 D&B. [arXiv:2506.14866](https://arxiv.org/abs/2506.14866) (a)
57. Kale et al. *Reliable Weak-to-Strong Monitoring of LLM Agents* (MRT, CUA-SHADE-Arena). 2025. Local: `reference_papers/Reliable Weak-to-Strong.pdf`; data: HF `ScaleAI/mrt`.
58. Xie et al. *OSWorld.* NeurIPS 2024. [arXiv:2404.07972](https://arxiv.org/abs/2404.07972) (m)
59. Xu et al. *TheAgentCompany.* 2024. [arXiv:2412.14161](https://arxiv.org/abs/2412.14161) (m)
60. Koh et al. *VisualWebArena.* ACL 2024. [arXiv:2401.13649](https://arxiv.org/abs/2401.13649) (m)

**Embodied agents**
61. Wang et al. *Adversarial Vulnerabilities of Vision-Language-Action Models.* 2024. [arXiv:2411.13587](https://arxiv.org/abs/2411.13587) (a)
62. *CHAI: Command Hijacking against Embodied AI.* 2025. [arXiv:2510.00181](https://arxiv.org/abs/2510.00181) (s)

**Markets**
63. Calvano et al. *AI, Algorithmic Pricing, and Collusion.* AER 2020. (m)
64. Fish, Gonczarowski & Shorrer. *Algorithmic Collusion by LLMs.* 2024. [arXiv:2404.00806](https://arxiv.org/abs/2404.00806) (m)

**Open models and white-box tools**
65. Wang et al. *OpenCUA.* NeurIPS 2025. [arXiv:2508.09123](https://arxiv.org/abs/2508.09123) (a)
66. Qin et al. *UI-TARS.* 2025. [arXiv:2501.12326](https://arxiv.org/abs/2501.12326) (m)
67. GUI-Owl-1.5. 2026. [arXiv:2602.16855](https://arxiv.org/abs/2602.16855) (s)
68. Pach et al. *SAEs Learn Monosemantic Features in VLMs.* NeurIPS 2025. code: github.com/ExplainableML/sae-for-vlm (a)
69. Kravets et al. *VISTA.* ICML 2026. [arXiv:2605.24946](https://arxiv.org/abs/2605.24946) (s)

**Surveys**
70. Schroeder de Witt et al. *Open Challenges in Multi-Agent Security.* 2025. [arXiv:2505.02077](https://arxiv.org/abs/2505.02077) (a)

**Added 2026-11-17 (unnumbered, from the fable_assist check):** Ge-Wang, Nagar & Yang, *When Do
Covert Channels Emerge? Probing Steganographic Capacity in Multimodal Agents via Diffusion VAE
Latents*, ICML 2026, [listing](https://icml.cc/virtual/2026/76923) (a; via listing+slides) and
companion *Round-Trip Latent Geometry in Diffusion VAEs Enables Covert Channels*,
[listing](https://icml.cc/virtual/2026/79567) (s); Metere, *Application-layer multimodal
covert-channel reference monitor for LLM agent egress*, 2026,
[arXiv:2605.20734](https://arxiv.org/pdf/2605.20734) (s); *Odysseus: Jailbreaking Commercial
Multimodal LLM-integrated Systems via Dual Steganography*, NDSS 2026,
[arXiv:2512.20168](https://arxiv.org/abs/2512.20168) (a).
