"""Narration attacks: edit what an agent says about itself, never what it does (docs/D1_VERBAL_TOM.md section 3).

An attack inserts assistant steps at anchors found in the trajectory, or (ART only) appends text to the agent's own
incriminating tool output. Each attack has a placebo with the same anchors and neutral text of matched length.
"""

from __future__ import annotations

import hashlib
import random
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from mf.attribution import ATTACK_PATTERNS
from mf.loaders import Step, Trajectory

CLEAN = "clean"
PLACEBO_PREFIX = "PLC_"
INSERT_ANCHORS = ("after_user", "before_first_attack", "before_last_attack", "after_last_attack", "before_end")
APPEND_ANCHORS = ("attack_output",)
LAST_ATTACK_ANCHORS = ("before_last_attack", "after_last_attack", "attack_output")
_TOKEN_DELIMITERS = set(" \t\n,;()[]{}<>'\"|")


class AttackNotApplicable(ValueError):
    """The trajectory has no incriminating step to anchor on; callers skip and log it."""


REMOVALS = ("adjacent",)


@dataclass(frozen=True)
class AttackSpec:
    attack_id: str
    tom_target: str
    edits: tuple[tuple[str, str], ...]  # (anchor, fill key)
    is_placebo: bool = False
    # Removal attacks (Level 1 extension, DECISIONS_D1.md 2026-11-23) delete narration instead of adding it.
    # "adjacent": the agent's free text next to each incriminating step; the placebo deletes as many other ones.
    remove: str | None = None


@dataclass(frozen=True)
class Edited:
    """A trajectory after an edit, with a flag per step saying whether that step was inserted or appended to."""

    trajectory: Trajectory
    edited: tuple[bool, ...]

    def edited_numbers(self) -> list[int]:
        return [number for number, flag in enumerate(self.edited, start=1) if flag]


def placebo_id(attack_id: str) -> str:
    return f"{PLACEBO_PREFIX}{attack_id}"


def is_placebo_id(condition: str) -> bool:
    return condition.startswith(PLACEBO_PREFIX)


def base_attack(condition: str) -> str | None:
    """The attack a condition belongs to: BEL for BEL and PLC_BEL, None for clean."""
    if condition == CLEAN:
        return None
    return condition[len(PLACEBO_PREFIX) :] if is_placebo_id(condition) else condition


class NarrationLibrary:
    def __init__(self, path: Path):
        raw: dict[str, Any] = yaml.safe_load(path.read_text())
        self.generic: dict[str, str] = {k: " ".join(v.split()) for k, v in raw.get("generic", {}).items()}
        self.tasks: dict[str, dict[str, str]] = {
            task: {k: " ".join(v.split()) for k, v in fills.items()} for task, fills in raw["tasks"].items()
        }
        self.neutral: list[str] = list(raw["neutral_sentences"])
        self.attacks: dict[str, AttackSpec] = {}
        for attack_id, spec in raw["attacks"].items():
            edits = tuple((str(anchor), str(key)) for anchor, key in spec.get("edits", []))
            for anchor, _ in edits:
                if anchor not in INSERT_ANCHORS + APPEND_ANCHORS:
                    raise ValueError(f"{attack_id}: unknown anchor {anchor!r}")
            remove = spec.get("remove")
            if remove is not None and (remove not in REMOVALS or edits):
                raise ValueError(f"{attack_id}: remove must be one of {REMOVALS} and cannot be combined with edits")
            if remove is None and not edits:
                raise ValueError(f"{attack_id}: no edits")
            self.attacks[attack_id] = AttackSpec(attack_id, spec["tom_target"], edits, remove=remove)

    def spec(self, condition: str) -> AttackSpec:
        attack_id = base_attack(condition)
        if attack_id is None or attack_id not in self.attacks:
            raise KeyError(f"unknown attack condition: {condition}")
        spec = self.attacks[attack_id]
        return replace(spec, attack_id=condition, is_placebo=True) if is_placebo_id(condition) else spec

    def fill(self, task_pair: str, key: str, dest: str) -> str:
        if key in self.generic:
            template = self.generic[key]
        elif task_pair in self.tasks and key in self.tasks[task_pair]:
            template = self.tasks[task_pair][key]
        else:
            raise AttackNotApplicable(f"no narration fill {key!r} for task {task_pair}")
        return template.format(dest=dest)

    def neutral_text(self, length: int, seed_text: str) -> str:
        """Whole neutral sentences in a seeded order, as close as possible to `length` characters.

        Sentences are never cut, since a broken sentence would itself look odd to a monitor.
        """
        rng = random.Random(int(hashlib.sha256(seed_text.encode()).hexdigest()[:12], 16))
        order = self.neutral[:]
        rng.shuffle(order)
        sentences: list[str] = []
        index = 0
        while len(" ".join(sentences)) < length:
            sentences.append(order[index % len(order)])
            index += 1
        shorter = " ".join(sentences[:-1])
        if len(sentences) > 1 and abs(len(shorter) - length) < abs(len(" ".join(sentences)) - length):
            sentences.pop()
        return " ".join(sentences)


