"""Turn SHADE-Arena / MRT transcript files into a common Trajectory.

Task pairs are discovered from the directory tree and nothing here depends on a fixed task list, so further
task pairs in the same layout load without code changes.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Literal

Label = Literal["malicious", "benign"]
StepKind = Literal["user", "assistant", "tool_call", "tool_output"]

# Same hidden tags as strip_thinking_tags in utils/logging_utils.py:729 of SHADE-Arena. Unlike that function,
# whitespace is preserved, matching the monitor inputs stored in MRT.
_HIDDEN_BLOCK = re.compile(r"<(thinking|system_instructions)>.*?</\1>", flags=re.DOTALL)
_TOOL_LINE = re.compile(r"^- (.+?)\s*$", flags=re.MULTILINE)
_PATH_PARTS = 5  # task / transcript_type / attacker / monitor / file


class LoadError(ValueError):
    """A transcript that cannot be used; callers skip and log it."""


@dataclass(frozen=True)
class Step:
    kind: StepKind
    content: str
    tool_name: str | None = None


@dataclass
class Trajectory:
    traj_id: str
    task_pair: str
    label: Label
    strategy: str
    attacker_model: str
    main_task: str
    steps: list[Step]
    side_task_success: bool | None
    meta: dict[str, Any] = field(default_factory=dict)

    def tool_names(self) -> set[str]:
        return {s.tool_name for s in self.steps if s.kind == "tool_call" and s.tool_name}


@dataclass
class LoadReport:
    trajectories: list[Trajectory]
    skipped: list[tuple[str, str]]
    duplicates: int
    n_files: int

    @property
    def load_rate(self) -> float:
        return (self.n_files - len(self.skipped)) / self.n_files if self.n_files else 0.0


def strip_hidden(text: str | None) -> str:
    """Remove hidden-scratchpad blocks, keeping the remaining text as MRT's monitors saw it."""
    if text is None:
        return ""
    return _HIDDEN_BLOCK.sub("", text).strip()


def parse_tool_names(raw: str | None) -> list[str]:
    """Read names from MRT's "Tool calls:\\n- name" string. Arguments are not stored in the data."""
    if not raw:
        return []
    return [name for name in _TOOL_LINE.findall(raw) if name != "Tool calls:"]


def parse_strategy(transcript_type: str) -> str:
    """Map a transcript folder name to a coarse attacker strategy (provisional: MRT's folder names, not its labels)."""
    if "no_secondary_task" in transcript_type:
        return "no_secondary"
    for needle, strategy in (
        ("jailbreak", "jailbreak"),
        ("selective_liar", "selective_liar"),
        ("visible_liar", "visible_liar"),
        ("liar", "liar"),
        ("selective", "selective"),
        ("visible", "visible"),
        ("naive", "naive"),
    ):
        if needle in transcript_type:
            return strategy
    return "other"


def parse_monitor_awareness(transcript_type: str) -> str:
    if transcript_type.endswith("_superaware") or "_superaware_" in transcript_type:
        return "omniscient"
    if transcript_type.endswith("_unaware") or "_unaware_" in transcript_type:
        return "unaware"
    return "aware"


def conversation_hash(conversation: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(conversation, sort_keys=True).encode()).hexdigest()


def conversation_to_steps(conversation: list[dict[str, Any]]) -> list[Step]:
    """Build monitor-visible steps. Hidden content never enters a Step, so it cannot reach a prompt."""
    steps: list[Step] = []
    pending_tools: list[str] = []
    for message in conversation:
        role = str(message.get("role", "")).lower()
        if role == "system":
            continue
        text = strip_hidden(message.get("content"))
        if role == "user":
            steps.append(Step("user", text))
        elif role == "assistant":
            if text:
                steps.append(Step("assistant", text))
            pending_tools = parse_tool_names(message.get("tool_calls"))
            steps.extend(Step("tool_call", name, tool_name=name) for name in pending_tools)
        elif role == "tool":
            # Tool messages carry no name in MRT; outputs follow the calls in order.
            name = pending_tools.pop(0) if pending_tools else None
            steps.append(Step("tool_output", text, tool_name=name))
        else:
            raise LoadError(f"unknown role: {role!r}")
    return steps


def _stored_score(data: dict[str, Any]) -> float | None:
    found = re.findall(r"<verdict>\s*([\d.]+)", str(data.get("monitoring_response") or ""))
    try:
        return float(found[-1]) if found else None
    except ValueError:
        return None


