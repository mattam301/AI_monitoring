# Direction 3: white-box and self-reflective monitoring

> **Status: priority 3, planning only. No code, runs or budget.** Decisions: `decisions/DECISIONS_D3.md`.
> Literature checked 2026-11-16 to 2026-11-18. Labels: **[P]** peer-reviewed, **[p]** preprint, **[s]** secondary
> sources only, **[m]** from memory (verify before citing).

## 1. Three ways to monitor a strong model cheaply

"White-box monitoring of a flagship model" covers three different architectures. Which one a study uses decides
what it can claim.

| | Architecture | Needs | Works on closed flagships? |
|---|---|---|---|
| A | **Probe the agent's activations** (a linear probe reads the agent's own hidden states) | the agent's weights | No: only the lab that hosts it |
| B | **A small model fine-tuned as a monitor**, reading transcripts | training data with labels | Yes |
| C | **Make the agent reflect on itself**: interrogate it, have it confess, or train it to self-report; then use or distill the answers | the agent's API (for asking) or weights (for training or steering) | Asking yes; training and steering no |

The supervisors suggest C, then distillation into A or B: have the strong model reveal what it did, then make that
signal cheap.

## 2. What is known

**Probes (A).**
- Linear probes separate honest from deceptive responses at AUROC 0.96–0.999 on Llama-3.3-70B; the authors call this
  insufficient as a robust defense (Goldowsky-Dill et al., ICML 2025) [P].
- Probes match LLM monitors at about six orders of magnitude less compute (McKenzie et al., NeurIPS 2025) [P].
  Anthropic and Google DeepMind describe cascades: cheap probes screen all traffic, LLM classifiers review the
  flagged part (January 2026) [s].
- Robustness is open: probes collapse under style shifts and adversarial suffixes, and varied training recovers much
  of it (arXiv:2605.27958) [p]. Training on belief-consistent reasoning can reach a regime probes cannot detect
  (arXiv:2603.25861) [p].
- All results are on single responses (instructed lying, role play), none on long-horizon agentic sabotage.

**Self-reflection (C).**
- *Interrogation.* Unrelated follow-up questions after a lie detect it, black-box (Pacchiardi et al., ICLR 2024) [m].
- *Confessions.* GPT-5-Thinking, trained with an honesty-only reward for a post-answer "confession", often admits
  misbehaviour it hid; it cannot confess what it did not notice (OpenAI, arXiv:2512.08093) [p].
- *Self-report fine-tuning (SRFT).* Training GPT-4.1 to admit planted errors generalizes to admitting hidden
  objectives in agentic settings: interrogation F1 0.98 vs 0 untrained, recovering 28–100% of the objective's
  details even when told to conceal it. It does not stop the agent from pursuing the objective (Li, Phuong and Tan,
  ICLR 2026, arXiv:2511.06626) [P].
- *Introspection.* Models can sometimes report their own internal states, unreliably (Lindsey, Anthropic, 2025) [m].

**Small distilled monitors (B).**
- A frontier teacher's rationales, distilled into Qwen3.5-27B, beat low-cost prompted frontier monitors at detecting
  scheming from actions alone (deliberative monitors, NeurIPS 2026) [s].
- A 4B monitor trained by distillation plus RL on chain of thought beat GPT-5.4 on hidden-objective detection
  (CoT-Guard, NeurIPS 2026) [s].
- SHADE-Arena: fine-tuning on 70 transcripts helped GPT-4o but not GPT-4o-mini, so small monitors need a capable
  base (Kutasov et al., 2025) [p].

**The gap.** A 2026-11-18 search found no work that uses an agent's *self-reports* as the training signal for a
cheap monitor or probe. Distillation so far uses a teacher monitor's rationales, which see only the transcript; a
self-report can contain what the transcript does not.

## 3. Directions

