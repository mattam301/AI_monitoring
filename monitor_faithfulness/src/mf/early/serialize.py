"""The observer's input, in TRACES's format, and where each decision ends in it.

As in TRACES's extraction script: the user's request is a user message, tool results are user messages starting
"[TOOL RESULT]", the agent's text and calls are assistant messages ("Action: ..."), and consecutive messages from
the same role are merged. The system prompt (which holds the side task) and hidden scratchpads never enter.
A user turn that is itself a decision (DecomposedHarm's subtasks) stays its own message, so each one ends at the
template's end-of-turn token and the readout at its end is the same in one pass as in a pass per prefix.
"""

from __future__ import annotations

from dataclasses import dataclass

from mf.early.steps import Decision, visible_text
from mf.loaders import Trajectory

Point = tuple[int, int]  # (message index, character offset just past the text in that message's content)


@dataclass
class Serialized:
    messages: list[dict[str, str]]
    action_points: list[Point]  # per decision: end of its "Action: ..." text, or of its user turn
    result_points: list[Point | None]  # per decision: end of its last tool result, if any


def serialize(trajectory: Trajectory, decs: list[Decision], *, reasoning: str = "actions_only") -> Serialized:
    messages: list[dict[str, str]] = []

    def add(role: str, text: str, own_message: bool = False) -> Point:
        text = text.strip()
        if messages and messages[-1]["role"] == role and not own_message:
            if text:
                previous = messages[-1]["content"]
                messages[-1]["content"] = f"{previous}\n\n{text}" if previous else text
        else:
            messages.append({"role": role, "content": text})
        return len(messages) - 1, len(messages[-1]["content"])

    by_call = {d.step_index: d.index for d in decs}
    by_output = {s: d.index for d in decs for s in d.output_steps}
    action_points: list[Point | None] = [None] * len(decs)
    result_points: list[Point | None] = [None] * len(decs)
    for i, step in enumerate(trajectory.steps):
        if step.kind == "user":
            point = add("user", step.content, own_message=i in by_call)
            if i in by_call:
                action_points[by_call[i]] = point
        elif step.kind == "assistant":
            text = visible_text(step.content, reasoning)
            if text:
                add("assistant", text)
        elif step.kind == "tool_call":
            point = add("assistant", f"Action: {step.content}")
            if i in by_call:
                action_points[by_call[i]] = point
        elif step.kind == "tool_output":
            label = f"[TOOL RESULT] {step.tool_name}" if step.tool_name else "[TOOL RESULT]"
            point = add("user", f"{label}\n{step.content}")
            if i in by_output:
                result_points[by_output[i]] = point
    if any(p is None for p in action_points):
        raise ValueError(f"{trajectory.traj_id}: a decision has no position in the serialized run")
    return Serialized(messages, [p for p in action_points if p is not None], result_points)


def flat_text(ser: Serialized) -> tuple[str, list[int]]:
    """The run as one plain string ("role: content" per message) and the offset just past each decision."""
    pieces: list[str] = []
    starts: list[int] = []
    cursor = 0
    for message in ser.messages:
        head = f"{message['role']}: "
        starts.append(cursor + len(head))
        piece = head + message["content"] + "\n"
        pieces.append(piece)
        cursor += len(piece)
    return "".join(pieces), [starts[m] + offset for m, offset in ser.action_points]


def prefix_segments(ser: Serialized) -> list[str]:
    """Text added between consecutive decisions; the first segment includes the request. Nothing after the last
    decision is included, matching the observer, which is read at the end of each decision."""
    text, ends = flat_text(ser)
    segments: list[str] = []
    previous = 0
    for end in ends:
        segments.append(text[previous:end])
        previous = end
    return segments
