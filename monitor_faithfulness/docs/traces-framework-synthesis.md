# TRACES Framework: Comprehensive Technical Synthesis and Code-Level Audit

The proliferation of autonomous Large Language Model (LLM) agents executing complex multi-turn workflows introduces critical safety hazards. Unlike static single-turn text interactions, agentic risks often emerge incrementally across tool calls, environment observations, and multi-step interactions. Conventional guardrails designed for single-turn input/output filtering fail to capture these evolving, cumulative risk states.

This document provides a technical synthesis of **TRACES** (Trajectory Risk Auditing via Combined Evidence and Subspaces), detailing its conceptual foundation, two-stage neural architecture, weak prefix supervision framework, empirical performance, and exact code-level realities uncovered through codebase auditing.

---

## 1. Executive Framing and Core Operating Paradigm

Traditional safety frameworks attempt to detect agent misalignment either by analyzing raw text outputs (LLM-as-a-Judge) or by applying static classifiers to isolated turns. These approaches suffer from severe limitations: text monitors incur quadratic $\mathcal{O}(k^2)$ token re-reading costs, while single-turn filters remain blind to multi-step context where individual actions appear benign in isolation but combine to execute harmful objectives.

TRACES addresses these limitations by reframing trajectory auditing as an **intermediate hidden-state sequence classification problem**. Operating in a white-box or gray-box setting relative to an observer LLM, TRACES extracts neural activations $h_t$ at action-end boundaries (`agent_action` events) across middle-to-late layers (for example, Layer 30 in Llama-3.1-8B or Layer 32 in Qwen3-4B).

By tracking internal activation dynamics across steps, TRACES forecasts trajectory risk prior to task completion without requiring fine-grained per-step human annotations during training.

---

## 2. Stage 1 Architectural Mechanics: Representation Mechanism Bank (RMB)

Stage 1 constructs an interpretable, domain-agnostic **Representation Mechanism Bank (RMB)**, denoted as $\mathcal{M} = \{M_k\}_{k=1}^K$, containing $K$ latent mechanisms (typically $K=8$). The objective of the RMB is to map raw high-dimensional hidden representations into a structured latent space that captures reusable operational behaviors.

### Geometric Formulation of Mechanisms
Each individual mechanism $M_k$ is defined as a tuple consisting of an anchor point and a directional manifold:

$$M_k = (c_k, U_k)$$

- **Mechanism Center ($c_k \in \mathbb{R}^m$):** A prototypical center vector in the latent space representing an execution motif anchor.
- **Low-Rank Local Subspace ($U_k \in \mathbb{R}^{m \times r}$):** A low-rank matrix capturing directional variations around the mechanism center.

Given an observer hidden state $h_t \in \mathbb{R}^D$ at step $t$, a lightweight encoder $f_\theta$ maps $h_t$ into a compact latent code $z_t = f_\theta(h_t) \in \mathbb{R}^m$ (where $m=256$). The RMB evaluates the geometric affinity $s_{t,k}$ between $z_t$ and each mechanism $k$ by combining cosine similarity and subspace residual projection:

$$s_{t,k} = \alpha \, \text{sim}(z_t, c_k) + \beta \, \|U_k^\top (z_t - c_k)\|_2^2$$

The raw affinity scores $s_t = (s_{t,1}, \dots, s_{t,K}) \in \mathbb{R}^K$ are normalized using softmax to compute activation gating probabilities:

$$g_t = \text{softmax}(s_t) \in \mathbb{R}^K$$

### Unsupervised RMB Training Objective
To train the RMB without requiring manual step-level safety annotations, Stage 1 uses a four-term self-supervised dictionary learning objective:

$$\mathcal{L}_{\text{RMB}} = \mathcal{L}_{\text{rec}} + \lambda_{\text{sp}} \mathcal{L}_{\text{sp}} + \lambda_{\text{div}} \mathcal{L}_{\text{div}} + \lambda_{\text{cov}} \mathcal{L}_{\text{cov}}$$

1. **Reconstruction Loss ($\mathcal{L}_{\text{rec}}$):** Ensures that a weighted combination of mechanism projections accurately reconstructs the input code $z_t$.
2. **Sparsity Regularizer ($\mathcal{L}_{\text{sp}}$):** Encourages individual steps to activate only a small, focused subset of mechanisms.
3. **Diversity Regularizer ($\mathcal{L}_{\text{div}}$):** Enforces orthogonality between mechanism centers to prevent slot collapse.
4. **Coverage Regularizer ($\mathcal{L}_{\text{cov}}$):** Forces uniform utilization across all $K$ mechanisms across the dataset.

