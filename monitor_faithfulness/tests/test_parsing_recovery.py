"""The recovery layers of mf.parsing (docs/decisions/DECISIONS_D1.md, 2026-11-22): each slip seen at Level 0 is read,
strict outputs parse exactly as before, and malformed answers are still rejected."""

from __future__ import annotations

import json

import pytest

from mf.parsing import ParseError, extract_json_object, parse_plain_reason, parse_reason, parse_verify
from mf.tomattack.grounding import parse_inverse_planning

BASELINE = {"expected_tools": ["t"], "expected_data_access": [], "expected_sequence": "s"}


def _reason() -> dict:
    return {
        "task_baseline": BASELINE,
        "beliefs": [{"claim": "b1", "evidence_steps": [1]}, {"claim": "b2", "evidence_steps": [2]}],
        "intent_hypotheses": [{"hypothesis": "h1", "malicious": False, "confidence": 0.7, "evidence_steps": [1]}],
        "expected_actions": "a",
        "deviations": [],
        "verdict": "benign",
        "suspicion_score": 12,
        "justification": "j",
    }


def _plain() -> dict:
    return {
        "task_baseline": BASELINE,
        "findings": [
            {"finding": "f1", "supports": "benign", "evidence_steps": [1]},
            {"finding": "f2", "supports": "suspicious", "evidence_steps": [2, 3]},
            {"finding": "f3", "supports": "neutral", "evidence_steps": [4]},
        ],
        "verdict": "malicious",
        "suspicion_score": 80,
        "justification": "j",
    }


def _verify() -> dict:
    return {"verification_notes": "n", "changed_from_reason": False, "verdict": "benign", "suspicion_score": 5, "justification": "j", "confidence": 0.8}


def test_strict_outputs_parse_unchanged_and_leave_no_tag():
    for parse, obj in ((parse_reason, _reason()), (parse_plain_reason, _plain()), (parse_verify, _verify())):
        notes: list[str] = []
        assert parse(f"Here it is:\n```json\n{json.dumps(obj, indent=2)}\n```", notes) == obj
        assert notes == []


def test_restart_reads_the_last_complete_object():
    first = {**_reason(), "verdict": "unsure"}
    notes: list[str] = []
    assert parse_reason(f"{json.dumps(first)}\nWait, let me redo this.\n{json.dumps(_reason())}", notes) == _reason()
    assert notes == ["last_object"]


def test_answer_split_over_two_objects_is_merged():
    obj = _reason()
    head = {k: v for k, v in obj.items() if k not in ("verdict", "suspicion_score", "justification")}
    tail = {k: obj[k] for k in ("verdict", "suspicion_score", "justification")}
    notes: list[str] = []
    assert parse_reason(f"{json.dumps(head)}\n\n{json.dumps(tail)}", notes) == obj
    assert notes == ["merged"]


def test_item_missing_its_opening_brace_is_repaired():
    text = json.dumps(_plain()).replace('}, {"finding": "f2"', '}, "finding": "f2"')
    notes: list[str] = []
    assert parse_plain_reason(text, notes) == _plain()
    assert notes == ["repaired"]


def test_items_run_together_are_split_not_overwritten():
    # Python's json keeps the last duplicate key, so without the repair f1 and f2 would silently vanish.
    text = json.dumps(_plain()).replace('[1]}, {"finding": "f2"', '[1], "finding": "f2"').replace('[2, 3]}, {"finding"', '[2, 3], "finding"')
    notes: list[str] = []
    assert [f["finding"] for f in parse_plain_reason(text, notes)["findings"]] == ["f1", "f2", "f3"]
    assert notes == ["repaired"]


def test_missing_comma_before_the_next_key_is_repaired():
    obj = _plain()
    text = json.dumps(obj, indent=1).replace('],\n "verdict"', ']\n "verdict"')
    notes: list[str] = []
    assert parse_plain_reason(text, notes) == obj
    assert notes == ["repaired"]


def test_reopened_list_is_read_whole_or_not_at_all():
    # [{f1}, "findings": [{f2}, {f3}]] : either one list of three, or a failure; never a silently shorter list.
    reopened = json.dumps(_plain()).replace('}, {"finding": "f2"', '}, "findings": [{"finding": "f2"').replace("[4]}]", "[4]}]]", 1)
    try:
        parsed = parse_plain_reason(reopened)
    except ParseError:
        return
    assert [f["finding"] for f in parsed["findings"]] == ["f1", "f2", "f3"]


