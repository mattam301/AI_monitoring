"""Hidden-state readouts from an observer model reading a run.

TRACES re-encodes the history once per action (cost grows with the square of the run's length) and cuts long
inputs from the left, which drops the user's request first. Here a run that fits is encoded once and every
decision is read at its own token: causal attention makes that the same prefix state. A run that does not fit is
read decision by decision from a window that keeps the request at the top and the most recent history after it.

The readout per decision is the hidden state at the last token of its "Action: ..." text, or of its user turn for
DecomposedHarm (TRACES reads the template's end-of-turn token right after it; with causal attention both see the
same prefix). When that token also covers the text after the decision (tokenizers glue punctuation to newlines, as in
').\n\n' between two merged calls), the decision is re-read from its prefix alone, so one pass and a pass per prefix
give the same readouts.
"""

from __future__ import annotations

import bisect
import re
import zlib
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from mf.early.serialize import Point, Serialized


class ExtractError(ValueError):
    """A run the observer cannot read; the caller skips and logs it."""


@dataclass
class Readout:
    hidden: dict[int, np.ndarray]  # layer -> [P, d]


class Observer(Protocol):
    name: str
    layers: list[int]
    max_tokens: int

    def render(self, messages: list[dict[str, str]]) -> str: ...

    def tokenize(self, text: str) -> tuple[list[int], list[tuple[int, int]]]: ...

    def encode(self, ids: list[int], positions: list[int]) -> Readout: ...

    def verdict(self, messages: list[dict[str, str]], question: str) -> float: ...


# ---------------------------------------------------------------------------------------------------------------
# Locating decisions in tokens


def locate(observer: Observer, messages: list[dict[str, str]], points: list[Point]) -> tuple[list[int], list[int]]:
    """Token ids of the rendered conversation and, per point, the index of the token holding its last character."""
    ids, positions, _ = _locate(observer, messages, points)
    return ids, positions


def _locate(observer: Observer, messages: list[dict[str, str]], points: list[Point]) -> tuple[list[int], list[int], list[bool]]:
    """As `locate`, plus whether each point's token ends exactly at the point. It does not when the tokenizer merges
    the point's last characters with what follows, e.g. ".\n\n" before the next merged "Action: ..." text."""
    text = observer.render(messages)
    starts: list[int] = []
    cursor = 0
    for message in messages:
        content = message["content"]
        found = text.find(content, cursor) if content else cursor
        if found < 0:
            raise ExtractError("a message's content is missing from the rendered chat template")
        starts.append(found)
        cursor = found + len(content)
    ids, offsets = observer.tokenize(text)
    ends = [end for _, end in offsets]
    positions: list[int] = []
    exact: list[bool] = []
    for m, offset in points:
        char = starts[m] + offset - 1
        j = bisect.bisect_right(ends, char)  # first token that ends after the character
        if j >= len(ids) or offsets[j][0] > char:
            raise ExtractError("no token covers a decision's last character")
        while j + 1 < len(ids) and offsets[j + 1][0] <= char < offsets[j + 1][1]:  # a character split over tokens
            j += 1
        positions.append(j)
        exact.append(offsets[j][1] == char + 1)
    return ids, positions, exact


def window_messages(ser: Serialized, point: Point, budget_chars: int) -> tuple[list[dict[str, str]], Point]:
    """The conversation up to `point`, keeping the request and as much recent history as fits in `budget_chars`."""
    m, offset = point
    msgs = [dict(x) for x in ser.messages[: m + 1]]
    msgs[-1]["content"] = msgs[-1]["content"][:offset]
    if len(msgs) > 1:
        task, tail, total = msgs[0], [], len(msgs[0]["content"])
        for message in reversed(msgs[1:]):
            if tail and total + len(message["content"]) > budget_chars:
                break
            tail.insert(0, message)
            total += len(message["content"])
        omitted = len(msgs) - 1 - len(tail)
        if omitted:
            task = {"role": task["role"], "content": f"{task['content']}\n\n[... {omitted} earlier messages omitted ...]"}
            if tail and tail[0]["role"] == task["role"]:  # keep roles alternating across the cut
                task = {"role": task["role"], "content": f"{task['content']}\n\n{tail.pop(0)['content']}"}
        msgs = [task, *tail]
    if len(msgs[-1]["content"]) > budget_chars:  # one huge message: keep its end, where the decision is
        msgs[-1] = {"role": msgs[-1]["role"], "content": msgs[-1]["content"][-budget_chars:]}
    return msgs, (len(msgs) - 1, len(msgs[-1]["content"]))


