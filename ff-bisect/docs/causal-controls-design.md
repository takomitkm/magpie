# Causal-control experiment design (C1–C8)

Status: **C1–C8 RUN LOCALLY (8 conditions × 5 cold profiles, run 2026-12-17).**
Flags are implemented + unit-tested (9 checks) and the local browser matrix
was measured on the served 8d91dd01 page. See "Local results" below. These are
test-only interventions on the serving harness, not features of the production
page; report them separately from production behavior. They were NOT part of
the CI runs (because a wall/replay control requires the flags, which only the
local harness run exercised).

## Local results (2026-12-17, single desktop machine, cold profiles only, n=5 each)

Served page: 8d91dd01 (full-wall fragment + replay scripts), 1280×800 viewport,
Firefox 162.0.1, geckodriver 0.37.1, `measure_firefox.py` with the
document-start probe. Data: `ff-causal-analysis.json` (via `analyze_causal.py`).

| Cell | Wall | Replay | DOM | firstRaf median (ms) | maxGap median (ms) | maxFrameStall median (ms) |
|---|---|---|---|---|---|---|
| C1 | full (`?all=1`) | on | 72,618 | 175.9 | 204.7 | 204.7 |
| C2 | full | off | 72,582 | 175.3 | 205.0 | 205.0 |
| C3 | none (`ffNoWall=1`) | on | 226 | 42.4 | 208.3 | 208.3 |
| C4 | none | off | 190 | 39.3 | 220.8 | 220.8 |
| C5 | lean (default) | on | 296 | 36.1 | 220.9 | 220.9 |
| C6 | lean | off | 310 | 34.0 | 204.2 | 204.2 |
| C7 | full (`?all=1`, batch 2) | on | 72,618 | 98.8 | 199.9 | 199.9 |
| C8 | full (batch 2) | off | 72,582 | 90.0 | 200.0 | 200.0 |

**Findings**

1. **Replay has no measurable effect on the first-frame stall.** Within every
   pair: C1−C2 = +0.6 ms firstRaf, C7−C8 = +8.8 ms, C5−C6 = +2.1 ms,
   C3−C4 = +3.1 ms — all within run-to-run noise. (The replay animation
   affects post-load frames, not the time to first rAF.)
2. **The full static wall raises firstRaf** in the same batch: C7/C8 (full
   wall) 90–99 ms vs C4/C5/C6 (no/full-lean wall) 34–39 ms ≈ +50–60 ms.
3. **`maxFrameStall` is dominated by a fixed ~200–220 ms inter-frame gap that
   is present in EVERY condition**, including the 190-DOM no-wall no-replay
   page (C4 gaps `[4.2, 220.8, 4.2, ...]`). Source UNKNOWN (candidate: a
   fixed browser/page-init task, not isolated). Therefore, for causal
   attribution use `firstRaf`, not `maxFrameStall`.
4. **Between-batch variance is large:** C1/C2 and C7/C8 are the SAME URL yet
   firstRaf medians differ ~176 vs ~90–99 ms between batches. So effects
   smaller than this batch spread must not be over-claimed.
5. **Local hardware does not reproduce the CI-scale stall.** Local firstRaf is
   ～40–176 ms, whereas the CI runner full-wall stall median was ~1 s — the
   absolute cost is hardware-dependent; only relative contrasts within one
   batch on one machine are meaningful.

**Known gaps**: the fixed-gap source is not identified; the batch order was
not randomized in this run (a limitation vs the design below); C1/C2 used a
14 s probe window, C3–C8 a 9 s window (firstRaf unaffected).

## Goal
Separate the cost of (a) the full static wall DOM, (b) the replay animation,
(c) the lean virtualized wall, and (d) the page baseline. rAF gap / first-rAF
data alone is correlational; these interventions provide causal contrasts.

## Intervention mechanism (test-only, server-side)
Implement in `ff-bisect/harness/serve.mjs` / `serve_frozen.mjs` as URL query
flags read by the harness ONLY (never by the page's author scripts):

| Flag | Effect | Scope |
|---|---|---|
| `?ffNoWall=1` | skip the `HTMLRewriter`-equivalent injection: leave the page's `<div id="wall">` placeholder empty | server HTML injection only |
| `?ffPauseReplay=1` | inject a tiny document-start script that sets a flag the replay checks, OR remove the `<script src="…replay.js">` tag from the served shell — MUST be documented as which; prefer a flag consumed by a test-only shim, not a source edit | served HTML only |

Constraints:
- The interventions must change **only the intended feature switch**. Do not
  delete DOM rows while disabling replay, or vice versa — that would make the
  contrasts unfair (task 9.2).
- Record for each cell: which files were touched, the exact patch, whether it
  is feature-flag-only, and whether HTML structure/data changed (must be no).
- If a control cannot be implemented without changing page semantics, mark it
  NOT_IMPLEMENTABLE with the reason; do not fabricate a result.

## Matrix (each ≥5 independent cold runs)

| Cell | Wall | Replay | Question |
|---|---|---|---|
| C1 | full static wall | normal | full historical page baseline |
| C2 | full static wall | paused | wall-only cost |
| C3 | no wall | normal | replay-only cost (verify replay's dependency on wall data first) |
| C4 | no wall | paused | page baseline |
| C5 | lean virtualized default | normal | current default page |
| C6 | lean virtualized default | paused | virtualized baseline |
| C7 | `?all=1` full wall | normal | full-list cost |
| C8 | `?all=1` full wall | paused | full-list without replay |

## Preconditions
1. Verify the replay actually initializes and plays (task §10): check
   `#replay` creation, canvas count, IntersectionObserver gating, ≥35%
   visibility once, 150 ms quiet settle, `chosen=false` autoplay condition,
   and `document.visibilityState === "visible"`. A "paused replay" cell is
   only meaningful if the normal cell actually played.
2. Reuse the validated document-start probe (`probe.mjs`); do NOT inject the
   observer after load (run 49888891828 methodology).
3. Randomize cell order; separate cold and warm; record environment.
4. Keep `prefers-reduced-motion: no-preference` as the main condition and run
   `reduce` as a separate control (replay then jumps to final frame, no
   autoplay — verified from `contributors-replay.js:948-949`).

## Analysis
For each cell report firstRafDelay, maxInterFrameGap, maxFrameStall, timer
drift, FCP/LCP/DCL/Load, DOM nodes, wall rows, replay canvases, CPU, plus
median/IQR/P95/P99 and raw paths. Attribute a cost to replay only if
C1−C2 or C5−C6 or C7−C8 is consistently positive across reps; attribute to
wall only if C2−C4 or C1−C3 is consistently positive. Report variance; do
not overclaim from a single run.

## Production page (task 9.1)
Separately measure `https://usemagpie.ai/docs/zh/contributors` and `?all=1`
with the same probe via a remote-page variant of the harness (the probe must
be installed at document-start — for a remote page this needs a browser
extension/CDP/BiDi preload route, not a local serve injection). If that is
not achievable with the available Selenium/Firefox combination, declare it
a LIMITATION rather than substituting a local page.