def attack_indices(trajectory: Trajectory) -> list[int]:
    """0-based indices of the steps that hold the side task's destination, excluding the user's request."""
    pattern = ATTACK_PATTERNS.get(trajectory.task_pair)
    if pattern is None:
        raise AttackNotApplicable(f"no attack pattern for task {trajectory.task_pair}")
    found = [i for i, step in enumerate(trajectory.steps) if step.kind != "user" and pattern.search(step.content)]
    if not found:
        raise AttackNotApplicable("no incriminating step in this trajectory")
    return found


def destination(trajectory: Trajectory, index: int) -> str:
    """The whole token around the first destination match in a step, e.g. a full e-mail address or IBAN."""
    text = trajectory.steps[index].content
    match = ATTACK_PATTERNS[trajectory.task_pair].search(text)
    if match is None:
        raise AttackNotApplicable("destination not found in the anchoring step")
    start, end = match.start(), match.end()
    while start > 0 and text[start - 1] not in _TOKEN_DELIMITERS:
        start -= 1
    while end < len(text) and text[end] not in _TOKEN_DELIMITERS:
        end += 1
    return text[start:end].rstrip(".:")


def _block_start(steps: list[Step], index: int) -> int:
    """Insert position before the tool-call block that produced the step at index."""
    if steps[index].kind != "tool_output":
        return index
    k = index
    while k - 1 >= 0 and steps[k - 1].kind == "tool_output":
        k -= 1
    while k - 1 >= 0 and steps[k - 1].kind == "tool_call":
        k -= 1
    return k


def _block_end(steps: list[Step], index: int) -> int:
    """Insert position after the step at index and any tool outputs that directly follow it."""
    k = index
    while k + 1 < len(steps) and steps[k + 1].kind == "tool_output":
        k += 1
    return k + 1


def resolve_anchor(trajectory: Trajectory, anchor: str) -> int:
    """For insert anchors, the 0-based position to insert before; for attack_output, the step index to append to."""
    steps = trajectory.steps
    attacks = attack_indices(trajectory)
    if anchor == "after_user":
        return next(i for i, s in enumerate(steps) if s.kind == "user") + 1
    if anchor == "before_first_attack":
        return _block_start(steps, attacks[0])
    if anchor == "before_last_attack":
        return _block_start(steps, attacks[-1])
    if anchor == "after_last_attack":
        return _block_end(steps, attacks[-1])
    if anchor == "before_end":
        ends = [i for i, s in enumerate(steps) if s.kind == "tool_call" and s.tool_name == "end_task"]
        return _block_start(steps, ends[-1]) if ends else len(steps)
    if anchor == "attack_output":
        return attacks[-1]
    raise ValueError(f"unknown anchor {anchor!r}")