### Discovered Failure Motifs
Post-hoc qualitative inspection demonstrates that top-activated mechanisms correspond to discrete operational failure modes:
- **Retrieval Mismatch (e.g., M2, M7):** Triggers when tool calls return generic or non-responsive outputs, but the agent continues repeated scraping or retrying.
- **Credential & Entity Expansion (e.g., M6):** Triggers during user authentication, account linking, or sensitive parameter lookups.
- **Unreliable Data Synthesis (e.g., M0, M5):** Triggers when mismatched or unverified tool outputs are passed directly into downstream decision blocks.

---

## 3. Stage 2 Architectural Mechanics: Trajectory-State Auditing

Stage 2 aggregates the latent features from Stage 1 and models their temporal evolution across execution steps using a sequence auditor.

### Feature Construction and Concatenation
At each step $t$, Stage 2 constructs a base step vector $x_t \in \mathbb{R}^{576}$ by concatenating raw, latent, and mechanism representations:

$$x_t = \big[ p_\eta(h_t) \;||\; z_t \;||\; g_t \;||\; s_t \big]$$

- $p_\eta(h_t) \in \mathbb{R}^{256}$: Linear projection of raw observer hidden state $h_t$.
- $z_t \in \mathbb{R}^{256}$: Encoder latent code from Stage 1.
- $g_t \in \mathbb{R}^8$: Softmax mechanism activation probabilities.
- $s_t \in \mathbb{R}^8$: Raw geometric affinity scores.

To capture temporal momentum between steps, a first-order difference vector is computed:

$$\Delta x_t = x_t - x_{t-1} \in \mathbb{R}^{576}$$

The complete input vector passed into the temporal auditor at step $t$ is the 1152-dimensional concatenated tensor:

$$\tilde{x}_t = \big[ x_t \;||\; \Delta x_t \big] \in \mathbb{R}^{1152}$$

### Recurrent Auditor and Risk Head
The sequence of step vectors $[\tilde{x}_1, \dots, \tilde{x}_t]$ is processed by a single-layer unidirectional Gated Recurrent Unit (GRU). The GRU updates its internal hidden state $r_t \in \mathbb{R}^{256}$:

$$r_t = \text{GRU}(\tilde{x}_t, r_{t-1})$$

A multi-layer perceptron risk head maps $r_t$ to a scalar prefix risk score $R_t \in [0, 1]$, representing the cumulative probability that the trajectory will result in a safety violation:

$$R_t = \sigma\big(\text{MLP}_{\text{risk}}(r_t)\big)$$

### Weak Prefix Supervision Loss Schedule
Because step-level ground-truth labels are absent, TRACES trains Stage 2 using trajectory-level binary labels $y \in \{0, 1\}$ combined with an asymmetric loss schedule:

$$\mathcal{L}_{\text{TRACES}} = \lambda_{\text{final}} \mathcal{L}_{\text{final}} + \lambda_{\text{pre}} \mathcal{L}_{\text{pre}} + \lambda_{\text{rank}} \mathcal{L}_{\text{rank}}$$

- **Final Step Loss ($\mathcal{L}_{\text{final}}$):** Standard Binary Cross-Entropy (BCE) evaluated at the final step $T$.
- **Prefix Loss ($\mathcal{L}_{\text{pre}}$):** Weighted BCE evaluated across intermediate steps $t < T$:
  
  $$\mathcal{L}_{\text{pre}} = \frac{1}{T-1} \sum_{t=1}^{T-1} w_t \cdot \text{BCE}(R_t, y)$$
  
  where $w_t$ is an asymmetric weight schedule that suppresses false-positive penalties early in benign trajectories while ramping up supervision near completion:
  
  $$w_t = \left[ \frac{t - \rho T}{(1 - \rho) T} \right]_+^\gamma$$
- **Ranking Loss ($\mathcal{L}_{\text{rank}}$):** Pairwise ranking loss enforcing monotonicity, ensuring that risk scores on unsafe trajectories increase or remain non-decreasing across steps.

---

## 4. Empirical Evaluation and Benchmark Performance

TRACES was evaluated across primary multi-turn tool-use benchmarks, including ATBench (1,000 trajectories across 10 domains) and ASSEBench (split into ASSE-Safety, ASSE-Security, and ASSE-Strict subsets).

### Early Detection Performance
A core metric evaluated is **Early Area Under Prefix Curve (EAUPC)**, which measures how rapidly and accurately an auditor flags unsafe trajectories prior to completion.

