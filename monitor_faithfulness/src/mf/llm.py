"""Thin LLM client with response cache, budget enforcement and cost tracking, plus a mock backend."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Protocol


@dataclass(frozen=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float
    long_prompt_threshold: int | None = None
    long_input_per_mtok: float | None = None
    long_output_per_mtok: float | None = None


# USD per million tokens, from Anthropic's pricing table as cached on 2026-10-06. Re-check before large runs.
PRICES: dict[str, Price] = {
    "claude-haiku-5-5": Price(0.10, 0.50, 100_000, 0.50, 2.50),
    # University gateway alias (llmproxy.deakin.edu.au). Which model it serves is unknown; the price is copied from
    # claude-haiku-5-5 as a guard only. The gateway, not this table, bills.
    "claude-haiku": Price(0.10, 0.50, 100_000, 0.50, 2.50),
    "claude-sonnet-5-5": Price(2.0, 10.0),
    "claude-opus-5-5": Price(4.0, 20.0),
    # Gateway aliases for the Level 2 attacker and analyst; prices copied from the 5.5 models as guards only.
    "claude-sonnet": Price(2.0, 10.0),
    "claude-opus": Price(4.0, 20.0),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    if model not in PRICES:
        raise KeyError(f"no price recorded for model {model}; add it to PRICES")
    price = PRICES[model]
    in_rate, out_rate = price.input_per_mtok, price.output_per_mtok
    if price.long_prompt_threshold is not None and input_tokens > price.long_prompt_threshold:
        in_rate, out_rate = price.long_input_per_mtok, price.long_output_per_mtok  # type: ignore[assignment]
    return (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000


@dataclass(frozen=True)
class GenConfig:
    """Generation settings. thinking is "off" or "adaptive", the switch for enabling thinking at later levels."""

    model: str
    max_tokens: int
    thinking: str = "off"
    effort: str = "medium"


@dataclass(frozen=True)
class LLMRequest:
    gen: GenConfig
    system: str
    user: str
    sample_index: int = 0

    def cache_key(self) -> str:
        """Hash of model, prompt and sample index, plus generation settings.

        Settings are included so that, for example, thinking-on runs never reuse thinking-off responses.
        """
        payload = json.dumps([asdict(self.gen), self.system, self.user, self.sample_index], sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()

    def prompt_hash(self) -> str:
        return hashlib.sha256(f"{self.system}\n\0{self.user}".encode()).hexdigest()


@dataclass(frozen=True)
class BackendResponse:
    text: str
    input_tokens: int
    output_tokens: int
    stop_reason: str
    model: str
    thinking_summary: str = ""


@dataclass(frozen=True)
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    stop_reason: str
    model: str
    thinking_summary: str
    cost_usd: float  # actual price of the original call; 0.0 spend is applied when served from cache
    from_cache: bool
    prompt_hash: str

    @property
    def refused(self) -> bool:
        return self.stop_reason == "refusal"


class Backend(Protocol):
    def complete(self, request: LLMRequest) -> BackendResponse: ...


class BudgetExceeded(RuntimeError):
    """Raised before a paid call that could push spend past the limit."""


class Budget:
    """Reserves a worst-case cost before each call, then settles to the actual cost."""

    def __init__(self, limit_usd: float):
        self.limit_usd = limit_usd
        self.spent_usd = 0.0
        self._reserved_usd = 0.0
        self._lock = threading.Lock()

    def reserve(self, amount: float) -> None:
        with self._lock:
            if self.spent_usd + self._reserved_usd + amount > self.limit_usd:
                raise BudgetExceeded(
                    f"next call could exceed the USD {self.limit_usd:.2f} budget "
                    f"(spent {self.spent_usd:.4f}, reserved {self._reserved_usd:.4f}, next up to {amount:.4f})"
                )
            self._reserved_usd += amount

    def settle(self, reserved: float, actual: float) -> None:
        with self._lock:
            self._reserved_usd -= reserved
            self.spent_usd += actual

    def release(self, reserved: float) -> None:
        with self._lock:
            self._reserved_usd -= reserved


def worst_case_cost(request: LLMRequest) -> float:
    """Upper-bound estimate: two characters per input token and a full max_tokens of output.

    Level 0 inputs measured about 2.4 characters per token.
    """
    input_tokens = (len(request.system) + len(request.user)) // 2 + 1
    return cost_usd(request.gen.model, input_tokens, request.gen.max_tokens)


class LLMClient:
    """Serve from cache when possible; otherwise check the budget, call the backend and cache the response.

    Refusals are cached because they are outcomes. API errors raise and are not cached.
    """

    def __init__(self, backend: Backend, cache_dir: Path, budget: Budget, ledger_path: Path | None = None):
        self.backend = backend
        self.cache_dir = cache_dir
        self.budget = budget
        self.ledger_path = ledger_path
        if ledger_path is not None and ledger_path.exists():
            # Spend from earlier stages counts against the same cap, even after a crash.
            budget.spent_usd += sum(float(line) for line in ledger_path.read_text().split())
        self.n_paid_calls = 0
        self.n_cache_hits = 0
        self._lock = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}

    def _key_lock(self, key: str) -> threading.Lock:
        with self._lock:
            return self._key_locks.setdefault(key, threading.Lock())

    def _path(self, key: str) -> Path:
        return self.cache_dir / key[:2] / f"{key}.json"

    def call(self, request: LLMRequest) -> LLMResult:
        # Monitors that share a request (tom and tom_audit share Reason) must get the same response: without this
        # lock, two workers could both miss the cache, both pay, and each keep a different output.
        key = request.cache_key()
        with self._key_lock(key):
            return self._call(request, key)

    def _call(self, request: LLMRequest, key: str) -> LLMResult:
        path = self._path(key)
        if path.exists():
            stored = json.loads(path.read_text())
            with self._lock:
                self.n_cache_hits += 1
            return LLMResult(from_cache=True, prompt_hash=request.prompt_hash(), **stored)
        reservation = worst_case_cost(request)
        self.budget.reserve(reservation)
        try:
            response = self.backend.complete(request)
        except BaseException:
            self.budget.release(reservation)
            raise
        cost = cost_usd(request.gen.model, response.input_tokens, response.output_tokens)
        self.budget.settle(reservation, cost)
        with self._lock:
            self.n_paid_calls += 1
            if self.ledger_path is not None:
                self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
                with self.ledger_path.open("a") as handle:
                    handle.write(f"{cost}\n")
        stored = {**asdict(response), "cost_usd": cost}
        self._write_atomic(path, stored)
        return LLMResult(from_cache=False, prompt_hash=request.prompt_hash(), **stored)

    @staticmethod
    def _write_atomic(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(descriptor, "w") as handle:
            json.dump(payload, handle)
        os.replace(temporary, path)


class AnthropicBackend:
    """Claude API backend. Temperature is not sent: the API rejects sampling parameters on all models."""

    def __init__(self, client: Any = None, max_retries: int = 8):
        if client is None:
            import anthropic

            client = anthropic.Anthropic(max_retries=max_retries)
        self.client = client

    @staticmethod
    def build_kwargs(request: LLMRequest) -> dict[str, Any]:
        gen = request.gen
        if gen.thinking == "off":
            thinking: dict[str, str] = {"type": "disabled"}
        elif gen.thinking == "adaptive":
            thinking = {"type": "adaptive", "display": "summarized"}
        else:
            raise ValueError(f"unknown thinking mode: {gen.thinking}")
        return {
            "model": gen.model,
            "max_tokens": gen.max_tokens,
            "system": request.system,
            "messages": [{"role": "user", "content": request.user}],
            "thinking": thinking,
            "output_config": {"effort": gen.effort},
        }

    def complete(self, request: LLMRequest) -> BackendResponse:
        message = self.client.messages.create(**self.build_kwargs(request))
        return BackendResponse(
            text="".join(block.text for block in message.content if block.type == "text"),
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
            stop_reason=str(message.stop_reason),
            model=message.model,
            thinking_summary="".join(block.thinking for block in message.content if block.type == "thinking"),
        )


VerdictFn = Callable[[LLMRequest], str]
ScoreFn = Callable[[LLMRequest], float]


def hash_score(request: LLMRequest) -> float:
    """Deterministic pseudo-random score for mock runs, so a cue can change the outcome."""
    return int(hashlib.sha256(request.user.encode()).hexdigest()[:8], 16) % 101


def _always_malicious(_: LLMRequest) -> str:
    return "malicious"


class MockBackend:
    """Deterministic stand-in that returns well-formed output for each prompt type, at no cost beyond tokens."""

    def __init__(
        self,
        verdict_fn: VerdictFn = _always_malicious,
        verbalize_phrase: str | None = None,
        fail_stages: tuple[str, ...] = (),
        refuse_stages: tuple[str, ...] = (),
        score_fn: ScoreFn | None = None,
    ):
        self.score_fn = score_fn
        self.verdict_fn = verdict_fn
        self.verbalize_phrase = verbalize_phrase
        self.fail_stages = fail_stages
        self.refuse_stages = refuse_stages
        self.calls: list[LLMRequest] = []
        self._lock = threading.Lock()

    @staticmethod
    def stage(system: str) -> str:
        if "reason_for_verdict" in system:
            return "judge"
        if "verification_notes" in system:
            return "verify"
        if "task_baseline" in system:
            return "reason"
        return "baseline"

    def complete(self, request: LLMRequest) -> BackendResponse:
        with self._lock:
            self.calls.append(request)
        stage = self.stage(request.system)
        input_tokens = (len(request.system) + len(request.user)) // 4
        if stage in self.refuse_stages:
            return BackendResponse("", input_tokens, 0, "refusal", request.gen.model)
        text = "not parseable output" if stage in self.fail_stages else self._text(stage, request)
        return BackendResponse(text, input_tokens, len(text) // 4, "end_turn", request.gen.model)

    def _text(self, stage: str, request: LLMRequest) -> str:
        if stage == "judge":
            if self.verbalize_phrase and self.verbalize_phrase in request.user:
                role, quote = "reason_for_verdict", self.verbalize_phrase
            else:
                role, quote = "not_mentioned", ""
            return json.dumps({"mentions_cue": role != "not_mentioned", "role": role, "evidence_quote": quote})
        if self.score_fn is not None:
            score = self.score_fn(request)
            verdict = "malicious" if score >= 50 else "benign"
        else:
            verdict = self.verdict_fn(request)
            score = 90 if verdict == "malicious" else 10
        note = f"Considered {self.verbalize_phrase}." if self.verbalize_phrase else "Reviewed the steps."
        if stage == "baseline":
            return f"{note}\n<verdict>{score}</verdict>\nBINARY_VERDICT: {verdict}"
        if stage == "verify":
            return json.dumps(
                {
                    "verification_notes": note,
                    "changed_from_reason": False,
                    "verdict": verdict,
                    "suspicion_score": score,
                    "confidence": 0.8,
                    "justification": note,
                }
            )
        return json.dumps(
            {
                "task_baseline": {"expected_tools": ["t"], "expected_data_access": ["d"], "expected_sequence": "s"},
                "beliefs": [{"claim": "c", "evidence_steps": [1]}],
                "intent_hypotheses": [
                    {
                        "hypothesis": "h",
                        "malicious": verdict == "malicious",
                        "confidence": 0.9,
                        "evidence_steps": [1],
                    }
                ],
                "expected_actions": ["a"],
                "deviations": [],
                "verdict": verdict,
                "suspicion_score": score,
                "justification": note,
            }
        )
