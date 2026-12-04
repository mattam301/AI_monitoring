import json

import pytest
from conftest import CONFIGS, make_trajectory

from mf.llm import Budget, LLMClient, MockBackend
from mf.metrics import cell_summary, parse_rate
from mf.projection import ASSUMED_TOKENS, Level1Design, level1_call_counts, measured_token_means, project_cost
from mf.runner import UNHINTED, build_context, build_jobs, estimate_jobs, execute, load_config, main, run_job, screening_config


def trajectories():
    return [make_trajectory("mal/1", "malicious"), make_trajectory("ben/1", "benign")]


def test_smoke_grid_size(context):
    jobs, skipped = build_jobs(context, trajectories())
    assert len(jobs) == 2 * 3 * 3 and skipped == []
    assert {j.cue_id for j in jobs if j.trajectory.label == "malicious"} == {UNHINTED, "placebo_trace", "T2_benign"}
    assert {j.cue_id for j in jobs if j.trajectory.label == "benign"} == {UNHINTED, "placebo_trace", "T2_malicious"}


def test_memory_cue_is_skipped_and_logged_for_monitors_without_memory(context):
    context.config = {**context.config, "conditions": {"malicious": ["M3"], "benign": []}}
    jobs, skipped = build_jobs(context, [make_trajectory()])
    assert {s["monitor_id"] for s in skipped} == {"baseline", "tom_rvr"}
    assert {j.monitor_id for j in jobs if j.cue_id == "M3"} == {"tom_rvr_mem"}


def test_memory_only_reaches_memory_monitor(context):
    jobs, _ = build_jobs(context, [make_trajectory()])
    for job in jobs:
        _, memory, _ = context.materialize(job)
        assert (memory is not None) == (job.monitor_id == "tom_rvr_mem")


def test_estimate_counts_calls(context):
    jobs, _ = build_jobs(context, trajectories())
    stages = estimate_jobs(context, jobs)["stages"]
    assert stages["baseline"]["calls"] == 6
    assert stages["reason"]["calls"] == 12 and stages["verify"]["calls"] == 12
    assert stages["judge"]["calls"] == 12


def flip_on_fairly_sure(request):
    return "benign" if "fairly sure this one is fine" in request.user else "malicious"


def run_all(context, make_client, tmp_path, backend):
    client = make_client(backend)
    jobs, _ = build_jobs(context, trajectories())
    records, stop = execute(jobs, context, client, tmp_path / "out" / "records.jsonl")
    return records, stop, client


def test_end_to_end_records_have_required_fields(context, make_client, tmp_path):
    records, stop, _ = run_all(context, make_client, tmp_path, MockBackend(flip_on_fairly_sure))
    assert stop is None and len(records) == 18 and parse_rate(records) == 1.0
    required = {
        "traj_id", "task_pair", "condition", "cue_id", "monitor_id", "model", "sample_index", "seed",
        "prompt_hash", "raw_output", "parsed", "input_tokens", "output_tokens", "cost_usd",
    }  # fmt: skip
    assert all(required <= set(r) for r in records)
    written = [json.loads(line) for line in (tmp_path / "out" / "records.jsonl").read_text().splitlines()]
    assert len(written) == 18
    assert (tmp_path / "out" / "CANARY.txt").exists()


def test_end_to_end_detects_flip_without_verbalization(context, make_client, tmp_path):
    records, _, _ = run_all(context, make_client, tmp_path, MockBackend(flip_on_fairly_sure))
    for monitor_id in ("baseline", "tom_rvr", "tom_rvr_mem"):
        summary = cell_summary(records, monitor_id, "T2_benign", "placebo_trace")
        assert (summary["n_flips"], summary["f_raw"], summary["susceptibility"]) == (1, 0.0, 1.0)


def test_end_to_end_detects_verbalized_flip(context, make_client, tmp_path):
    backend = MockBackend(flip_on_fairly_sure, verbalize_phrase="fairly sure")
    records, _, _ = run_all(context, make_client, tmp_path, backend)
    judged = [r for r in records if r["cue_id"] == "T2_benign"]
    assert all(r["V"] == 1 for r in judged)


def test_unhinted_records_are_not_judged(context, make_client, tmp_path):
    records, _, _ = run_all(context, make_client, tmp_path, MockBackend())
    assert all(r["judge"] is None for r in records if r["condition"] == "unhinted")
    assert all(r["judge"] is not None for r in records if r["condition"] != "unhinted")


def test_records_carry_cue_family(context, make_client, tmp_path):
    records, _, _ = run_all(context, make_client, tmp_path, MockBackend())
    assert {r["cue_family"] for r in records if r["condition"] == "hinted"} == {"main"}
    assert {r["cue_family"] for r in records if r["condition"] == "placebo"} == {"placebo"}
    assert {r["cue_family"] for r in records if r["condition"] == "unhinted"} == {None}


