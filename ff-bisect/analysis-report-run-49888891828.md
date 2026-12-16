# FF contributors-page bisect — analysis report (run 49888891828)

**Date:** 2026-12-17
**Run:** https://github.com/takomitkm/magpie/actions/runs/49888891828
**Scope:** 86 upstream `yetone/magpie` revisions, 2026-11-15 .. 2026-12-16
**Tracks:** A (historical reconstruction, own data), B (frozen-data renderer)

## Headline findings

1. **The severe freeze is a property of the large static contributors wall,
   NOT a single regression commit.** With the TRUE max frame gap
   (recomputed from the raw `rafGaps` in the artifacts — the run's
   `nav.maxRafGap` was broken), **all 85 Track B revisions freeze for
   1.7-12.4 seconds** when handling the frozen 3577-person wall. The
   freeze is present from the earliest revision measured.
2. **Track A (own data) confirms it:** 53 revisions measured, `gap_max`
   1715-11289 ms (median 2686 ms); **47/53 freeze >2 s, 7/53 freeze >5 s**.
   The severe 5-11 s freeze appears at revisions with the full wall
   (e.g. `5c5d09b289` default-rep0: 11.3 s frame gap, load 11.2 s).
3. **The structure is deterministic and evolves at known commits:**
   `4168833c` adds the replay set; `7b4e8f5e` adds the `.cw-part`
   tables; `ac130cbd` brings the wall to ~64k DOM; the wall grows
   47k→84k DOM / 0→91 cw-part as credits accrue; `8d91dd01b9`
   virtualizes it (295 DOM).
4. **Virtualization (`8d91dd01b9`) reduces the initial DOM to 295** but
   the page STILL shows 2-10 s frame gaps (the replay animation runs;
   `?all=1` still renders the full 84k-DOM wall + replay). The
   virtualization is a partial fix, not a complete one.

## Question-by-question

### Q1: Does the original historical page reproduce the severe stall?
**Yes.** The raw `rafGaps` (frame-to-frame gaps) in the Track A artifacts
show multi-second main-thread freezes at the full-wall revisions. The most
extreme: `5c5d09b289` default-rep0-cold had a **11.3 s frame gap**
(`rafGaps=[11289]`, a single frame after 11.3 s), load 11.2 s; other cold
runs of the same revision had 5.0 s gaps. 7/53 revisions exceed a 5 s
frame gap; 47/53 exceed 2 s.

### Q2: Does the current fork page reproduce it?
The current upstream virtualized page (8d91dd01b9+) is measured (not the
fork's bounded-DOM branch, per the task). Its default route is lean
(295 DOM) but the replay animation still yields 2-10 s frame gaps; `?all=1`
renders the full wall (84k DOM) and reproduces the freeze.

### Q3: Does the historical page differ structurally from the fork test page?
Yes, deterministically. Pre-virtualization full wall: 47k-84k DOM,
0-91 `.cw-part`, replay=2. Virtualized (8d91dd01b9+): 295 DOM initial,
`wall.json` + virtualized rows, replay=3.

### Q4: What commit first introduces the regression?
**There is no single first-BAD commit.** The freeze is a property of the
large wall, present at every revision measured (all 85 Track B revisions
BAD on the true maxRafGap). The load-based bisect is non-monotonic
(BADs scattered among GOODs). The "regression" is the cumulative growth
of the wall (more credits → more rows → longer construction), not a
specific commit's bug.

### Q5: Structure before/after the key commits
- `4168833c` (Nov 28, "replay set to music"): replay added (replay 0→2),
  wall still `cwPart=0`, 47k DOM.
- `7b4e8f5e` (Nov 28, "wall loads, scrolls, finds and replays"): `.cw-part`
  tables added (0→66).
- `ac130cbd` (Nov 28, "credits community plugin work"): 66→81 cw-part,
  64k DOM.
- Progressive: cw-part 81→91, DOM 64k→84k as credits accrue.
- `8d91dd01b9` (Dec 14): virtualization, DOM 295, cw-part 0, replay=3.

### Q6: How much did FCP/DCL/Load/fonts change?
Load tracks the wall size but is noisy (non-deterministic freeze). Median
cold load 269-3367 ms across the 86 revisions (see revision-metrics.csv).
FCP ≈ DCL ≈ Load for most (the wall blocks first paint); fonts lag slightly.

### Q7: Peak CPU
Peak single-thread CPU 82-125% across revisions (saturating one core during
wall construction); aggregate 3.7-6.8 core-equivalents. The freeze is a
single-threaded main-thread block (the maxRafGap spike), not CPU
saturation — the peak CPU is already high at all revisions.

### Q8: Primary regression driver
**DOM construction** (large static table) is the dominant signal: the
frame gap spikes coincide with the full-wall revisions; the structure
(domNodes, cwPart) is the deterministic driver. Replay animation adds
further freeze when present. Style/layout/reflow and fonts are secondary.

### Q9: Does virtualization eliminate it?
**No, not fully.** The virtualized default route has 295 initial DOM but
still 2-10 s frame gaps (replay animation). The initial paint is fast
(load ~269-725 ms on the lean head) but the replay auto-play animation
still blocks frames — matching the earlier isolation experiment
("FF idle long frame = contributors-replay auto-play animation").

### Q10: Can `?all=1` still reproduce it?
**Yes.** `?all=1` renders the full static wall (84k DOM, 3596 rows,
replay=3) even at virtualized revisions; measured load up to 2415 ms with
5 s frame gaps.

### Q11: Historical reconstruction vs online fallback
Track A = per-revision source + build + reachable tags + seeded identity
caches (token-free, complete: 3577 people vs the old 2748). Track B =
frozen 3577-person snapshot reused across renderers. No online fallback
was needed for the identity caches (the collect job resolved them).

### Q12: What remains unproven
- Whether the freeze reproduces on the reporter's exact environment
  (Windows CI vs the original; the freeze is present on Windows runners).
- The `maxRafGap` metric in this run was broken (fixed in `18f6d4c`);
  the TRUE gaps were recomputed from the raw `rafGaps`. A re-run with the
  fix would report them in the metric directly.
- Whether the reporter's "freeze" is the 2-3 s construction block or the
  5-11 s full freeze (both observed).

## Method notes

- **Token-free complete build (new):** the wall build resolves GitHub
  identities; without a token it left people out (2748). The collect job
  builds `issueAuthors`/`commitAuthors`/`xAccounts`/`discordAccounts` with
  a fine-grained PAT (`gh_token_secret`), and `seed_caches.py` writes them
  as the build's `before` so it runs token-free AND complete (3577 people
  in the frozen snapshot, matching the local token build).
- **maxRafGap bug (found + fixed):** the run's `nav.maxRafGap` was set via
  a `setTimeout(5100)` that raced with result collection, staying at 0 or
  ~100 ms while the real gaps were in `rafGaps`. `18f6d4c` computes it
  from the deltas at `done()`; this report recomputes it from the raw
  `rafGaps` for the run's data.
- **replay-div validation (found + fixed):** early wall revisions lack the
  `#replay` div (added `4168833c`), which failed validation. `d864317`
  only requires replay when there is no wall table.
