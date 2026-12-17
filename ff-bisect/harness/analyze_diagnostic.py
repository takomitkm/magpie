#!/usr/bin/env python3
"""Analyze FF diagnostic-matrix artifacts (run 49960540172).

Reads the raw per-run JSON artifacts downloaded from the run and computes the
per-condition statistics required by the task spec (§13): n, median, mean,
stdev, IQR, min/max, P95/P99 plus the D1-D4 contrasts. Cold and warm are kept
SEPARATE. Uses the shared raf_metrics.py so firstRafDelay / maxInterFrameGap
semantics match the unit tests.

Usage:
  analyze_diagnostic.py <artifacts_dir> <out.json> [--cold-only]

Artifacts dir: tree of downloaded trackA-*/trackB-*/ff-contributors-bisect-final
artifacts (glob **/*.json), each with a top-level "results" list.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "harness"))
from raf_metrics import metrics_from_intervals  # noqa: E402

# The four diagnostic conditions of task §9.1 map to these (track, revision, route):
D_CONDITIONS = {
    "D1": ("trackA", "5c5d09b289", "default"),  # historical full static wall
    "D2": ("trackA", "7b4e8f5e6e6d", "default"),  # .cw-part wall
    "D3": ("trackA", "8d91dd01b98a", "default"),  # virtualized default
    "D4": ("trackA", "8d91dd01b98a", "all1"),  # virtualized ?all=1
}


def pct(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def describe(vals: list[float]) -> dict:
    vs = sorted(v for v in vals if v is not None and math.isfinite(v))
    if not vs:
        return {"n": 0}
    q1, q3 = pct(vs, 0.25), pct(vs, 0.75)
    return {
        "n": len(vs),
        "median": round(statistics.median(vs), 3),
        "mean": round(statistics.mean(vs), 3),
        "stdev": round(statistics.stdev(vs), 3) if len(vs) > 1 else None,
        "iqr": [round(q1, 3), round(q3, 3)] if q1 is not None and q3 is not None else None,
        "min": round(vs[0], 3),
        "max": round(vs[-1], 3),
        "p95": round(pct(vs, 0.95), 3),
        "p99": round(pct(vs, 0.99), 3),
        "raw": vs,
    }


def load_runs(artifacts_dir: str) -> list[dict]:
    runs = []
    for fp in sorted(glob.glob(os.path.join(artifacts_dir, "**", "*.json"), recursive=True)):
        try:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        name = d.get("name", "")
        if name.startswith("trackA"):
            track = "trackA"
        elif name.startswith("trackB"):
            track = "trackB"
        else:
            continue
        # name = trackA-<rev>-default | trackA-<rev>-all1 | trackB-<rev>
        parts = name.split("-")
        rev = parts[1] if len(parts) > 1 else "?"
        route = "default" if track == "trackA" and len(parts) < 3 else (
            parts[2] if track == "trackA" else "default"
        )
        for r in d.get("results", []):
            r["_track"] = track
            r["_rev"] = rev
            r["_route"] = route
            r["_source"] = os.path.basename(fp)
            runs.append(r)
    return runs


def metrics_for_run(r: dict) -> dict:
    # Probe fields: timeToFirstRaf, rafGaps (deltas ONLY in the new harness),
    # maxFrameStall. Use raf_metrics so single-callback never becomes a gap.
    first = r.get("timeToFirstRaf")
    gaps = r.get("rafGaps") or []
    m = metrics_from_intervals(first, gaps)
    probe_max = r.get("maxFrameStall")
    if probe_max is not None:
        m["maxFrameStallProbe"] = probe_max
    return m


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("artifacts_dir")
    ap.add_argument("out_json")
    ap.add_argument("--cold-only", action="store_true")
    args = ap.parse_args()

    runs = load_runs(args.artifacts_dir)
    out: dict = {"conditions": {}, "trackB": {}, "note": ""}
    for label, (track, rev, route) in D_CONDITIONS.items():
        sel = [
            r for r in runs
            if r["_track"] == track and r["_rev"].startswith(rev)
            and r["_route"] == route
            and (not args.cold_only or r.get("mode") == "cold")
        ]
        cold = [r for r in sel if r.get("mode") == "cold"]
        warm = [r for r in sel if r.get("mode") == "warm"]
        agg = {}
        for mode, group in (("cold", cold), ("warm", warm)):
            mets = [metrics_for_run(r) for r in group]
            nav = [r.get("nav", {}) for r in group]
            agg[mode] = {
                "firstRafDelay": describe([m["firstRafDelay"] for m in mets]),
                "maxInterFrameGap": describe([m["maxInterFrameGap"] for m in mets]),
                "maxFrameStall": describe([m.get("maxFrameStallProbe", m["maxFrameStall"]) for m in mets]),
                "load": describe([n.get("load") for n in nav]),
                "fcp": describe([n.get("paint_first-contentful-paint") for n in nav]),
                "domNodes": describe([r.get("structure", {}).get("domNodes") for r in group]),
                "wallRows": describe([r.get("structure", {}).get("wallRows") for r in group]),
                "replayCanvas": describe([r.get("structure", {}).get("replayCanvas") for r in group]),
                "hung": sum(1 for r in group if r.get("hung")),
            }
        out["conditions"][label] = {
            "track": track, "revision": rev, "route": route,
            "sample_count": len(sel), "by_mode": agg,
        }

    # Track B per-revision summary (all revisions, default cold).
    for rev in sorted({r["_rev"] for r in runs if r["_track"] == "trackB"}):
        sel = [r for r in runs if r["_track"] == "trackB" and r["_rev"] == rev
               and r.get("mode") == "cold"]
        mets = [metrics_for_run(r) for r in sel]
        out["trackB"][rev] = {
            "firstRafDelay": describe([m["firstRafDelay"] for m in mets]),
            "maxFrameStall": describe([m.get("maxFrameStallProbe", m["maxFrameStall"]) for m in mets]),
            "n": len(sel),
        }

    out["note"] = (
        "D1-D4 use Track A (own data) per task 9.1; Track B is summarized "
        "separately. rafGaps are treated as inter-frame deltas per the "
        "validated probe; a single callback yields maxInterFrameGap=null. "
        "Cold and warm are NEVER mixed."
    )
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"wrote {args.out_json}: {len(out['conditions'])} conditions, "
          f"{len(out['trackB'])} trackB revisions")
    for label, c in out["conditions"].items():
        col = c["by_mode"].get("cold", {})
        stall = col.get("maxFrameStall", {})
        print(f"{label} {c['revision']} {c['route']}: cold n={stall.get('n',0)} "
              f"median stall={stall.get('median')}ms "
              f"range={stall.get('min')}-{stall.get('max')}ms "
              f"hung={col.get('hung',0)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
