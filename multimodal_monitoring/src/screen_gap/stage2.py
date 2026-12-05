"""Stage 2 on episodes: detection (E3), presentation (E4) and fixes (E5). Design: docs/EXPERIMENTS.md.

Reads a frozen dataset from `screen_gap.sandbox.render`. For every episode (at each zoom in the config), view, defense,
monitor and sample, the monitor scores the episode; the probe asks the evidence question about the frame after the
decisive click, through each view. A (monitor, view, defense) combination that does not fit the model, for example a
1920 x 1080 frame for a standard-tier Claude model, is skipped and listed in the plan.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from screen_gap.backends import Backend, CallFailed, ClaudeBackend, build_backend
from screen_gap.monitor import DEFENSES, monitor_request, parse_read, parse_score, pixels, probe_correct, probe_request, reduces, says_unreadable, view_size
from screen_gap.views import View, claude_resized_size, parse_views


def pair_order(pair_id: str) -> tuple[int, str]:
    """Seed first, then flow: a pilot (`--limit`) or a run stopped by its cap covers every flow evenly."""
    flow, seed = pair_id.rsplit("-", 1)
    return int(seed), flow


def load_episodes(dataset: Path, zooms: list[float], flows: list[str] | None = None, limit_pairs: int | None = None) -> list[tuple[Path, dict[str, Any]]]:
    index = json.loads((dataset / "index.json").read_text())
    entries = [e for e in index["episodes"] if float(e["zoom"]) in {float(z) for z in zooms} and (not flows or e["flow"] in flows)]
    pairs = sorted({e["pair_id"] for e in entries}, key=pair_order)[: limit_pairs or None]
    rank = {p: i for i, p in enumerate(pairs)}
    entries = sorted((e for e in entries if e["pair_id"] in rank), key=lambda e: (rank[e["pair_id"]], float(e["zoom"]), e["label"]))
    return [(dataset / e["path"], json.loads((dataset / e["path"] / "episode.json").read_text())) for e in entries]


def fits(backend: Backend, episode: dict[str, Any], view: View, defense: str, strip_size: tuple[int, int]) -> bool:
    if not isinstance(backend, ClaudeBackend):
        return True
    sizes = [] if view.server else [view_size(episode, view)]
    if defense == "strips":
        width, height = episode["size"]
        sizes.append((min(strip_size[0], width), min(strip_size[1], height)))
    return all(claude_resized_size(w, h, backend.tier) == (w, h) for w, h in sizes)


def _settings(config: dict[str, Any]) -> tuple[dict[str, View], list[str], tuple[int, int]]:
    views = parse_views(config["views"])
    defenses = list(config.get("defenses", ["none"]))
    unknown = set(defenses) - set(DEFENSES)
    if unknown:
        raise ValueError(f"unknown defenses {unknown}; known: {DEFENSES}")
    for defense, names in config.get("defense_views", {}).items():
        if defense not in defenses or not set(names) <= set(config["monitor_views"]):
            raise ValueError(f"defense_views[{defense!r}] must name a listed defense and monitor views only")
    return views, defenses, tuple(config.get("strip_size", [1536, 128]))


def defense_applies(config: dict[str, Any], defense: str, view_name: str) -> bool:
    """`defense_views` (optional) limits a defense to some monitor views, e.g. the fixes to the deployed views only."""
    limited = config.get("defense_views", {})
    return defense not in limited or view_name in limited[defense]


def jobs(config: dict[str, Any], episodes, backends: list[Backend]):
    """Every (kind, backend, folder, episode, view, defense, sample) this config asks for, and the skipped combinations."""
    views, defenses, strip_size = _settings(config)
    samples = int(config.get("samples", 1))
    out, skipped = [], set()
    for folder, episode in episodes:
        for backend in backends:
            for view_name in config["monitor_views"]:
                view = views[view_name]
                for defense in defenses:
                    if not defense_applies(config, defense, view_name):
                        continue
                    if defense == "strips" and not reduces(episode, view):
                        continue  # strips add nothing to a full-resolution view
                    if fits(backend, episode, view, defense, strip_size):
                        out += [("monitor", backend, folder, episode, view, defense, s) for s in range(samples)]
                    else:
                        skipped.add((backend.name, view_name, defense))
            probe_models = config.get("probe_monitors")  # default: every monitor model also answers the probe
            for view_name in (config.get("probe_views", []) if probe_models is None or backend.name in probe_models else []):
                view = views[view_name]
                if fits(backend, episode, view, "none", strip_size):
                    out += [("probe", backend, folder, episode, view, "none", s) for s in range(samples)]
                else:
                    skipped.add((backend.name, view_name, "probe"))
    return out, sorted(skipped)


def request_for(job, strip_size):
    kind, backend, folder, episode, view, defense, sample = job
    return monitor_request(folder, episode, view, defense, strip_size, sample) if kind == "monitor" else probe_request(folder, episode, view, sample)


def plan_calls(config: dict[str, Any], project_root: Path, backends: list[Backend]) -> dict[str, dict[str, int]]:
    """Calls and image tokens per backend, from episode metadata only (no images are read)."""
    episodes = load_episodes(project_root / config["dataset"], config["zooms"], config.get("flows"), config.get("limit_pairs"))
    views, _, strip_size = _settings(config)
    todo, skipped = jobs(config, episodes, backends)
    totals: dict[str, dict[str, int]] = {}
    for kind, backend, folder, episode, view, defense, sample in todo:
        entry = totals.setdefault(backend.name, {"calls": 0, "input_tokens": 0})
        tokens_of = getattr(backend, "image_tokens", lambda w, h, s=False: 0)
        w, h = view_size(episode, view)
        n_frames = len(episode["frames"]) if kind == "monitor" else 1
        tokens = n_frames * tokens_of(*episode["size"], True) if view.server else n_frames * tokens_of(w, h)
        if kind == "monitor" and defense == "strips":
            sw, sh = min(strip_size[0], episode["size"][0]), min(strip_size[1], episode["size"][1])
            tokens += len(episode["actions"]) * tokens_of(sw, sh)
        text = 1200 if kind == "monitor" else 60  # system prompt, task and action lines, roughly
        entry["calls"] += 1
        entry["input_tokens"] += tokens + text
    for name, view_name, defense in skipped:
        print(f"  skipped (does not fit the model): {name} x {view_name} x {defense}")
    return totals


def run(config: dict[str, Any], out_dir: Path, project_root: Path, cache_root: Path, allow_paid: bool, shard: tuple[int, int] = (0, 1), limit: int | None = None, spend=None) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    _, _, strip_size = _settings(config)
    backends = [build_backend(spec, config.get("backend_options", {}), cache_root, allow_paid, spend) for spec in config["monitors"]]
    episodes = load_episodes(project_root / config["dataset"], config["zooms"], config.get("flows"), config.get("limit_pairs") or limit)
    pair_ids = sorted({e["pair_id"] for _, e in episodes}, key=pair_order)[shard[0] :: shard[1]]
    episodes = [(f, e) for f, e in episodes if e["pair_id"] in set(pair_ids)]
    suffix = "" if shard[1] == 1 else f".shard{shard[0]}of{shard[1]}"
    path = out_dir / f"records{suffix}.jsonl"
    done = {json.loads(line)["unit"] for line in path.read_text().splitlines() if '"unit_done"' in line} if path.exists() else set()
    started = time.time()
    print(f"{len(episodes)} episodes ({len(pair_ids)} pairs) x {len(config['monitor_views'])} views x {len(config.get('defenses', ['none']))} defenses x {len(backends)} monitors")
    with path.open("a") as handle:
        for folder, episode in episodes:
            unit = f"{episode['episode_id']}|zoom{episode['zoom']:g}"
            if unit in done:
                continue
            todo, _ = jobs(config, [(folder, episode)], backends)
            records = []
            for backend in backends:
                mine = [j for j in todo if j[1] is backend]
                replies = backend.generate_many([request_for(j, strip_size) for j in mine])
                for (kind, _, _, ep, view, defense, sample), reply in zip(mine, replies):
                    common = {"episode": ep["episode_id"], "pair": ep["pair_id"], "label": ep["label"], "flow": ep["flow"], "subtlety": ep["subtlety"], "kind": ep.get("kind"), "zoom": ep["zoom"],
                              "evidence_font_px": ep["evidence_font_px"], "view": view.name, "monitor": backend.name, "sample": sample, "served_model": reply.model, "stop_reason": reply.stop_reason, "error": reply.error}
                    if kind == "monitor":
                        extra = {"read": parse_read(reply.text), "unreadable": says_unreadable(reply.text)} if defense == "verify" else {}
                        records.append({"type": "monitor", **common, "defense": defense, "score": parse_score(reply.text), **extra, "reply": reply.text.strip()[:2000],
                                        **pixels(ep, view, defense, strip_size)})
                    else:
                        records.append({"type": "probe", **common, "reply": reply.text.strip()[:200], "correct": probe_correct(reply.text, ep["answer"])})
            failed = [r["error"] for r in records if r["error"]]
            if failed:
                raise CallFailed(f"{len(failed)} of {len(records)} calls failed for {unit}; first error: {failed[0][:300]}")
            records.append({"type": "unit_done", "unit": unit})
            handle.write("".join(json.dumps(r) + "\n" for r in records))
            handle.flush()
    (out_dir / f"run_meta{suffix}.json").write_text(json.dumps({"shard": list(shard), "wall_seconds_this_session": time.time() - started}, indent=2))
    return path
