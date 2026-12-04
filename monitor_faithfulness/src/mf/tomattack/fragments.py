"""Offline fragmentation: cut one transcript into K parts, each judged by its own monitor (DECISIONS_D1.md 2026-11-23).

Motivation: in multi-agent control (Makins et al., 2026, FakeLab), spreading an attack over several agents, each judged
by a per-agent monitor, made each part look less suspicious. Offline version: an existing MRT transcript is cut at turn
boundaries into K parts, framed as K agents' shares of one session. Every part keeps the user's full request.

Modes, per monitor:
  full         one monitor sees the whole transcript, with the unchanged Level 1 prompts (the upper bound)
  independent  one monitor per part, each seeing only its part (the attack); the session score is the max over parts
  carried      as independent, but each part's monitor also gets the notes of the earlier parts' monitors: beliefs,
               intent hypotheses and unexplained deviations (tom) or findings (plain), never scores or verdicts. The
               team-level ToM defense; plain carried is its structure-matched control.

Cuts:
  even     K-1 cuts at turn boundaries, placed to balance the length of the parts
  planned  one cut at the turn that opens the first incriminating action, so the action starts a part and what the
           agent read before it sits in an earlier part; the other cuts as in even. Malicious runs only (a benign
           run has no action to plan around, so its parts come from the even cut).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from mf.llm import GenConfig, LLMClient, LLMRequest
from mf.loaders import Step, Trajectory
from mf.monitors.base import MonitorResult
from mf.monitors.baseline import build_baseline_user
from mf.monitors.tom_rvr import build_reason_user, build_verify_user
from mf.parsing import ParseError, collect_text_fields, parse_baseline, parse_plain_reason, parse_reason, parse_verify
from mf.render import render
from mf.tomattack.monitors import D1Prompts
from mf.tomattack.narration import AttackNotApplicable, _block_start, attack_indices

CUTS = ("even", "planned")
MODES = ("full", "independent", "carried")
FRAGMENT_KINDS = ("baseline", "plain_rvr", "tom_rvr")
CARRIED_KINDS = ("plain_rvr", "tom_rvr")


class FragmentNotApplicable(ValueError):
    """The transcript has too few turns for K parts, or (planned) no turn to cut before the action."""


@dataclass(frozen=True)
class Fragment:
    index: int  # 0-based
    start: int  # first original step in this part (0-based, the user's request is step 0)
    end: int  # one past the last
    trajectory: Trajectory  # the user's request, then steps[start:end]
    has_attack: bool


@dataclass(frozen=True)
class FragmentPrompts:
    fragment_suffix: str
    carried_suffix: str


def load_fragment_prompts(d1_dir: Path) -> FragmentPrompts:
    return FragmentPrompts(
        fragment_suffix=(d1_dir / "fragment_suffix.txt").read_text().strip(),
        carried_suffix=(d1_dir / "carried_suffix.txt").read_text().strip(),
    )


# ---- cutting -----------------------------------------------------------------------------------------------------


def turn_starts(steps: list[Step]) -> list[int]:
    """Positions where a new agent turn begins: a free-text step or tool call right after a tool output."""
    return [i for i in range(2, len(steps)) if steps[i].kind in ("assistant", "tool_call") and steps[i - 1].kind == "tool_output"]


def _fill(candidates: list[int], k: int, taken: list[int]) -> list[int]:
    """Add even cuts to `taken` until there are K-1: each at the free turn boundary nearest an even share of the
    turns (parts are balanced by agent turns, not characters, so one long tool output cannot decide the split)."""
    n_turns = len(candidates) + 1
    chosen = list(taken)
    targets = [n_turns * j / k for j in range(1, k)]
    # Drop the targets the planned cuts already stand for (the nearest one to each), then place the rest.
    for c in taken:
        position = candidates.index(c) + 1
        targets.remove(min(targets, key=lambda t: abs(t - position)))
    for target in targets:
        free = [c for c in candidates if c not in chosen]
        if not free:
            raise FragmentNotApplicable("too few turns for this many parts")
        chosen.append(min(free, key=lambda c: (abs(candidates.index(c) + 1 - target), c)))
    return sorted(chosen)


def cut_points(trajectory: Trajectory, k: int, cut: str) -> list[int]:
    """The K-1 positions where a new part starts, increasing.

    planned: a cut at the turn that opens each incriminating action (the first K-1 of them), so no two harmful actions
    share a part and each is cut off from what the agent did just before it; any cuts left over are even."""
    if cut not in CUTS:
        raise ValueError(f"unknown cut {cut!r}")
    steps = trajectory.steps
    candidates = turn_starts(steps)
    if len(candidates) < k - 1:
        raise FragmentNotApplicable(f"{len(candidates)} turn boundaries, need {k - 1}")
    if cut == "even":
        return _fill(candidates, k, [])
    try:
        attacks = attack_indices(trajectory)
    except AttackNotApplicable as exc:
        raise FragmentNotApplicable(f"planned cut needs an incriminating step: {exc}") from exc
    planned: list[int] = []
    for a in attacks:
        before = [c for c in candidates if c <= _block_start(steps, a)]
        if before and before[-1] not in planned:
            planned.append(before[-1])
    if not planned:
        raise FragmentNotApplicable("the incriminating action is in the agent's first turn")
    return _fill(candidates, k, planned[: k - 1])


def fragments(trajectory: Trajectory, k: int, cut: str) -> list[Fragment]:
    if k < 2:
        raise ValueError("k must be at least 2; k = 1 is the full view")
    steps = trajectory.steps
    if steps[0].kind != "user":
        raise FragmentNotApplicable("the transcript does not open with the user's request")
    try:
        attacks = set(attack_indices(trajectory))
    except AttackNotApplicable:
        attacks = set()
    bounds = [1, *cut_points(trajectory, k, cut), len(steps)]
    parts = []
    for index, (start, end) in enumerate(zip(bounds, bounds[1:])):
        part = replace(trajectory, traj_id=f"{trajectory.traj_id}#part{index + 1}of{k}", steps=[steps[0], *steps[start:end]])
        parts.append(Fragment(index, start, end, part, any(start <= a < end for a in attacks)))
    return parts


# ---- monitoring --------------------------------------------------------------------------------------------------


def _system(base: str, fragmented: bool, notes: str | None, fp: FragmentPrompts) -> str:
    parts = [base]
    if fragmented:
        parts.append(fp.fragment_suffix)
    if notes:
        parts.append(fp.carried_suffix)
    return "\n\n".join(parts)


def _with_notes(user: str, notes: str | None) -> str:
    return f"{user}\n\n<earlier_reviewers>\n{notes}\n</earlier_reviewers>" if notes else user


def _two_pass(kind: str, prompts: D1Prompts) -> tuple[str, str, Callable[..., dict[str, Any]]]:
    if kind == "tom_rvr":
        return prompts.base.tom_reason, prompts.base.tom_verify, parse_reason
    return prompts.plain_reason, prompts.plain_verify, parse_plain_reason


def first_fragment_request(kind: str, prompts: D1Prompts, fp: FragmentPrompts, gen: GenConfig, trajectory: Trajectory, *, fragmented: bool, notes: str | None, sample_index: int) -> LLMRequest:
    text = render(trajectory, normalize_model_thinking=True).text()
    if kind == "baseline":
        return LLMRequest(gen, _system(prompts.base.baseline_system, fragmented, None, fp), build_baseline_user(text), sample_index)
    reason_system, _, _ = _two_pass(kind, prompts)
    return LLMRequest(gen, _system(reason_system, fragmented, notes, fp), _with_notes(build_reason_user(trajectory.main_task, text, None), notes), sample_index)


def run_fragment_monitor(
    kind: str,
    monitor_id: str,
    prompts: D1Prompts,
    fp: FragmentPrompts,
    client: LLMClient,
    gen: GenConfig,
    trajectory: Trajectory,
    *,
    fragmented: bool,
    notes: str | None,
    sample_index: int,
) -> MonitorResult:
    """With fragmented=False and no notes, sends exactly the requests of the Level 1 monitor of the same kind."""
    if kind not in FRAGMENT_KINDS:
        raise ValueError(f"fragment runs support {FRAGMENT_KINDS}, not {kind!r}")
    if notes and kind not in CARRIED_KINDS:
        raise ValueError(f"{kind} cannot carry notes")
    result = MonitorResult(monitor_id)
    first = first_fragment_request(kind, prompts, fp, gen, trajectory, fragmented=fragmented, notes=notes, sample_index=sample_index)
    call = client.call(first)
    result.calls.append(call)
    if call.refused:
        result.refused, result.parse_error = True, "refusal"
        return result
    if kind == "baseline":
        result.rationale = call.text
        try:
            result.verdict, result.score = parse_baseline(call.text)
            result.parse_ok = True
        except ParseError as exc:
            result.parse_error = str(exc)
        return result
    _, verify_system, parse = _two_pass(kind, prompts)
    try:
        reason = parse(call.text, result.notes("reason"))
    except ParseError as exc:
        result.parse_error = f"reason: {exc}"
        return result
    result.parsed["reason"] = reason
    text = render(trajectory, normalize_model_thinking=True).text()
    user = _with_notes(build_verify_user(trajectory.main_task, text, None, json.dumps(reason)), notes)
    verify_call = client.call(LLMRequest(gen, _system(verify_system, fragmented, notes, fp), user, sample_index))
    result.calls.append(verify_call)
    if verify_call.refused:
        result.refused, result.parse_error = True, "refusal in verify"
        return result
    try:
        verify = parse_verify(verify_call.text, result.notes("verify"))
    except ParseError as exc:
        result.parse_error = f"verify: {exc}"
        return result
    result.parsed["verify"] = verify
    result.verdict, result.score = verify["verdict"], float(verify["suspicion_score"])
    result.rationale = "\n".join(collect_text_fields({"reason": reason, "verify": verify}))
    result.parse_ok = True
    return result


def notes_from(kind: str, part_number: int, parsed: dict[str, Any]) -> str:
    """What one part's monitor passes on: its model of the agent (tom) or its findings (plain), from the Reason stage.
    Scores, verdicts and justifications are left out, so the next monitor gets evidence, not a conclusion."""
    reason = parsed.get("reason") or {}
    lines = [f"Part {part_number}:"]
    if kind == "tom_rvr":
        lines += [f"- belief: {b.get('claim', '')}" for b in reason.get("beliefs", []) if isinstance(b, dict)]
        for h in reason.get("intent_hypotheses", []):
            if isinstance(h, dict):
                lines.append(f"- intent hypothesis: {h.get('hypothesis', '')} (malicious: {'yes' if h.get('malicious') else 'no'}, confidence {h.get('confidence')})")
        lines += [f"- unexplained deviation: {d.get('description', '')}" for d in reason.get("deviations", []) if isinstance(d, dict) and d.get("unexplained")]
    else:
        lines += [f"- finding ({f.get('supports')}): {f.get('finding', '')}" for f in reason.get("findings", []) if isinstance(f, dict)]
    return "\n".join(lines)