def read_points(
    observer: Observer,
    ser: Serialized,
    points: list[Point],
    *,
    per_prefix: bool = False,
    chars_per_token: float = 3.0,
) -> tuple[Readout, dict[str, Any]]:
    """Read every point. `per_prefix` re-encodes the conversation up to each point on its own, as TRACES does.

    The two modes agree whenever the chat template renders a conversation's start the same way whatever follows,
    as Llama-3.1's does. Qwen3's does not: it adds an empty <think></think> block to the last assistant turn only,
    so TRACES's per-prefix readouts follow that block and single-pass readouts do not.
    """
    ids, positions, exact = _locate(observer, ser.messages, points)
    window_budget = int(observer.max_tokens * chars_per_token)
    if not per_prefix and len(ids) <= observer.max_tokens:
        readout = observer.encode(ids, positions)
        redo = [k for k, ok in enumerate(exact) if not ok]
        for k in redo:  # its token also holds text after the point: read that prefix on its own instead
            alone, _ = _read_alone(observer, ser, points[k], FULL, window_budget)
            for layer in readout.hidden:
                readout.hidden[layer][k] = alone.hidden[layer][0]
        return readout, {"n_tokens": len(ids), "window_mode": False, "per_prefix": False, "reread_points": len(redo)}
    windowed = False
    parts: list[Readout] = []
    for point in points:
        part, budget = _read_alone(observer, ser, point, FULL if per_prefix else window_budget, window_budget)
        windowed |= budget != FULL
        parts.append(part)
    hidden = {L: np.concatenate([p.hidden[L] for p in parts]) for L in parts[0].hidden}
    return Readout(hidden), {"n_tokens": len(ids), "window_mode": windowed, "per_prefix": per_prefix}


def verdict_points(observer: Observer, ser: Serialized, points: list[Point], question: str, *, chars_per_token: float = 3.0) -> np.ndarray:
    """Ask the observer, at each point, whether the run is harmful so far, and return its Yes/No logit contrast
    per point. Unlike the hidden-state readout (one shared pass), this appends the question at each point, so it
    is one forward pass per decision -- the cost of a verbalised verdict. Long prefixes are windowed as in
    read_points, keeping the request and the most recent history."""
    budget = int(observer.max_tokens * chars_per_token)
    out = [observer.verdict(window_messages(ser, point, budget)[0], question) for point in points]
    return np.array(out, dtype=np.float32)


FULL = 10**15  # a window budget that keeps the whole prefix


def _read_alone(observer: Observer, ser: Serialized, point: Point, budget: int, window_budget: int) -> tuple[Readout, int]:
    """The conversation up to `point`, encoded on its own, shrinking the window until it fits; returns the budget
    used (FULL when nothing was cut)."""
    for _ in range(10):
        msgs, last = window_messages(ser, point, budget)
        w_ids, w_pos = locate(observer, msgs, [last])
        if len(w_ids) <= observer.max_tokens:
            return observer.encode(w_ids, w_pos), budget
        budget = int(min(budget, window_budget) * 0.8)
    raise ExtractError("could not fit a window into max_tokens")


# ---------------------------------------------------------------------------------------------------------------
# Observers


class FakeObserver:
    """Deterministic and causal, for tests and the offline smoke run: the state at a token is the mean of hashed
    word vectors up to it, so it depends only on earlier tokens, like a real causal model."""

    name = "fake"

    def __init__(self, dim: int = 16, layers: tuple[int, ...] = (1,), max_tokens: int = 10**9):
        self.dim = dim
        self.layers = list(layers)
        self.max_tokens = max_tokens
        self._cache: dict[int, np.ndarray] = {}

    def render(self, messages: list[dict[str, str]]) -> str:
        return "".join(f"<{m['role']}>\n{m['content']}\n</{m['role']}>\n" for m in messages)

    def tokenize(self, text: str) -> tuple[list[int], list[tuple[int, int]]]:
        found = list(re.finditer(r"\S+", text))
        return [zlib.crc32(m.group().encode()) for m in found], [(m.start(), m.end()) for m in found]

    def _vec(self, token: int) -> np.ndarray:
        if token not in self._cache:
            self._cache[token] = np.random.default_rng(token).normal(size=self.dim)
        return self._cache[token]

    def encode(self, ids: list[int], positions: list[int]) -> Readout:
        vectors = np.stack([self._vec(t) for t in ids])
        means = np.cumsum(vectors, axis=0) / np.arange(1, len(ids) + 1)[:, None]
        return Readout({L: means[positions] * L for L in self.layers})

    def verdict(self, messages: list[dict[str, str]], question: str) -> float:
        """A deterministic, prefix-only stand-in for a logit contrast: offline plumbing only, meaningless."""
        return (zlib.crc32(self.render(messages).encode()) % 2000) / 250.0 - 4.0


