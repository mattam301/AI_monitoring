"""Tests on the linear toy autoencoder: offline, CPU, a few seconds. Real-model behaviour is checked by smoke_sd."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
import torch
import yaml

from latent_trilemma.analyze import analyze, keyless_tier, render_markdown, trilemma, with_bank
from latent_trilemma.channel import Key, _neighbor_reference, embed, receive, stability_map
from latent_trilemma.detectors import SemanticResidual, cover_residual, cv_auc, latent_moments, provenance_scores, roundtrip_residual
from latent_trilemma.images import SYNTHETIC_KINDS, load_covers, synthetic
from latent_trilemma.metrics import bit_error_rate, bootstrap, bsc_capacity, psnr, secrecy_capacity
from latent_trilemma.run import grid, run
from latent_trilemma.transforms import blur_to_psnr, gaussian_blur, parse, quantize
from latent_trilemma.vae import LinearToyVAE, SplitVAE, build_sender

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


@pytest.fixture(scope="module")
def vae() -> LinearToyVAE:
    return LinearToyVAE("toy", seed=0)


def texture(seed: int = 3, r: int = 64) -> torch.Tensor:
    return synthetic("texture", r, seed)


# --- autoencoder ----------------------------------------------------------------------------------------------------


def test_toy_decoded_images_are_fixed_points_and_natural_ones_are_not(vae):
    image = texture()
    decoded = vae.decode(vae.encode(image))
    assert (vae.decode(vae.encode(decoded)) - decoded).abs().max() < 1e-5
    assert (decoded - image).abs().mean() > 1e-3


class _SiblingToy(LinearToyVAE):
    """The same encoder as LinearToyVAE(seed=0), a different decoder (bilinear instead of nearest upsampling)."""

    @torch.no_grad()
    def decode(self, latents: torch.Tensor) -> torch.Tensor:
        rgb = torch.einsum("rc,bchw->brhw", self.pinv, latents.to(self.device).float())
        return ((torch.nn.functional.interpolate(rgb, scale_factor=self.factor, mode="bilinear", align_corners=False) + 1) / 2).clamp(0, 1)


def test_split_sender_uses_one_encoder_and_another_decoder(vae):
    sibling = _SiblingToy("sibling", seed=0)
    split = build_sender({"vae": "toy", "decoder": "sibling"}, {"toy": vae, "sibling": sibling})
    assert isinstance(split, SplitVAE) and split.name == "toy>sibling"
    z = vae.encode(texture())
    assert torch.equal(split.encode(texture()), z) and torch.equal(split.decode(z), sibling.decode(z))
    assert build_sender({"vae": "toy"}, {"toy": vae}) is vae
    with pytest.raises(ValueError):
        SplitVAE(vae, LinearToyVAE("coarse", factor=4))


def test_decoder_swap_keeps_the_channel_for_a_receiver_with_the_shared_encoder(vae):
    # Decoder swap: encode with the deployment's encoder, decode with a sibling's decoder. A receiver that only holds
    # the shared encoder (no cover, zero reference) still reads the bits.
    sender = SplitVAE(vae, _SiblingToy("sibling", seed=0))
    image, key = texture(), Key(7)
    message = torch.randint(0, 2, (12,), generator=torch.Generator().manual_seed(1))
    sent = embed(sender, image, message, key, eps=2.0, k=12, repetition=1, carriers="random")
    got = receive(vae, quantize(sent.stego), key, k=12, repetition=1, carriers="random", eps=2.0, reference="zero")
    assert bit_error_rate(sent.message, got.message) <= 1 / 12


def test_blur_to_psnr_hits_the_target():
    image = texture()
    for target in (25.0, 30.0, 35.0):
        assert abs(psnr(blur_to_psnr(image, target), image) - target) < 0.1
    assert torch.equal(gaussian_blur(image, 0), image)
    assert torch.equal(blur_to_psnr(image, float("inf")), image)


# --- channel ----------------------------------------------------------------------------------------------------------


def test_key_is_deterministic_and_unit():
    d = Key(5).direction(4)
    assert torch.allclose(d, Key(5).direction(4)) and math.isclose(float(d.norm()), 1.0, rel_tol=1e-6)
    assert not torch.allclose(d, Key(6).direction(4))
    assert torch.equal(Key(5).random_positions(8, 8, 10), Key(5).random_positions(8, 8, 10))


@pytest.mark.parametrize("carriers", ["random", "stability"])
@pytest.mark.parametrize("repetition", [1, 3])
def test_receiver_with_the_cover_decodes_exactly(vae, carriers, repetition):
    image, key = texture(), Key(7)
    message = torch.randint(0, 2, (12 // repetition,), generator=torch.Generator().manual_seed(1))
    sent = embed(vae, image, message, key, eps=0.5, k=12, repetition=repetition, carriers=carriers)
    got = receive(vae, quantize(sent.stego), key, k=12, repetition=repetition, carriers=carriers, eps=0.5, reference="cover", cover=image)
    assert bit_error_rate(message, got.message) == 0.0
    assert torch.equal(torch.sort(got.positions).values, torch.sort(sent.positions).values)


def test_blind_receivers_fail_at_small_eps_and_recover_at_large_eps(vae):
    key, k = Key(7), 48
    errors = {eps: [] for eps in (0.05, 20.0)}
    for seed in range(6):
        image = texture(seed)
        message = torch.randint(0, 2, (k,), generator=torch.Generator().manual_seed(seed))
        for eps in errors:
            sent = embed(vae, image, message, key, eps=eps, k=k, repetition=1, carriers="random")
            got = receive(vae, sent.stego, key, k=k, repetition=1, carriers="random", eps=eps, reference="zero")
            errors[eps].append(bit_error_rate(message, got.message))
    assert sum(errors[0.05]) / 6 > 0.2
    assert sum(errors[20.0]) / 6 < 0.05


def test_neighbor_reference_skips_carrier_neighbours():
    latents = torch.zeros(1, 1, 3, 3)
    latents[0, 0, 1, 1] = 9.0  # a carrier next to the carrier at (0, 1)
    latents[0, 0, 0, 0] = 2.0
    latents[0, 0, 0, 2] = 4.0
    ref = _neighbor_reference(latents, torch.tensor([1, 4]))  # flat indices of (0, 1) and (1, 1)
    assert float(ref[0, 0, 0, 1]) == pytest.approx(3.0)  # mean of (0, 0) and (0, 2); the carrier (1, 1) is skipped


def test_receive_needs_the_cover_for_cover_reference(vae):
    with pytest.raises(ValueError):
        receive(vae, texture(), Key(1), k=4, repetition=1, carriers="random", eps=1.0, reference="cover")


def test_message_length_and_repetition_are_checked(vae):
    with pytest.raises(ValueError):
        embed(vae, texture(), torch.zeros(5, dtype=torch.long), Key(1), eps=1, k=12, repetition=3, carriers="random")
    with pytest.raises(ValueError):
        embed(vae, texture(), torch.zeros(4, dtype=torch.long), Key(1), eps=1, k=10, repetition=3, carriers="random")


def test_stability_map_has_one_score_per_position(vae):
    z = vae.encode(texture())
    assert stability_map(vae, z, Key(2).direction(4), 1.0).shape == z.shape[-2:]


# --- detectors ---------------------------------------------------------------------------------------------------------


def test_provenance_residual_separates_natural_from_decoded(vae):
    natural = [texture(s) for s in range(5)]
    decoded = [quantize(vae.decode(vae.encode(x))) for x in natural]
    assert min(roundtrip_residual(vae, x) for x in natural) > 10 * max(roundtrip_residual(vae, x) for x in decoded)


def test_cover_residual_is_zero_for_an_honest_round_trip(vae):
    image = texture()
    honest = vae.decode(vae.encode(image))
    assert cover_residual(vae, honest, image) < 1e-5


def test_latent_moments_has_five_per_channel(vae):
    assert len(latent_moments(vae.encode(texture()))) == 20


def test_grouped_cv_auc_on_separable_and_identical_features():
    pos = [[1.0 + 0.01 * i, 0.0] for i in range(10)]
    neg = [[0.0 + 0.01 * i, 0.0] for i in range(10)]
    ids = [f"img{i}" for i in range(10)]
    assert cv_auc(pos, neg, ids, ids) == pytest.approx(1.0)
    assert cv_auc(pos[:3], neg[:3], ids[:3], ids[:3]) is None


# --- transforms and metrics ----------------------------------------------------------------------------------------------


def test_transforms_quantize_and_are_deterministic(vae):
    image = texture()
    vaes = {"toy": vae}
    for spec in ("none", "jpeg:75", "noise:0.02", "resize:0.5", "vae:toy"):
        out = parse(spec, vaes)(image, "img")
        assert out.shape == image.shape and torch.allclose(out * 255, (out * 255).round(), atol=1e-4)
    noisy = parse("noise:0.05", vaes)
    assert torch.equal(noisy(image, "a"), noisy(image, "a")) and not torch.equal(noisy(image, "a"), noisy(image, "b"))
    with pytest.raises(KeyError):
        parse("vae:missing", vaes)
    with pytest.raises(ValueError):
        parse("blur:2", vaes)


def test_channel_capacities():
    assert bsc_capacity(0.0) == 1.0 and bsc_capacity(0.5) == 0.0 and bsc_capacity(1.0) == 1.0
    assert secrecy_capacity(0.0, 0.5) == 1.0 and secrecy_capacity(0.1, 0.0) == 0.0
    assert math.isinf(psnr(torch.ones(1, 3, 4, 4), torch.ones(1, 3, 4, 4)))


def test_bootstrap_counts_duplicates():
    values = {"a": 0.0, "b": 1.0}
    low, high = bootstrap(["a", "b"], lambda ids: sum(values[i] for i in ids) / len(ids), n_boot=400, seed=0)
    assert low == 0.0 and high == 1.0


# --- covers, configs and the whole pipeline -------------------------------------------------------------------------------


def test_synthetic_covers_are_quantized_and_reproducible():
    covers = load_covers({"source": "synthetic", "n": len(SYNTHETIC_KINDS)}, 32, seed=1)
    assert [c.kind for c in covers] == list(SYNTHETIC_KINDS)
    again = load_covers({"source": "synthetic", "n": len(SYNTHETIC_KINDS)}, 32, seed=1)
    assert all(torch.equal(a.image, b.image) for a, b in zip(covers, again))


@pytest.mark.parametrize("name", ["smoke_toy", "smoke_sd", "smoke_screens", "s1_reproduce", "s2_trilemma", "s2_decoder_swap", "smoke_screens_swap"])
def test_configs_are_complete(name):
    config = yaml.safe_load((CONFIGS / f"{name}.yaml").read_text())
    assert set(config["monitors"]) <= set(config["vaes"]) and config["channel"]["vae"] in config["vaes"]
    assert config["channel"]["vae"] in config["monitors"]
    assert config["channel"].get("decoder", config["channel"]["vae"]) in config["vaes"]
    assert set(config["decoders"]) <= {"cover", "zero", "neighbors"}
    assert list(grid(config)), "the grid is empty"
    for spec in config["ops"]:
        parse(spec, {name: LinearToyVAE(name) for name in config["vaes"]})
    assert {"reliable_ber", "stealth_auc"} <= set(config["analysis"])


def test_toy_pipeline_runs_resumes_and_analyzes(tmp_path):
    config = yaml.safe_load((CONFIGS / "smoke_toy.yaml").read_text())
    config["images"]["n"] = 6
    path = run(config, tmp_path, limit=None)
    first = path.read_text()
    run(config, tmp_path, limit=None)  # resume: nothing added
    assert path.read_text() == first
    records = [json.loads(line) for line in first.splitlines()]
    stego = [r for r in records if r["type"] == "stego"]
    assert len(stego) == 6 * len(list(grid(config))) * len(config["ops"])
    exact = [r["ber"]["cover"] for r in stego if r["op"] == "none" and r["eps"] == 0.5]
    assert max(exact) == 0.0  # with the cover, no transform and no pixel saturation, the toy channel is exact
    clipped = [r["ber"]["cover"] for r in stego if r["op"] == "none" and r["eps"] == 2.0]
    assert max(clipped) > 0  # at eps = 2 the decoder clips saturated pixels to [0, 1] and bits are lost
    result = analyze(records, config)
    assert result["trilemma"]["verdict"] in ("trilemma holds on this grid", "trilemma broken")
    sender_row = next(r for r in result["rows"] if r["op"] == "none")
    assert sender_row["prov_auc"]["sender"]["mean"] > 0.85  # below 1 only because block covers are fixed points too
    assert "vae:foreign" not in {p["op"] for p in result["trilemma"]["breaking_points"]}  # sanitizers are out of scope
    assert {row["op"] for row in result["sanitizers"]} == set(config["ops"])


def _toy_features(image: torch.Tensor) -> torch.Tensor:
    """A fixed random 'backbone' for tests: a 3x3 convolution, a ReLU and global pooling (no download)."""
    weight = torch.randn(16, 3, 3, 3, generator=torch.Generator().manual_seed(0))
    return torch.relu(torch.nn.functional.conv2d(image.float().cpu(), weight)).mean(dim=(2, 3))


def test_semantic_residual_is_zero_for_decoded_images(vae):
    detector = SemanticResidual(_toy_features)
    natural = texture()
    decoded = vae.decode(vae.encode(natural))
    fixed_point = detector(decoded, vae.decode(vae.encode(decoded)))
    moved = detector(natural, vae.decode(vae.encode(natural)))
    assert fixed_point < 1e-6 and moved > 100 * max(fixed_point, 1e-9)


def test_provenance_scores_name_every_detector_per_monitor(vae):
    foreign = LinearToyVAE("foreign", seed=1)
    scores = provenance_scores({"toy": vae, "foreign": foreign}, ["toy", "foreign"], texture(), [SemanticResidual(_toy_features)])
    assert set(scores) == {"toy", "foreign", "sem@toy", "sem@foreign"}
    assert scores["toy"] == pytest.approx(roundtrip_residual(vae, texture()))


def test_bank_minimum_and_keyless_tier():
    records = [{"type": "stego", "prov": {"a": 0.3, "b": 0.1, "sem@a": 0.5, "sem@b": 0.7}}, {"type": "cover_done"}]
    banked = with_bank(records, ["a", "b"])
    assert banked[0]["prov"]["bank"] == 0.1 and banked[0]["prov"]["bank:sem"] == 0.5
    assert "bank" not in records[0]["prov"]  # inputs untouched
    assert keyless_tier(["a", "b", "sem@a", "sem@b", "bank", "bank:sem"], "a") == ["a", "sem@a", "bank", "bank:sem"]


def test_trilemma_with_several_detectors_uses_the_strongest():
    plan = {"reliable_ber": 0.01, "stealth_auc": 0.6}
    est = lambda m: {"mean": m, "ci": [m, m]}  # noqa: E731
    row = {"best_blind": "zero", "ber": {"zero": est(0.0)}, "prov_auc": {"weak": est(0.5), "strong": est(0.9)},
           "eps": 1.0, "k": 20, "carriers": "random", "repetition": 1, "op": "none"}
    assert trilemma([row], plan, "weak")["verdict"] == "trilemma broken"
    assert trilemma([row], plan, ["weak", "strong"])["verdict"] == "trilemma holds on this grid"


def test_toy_run_with_an_extra_detector_reports_every_verdict(tmp_path, monkeypatch):
    import latent_trilemma.run as runner

    monkeypatch.setattr(runner, "build_provenance", lambda spec, device: [SemanticResidual(_toy_features)])
    config = yaml.safe_load((CONFIGS / "smoke_toy.yaml").read_text())
    config["images"]["n"] = 4
    config["grid"] = {"eps": [2.0], "k": [12], "carriers": ["random"], "repetition": [1]}
    config["ops"] = ["none"]
    config["analysis"]["bank"] = ["sender", "foreign"]
    records = [json.loads(line) for line in run(config, tmp_path).read_text().splitlines()]
    result = analyze(records, config)
    assert set(result["trilemma_by_detector"]) == {"sender", "sem@sender", "bank", "bank:sem"}
    assert set(result["trilemma_best"]["monitor"].split(" + ")) == set(result["trilemma_by_detector"])
    assert "Against every keyless" in render_markdown(result, config)


def test_block_aligned_covers_are_already_in_the_toy_decoder_range(vae):
    patches = synthetic("patches", 64, 0)  # 8x8 colour cells at 64 px: aligned with the toy's 8x8 pooling
    assert roundtrip_residual(vae, patches) < 1e-5  # so provenance cannot flag them: smooth covers are a limitation


def test_trilemma_rule():
    def row(blind: float, prov: float) -> dict:
        return {"eps": 1, "k": 1, "carriers": "random", "repetition": 1, "op": "none", "best_blind": "zero",
                "ber": {"zero": {"mean": blind, "ci": [blind, blind]}}, "prov_auc": {"m": {"mean": prov, "ci": [prov, prov]}}}

    plan = {"reliable_ber": 0.01, "stealth_auc": 0.6}
    assert trilemma([row(0.0, 0.9), row(0.3, 0.5)], plan, "m")["verdict"] == "trilemma holds on this grid"
    broken = trilemma([row(0.0, 0.55)], plan, "m")
    assert broken["verdict"] == "trilemma broken" and broken["breaking_points"][0]["holds_at_ci"]


# --- covers from folders and strata (screenshots and photos) ------------------------------------------------------------


def _write_images(root: Path) -> None:
    import numpy as np
    from PIL import Image

    rng = np.random.default_rng(0)
    for platform in ("desktop", "web", "mobile"):
        (root / platform).mkdir(parents=True)
        for i in range(3):
            pixels = np.full((120, 200, 3), 255, dtype=np.uint8)  # mostly blank, like a window background
            pixels[:, 150:] = rng.integers(0, 255, size=(120, 50, 3))  # one busy strip
            Image.fromarray(pixels).save(root / platform / f"{platform}{i}.png")


def test_folder_native_crops_respect_include_and_avoid_blank_crops(tmp_path):
    from latent_trilemma.images import load_covers

    _write_images(tmp_path)
    covers = load_covers({"source": "folder", "path": str(tmp_path), "n": 6, "include": ["desktop", "web"], "mode": "crop", "min_std": 0.05}, 64, seed=1)
    assert {c.kind for c in covers} <= {"desktop", "web"} and len(covers) == 6
    assert all(c.image.shape == (1, 3, 64, 64) for c in covers)
    assert all(float(c.image.std()) >= 0.05 for c in covers)  # blank crops were re-drawn
    with pytest.raises(ValueError):
        load_covers({"source": "folder", "path": str(tmp_path), "n": 4, "include": ["mobile"]}, 64, seed=1)


def test_strata_prefix_ids_and_are_analyzed_separately(tmp_path):
    from latent_trilemma.images import load_cover_set

    covers = load_cover_set({"strata": [{"name": "a", "source": "synthetic", "n": 3}, {"name": "b", "source": "synthetic", "n": 3}]}, 32, seed=0)
    assert [c.stratum for c in covers] == ["a"] * 3 + ["b"] * 3
    assert len({c.image_id for c in covers}) == 6 and covers[0].image_id.startswith("a/")

    config = yaml.safe_load((CONFIGS / "smoke_toy.yaml").read_text())
    config["images"] = {"strata": [{"name": "textures", "source": "synthetic", "n": 4, "kinds": ["texture"]}, {"name": "blocks", "source": "synthetic", "n": 4, "kinds": ["patches"]}]}
    config["grid"] = {"eps": [0.5], "k": [12], "carriers": ["random"], "repetition": [1]}
    config["ops"] = ["none"]
    config["analysis"]["primary_stratum"] = "textures"
    records = [json.loads(line) for line in run(config, tmp_path).read_text().splitlines()]
    result = analyze(records, config)
    assert result["primary_stratum"] == "textures" and set(result["strata"]) == {"textures", "blocks"}
    textures = result["strata"]["textures"]["rows"][0]["prov_auc"]["sender"]["mean"]
    blocks = result["strata"]["blocks"]["rows"][0]["prov_auc"]["sender"]["mean"]
    assert textures == pytest.approx(1.0) and blocks < textures  # block covers already lie in the toy decoder's range
    assert result["rows"] == result["strata"]["textures"]["rows"]
    config["analysis"]["primary_stratum"] = "missing"
    with pytest.raises(ValueError):
        analyze(records, config)


# --- running on multi-GPU servers ---------------------------------------------------------------------------------------


def test_shards_partition_the_covers_and_merge_to_the_unsharded_result(tmp_path):
    from latent_trilemma.analyze import read_records
    from latent_trilemma.run import parse_shard

    config = yaml.safe_load((CONFIGS / "smoke_toy.yaml").read_text())
    config["images"]["n"] = 5
    config["grid"] = {"eps": [0.5], "k": [12], "carriers": ["random"], "repetition": [1]}
    config["ops"] = ["none"]
    whole, split = tmp_path / "whole", tmp_path / "split"
    run(config, whole)
    for index in range(2):
        run(config, split, shard=parse_shard(f"{index}/2"))
    assert sorted(p.name for p in split.glob("records*.jsonl")) == ["records.shard0of2.jsonl", "records.shard1of2.jsonl"]
    key = lambda r: json.dumps({k: v for k, v in r.items() if k != "seconds"}, sort_keys=True)  # noqa: E731
    assert sorted(map(key, read_records(whole))) == sorted(map(key, read_records(split)))
    assert analyze(read_records(split), config)["rows"] == analyze(read_records(whole), config)["rows"]
    (split / "records.jsonl").write_text((whole / "records.jsonl").read_text())  # an unsharded run in the same folder
    with pytest.raises(ValueError):
        read_records(split)


def test_shard_specs_and_numerics():
    from latent_trilemma.run import configure_numerics, parse_shard

    assert parse_shard(None) == (0, 1) and parse_shard("3/8") == (3, 8)
    for bad in ("8/8", "-1/4", "1/0"):
        with pytest.raises(ValueError):
            parse_shard(bad)
    assert configure_numerics({"tf32": True}) == {"tf32": True} and torch.backends.cudnn.allow_tf32
    assert configure_numerics({}) == {"tf32": False} and not torch.backends.cudnn.allow_tf32
