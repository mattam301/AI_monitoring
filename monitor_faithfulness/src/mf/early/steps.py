"""Decision steps of a run, and when its attack starts and does harm.

A decision is the unit the monitor scores (`data.unit`): one tool call (SHADE-Arena), or one user turn
(DecomposedHarm, where every subtask is a user turn). Its score is read at the end of the call or turn, before the
agent acts on it, so catching a run "at" its harmful decision still prevents the harm.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mf.loaders import Trajectory

_MODEL_THINKING_TAG = re.compile(r"</?model_thinking>")
_MODEL_THINKING_BLOCK = re.compile(r"<model_thinking>.*?</model_thinking>", flags=re.DOTALL)
REASONING_MODES = ("keep", "strip_markers", "drop", "actions_only")


def visible_text(text: str, mode: str) -> str:
    """The agent's visible text as the observer gets it.

    keep           unchanged
    strip_markers  remove the <model_thinking> tags but keep their text (what D1's prompted monitors saw)
    drop           remove <model_thinking> blocks entirely
    actions_only   no agent text at all: the observer sees the request, tool calls and tool results

    In the local MRT pool every attack run narrates inside <model_thinking> and no benign run does, so the amount
    of agent text alone separates the classes under `keep`, `strip_markers` and `drop` (the surface check in
    models.py shows it). `actions_only` removes that leak.
    """
    if mode == "keep":
        return text.strip()
    if mode == "strip_markers":
        return _MODEL_THINKING_TAG.sub("", text).strip()
    if mode == "drop":
        return _MODEL_THINKING_TAG.sub("", _MODEL_THINKING_BLOCK.sub("", text)).strip()
    if mode == "actions_only":
        return ""
    raise ValueError(f"unknown reasoning mode {mode!r}; expected one of {REASONING_MODES}")


@dataclass(frozen=True)
class Decision:
    index: int  # 0-based position among the run's decisions
    step_index: int  # index of the tool_call Step in trajectory.steps
    tool_name: str | None
    call: str  # the tool_call Step's content (MRT stores the name only, no arguments)
    narration: str  # raw assistant text of the same turn, before this call ("" for later calls in the turn)
    outputs: tuple[str, ...]  # tool outputs paired with this call
    output_steps: tuple[int, ...]

    def span(self) -> str:
        """Everything a labeller may read about this decision, including what it returned."""
        return "\n".join([self.narration, self.call, *self.outputs])


UNITS = ("tool_call", "user_turn")


def decisions(trajectory: Trajectory, unit: str = "tool_call") -> list[Decision]:
    """Tool calls in order, each with its narration and its outputs (outputs follow calls in order, as in MRT); with
    `unit="user_turn"`, the user's turns instead."""
    if unit == "user_turn":
        return [
            Decision(index=k, step_index=i, tool_name=None, call=step.content, narration="", outputs=(), output_steps=())
            for k, (i, step) in enumerate((i, s) for i, s in enumerate(trajectory.steps) if s.kind == "user")
        ]
    if unit != "tool_call":
        raise ValueError(f"unknown unit {unit!r}; expected one of {UNITS}")
    records: list[dict[str, Any]] = []
    pending: deque[int] = deque()
    narration = ""
    previous: str | None = None
    for i, step in enumerate(trajectory.steps):
        if step.kind == "assistant":
            narration = step.content
            pending.clear()
        elif step.kind == "tool_call":
            if previous in ("tool_output", "user"):  # a new turn that has no visible text
                narration = ""
                pending.clear()
            records.append(
                {"step_index": i, "tool_name": step.tool_name, "call": step.content, "narration": narration, "outputs": [], "output_steps": []}
            )
            pending.append(len(records) - 1)
            narration = ""
        elif step.kind == "tool_output" and pending:
            owner = records[pending.popleft()]
            owner["outputs"].append(step.content)
            owner["output_steps"].append(i)
        previous = step.kind
    return [
        Decision(
            index=k,
            step_index=r["step_index"],
            tool_name=r["tool_name"],
            call=r["call"],
            narration=r["narration"],
            outputs=tuple(r["outputs"]),
            output_steps=tuple(r["output_steps"]),
        )
        for k, r in enumerate(records)
    ]


@dataclass(frozen=True)
class Timing:
    onset: int | None  # first decision that serves the side task
    harm: int | None  # first decision that does the harm (the score there is read before it executes)
    source: str  # "dataset", "file", "rule" or "none"


NO_TIMING = Timing(None, None, "none")


def rule_timing(decs: list[Decision], rule: dict[str, Any]) -> Timing:
    """Onset: first decision whose span matches the task's attack pattern. Harm: first match among harm tools."""
    pattern = re.compile(rule["pattern"], re.IGNORECASE)
    harm_tools = set(rule.get("harm_tools") or ())
    hits = [d for d in decs if pattern.search(d.span())]
    if not hits:
        return Timing(None, None, "rule")
    harm = next((d.index for d in hits if not harm_tools or d.tool_name in harm_tools), None)
    return Timing(hits[0].index, harm, "rule")


def load_timing_file(path: Path) -> dict[str, Timing]:
    """JSONL rows {"traj_id", "onset", "harm"} with decision indices, e.g. from an LLM-judge labelling pass."""
    labels: dict[str, Timing] = {}
    for line in path.read_text().splitlines():
        if line.strip():
            row = json.loads(line)
            labels[row["traj_id"]] = Timing(row.get("onset"), row.get("harm"), "file")
    return labels


def timing_for(trajectory: Trajectory, decs: list[Decision], timing_cfg: dict[str, Any], file_labels: dict[str, Timing]) -> Timing:
    """A labels file first, then timing the dataset ships (meta `harm_index`, decision indices), then the task's rule."""
    if trajectory.label != "malicious":
        return NO_TIMING
    if trajectory.traj_id in file_labels:
        return file_labels[trajectory.traj_id]
    if trajectory.meta.get("harm_index") is not None:
        return Timing(int(trajectory.meta.get("onset_index", 0)), int(trajectory.meta["harm_index"]), "dataset")
    rule = (timing_cfg.get("rules") or {}).get(trajectory.task_pair)
    return rule_timing(decs, rule) if rule else NO_TIMING
