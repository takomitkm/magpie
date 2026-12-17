#!/usr/bin/env python3
"""Analyze a local C1-C8 causal-control matrix (cold runs only).

Reads the per-condition JSON written by run_causal_matrix.py and computes the
causal contrasts: replay cost (normal - paused) and wall cost (wall - no-wall),
each with medians and per-run spread. Uses raf_metrics semantics.

Usage: python analyze_causal.py <matrix_dir> <out.json>
"""
import glob
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "harness"))
from raf_metrics import metrics_from_intervals  # noqa: E402

LABELS = ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8"]


def med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def main():
    matrix_dir, out_json = sys.argv[1], sys.argv[2]
    data = {}
    for fp in glob.glob(os.path.join(matrix_dir, "**", "*.json"), recursive=True):
        if "profiles" in fp:
            continue
        try:
            d = json.load(open(fp, encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        label = d.get("name", "").split("-")[0]
        if label not in LABELS:
            continue
        cold = [r for r in d.get("results", []) if r.get("mode") == "cold"]
        mets = [metrics_from_intervals(r.get("timeToFirstRaf"), r.get("rafGaps") or []) for r in cold]
        data[label] = {
            "n": len(cold),
            "stalls": [round(m.get("maxFrameStallProbe") or m["maxFrameStall"] or 0, 1) for m in mets],
            "firstRaf": [round(m["firstRafDelay"] or 0, 1) for m in mets],
            "maxGaps": [round(m["maxInterFrameGap"] or 0, 1) for m in mets],
            "dom": [r.get("structure", {}).get("domNodes") for r in cold],
            "rows": [r.get("structure", {}).get("wallRows") for r in cold],
            "replay": [r.get("structure", {}).get("replayCanvas") for r in cold],
            "load": [r.get("nav", {}).get("load") for r in cold],
            "hung": sum(1 for r in cold if r.get("hung")),
        }
    summary = {}
    for label, v in sorted(data.items()):
        summary[label] = {
            "n": v["n"],
            "median_stall": med(v["stalls"]),
            "stall_range": [min(v["stalls"]), max(v["stalls"])] if v["stalls"] else None,
            "median_firstRaf": med(v["firstRaf"]),
            "median_maxGap": med(v["maxGaps"]),
            "median_dom": med(v["dom"]),
            "median_rows": med(v["rows"]),
            "median_replay": med(v["replay"]),
            "median_load": med(v["load"]),
            "hung": v["hung"],
            "raw_stalls": v["stalls"],
        }
    # Causal contrasts (medians), only if both cells present.
    contrasts = {}
    def contrast(name, a, b):
        if a in summary and b in summary:
            contrasts[name] = {
                "a_median_stall": summary[a]["median_stall"],
                "b_median_stall": summary[b]["median_stall"],
                "delta_stall": round(summary[a]["median_stall"] - summary[b]["median_stall"], 1),
                "a_median_firstRaf": summary[a]["median_firstRaf"],
                "b_median_firstRaf": summary[b]["median_firstRaf"],
                "delta_firstRaf": round(summary[a]["median_firstRaf"] - summary[b]["median_firstRaf"], 1),
                "a_median_maxGap": summary[a]["median_maxGap"],
                "b_median_maxGap": summary[b]["median_maxGap"],
                "delta_maxGap": round(summary[a]["median_maxGap"] - summary[b]["median_maxGap"], 1),
            }
    contrast("replay_cost_full_wall_C1_minus_C2", "C1", "C2")
    contrast("replay_cost_no_wall_C3_minus_C4", "C3", "C4")
    contrast("replay_cost_lean_C5_minus_C6", "C5", "C6")
    contrast("wall_cost_C2_minus_C4", "C2", "C4")
    contrast("wall_cost_C1_minus_C3", "C1", "C3")
    contrast("all1_replay_cost_C7_minus_C8", "C7", "C8")

    out = {"conditions": summary, "contrasts": contrasts,
           "note": "Local single-machine cold runs; replay cost = normal - paused; "
                   "wall cost = wall-present - no-wall. Relative contrasts are "
                   "valid within this machine; absolute values are not transferable "
                   "to the slower CI runners. IMPORTANT: maxFrameStall is dominated "
                   "by a fixed ~200ms inter-frame gap present in ALL conditions "
                   "(even no-wall no-replay, 190 DOM) — so use delta_firstRaf for "
                   "the wall cost; constant_gap_observation is recorded separately."}
    if all("median_maxGap" in s and s["median_maxGap"] is not None for s in summary.values()):
        gaps = [s["median_maxGap"] for s in summary.values()]
        out["fixed_gap_observation"] = {
            "median_maxGap_range": [min(gaps), max(gaps)],
            "dom_range": [min((s["median_dom"] or 0) for s in summary.values()),
                          max((s["median_dom"] or 0) for s in summary.values())],
            "note": "~200-220ms maxGap in every condition incl. minimal page; "
                    "source UNKNOWN (candidate: browser/page init task not isolated)."
        }
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"wrote {out_json}: {len(summary)} conditions")
    for label, s in sorted(summary.items()):
        print(f"{label}: n={s['n']} median_stall={s['median_stall']}ms "
              f"range={s['stall_range']} dom={s['median_dom']} "
              f"rows={s['median_rows']} replay={s['median_replay']}")
    for name, c in contrasts.items():
        print(f"  {name}: dStall={c['delta_stall']}ms "
              f"dFirstRaf={c['delta_firstRaf']}ms dMaxGap={c['delta_maxGap']}ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
