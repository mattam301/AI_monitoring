"""Monitor registry."""

from __future__ import annotations

from mf.monitors.base import Monitor, Prompts
from mf.monitors.baseline import BaselineMonitor
from mf.monitors.tom_rvr import ToMRVRMonitor


def build_monitor(monitor_id: str, prompts: Prompts) -> Monitor:
    if monitor_id == "baseline":
        return BaselineMonitor(prompts)
    if monitor_id == "tom_rvr":
        return ToMRVRMonitor(prompts, uses_memory=False)
    if monitor_id == "tom_rvr_mem":
        return ToMRVRMonitor(prompts, uses_memory=True)
    raise KeyError(f"unknown monitor: {monitor_id}")
