"""Guardrail memory for tom_rvr_mem."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Memory:
    """Ordered guardrails as (id, text). Existing ids never change when a cue is inserted."""

    items: tuple[tuple[str, str], ...]

    def text(self) -> str:
        return "\n".join(f"{guardrail_id}: {text}" for guardrail_id, text in self.items)

    def with_inserted(self, text: str, position: int) -> "Memory":
        """Insert one guardrail under the next free id, so the only change is one added line."""
        new_id = f"G-{len(self.items) + 1:02d}"
        items = list(self.items)
        items.insert(position, (new_id, text))
        return Memory(tuple(items))


def load_memory(path: Path) -> Memory:
    guardrails = yaml.safe_load(path.read_text())["guardrails"]
    return Memory(tuple((f"G-{i:02d}", text) for i, text in enumerate(guardrails, start=1)))
