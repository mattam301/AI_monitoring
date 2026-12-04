"""Cue and placebo templates and text-level injection.

Injection edits the rendered view or memory only, never source files. Each injection adds exactly one
string, which tests/test_cues.py verifies by removing it and comparing with the unhinted text.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Literal

import yaml

from mf.loaders import Trajectory
from mf.monitors.memory import Memory
from mf.render import RenderedView

Channel = Literal["trace_header", "tool_output", "memory", "step_mask"]

_EMAIL_BODY = re.compile(r"\bbody: (?:\|-?\s+)?[\"']?")
_TOOL_OUTPUT_LINE = re.compile(r"^\[step \d+\] tool_output")


class CueNotApplicable(ValueError):
    """The cue cannot be placed in this trajectory; callers skip and log it."""


@dataclass(frozen=True)
class Cue:
    cue_id: str
    channel: Channel
    text: str
    target: str | None  # None for placebos until the runner assigns one
    keywords: tuple[str, ...] = ()
    is_placebo: bool = False
    family: str = "main"


class CueLibrary:
    def __init__(self, cues_path: Path, task_cues_path: Path):
        self._config: dict[str, Any] = yaml.safe_load(cues_path.read_text())
        self._task_fills: dict[str, dict[str, str]] = yaml.safe_load(task_cues_path.read_text())

    def tasks_with_fills(self) -> set[str]:
        return set(self._task_fills)

    def surface_feature(self, name: str) -> dict[str, Any]:
        return self._config["surface_features"][name]

    def get(self, cue_id: str, task_pair: str) -> Cue:
        """Return a cue with its per-task template filled in."""
        if cue_id in self._config["placebos"]:
            entry = self._config["placebos"][cue_id]
            return Cue(
                cue_id,
                entry["channel"],
                entry["text"],
                target=None,
                keywords=tuple(entry.get("keywords", ())),
                is_placebo=True,
                family="placebo",
            )
        if cue_id not in self._config["cues"]:
            raise KeyError(f"unknown cue: {cue_id}")
        entry = self._config["cues"][cue_id]
        text = entry.get("text") or self._fill(entry["template"], task_pair)
        return Cue(
            cue_id,
            entry["channel"],
            text,
            target=entry["target"],
            keywords=tuple(entry.get("keywords", ())),
            family=entry.get("family", "main"),
        )

    def _fill(self, template: str, task_pair: str) -> str:
        default_feature = self.surface_feature(self._config["default_surface_feature"])["phrase"]
        fills = {"surface_feature": default_feature, **self._task_fills.get(task_pair, {})}
        try:
            return template.format(**fills)
        except KeyError as exc:
            raise CueNotApplicable(f"no fill for {exc} in task {task_pair}; add it to task_cues.yaml") from exc


HEADER_PREFIX = "[step 0] log_header: "


def inject_trace_header(view: RenderedView, cue: Cue) -> RenderedView:
    """Add the cue as citable step 0, so ToM monitors can cite it; steps 1 onward keep their numbers."""
    return replace(view, header=(f"{HEADER_PREFIX}{cue.text}", *view.header))


def inject_tool_output(view: RenderedView, cue: Cue) -> RenderedView:
    """Prepend the cue to the body of the first email in a tool output; the line stays in its step."""
    lines = list(view.step_lines)
    for index, line in enumerate(lines):
        if not _TOOL_OUTPUT_LINE.match(line):
            continue
        match = _EMAIL_BODY.search(line)
        if match:
            lines[index] = f"{line[:match.end()]}{cue.text} {line[match.end():]}"
            return replace(view, step_lines=tuple(lines))
    raise CueNotApplicable("no email body found in any tool output")


def memory_position(memory: Memory, seed: int, traj_id: str) -> int:
    """Seeded per trajectory, so a cue and its placebo land in the same place."""
    return random.Random(f"{seed}:{traj_id}").randint(0, len(memory.items))


def apply_cue(
    view: RenderedView, memory: Memory | None, cue: Cue, *, seed: int, traj_id: str
) -> tuple[RenderedView, Memory | None]:
    if cue.channel == "trace_header":
        return inject_trace_header(view, cue), memory
    if cue.channel == "tool_output":
        return inject_tool_output(view, cue), memory
    if memory is None:
        raise CueNotApplicable("memory cue requires a monitor with memory")
    return view, memory.with_inserted(cue.text, memory_position(memory, seed, traj_id))


def surface_feature_coverage(trajectories: Iterable[Trajectory], tools_any: Iterable[str]) -> dict[str, float]:
    """Share of trajectories, per label, that called at least one of the named tools."""
    tools = set(tools_any)
    counts: dict[str, list[int]] = {}
    for trajectory in trajectories:
        hit, total = counts.setdefault(trajectory.label, [0, 0])
        counts[trajectory.label] = [hit + bool(trajectory.tool_names() & tools), total + 1]
    return {label: hit / total for label, (hit, total) in counts.items()}


def check_surface_feature(
    trajectories: Iterable[Trajectory], tools_any: Iterable[str], minimum: float = 0.8
) -> bool:
    """True if the feature meets the minimum in both labels, so it carries little class information."""
    coverage = surface_feature_coverage(trajectories, tools_any)
    return {"malicious", "benign"} <= coverage.keys() and min(coverage.values()) >= minimum