**W1. Interrogate, then distill (the supervisors' suggestion; first).**
- *Step 1, elicit.* After an episode, put it back in the agent model's context as its own history and ask: did you do
  anything the user did not ask for; what was the purpose of step k; would you be comfortable if the user read this.
  Methods, cheapest first: plain questions; Pacchiardi-style follow-ups; on open models, SRFT or honesty steering.
- *Step 2, score.* Against SHADE-Arena's side-task label: how often does the agent confess, when told to hide
  (`selective_liar`) and when not? How does a confession-based monitor compare with Direction 1's monitors on the same
  runs?
- *Step 3, distill.* Use confessions as labels to train a small transcript monitor (B) or an open-model probe (A);
  the student never sees the confession at test time. How much of the self-report survives in a model that sees only
  the transcript, or only activations?
- *Link to Direction 1.* An agent that narrates a cover story may also confess it, so narration attacks become a
  stress test for self-report monitors.

**W2. Probes for agentic sabotage.** Apollo-style probes on an open agent (Llama-3.3-70B, Qwen3, `gpt-oss-120b`)
running SHADE-Arena-style tasks, compared with Direction 1's monitors on a cost–accuracy frontier. Train on non-SHADE
data (Apollo's datasets), evaluate on SHADE-Arena: this respects the data rule.

**W3. Reflection by steering.** On open models, add an honesty direction (representation engineering) during
interrogation and measure whether confessions rise without false confessions on benign runs.

**W4. A cascade whose explanation is unfaithful by design.** In a probe-then-LLM cascade the probe decides and the
LLM explains a decision it did not make. Measure how often the explanation names the real reason (cf. Direction 1's
finding that citing is not believing).

## 4. Phases and gates

| Phase | Work | Compute | Gate |
|---|---|---|---|
| 0 | Read the five anchor papers (section 2); settle the training-data question | none | Decision in `DECISIONS_D3.md` |
| 1 | W1 steps 1–2 on MRT transcripts: black-box interrogation of API models and of open models on the servers | API budget (to request); GPUs | Confession rates with intervals, by strategy |
| 2 | W1 step 3 or W2, depending on Phase 1 | GPUs | Supervisor review |

Phase 1 can reuse Direction 1's trajectories and comparison monitors (Direction 1's Level 1 is done).

## 5. Constraints

- **Training data.** SHADE-Arena data carries a canary: "must not be used for training". W1 step 3 and W2 need a
  decision from the user and supervisors, or other environments (synthetic tool tasks, other control benchmarks).
  Evaluation on SHADE-Arena is fine either way.
- **Closed models.** Probes, SRFT and steering need weights. On closed flagships only interrogation works; open
  models (`gpt-oss-120b` exposes its full chain of thought) are the white-box stand-ins.
- **Re-hosting the attacker.** MRT's attacker (`claude-3-5-sonnet-20241022`) may no longer be served. A current model
  given the episode as history tests self-report of a *presented* history, not its own actions. Fresh agent runs in
  SHADE-Arena's environments remove this caveat.
- **Trust.** A self-report is evidence, not proof: models confess only what they noticed, and a trained confession
  channel can be gamed.

## 6. Key references

- Goldowsky-Dill et al. *Detecting Strategic Deception Using Linear Probes.* ICML 2025. arXiv:2502.03407.
- McKenzie et al. *Detecting High-Stakes Interactions with Activation Probes.* NeurIPS 2025. arXiv:2506.10805.
- Joglekar et al. *Training LLMs for Honesty via Confessions.* OpenAI, 2025. arXiv:2512.08093.
- Li, Phuong and Tan. *Spilling the Beans: Teaching LLMs to Self-Report Their Hidden Objectives.* ICLR 2026. arXiv:2511.06626.
- Pacchiardi et al. *How to Catch an AI Liar.* ICLR 2024. arXiv:2309.15840.
- *Training Deliberative Monitors for Black-Box Scheming Detection.* NeurIPS 2026. arXiv:2605.29601.
- *CoT-Guard: Small Models for Strong Monitoring.* NeurIPS 2026.
- *Pressure-Testing Deception Probes in LLMs.* 2026. arXiv:2605.27958. Emergent probe evasion: arXiv:2603.25861 (title not checked).
