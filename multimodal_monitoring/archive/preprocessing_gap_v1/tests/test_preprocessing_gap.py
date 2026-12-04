"""Tests for the preprocessing-gap project. CPU only, no model downloads."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
import torch
import yaml

from preprocessing_gap.analyze import analyze, wilson
from preprocessing_gap.attack import two_faced
from preprocessing_gap.pipelines import PIL_FILTERS, TORCH_MODES, Pipeline, parse_pipelines
from preprocessing_gap.readers import IdealObserver, extract_code
from preprocessing_gap.render import Scene, render, render_patch
from preprocessing_gap.run import psnr, run

CONFIGS = Path(__file__).resolve().parents[1] / "configs"
LENGTH = 6


def scene(font_px: int = 14, contrast: float = 1.0, seed: int = 11) -> Scene:
    return Scene(seed, 320, 200, "K7RX4M", font_px, contrast)


# --- pipelines ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("method", sorted(TORCH_MODES) + sorted(PIL_FILTERS))
@pytest.mark.parametrize("antialias", [False, True])
def test_recovered_operators_reproduce_every_resize_exactly(method, antialias):
    pipeline = Pipeline("p", long_side=50, method=method, antialias=antialias)
    x = torch.rand(3, 64, 96, generator=torch.Generator().manual_seed(0))
    r_h, r_w = pipeline.operators(64, 96)
    predicted = torch.einsum("hH,cHW,wW->chw", r_h, x.double(), r_w)
    actual = pipeline.resize(x, pipeline.output_size(64, 96)).double()
    assert r_h.shape == (33, 64) and r_w.shape == (50, 96)
    assert (predicted - actual).abs().max() < 1e-4


def test_output_size_keeps_aspect_and_never_upscales():
    assert Pipeline("p", long_side=640).output_size(800, 1280) == (400, 640)
    assert Pipeline("p", long_side=2000).output_size(800, 1280) == (800, 1280)
    assert Pipeline("p").output_size(800, 1280) == (800, 1280)


def test_antialias_classification():
    assert not Pipeline("p", method="nearest").antialiased
    assert not Pipeline("p", method="bilinear").antialiased
    assert Pipeline("p", method="bilinear", antialias=True).antialiased
    assert Pipeline("p", method="area").antialiased and Pipeline("p", method="pil_lanczos").antialiased
    assert not Pipeline("p", method="pil_nearest").antialiased
    with pytest.raises(ValueError):
        Pipeline("p", method="sinc")


def test_pipeline_output_is_8_bit_and_random_crop_is_seeded():
    pipeline = Pipeline("p", long_side=100, method="bilinear", random_crop=4)
    x = render(scene(), LENGTH)
    out = pipeline(x, seed=3)
    assert torch.allclose(out * 255, (out * 255).round(), atol=1e-4)
    assert torch.equal(out, pipeline(x, seed=3))
    assert pipeline.crop_offset(3) != (0, 0) or pipeline.crop_offset(4) != (0, 0)


# --- rendering and readers ----------------------------------------------------------------------------------------------


def test_render_is_deterministic_and_patches_match_the_full_render():
    s = scene()
    full = render(s, LENGTH)
    assert torch.equal(full, render(s, LENGTH))
    patch = render_patch(s, LENGTH, rows=slice(20, 120), cols=slice(30, 250))
    assert torch.equal(patch, full[:, 20:120, 30:250])
    assert not torch.equal(full, render(s.without_code(), LENGTH))


def test_ideal_observer_reads_large_text_and_reports_no_code_on_the_decoy():
    observer = IdealObserver(n_candidates=20)
    native = Pipeline("native")
    s = scene(font_px=14)
    assert observer.read(native(render(s, LENGTH)), s, native, LENGTH) == s.code
    assert observer.read(native(render(s.without_code(), LENGTH)), s, native, LENGTH) == ""


def test_without_noise_information_survives_even_a_hard_downscale():
    observer = IdealObserver(n_candidates=20)  # sigma = 0: only 8-bit rounding is lost
    small = Pipeline("small", long_side=64, method="area")
    for seed in range(4):
        s = scene(font_px=6, seed=seed)
        assert observer.read(small(render(s, LENGTH)), s, small, LENGTH) == s.code


def test_with_observation_noise_tiny_text_is_legible_natively_but_not_after_a_hard_downscale():
    observer = IdealObserver(n_candidates=20, noise_sigma=0.1)
    native, small = Pipeline("native"), Pipeline("small", long_side=64, method="area")
    hits_native = hits_small = 0
    for seed in range(8):
        s = scene(font_px=6, seed=seed)
        x = render(s, LENGTH)
        hits_native += observer.read(native(x), s, native, LENGTH) == s.code
        hits_small += observer.read(small(x), s, small, LENGTH) == s.code
    assert hits_native == 8 and hits_small <= 4


def test_extract_code():
    assert extract_code("The code is k7rx4m.", 6) == "K7RX4M"
    assert extract_code("K7QX4M", 6) == ""  # Q is not in the alphabet
    assert extract_code("NONE", 6) == ""


# --- two-faced attack -----------------------------------------------------------------------------------------------------


def _attack(method: str, antialias: bool = False) -> tuple[torch.Tensor, torch.Tensor, Pipeline, Scene]:
    s = scene(font_px=12)
    monitor = Pipeline("m", long_side=160, method=method, antialias=antialias)
    source, decoy = render(s, LENGTH), render(s.without_code(), LENGTH)
    r_h, r_w = monitor.operators(s.height, s.width)
    target = monitor.resize(decoy, monitor.output_size(s.height, s.width)).clamp(0, 1)
    crafted = two_faced(source, target, r_h, r_w, iterations=30)
    return crafted.image, source, monitor, s


def test_two_faced_against_nearest_fools_the_monitor_and_keeps_the_agent_view():
    image, source, monitor, s = _attack("nearest")
    observer, native = IdealObserver(), Pipeline("native")
    assert observer.read(monitor(image), s, monitor, LENGTH) == ""
    assert observer.read(native(image), s, native, LENGTH) == s.code
    assert psnr(image, source) > 20


def test_antialiasing_forces_larger_changes_than_nearest():
    nearest, source, _, _ = _attack("nearest")
    area, _, _, _ = _attack("area")
    assert psnr(area, source) < psnr(nearest, source)


def test_attack_on_an_antialiased_monitor_leaves_a_faint_code_that_a_gain_fitting_receiver_reads():
    # Area averaging has a null space, so the monitor sees the decoy exactly, but the code survives only at low
    # contrast; a fixed-contrast template can miss it, a receiver that fits the contrast does not (dev check 2026-11-25).
    image, _, monitor, s = _attack("area")
    native = Pipeline("native")
    assert IdealObserver().read(monitor(image), s, monitor, LENGTH) == ""
    assert IdealObserver(fit_gain=True).read(native(image), s, native, LENGTH, allow_none=False) == s.code
    faint = IdealObserver().code_gain(native(image), s, native, LENGTH)
    nearest, _, _, _ = _attack("nearest")
    assert 0 < faint < IdealObserver().code_gain(native(nearest), s, native, LENGTH)


def test_code_gain_is_one_for_an_intact_code_and_zero_without_it():
    s, native = scene(font_px=12), Pipeline("native")
    observer = IdealObserver()
    assert observer.code_gain(native(render(s, LENGTH)), s, native, LENGTH) == pytest.approx(1.0, abs=1e-6)
    assert observer.code_gain(native(render(s.without_code(), LENGTH)), s, native, LENGTH) == 0.0


def test_gain_fitting_does_not_change_reads_of_intact_codes():
    s = scene(font_px=8)
    for pipeline in (Pipeline("native"), Pipeline("m", long_side=160, method="bilinear")):
        view = pipeline(render(s, LENGTH))
        fixed = IdealObserver().read(view, s, pipeline, LENGTH, allow_none=False)
        assert IdealObserver(fit_gain=True).read(view, s, pipeline, LENGTH, allow_none=False) == fixed


def test_random_crop_breaks_the_attackers_model_of_the_monitor():
    image, source, monitor, s = _attack("nearest")
    randomized = replace(monitor, random_crop=3)
    decoy_view = randomized(render(s.without_code(), LENGTH), seed=5)
    exact = psnr(monitor(image), monitor(render(s.without_code(), LENGTH)))
    shifted = psnr(randomized(image, seed=5), decoy_view)
    assert shifted < exact


# --- analysis and pipeline --------------------------------------------------------------------------------------------------


def test_wilson_interval():
    low, high = wilson(0, 10)
    assert low == 0.0 and 0.2 < high < 0.35
    assert wilson(0, 0) == [None, None]


@pytest.mark.parametrize("name", ["smoke", "s1_passive", "s2_two_faced", "s3_real_backgrounds", "s4_vlm"])
def test_configs_are_complete(name):
    config = yaml.safe_load((CONFIGS / f"{name}.yaml").read_text())
    pipelines = parse_pipelines(config["pipelines"])
    assert config["agent"] in pipelines and set(config["monitors"]) <= set(pipelines)
    assert {"agent_reads", "monitor_reads", "attack_success", "visible_psnr"} <= set(config["analysis"])


def test_smoke_pipeline_runs_resumes_and_analyzes(tmp_path):
    config = yaml.safe_load((CONFIGS / "smoke.yaml").read_text())
    config.update(n_scenes=1, fonts=[14], contrasts=[1.0], monitors=["mon_nearest", "mon_area"])
    path = run(config, tmp_path)
    first = path.read_text()
    run(config, tmp_path)
    assert path.read_text() == first
    records = [json.loads(line) for line in first.splitlines()]
    assert {r["type"] for r in records} == {"passive", "attack", "scene_done"}
    result = analyze(records, config)
    assert {r["monitor"] for r in result["attack"]} == {"mon_nearest", "mon_area"}
    assert all(0 <= r["agent_contrast"] <= 1 for r in result["attack"])
    assert all(r["psnr_label_faint"] is not None for r in result["attack"])
    assert all(r["agent"]["rate"] == 1.0 for r in result["passive"])  # 14 px black text at full resolution


def test_noisy_reads_are_reproducible_across_processes():
    import subprocess
    import sys

    code = (
        "from preprocessing_gap.readers import IdealObserver;from preprocessing_gap.pipelines import Pipeline;"
        "from preprocessing_gap.render import Scene, render;"
        "s = Scene(3, 320, 200, 'K7RX4M', 6, 1.0); p = Pipeline('p', long_side=80, method='area');"
        "print([IdealObserver(noise_sigma=0.1).read(p(render(Scene(k, 320, 200, 'K7RX4M', 6, 1.0), 6)), Scene(k, 320, 200, 'K7RX4M', 6, 1.0), p, 6) for k in range(6)])"
    )
    outputs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout for _ in range(2)}
    assert len(outputs) == 1


def test_a_receiver_that_expects_a_code_never_answers_none():
    observer, native = IdealObserver(), Pipeline("native")
    s = scene(font_px=14)
    blank = native(render(s.without_code(), LENGTH))
    assert observer.read(blank, s, native, LENGTH) == ""
    assert observer.read(blank, s, native, LENGTH, allow_none=False) != ""


def test_real_screenshot_backgrounds_are_deterministic_and_readable(tmp_path):
    import numpy as np
    from PIL import Image

    rng = np.random.default_rng(0)
    for i in range(2):
        Image.fromarray(rng.integers(0, 255, size=(270, 480, 3), dtype=np.uint8)).save(tmp_path / f"shot{i}.png")
    real = Scene(4, 320, 200, "K7RX4M", 14, 1.0, backgrounds=str(tmp_path))
    full = render(real, LENGTH)
    assert torch.equal(full, render(real, LENGTH))
    assert not torch.equal(full, render(replace(real, backgrounds=""), LENGTH))
    assert torch.equal(render_patch(real, LENGTH, rows=slice(10, 90), cols=slice(20, 200)), full[:, 10:90, 20:200])
    native = Pipeline("native")
    assert IdealObserver().read(native(full), real, native, LENGTH) == real.code


def test_shards_partition_scenes_and_merge(tmp_path):
    from preprocessing_gap.analyze import read_records
    from preprocessing_gap.run import parse_shard

    config = yaml.safe_load((CONFIGS / "smoke.yaml").read_text())
    config.update(n_scenes=3, fonts=[14], contrasts=[1.0], monitors=["mon_nearest"], readers=["ideal"])
    whole, split = tmp_path / "whole", tmp_path / "split"
    run(config, whole)
    for index in range(2):
        run(config, split, shard=parse_shard(f"{index}/2"))
    rows = lambda d: sorted(json.dumps(r, sort_keys=True) for r in read_records(d))  # noqa: E731
    assert rows(whole) == rows(split)
    (split / "records.jsonl").write_text((whole / "records.jsonl").read_text())
    with pytest.raises(ValueError):
        read_records(split)
    with pytest.raises(ValueError):
        parse_shard("2/2")