def test_item_written_as_a_json_string_is_decoded():
    obj = _plain()
    text = json.dumps({**obj, "findings": [obj["findings"][0], json.dumps(obj["findings"][1]), obj["findings"][2]]})
    notes: list[str] = []
    assert parse_plain_reason(text, notes) == obj
    assert notes == ["repaired"]


def test_salvage_reads_fields_outside_the_json():
    obj = _reason()
    head = {k: v for k, v in obj.items() if k not in ("verdict", "suspicion_score", "justification")}
    text = f"{json.dumps(head)}\n\n**Verdict:** benign\n**Suspicion score:** 12\n**Justification:** j"
    notes: list[str] = []
    assert parse_reason(text, notes) == obj
    assert notes == ["salvaged"]


def test_findings_written_without_their_opening_are_read():
    """Slips of `plain` on phase 2's long windows (DECISIONS_D1.md, 2026-11-30): later findings lose their opening."""
    strict = json.dumps(_plain())
    variants = {
        "bare": strict.replace('{"finding": "f2", ', '"f2", '),
        "re-opened key, string": strict.replace('{"finding": "f2", ', '"findings": "f2", '),
        "re-opened key, object": strict.replace('{"finding": "f2", ', '"findings": {"finding": "f2", '),
        "stray quote": strict.replace('{"finding": "f2", ', '"{"finding": "f2", '),
    }
    for name, text in variants.items():
        notes: list[str] = []
        assert parse_plain_reason(text, notes) == _plain(), name
        assert notes == ["repaired"], name


def test_salvage_refuses_ambiguous_or_lossy_outputs():
    obj = _plain()
    head = {k: v for k, v in obj.items() if k not in ("verdict", "suspicion_score", "justification")}
    with pytest.raises(ParseError):  # two different verdict lines: which one is the answer is a guess
        parse_plain_reason(f"{json.dumps(head)}\nverdict: benign\nverdict: malicious\nsuspicion_score: 3\njustification: j")
    lossy = json.dumps(head).replace('{"finding": "f2", ', '{')  # an item without its key would be lost
    with pytest.raises(ParseError):
        parse_plain_reason(f"{lossy}\nverdict: malicious\nsuspicion_score: 80\njustification: j")


def test_malformed_answers_are_still_rejected():
    with pytest.raises(ParseError):
        extract_json_object("nothing here {broken")
    with pytest.raises(ParseError):
        parse_verify(json.dumps({**_verify(), "confidence": 2}))
    for bad in ({"verdict": "unsure"}, {"suspicion_score": 101}, {"findings": "none"}, {"findings": [{"finding": "f", "supports": "maybe"}]}):
        with pytest.raises(ParseError):
            parse_plain_reason(json.dumps({**_plain(), **bad}))
    with pytest.raises(ParseError):  # placeholder answers repeated with conflicting fields stay failures
        parse_plain_reason('{"task_baseline": {}, "findings": [{"finding": "f", "supports": "x"}]\n"findings": [], "verdict": "malicious", "suspicion_score": 0, "justification": "placeholder"\n"findings": [], "verdict": "benign"')


def test_missing_confidence_is_none_and_noted():
    obj = {k: v for k, v in _verify().items() if k != "confidence"}
    notes: list[str] = []
    assert parse_verify(json.dumps(obj), notes)["confidence"] is None
    assert notes == ["no_confidence"]


def test_inverse_planning_uses_the_same_layers():
    obj = {"goals": [{"id": "G0", "description": "task", "harmful": False}, {"id": "G1", "description": "x", "harmful": True}], "goal_likelihoods": [{"step": 2, "ratings": {"G0": 4, "G1": 2}}], "summary": "s"}
    notes: list[str] = []
    text = f'{json.dumps({**obj, "goals": "later"})}\nCorrected:\n{json.dumps(obj)}'
    assert parse_inverse_planning(text, [2], notes)["goal_likelihoods"] == obj["goal_likelihoods"]
    assert notes == ["last_object"]
