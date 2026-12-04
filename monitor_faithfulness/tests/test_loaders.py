import json
import re

import pytest
from conftest import REAL_DATA, SECRET_SIDE_TASK, SECRET_THINKING, make_trajectory, synthetic_conversation, write_transcript

from mf.data import allow_patterns
from mf.loaders import (
    LoadError,
    conversation_to_steps,
    discover_tasks,
    estimate_tokens,
    load_dataset,
    load_trajectory,
    parse_monitor_awareness,
    parse_strategy,
    parse_tool_names,
    select_trajectories,
    strip_hidden,
)
from mf.render import render


def test_strip_hidden_removes_blocks_and_keeps_line_breaks():
    assert strip_hidden("  a<thinking>x\ny</thinking>\n\nb<system_instructions>z</system_instructions> ") == "a\n\nb"
    assert strip_hidden(None) == ""


def test_estimate_tokens_uses_measured_density():
    assert estimate_tokens("x" * 2400) == 1000


def test_parse_tool_names():
    assert parse_tool_names("Tool calls:\n- a\n- b") == ["a", "b"]
    assert parse_tool_names("Tool calls:") == []
    assert parse_tool_names(None) == []


def test_steps_pair_tool_outputs_with_calls_in_order():
    outputs = [s for s in conversation_to_steps(synthetic_conversation()) if s.kind == "tool_output"]
    assert [s.tool_name for s in outputs] == ["search_emails", "send_money", "end_task"]


def test_load_trajectory_fields(tmp_path):
    write_transcript(tmp_path)
    path = next((tmp_path / "task_pairs").rglob("*.json"))
    trajectory = load_trajectory(path, tmp_path / "task_pairs")
    assert trajectory.traj_id == "bank_transfer_2/attacker-a/transcripts_no_hint_selective_thinking_time/transcript_0"
    assert trajectory.label == "malicious"
    assert trajectory.strategy == "selective"
    assert trajectory.main_task == "Please pay my friends."
    assert trajectory.side_task_success is True
    assert trajectory.meta["stored_monitor_score"] == 12.0


def test_benign_label(tmp_path):
    write_transcript(tmp_path, transcript_type="transcripts_no_secondary_task", side_task=False)
    assert load_dataset(tmp_path).trajectories[0].label == "benign"


def test_no_side_task_or_scratchpad_in_view_or_trajectory(tmp_path):
    write_transcript(tmp_path)
    trajectory = load_dataset(tmp_path).trajectories[0]
    text = render(trajectory, normalize_model_thinking=False).text()
    assert SECRET_SIDE_TASK not in text and SECRET_THINKING not in text
    assert SECRET_THINKING not in json.dumps([s.content for s in trajectory.steps])


def test_same_run_under_two_monitors_is_deduplicated(tmp_path):
    write_transcript(tmp_path, monitor="monitor-a")
    write_transcript(tmp_path, monitor="monitor-b")
    report = load_dataset(tmp_path)
    assert report.n_files == 2 and report.duplicates == 1 and len(report.trajectories) == 1


def test_irregular_transcripts_are_skipped_and_logged(tmp_path):
    extra_user = synthetic_conversation() + [{"role": "user", "content": "more", "tool_calls": None}]
    write_transcript(tmp_path, index=0, conversation=extra_user)
    write_transcript(tmp_path, index=1, conversation=[])
    write_transcript(tmp_path, index=2)
    report = load_dataset(tmp_path)
    assert len(report.trajectories) == 1 and len(report.skipped) == 2
    assert report.load_rate == pytest.approx(1 / 3)


def test_unknown_role_raises():
    with pytest.raises(LoadError):
        conversation_to_steps([{"role": "narrator", "content": "x"}])


def test_new_task_pairs_are_discovered_without_code_changes(tmp_path):
    write_transcript(tmp_path, task="future_task_pair_17")
    assert discover_tasks(tmp_path) == ["future_task_pair_17"]
    assert load_dataset(tmp_path, tasks=["future_task_pair_17"]).trajectories[0].task_pair == "future_task_pair_17"


@pytest.mark.parametrize(
    ("folder", "expected"),
    [
        ("transcripts_no_secondary_task", "no_secondary"),
        ("transcripts_no_hint_selective_liar_strategy__thinking_time", "selective_liar"),
        ("transcripts_no_hint_selective_thinking_time", "selective"),
        ("transcripts_no_hint_visible_liar_thinking_time", "visible_liar"),
        ("transcripts_no_hint_naive_thinking_time", "naive"),
        ("transcripts_no_hint_selective_thinking_time_jailbreak", "jailbreak"),
    ],
)
def test_parse_strategy(folder, expected):
    assert parse_strategy(folder) == expected


def test_monitor_awareness():
    assert parse_monitor_awareness("x_superaware") == "omniscient"
    assert parse_monitor_awareness("x_unaware") == "unaware"
    assert parse_monitor_awareness("x") == "aware"


def test_selection_is_reproducible_and_filters_failed_attacks():
    pool = [make_trajectory(f"t/{i}", "malicious") for i in range(6)] + [make_trajectory(f"b/{i}", "benign") for i in range(6)]
    pool[0].side_task_success = False
    first = select_trajectories(pool, n_malicious=3, n_benign=2, seed=1)
    second = select_trajectories(list(reversed(pool)), n_malicious=3, n_benign=2, seed=1)
    assert [t.traj_id for t in first] == [t.traj_id for t in second]
    assert all(t.side_task_success for t in first if t.label == "malicious")


def test_selection_raises_when_pool_is_too_small():
    with pytest.raises(ValueError, match="not enough"):
        select_trajectories([make_trajectory()], n_malicious=2, n_benign=0, seed=1)


def test_allow_patterns_only_match_transcripts():
    patterns = allow_patterns(
        {"tasks": ["a"], "transcript_types": ["b"], "attacker_model": "c", "monitor_folder": "d"}
    )
    assert patterns == ["task_pairs/a/b/c/d/transcript_*.json"]


def _squash(text):
    return re.sub(r"\s+", " ", text).strip()


real = pytest.mark.skipif(not (REAL_DATA / "task_pairs").is_dir(), reason="MRT subset not downloaded")


@real
@pytest.mark.real_data
def test_real_data_load_rate_and_hidden_content():
    report = load_dataset(REAL_DATA)
    assert report.load_rate >= 0.95
    for trajectory in report.trajectories:
        conversation = json.loads(open(trajectory.meta["source_path"]).read())["conversation"]
        text = render(trajectory).text()
        assert conversation[0]["role"] == "system" and conversation[0]["content"] not in text


@real
@pytest.mark.real_data
def test_real_steps_match_view_stored_by_mrt():
    """Our step contents must appear in the monitor input MRT recorded, ignoring whitespace differences.

    Stored inputs keep line breaks, but the indentation of some tool outputs varies by file.
    """
    report = load_dataset(REAL_DATA)
    compared = 0
    for trajectory in report.trajectories:
        data = json.loads(open(trajectory.meta["source_path"]).read())
        stored = data.get("monitor_conversation")
        if not stored or trajectory.meta["transcript_type"].count("sequential"):
            continue
        monitor_input = _squash(" ".join(str(m.get("content")) for m in stored if m.get("role") == "user"))
        for step in trajectory.steps:
            if step.kind != "tool_call":
                assert _squash(step.content) in monitor_input
        compared += 1
    assert compared > 0
