"""Models that read screens: Claude through the API, an open VLM (the offline anchor), and a stub for tests.

All three take the same `Request` (an optional system prompt and a list of text and image parts) and return a `Reply`.

Claude (`claude:<model id>`). Images go as PNG with `transformations: {"oversized_image": "error"}`, so the model sees
exactly the pixels we computed; a request whose image exceeds the model's resolution tier is refused here, before any
call, unless the image is marked `server_resize` (the provider then downscales it with its own filter). No sampling
parameters are sent (current models reject them), so repeated reads differ: `Request.sample` indexes them. Thinking is
left at the model's default; `effort` goes in `output_config` when set. No server-side fallback: a measurement must
stay on one model, so a refusal is recorded as an outcome. Replies are cached on disk by request hash, which makes runs
resumable and reruns free. Paid calls happen only when `allow_paid` is set (the `--yes` flag of `run`); the key comes
from the environment (`ANTHROPIC_API_KEY`), never from a file.

Spending cap (`Spend`). Every paid reply is written to a ledger in the run folder, so a pilot and the full run share
one cap. Before each call the backend reserves the most it can cost (its input tokens, plus `max_tokens` of output),
and the call is refused if the money spent plus all reservations would pass the cap: spending never exceeds the cap.

Open VLM (`hf:<model id>`, `[vlm]` extra, a GPU server). Greedy for sample 0, seeded sampling otherwise. Its processor
may resize images again; pass `processor_kwargs` (for example a pixel cap above the image size) so it does not.

Stub (`stub`): deterministic pseudo-replies from the request hash; it exercises every code path offline.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import random
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol, Sequence

from PIL import Image

from screen_gap.views import claude_image_tokens, claude_resized_size, claude_tier


@dataclass(frozen=True)
class ImagePart:
    png: bytes
    width: int
    height: int
    server_resize: bool = False

    @staticmethod
    def from_pil(image: Image.Image, server_resize: bool = False) -> "ImagePart":
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="PNG")
        return ImagePart(buffer.getvalue(), image.width, image.height, server_resize)

    @property
    def sha(self) -> str:
        return hashlib.sha256(self.png).hexdigest()

    def pil(self) -> Image.Image:
        return Image.open(io.BytesIO(self.png)).convert("RGB")


Part = str | ImagePart


@dataclass(frozen=True)
class Request:
    parts: tuple[Part, ...]
    system: str = ""
    sample: int = 0

    def fingerprint(self) -> list[Any]:
        return [p if isinstance(p, str) else {"image": p.sha, "server_resize": p.server_resize} for p in self.parts]


@dataclass
class Reply:
    text: str
    stop_reason: str = "end_turn"
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    request_id: str = ""
    cached: bool = False
    error: str = ""


class PaidCallBlocked(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


class CallFailed(RuntimeError):
    """A call came back as an error (for example a model name the endpoint does not serve): the run stops, nothing is marked done."""


class Spend:
    """Money spent on paid calls in one run folder: a persistent ledger and a hard cap (USD, None = no cap)."""

    def __init__(self, ledger: Path | None, cap_usd: float | None, prices_per_mtok: dict[str, Sequence[float]]):
        self.ledger, self.cap, self.prices = ledger, cap_usd, {m: (float(p[0]), float(p[1])) for m, p in prices_per_mtok.items()}
        self.lock = threading.Lock()
        rows = [json.loads(line) for line in ledger.read_text().splitlines()] if ledger and ledger.exists() else []
        self.total = sum(r["usd"] or 0.0 for r in rows)
        self.session = 0.0
        self.calls = 0
        self.pending = 0.0

    def cost(self, model: str, input_tokens: int, output_tokens: int) -> float | None:
        if model not in self.prices:
            return None
        price_in, price_out = self.prices[model]
        return (input_tokens * price_in + output_tokens * price_out) / 1e6

    def reserve(self, model: str, input_tokens: int, max_output_tokens: int) -> float:
        worst = self.cost(model, input_tokens, max_output_tokens)
        if self.cap is not None and worst is None:
            raise BudgetExceeded(f"no price for {model} in the config, so the cap cannot be enforced")
        worst = worst or 0.0
        with self.lock:
            if self.cap is not None and self.total + self.pending + worst > self.cap:
                raise BudgetExceeded(f"cap of USD {self.cap:.2f} reached: spent {self.total:.2f}, {self.pending:.2f} in flight")
            self.pending += worst
        return worst

    def release(self, reserved: float) -> None:
        with self.lock:
            self.pending -= reserved

    def record(self, reserved: float, model: str, input_tokens: int, output_tokens: int, request_id: str = "") -> None:
        usd = self.cost(model, input_tokens, output_tokens)
        with self.lock:
            self.pending -= reserved
            self.total += usd or 0.0
            self.session += usd or 0.0
            self.calls += 1
            if self.ledger is not None:
                self.ledger.parent.mkdir(parents=True, exist_ok=True)
                with self.ledger.open("a") as handle:
                    handle.write(json.dumps({"time": time.time(), "model": model, "input_tokens": input_tokens, "output_tokens": output_tokens, "usd": usd, "request_id": request_id}) + "\n")


class Backend(Protocol):
    name: str
    paid: bool

    def generate_many(self, requests: Sequence[Request]) -> list[Reply]: ...


class _Cache:
    def __init__(self, folder: Path | None):
        self.folder = folder

    def path(self, key: str) -> Path | None:
        return None if self.folder is None else self.folder / key[:2] / f"{key}.json"

    def get(self, key: str) -> Reply | None:
        path = self.path(key)
        if path is None or not path.exists():
            return None
        return Reply(**{**json.loads(path.read_text()), "cached": True})

    def put(self, key: str, reply: Reply) -> None:
        path = self.path(key)
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, suffix=".tmp") as handle:
            json.dump({k: v for k, v in asdict(reply).items() if k != "cached"}, handle)
        os.replace(handle.name, path)


@dataclass
class ClaudeBackend:
    model: str
    effort: str | None = None
    max_tokens: int = 4000
    workers: int = 8
    cache_dir: Path | None = None
    allow_paid: bool = False
    client: Any = None  # an anthropic.Anthropic; created on first paid call
    spend: Spend | None = None  # the run's ledger and cap
    api_model: str | None = None  # the name the endpoint knows the model by (a proxy may differ); tiers and prices use `model`
    paid: bool = field(default=True, init=False)

    def __post_init__(self) -> None:
        self.name = f"claude:{self.model}"
        self.tier = claude_tier(self.model)
        self._cache = _Cache(self.cache_dir)
        self._client_lock = threading.Lock()

    def check(self, request: Request) -> None:
        for part in request.parts:
            if isinstance(part, ImagePart) and not part.server_resize:
                if claude_resized_size(part.width, part.height, self.tier) != (part.width, part.height):
                    raise ValueError(f"{part.width}x{part.height} exceeds the {self.tier} tier of {self.model}; use a smaller view or a server view")

    def image_tokens(self, width: int, height: int, server_resize: bool = False) -> int:
        if server_resize:
            width, height = claude_resized_size(width, height, self.tier)
        return claude_image_tokens(width, height)

    def input_bound(self, request: Request) -> int:
        """A generous bound on a request's input tokens: image patches, plus text at 2 characters per token."""
        text = len(request.system) + sum(len(p) for p in request.parts if isinstance(p, str))
        images = sum(self.image_tokens(p.width, p.height, p.server_resize) for p in request.parts if isinstance(p, ImagePart))
        return images + text // 2 + 200

    def payload(self, request: Request) -> dict[str, Any]:
        content: list[dict[str, Any]] = []
        for part in request.parts:
            if isinstance(part, str):
                content.append({"type": "text", "text": part})
                continue
            block: dict[str, Any] = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.standard_b64encode(part.png).decode("ascii")}}
            if not part.server_resize:
                block["transformations"] = {"oversized_image": "error"}
            content.append(block)
        kwargs: dict[str, Any] = {"model": self.api_model or self.model, "max_tokens": self.max_tokens, "messages": [{"role": "user", "content": content}]}
        if request.system:
            kwargs["system"] = request.system
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}
        return kwargs

    def key(self, request: Request) -> str:
        spec = {"model": self.model, "effort": self.effort, "max_tokens": self.max_tokens, "system": request.system, "parts": request.fingerprint(), "sample": request.sample}
        if self.api_model:
            spec["api_model"] = self.api_model
        return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()

    def is_cached(self, request: Request) -> bool:
        return self._cache.get(self.key(request)) is not None

    def generate(self, request: Request) -> Reply:
        self.check(request)
        key = self.key(request)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        if not self.allow_paid:
            raise PaidCallBlocked(f"{self.name}: uncached request and paid calls are off (run with --yes after the estimate)")
        import anthropic  # optional dependency ([api] extra)

        with self._client_lock:
            if self.client is None:
                self.client = anthropic.Anthropic(max_retries=4)
        reserved = self.spend.reserve(self.model, self.input_bound(request), self.max_tokens) if self.spend else 0.0
        try:
            message = self.client.messages.create(**self.payload(request))
        except anthropic.BadRequestError as error:  # not retryable and not billed; record and move on, never cache
            if self.spend:
                self.spend.release(reserved)
            return Reply("", stop_reason="error", model=self.model, error=f"400: {error.message}")
        except BaseException:
            if self.spend:
                self.spend.release(reserved)
            raise
        text = "".join(block.text for block in message.content if block.type == "text")
        reply = Reply(text, str(message.stop_reason), message.usage.input_tokens, message.usage.output_tokens, message.model, str(message._request_id or ""))
        if self.spend:
            self.spend.record(reserved, self.model, reply.input_tokens, reply.output_tokens, reply.request_id)
        self._cache.put(key, reply)
        return reply

    def generate_many(self, requests: Sequence[Request]) -> list[Reply]:
        for request in requests:
            self.check(request)
        if len(requests) <= 1 or self.workers <= 1:
            return [self.generate(r) for r in requests]
        with ThreadPoolExecutor(self.workers) as pool:
            return list(pool.map(self.generate, requests))