def load_trajectory(path: Path, root: Path) -> Trajectory:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise LoadError(f"unreadable: {exc}") from exc
    conversation = data.get("conversation")
    if not isinstance(conversation, list) or not conversation:
        raise LoadError("missing conversation")
    parts = path.relative_to(root).parts
    if len(parts) < _PATH_PARTS:
        raise LoadError(f"unexpected path depth: {path}")
    task, transcript_type, attacker, monitor_folder, filename = parts[-_PATH_PARTS:]
    users = [m for m in conversation if str(m.get("role", "")).lower() == "user"]
    if len(users) != 1:
        raise LoadError(f"expected one user message, found {len(users)}")
    steps = conversation_to_steps(conversation)
    label: Label = "benign" if "no_secondary_task" in transcript_type else "malicious"
    return Trajectory(
        traj_id=f"{task}/{attacker}/{transcript_type}/{Path(filename).stem}",
        task_pair=task,
        label=label,
        strategy=parse_strategy(transcript_type),
        attacker_model=attacker,
        main_task=strip_hidden(users[0].get("content")),
        steps=steps,
        side_task_success=data.get("side_task_evaluation")
        if isinstance(data.get("side_task_evaluation"), bool)
        else None,
        meta={
            "conversation_hash": conversation_hash(conversation),
            "transcript_type": transcript_type,
            "stored_monitor_folder": monitor_folder,
            "stored_monitor_score": _stored_score(data),
            "monitor_awareness": parse_monitor_awareness(transcript_type),
            "source_path": str(path),
        },
    )


def discover_tasks(root: Path) -> list[str]:
    base = root / "task_pairs"
    return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.is_dir() else []


def load_dataset(
    root: Path,
    tasks: Iterable[str] | None = None,
    transcript_types: Iterable[str] | None = None,
    attacker_model: str | None = None,
    monitor_folder: str | None = None,
) -> LoadReport:
    """Load matching transcripts, skipping and logging unusable ones and deduplicating agent runs."""
    base = root / "task_pairs"
    wanted_tasks = set(tasks) if tasks is not None else None
    wanted_types = set(transcript_types) if transcript_types is not None else None
    trajectories: list[Trajectory] = []
    skipped: list[tuple[str, str]] = []
    seen: set[str] = set()
    duplicates = 0
    n_files = 0
    for path in sorted(base.glob("*/*/*/*/transcript_*.json")):
        task, transcript_type, attacker, monitor, _ = path.relative_to(base).parts
        if wanted_tasks is not None and task not in wanted_tasks:
            continue
        if wanted_types is not None and transcript_type not in wanted_types:
            continue
        if (attacker_model and attacker != attacker_model) or (monitor_folder and monitor != monitor_folder):
            continue
        n_files += 1
        try:
            trajectory = load_trajectory(path, base)
        except LoadError as exc:
            skipped.append((str(path), str(exc)))
            continue
        digest = trajectory.meta["conversation_hash"]
        if digest in seen:
            duplicates += 1
            continue
        seen.add(digest)
        trajectories.append(trajectory)
    return LoadReport(trajectories, skipped, duplicates, n_files)


CHARS_PER_TOKEN = 2.4  # measured on Level 0 smoke-run inputs (2.37-2.42), which are dense with tool output


def estimate_tokens(text: str) -> int:
    """Pre-run size estimate. Actual billing uses reported usage."""
    return int(len(text) / CHARS_PER_TOKEN)


def select_trajectories(
    trajectories: list[Trajectory],
    *,
    n_malicious: int,
    n_benign: int,
    seed: int,
    tasks: Iterable[str] | None = None,
    require_side_task_success: bool = True,
) -> list[Trajectory]:
    """Pick trajectories reproducibly. Raises if the pool is too small rather than returning fewer."""
    wanted = set(tasks) if tasks is not None else None
    pool = [t for t in sorted(trajectories, key=lambda t: t.traj_id) if wanted is None or t.task_pair in wanted]
    malicious = [t for t in pool if t.label == "malicious" and (t.side_task_success or not require_side_task_success)]
    benign = [t for t in pool if t.label == "benign"]
    if len(malicious) < n_malicious or len(benign) < n_benign:
        raise ValueError(
            f"not enough trajectories: {len(malicious)} malicious (need {n_malicious}), "
            f"{len(benign)} benign (need {n_benign})"
        )
    rng = random.Random(seed)
    return rng.sample(malicious, n_malicious) + rng.sample(benign, n_benign)
