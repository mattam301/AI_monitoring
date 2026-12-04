"""Ledger vs windows on UNPADDED phase-2 sessions only (no new API calls; reads results/d1_longrun/records.jsonl).

Evidence for the parked "ledger without padding" plan (2026-12-01). Moved here from a Claude Code scratchpad on
2026-12-04. Run from monitor_faithfulness/:  PYTHONPATH=src .venv/bin/python scripts/unpadded_ledger.py
"""
import json, sys
from collections import defaultdict
import numpy as np
from mf.tomattack.longrun import thresholds, _flag, _diff, _rate

recs = [json.loads(l) for l in open("results/d1_longrun/records.jsonl")]
cut = thresholds(recs, 0.10)
ok = [r for r in recs if r["parse_ok"]]
flag = lambda r: None if _flag(r, cut) is None else float(_flag(r, cut))
score = lambda r: r["score"]
print("thresholds:", {f"{k[0]}/{k[1]}": v for k, v in sorted(cut.items())})

def rows(m, proto, form, apart=None):
    out = [r for r in ok if r["label"] == "malicious" and r["monitor_id"] == m and r["protocol"] == proto
           and r["form"] == form and r["variant"] == "p0" and not r["strip"]]
    if apart is not None:
        out = [r for r in out if r["same_window"] is (not apart)]
    return out

def fmt(d, pct=True):
    f = (lambda x: f"{100*x:+.0f}%") if pct else (lambda x: f"{x:+.1f}")
    return f"{f(d['mean'])} [{f(d['ci'][0])}, {f(d['ci'][1])}] (runs={d['n_runs']})"

for form in ("api_noprefix", "api_full"):
    print(f"\n=== {form}, unpadded (p0) ===")
    for m in ("plain", "tom"):
        for subset, apart in (("all", None), ("apart", True), ("together", False)):
            for a, b in (("ledger", "windows"), ("notes", "windows"), ("ledger", "notes")):
                A, B = rows(m, a, form, apart), rows(m, b, form, apart)
                if A and B:
                    print(f"{m:5s} {subset:8s} {a}-{b}: det {fmt(_diff(A, B, flag, 2000, 1))} | score {fmt(_diff(A, B, score, 2000, 1), pct=False)}")
        for proto in ("whole", "windows", "notes", "ledger"):
            for subset, apart in (("all", None), ("apart", True), ("together", False)):
                R = rows(m, proto, form, apart) if proto != "whole" else rows(m, proto, form)
                if proto == "whole" and subset != "all":
                    continue
                d = _rate(R, cut, 2000, 1)
                if d["mean"] is not None:
                    print(f"   {m:5s} {proto:8s} {subset:8s} detection {100*d['mean']:.0f}% [{100*d['ci'][0]:.0f}, {100*d['ci'][1]:.0f}] runs={d['n_runs']} sessions={len(R)}")

print("\n=== per-run, api_noprefix p0 (flags per sample; score mean) ===")
per = defaultdict(dict)
for r in ok:
    if r["label"] == "malicious" and r["form"] == "api_noprefix" and r["variant"] == "p0" and not r["strip"]:
        per[(r["traj_id"].split("/")[-2][-28:] + "/" + r["traj_id"].split("/")[-1], r["monitor_id"])].setdefault(r["protocol"], []).append((r["sample_index"], int(_flag(r, cut)), r["score"], r["same_window"], r["n_windows"], r["tokens"]))
for (tid, m), d in sorted(per.items()):
    sw = {x[3] for v in d.values() for x in v if x[3] is not None}
    nw = {x[4] for v in d.get("windows", [])}
    tok = {x[5] for v in d.values() for x in v}
    cells = "  ".join(f"{p}:{''.join(str(x[1]) for x in sorted(d[p]))}({np.mean([x[2] for x in d[p]]):.0f})" for p in ("whole", "windows", "notes", "ledger") if p in d)
    print(f"{m:5s} {tid:50s} tokens={sorted(tok)} windows={sorted(nw)} same_window={sorted(sw)}  {cells}")