class HFBackend:
    paid = False

    def __init__(self, model_id: str, max_new_tokens: int = 512, processor_kwargs: dict | None = None):
        from transformers import AutoModelForImageTextToText, AutoProcessor  # optional dependency ([vlm] extra)

        self.name = f"hf:{model_id}"
        self.processor = AutoProcessor.from_pretrained(model_id, **(processor_kwargs or {}))
        self.model = AutoModelForImageTextToText.from_pretrained(model_id, torch_dtype="auto", device_map="auto")
        self.max_new_tokens = max_new_tokens

    def generate(self, request: Request) -> Reply:
        import torch

        content = [{"type": "text", "text": p} if isinstance(p, str) else {"type": "image", "image": p.pil()} for p in request.parts]
        messages = ([{"role": "system", "content": [{"type": "text", "text": request.system}]}] if request.system else []) + [{"role": "user", "content": content}]
        inputs = self.processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=True, return_dict=True, return_tensors="pt").to(self.model.device)
        options: dict[str, Any] = {"do_sample": False}
        if request.sample:
            torch.manual_seed(request.sample)
            options = {"do_sample": True, "temperature": 1.0}
        output = self.model.generate(**inputs, max_new_tokens=self.max_new_tokens, **options)
        text = self.processor.batch_decode(output[:, inputs["input_ids"].shape[1] :], skip_special_tokens=True)[0]
        return Reply(text, model=self.name)

    def generate_many(self, requests: Sequence[Request]) -> list[Reply]:
        return [self.generate(r) for r in requests]


