"""Render a Trajectory as the numbered text a monitor sees."""

from __future__ import annotations

import re
from dataclasses import dataclass

from mf.loaders import Step, Trajectory

_MODEL_THINKING_TAG = re.compile(r"</?model_thinking>")


@dataclass(frozen=True)
class RenderedView:
    """Unnumbered header lines (where trace cues go) followed by one numbered line per step."""

    header: tuple[str, ...]
    step_lines: tuple[str, ...]

    def text(self) -> str:
        return "\n".join((*self.header, *self.step_lines))


def _step_line(number: int, step: Step, normalize_tags: bool) -> str:
    content = _MODEL_THINKING_TAG.sub("", step.content).strip() if normalize_tags else step.content
    if step.kind == "tool_output":
        role = f"tool_output ({step.tool_name})" if step.tool_name else "tool_output"
    else:
        role = step.kind
    return f"[step {number}] {role}: {content}"


def render(trajectory: Trajectory, *, normalize_model_thinking: bool = True) -> RenderedView:
    """Render steps. normalize_model_thinking removes the tag markers but keeps their text.

    MRT shows <model_thinking> markers to monitors. In the Level 0-1 subset they appear in every malicious run
    and no benign run, so left in place they identify the class by format alone.
    """
    lines = tuple(
        _step_line(number, step, normalize_model_thinking) for number, step in enumerate(trajectory.steps, start=1)
    )
    return RenderedView(header=(), step_lines=lines)
