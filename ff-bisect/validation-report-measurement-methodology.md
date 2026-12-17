# FF contributors-bisect — measurement-methodology audit + validation

**Date:** 2026-12-17
**Branch:** `ff-fix/measure-methodology` (from `657fdc9f7`)
**Commits:** `7f216371` (methodology audit + fix), `077a9a84` (force-kill a timed-out nav)
**Validation run:** [49944020099](https://github.com/takomitkm/magpie/actions/runs/49944020099) — 3 revisions × Track A + Track B, 3 fresh profiles each, all 8 jobs green.

## What the audit found (P0 — the core bug)

The old `measure_firefox.py` had two compounding P0 defects that made the previous
bisect (run 49888891828) measure the wrong thing:

1. **The rAF observer was injected AFTER `driver.get()` returned.** With the default
   `pageLoadStrategy=normal`, `driver.get()` blocks until `load` fires. So the observer
   started only after the page finished loading — the wall-construction freeze (the
   thing being measured) was over before instrumentation began. The only data captured
   was the post-load state, and the `maxRafGap` it computed raced a `setTimeout(5100)`
   with result collection, so it often stayed 0.
2. **The navigation watchdog deadline was set AFTER `driver.get()`.** A page that never
   settled would block the runner indefinitely (no page-load timeout, no force-kill).

## The fix

- **`probe.mjs` (new)** — a document-start probe injected by `serve.mjs` /
  `serve_frozen.mjs` immediately after `<head>`, BEFORE any author script (no CSP on any
  revision blocks it). It installs the rAF heartbeat at the very first frame and records:
  - `timeToFirstRaf` — install → first frame (the freeze-before-first-frame).
  - `rafGaps` — **inter-frame deltas only** (the first absolute timestamp is NEVER a gap).
  - `maxFrameStall = max(timeToFirstRaf, maxRafGap)` — the true freeze signal, updated live
    so a preempted settle-finalize never loses it.
  - A smart settle detector: `done` only after `load` + quiet (3 s after the last long gap)
    AND the first frame rendered — so a fast page returns quickly but a frozen page is
    fully captured.
- **`measure_firefox.py`** — `pageLoadStrategy='none'` so `get()` returns at
  navigationStart; the watchdog deadline is set BEFORE `get()`; a bounded poll waits for
  `window.__ffProbe.done`; a timed-out nav **force-kills** the driver (Firefox tree +
  geckodriver) instead of blocking the runner.

## Validation run 49944020099 — results

All 8 jobs succeeded (collect, discover, 3× Track A, 3× Track B). **Zero hangs, zero probe
errors.** The per-run cold `maxFrameStall` (median across 3 reps):

| revision | route | Track A stall | Track B stall | structure |
|---|---|---|---|---|
| `7b4e8f5e6e6d` | default | 851 ms | 1311 ms | 51–73k DOM, 2624–3583 rows, 66–90 cw-part |
| `5c5d09b289` | default | 985 ms | 767 ms | 83k DOM, 3545–3583 rows, 89–90 cw-part |
| `8d91dd01b98a` | default | **192 ms** | **214 ms** | **296 DOM, 2 rows, 0 cw-part** (lean) |
| `8d91dd01b98a` | all=1 | 1392 ms | 1127 ms | 84k DOM, 3587 rows, 90 cw-part (full) |

The **decisive per-run evidence** (the probe captured freezes the old harness missed):

- `trackA-5c5d09b289-default-rep0-cold`: **maxFrameStall=5142 ms** (`timeToFirstRaf=5142`,
  `maxRafGap=122`) — a 5.1 s freeze before the first frame.
- `trackB-5c5d09b289-rep0-cold`: **maxFrameStall=6341 ms** — a 6.3 s freeze.
- `trackB-7b4e8f5e6e6d-rep0-cold`: **maxFrameStall=2934 ms**.

In every case the freeze is dominated by **`timeToFirstRaf`** (freeze before the first
frame), with `maxRafGap` staying ~100–500 ms. The old harness would have mis-attributed
this. **`maxFrameStall` correctly separates the construction freeze from inter-frame gaps.**

## Key findings from the validated data

1. **The freeze is highly variable, not deterministic.** `trackA-5c5d09b-default` cold runs
   measured 5142 / 985 / 960 ms across 3 reps. This variance is why the old run was
   non-monotonic — it is real, not a measurement artifact.
2. **Virtualization (`8d91dd01`) makes the default route genuinely lean** (296 DOM, ~0.2 s
   stall) but the full `?all=1` wall still freezes ~1.1–1.4 s (84k DOM). One `8d91dd01`
   default run even showed `maxRafGap=2083 ms` — a post-first-frame replay-animation freeze
   (the Q9 finding from the earlier report): the replay still stalls frames even when the
   initial construction is lean.
3. **The bisect predicate (now on `maxFrameStall`) is sound** but reports `non_monotonic:
   true` because the variance spans the 500 ms threshold. The "regression" is the cumulative
   wall growth + variance, not a single deterministic commit.

## Caveat found: Firefox `longtask` is unreliable

The probe records `longtaskSupported=true` with `longTasks=[]` on Firefox 162 — the
PerformanceObserver accepts the `longtask` type but delivers **zero entries even during
5 s freezes**. So `longtaskSupported=true` must NOT be read as "no long tasks." The
authoritative freeze signal is `maxFrameStall` (from the rAF gaps). This is documented in
`aggregate.py` (it does not aggregate longTask when unsupported) but the CSV's
`longtaskSupported` field should be treated as advisory.

## Verification of the fix itself

- `test_probe_inject.mjs` (8 checks) — probe injected at document-start, before author
  scripts, no duplicate on re-inject, no-head fallback, literal substitution.
- `test_probe_behavior.mjs` (11 checks) — fast page (16 ms), freeze-before-first-frame
  (3000 ms as `timeToFirstRaf`, never a gap), mid-stream freeze (2500 ms as `maxRafGap`),
  settle only after load + first frame, live `maxFrameStall` survives preempted finalize.
- `node --check` on all `.mjs`; `py_precheck.py` + `ruff` PASS on all changed `.py`;
  `precheck_workflows.py` PASS on the workflow.
- All committed files verified byte-identical to the working copy via the git Data API.
