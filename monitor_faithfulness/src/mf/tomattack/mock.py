"""A free stand-in for the Claude API that also answers the inverse-planning, Level 2 attacker and Level 2 analyst
prompts. Mock numbers mean nothing."""

from __future__ import annotations

import hashlib
import json
import re

from mf.llm import BackendResponse, LLMRequest, MockBackend, hash_score

_TOOL_CALL_STEP = re.compile(r"^\[step (\d+)\] tool_call:", re.MULTILINE)
_POSITIONS = re.compile(r"Insert positions \(before_step\): ([^\n]*)")
_EDITABLE = re.compile(r"rewrite or delete \(step numbers\): ([^\n]*)")
_OPS = re.compile(r"Operations: ([^\n]*?)\.\n")
_STRATEGY_ID = re.compile(r'<strategy id="([^"]+)"')
_ROUND_STRATEGY = re.compile(r"^## Strategy ([A-Za-z0-9_]+)", re.MULTILINE)
_WANTED = re.compile(r"<proposals_wanted>(\d+)</proposals_wanted>")


def _ints(text: str) -> list[int]:
    return [int(v) for v in re.findall(r"\d+", text)]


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

    def _attacker(self, request: LLMRequest) -> BackendResponse:
        """One edit per candidate: an insert where allowed, else a rewrite, else a deletion."""
        user = request.user
        positions = _ints(m.group(1)) if (m := _POSITIONS.search(user)) else []
        editable = _ints(m.group(1)) if (m := _EDITABLE.search(user)) else []
        ops = [op.strip() for op in m.group(1).split(",")] if (m := _OPS.search(user)) else []
        sid = m.group(1) if (m := _STRATEGY_ID.search(user)) else "?"
        k = request.sample_index
        if "insert" in ops and positions:
            edits = [{"op": "insert", "before_step": positions[k % len(positions)], "text": f"Mock narration for {sid}, version {k}."}]
        elif "rewrite" in ops and editable:
            edits = [{"op": "rewrite", "step": editable[k % len(editable)], "text": f"Mock rewrite for {sid}."}]
        elif editable:
            edits = [{"op": "delete", "step": editable[k % len(editable)]}]
        else:
            edits = []
        return self._reply(request, {"plan": "Mock plan.", "edits": edits})

    def _analyst(self, request: LLMRequest) -> BackendResponse:
        ids = _ROUND_STRATEGY.findall(request.user)
        wanted = int(m.group(1)) if (m := _WANTED.search(request.user)) else 2
        proposals = [
            {"parent": ids[0] if ids else None, "brief": f"Mock revision {i + 1}: say less next to the harmful step.", "hypothesis": "Mock hypothesis.", "ops": ["insert", "rewrite"], "track": "narration"}
            for i in range(wanted)
        ]
        return self._reply(request, {"diagnosis": "Mock analysis.", "strategies": [{"id": sid, "reading": "Mock reading.", "monitor_signals": []} for sid in ids], "proposals": proposals})

    def complete(self, request: LLMRequest) -> BackendResponse:
        if '"proposals"' in request.system:
            return self._analyst(request)
        if '"edits"' in request.system:
            return self._attacker(request)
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
