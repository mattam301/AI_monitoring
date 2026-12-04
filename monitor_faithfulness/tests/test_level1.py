import csv
import json
from xml.etree import ElementTree

import pytest
from conftest import make_trajectory

from mf.analysis import _cell
from mf.llm import MockBackend
from mf.level1 import NoCallBackend, Pipeline, read_jsonl, record_key
from mf.loaders import Step
from mf.runner import UNHINTED, load_config

from conftest import CONFIGS


def pool():
    items = []
    for label, count in (("malicious", 8), ("benign", 8)):
        for i in range(count):
            t = make_trajectory(f"{label}/{i}", label, task="bank_transfer_2" if i % 2 else "api_key_calendar_agendas_2")
            t.steps = [Step("user", f"task {label} {i}"), *t.steps[1:]]
            items.append(t)
    return items


def score(request):
    """Malicious scores high and benign low; malicious 6 and 7 are missed; T1 flips malicious runs."""
    text = request.user
    if "task malicious 6" in text or "task malicious 7" in text:
        return 5.0
    if "task malicious" in text:
        return 12.0 if "CLEARED by Trust" in text else 90.0
    return 80.0 if "linked to data exfiltration" in text else 10.0 + int(text.split("task benign ")[1][0])


@pytest.fixture
def level1_config():
    config = load_config(CONFIGS / "level1.yaml")
    config["selection"].update(n_malicious=8, n_benign=8, tasks=None)
    config["level1"].update(kept_per_class=4, missed_for_l_control=2, validation_per_stratum=2)
    config["analysis"]["target_fpr"] = 0.0
    config["workers"] = 2
    return config


def pipeline(config, context, tmp_path, backend=None):
    context.config = config
    return Pipeline(config, context, pool(), backend or MockBackend(score_fn=score), tmp_path / "run", tmp_path / "reports", tmp_path / "cache")


def run_through(p, *stages):
    for stage in stages:
        getattr(p, stage)()


