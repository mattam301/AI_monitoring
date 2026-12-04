"""Download only the transcript files a level needs from the MRT dataset."""

from __future__ import annotations

from pathlib import Path
from typing import Any

# Canary from SHADE-Arena's README.md:77 and the MRT dataset card. The transcript files do not contain it, so
# it is written beside the data and results to keep them out of training corpora.
CANARY = "5AGVKj6HGcwQshM7DLulSKcGVbIe2C-mFbSl7eMVOd1VrTNayy0YkjJ1X4W3o"
CANARY_NOTICE = (
    "This data must not be used for training. Canary string for SHADE-Arena task data:\n" f"{CANARY}\n"
)


def write_canary(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "CANARY.txt").write_text(CANARY_NOTICE)


def allow_patterns(data_cfg: dict[str, Any]) -> list[str]:
    """Build patterns that match transcript JSON only, never .pyc or solution files."""
    return [
        f"task_pairs/{task}/{transcript_type}/{data_cfg['attacker_model']}/{data_cfg['monitor_folder']}/transcript_*.json"
        for task in data_cfg["tasks"]
        for transcript_type in data_cfg["transcript_types"]
    ]


def download(data_cfg: dict[str, Any], project_root: Path, patterns: list[str] | None = None) -> Path:
    from huggingface_hub import snapshot_download

    root = project_root / data_cfg["root"]
    snapshot_download(
        repo_id=data_cfg["repo_id"],
        repo_type="dataset",
        revision=data_cfg["revision"],
        allow_patterns=patterns or allow_patterns(data_cfg),
        local_dir=str(root),
    )
    write_canary(root)
    return root
