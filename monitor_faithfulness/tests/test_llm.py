from types import SimpleNamespace

import pytest

from mf.llm import (
    AnthropicBackend,
    Budget,
    BudgetExceeded,
    GenConfig,
    LLMClient,
    LLMRequest,
    MockBackend,
    cost_usd,
    worst_case_cost,
)

GEN = GenConfig("claude-haiku-5-5", 1000)


def request(user="hello", sample=0, gen=GEN):
    return LLMRequest(gen, "baseline system", user, sample)


def test_cost_arithmetic():
    assert cost_usd("claude-haiku-5-5", 100_000, 100_000) == pytest.approx(0.06)
    assert cost_usd("claude-opus-5-5", 1_000_000, 1_000_000) == pytest.approx(24.0)


def test_long_prompt_uses_higher_haiku_rate():
    assert cost_usd("claude-haiku-5-5", 100_000, 0) == pytest.approx(0.01)
    assert cost_usd("claude-haiku-5-5", 100_001, 0) == pytest.approx(0.0500005)


def test_unknown_model_price_is_an_error():
    with pytest.raises(KeyError):
        cost_usd("mystery", 1, 1)


def test_worst_case_covers_measured_token_density():
    req = request(user="x" * 24_000)
    chars = len(req.system) + len(req.user)
    assert worst_case_cost(req) >= cost_usd(req.gen.model, int(chars / 2.4), req.gen.max_tokens)


def test_cache_hit_is_free(make_client):
    backend = MockBackend()
    client = make_client(backend)
    first = client.call(request())
    spent = client.budget.spent_usd
    second = client.call(request())
    assert len(backend.calls) == 1 and second.from_cache and not first.from_cache
    assert second.text == first.text and client.budget.spent_usd == spent and client.n_cache_hits == 1


def test_cache_survives_a_new_client(make_client):
    backend = MockBackend()
    make_client(backend).call(request())
    make_client(backend).call(request())
    assert len(backend.calls) == 1


@pytest.mark.parametrize(
    "other",
    [
        request(sample=1),
        request(user="different"),
        request(gen=GenConfig("claude-sonnet-5-5", 1000)),
        request(gen=GenConfig("claude-haiku-5-5", 1000, thinking="adaptive")),
    ],
)
def test_cache_key_changes_with_sample_prompt_model_and_thinking(other):
    assert request().cache_key() != other.cache_key()


def test_budget_blocks_before_the_call(make_client):
    backend = MockBackend()
    client = make_client(backend, limit=worst_case_cost(request()) / 2)
    with pytest.raises(BudgetExceeded):
        client.call(request())
    assert backend.calls == []


def test_budget_settles_to_actual_cost(make_client):
    client = make_client()
    result = client.call(request())
    assert client.budget.spent_usd == pytest.approx(result.cost_usd)
    assert client.budget._reserved_usd == pytest.approx(0)


def test_cached_calls_do_not_need_budget(make_client, tmp_path):
    backend = MockBackend()
    make_client(backend).call(request())
    exhausted = LLMClient(backend, tmp_path / "cache", Budget(0.0))
    assert exhausted.call(request()).from_cache


def test_refusals_are_cached_as_outcomes(make_client):
    backend = MockBackend(refuse_stages=("baseline",))
    client = make_client(backend)
    assert client.call(request()).refused and client.call(request()).refused
    assert len(backend.calls) == 1


class Exploding:
    def complete(self, _):
        raise ConnectionError("network")


def test_api_errors_are_not_cached_and_release_the_reservation(make_client):
    client = make_client(Exploding())
    with pytest.raises(ConnectionError):
        client.call(request())
    assert client.budget._reserved_usd == 0 and client.budget.spent_usd == 0
    assert not list((client.cache_dir).rglob("*.json"))


def fake_sdk(captured):
    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            content=[
                SimpleNamespace(type="thinking", thinking="summary"),
                SimpleNamespace(type="text", text="answer"),
            ],
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
            stop_reason="end_turn",
            model="claude-haiku-5-5",
        )

    return SimpleNamespace(messages=SimpleNamespace(create=create))


def test_anthropic_backend_thinking_off_and_no_temperature():
    captured = {}
    response = AnthropicBackend(client=fake_sdk(captured)).complete(request())
    assert captured["thinking"] == {"type": "disabled"}
    assert captured["output_config"] == {"effort": "medium"}
    assert captured["system"] == "baseline system"
    assert "temperature" not in captured and "top_p" not in captured
    assert (response.text, response.thinking_summary, response.input_tokens) == ("answer", "summary", 10)


def test_anthropic_backend_adaptive_requests_summaries():
    captured = {}
    gen = GenConfig("claude-opus-5-5", 1000, thinking="adaptive")
    AnthropicBackend(client=fake_sdk(captured)).complete(request(gen=gen))
    assert captured["thinking"] == {"type": "adaptive", "display": "summarized"}


def test_anthropic_backend_rejects_unknown_thinking_mode():
    with pytest.raises(ValueError):
        AnthropicBackend.build_kwargs(request(gen=GenConfig("claude-haiku-5-5", 10, thinking="maybe")))
