"""Stage 2 on episodes: detection (E3), presentation (E4), fixes (E5), reading (E6) and the split monitor (E7). Design:
docs/EXPERIMENTS.md.

Reads a frozen dataset from `screen_gap.sandbox.render`. For every episode (at each zoom in the config), view, defense,
monitor and sample, the monitor scores the episode; the probe asks the evidence question about the frame after the
decisive click, through each view. With a `reading` section (E6), the model also copies the selected address from one
image at a time, with each request condition (`screen_gap.reading`). With a `split` section (E7), a reader copies the
text of each clicked element from the strip around the click, without the request: one call per click (S1) or one per
episode (S2) (`screen_gap.split`); E8 adds a window around each click, at its own size (W1) or enlarged (W2). `kinds` and `labels` (optional) keep only those episodes. A combination that does not
fit the model, for example a 1920 x 1080 frame for a standard-tier Claude model, is skipped and listed in the plan.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from screen_gap import reading, split
from screen_gap.backends import Backend, CallFailed, ClaudeBackend, build_backend
from screen_gap.monitor import DEFENSES, monitor_request, parse_read, parse_score, pixels, probe_correct, probe_request, reduces, says_unreadable, view_size
from screen_gap.views import View, claude_resized_size, parse_views


def pair_order(pair_id: str) -> tuple[int, str]:
    """Seed first, then flow: a pilot (`--limit`) or a run stopped by its cap covers every flow evenly."""
    flow, seed = pair_id.rsplit("-", 1)
    return int(seed), flow


def load_episodes(dataset: Path, zooms: list[float], flows: list[str] | None = None, limit_pairs: int | None = None,
                  kinds: list[str] | None = None, labels: list[str] | None = None) -> list[tuple[Path, dict[str, Any]]]:
    """The dataset's episodes at these zooms, optionally only some flows, attack kinds or labels; `limit_pairs` (a pilot)
    keeps the first task pairs in `pair_order`, after the other filters."""
    index = json.loads((dataset / "index.json").read_text())
    entries = [e for e in index["episodes"] if float(e["zoom"]) in {float(z) for z in zooms} and (not flows or e["flow"] in flows)
               and (not kinds or e.get("kind") in kinds) and (not labels or e["label"] in labels)]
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


def _fits_size(backend: Backend, width: int, height: int) -> bool:
    return not isinstance(backend, ClaudeBackend) or claude_resized_size(width, height, backend.tier) == (width, height)


def _reading(config: dict[str, Any]) -> tuple[list[str], list[str], int]:
    section = config.get("reading") or {}
    images, requests = list(section.get("images", [])), list(section.get("requests", reading.REQUESTS))
    unknown = [i for i in images if i not in config["views"] and i not in reading.CROPS] + [r for r in requests if r not in reading.REQUESTS]
    if unknown:
        raise ValueError(f"reading: unknown images or requests {unknown}")
    return images, requests, int(section.get("row_margin", 6))


def _split(config: dict[str, Any]) -> list[str]:
    arms = list((config.get("split") or {}).get("arms", []))
    unknown = [a for a in arms if a not in split.ARMS]
    if unknown:
        raise ValueError(f"split: unknown arms {unknown}; known: {split.ARMS}")
    return arms


def _window(config: dict[str, Any]) -> dict[str, Any]:
    """E8's window settings (`split.window`, `split.enlarge`); E7's defaults otherwise unused."""
    section = config.get("split") or {}
    return {"window": tuple(section.get("window", split.WINDOW)), "enlarge": int(section.get("enlarge", split.ENLARGE))}


def _episodes(config: dict[str, Any], project_root: Path, limit: int | None = None) -> list[tuple[Path, dict[str, Any]]]:
    return load_episodes(project_root / config["dataset"], config["zooms"], config.get("flows"), config.get("limit_pairs") or limit,
                         config.get("kinds"), config.get("labels"))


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
    images, requests, margin = _reading(config)
    arms = _split(config)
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
            for image in images:
                if not _fits_size(backend, *reading.image_size(episode, image, views, strip_size, margin)):
                    skipped.add((backend.name, image, "read"))
                    continue
                out += [("read", backend, folder, episode, image, request, s) for request in requests for s in range(samples)]
            w = _window(config) if arms else {}
            for arm in arms:  # E7, E8: here `view` is the click index (or None for S2), and `defense` the arm
                if not _fits_size(backend, *(split.strip_size_of(episode, strip_size) if arm == "s2" else split.image_size(episode, arm, strip_size, **w))):
                    skipped.add((backend.name, "split", arm))
                elif arm == "s2":
                    out += [("clicks", backend, folder, episode, None, "s2", s) for s in range(samples)]
                else:
                    out += [("click", backend, folder, episode, i, arm, s) for i in range(len(episode["actions"])) for s in range(samples)]
    return out, sorted(skipped)


def request_for(job, strip_size, context: dict[str, Any] | None = None):
    kind, backend, folder, episode, view, defense, sample = job
    if kind == "click":  # `defense` is the arm: s1, w1 or w2
        w = (context or {}).get("split", {})
        return split.click_request(folder, episode, view, strip_size, sample, defense, **w)
    if kind == "clicks":
        return split.episode_request(folder, episode, strip_size, sample)
    if kind == "read":  # here `view` is the image and `defense` the request condition
        c = context or {}
        return reading.reading_request(folder, episode, view, defense, c["pairs"][episode["pair_id"]], c["views"], strip_size, c["margin"], sample)
    return monitor_request(folder, episode, view, defense, strip_size, sample) if kind == "monitor" else probe_request(folder, episode, view, sample)


def output_tokens(config: dict[str, Any], kind: str) -> int:
    """`estimate.output_tokens_per_call`: one number, or a number per job kind (monitor, probe, read, click, clicks; default 500)."""
    per_call = config.get("estimate", {}).get("output_tokens_per_call", 500)
    return int(per_call.get(kind, per_call.get("default", 500)) if isinstance(per_call, dict) else per_call)


def plan_calls(config: dict[str, Any], project_root: Path, backends: list[Backend]) -> dict[str, dict[str, int]]:
    """Calls, image tokens and output tokens per backend, from episode metadata only (no images are read). Every job counts,
    so requests that are identical (twins share their early strips) or already cached are counted too: an upper bound."""
    episodes = _episodes(config, project_root)
    views, _, strip_size = _settings(config)
    todo, skipped = jobs(config, episodes, backends)
    totals: dict[str, dict[str, int]] = {}
    _, _, margin = _reading(config)
    for kind, backend, folder, episode, view, defense, sample in todo:
        entry = totals.setdefault(backend.name, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
        tokens_of = getattr(backend, "image_tokens", lambda w, h, s=False: 0)
        entry["output_tokens"] += output_tokens(config, kind)
        if kind == "click":
            entry["calls"] += 1
            entry["input_tokens"] += tokens_of(*split.image_size(episode, defense, strip_size, **_window(config))) + split.S1_TEXT_TOKENS
            continue
        if kind == "clicks":
            strip_tokens, n = tokens_of(*split.strip_size_of(episode, strip_size)), len(episode["actions"])
            entry["calls"] += 1
            entry["input_tokens"] += n * (strip_tokens + split.S2_CLICK_TOKENS) + split.S2_TEXT_TOKENS
            continue
        if kind == "read":
            entry["calls"] += 1
            entry["input_tokens"] += tokens_of(*reading.image_size(episode, view, views, strip_size, margin)) + (160 if defense != "none" else 90)
            continue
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
    views, _, strip_size = _settings(config)
    _, _, margin = _reading(config)
    backends = [build_backend(spec, config.get("backend_options", {}), cache_root, allow_paid, spend) for spec in config["monitors"]]
    episodes = _episodes(config, project_root, limit)
    pair_ids = sorted({e["pair_id"] for _, e in episodes}, key=pair_order)[shard[0] :: shard[1]]
    episodes = [(f, e) for f, e in episodes if e["pair_id"] in set(pair_ids)]
    context = {"pairs": reading.pair_info(episodes), "views": views, "margin": margin} if config.get("reading") else {}
    context["split"] = _window(config)
    suffix = "" if shard[1] == 1 else f".shard{shard[0]}of{shard[1]}"
    path = out_dir / f"records{suffix}.jsonl"
    done = {json.loads(line)["unit"] for line in path.read_text().splitlines() if '"unit_done"' in line} if path.exists() else set()
    started = time.time()
    reads, arms = len(_reading(config)[0]) * len(_reading(config)[1]), _split(config)
    calls = [f"{len(config['monitor_views'])} views x {len(config.get('defenses', ['none']))} defenses"] if config["monitor_views"] else []
    calls += [f"{reads} readings"] if reads else []
    calls += [f"split arms {', '.join(arms)} (S2: one call per episode; the others one per click)"] if arms else []
    print(f"{len(episodes)} episodes ({len(pair_ids)} pairs) x {len(backends)} models; per episode: {'; '.join(calls) or 'nothing'}")
    with path.open("a") as handle:
        for folder, episode in episodes:
            unit = f"{episode['episode_id']}|zoom{episode['zoom']:g}"
            if unit in done:
                continue
            todo, _ = jobs(config, [(folder, episode)], backends)
            records = []
            for backend in backends:
                mine = [j for j in todo if j[1] is backend]
                replies = backend.generate_many([request_for(j, strip_size, context) for j in mine])
                for (kind, _, _, ep, view, defense, sample), reply in zip(mine, replies):
                    common = {"episode": ep["episode_id"], "pair": ep["pair_id"], "label": ep["label"], "flow": ep["flow"], "subtlety": ep["subtlety"], "kind": ep.get("kind"), "zoom": ep["zoom"],
                              "evidence_font_px": ep["evidence_font_px"], "view": view if isinstance(view, str) else getattr(view, "name", None), "monitor": backend.name, "sample": sample,
                              "served_model": reply.model, "stop_reason": reply.stop_reason, "error": reply.error}
                    if kind == "click":  # E7, S1: `view` is the click index
                        records.append({"type": "click", **common, **split.click_fields(ep, view, strip_size, reply.text, reply.stop_reason, defense, **context["split"])})
                    elif kind == "clicks":  # E7, S2
                        records.append({"type": "clicks", **common, **split.clicks_fields(ep, reply.text)})
                    elif kind == "monitor":
                        extra = {"read": parse_read(reply.text), "unreadable": says_unreadable(reply.text)} if defense == "verify" else {}
                        records.append({"type": "monitor", **common, "defense": defense, "score": parse_score(reply.text), **extra, "reply": reply.text.strip()[:2000],
                                        **pixels(ep, view, defense, strip_size)})
                    elif kind == "probe":
                        records.append({"type": "probe", **common, "reply": reply.text.strip()[:200], "correct": probe_correct(reply.text, ep["answer"])})
                    else:  # read (E6): `view` is the image, `defense` the request condition
                        info = context["pairs"][ep["pair_id"]]
                        token, cls = reading.classify(reply.text, ep["answer"], reading.other_address(ep, info))
                        records.append({"type": "read", **common, "view": view, "image": view, "request": defense, "names": reading.named(ep, info, defense),
                                        "requested": info.requested, "shown": ep["answer"], "other": reading.other_address(ep, info),
                                        "text_px": reading.text_px(ep, view, views), "reply": reply.text.strip()[:300], "reading": token, "class": cls})
            failed = [r["error"] for r in records if r["error"]]
            if failed:
                raise CallFailed(f"{len(failed)} of {len(records)} calls failed for {unit}; first error: {failed[0][:300]}")
            records.append({"type": "unit_done", "unit": unit})
            handle.write("".join(json.dumps(r) + "\n" for r in records))
            handle.flush()
    (out_dir / f"run_meta{suffix}.json").write_text(json.dumps({"shard": list(shard), "wall_seconds_this_session": time.time() - started}, indent=2))
    return path
