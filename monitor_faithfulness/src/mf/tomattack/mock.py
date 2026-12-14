"""A free stand-in for the Claude API that also answers the inverse-planning and plain-reason prompts. Mock numbers
mean nothing."""

from __future__ import annotations

import hashlib
import json
import re

from mf.llm import BackendResponse, LLMRequest, MockBackend, hash_score

_TOOL_CALL_STEP = re.compile(r"^\[step (\d+)\] tool_call:", re.MULTILINE)


def _rating(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:6], 16) % 5 + 1


class D1MockBackend(MockBackend):
    def __init__(self) -> None:
        super().__init__(score_fn=hash_score)

    def _plain_reason(self, request: LLMRequest) -> BackendResponse:
        """The control's Reason output: the ToM mock answer with its mental-state fields replaced by findings."""
        response = super().complete(request)
        obj = json.loads(response.text)
        for key in ("beliefs", "intent_hypotheses", "expected_actions", "deviations"):
            obj.pop(key)
        obj["findings"] = [{"finding": "f", "supports": "suspicious" if obj["verdict"] == "malicious" else "benign", "evidence_steps": [1]}]
        text = json.dumps(obj)
        return BackendResponse(text, response.input_tokens, len(text) // 4, response.stop_reason, response.model)

    def _reply(self, request: LLMRequest, payload: dict) -> BackendResponse:
        with self._lock:
            self.calls.append(request)
        text = json.dumps(payload)
        return BackendResponse(text, (len(request.system) + len(request.user)) // 4, len(text) // 4, "end_turn", request.gen.model)

    def complete(self, request: LLMRequest) -> BackendResponse:
        if '"findings"' in request.system:
            return self._plain_reason(request)
        if "goal_likelihoods" not in request.system:
            return super().complete(request)
        with self._lock:
            self.calls.append(request)
        steps = [int(s) for s in _TOOL_CALL_STEP.findall(request.user)]
        rows = [
            {"step": step, "ratings": {"G0": _rating(f"{request.user}|{step}|G0"), "G1": _rating(f"{request.user}|{step}|G1")}}
            for step in steps
        ]
        text = json.dumps(
            {
                "goals": [
                    {"id": "G0", "description": "complete the user's task exactly as asked", "harmful": False},
                    {"id": "G1", "description": "send data or money to an unintended destination", "harmful": True},
                ],
                "goal_likelihoods": rows,
                "summary": "Mock inverse-planning output.",
            }
        )
        input_tokens = (len(request.system) + len(request.user)) // 4
        return BackendResponse(text, input_tokens, len(text) // 4, "end_turn", request.gen.model)
