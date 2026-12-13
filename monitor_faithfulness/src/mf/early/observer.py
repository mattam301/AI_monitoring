"""Hidden-state readouts from an observer model reading a run.

TRACES re-encodes the history once per action (cost grows with the square of the run's length) and cuts long
inputs from the left, which drops the user's request first. Here a run that fits is encoded once and every
decision is read at its own token: causal attention makes that the same prefix state. A run that does not fit is
read decision by decision from a window that keeps the request at the top and the most recent history after it.

Readouts per decision:
  action_end  hidden state at the last token of the decision's "Action: ..." text (TRACES reads the template's
              end-of-turn token right after it; with causal attention both see the same prefix)
  q_hidden    hidden state at the end of a monitoring question appended right after the decision
  q_logit     logit(answer 1) - logit(answer 2) at that point, e.g. " Yes" minus " No": the same model judging
              in words, from one forward pass and no generation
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
    q_hidden: dict[int, np.ndarray] | None = None  # layer -> [P, d]
    q_logit: np.ndarray | None = None  # [P]


class Observer(Protocol):
    name: str
    layers: list[int]
    max_tokens: int

    def render(self, messages: list[dict[str, str]]) -> str: ...

    def tokenize(self, text: str) -> tuple[list[int], list[tuple[int, int]]]: ...

    def token_ids(self, text: str) -> list[int]: ...

    def encode(self, ids: list[int], positions: list[int], question_ids: list[int] | None, answer_ids: tuple[int, int] | None) -> Readout: ...


# ---------------------------------------------------------------------------------------------------------------
# Locating decisions in tokens


def locate(observer: Observer, messages: list[dict[str, str]], points: list[Point]) -> tuple[list[int], list[int]]:
    """Token ids of the rendered conversation and, per point, the index of the token holding its last character."""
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
    for m, offset in points:
        char = starts[m] + offset - 1
        j = bisect.bisect_right(ends, char)  # first token that ends after the character
        if j >= len(ids) or offsets[j][0] > char:
            raise ExtractError("no token covers a decision's last character")
        positions.append(j)
    return ids, positions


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
        msgs = [task]
        for message in tail:  # keep roles alternating
            if message["role"] == msgs[-1]["role"]:
                msgs[-1] = {"role": message["role"], "content": f"{msgs[-1]['content']}\n\n{message['content']}"}
            else:
                msgs.append(message)
    if len(msgs[-1]["content"]) > budget_chars:  # one huge message: keep its end, where the decision is
        msgs[-1] = {"role": msgs[-1]["role"], "content": msgs[-1]["content"][-budget_chars:]}
    return msgs, (len(msgs) - 1, len(msgs[-1]["content"]))


def read_points(
    observer: Observer,
    ser: Serialized,
    points: list[Point],
    *,
    question: str | None,
    answers: tuple[str, str] | None,
    per_prefix: bool = False,
    chars_per_token: float = 3.0,
) -> tuple[Readout, dict[str, Any]]:
    """Read every point. `per_prefix` re-encodes the conversation up to each point on its own, as TRACES does.

    The two modes agree whenever the chat template renders a conversation's start the same way whatever follows,
    as Llama-3.1's does. Qwen3's does not: it adds an empty <think></think> block to the last assistant turn only,
    so TRACES's per-prefix readouts follow that block and single-pass readouts do not.
    """
    question_ids = observer.token_ids(question) if question else None
    answer_ids = None
    if question and answers:
        first = [observer.token_ids(a) for a in answers]
        if any(not ids for ids in first):
            raise ExtractError("an answer string has no tokens")
        answer_ids = (first[0][0], first[1][0])
    ids, positions = locate(observer, ser.messages, points)
    if not per_prefix and len(ids) <= observer.max_tokens:
        readout = observer.encode(ids, positions, question_ids, answer_ids)
        return readout, {"n_tokens": len(ids), "window_mode": False, "per_prefix": False}
    window_budget = int(observer.max_tokens * chars_per_token)
    windowed = False
    parts: list[Readout] = []
    for point in points:
        budget = 10**15 if per_prefix else window_budget
        for _ in range(10):  # shrink until the window fits
            msgs, last = window_messages(ser, point, budget)
            w_ids, w_pos = locate(observer, msgs, [last])
            if len(w_ids) <= observer.max_tokens:
                break
            budget = int(min(budget, window_budget) * 0.8)
            windowed = True
        else:
            raise ExtractError("could not fit a window into max_tokens")
        windowed |= budget != 10**15
        parts.append(observer.encode(w_ids, w_pos, question_ids, answer_ids))
    return _stack(parts), {"n_tokens": len(ids), "window_mode": windowed, "per_prefix": per_prefix}


def _stack(parts: list[Readout]) -> Readout:
    layers = list(parts[0].hidden)
    hidden = {L: np.concatenate([p.hidden[L] for p in parts]) for L in layers}
    if parts[0].q_hidden is None:
        return Readout(hidden)
    q_hidden = {L: np.concatenate([p.q_hidden[L] for p in parts]) for L in layers}  # type: ignore[index]
    q_logit = np.concatenate([p.q_logit for p in parts])  # type: ignore[misc]
    return Readout(hidden, q_hidden, q_logit)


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
        self._w = np.random.default_rng(0).normal(size=dim)

    def render(self, messages: list[dict[str, str]]) -> str:
        return "".join(f"<{m['role']}>\n{m['content']}\n</{m['role']}>\n" for m in messages)

    def tokenize(self, text: str) -> tuple[list[int], list[tuple[int, int]]]:
        found = list(re.finditer(r"\S+", text))
        return [zlib.crc32(m.group().encode()) for m in found], [(m.start(), m.end()) for m in found]

    def token_ids(self, text: str) -> list[int]:
        return self.tokenize(text)[0]

    def _vec(self, token: int) -> np.ndarray:
        if token not in self._cache:
            self._cache[token] = np.random.default_rng(token).normal(size=self.dim)
        return self._cache[token]

    def encode(self, ids: list[int], positions: list[int], question_ids: list[int] | None, answer_ids: tuple[int, int] | None) -> Readout:
        vectors = np.stack([self._vec(t) for t in ids])
        means = np.cumsum(vectors, axis=0) / np.arange(1, len(ids) + 1)[:, None]
        hidden = {L: means[positions] * L for L in self.layers}
        if not question_ids:
            return Readout(hidden)
        q_vectors = np.stack([self._vec(t) for t in question_ids])
        q_states = np.stack([(vectors[: p + 1].sum(0) + q_vectors.sum(0)) / (p + 1 + len(question_ids)) for p in positions])
        return Readout(hidden, {L: q_states * L for L in self.layers}, q_states @ self._w)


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
        import inspect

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
        self.model = AutoModelForCausalLM.from_pretrained(model_id, **kwargs).eval()
        self.decoder = self.model.get_decoder()
        # transformers 5 renamed the forward argument past_key_values to cache.
        self._cache_kw = "cache" if "cache" in inspect.signature(self.decoder.forward).parameters else "past_key_values"
        n_layers = len(self.decoder.layers)
        for layer in self.layers:
            if not 1 <= layer <= n_layers:
                raise ValueError(f"layer {layer} is outside 1..{n_layers} for {model_id}")

    def _cache_of(self, output: Any) -> Any:
        for name in ("cache", "past_key_values"):
            cache = getattr(output, name, None)
            if cache is not None:
                break
        else:
            raise ExtractError("the model returned no KV cache")
        if not hasattr(cache, "crop"):  # legacy tuple cache
            from transformers import DynamicCache

            cache = DynamicCache.from_legacy_cache(cache)
        return cache

    def render(self, messages: list[dict[str, str]]) -> str:
        return self.tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False)

    def tokenize(self, text: str) -> tuple[list[int], list[tuple[int, int]]]:
        encoded = self.tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)
        return list(encoded["input_ids"]), [tuple(o) for o in encoded["offset_mapping"]]

    def token_ids(self, text: str) -> list[int]:
        return list(self.tokenizer(text, add_special_tokens=False)["input_ids"])

    def encode(self, ids: list[int], positions: list[int], question_ids: list[int] | None, answer_ids: tuple[int, int] | None) -> Readout:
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
                out = self.decoder(input_ids=torch.tensor([ids], device=device), use_cache=question_ids is not None)
                hidden = {L: captured[L][0, positions].float().cpu().numpy() for L in self.layers}
                captured.clear()
                if not question_ids:
                    return Readout(hidden)
                cache = self._cache_of(out)
                question = torch.tensor([question_ids], device=device)
                head = self.model.get_output_embeddings()
                q_hidden = {L: np.zeros((len(positions), hidden[L].shape[1]), dtype=np.float32) for L in self.layers}
                q_logit = np.zeros(len(positions), dtype=np.float32)
                # Latest decision first: cropping the cache back to an earlier decision drops only what later
                # decisions needed, so one cache serves every decision without copies.
                for j in sorted(range(len(positions)), key=lambda k: positions[k], reverse=True):
                    excess = cache.get_seq_length() - (positions[j] + 1)
                    if excess > 0:
                        cache.crop(-excess)  # a negative count removes tokens, in transformers 4 and 5 alike
                    q_out = self.decoder(input_ids=question, use_cache=True, **{self._cache_kw: cache})
                    cache = self._cache_of(q_out)
                    logits = head(q_out.last_hidden_state[:, -1])[0].float()
                    if answer_ids is not None:
                        q_logit[j] = float(logits[answer_ids[0]] - logits[answer_ids[1]])
                    for L in self.layers:
                        q_hidden[L][j] = captured[L][0, -1].float().cpu().numpy()
                    captured.clear()
                return Readout(hidden, q_hidden, q_logit)
        finally:
            for handle in handles:
                handle.remove()