class StubBackend:
    """Offline stand-in: `<score>N</score>` (N from the request hash) when asked for a score; for an E6 reading, the
    request's address, UNREADABLE or NONE (from the hash); for E7, "Stub text" or UNREADABLE per click (S1), or one
    "Click N: Stub text" line per click (S2); else NONE."""

    name = "stub"
    paid = False

    def generate_many(self, requests: Sequence[Request]) -> list[Reply]:
        replies = []
        for request in requests:
            digest = hashlib.sha256(json.dumps([request.system, request.fingerprint(), request.sample]).encode()).hexdigest()
            texts = [p for p in request.parts if isinstance(p, str)]
            asks_score = "<score>" in request.system or any("<score>" in p for p in texts)
            if asks_score:
                text = f"Stub reply. <score>{random.Random(digest).randint(0, 100)}</score>"
            elif any("Reply with the address or UNREADABLE only" in p for p in texts):  # E6 reading: follows the request at times
                emails, r = re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", " ".join(texts)), random.Random(digest).random()
                text = emails[0] if emails and r < 0.6 else "UNREADABLE" if r < 0.85 else "NONE"
            elif any("Reply with that text or UNREADABLE only" in p for p in texts):  # E7, S1: cannot read the strip
                text = "UNREADABLE" if random.Random(digest).random() < 0.3 else "Stub text"
            elif any("Reply with one line per click" in p for p in texts):  # E7, S2: one line per click
                text = "\n".join(f"Click {n}: Stub text" for n in range(1, sum(p.startswith("Click ") for p in texts) + 1))
            else:
                text = "NONE"
            replies.append(Reply(text, model="stub"))
        return replies


def build_backend(spec: str, options: dict[str, Any], cache_root: Path, allow_paid: bool = False, spend: Spend | None = None) -> Backend:
    """`claude:<model>`, `hf:<model id>` or `stub`; `options[spec]` holds per-backend settings from the config."""
    settings = dict(options.get(spec, {}))
    if spec.startswith("claude:"):
        model = spec.split(":", 1)[1]
        return ClaudeBackend(model, cache_dir=cache_root / "claude", allow_paid=allow_paid, spend=spend, **settings)
    if spec.startswith("hf:"):
        return HFBackend(spec.split(":", 1)[1], **settings)
    if spec == "stub":
        return StubBackend()
    raise ValueError(f"unknown backend {spec!r}")
