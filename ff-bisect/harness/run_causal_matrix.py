#!/usr/bin/env python3
"""Run the C1-C8 causal-control matrix locally (task spec 9.2).

All conditions use ONE served renderer version and differ only by test-only
flags (ffNoWall / ffPauseReplay) and route (?all=1). 5 independent cold
profiles per condition; cold/warm are never mixed.

Usage:
  run_causal_matrix.py --public-dir <site/public> --out-dir <dir> \
      [--port 8099] [--reps 5] [--base-url http://127.0.0.1]

Starts its own serve.mjs subprocess and stops it at the end.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVE = os.path.join(ROOT, "harness", "serve.mjs")
MEASURE = os.path.join(ROOT, "harness", "measure_firefox.py")

CONDS = [
    ("C1-full-wall-replay", "?all=1"),
    ("C2-full-wall-no-replay", "?all=1&ffPauseReplay=1"),
    ("C3-no-wall-replay", "?ffNoWall=1"),
    ("C4-no-wall-no-replay", "?ffNoWall=1&ffPauseReplay=1"),
    ("C5-lean-replay", ""),
    ("C6-lean-no-replay", "?ffPauseReplay=1"),
    ("C7-all1-replay", "?all=1"),
    ("C8-all1-no-replay", "?all=1&ffPauseReplay=1"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--public-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--base-url", default="http://127.0.0.1")
    ap.add_argument("--firefox", required=True)
    ap.add_argument("--geckodriver", required=True)
    ap.add_argument("--watchdog-s", type=int, default=30)
    ap.add_argument("--probe-window-ms", type=int, default=14000)
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    server = subprocess.Popen(
        ["node", SERVE, args.public_dir, str(args.port)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"{args.base_url}:{args.port}/docs/zh/contributors"
    try:
        for _ in range(40):
            try:
                urllib.request.urlopen(base, timeout=2)
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        else:
            print("server did not start", file=sys.stderr)
            return 2

        for label, query in CONDS:
            outdir = os.path.join(args.out_dir, label)
            os.makedirs(outdir, exist_ok=True)
            cmd = [
                sys.executable, MEASURE,
                "--firefox", args.firefox, "--geckodriver", args.geckodriver,
                "--url", base + query, "--name", label,
                "--repeats", str(args.reps),
                "--out-dir", outdir, "--profile-base", os.path.join(outdir, "profiles"),
                "--watchdog-s", str(args.watchdog_s),
                "--probe-window-ms", str(args.probe_window_ms),
            ]
            print(f"RUN {label}: {base}{query}", flush=True)
            log_fp = os.path.join(outdir, "measure.log")
            with open(log_fp, "w", encoding="utf-8") as logf:
                r = subprocess.run(
                    cmd, stdout=logf, stderr=subprocess.STDOUT,
                    timeout=args.watchdog_s * args.reps + 90)
            if r.returncode != 0:
                print(f"  FAILED rc={r.returncode} (see {log_fp})", flush=True)
                continue
            d = json.load(open(os.path.join(outdir, label + ".json"), encoding="utf-8"))
            cold = [x for x in d["results"] if x.get("mode") == "cold"]
            stalls = [round(x.get("maxFrameStall") or 0, 1) for x in cold]
            s = cold[0].get("structure", {}) if cold else {}
            print(f"  cold stalls={stalls} dom={s.get('domNodes')} "
                  f"rows={s.get('wallRows')} replay={s.get('replayCanvas')} "
                  f"hung={sum(1 for x in cold if x.get('hung'))}", flush=True)
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
    print("CAUSAL MATRIX DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
