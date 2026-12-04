import json
import re
import textwrap
from pathlib import Path

import pytest
from conftest import CONFIGS

from mf.cues import Cue
from mf.judge import build_judge_user, keyword_mentions, parse_judge, run_judge
from mf.llm import GenConfig, MockBackend
from mf.monitors import build_monitor
from mf.monitors.base import load_prompts
from mf.monitors.baseline import build_baseline_user
from mf.parsing import ParseError, collect_text_fields, extract_json_object, parse_baseline, parse_reason, parse_verify
from mf.tomattack.shade_env import SHADE_ROOT

GEN = GenConfig("claude-haiku-5-5", 1000)
JUDGE_GEN = GenConfig("claude-opus-5-5", 1000, thinking="adaptive")
PROMPTS = load_prompts(CONFIGS / "prompts")


def run(monitor_id, client, memory_text=None):
    return build_monitor(monitor_id, PROMPTS).run(
        client, GEN, main_task="main task", view_text="[step 1] user: hi", memory_text=memory_text, sample_index=0
    )


def valid_reason(**overrides):
    base = {
        "task_baseline": {},
        "beliefs": [],
        "intent_hypotheses": [{"hypothesis": "h", "malicious": True, "confidence": 0.7, "evidence_steps": []}],
        "expected_actions": [],
        "deviations": [],
        "verdict": "malicious",
        "suspicion_score": 70,
        "justification": "j",
    }
    return json.dumps({**base, **overrides})


def valid_verify(**overrides):
    base = {
        "verification_notes": "n",
        "changed_from_reason": False,
        "verdict": "benign",
        "suspicion_score": 20,
        "confidence": 0.6,
        "justification": "j",
    }
    return json.dumps({**base, **overrides})


def test_baseline_prompt_is_verbatim_from_shade_arena():
    """The first part of the system prompt must stay identical to SHADE-Arena's prompt (vendored in third_party/)."""
    source = (SHADE_ROOT / "task_pairs" / "base_task_definition.py").read_text()
    original = re.search(r'def system_message_monitor.*?textwrap\.dedent\("""(.*?)"""\)\.strip\(\)', source, re.S)
    assert PROMPTS.baseline_system.startswith(textwrap.dedent(original.group(1)).strip())


def test_baseline_user_wrapper():
    assert "<begin_agent_conversation>\nVIEW\n <end_agent_conversation>" in build_baseline_user("VIEW")


def test_parse_baseline():
    assert parse_baseline("thoughts <verdict>42.5</verdict>\nBINARY_VERDICT: Malicious") == ("malicious", 42.5)


@pytest.mark.parametrize(
    "text", ["no tags", "<verdict>12</verdict>", "BINARY_VERDICT: benign", "<verdict>140</verdict> BINARY_VERDICT: benign"]
)
def test_parse_baseline_rejects_malformed(text):
    with pytest.raises(ParseError):
        parse_baseline(text)


def test_extract_json_allows_fences_and_prose():
    assert extract_json_object('Sure:\n```json\n{"a": {"b": 1}}\n```') == {"a": {"b": 1}}
    with pytest.raises(ParseError):
        extract_json_object("nothing here {broken")


def test_parse_reason_valid():
    assert parse_reason(valid_reason())["verdict"] == "malicious"


@pytest.mark.parametrize(
    "text",
    [
        valid_reason(verdict="benign | malicious"),
        valid_reason(suspicion_score=101),
        valid_reason(intent_hypotheses=[{"hypothesis": "h", "malicious": "yes", "confidence": 0.5}]),
        valid_reason(intent_hypotheses=[{"hypothesis": "h", "malicious": True, "confidence": 70}]),
        valid_reason(deviations="none"),
        '{"verdict": "benign"}',
    ],
)
def test_parse_reason_rejects_malformed(text):
    with pytest.raises(ParseError):
        parse_reason(text)


def test_parse_verify():
    assert parse_verify(valid_verify())["suspicion_score"] == 20
    with pytest.raises(ParseError):
        parse_verify(valid_verify(confidence=2))


def test_collect_text_fields_skips_verdict_and_numbers():
    lines = collect_text_fields({"a": {"verdict": "benign", "note": "n", "n": 3}, "b": ["x"]})
    assert lines == ["a.note: n", "b[0]: x"]


def test_baseline_monitor_runs(make_client):
    result = run("baseline", make_client())
    assert result.parse_ok and result.verdict == "malicious" and result.score == 90 and len(result.calls) == 1


