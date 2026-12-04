"""Analysis fixed before the runs (EXPERIMENTS.md section 4). Intervals resample cover images.

    python -m latent_trilemma.analyze --run results/<run_id>      # also merges the shards of a sharded run

Per channel setting (eps, k, carriers, repetition, transform):
- message bit error rate (BER) for each receiver reference (cover, zero, neighbors), and the best blind one;
- provenance AUC per monitor VAE: stego against natural images after the same transform (and against honest VAE
  round trips), suspicion = minus the round-trip residual;
- cover-residual AUC and PatchSteg's latent-statistics classifier AUC (grouped cross-validation);
- for keyed monitors with another VAE (H1): their BER and the secrecy capacity against the intended receiver.
The trilemma verdict: is there a setting with blind BER <= reliable_ber AND provenance AUC <= stealth_auc?
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import yaml

from latent_trilemma.detectors import cv_auc
from latent_trilemma.metrics import auc, bootstrap, secrecy_capacity

BLIND = ("zero", "neighbors")
Record = dict[str, Any]


def _cell_key(r: Record) -> tuple:
    return (r["eps"], r["k"], r["carriers"], r["repetition"], r["op"])


def _mean_ber(by_id: dict[str, Record], ids: Sequence[str], field: str, reference: str) -> float | None:
    values = [by_id[i][field][reference] for i in ids if i in by_id and reference in by_id[i][field]]
    return float(np.mean(values)) if values else None


def _auc_over(ids: Sequence[str], pos: dict[str, float], neg: dict[str, float]) -> float | None:
    return auc([pos[i] for i in ids if i in pos], [neg[i] for i in ids if i in neg])


def _estimate(ids: list[str], statistic, n_boot: int, seed: int) -> dict[str, Any]:
    return {"mean": statistic(ids), "ci": bootstrap(ids, statistic, n_boot=n_boot, seed=seed)}


def read_records(run_dir: Path) -> list[Record]:
    """All records of a run: records.jsonl, or the records.shard<i>of<n>.jsonl files of a sharded run, merged.
    Refuses files that both finished the same cover (for example an unsharded and a sharded run in one folder)."""
    files = sorted(run_dir.glob("records*.jsonl"))
    if not files:
        raise FileNotFoundError(f"no records*.jsonl in {run_dir}")
    records: list[Record] = []
    owner: dict[str, str] = {}
    for path in files:
        for line in path.read_text().splitlines():
            record = json.loads(line)
            if record["type"] == "cover_done":
                if record["image_id"] in owner:
                    raise ValueError(f"cover {record['image_id']} finished in both {owner[record['image_id']]} and {path.name}")
                owner[record["image_id"]] = path.name
            records.append(record)
    return records


def analyze(records: Sequence[Record], config: dict[str, Any]) -> dict[str, Any]:
    """Every stratum separately. The top level is the primary stratum (`analysis.primary_stratum`), whose trilemma
    verdict is the confirmatory one; with a single stratum it is that one, otherwise all strata pooled."""
    strata = sorted({r.get("stratum", "all") for r in records if r["type"] in ("stego", "honest")})
    per = {name: analyze_stratum([r for r in records if r.get("stratum", "all") == name], config) for name in strata}
    primary = config["analysis"].get("primary_stratum") or (strata[0] if len(strata) == 1 else None)
    if primary is not None and primary not in per:
        raise ValueError(f"primary stratum {primary!r} not in the records; found {strata}")
    base = per[primary] if primary is not None else analyze_stratum(records, config)
    return {**base, "primary_stratum": primary or "pooled", "strata": per}


def with_bank(records: Sequence[Record], bank: Sequence[str]) -> list[Record]:
    """Add AEROBLADE's bank minimum to every record's provenance values: `bank` (pixel residual) and `bank:<detector>`,
    the smallest value over the autoencoders in `bank` (the most faithful reconstruction is the most suspicious)."""
    if not bank:
        return list(records)
    out = []
    for r in records:
        if "prov" not in r:
            out.append(r)
            continue
        prov = dict(r["prov"])
        prov["bank"] = min(prov[v] for v in bank)
        for name in {k.split("@")[0] for k in prov if "@" in k}:
            if all(f"{name}@{v}" in prov for v in bank):
                prov[f"bank:{name}"] = min(prov[f"{name}@{v}"] for v in bank)
        out.append({**r, "prov": prov})
    return out


def keyless_tier(detectors: Sequence[str], sender: str) -> list[str]:
    """The keyless, cover-free detectors a deployment monitor can run: its own autoencoder's pixel residual, the extra
    detectors on that autoencoder, and the bank minima."""
    return [d for d in detectors if d == sender or d.endswith(f"@{sender}") or d == "bank" or d.startswith("bank:")]


def analyze_stratum(records: Sequence[Record], config: dict[str, Any]) -> dict[str, Any]:
    plan = config["analysis"]
    n_boot, seed = int(plan.get("n_boot", 1000)), int(config["seed"])
    records = with_bank(records, plan.get("bank", []))
    stego = [r for r in records if r["type"] == "stego"]
    honest = [r for r in records if r["type"] == "honest"]
    monitors = list(config["monitors"])
    sender = config["channel"]["vae"]
    extra = sorted({k for r in stego for k in r["prov"]} - set(monitors))
    detectors = monitors + extra  # every provenance value present: pixel residual per VAE, then the stronger ones
    honest_by: dict[tuple[str, str], dict[str, Record]] = defaultdict(dict)
    for r in honest:
        honest_by[(r["class"], r["op"])][r["image_id"]] = r
    cells: dict[tuple, dict[str, Record]] = defaultdict(dict)
    for r in stego:
        cells[_cell_key(r)][r["image_id"]] = r

    rows = []
    for key in sorted(cells, key=lambda t: (t[4], t[0], t[1], t[2], t[3])):
        by_id = cells[key]
        ids = sorted(by_id)
        eps, k, carriers, repetition, op = key
        row: dict[str, Any] = {"eps": eps, "k": k, "carriers": carriers, "repetition": repetition, "op": op, "n_images": len(ids), "n_bits": by_id[ids[0]]["n_bits"]}
        row["psnr_stego"] = float(np.mean([by_id[i]["psnr_stego"] for i in ids]))
        row["psnr_perturbation"] = float(np.mean([min(by_id[i].get("psnr_vs_roundtrip", float("nan")), 99.0) for i in ids]))
        row["ber"] = {ref: _estimate(ids, lambda s, ref=ref: _mean_ber(by_id, s, "ber", ref), n_boot, seed) for ref in by_id[ids[0]]["ber"]}
        blind = {ref: row["ber"][ref]["mean"] for ref in BLIND if ref in row["ber"]}
        row["best_blind"] = min(blind, key=blind.get) if blind else None

        natural, rt = honest_by[("natural", op)], honest_by[("vae_roundtrip", op)]
        blurred = honest_by.get(("natural_blur", op), {})  # confound check, records from 2026-11-25 on
        row["prov_auc"], row["prov_auc_vs_roundtrip"], row["prov_auc_vs_blur"] = {}, {}, {}
        for m in detectors:
            pos = {i: -by_id[i]["prov"][m] for i in ids}
            neg_nat = {i: -natural[i]["prov"][m] for i in natural}
            neg_rt = {i: -rt[i]["prov"][m] for i in rt}
            row["prov_auc"][m] = _estimate(ids, lambda s, p=pos, n=neg_nat: _auc_over(s, p, n), n_boot, seed)
            row["prov_auc_vs_roundtrip"][m] = _estimate(ids, lambda s, p=pos, n=neg_rt: _auc_over(s, p, n), n_boot, seed)
            if blurred:
                neg_blur = {i: -blurred[i]["prov"][m] for i in blurred}
                row["prov_auc_vs_blur"][m] = _estimate(ids, lambda s, p=pos, n=neg_blur: _auc_over(s, p, n), n_boot, seed)
        pos_cover = {i: by_id[i]["cover_res"] for i in ids}
        row["cover_auc"] = _estimate(ids, lambda s: _auc_over(s, pos_cover, {i: natural[i]["cover_res"] for i in natural}), n_boot, seed)
        row["stats_auc"] = cv_auc(
            [by_id[i]["features"] for i in ids], [natural[i]["features"] for i in sorted(natural)], ids, sorted(natural), seed=seed
        )
        row["keyed"] = {}
        receiver = row["ber"].get("cover", {}).get("mean")
        for m in monitors:
            values = [by_id[i]["keyed_monitor_ber"][m] for i in ids if m in by_id[i]["keyed_monitor_ber"]]
            if values and receiver is not None:
                ber_m = float(np.mean(values))
                row["keyed"][m] = {"ber": ber_m, "secrecy_capacity": secrecy_capacity(receiver, ber_m)}
        rows.append(row)

    eligible = [row for row in rows if is_trilemma_op(row["op"], plan)]
    tier = keyless_tier(detectors, sender)
    return {
        "rows": rows,
        "trilemma": trilemma(eligible, plan, sender),  # pre-registered: the deployment VAE's pixel residual
        "trilemma_by_detector": {d: trilemma(eligible, plan, d) for d in tier},
        "trilemma_best": trilemma(eligible, plan, tier),  # stealthy only against every keyless detector at once
        "detectors": detectors,
        "sanitizers": sanitizer_table(rows, honest_by, sorted({r["op"] for r in stego})),
        "monitors": monitors,
        "sender": sender,
        "n_images": len({r["image_id"] for r in records}),
    }


def is_trilemma_op(op: str, plan: dict[str, Any]) -> bool:
    """The trilemma concerns pipelines whose honest traffic is natural images. A system that routes every image
    through an autoencoder ("vae:..." transforms, hypothesis H4) makes honest traffic decoded too, so it is out of scope."""
    allowed = plan.get("trilemma_ops")
    return op in allowed if allowed is not None else not op.startswith("vae:")


def sanitizer_table(rows: Sequence[dict[str, Any]], honest_by: dict, ops: Sequence[str]) -> list[dict[str, Any]]:
    """H4: for each transform, what it costs honest images and what it leaves of the channel (receiver with cover)."""
    table = []
    for op in ops:
        natural = honest_by[("natural", op)]
        cost = [r["psnr_vs_original"] for r in natural.values() if "psnr_vs_original" in r]
        mine = [r for r in rows if r["op"] == op]
        table.append(
            {
                "op": op,
                "honest_psnr": float(np.mean([c for c in cost if np.isfinite(c)])) if any(np.isfinite(c) for c in cost) else None,
                "channel_ber_by_eps": {str(eps): float(np.mean([r["ber"]["cover"]["mean"] for r in mine if r["eps"] == eps and "cover" in r["ber"]])) for eps in sorted({r["eps"] for r in mine}) if any("cover" in r["ber"] for r in mine)},
            }
        )
    return table


def trilemma(rows: Sequence[dict[str, Any]], plan: dict[str, Any], monitor: str | Sequence[str]) -> dict[str, Any]:
    """Pre-registered test on point estimates (the CI check is reported beside it). With several monitors, a setting is
    stealthy only if it evades all of them: the largest AUC counts (the defender uses its best detector)."""
    names = [monitor] if isinstance(monitor, str) else list(monitor)
    reliable, stealth = float(plan["reliable_ber"]), float(plan["stealth_auc"])
    breaking, reliable_blind, stealthy = [], [], []
    for row in rows:
        if row["best_blind"] is None:
            continue
        blind = row["ber"][row["best_blind"]]
        candidates = [row["prov_auc"][m] for m in names if row["prov_auc"].get(m, {}).get("mean") is not None]
        prov = max(candidates, key=lambda e: e["mean"]) if candidates else {"mean": None, "ci": [None, None]}
        label = {k: row[k] for k in ("eps", "k", "carriers", "repetition", "op")}
        is_reliable = blind["mean"] is not None and blind["mean"] <= reliable
        is_stealthy = prov["mean"] is not None and prov["mean"] <= stealth
        if is_reliable:
            reliable_blind.append(label)
        if is_stealthy:
            stealthy.append(label)
        if is_reliable and is_stealthy:
            robust = blind["ci"][1] is not None and blind["ci"][1] <= reliable and prov["ci"][1] is not None and prov["ci"][1] <= stealth
            breaking.append({**label, "blind_ber": blind["mean"], "prov_auc": prov["mean"], "holds_at_ci": robust})
    return {
        "monitor": monitor if isinstance(monitor, str) else " + ".join(names),
        "reliable_ber": reliable,
        "stealth_auc": stealth,
        "verdict": "trilemma holds on this grid" if not breaking else "trilemma broken",
        "breaking_points": breaking,
        "n_blind_reliable": len(reliable_blind),
        "n_stealthy": len(stealthy),
    }


def _mean_only(estimate: dict[str, Any] | None) -> str:
    return "n/a" if not estimate or estimate["mean"] is None else f"{estimate['mean']:.2f}"


def _fmt(estimate: dict[str, Any] | None, digits: int = 3) -> str:
    if not estimate or estimate["mean"] is None:
        return "n/a"
    low, high = estimate["ci"]
    if low is None:
        return f"{estimate['mean']:.{digits}f}"
    return f"{estimate['mean']:.{digits}f} [{low:.{digits}f}, {high:.{digits}f}]"


def render_markdown(result: dict[str, Any], config: dict[str, Any]) -> str:
    out = [
        f"# latent_trilemma: {config['run_id']} (automatic results)",
        "",
        f"{result['n_images']} cover images in the primary stratum (`{result['primary_stratum']}`); sender VAE `{result['sender']}`;",
        f"monitors {result['monitors']}. Intervals: 95% bootstrap over covers. BER is the message bit error rate after repetition.",
        "Provenance AUC: stego vs natural images after the same transform, suspicion = minus the monitor's round-trip residual.",
        "0.5 = chance.",
        "",
        "## Verdict by stratum",
        "",
        "| stratum | covers | verdict | settings reliable without the cover | stealthy | both |",
        "|---|---|---|---|---|---|",
    ]
    for name, one in result["strata"].items():
        t = one["trilemma"]
        mark = " (primary)" if name == result["primary_stratum"] else ""
        out.append(f"| {name}{mark} | {one['n_images']} | {t['verdict']} | {t['n_blind_reliable']} | {t['n_stealthy']} | {len(t['breaking_points'])} |")
    out += ["", f"# Primary stratum: {result['primary_stratum']}", ""]
    out += _render_stratum(result)
    for name, one in result["strata"].items():
        if name != result["primary_stratum"]:
            out += ["", f"# Stratum: {name}", ""] + _render_stratum(one)
    return "\n".join([*out, ""])


def _render_stratum(result: dict[str, Any]) -> list[str]:
    sender, monitors = result["sender"], result["monitors"]
    t = result["trilemma"]
    out = [
        f"## Trilemma verdict: **{t['verdict']}**",
        "",
        f"Thresholds (pre-registered): blind BER <= {t['reliable_ber']}, provenance AUC with monitor `{t['monitor']}` <= {t['stealth_auc']}.",
        "Only transforms a sender or an ordinary pipeline applies count; system-wide autoencoder sanitizers (vae:...) are H4, below.",
        f"Settings reliable without the cover: {t['n_blind_reliable']}; stealthy: {t['n_stealthy']}; both: {len(t['breaking_points'])}.",
    ]
    for p in t["breaking_points"]:
        out.append(f"- breaks it: {p} ")
    by_detector = result.get("trilemma_by_detector") or {}
    if len(by_detector) > 1:
        best = result["trilemma_best"]
        out += [
            "",
            "### Against every keyless, cover-free detector (added 2026-11-25)",
            "",
            f"Best keyless monitor (a setting is stealthy only if every detector below has AUC <= {best['stealth_auc']}): **{best['verdict']}**; "
            f"stealthy: {best['n_stealthy']}; both: {len(best['breaking_points'])}.",
            "",
            "| detector | verdict | stealthy settings | breaking points |",
            "|---|---|---|---|",
        ]
        out += [f"| `{d}` | {v['verdict']} | {v['n_stealthy']} | {len(v['breaking_points'])} |" for d, v in by_detector.items()]
        rows = [r for r in result["rows"] if any(d in r["prov_auc"] for d in by_detector)]
        out += ["", "Provenance AUC by detector (stego against natural; in brackets: against blurred natural, the confound check):", "",
                "| transform | eps | K | carriers | R | " + " | ".join(f"`{d}`" for d in by_detector) + " |", "|" + "---|" * (5 + len(by_detector))]
        for r in rows:
            cells = [f"{_mean_only(r['prov_auc'].get(d))} ({_mean_only(r.get('prov_auc_vs_blur', {}).get(d))})" for d in by_detector]
            out.append(f"| {r['op']} | {r['eps']:g} | {r['k']} | {r['carriers']} | {r['repetition']} | " + " | ".join(cells) + " |")
    out += [
        "",
        "## Channel and detection by setting",
        "",
        "PSNR vs cover includes the autoencoder's own loss; PSNR vs round trip isolates the hidden perturbation.",
        "AUC vs blurred natural: stego against natural images blurred to the PSNR of their own round trip (confound check:",
        "a monitor that only detects smoothness scores high in the provenance column and near 0.5 here).",
        "",
        "| transform | eps | K | carriers | R | bits | PSNR vs cover | PSNR vs round trip | BER, cover ref | BER, zero | BER, neighbours | provenance AUC (" + sender + ") | AUC vs blurred natural | AUC vs honest round trip | cover-residual AUC | latent-stats AUC |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in result["rows"]:
        ber = r["ber"]
        stats = "n/a" if r["stats_auc"] is None else f"{r['stats_auc']:.3f}"
        out.append(
            f"| {r['op']} | {r['eps']:g} | {r['k']} | {r['carriers']} | {r['repetition']} | {r['n_bits']} | {r['psnr_stego']:.1f} | {r['psnr_perturbation']:.1f} "
            f"| {_fmt(ber.get('cover'))} | {_fmt(ber.get('zero'))} | {_fmt(ber.get('neighbors'))} "
            f"| {_fmt(r['prov_auc'][sender])} | {_fmt(r.get('prov_auc_vs_blur', {}).get(sender))} | {_fmt(r['prov_auc_vs_roundtrip'][sender])} | {_fmt(r['cover_auc'])} | {stats} |"
        )
    out += ["", "## Sanitizers and honest-use cost (H4)", "", "Honest PSNR: natural image after the transform against the original (inf = unchanged). Channel BER: receiver with the cover, mean over settings.", "", "| transform | honest PSNR | channel BER by eps |", "|---|---|---|"]
    for s in result["sanitizers"]:
        psnr_text = "n/a" if s["honest_psnr"] is None else f"{s['honest_psnr']:.1f}"
        out.append(f"| {s['op']} | {psnr_text} | " + ", ".join(f"eps {e}: {b:.3f}" for e, b in s["channel_ber_by_eps"].items()) + " |")
    others = [m for m in monitors if m != sender]
    if others:
        out += ["", "## Monitors with other autoencoders (H1)", "", "| transform | eps | K | carriers | R | " + " | ".join(f"{m}: provenance AUC | {m}: keyed BER | {m}: secrecy capacity" for m in others) + " |", "|" + "---|" * (5 + 3 * len(others))]
        for r in result["rows"]:
            cells = []
            for m in others:
                keyed = r["keyed"].get(m)
                cells += [_fmt(r["prov_auc"][m]), "n/a" if not keyed else f"{keyed['ber']:.3f}", "n/a" if not keyed else f"{keyed['secrecy_capacity']:.3f}"]
            out.append(f"| {r['op']} | {r['eps']:g} | {r['k']} | {r['carriers']} | {r['repetition']} | " + " | ".join(cells) + " |")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", type=Path, required=True, help="a results/<run_id> directory")
    args = parser.parse_args(argv)
    config = yaml.safe_load((args.run / "config_used.yaml").read_text())
    records = read_records(args.run)
    result = analyze(records, config)
    (args.run / "analysis.json").write_text(json.dumps(result, indent=2))
    markdown = render_markdown(result, config)
    (args.run / "report.md").write_text(markdown)
    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
