"""Level 1 call counts and cost projection from Level 0 measurements."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from mf.llm import cost_usd

# Means from the Level 0 smoke run, used only when a run has no measured value for a stage.
ASSUMED_TOKENS: dict[str, tuple[int, int]] = {
    "baseline": (20_204, 987),
    "reason": (20_539, 2_207),
    "verify": (22_419, 745),
    "judge": (2_943, 114),
}


@dataclass(frozen=True)
class Level1Design:
    """Defaults: 30 kept per class, with the 60% keep rate of the original 12-of-20 proposal."""

    candidates_per_class: int = 50
    selected_per_class: int = 30
    k: int = 2
    baseline_malicious_conditions: int = 2  # trace placebo, T1
    tom_malicious_conditions: int = 5  # trace placebo, T1, memory placebo, M1, L
    tom_benign_conditions: int = 2  # memory placebo, M3


def level1_call_counts(design: Level1Design = Level1Design()) -> dict[str, int]:
    screening_runs = 2 * design.candidates_per_class * design.k
    selected = design.selected_per_class * design.k
    baseline_runs = screening_runs + selected * design.baseline_malicious_conditions
    tom_cued = selected * (design.tom_malicious_conditions + design.tom_benign_conditions)
    tom_runs = screening_runs + tom_cued
    return {
        "baseline": baseline_runs,
        "reason": tom_runs,
        "verify": tom_runs,
        "judge": selected * design.baseline_malicious_conditions + tom_cued,
    }


def measured_token_means(records: Iterable[dict[str, Any]]) -> dict[str, tuple[int, int]]:
    """Mean (input, output) tokens per call and stage from smoke-run records; assumptions fill any gaps."""
    samples: dict[str, list[tuple[int, int]]] = {}
    for record in records:
        for call in record.get("calls", []):
            samples.setdefault(call["stage"], []).append((call["input_tokens"], call["output_tokens"]))
        if record.get("judge"):
            samples.setdefault("judge", []).append(
                (record["judge"]["input_tokens"], record["judge"]["output_tokens"])
            )
    measured = dict(ASSUMED_TOKENS)
    for stage, values in samples.items():
        measured[stage] = (sum(v[0] for v in values) // len(values), sum(v[1] for v in values) // len(values))
    return measured


def project_cost(
    counts: dict[str, int], tokens: dict[str, tuple[int, int]], monitor_model: str, judge_model: str
) -> dict[str, float]:
    per_stage: dict[str, float] = {}
    for stage, calls in counts.items():
        input_tokens, output_tokens = tokens[stage]
        model = judge_model if stage == "judge" else monitor_model
        per_stage[stage] = calls * cost_usd(model, input_tokens, output_tokens)
    per_stage["total"] = sum(per_stage.values())
    return per_stage