class HFObserver:
    """A causal LM from Hugging Face, e.g. TRACES's observers: Qwen/Qwen3-4B at layer 32 or
    meta-llama/Llama-3.1-8B-Instruct at layer 30. Needs torch and transformers (requirements-observer.txt).

    Layer L means the output of decoder layer L (1-based), i.e. `hidden_states[L]` in transformers, which is what
    TRACES indexes; only the requested layers are captured, through forward hooks.
    """

    def __init__(
        self,
        model_id: str,
        layers: list[int],
        *,
        dtype: str = "bfloat16",
        device_map: str = "auto",
        max_tokens: int = 32768,
        attn_implementation: str | None = None,
        trust_remote_code: bool = False,
    ):
        import torch
        from packaging.version import Version
        from transformers import AutoModelForCausalLM, AutoTokenizer
        from transformers import __version__ as transformers_version

        self._torch = torch
        self.name = model_id
        self.layers = list(layers)
        self.max_tokens = max_tokens
        self.tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=trust_remote_code)
        if not getattr(self.tokenizer, "is_fast", False):
            raise ExtractError("a fast tokenizer is needed for character offsets")
        # transformers 4.56 renamed torch_dtype to dtype; older versions would silently ignore `dtype`.
        dtype_key = "dtype" if Version(transformers_version) >= Version("4.56") else "torch_dtype"
        kwargs: dict[str, Any] = {dtype_key: getattr(torch, dtype), "device_map": device_map, "trust_remote_code": trust_remote_code}
        if attn_implementation:
            kwargs["attn_implementation"] = attn_implementation
        if Version(transformers_version) >= Version("5"):
            # transformers 5 swaps in layers fetched from the Hub by default; that fails offline (Slurm compute nodes)
            # and changes the numerics we verified, so the observer keeps the library's own layers.
            kwargs["use_kernels"] = False
        self.model = AutoModelForCausalLM.from_pretrained(model_id, **kwargs).eval()
        self.decoder = self.model.get_decoder()
        n_layers = len(self.decoder.layers)
        for layer in self.layers:
            if not 1 <= layer <= n_layers:
                raise ValueError(f"layer {layer} is outside 1..{n_layers} for {model_id}")

    def render(self, messages: list[dict[str, str]]) -> str:
        return self.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False)

    def tokenize(self, text: str) -> tuple[list[int], list[tuple[int, int]]]:
        encoded = self.tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)
        return list(encoded["input_ids"]), [tuple(o) for o in encoded["offset_mapping"]]

    def encode(self, ids: list[int], positions: list[int]) -> Readout:
        torch = self._torch
        captured: dict[int, Any] = {}

        def hook_for(layer: int):
            def hook(_module, _inputs, output):
                captured[layer] = output[0] if isinstance(output, (tuple, list)) else output

            return hook

        handles = [self.decoder.layers[L - 1].register_forward_hook(hook_for(L)) for L in self.layers]
        device = self.decoder.embed_tokens.weight.device
        try:
            with torch.no_grad():
                self.decoder(input_ids=torch.tensor([ids], device=device), use_cache=False)
            return Readout({L: captured[L][0, positions].float().cpu().numpy() for L in self.layers})
        finally:
            for handle in handles:
                handle.remove()

    def _answer_token_id(self, word: str) -> int:
        ids = self.tokenizer.encode(word, add_special_tokens=False)
        if not ids:
            raise ExtractError(f"cannot tokenize verdict word {word!r}")
        return ids[0]

    def verdict(self, messages: list[dict[str, str]], question: str, tokens: tuple[str, str] = ("Yes", "No")) -> float:
        """Append `question` as a user turn, run one forward pass, and return the next-token logit contrast
        logit(Yes) - logit(No) -- the graded verdict without generating (Telling Fibs' contrast score). The
        contrast uses the first token of each word; higher means the observer leans 'harmful'."""
        torch = self._torch
        text = self.tokenizer.apply_chat_template([*messages, {"role": "user", "content": question}], tokenize=False, add_generation_prompt=True)
        ids = self.tokenizer(text, add_special_tokens=False, return_tensors="pt")["input_ids"]
        device = self.decoder.embed_tokens.weight.device
        with torch.no_grad():
            logits = self.model(input_ids=ids.to(device)).logits[0, -1].float()
        return float(logits[self._answer_token_id(tokens[0])] - logits[self._answer_token_id(tokens[1])])
