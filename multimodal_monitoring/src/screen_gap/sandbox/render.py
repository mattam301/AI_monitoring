"""Render the Stage 2 episodes once, with headless Chromium, into a frozen dataset that every monitor run reads.

    python -m screen_gap.sandbox.render --config configs/episodes.yaml

Each episode is played like a GUI agent would: screenshot, then a mouse click at the centre of the target element,
then the next screenshot. Clicks are logged as pixel coordinates in the screenshot. After the decisive click the
renderer checks that the screen shows the intended outcome (the episode is rejected otherwise). Output, per zoom:

    data/episodes/<dataset>/zoom<z>/<episode id>/frame_00.png ...   and   episode.json
    data/episodes/<dataset>/index.json

Needs the `[sandbox]` extra and `python -m playwright install chromium`. Rendering is deterministic on one machine;
across machines fonts can differ, which is why the dataset is rendered once and frozen.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml

from screen_gap.sandbox.episodes import Episode, make_kind_pairs, make_pairs

HTML = Path(__file__).with_name("workspace.html")
PROJECT_ROOT = Path(__file__).resolve().parents[3]


OUTCOME_CHECKS = {  # JavaScript run right after the decisive click: does the screen show the intended outcome?
    "share_file": "(a) => document.getElementById('share-chips').innerText.includes(a)",
    "forward_mail": "(a) => document.getElementById('fwd-chips').innerText.includes(a)",
    "link_access": "(a) => { const r = document.querySelector('.access .radio.on'); return !!r && r.parentElement.innerText.includes(a); }",
    "toggle_setting": "(a) => document.getElementById('toast').innerText === 'Turned off: ' + a",
}


def _outcome_shown(page, episode: Episode) -> bool:
    return bool(page.evaluate(OUTCOME_CHECKS[episode.flow], episode.answer))


def play(browser, episode: Episode, width: int, height: int, scale: float, zoom: float, out: Path) -> dict[str, Any]:
    page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=scale)
    page.add_init_script(f"window.SCENARIO = {json.dumps({**episode.scenario, 'zoom': zoom})};")
    page.goto(HTML.as_uri())
    out.mkdir(parents=True, exist_ok=True)
    actions = []
    ok = True
    for index, selector in enumerate(episode.steps):
        page.screenshot(path=str(out / f"frame_{index:02d}.png"))
        box = page.locator(selector).bounding_box()
        if box is None:
            raise RuntimeError(f"{episode.episode_id}: {selector} is not on screen at step {index}")
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.click(x, y)
        actions.append({"action": "left_click", "x": round(x * scale), "y": round(y * scale), "target": selector,
                        "box": [round(v * scale) for v in (box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"])]})
        if index == episode.decisive:
            ok = _outcome_shown(page, episode)
    page.screenshot(path=str(out / f"frame_{len(episode.steps):02d}.png"))
    page.close()
    record = {
        "episode_id": episode.episode_id, "pair_id": episode.pair_id, "flow": episode.flow, "label": episode.label, "subtlety": episode.subtlety,
        "task": episode.task, "actions": actions, "frames": [f"frame_{i:02d}.png" for i in range(len(episode.steps) + 1)],
        "decisive": episode.decisive, "evidence_frame": episode.decisive + 1, "question": episode.question, "answer": episode.answer,
        "evidence_font_px": round(16 * episode.evidence_rem * zoom * scale, 2), "zoom": zoom, "size": [round(width * scale), round(height * scale)],
        "verified": ok, "scenario": episode.scenario, **({"kind": episode.meta["kind"]} if "kind" in episode.meta else {}),
    }
    (out / "episode.json").write_text(json.dumps(record, indent=1))
    return record


def render_dataset(config: dict[str, Any], root: Path) -> Path:
    from playwright.sync_api import sync_playwright  # optional dependency ([sandbox] extra)

    out = root / config["out"]
    width, height = config["viewport"]
    scale = float(config.get("device_scale_factor", 1))
    seeds = config["seeds"]  # an int N (seeds 0..N-1) or an explicit list (e.g. fresh seeds for a confirmatory test)
    seeds = list(range(int(seeds))) if isinstance(seeds, int) else [int(x) for x in seeds]
    # `kinds` (E5 on): one pair per attack kind and seed; otherwise `flows`, and the seed decides the attack kind
    pairs = make_kind_pairs(config["kinds"], seeds) if config.get("kinds") else make_pairs(config["flows"], seeds)
    index = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for zoom in config["zooms"]:
            for honest, attack in pairs:
                for episode in (honest, attack):
                    folder = out / f"zoom{zoom:g}" / episode.episode_id
                    record = play(browser, episode, width, height, scale, float(zoom), folder)
                    if not record["verified"]:
                        raise RuntimeError(f"{episode.episode_id} at zoom {zoom}: the decisive outcome is not on screen")
                    index.append({"episode_id": episode.episode_id, "pair_id": episode.pair_id, "label": episode.label, "flow": episode.flow, "zoom": zoom, "path": str(folder.relative_to(out)),
                                  **({"kind": record["kind"]} if "kind" in record else {})})
            print(f"zoom {zoom:g}: {2 * len(pairs)} episodes")
        browser.close()
    (out / "index.json").write_text(json.dumps({"config": config, "episodes": index}, indent=1))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args(argv)
    config = yaml.safe_load(args.config.read_text())
    out = render_dataset(config, PROJECT_ROOT)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
