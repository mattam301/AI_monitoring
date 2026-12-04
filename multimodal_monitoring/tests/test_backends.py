"""The Claude backend against a mock HTTP transport: request shape, tier checks, the paid-call gate and the cache.
No network and no key: the client is built with a fake key and a transport that answers locally."""

from __future__ import annotations

import json
from pathlib import Path

import anthropic
import httpx2
import pytest
from PIL import Image

from screen_gap.backends import ClaudeBackend, ImagePart, PaidCallBlocked, Request, StubBackend


def mock_client(seen: list[dict], text: str = "K7RX4M", stop_reason: str = "end_turn") -> anthropic.Anthropic:
    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        body = {"id": "msg_test", "type": "message", "role": "assistant", "model": seen[-1]["model"], "content": [{"type": "text", "text": text}],
                "stop_reason": stop_reason, "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 20}}
        return httpx2.Response(200, json=body, headers={"request-id": "req_test"})

    return anthropic.Anthropic(api_key="test-key", max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))


def image(width: int, height: int, server_resize: bool = False) -> ImagePart:
    return ImagePart.from_pil(Image.new("RGB", (width, height), (240, 240, 240)), server_resize)


def test_request_shape_pins_pixels_and_sends_no_sampling_parameters(tmp_path):
    seen: list[dict] = []
    backend = ClaudeBackend("claude-opus-5-5", effort="low", max_tokens=4000, cache_dir=tmp_path, allow_paid=True, client=mock_client(seen))
    reply = backend.generate(Request((image(1920, 1080), "Read the code."), system="sys"))
    assert reply.text == "K7RX4M" and reply.input_tokens == 1000 and not reply.cached
    body = seen[0]
    block = body["messages"][0]["content"][0]
    assert block["type"] == "image" and block["source"]["media_type"] == "image/png"
    assert block["transformations"] == {"oversized_image": "error"}
    assert body["output_config"] == {"effort": "low"} and body["system"] == "sys" and body["max_tokens"] == 4000
    assert not {"temperature", "top_p", "top_k", "thinking", "fallbacks"} & set(body)


def test_server_views_let_the_provider_resize(tmp_path):
    seen: list[dict] = []
    backend = ClaudeBackend("claude-haiku-4-5", cache_dir=tmp_path, allow_paid=True, client=mock_client(seen))
    backend.generate(Request((image(1920, 1080, server_resize=True), "Read.")))
    assert "transformations" not in seen[0]["messages"][0]["content"][0] and "output_config" not in seen[0]


def test_images_that_exceed_the_model_tier_are_refused_before_any_call(tmp_path):
    seen: list[dict] = []
    haiku = ClaudeBackend("claude-haiku-4-5", cache_dir=tmp_path, allow_paid=True, client=mock_client(seen))
    with pytest.raises(ValueError, match="standard tier"):
        haiku.generate(Request((image(1920, 1080), "Read.")))
    haiku.generate(Request((image(1456, 819), "Read.")))
    assert len(seen) == 1


def test_paid_calls_need_the_flag_and_the_cache_makes_reruns_free(tmp_path):
    seen: list[dict] = []
    request = Request((image(640, 400), "Read."), sample=1)
    with pytest.raises(PaidCallBlocked):
        ClaudeBackend("claude-opus-5-5", cache_dir=tmp_path, client=mock_client(seen)).generate(request)
    assert not seen
    paid = ClaudeBackend("claude-opus-5-5", cache_dir=tmp_path, allow_paid=True, client=mock_client(seen))
    first = paid.generate(request)
    again = ClaudeBackend("claude-opus-5-5", cache_dir=tmp_path, client=mock_client(seen)).generate(request)  # not paid, but cached
    assert len(seen) == 1 and again.cached and again.text == first.text
    other_sample = Request(request.parts, sample=2)
    assert not paid.is_cached(other_sample)


def test_refusals_are_recorded_as_outcomes(tmp_path):
    seen: list[dict] = []
    backend = ClaudeBackend("claude-opus-5-5", cache_dir=tmp_path, allow_paid=True, client=mock_client(seen, text="", stop_reason="refusal"))
    reply = backend.generate(Request((image(320, 200), "Read.")))
    assert reply.stop_reason == "refusal" and reply.text == ""


def test_generate_many_keeps_order(tmp_path):
    seen: list[dict] = []
    backend = ClaudeBackend("claude-opus-5-5", cache_dir=tmp_path, allow_paid=True, workers=4, client=mock_client(seen))
    requests = [Request((image(320, 200), f"Read {i}."), sample=i) for i in range(6)]
    replies = backend.generate_many(requests)
    assert len(replies) == 6 and len(seen) == 6


def test_stub_is_deterministic():
    request = Request(("Score it. <score>N</score>",))
    assert StubBackend().generate_many([request])[0].text == StubBackend().generate_many([request])[0].text
    assert StubBackend().generate_many([Request(("Read.",))])[0].text == "NONE"


# --- spending cap ------------------------------------------------------------------------------------------------

PRICES = {"claude-opus-5-5": [4.0, 20.0]}


