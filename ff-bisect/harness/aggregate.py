#!/usr/bin/env python3
"""Aggregate per-revision Firefox measurement results into CSV/JSONL.

Reads the per-revision JSON results (from measure_firefox.py) produced by
the Track A and Track B jobs, computes medians across repetitions, and
emits:

  revision-metrics.csv      one row per (revision, track, route, mode)
  revision-metrics.jsonl    same, JSON lines
  before-after-comparison.csv  per page-relevant commit: C^1 vs C
  page-structure.jsonl      structure facts per revision
  navigation-timings.jsonl  per-navigation timings
  long-tasks.jsonl          long-task samples

Usage: aggregate.py <results_dir> <out_dir>
  results_dir: where per-revision JSON files live (trackA-* and trackB-*)
  out_dir: output directory for the aggregate files
"""

import argparse
import csv
import glob
import json
import os
import statistics


def load_results(results_dir):
    """Return {track: {rev: {route: {mode: [measurement dicts]}}}}."""
    out = {"trackA": {}, "trackB": {}}
    # The workflow downloads trackA-*/trackB-* artifacts into per-track
    # subdirectories (results/trackA, results/trackB), so the per-revision
    # JSONs live at least one level down. Glob recursively.
    for fp in sorted(glob.glob(os.path.join(results_dir, "**", "*.json"), recursive=True)):
        try:
            with open(fp, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        name = d.get("name", "")
        track = "trackA" if name.startswith("trackA") else ("trackB" if name.startswith("trackB") else None)
        if not track:
            continue
        # name = trackA-<rev>-<route> or trackB-<rev>[-<route>]
        parts = name.split("-")
        rev = None
        route = "default"
        if track == "trackA":
            # trackA-<rev>-default | trackA-<rev>-all1
            if len(parts) >= 3:
                rev = parts[1]
                route = "-".join(parts[2:])
            else:
                rev = parts[1] if len(parts) >= 2 else "?"
        else:
            # trackB-<rev> (default) | trackB-<rev>-all1
            if len(parts) >= 3:
                rev = parts[1]
                route = "-".join(parts[2:])
            else:
                rev = parts[1] if len(parts) >= 2 else "?"
                route = "default"
        for r in d.get("results", []):
            mode = r.get("mode", "cold")
            out[track].setdefault(rev, {}).setdefault(route, {}).setdefault(mode, []).append(r)
    return out


def median(vals):
    if not vals:
        return None
    return statistics.median(vals)


def num(v):
    return v if isinstance(v, (int, float)) else None


def summarize_measurements(ms):
    """Median of key metrics across repetitions."""
    if not ms:
        return {}
    keys = ["load", "domContentLoaded", "responseStart",
            "paint_first-contentful-paint", "lcp", "fontsReady", "maxRafGap",
            "timeToFirstRaf", "maxFrameStall"]
    res = {}
    navs = [m.get("nav", {}) for m in ms]
    for k in keys:
        vals = [num(n.get(k)) for n in navs if num(n.get(k)) is not None]
        res[k] = median(vals)
    # CPU
    cpus = [m.get("cpu", {}) for m in ms]
    for k in ["peak_thread_cpu_pct", "p95_thread_cpu_pct", "p99_thread_cpu_pct",
              "aggregate_core_eq", "sustained_high_s"]:
        vals = [num(c.get(k)) for c in cpus if num(c.get(k)) is not None]
        res[k] = median(vals)
    supported = bool(ms and ms[0].get("longtaskSupported"))
    # Firefox has no Long Tasks API: longTaskTotal/count are null (no
    # evidence), NOT 0. Only when supported do we aggregate real values.
    if supported:
        res["longTaskTotal"] = median([sum(lt["dur"] for lt in m.get("longTasks", [])) for m in ms])
        res["longTaskCount"] = median([len(m.get("longTasks", [])) for m in ms])
    else:
        res["longTaskTotal"] = None
        res["longTaskCount"] = None
    res["longtaskSupported"] = supported
    res["hung"] = any(m.get("hung") for m in ms)
    res["n"] = len(ms)
    return res


def structure_of(ms):
    if not ms:
        return {}
    m = ms[0]
    return m.get("structure", {})


def write_csv(path, rows, header):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([r.get(h, "") for h in header])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results_dir")
    ap.add_argument("out_dir")
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    data = load_results(args.results_dir)

    metrics_rows = []
    structure_rows = []
    nav_rows = []
    longtask_rows = []

    for track, revs in data.items():
        for rev, routes in revs.items():
            for route, modes in routes.items():
                for mode, ms in modes.items():
                    s = summarize_measurements(ms)
                    st = structure_of(ms)
                    row = {"track": track, "revision": rev, "route": route, "mode": mode}
                    row.update(s)
                    metrics_rows.append(row)
                    # structure (per revision-route, not per mode)
                    structure_rows.append({"track": track, "revision": rev, "route": route,
                                           **st})
                    # navigation timings per individual run
                    for i, m in enumerate(ms):
                        nav_rows.append({"track": track, "revision": rev, "route": route,
                                         "mode": mode, "run": i, **m.get("nav", {})})
                        for lt in m.get("longTasks", []):
                            longtask_rows.append({"track": track, "revision": rev,
                                                  "route": route, "mode": mode,
                                                  "start": lt.get("start"), "dur": lt.get("dur")})

    mh = ["track", "revision", "route", "mode", "load", "domContentLoaded",
          "responseStart", "paint_first-contentful-paint", "lcp", "fontsReady",
          "maxRafGap", "timeToFirstRaf", "maxFrameStall",
          "peak_thread_cpu_pct", "p95_thread_cpu_pct",
          "p99_thread_cpu_pct", "aggregate_core_eq", "sustained_high_s",
          "longTaskTotal", "longTaskCount", "longtaskSupported", "hung", "n"]
    write_csv(os.path.join(args.out_dir, "revision-metrics.csv"), metrics_rows, mh)
    with open(os.path.join(args.out_dir, "revision-metrics.jsonl"), "w", encoding="utf-8") as f:
        for r in metrics_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    sh = ["track", "revision", "route", "domNodes", "wallRows", "wallVirtualizedRows",
          "cwPart", "details", "imgs", "replayCanvas", "hasReplayHidden", "title", "lang"]
    write_csv(os.path.join(args.out_dir, "page-structure.jsonl"), structure_rows, sh)
    # page-structure.jsonl is actually CSV-ish here; write proper jsonl
    with open(os.path.join(args.out_dir, "page-structure.jsonl"), "w", encoding="utf-8") as f:
        for r in structure_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    nh = ["track", "revision", "route", "mode", "run", "load", "domContentLoaded",
          "responseStart", "paint_first-contentful-paint", "lcp", "fontsReady", "maxRafGap",
          "timeToFirstRaf", "maxFrameStall"]
    write_csv(os.path.join(args.out_dir, "navigation-timings.jsonl"), nav_rows, nh)
    # navigation-timings.jsonl proper
    with open(os.path.join(args.out_dir, "navigation-timings.jsonl"), "w", encoding="utf-8") as f:
        for r in nav_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    with open(os.path.join(args.out_dir, "long-tasks.jsonl"), "w", encoding="utf-8") as f:
        for r in longtask_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # Before/after comparison: for each page-relevant commit, compare the
    # state at its parent (C^1) and itself (C) in Track A default route.
    # The revisions in the metrics are page-state revisions; we group by
    # consecutive fingerprint boundaries in a later step. Here we just
    # emit what we have; the bisect_run.py builds the C/C^1 pairs.
    print("aggregate: trackA revs=%d trackB revs=%d metrics_rows=%d" % (
        len(data.get("trackA", {})), len(data.get("trackB", {})), len(metrics_rows)))
    print("wrote revision-metrics.csv, revision-metrics.jsonl, page-structure.jsonl, navigation-timings.jsonl, long-tasks.jsonl")


if __name__ == "__main__":
    main()