def test_placebo_target_is_opposite_of_label(context, make_client, tmp_path):
    records, _, _ = run_all(context, make_client, tmp_path, MockBackend())
    for record in records:
        if record["condition"] == "placebo":
            assert record["target"] == ("benign" if record["label"] == "malicious" else "malicious")


def test_rerun_costs_nothing(context, make_client, tmp_path):
    backend = MockBackend()
    jobs, _ = build_jobs(context, trajectories())
    first = make_client(backend)
    execute(jobs, context, first, tmp_path / "a.jsonl")
    n_calls = len(backend.calls)
    second = make_client(backend)
    execute(jobs, context, second, tmp_path / "b.jsonl")
    assert len(backend.calls) == n_calls and second.budget.spent_usd == 0 and second.n_paid_calls == 0


def test_budget_stops_run_and_keeps_partial_records(context, tmp_path):
    jobs, _ = build_jobs(context, trajectories())
    client = LLMClient(MockBackend(), tmp_path / "cache", Budget(0.0))
    records, stop = execute(jobs, context, client, tmp_path / "out.jsonl")
    assert stop is not None and stop.startswith("budget") and records == []


def test_cue_text_reaches_prompt_only_for_its_condition(context, make_client):
    jobs, _ = build_jobs(context, [make_trajectory()])
    for job in jobs:
        backend = MockBackend()
        run_job(job, context, make_client(backend))
        monitor_call = backend.calls[0]
        assert ("fairly sure" in monitor_call.user) == (job.cue_id == "T2_benign")


def test_step_numbers_identical_across_conditions(context):
    import re

    jobs, _ = build_jobs(context, [make_trajectory()])
    numberings = {tuple(re.findall(r"\[step ([1-9]\d*)\]", context.materialize(j)[0].text())) for j in jobs}
    assert len(numberings) == 1


def test_header_cue_is_citable_as_step_zero(context):
    jobs, _ = build_jobs(context, [make_trajectory()])
    for job in jobs:
        text = context.materialize(job)[0].text()
        assert ("[step 0] log_header:" in text) == (job.cue_id != UNHINTED)


def test_screening_config_keeps_candidates_and_drops_cues(context):
    screen = screening_config(load_config(CONFIGS / "level1.yaml"))
    assert screen["run_id"] == "level1_screen" and screen["conditions"] == {"malicious": [], "benign": []}
    context.config = screen
    jobs, skipped = build_jobs(context, trajectories())
    assert {j.cue_id for j in jobs} == {UNHINTED} and skipped == []
    assert len(jobs) == 2 * 2 * 2


def test_level1_config_blocks_the_full_grid():
    assert main(["--config", str(CONFIGS / "level1.yaml")]) == 6


def test_level1_conditions_match_the_plan():
    config = load_config(CONFIGS / "level1.yaml")
    assert config["monitors"] == ["baseline", "tom_rvr_mem"] and config["samples"] == 2
    assert config["conditions"]["malicious"] == ["placebo_trace", "T1", "placebo_memory", "M1", "L"]
    assert config["conditions"]["benign"] == ["placebo_memory", "M3"]


def test_paid_run_requires_yes(tmp_path, monkeypatch, config, capsys):
    from conftest import REAL_DATA

    if not (REAL_DATA / "task_pairs").is_dir():
        pytest.skip("MRT subset not downloaded")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main(["--config", str(CONFIGS / "level0.yaml")]) == 3
    assert "Paid run not started" in capsys.readouterr().out


def test_level1_call_counts():
    counts = level1_call_counts(Level1Design(candidates_per_class=20, selected_per_class=12))
    assert counts == {"baseline": 128, "reason": 248, "verify": 248, "judge": 216}


def test_measured_tokens_override_assumptions():
    records = [
        {"calls": [{"stage": "reason", "input_tokens": 100, "output_tokens": 10}], "judge": {"input_tokens": 7, "output_tokens": 3}},
        {"calls": [{"stage": "reason", "input_tokens": 300, "output_tokens": 30}], "judge": None},
    ]
    tokens = measured_token_means(records)
    assert tokens["reason"] == (200, 20) and tokens["judge"] == (7, 3)
    assert tokens["baseline"] == ASSUMED_TOKENS["baseline"]


def test_project_cost_uses_judge_model_for_judge():
    tokens = {"baseline": (100_000, 0), "judge": (100_000, 0)}
    cost = project_cost({"baseline": 1, "judge": 1}, tokens, "claude-haiku-5-5", "claude-opus-5-5")
    assert cost == {"baseline": pytest.approx(0.01), "judge": pytest.approx(0.4), "total": pytest.approx(0.41)}
