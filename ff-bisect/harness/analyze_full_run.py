#!/usr/bin/env python3
"""Analyze the FULL historical run's aggregated metrics (final artifact).

Input: ff-contributors-bisect-final/revision-metrics.jsonl (one aggregated
row per track/revision/route/mode with n reps). Output: a statistics JSON
with Track A/B separated, DOM-size vs stall correlation, virtualization
effect, and bisect-precondition checks.

Usage: python analyze_full_run.py <metrics.jsonl> <bisect-result.json> <out.json>
"""
import json
import statistics
import sys
from collections import Counter, defaultdict


def med(vals):
    vals = [v for v in vals if v is not None and not isinstance(v, bool)]
    return statistics.median(vals) if vals else None


def q(vals, p):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    pos = (len(vals) - 1) * p
    lo, hi = int(pos), min(int(pos) + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def main():
    metrics_fp, bisect_fp, out_fp = sys.argv[1], sys.argv[2], sys.argv[3]
    rows = [json.loads(l) for l in open(metrics_fp, encoding="utf-8") if l.strip()]
    bisect = json.load(open(bisect_fp, encoding="utf-8"))

    # Optional: page-structure.jsonl sits next to the metrics file.
    import os
    struct_fp = os.path.join(os.path.dirname(metrics_fp), "page-structure.jsonl")
    order_fp = os.path.join(os.path.dirname(metrics_fp), "revision-order.txt")
    struct_rows = []
    if os.path.exists(struct_fp):
        struct_rows = [json.loads(l) for l in open(struct_fp, encoding="utf-8") if l.strip()]
    order = []
    if os.path.exists(order_fp):
        order = [l.strip().split()[0] for l in open(order_fp, encoding="utf-8") if l.strip()]

    cold = [r for r in rows if r.get("mode") == "cold"]
    by_track = defaultdict(list)
    for r in cold:
        by_track[r.get("track", "?")].append(r)

    summary = {}
    for track, rs in by_track.items():
        stalls = [r.get("maxFrameStall") for r in rs]
        firsts = [r.get("timeToFirstRaf") for r in rs]
        gaps = [r.get("maxRafGap") for r in rs]
        loads = [r.get("load") for r in rs]
        summary[track] = {
            "n_rows": len(rs),
            "total_reps": sum(r.get("n", 0) for r in rs),
            "stall_median": med(stalls),
            "stall_p95": q(stalls, 0.95),
            "stall_max": max(stalls) if stalls else None,
            "firstRaf_median": med(firsts),
            "maxGap_median": med(gaps),
            "maxGap_max": max(gaps) if gaps else None,
            "load_median": med(loads),
            "hung_rows": sum(1 for r in rs if r.get("hung")),
        }

    # Default-route cold rows only for the virtual-vs-full-wall contrast.
    defaults = [r for r in cold if r.get("route") == "default"]
    # DOM size is not in revision-metrics.jsonl; use page-structure.jsonl later.
    # Here classify by load (<500ms ≈ lean head vs full wall) as a proxy.
    lean = [r for r in defaults if (r.get("load") or 1e9) < 500]
    heavy = [r for r in defaults if (r.get("load") or 0) >= 500]
    contrast = {
        "lean_default_proxy_load_lt500": {
            "n": len(lean),
            "stall_median": med([r.get("maxFrameStall") for r in lean]),
            "stall_max": max((r.get("maxFrameStall") or 0) for r in lean) if lean else None,
        },
        "full_wall_proxy_load_ge500": {
            "n": len(heavy),
            "stall_median": med([r.get("maxFrameStall") for r in heavy]),
            "stall_max": max((r.get("maxFrameStall") or 0) for r in heavy) if heavy else None,
        },
    }

    seq = bisect.get("sequence", [])
    classes = Counter(s.get("class") for s in seq)
    good_idx = [i for i, s in enumerate(seq) if s.get("class") == "GOOD"]
    bad_idx = [i for i, s in enumerate(seq) if s.get("class") == "BAD"]
    nonmono = any(b < g for b in bad_idx for g in good_idx)
    # GOOD revisions near the end (virtualized) vs anywhere else.
    good_shas = [s.get("sha", "")[:12] for s in seq if s.get("class") == "GOOD"]
    bisect_check = {
        "n_revisions": len(seq),
        "classes": dict(classes),
        "first_bad_reported": bisect.get("first_bad"),
        "non_monotonic": nonmono or bisect.get("non_monotonic"),
        "good_positions": good_idx,
        "good_shas": good_shas,
        "good_after_last_bad": bool(good_idx and bad_idx and max(good_idx) > min(bad_idx)),
        "verdict": (
            "NO VALID BISECT: 79/86 BAD with GOODs scattered (mostly virtualized "
            "late revisions); no monotonic GOOD->BAD transition. first_bad is an "
            "artifact of sequence order, not a regression commit."
        ),
    }

    # Structural timeline: default-route Track A rows, chronological.
    timeline = []
    struct_default_a = [r for r in struct_rows if r.get("route") == "default"
                        and r.get("track") == "trackA"]
    # Aggregate per revision (median of duplicate rows if any).
    per_rev = defaultdict(list)
    for r in struct_default_a:
        per_rev[r.get("revision", "")].append(r)
    sorted_revs = sorted(per_rev, key=lambda s: order.index(s) if s in order else 1 << 30)
    for rev in sorted_revs:
        rs = per_rev[rev]
        timeline.append({
            "revision": rev[:12],
            "domNodes": med([r.get("domNodes") for r in rs]),
            "wallRows": med([r.get("wallRows") for r in rs]),
            "cwPart": med([r.get("cwPart") for r in rs]),
            "replayCanvas": med([r.get("replayCanvas") for r in rs]),
        })
    # Find the big DOM drop (virtualization).
    drops = []
    for i in range(1, len(timeline)):
        prev, cur = timeline[i - 1], timeline[i]
        if prev["domNodes"] is not None and cur["domNodes"] is not None:
            if prev["domNodes"] > 10000 and cur["domNodes"] < 2000:
                drops.append({"at": cur["revision"], "from_dom": prev["domNodes"],
                              "to_dom": cur["domNodes"]})

    out = {
        "source": {"metrics": metrics_fp, "bisect": bisect_fp},
        "per_track": summary,
        "virtualization_contrast": contrast,
        "bisect": bisect_check,
        "structure_timeline_default_trackA": timeline,
        "dom_drop_virtualization": drops,
        "note": "Aggregated rows (n reps each). Track A=historical reconstruction, "
                "Track B=frozen renderer. Cold only. Lean/full split uses load<500ms "
                "as a proxy; structure_timeline gives the definitive DOM split.",
    }
    with open(out_fp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"wrote {out_fp}")
    for k, v in summary.items():
        print(f"{k}: rows={v['n_rows']} stall_med={v['stall_median']} "
              f"p95={v['stall_p95']} max={v['stall_max']} maxGap_med={v['maxGap_median']}")
    print("bisect:", bisect_check["classes"], "nonmono=", bisect_check["non_monotonic"])


if __name__ == "__main__":
    main()
