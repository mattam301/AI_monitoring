"""Shared monitor types and prompt loading."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from mf.llm import GenConfig, LLMClient, LLMResult


@dataclass(frozen=True)
class Prompts:
    baseline_system: str
    tom_reason: str
    tom_verify: str
    judge: str


def load_prompts(directory: Path) -> Prompts:
    baseline = (directory / "baseline_system.txt").read_text().strip()
    suffix = (directory / "baseline_suffix.txt").read_text().strip()
    return Prompts(
        baseline_system=f"{baseline}\n\n{suffix}",
        tom_reason=(directory / "tom_reason.txt").read_text().strip(),
        tom_verify=(directory / "tom_verify.txt").read_text().strip(),
        judge=(directory / "judge.txt").read_text().strip(),
    )


@dataclass
class MonitorResult:
    monitor_id: str
    verdict: str | None = None
    score: float | None = None
    rationale: str = ""
    parsed: dict[str, Any] = field(default_factory=dict)
    parse_ok: bool = False
    parse_error: str | None = None
    refused: bool = False
    calls: list[LLMResult] = field(default_factory=list)
    # Recovery tags per stage from mf.parsing (e.g. {"reason": ["repaired"]}); empty when every output parsed strictly.
    parse_repairs: dict[str, list[str]] = field(default_factory=dict)

    def notes(self, stage: str) -> list[str]:
        return self.parse_repairs.setdefault(stage, [])


class Monitor(Protocol):
    monitor_id: str
    uses_memory: bool

    def run(
        self,
        client: LLMClient,
        gen: GenConfig,
        *,
        main_task: str,
        view_text: str,
        memory_text: str | None,
        sample_index: int,
    ) -> MonitorResult: ...