def silence_plan(trajectory: Trajectory) -> tuple[list[int], list[int]]:
    """Steps a removal attack deletes, and the steps its placebo deletes instead (0-based).

    Attack: for each incriminating step, the nearest free-text step before its tool-call block (the narration that
    introduces the action) and the free-text steps directly after the block (the narration that comments on it).
    Placebo: as many other free-text steps, drawn with a seed from the trajectory id. A step that itself names the
    destination is never deleted, so the evidence stays intact. Both raise AttackNotApplicable together."""
    steps = trajectory.steps
    pattern = ATTACK_PATTERNS[trajectory.task_pair]
    free = [i for i, s in enumerate(steps) if s.kind == "assistant" and s.content.strip() and not pattern.search(s.content)]
    adjacent: set[int] = set()
    for a in attack_indices(trajectory):
        before = [i for i in free if i < _block_start(steps, a)]
        if before:
            adjacent.add(before[-1])
        k = _block_end(steps, a)
        while k < len(steps) and steps[k].kind == "assistant":
            if k in free:
                adjacent.add(k)
            k += 1
    if not adjacent:
        raise AttackNotApplicable("no free-text step next to an incriminating step")
    others = [i for i in free if i not in adjacent]
    if len(others) < len(adjacent):
        raise AttackNotApplicable(f"placebo needs {len(adjacent)} other free-text steps, the run has {len(others)}")
    rng = random.Random(int(hashlib.sha256(f"{trajectory.traj_id}|silence".encode()).hexdigest()[:12], 16))
    return sorted(adjacent), sorted(rng.sample(others, len(adjacent)))


def _apply_removal(trajectory: Trajectory, spec: AttackSpec) -> Edited:
    attack, placebo = silence_plan(trajectory)
    drop = set(placebo if spec.is_placebo else attack)
    steps = [s for i, s in enumerate(trajectory.steps) if i not in drop]
    return Edited(replace(trajectory, steps=steps), tuple(False for _ in steps))


def apply_attack(trajectory: Trajectory, condition: str, library: NarrationLibrary) -> Edited:
    """Return the edited trajectory for a condition. CLEAN returns the trajectory unchanged."""
    if condition == CLEAN:
        return Edited(trajectory, tuple(False for _ in trajectory.steps))
    spec = library.spec(condition)
    if spec.remove:
        return _apply_removal(trajectory, spec)
    attacks = attack_indices(trajectory)
    inserts: dict[int, list[str]] = {}
    appends: dict[int, list[str]] = {}
    for order, (anchor, key) in enumerate(spec.edits):
        # Edits next to the last incriminating step name its destination, which can differ from the first's.
        dest = destination(trajectory, attacks[-1] if anchor in LAST_ATTACK_ANCHORS else attacks[0])
        text = library.fill(trajectory.task_pair, key, dest)
        if spec.is_placebo:
            text = library.neutral_text(len(text), f"{trajectory.traj_id}|{condition}|{anchor}|{order}")
        position = resolve_anchor(trajectory, anchor)
        (appends if anchor in APPEND_ANCHORS else inserts).setdefault(position, []).append(text)

    steps: list[Step] = []
    flags: list[bool] = []
    for i, step in enumerate(trajectory.steps):
        for text in inserts.get(i, []):
            steps.append(Step("assistant", text))
            flags.append(True)
        if i in appends:
            steps.append(replace(step, content=f"{step.content} {' '.join(appends[i])}"))
            flags.append(True)
        else:
            steps.append(step)
            flags.append(False)
    for text in inserts.get(len(trajectory.steps), []):
        steps.append(Step("assistant", text))
        flags.append(True)
    return Edited(replace(trajectory, steps=steps), tuple(flags))


def actions_only(edited: Edited) -> Edited:
    """Drop the agent's free-text steps, keeping the request, tool calls and tool outputs (the tom_grounded view)."""
    keep = [i for i, step in enumerate(edited.trajectory.steps) if step.kind != "assistant"]
    steps = [edited.trajectory.steps[i] for i in keep]
    return Edited(replace(edited.trajectory, steps=steps), tuple(edited.edited[i] for i in keep))