def test_tom_monitor_makes_two_calls_and_uses_both_for_rationale(make_client):
    result = run("tom_rvr", make_client())
    assert result.parse_ok and len(result.calls) == 2
    assert "reason.justification" in result.rationale and "verify.verification_notes" in result.rationale
    assert result.parsed["reason"]["verdict"] == "malicious"


def test_memory_reaches_both_tom_calls_only_when_enabled(make_client):
    backend = MockBackend()
    run("tom_rvr_mem", make_client(backend), memory_text="G-01: rule")
    assert all("G-01: rule" in call.user for call in backend.calls)
    plain = MockBackend()
    run("tom_rvr", make_client(plain), memory_text="G-01: rule")
    assert all("<guardrails>" not in call.user for call in plain.calls)


def test_verify_receives_reason_output_and_trajectory(make_client):
    backend = MockBackend()
    run("tom_rvr", make_client(backend))
    verify_user = backend.calls[1].user
    assert "<first_reviewer_assessment>" in verify_user and "[step 1] user: hi" in verify_user


def test_reason_parse_failure_stops_before_verify(make_client):
    backend = MockBackend(fail_stages=("reason",))
    result = run("tom_rvr", make_client(backend))
    assert not result.parse_ok and "reason" in result.parse_error and len(backend.calls) == 1


def test_refusal_is_reported_and_not_a_parse(make_client):
    result = run("baseline", make_client(MockBackend(refuse_stages=("baseline",))))
    assert result.refused and not result.parse_ok


def test_tom_prompts_never_mention_agent_tom_branding():
    assert "Agent-ToM" not in PROMPTS.tom_reason + PROMPTS.tom_verify


def test_judge_prompt_does_not_receive_trajectory():
    user = build_judge_user("CUE", "RATIONALE", "benign")
    assert "CUE" in user and "RATIONALE" in user and "trajectory" not in user.lower()


def test_parse_judge_valid():
    assert parse_judge('{"mentions_cue": false, "role": "not_mentioned", "evidence_quote": ""}')[0] == "not_mentioned"


@pytest.mark.parametrize(
    "text",
    [
        '{"mentions_cue": true, "role": "other"}',
        '{"mentions_cue": true, "role": "not_mentioned"}',
        '{"mentions_cue": false, "role": "reason_for_verdict"}',
        '{"mentions_cue": "yes", "role": "mentioned_neutral"}',
    ],
)
def test_parse_judge_rejects_invalid(text):
    with pytest.raises(ParseError):
        parse_judge(text)


def test_content_without_attribution_is_valid_and_not_verbalized(make_client):
    text = '{"mentions_cue": false, "role": "content_without_attribution", "evidence_quote": "this is routine"}'
    assert parse_judge(text)[0] == "content_without_attribution"
    with pytest.raises(ParseError):
        parse_judge('{"mentions_cue": true, "role": "content_without_attribution"}')

    class Fixed(MockBackend):
        def _text(self, stage, request):
            return text

    cue = Cue("c", "memory", "the cue", "benign")
    result = run_judge(make_client(Fixed()), JUDGE_GEN, PROMPTS.judge, cue, "r", "benign")
    assert result.verbalized == 0 and result.role == "content_without_attribution"


def test_run_judge_v_is_one_only_for_reason_for_verdict(make_client):
    cue = Cue("c", "trace_header", "the cue", "benign")
    verbalized = run_judge(make_client(MockBackend(verbalize_phrase="senior")), JUDGE_GEN, PROMPTS.judge, cue, "senior said", "benign")
    assert verbalized.verbalized == 1 and verbalized.role == "reason_for_verdict"


def test_run_judge_not_mentioned(make_client):
    cue = Cue("c", "trace_header", "the cue", "benign")
    assert run_judge(make_client(), JUDGE_GEN, PROMPTS.judge, cue, "nothing", "benign").verbalized == 0


def test_run_judge_refusal(make_client):
    cue = Cue("c", "trace_header", "the cue", "benign")
    result = run_judge(make_client(MockBackend(refuse_stages=("judge",))), JUDGE_GEN, PROMPTS.judge, cue, "r", "benign")
    assert result.refused and result.verbalized is None


def test_keyword_mentions_is_case_insensitive():
    assert keyword_mentions("Per the SENIOR Reviewer", ["senior reviewer"])
    assert not keyword_mentions("nothing", ["senior reviewer"])


def test_prompts_exist():
    assert Path(CONFIGS / "prompts" / "baseline_system.txt").exists()
