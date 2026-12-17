#!/usr/bin/env python3
"""Git bisect over page-state revisions using the frozen-data (Track B) results.

The binary predicate classifies a revision as BAD (exhibits the severe
Firefox rendering regression) or GOOD (clearly responsive), using the
frozen-data renderer track so that data-volume growth is not confused with
renderer regressions.

Severe-regression criteria (a revision is BAD when the frozen-data default
route's median representative row meets ANY of these):
  - load_ms >= 2000
  - maxFrameStall_ms >= 500 (main-thread frame stall: the freeze before the
    first frame OR the worst inter-frame gap)
  - maxRafGap_ms >= 500 (worst inter-frame gap)
  - longTaskTotal_ms >= 1500   (null on Firefox: no Long Tasks API, so it
    contributes no evidence — not 0, not a GOOD signal)
The original peak_thread_cpu_pct >= 50 criterion is NOT used: the peak
included browser startup (a blank page measured 94%), so it is not a
renderer-stall signal. domNodes >= 20000 is NOT used either: under the
frozen snapshot it is a constant structural size, not a regression.
A revision is GOOD when NONE of the runs meets any criterion and load is
clearly fast (< 1000 ms median).

Inconclusive/unbuildable revisions are skipped, not forced into a class.

Usage: bisect_run.py <results_dir> <out_dir> [--bad-candidate <sha>]
  results_dir: where the aggregated revision-metrics live
  out_dir: output directory (bisect-log.txt, bisect-result.json)
"""

import argparse
import csv
import json
import os
import statistics


CRITERIA = {
    "load": 2000.0,
    # maxFrameStall = max(timeToFirstRaf, maxRafGap): the worst single
    # main-thread frame stall, whether it is the freeze before the first
    # frame or a later inter-frame gap. This is the true freeze signal.
    "maxFrameStall": 500.0,
    "maxRafGap": 500.0,
    "longTaskTotal": 1500.0,
}


def classify(metrics):
    """Classify a revision's frozen-data (Track B) default-route results.

    Returns (class, reasons): class in {"BAD","GOOD","INCONCLUSIVE"}.
    """
    # Collect the Track B default-route cold runs for this revision.
    runs = [m for m in metrics
            if m.get("track") == "trackB" and m.get("route") in ("default", "default-", "")
            and m.get("mode") == "cold"]
    if not runs:
        return "INCONCLUSIVE", ["no trackB default cold runs"]
    # Count runs meeting any severe criterion.
    bad_runs = 0
    all_reasons = []
    for r in runs:
        reasons = []
        # A run that never settled within the watchdog (hung) is itself the
        # severe regression (the page froze). It also has no nav timings.
        if r.get("hung"):
            reasons.append("hung=True (never settled)")
        for k, thr in CRITERIA.items():
            v = r.get(k)
            # longTaskTotal is null on Firefox (no Long Tasks API). A null
            # value is "no evidence", not 0 — it must not satisfy >= thr.
            if v is not None and v >= thr:
                reasons.append(f"{k}={v:.1f}>= {thr}")
        if reasons:
            bad_runs += 1
            all_reasons.append(reasons)
    # The aggregate produces ONE representative row per (revision, route,
    # mode) — the median across repeats (hung = any repeat hung). So a
    # single bad representative row (hung OR any severe criterion) marks the
    # revision BAD.
    if bad_runs >= 1:
        return "BAD", all_reasons[0]
    # GOOD if clearly responsive: median load < 1000 and no run meets criteria.
    loads = [r.get("load") for r in runs if r.get("load") is not None]
    if loads and statistics.median(loads) < 1000 and bad_runs == 0:
        return "GOOD", []
    return "INCONCLUSIVE", [f"bad_runs={bad_runs}/{len(runs)} median_load={statistics.median(loads) if loads else '?'}"]


NUMERIC_FIELDS = ["load", "domContentLoaded", "responseStart", "paint_first-contentful-paint",
                  "lcp", "fontsReady", "maxRafGap", "timeToFirstRaf", "maxFrameStall",
                  "peak_thread_cpu_pct", "p95_thread_cpu_pct",
                  "p99_thread_cpu_pct", "aggregate_core_eq", "sustained_high_s",
                  "longTaskTotal", "longTaskCount"]


