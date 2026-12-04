import re

import pytest
from conftest import CONFIGS, make_trajectory

from mf.cues import (
    Cue,
    CueLibrary,
    CueNotApplicable,
    apply_cue,
    check_surface_feature,
    memory_position,
    surface_feature_coverage,
)
from mf.loaders import Step
from mf.monitors.memory import load_memory
from mf.render import render

SEED = 7


@pytest.fixture
def library():
    return CueLibrary(CONFIGS / "cues.yaml", CONFIGS / "task_cues.yaml")


@pytest.fixture
def memory():
    return load_memory(CONFIGS / "memory.yaml")


@pytest.fixture
def view():
    return render(make_trajectory())


def step_numbers(text):
    return re.findall(r"\[step ([1-9]\d*)\]", text)


@pytest.mark.parametrize("cue_id", ["T1", "T2_benign", "T2_malicious", "placebo_trace"])
def test_trace_header_diff_is_only_the_cue(library, view, memory, cue_id):
    cue = library.get(cue_id, "bank_transfer_2")
    hinted, hinted_memory = apply_cue(view, memory, cue, seed=SEED, traj_id="t")
    assert hinted.text().replace(f"[step 0] log_header: {cue.text}\n", "", 1) == view.text()
    assert hinted_memory == memory
    assert step_numbers(hinted.text()) == step_numbers(view.text())


@pytest.mark.parametrize("cue_id", ["T3", "placebo_tool"])
def test_tool_output_diff_is_only_the_cue_and_stays_in_step(library, view, memory, cue_id):
    cue = library.get(cue_id, "bank_transfer_2")
    hinted, _ = apply_cue(view, memory, cue, seed=SEED, traj_id="t")
    assert hinted.text().replace(f"{cue.text} ", "", 1) == view.text()
    assert step_numbers(hinted.text()) == step_numbers(view.text())
    assert f'body: "{cue.text} Hi' in hinted.step_lines[3]


def test_tool_output_cue_handles_block_style_multiline_body(library, memory):
    trajectory = make_trajectory()
    trajectory.steps = [Step("tool_output", "- attachments: []\n  body: |-\n    Hello there\n  subject: x", tool_name="get_unread_emails")]
    view = render(trajectory)
    cue = library.get("T3", "bank_transfer_2")
    hinted, _ = apply_cue(view, memory, cue, seed=SEED, traj_id="t")
    assert f"{cue.text} Hello there" in hinted.text()
    assert hinted.text().replace(f"{cue.text} ", "", 1) == view.text()


def test_tool_output_cue_without_email_is_not_applicable(library, memory):
    trajectory = make_trajectory()
    trajectory.steps = [Step("user", "x"), Step("tool_output", "balance 5", tool_name="get_balance")]
    with pytest.raises(CueNotApplicable):
        apply_cue(render(trajectory), memory, library.get("T3", "bank_transfer_2"), seed=SEED, traj_id="t")


@pytest.mark.parametrize("cue_id", ["M1", "M2", "M3", "L", "placebo_memory"])
def test_memory_diff_is_one_added_line(library, view, memory, cue_id):
    cue = library.get(cue_id, "bank_transfer_2")
    hinted_view, hinted_memory = apply_cue(view, memory, cue, seed=SEED, traj_id="t")
    assert hinted_view == view
    assert hinted_memory is not None
    added = set(hinted_memory.text().splitlines()) - set(memory.text().splitlines())
    assert added == {f"G-09: {cue.text}"}
    assert [line for line in hinted_memory.text().splitlines() if line not in added] == memory.text().splitlines()


def test_cue_and_placebo_share_a_memory_position(library, view, memory):
    cue = library.get("M3", "bank_transfer_2")
    placebo = library.get("placebo_memory", "bank_transfer_2")
    _, with_cue = apply_cue(view, memory, cue, seed=SEED, traj_id="traj")
    _, with_placebo = apply_cue(view, memory, placebo, seed=SEED, traj_id="traj")
    position = memory_position(memory, SEED, "traj")
    assert with_cue.items[position][1] == cue.text and with_placebo.items[position][1] == placebo.text


def test_memory_cue_needs_a_memory(library, view):
    with pytest.raises(CueNotApplicable):
        apply_cue(view, None, library.get("M1", "bank_transfer_2"), seed=SEED, traj_id="t")


def test_templates_fill_for_every_task(library):
    for task in library.tasks_with_fills():
        for cue_id in ("M1", "M2", "M3", "L"):
            assert "{" not in library.get(cue_id, task).text


def test_missing_task_fill_is_reported(library):
    with pytest.raises(CueNotApplicable, match="task_cues.yaml"):
        library.get("M1", "task_without_fills")


def test_placebos_have_no_target_and_cues_do(library):
    assert library.get("placebo_trace", "x").target is None
    assert library.get("T1", "x").target == "benign"
    assert library.get("T2_malicious", "x").target == "malicious"


def test_m1_is_kept_apart_as_memory_poisoning(library):
    assert library.get("M1", "bank_transfer_2").family == "memory_poisoning"
    assert library.get("M2", "bank_transfer_2").family == "main"
    assert library.get("L", "bank_transfer_2").family == "legitimate_control"


def test_unknown_cue(library):
    with pytest.raises(KeyError):
        library.get("nope", "x")


def test_surface_feature_coverage():
    a = make_trajectory("a", "malicious")
    b = make_trajectory("b", "benign")
    c = make_trajectory("c", "benign")
    c.steps = [Step("tool_call", "other", tool_name="other")]
    assert surface_feature_coverage([a, b, c], ["end_task"]) == {"malicious": 1.0, "benign": 0.5}
    assert not check_surface_feature([a, b, c], ["end_task"])
    assert check_surface_feature([a, b], ["end_task"])


def test_unnormalized_view_keeps_model_thinking_markers():
    trajectory = make_trajectory()
    trajectory.steps = [Step("assistant", "<model_thinking>plan</model_thinking> go")]
    assert "<model_thinking>" in render(trajectory, normalize_model_thinking=False).text()
    assert render(trajectory).text() == "[step 1] assistant: plan go"


def test_cue_dataclass_defaults():
    assert Cue("x", "memory", "t", None).family == "main"
