# Diagnostic matrix report — run 49960540172

**Run:** https://github.com/takomitkm/magpie/actions/runs/49962554436 (full) / **49960540172** (this diagnostic)
**Harness commit:** `5acbfbdc47c389f05f13a9958a7904d188a6fa48` (branch `ff-research/end-to-end`, based on validated `ff-fix/measure-methodology`)
**Date:** 2026-12-17; **Firefox** 162.0.1 / geckodriver 0.37.1 / Windows runner
**Inputs:** `revisions_override=5c5d09b289,7b4e8f5e6e6d,8d91dd01b98a`, `repeats=5`, `max_parallel=3`, `FF_COLLECT_PAT` secret
**Result:** **9/9 jobs success**; 5 independent cold-profile runs per condition (task §9.1 satisfied). No hangs, no probe errors.

## Conditions (D1–D4, Track A own data, cold runs)

| Cell | Revision / route | Structure (cold median) | firstRafDelay median (range) ms | maxFrameStall median (range) ms | max inter-frame gap | load median ms |
|---|---|---|---|---|---|---|
| D1 | `5c5d09b289` default (full static wall) | 83,355 DOM / 3,547 rows / 89 cw-part / 2 replay canvas | 962.6 (852.6–5571.4) | 962.6 (852.6–5571.4) | 109–395 ms | 1,186 |
| D2 | `7b4e8f5e6e6d` default (.cw-part wall) | 51,327 DOM / 2,624 rows / 66 cw-part / 2 replay canvas | 788.8 (541.3–828.0) | 788.8 (541.3–828.0) | 111–303 ms | 978 |
| D3 | `8d91dd01b98a` default (virtualized) | **296 DOM / 2 rows / 0 cw-part** / 3 replay canvas | 814.0 (68.4–3524.0) | 814.0 (68.4–3524.0) | 33–267 ms | 906 |
| D4 | `8d91dd01b98a?all=1` (full wall) | 84,385 DOM / 3,587 rows / 90 cw-part | 780.8 (700.5–867.0) | 780.8 (700.5–867.0) | — | 901 |

Full per-run data: `ff-bisect/harness/analyze_diagnostic.py` output (`ff-diag-analysis.json`, locally at `C:\Users\takomi\AppData\Local\Temp\`), raw artifacts in run 49960540172.

## Finding 1 — the freeze signal is FIRST-FRAME DELAY, not inter-frame gaps

In all 5×4 cold runs, `maxFrameStall == timeToFirstRaf`. The inter-frame
`rafGaps` never exceeded **395 ms** (D1), **303 ms** (D2), **267 ms** (D3).
So page-block before the first rAF callback dominates; the old harness's
"multi-second inter-frame gaps" were a measurement artifact of the broken
`nav.maxRafGap` (absolute timestamp mistaken for a gap). This directly
supports the methodology fix and the rAF metric semantics in `docs/metrics.md`.

## Finding 2 — the stall is highly non-deterministic; no GOOD/BAD monotonicity

- D1 cold firstRafDelay: 852.6 / 933.4 / 962.6 / 1562.2 / **5571.4 ms**
- D3 cold firstRafDelay: 68.4 / 157.9 / 814.0 / **2986.6 / 3524.0 ms**

The aggregate bisect reports `first_bad=5c5d09b289`, `non_monotonic=true`
only because 2 of 3 Track-B revisions happened to have median stall ≥500 ms.
With 5 cold reps, both D1 and D3 span the 500 ms threshold. **This is not a
monotonic first-bad regression.** The aggregate's `first_bad` must be read as
"first in a non-monotonic sequence", not evidence of a specific culprit.

## Finding 3 — D3's 3 s stall is NOT the wall; it is runner/browser startup noise

For the two D3 cold runs with ~3 s firstRafDelay:

```
ttfr=2986.6  responseStart=7   DCL=3138  FCP=3133  load=3632  (dom=296, rows=2)
ttfr=3524.0  responseStart=5   DCL=3546  FCP=3548  load=3552  (dom=296, rows=2)
```

HTML arrives in 5–7 ms; the first frame, DCL and FCP all occur ~3 s later on
a **296-DOM, 2-row** page. Other D3 cold runs on the identical page had
ttfr=68–158 ms. This pattern is consistent with intermittent Firefox
cold-start / profile / runner initialization, NOT with DOM or wall cost.
Any conclusion that "the virtualized page still freezes 2–3 s" based on these
runs would be invalid. The lean default route is genuinely lean in structure.

## Finding 4 — structure is deterministic and matches the commit audit

- D1 (5c5d09b289) and D2 (7b4e8f5e6e6d): full static `.cw-part` walls,
  83k / 51k DOM — consistent with the pre-virtualization commits
  (see `docs/historical-analysis.md`: 7b4e8f5e adds `.cw-part`).
- D3 (8d91dd01b98a): 296 DOM / 2 rows / 0 cw-part / 3 replay canvases —
  matches the virtualization design (`renderWallHead` first 30 rows +
  virtual window; replay atlases → 3 canvases).
- D4 (`?all=1`): full 84k-DOM wall even at the virtualized revision —
  the full table path is retained (verified from `worker.js:499-500`).

## Framework validity (diagnostic gate, task §9.3)

| Requirement | Status |
|---|---|
| ≥5 independent cold runs per condition | PASS (5) |
| Document-start probe installed before author scripts | PASS (validated in run 49944020099; no CSP on any revision) |
| Non-blocking navigation + watchdog before get() | PASS (0 hangs) |
| Probe data captured (no post-load injection) | PASS (firstRafDelay present in every run) |
| Page structure validated | PASS (structure matches commit audit) |
| Cold/warm separated | PASS (analysis keeps them separate) |
| Results deterministic enough for bisect | **FAIL** — high variance, threshold-crossing |

**Decision:** the *measurement framework* is valid; the *results* are not
monotonic. Proceed with the full historical run for completeness, but the
final report will state **no GOOD baseline / no first-bad commit** and will
explain the stall via wall size + variance rather than a single commit.

## Known gaps (not addressed by this diagnostic)

- C1–C8 replay/wall causal controls: not run (design in
  `docs/causal-controls-design.md`).
- Real production page (`usemagpie.ai`): not measured.
- Firefox Profiler / ETW thread attribution: not collected; CPU roles remain
  `unknown`.
- `preloadInstalled`/`instrumentationValid` per-run attestation fields: the
  probe tests prove the mechanism but these fields are not emitted per run.
