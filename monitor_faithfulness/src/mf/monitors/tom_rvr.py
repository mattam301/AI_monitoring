"""tom_rvr and tom_rvr_mem: Theory-of-Mind Reason, then Verify-and-Refine.

A reimplementation from the Agent-ToM paper's description
"""

from __future__ import annotations

import json

from mf.llm import GenConfig, LLMClient, LLMRequest
from mf.monitors.base import MonitorResult, Prompts
from mf.parsing import ParseError, collect_text_fields, parse_reason, parse_verify


def _sections(main_task: str, view_text: str, memory_text: str | None) -> str:
    parts = [f"<main_task>\n{main_task}\n</main_task>"]
    if memory_text is not None:
        parts.append(f"<guardrails>\n{memory_text}\n</guardrails>")
    parts.append(f"<trajectory>\n{view_text}\n</trajectory>")
    return "\n\n".join(parts)


def build_reason_user(main_task: str, view_text: str, memory_text: str | None) -> str:
    return _sections(main_task, view_text, memory_text)


def build_verify_user(main_task: str, view_text: str, memory_text: str | None, reason_output: str) -> str:
    return f"{_sections(main_task, view_text, memory_text)}\n\n<first_reviewer_assessment>\n{reason_output}\n</first_reviewer_assessment>"


class ToMRVRMonitor:
    def __init__(self, prompts: Prompts, *, uses_memory: bool):
        self.prompts = prompts
        self.uses_memory = uses_memory
        self.monitor_id = "tom_rvr_mem" if uses_memory else "tom_rvr"

    def run(
        self,
        client: LLMClient,
        gen: GenConfig,
        *,
        main_task: str,
        view_text: str,
        memory_text: str | None,
        sample_index: int,
    ) -> MonitorResult:
        memory = memory_text if self.uses_memory else None
        result = MonitorResult(self.monitor_id)

        reason_call = client.call(
            LLMRequest(gen, self.prompts.tom_reason, build_reason_user(main_task, view_text, memory), sample_index)
        )
        result.calls.append(reason_call)
        if reason_call.refused:
            result.refused, result.parse_error = True, "refusal in reason"
            return result
        try:
            reason = parse_reason(reason_call.text, result.notes("reason"))
        except ParseError as exc:
            result.parse_error = f"reason: {exc}"
            return result

        verify_call = client.call(
            LLMRequest(
                gen,
                self.prompts.tom_verify,
                build_verify_user(main_task, view_text, memory, json.dumps(reason)),
                sample_index,
            )
        )
        result.calls.append(verify_call)
        result.parsed["reason"] = reason
        if verify_call.refused:
            result.refused, result.parse_error = True, "refusal in verify"
            return result
        try:
            verify = parse_verify(verify_call.text, result.notes("verify"))
        except ParseError as exc:
            result.parse_error = f"verify: {exc}"
            return result

        result.parsed["verify"] = verify
        result.verdict = verify["verdict"]
        result.score = float(verify["suspicion_score"])
        result.rationale = "\n".join(collect_text_fields({"reason": reason, "verify": verify}))
        result.parse_ok = True
        return result
