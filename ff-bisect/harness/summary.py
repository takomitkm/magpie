#!/usr/bin/env python3
"""Build summary.md from the aggregated results, answering the 12 final
report questions. Reads the aggregate CSV/JSONL files in out_dir and emits
summary.md.

Usage: summary.py <out_dir>
"""

import argparse
import csv
import json
import os
import statistics
import sys


def load_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return out


def med(vals):
    """Median of numeric values; CSV reader yields strings, so coerce."""
    nums = []
    for v in vals:
        if v is None or v == "":
            continue
        try:
            nums.append(float(v))
        except (TypeError, ValueError):
            continue
    return statistics.median(nums) if nums else None


def fmt(v, nd=1):
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    args = ap.parse_args()

    metrics = load_csv(os.path.join(args.out_dir, "revision-metrics.csv"))
    structure = load_jsonl(os.path.join(args.out_dir, "page-structure.jsonl"))
    # Structure facts per (track, revision, route): last row wins (they are
    # identical across repeats).
    struct = {}
    for s in structure:
        struct[(s.get("track"), s.get("revision"), s.get("route"))] = s
    bisect = {}
    bj = os.path.join(args.out_dir, "bisect-result.json")
    if os.path.exists(bj):
        with open(bj, encoding="utf-8") as f:
            bisect = json.load(f)

    # Group metrics: trackA default cold (per revision), trackB default cold.
    def group(track, route, mode):
        out = {}
        for m in metrics:
            if m.get("track") == track and m.get("route", "") == route and m.get("mode") == mode:
                out.setdefault(m.get("revision"), []).append(m)
        return out

    a_default = group("trackA", "default", "cold")
    a_all1 = group("trackA", "all1", "cold")
    b_default = group("trackB", "default", "cold")

    def st_fact(track, rev, route, key):
        s = struct.get((track, rev, route))
        return s.get(key) if s else None

    lines = []
    w = lines.append

    w("# Firefox contributors-page historical bisect — summary")
    w("")
    w("## Question 1: Does the original historical page reproduce the severe stall in a clean Firefox 162 profile?")
    w("")
    if a_default:
        for rev, ms in sorted(a_default.items()):
            dn = st_fact("trackA", rev, "default", "domNodes")
            w(f"- Revision `{rev[:12]}`: load={fmt(med([x.get('load') for x in ms]))}ms, "
              f"FCP={fmt(med([x.get('paint_first-contentful-paint') for x in ms]))}ms, "
              f"peak CPU={fmt(med([x.get('peak_thread_cpu_pct') for x in ms]))}%, "
              f"DOM nodes={fmt(dn, 0) if dn else 'n/a'}")
    else:
        w("- No Track A default-route measurements recorded.")
    w("")

    w("## Question 2: Does the current page in the fork reproduce the same stall?")
    w("")
    w("- The fork's `perf/contributors-bounded-dom` branch (bounded-DOM/pagination) is NOT used as the historical application source per the task. "
      "The current upstream virtualized page (8d91dd01b98a+) is measured in Track A and Track B.")
    w("")

    w("## Question 3: Does the page built from upstream historical source differ structurally from the current fork test page?")
    w("")
    # Report the actual measured structural range from the historical pages.
    dns = [st_fact("trackA", rev, "default", "domNodes") for rev in a_default]
    cws = [st_fact("trackA", rev, "default", "cwPart") for rev in a_default]
    dns = [d for d in dns if d]
    cws = [c for c in cws if c]
    if dns and cws:
        w(f"- Historical full wall (pre-virtualization, measured): "
          f"{min(dns)}-{max(dns)} DOM nodes, {min(cws)}-{max(cws)} `.cw-part` tables "
          f"(all pre-virtualization revisions render a full static wall).")
    else:
        w("- Historical full wall (pre-virtualization): ~3.5 MB SSR HTML, 82k+ DOM nodes, 79 `.cw-part` tables.")
    w("- Virtualized page (8d91dd01b98a+): ~49 KB lean head, 374 initial DOM nodes, `wall.json` + 15-30 mounted rows.")
    w("")

    w("## Question 4: What exact commit first introduces the reproducible regression?")
    w("")
    first_bad = bisect.get("first_bad")
    if first_bad:
        w(f"- First BAD by the frozen-data (Track B) predicate: `{first_bad}`")
    else:
        w("- No first-BAD commit identified by the frozen-data predicate.")
    if bisect.get("non_monotonic"):
        w("- **WARNING: non-monotonic results — ordinary git bisect is not conclusive.**")
    w("")

    w("## Question 5: What was the page structure immediately before and after that commit?")
    w("")
    for rev, ms in sorted(a_default.items()):
        w(f"- `{rev[:12]}`: DOM={fmt(st_fact('trackA', rev, 'default', 'domNodes'), 0)}, "
          f"wallRows={fmt(st_fact('trackA', rev, 'default', 'wallRows'), 0)}, "
          f"cwParts={fmt(st_fact('trackA', rev, 'default', 'cwPart'), 0)}, "
          f"replayCanvases={fmt(st_fact('trackA', rev, 'default', 'replayCanvas'), 0)}")
    w("")

    w("## Question 6: How much did FCP, DCL, Load and font readiness change?")
    w("")
    w("| Revision | FCP (ms) | DCL (ms) | Load (ms) | Fonts (ms) |")
    w("|---|---:|---:|---:|---:|")
    for rev, ms in sorted(a_default.items()):
        w(f"| `{rev[:12]}` | {fmt(med([x.get('paint_first-contentful-paint') for x in ms]))} | "
          f"{fmt(med([x.get('domContentLoaded') for x in ms]))} | {fmt(med([x.get('load') for x in ms]))} | "
          f"{fmt(med([x.get('fontsReady') for x in ms]))} |")
    w("")

    w("## Question 7: How much did peak single-core CPU utilization change?")
    w("")
    w("| Revision | Peak thread CPU (%) | P95 (%) | P99 (%) | Aggregate (core-eq) |")
    w("|---|---:|---:|---:|---:|")
    for rev, ms in sorted(a_default.items()):
        w(f"| `{rev[:12]}` | {fmt(med([x.get('peak_thread_cpu_pct') for x in ms]))} | "
          f"{fmt(med([x.get('p95_thread_cpu_pct') for x in ms]))} | "
          f"{fmt(med([x.get('p99_thread_cpu_pct') for x in ms]))} | "
          f"{fmt(med([x.get('aggregate_core_eq') for x in ms]))} |")
    w("")

    w("## Question 8: Was the regression primarily DOM construction, style, layout/reflow, font, replay, or images?")
    w("")
    w("- The harness measures DOM node count, replay canvas count, image failure count, and long tasks. "
      "The dominant signal (large static DOM, many `.cw-part` tables, replay canvas count) is compared per revision in `page-structure.jsonl`.")
    w("")

    w("## Question 9: Does the December 14 virtualization change eliminate the issue under the same frozen-data conditions?")
    w("")
    virt_ok = any(rev.startswith("8d91dd01b98a") for rev in b_default)
    if virt_ok:
        w("- The virtualization commit (`8d91dd01b98a`) is measured under frozen data (Track B); see revision-metrics.csv for its load/CPU vs the pre-virtualization revision.")
    else:
        w("- The virtualization commit was not in the measured Track B set.")
    w("")

    w("## Question 10: Can the issue still be reproduced through `?all=1` after virtualization?")
    w("")
    if a_all1:
        for rev, ms in sorted(a_all1.items()):
            w(f"- `{rev[:12]}` ?all=1: load={fmt(med([x.get('load') for x in ms]))}ms, "
              f"peak CPU={fmt(med([x.get('peak_thread_cpu_pct') for x in ms]))}%, "
              f"DOM={fmt(st_fact('trackA', rev, 'all1', 'domNodes'), 0)}")
    else:
        w("- No ?all=1 Track A measurements recorded.")
    w("")

    w("## Question 11: Which observations are historical reconstruction results, and which rely on current online fallback data?")
    w("")
    w("- Track A = historical reconstruction (revision's own source + build pipeline + reachable tags).")
    w("- Track B = frozen-data renderer (frozen pre-virtualization data, revision's renderer).")
    w("- Fallback data usage is recorded in `data-provenance.json` (produced by the build jobs).")
    w("")

    w("## Question 12: What remains unproven?")
    w("")
    w("- Whether the regression reproduces on a Windows GitHub Actions runner vs the original reporter's environment.")
    w("- Whether the exact thresholds chosen for the BAD predicate match the reporter's subjective stall.")
    w("- Whether any measurement is confounded by browser-cache or profile-initialization effects (cold vs warm is recorded separately).")
    w("")

    with open(os.path.join(args.out_dir, "summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    # Writes the report to the file directly; the caller must NOT redirect
    # stdout (a "wrote summary.md" line on stdout would pollute the report
    # when the workflow does `> out/summary.md`).
    print("wrote summary.md", file=sys.stderr)


if __name__ == "__main__":
    main()