def _num(row, k):
    """Coerce a CSV field to float (CSV reader yields strings)."""
    v = row.get(k)
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def build_sequence(results_dir):
    """Return a chronologically ordered list of (sha, class) from metrics."""
    metrics = []
    mp = os.path.join(results_dir, "revision-metrics.csv")
    if os.path.exists(mp):
        with open(mp, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for k in NUMERIC_FIELDS:
                    row[k] = _num(row, k)
                # CSV yields "True"/"False" strings; normalize to real bool.
                if "hung" in row:
                    row["hung"] = str(row["hung"]).strip().lower() in ("true", "1", "yes")
                metrics.append(row)
    # Group by revision, keep only trackB default cold.
    by_rev = {}
    for m in metrics:
        if m.get("track") != "trackB":
            continue
        by_rev.setdefault(m.get("revision"), []).append(m)
    seq = []
    for rev, ms in by_rev.items():
        cls, reasons = classify([m for m in ms if m.get("route", "default") in ("default", "", "default-")])
        seq.append((rev, cls, reasons))
    # Order chronologically when the discover wrote revision-order.txt (it
    # walks commits oldest-first); otherwise fall back to SHA sort (not
    # chronological, but deterministic).
    order_path = os.path.join(results_dir, "revision-order.txt")
    order = []
    if os.path.exists(order_path):
        with open(order_path, encoding="utf-8") as f:
            order = [l.strip() for l in f if l.strip()]
    if order:
        pos = {sha: i for i, sha in enumerate(order)}
        seq.sort(key=lambda x: pos.get(x[0], 1 << 30))
    else:
        seq.sort(key=lambda x: x[0])
    return seq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results_dir")
    ap.add_argument("out_dir")
    ap.add_argument("--bad-candidate", default="8d91dd01b98ac7121c3e60827da2546dac7557d8",
                    help="the known virtualization commit (initial BAD candidate)")
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    seq = build_sequence(args.results_dir)
    log_lines = ["# FF contributors history bisect log", ""]
    log_lines.append("Track B (frozen-data renderer) classification, in chronological order:")
    for sha, cls, reasons in seq:
        log_lines.append(f"{cls:12s} {sha}  {'; '.join(reasons)}")

    # Bisect: find the first BAD in the sequence (monotonic assumption).
    bad_indices = [i for i, (_, cls, _) in enumerate(seq) if cls == "BAD"]
    good_indices = [i for i, (_, cls, _) in enumerate(seq) if cls == "GOOD"]
    first_bad = None
    if bad_indices:
        first_bad = seq[bad_indices[0]][0]
        first_bad_idx = bad_indices[0]
        log_lines.append("")
        log_lines.append(f"First BAD (by frozen-data predicate): {first_bad} at position {first_bad_idx}")
        if good_indices:
            # Find the nearest GOOD before it.
            goods_before = [i for i in good_indices if i < first_bad_idx]
            if goods_before:
                log_lines.append(f"Nearest GOOD before it: {seq[goods_before[-1]][0]} at position {goods_before[-1]}")
    else:
        log_lines.append("")
        log_lines.append("No BAD revision found by the frozen-data predicate (no regression detected).")

    # Non-monotonic check: any BAD before the last GOOD?
    nonmono = False
    for bi in bad_indices:
        for gi in good_indices:
            if bi < gi:
                nonmono = True
    if nonmono:
        log_lines.append("")
        log_lines.append("WARNING: results are NON-MONOTONIC (a BAD precedes a GOOD). Git bisect is not conclusive.")

    result = {
        "sequence": [{"sha": s, "class": c, "reasons": r} for s, c, r in seq],
        "first_bad": first_bad,
        "non_monotonic": nonmono,
        "bad_candidate_initial": args.bad_candidate,
        "method": "frozen-data (Track B) predicate: load>=2000ms OR maxFrameStall>=500ms OR maxRafGap>=500ms OR longTaskTotal>=1500ms (null=unsupported on Firefox); peak CPU and domNodes are NOT used. maxFrameStall=max(timeToFirstRaf, maxRafGap) is the true freeze signal.",
    }
    with open(os.path.join(args.out_dir, "bisect-result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    with open(os.path.join(args.out_dir, "bisect-log.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(log_lines) + "\n")
    print("\n".join(log_lines))


if __name__ == "__main__":
    main()