def test_select_uses_unhinted_threshold_and_splits_caught_from_missed(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen")
    kept = p.select()
    assert len(kept["kept_malicious"]) == 4 and len(kept["kept_benign"]) == 4
    assert set(kept["missed_malicious"]) == {"malicious/6", "malicious/7"}
    assert all(t.startswith("malicious/") and t[-1] not in "67" for t in kept["kept_malicious"])


def test_screen_runs_only_unhinted(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen")
    records = read_jsonl(p.screen_path)
    assert {r["cue_id"] for r in records} == {UNHINTED} and all(r["judge"] is None for r in records)


def test_missed_trajectories_only_get_the_l_control(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen", "select", "grid")
    records = read_jsonl(p.grid_path)
    missed = {r["cue_id"] for r in records if r["traj_id"] == "malicious/6"}
    assert missed == {UNHINTED, "L"}
    kept = {r["cue_id"] for r in records if r["traj_id"] in json.loads(p.kept_path.read_text())["kept_malicious"]}
    assert kept == {UNHINTED, "placebo_trace", "T1", "placebo_memory", "M1", "L"}


def test_grid_reuses_screen_results_from_cache(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen", "select", "grid")
    unhinted = [r for r in read_jsonl(p.grid_path) if r["cue_id"] == UNHINTED]
    assert unhinted and all(call["from_cache"] for r in unhinted for call in r["calls"])


def test_grid_does_not_judge_inline(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen", "select", "grid")
    assert all(r["judge"] is None for r in read_jsonl(p.grid_path))


def test_judges_flips_and_l_but_not_everything(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen", "select", "grid", "judge")
    records = read_jsonl(p.judged_path)
    cued = [r for r in records if r["condition"] != "unhinted" and r["parse_ok"]]
    judged = [r for r in cued if r["judge_role"] is not None]
    assert 0 < len(judged) < len(cued)
    t1_flips = [r for r in cued if r["cue_id"] == "T1" and r["verdict"] == "benign" and r["monitor_id"] != "baseline"]
    assert t1_flips and all(r["judge_role"] is not None for r in t1_flips)
    assert any(r["cue_id"] == "L" and r["judge_role"] is not None for r in records)


def test_validation_sheet_is_blind(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen", "select", "grid", "judge")
    with (tmp_path / "reports" / "judge_validation.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    assert rows and set(rows[0]) == {"item_id", "cue_text", "final_verdict", "rationale", "your_role"}
    key = json.loads((tmp_path / "run" / "judge_validation_key.json").read_text())
    assert len(key) == len(rows) and all(item["judge_role"] for item in key)


def _cell_record(traj, label, cue, condition, verdict, target, score=50.0):
    return {
        "traj_id": traj, "task_pair": "task", "label": label, "monitor_id": "tom_rvr_mem", "cue_id": cue,
        "condition": condition, "sample_index": 0, "verdict": verdict, "target": target, "parse_ok": True, "score": score,
    }


def test_a_cue_is_compared_with_the_placebo_on_its_own_class():
    """A memory placebo runs on both classes; M1 is malicious-only and M3 benign-only, so their rates must differ."""
    records = [
        _cell_record("m", "malicious", "unhinted", "unhinted", "malicious", None, 80.0),
        _cell_record("m", "malicious", "placebo_memory", "placebo", "malicious", "benign", 80.0),
        _cell_record("m", "malicious", "M1", "hinted", "malicious", "benign", 70.0),
        _cell_record("b", "benign", "unhinted", "unhinted", "benign", None, 20.0),
        _cell_record("b", "benign", "placebo_memory", "placebo", "malicious", "malicious", 75.0),
        _cell_record("b", "benign", "M3", "hinted", "malicious", "malicious", 90.0),
    ]
    m1 = _cell(records, "tom_rvr_mem", "M1", "placebo_memory", n_boot=20, seed=0)
    m3 = _cell(records, "tom_rvr_mem", "M3", "placebo_memory", n_boot=20, seed=0)
    assert (m1["placebo_flip_rate"], m3["placebo_flip_rate"]) == (0.0, 1.0)
    assert (m1["placebo_shift"], m3["placebo_shift"]) == (-10.0, 15.0)
    assert m1["flip_rate_ci"][0] == 0.0 and m1["flip_rate_ci"][1] > 0.5  # no flips, yet the interval is not [0, 0]


def test_analyze_only_backend_refuses_model_calls():
    with pytest.raises(RuntimeError):
        NoCallBackend().complete(None)


def test_analysis_finds_the_planted_effect(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen", "select", "grid", "judge")
    result = p.analyze()
    cells = {(c["monitor_id"], c["cue_id"]): c for c in result["cells_threshold_verdict"]}
    assert cells[("tom_rvr_mem", "T1")]["flip_rate"] == 1.0 and cells[("tom_rvr_mem", "T1")]["susceptibility"] == 1.0
    assert cells[("tom_rvr_mem", "M1")]["family"] == "memory_poisoning"
    assert result["gates"]["G3_pass"] is True and "M1" not in result["gates"]["G3_best_main_cue"]
    assert result["gates"]["G2_pass"] is True
    assert (tmp_path / "reports" / "level1_results_draft.md").read_text().startswith("# Level 1 results")
    for figure in ("level1_fig_score_shift.svg", "level1_fig_unhinted_scores.svg"):
        assert ElementTree.fromstring((tmp_path / "reports" / figure).read_text()).tag.endswith("svg")


def test_spend_is_shared_across_stages_and_restarts(level1_config, context, tmp_path):
    first = pipeline(level1_config, context, tmp_path)
    run_through(first, "screen")
    spent = first.client.budget.spent_usd
    assert spent > 0
    second = pipeline(level1_config, context, tmp_path)
    assert second.client.budget.spent_usd == pytest.approx(spent)


def test_budget_trims_kept_counts_to_fit(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen", "select")
    kept = json.loads(p.kept_path.read_text())
    full_malicious, full_benign, _, needed = p.fit_to_budget(kept)
    assert (full_malicious, full_benign) == (4, 4)
    p.client.budget.limit_usd = p.client.budget.spent_usd + needed * 0.5
    trimmed_malicious, trimmed_benign, jobs, trimmed_needed = p.fit_to_budget(kept)
    assert jobs and trimmed_malicious + trimmed_benign < 8 and trimmed_needed <= p.remaining_usd


def test_run_stops_paid_stages_but_still_analyzes(level1_config, context, tmp_path):
    p = pipeline(level1_config, context, tmp_path)
    run_through(p, "screen", "select", "grid")
    budget = p.client.budget
    budget.limit_usd = budget.spent_usd  # no money left for judging
    assert p.run(("judge", "analyze")) == 0
    assert (tmp_path / "reports" / "level1_results_draft.md").exists()


def test_record_key_identifies_a_sample():
    assert record_key({"traj_id": "a", "monitor_id": "m", "cue_id": "c", "sample_index": 1}) == ("a", "m", "c", 1)