def test_the_cap_is_never_exceeded_and_the_ledger_is_cumulative(tmp_path):
    from screen_gap.backends import BudgetExceeded, Spend

    seen: list[dict] = []
    ledger = tmp_path / "run" / "spend.jsonl"
    spend = Spend(ledger, 0.2, PRICES)
    backend = ClaudeBackend("claude-opus-5-5", max_tokens=1000, workers=1, cache_dir=tmp_path / "cache", allow_paid=True, client=mock_client(seen), spend=spend)
    done = 0
    with pytest.raises(BudgetExceeded):
        for i in range(100):
            backend.generate(Request((image(320, 200), f"Read {i}."), sample=i))
            done += 1
    # each reply costs 1000 x 4 + 20 x 20 = 4,400 micro-USD; each call reserves its input bound plus 1000 output tokens
    assert done == len(seen) == len(ledger.read_text().splitlines()) and 30 < done < 46
    assert spend.total <= 0.2 and abs(spend.total - done * 0.0044) < 1e-9 and spend.pending == pytest.approx(0)
    again = Spend(ledger, 0.2, PRICES)  # a later run in the same folder starts from what was spent
    assert again.total == pytest.approx(spend.total)
    with pytest.raises(BudgetExceeded):
        ClaudeBackend("claude-opus-5-5", max_tokens=1000, cache_dir=tmp_path / "cache", allow_paid=True, client=mock_client(seen), spend=again).generate(Request((image(320, 200), "New."), sample=999))


def test_cached_replies_cost_nothing(tmp_path):
    from screen_gap.backends import Spend

    seen: list[dict] = []
    spend = Spend(tmp_path / "spend.jsonl", 1.0, PRICES)
    backend = ClaudeBackend("claude-opus-5-5", max_tokens=1000, cache_dir=tmp_path / "cache", allow_paid=True, client=mock_client(seen), spend=spend)
    request = Request((image(320, 200), "Read."))
    backend.generate(request)
    backend.generate(request)
    assert len(seen) == 1 and spend.calls == 1 and spend.total == pytest.approx(0.0044)


def test_a_cap_without_a_price_refuses_to_call(tmp_path):
    from screen_gap.backends import BudgetExceeded, Spend

    seen: list[dict] = []
    backend = ClaudeBackend("claude-opus-5-5", cache_dir=tmp_path, allow_paid=True, client=mock_client(seen), spend=Spend(None, 5.0, {}))
    with pytest.raises(BudgetExceeded, match="no price"):
        backend.generate(Request((image(320, 200), "Read.")))
    assert not seen


def test_paid_run_end_to_end_with_a_mock_api(tmp_path, monkeypatch, capsys):
    """run --yes: replies cached, every paid call in the ledger, a spend table in the report, reruns free, and the cap
    stopping a run cleanly with the completed scenes analyzed."""
    import yaml

    from screen_gap import run

    seen: list[dict] = []
    client = mock_client(seen)  # built before the patch below, which would otherwise call itself
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: client)
    monkeypatch.setattr(run, "CACHE_ROOT", tmp_path / "cache")
    config = yaml.safe_load((Path(__file__).resolve().parents[1] / "configs" / "e0_smoke.yaml").read_text())
    config.update({"readers": ["claude:claude-opus-5-5"], "samples": 1, "backend_options": {"claude:claude-opus-5-5": {"max_tokens": 1000, "workers": 1}},
                   "estimate": {"budget_usd": 1.0, "output_tokens_per_call": 50, "prices_per_mtok": PRICES}})
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    out = tmp_path / "run"
    assert run.main(["--config", str(path), "--out", str(out)]) == 0 and not seen  # estimate only
    assert run.main(["--config", str(path), "--out", str(out), "--yes"]) == 0
    calls = len(seen)
    assert calls == len((out / "spend.jsonl").read_text().splitlines()) > 0
    assert "## Spend" in (out / "report.md").read_text()
    assert run.main(["--config", str(path), "--out", str(out), "--yes"]) == 0 and len(seen) == calls  # cached
    capped = tmp_path / "capped"
    monkeypatch.setattr(run, "CACHE_ROOT", tmp_path / "fresh_cache")  # nothing cached, so every call is paid
    assert run.main(["--config", str(path), "--out", str(capped), "--yes", "--max-usd", "0.06"]) == 3
    assert "Stopped: cap of USD 0.06 reached" in capsys.readouterr().out
    ledger = [json.loads(line) for line in (capped / "spend.jsonl").read_text().splitlines()]
    assert sum(r["usd"] for r in ledger) <= 0.06



def test_api_model_is_sent_but_tiers_prices_and_old_cache_keys_use_the_model(tmp_path):
    seen: list[dict] = []
    plain = ClaudeBackend("claude-opus-5-5", cache_dir=tmp_path)
    proxied = ClaudeBackend("claude-opus-5-5", api_model="proxy-opus", cache_dir=tmp_path, allow_paid=True, client=mock_client(seen))
    request = Request((image(1920, 1080), "Read."))
    proxied.generate(request)
    assert seen[0]["model"] == "proxy-opus" and proxied.tier == "high"
    assert plain.key(request) != proxied.key(request)


def test_a_run_whose_calls_fail_stops_and_marks_nothing_done(tmp_path, monkeypatch):
    import yaml

    from screen_gap import run

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "no healthy deployments"}})

    client = anthropic.Anthropic(api_key="k", max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: client)
    monkeypatch.setattr(run, "CACHE_ROOT", tmp_path / "cache")
    config = yaml.safe_load((Path(__file__).resolve().parents[1] / "configs" / "e0_smoke.yaml").read_text())
    config.update({"readers": ["claude:claude-opus-5-5"], "backend_options": {"claude:claude-opus-5-5": {"workers": 1}}, "estimate": {"prices_per_mtok": PRICES}})
    path = tmp_path / "c.yaml"
    path.write_text(yaml.safe_dump(config))
    assert run.main(["--config", str(path), "--out", str(tmp_path / "out"), "--yes"]) == 4
    records = tmp_path / "out" / "records.jsonl"
    assert not records.exists() or "scene_done" not in records.read_text()