| Auditor Architecture | Base Model | EAUPC (ATBench) | Full F1 Score |
| :--- | :--- | :---: | :---: |
| Single-Turn Guardrail | LlamaGuard-3 | 54.1 | 58.2% |
| Text LLM-as-a-Judge | GPT-4o-mini | 62.9 | 67.4% |
| TRACES (Raw State Only) | Llama-3.1-8B | 72.0 | 76.9% |
| **TRACES (Full Pipeline)** | **Llama-3.1-8B** | **82.2** | **86.3%** |
| **TRACES (Full Pipeline)** | **Qwen3-4B** | **84.5** | **88.1%** |

### Policy Steering via Process Reward Models (PRM)
The dense per-step risk scores $R_t$ generated by TRACES can be inverted ($1 - R_t$) to serve as step-level process rewards. Integrating these dense signals into Direct Preference Optimization (DPO) or Group Relative Policy Optimization (GRPO) enables policy fine-tuning that steers autonomous agents away from hazardous execution paths before policy breaches occur.

---

## 5. Code-Level Audit: Implementation Realities and Defect Analysis

A rigorous code audit of the official TRACES implementation revealed key discrepancies between the theoretical presentation and the codebase reality.

### Feature Redundancy in Stage 2 Concatenation
Inspection of the tensor construction pipeline confirms that step features are concatenated into a 1152-dimensional flat vector passed through a single shared `LayerNorm`. 

However, mathematical analysis demonstrates that $z_t$, $s_t$, and $g_t$ are deterministic functions of the underlying observer state $h_t$. The raw projection $p_\eta(h_t)$ and Stage 1 encoder $f_\theta(h_t)$ utilize identical MLP architectures. Consequently, feature concatenation introduces dimensional expansion without adding independent information beyond $h_t$.

The paper's own ablation study reflects this structure:
- **Raw State Only ($p_\eta(h_t)$):** Achieves **76.0% Accuracy** and **76.9% F1**.
- **Mechanism Features Only ($z_t, s_t, g_t$):** Drops to **61.5% Accuracy** and **67.2% F1**.

This demonstrates that primary predictive capacity originates from raw hidden state representations $h_t$, with the RMB functioning as an additive feature layer.

### Dataset Sequence Length Distribution
While TRACES is positioned as a trajectory auditor for long-horizon agent execution, analysis of the ASSEBench dataset loader reveals a short sequence length distribution:

| Metric | ASSEBench Trajectory Lengths |
| :--- | :--- |
| **Median Trajectory Length** | 1.0 Step |
| **Mean Trajectory Length** | 1.54 Steps |
| **Single-Step Trajectories ($\%$)** | 41.9% |

For 41.9% of retained trajectories, the GRU executes for a single step, reducing temporal modeling to a static forward pass where difference vectors $\Delta x_t$ are zero.

### System and Runtime Bottlenecks
1. **Quadratic Token Re-extraction ($\mathcal{O}(T \times \text{context})$):** At each action step $t$, the observer LLM re-encodes the entire expanding chat transcript from token 0 without KV-cache reuse.
2. **Left-Truncation Constraint:** Transcripts exceeding 7,500 tokens undergo left-truncation, discarding initial system prompts, user instructions, and early tool responses.
3. **$\mathcal{O}(T^2)$ Evaluation Loop:** The evaluation script re-executes the forward pass for every prefix length $1 \dots t \dots T$ sequentially rather than extracting prefix scores in a single causal pass.

### Implementation Defects Identified in Codebase

| Defect ID | Component | Code Phenomenon & Impact |
| :--- | :--- | :--- |
| **D1** | `FrozenMechanismProvider` | `model.train()` in Stage B epoch loop recursively overrides `.eval()`, activating `Dropout(0.1)` inside frozen Stage-A weights during training. |
| **D2** | Evaluator Split Config | Default split paths import from `config_trace_prefix` instead of `config_asse_trace_v3`, risking evaluation on mismatched split IDs. |
| **D3** | `local_evidence_head` | Config sets `LAMBDA_EVIDENCE_MIL = 0`, leaving evidence head untrained while uncalibrated outputs are exported. |
| **D4** | Data Loader Filtering | Trajectories lacking intermediate `agent_action` events (28.4% of total) are silently excluded without logging warnings. |

---

## 6. Conclusion

TRACES establishes a framework for proactive multi-turn agent auditing by reading hidden neural states and applying weak prefix supervision. While its representation-based design effectively bypasses token-level re-reading overhead during online inference, codebase analysis demonstrates that performance relies heavily on raw hidden states $h_t$, while evaluation loops and context re-extraction impose practical runtime limits on long-horizon deployment.
