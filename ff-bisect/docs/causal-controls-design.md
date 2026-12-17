# Causal-control experiment design (C1–C8)

Status: **FLAGS IMPLEMENTED + UNIT-TESTED (9 checks); C1–C8 BROWSER RUN NOT YET DONE.** These are test-only interventions on the serving harness, not features of the production page. They must be reported separately from production behavior.
separately from production behavior.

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
