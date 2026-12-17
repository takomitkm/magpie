#!/usr/bin/env python3
"""Re-analyze the FF bisect artifacts with the TRUE maxRafGap.

The CI run 49888891828 measured with a buggy measure_firefox.py: nav.maxRafGap
was set via a setTimeout that raced with result collection, so it stayed at
its initial 0 (or a stale ~100ms) while the real frame gaps were collected
into the raw 'rafGaps' array. The raw rafGaps are in the per-job artifacts
(they store ABSOLUTE timestamps t in the old format: rafGaps=[t0, t1, ...]).

This script recomputes the true max frame gap per result from the raw
rafGaps: maxRafGap_true = max(t[0], max(t[i]-t[i-1] for i>=1)). A single
sample t0 means the page drew no frame until t0 (the freeze before the
first frame). It then re-classifies each revision (Track B default cold,
the bisect predicate) and writes a corrected bisect-result.

Usage:
  reanalyze_maxrafgap.py <artifacts_dir> <out.json> [--trackA]
    artifacts_dir: dir tree of downloaded trackA/trackB artifacts (glob **/*.json)
    out.json: corrected bisect result
"""

import argparse
import glob
import json
import os
import statistics
import sys


def true_max_raf_gap(raf_gaps):
    """Recompute the max frame gap from the old absolute-timestamp format.

    raf_gaps = [t0, t1, ...] with t in performance.now() ms. The first
    gap is t0 - 0 (freeze before the first frame); consecutive gaps are
    t[i] - t[i-1]. Returns the max, or None for empty.

    NOTE: this is the OLD format (run 49888891828), where the raw rafGaps
    stored ABSOLUTE timestamps and the harness computed maxRafGap via a
    racing setTimeout. For old data, t[0] genuinely IS the pre-first-frame
    freeze, so including it is correct. The NEW harness (probe.mjs) stores
    inter-frame deltas only and exposes timeToFirstRaf separately, so this
    function must NOT be applied to new-format rafGaps (it would double
    count the first frame).
    """
    if not raf_gaps:
        return None
    gaps = [raf_gaps[0]]
    for i in range(1, len(raf_gaps)):
        gaps.append(raf_gaps[i] - raf_gaps[i - 1])
    return max(gaps)


def load_results(artifacts_dir):
    """Return {track: {rev: {route: {mode: [results]}}}} with recomputed maxRafGap."""
    out = {"trackA": {}, "trackB": {}}
    for fp in sorted(glob.glob(os.path.join(artifacts_dir, "**", "*.json"), recursive=True)):
        try:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        name = d.get("name", "")
        track = "trackA" if name.startswith("trackA") else ("trackB" if name.startswith("trackB") else None)
        if not track:
            continue
        parts = name.split("-")
        rev = parts[1] if len(parts) >= 2 else "?"
        route = "default"
        if track == "trackA" and len(parts) >= 3:
            route = "-".join(parts[2:])
        for r in d.get("results", []):
            mode = r.get("mode", "cold")
            # Recompute the true max frame gap from the raw rafGaps.
            rg = r.get("rafGaps") or []
            tm = true_max_raf_gap(rg)
            if tm is not None:
                r["_trueMaxRafGap"] = tm
            r["_trueMaxRafGap"] = tm
            r["_trueMaxRafGapN"] = len(rg)
            out[track].setdefault(rev, {}).setdefault(route, {}).setdefault(mode, []).append(r)
    return out


def median(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def classify_rev(ms):
    """Classify a revision's Track B default cold runs (bisect predicate).

    BAD if any run has load>=2000 OR trueMaxRafGap>=500 OR hung.
    GOOD if median load<1000 and no bad run. Else INCONCLUSIVE.
    """
    runs = ms
    bad_runs = 0
    reasons = []
    for r in runs:
        rs = []
        if r.get("hung"):
            rs.append("hung=True")
        load = r.get("nav", {}).get("load")
        if load is not None and load >= 2000:
            rs.append(f"load={load:.0f}")
        tm = r.get("_trueMaxRafGap")
        if tm is not None and tm >= 500:
            rs.append(f"maxRafGap={tm:.0f}")
        if rs:
            bad_runs += 1
            reasons.append(rs)
    if bad_runs >= 1:
        return "BAD", reasons[0]
    loads = [r.get("nav", {}).get("load") for r in runs]
    loads = [l for l in loads if l is not None]
    if loads and median(loads) < 1000:
        return "GOOD", []
    return "INCONCLUSIVE", [f"median_load={median(loads) if loads else '?'}"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("artifacts_dir")
    ap.add_argument("out_json")
    ap.add_argument("--order", default="", help="revision-order.txt for chronological sort")
    args = ap.parse_args()

    data = load_results(args.artifacts_dir)
    seq = []
    for rev, routes in data["trackB"].items():
        runs = routes.get("default", {}).get("cold", [])
        cls, reasons = classify_rev(runs)
        seq.append((rev, cls, reasons))
    # Order chronologically.
    order = []
    if args.order and os.path.exists(args.order):
        with open(args.order, encoding="utf-8") as f:
            order = [l.strip() for l in f if l.strip()]
    if order:
        pos = {sha: i for i, sha in enumerate(order)}
        seq.sort(key=lambda x: pos.get(x[0], 1 << 30))
    else:
        seq.sort(key=lambda x: x[0])

    bad = [i for i, (_, c, _) in enumerate(seq) if c == "BAD"]
    good = [i for i, (_, c, _) in enumerate(seq) if c == "GOOD"]
    nonmono = any(bi < gi for bi in bad for gi in good)
    first_bad = seq[bad[0]][0] if bad else None

    result = {
        "sequence": [{"sha": s, "class": c, "reasons": r} for s, c, r in seq],
        "first_bad": first_bad,
        "non_monotonic": nonmono,
        "method": "TRUE maxRafGap (recomputed from raw rafGaps deltas) + load>=2000 + hung",
        "note": "maxRafGap recomputed from the raw rafGaps (absolute timestamps): "
                "max(t[0], t[i]-t[i-1]). Single-sample rafGaps = freeze before first frame.",
    }
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"reanalyzed: {len(seq)} trackB revisions, first_bad={first_bad}, non_monotonic={nonmono}")
    for s, c, r in seq:
        print(f"{c:12s} {s[:10]}  {'; '.join(r)[:90]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
