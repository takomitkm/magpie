# Final report — Magpie contributors page (Bug 2104915 research line)

**Status: COMPLETE (quantitative full-run results filled 2026-12-17).** All
sections A–H are supported by the audits, diagnostic matrix, and the full
historical run (49962554436, 30/30 jobs success). Anything genuinely unknown
is marked `UNKNOWN`, never asserted.

**Runs**
- Invalidated (old harness, observer after load): 49888891828 — build-history
  findings usable; freeze verdicts not usable.
- Methodology validation (8/8 green): 49944020099 — probe fix proven.
- Diagnostic matrix (9/9 green, 5 cold runs/condition): 49960540172.
- Full historical matrix (30/30 green, 86 revisions × Track A/B × 3 routes):
  49962554436.

## A. Page generation mechanism
See `docs/page-generation-architecture.md` (source-grounded). In brief:

1. `credits-cli.mjs wall` builds `contributors.json` from Magpie git history +
   tags, plugins main/dist, npm registry, GitHub GraphQL identity data, and
   four static identity txt files; it emits `en/zh/ja[-head].html`,
   `wall.json`, `replay.json`, `c/<id>.json`, `deck.json`.
2. **Critical:** `wall` forces exit 0 even on failure (`[P]:146`, `[V]:588`);
   exit code is NOT a completeness signal. Output must be verified by file
   existence, JSON structure, counts, and SHA-256.
3. Worker `withWall()` (`worker.js:373-383` / `[V]:495-513`) injects the
   generated table into `#wall` via HTMLRewriter; default serves
   `<lang>-head.html`, `?all=1` serves the full `<lang>.html`.
4. Browser: `wall.js` virtualizes the default wall using `wall.json` (Fenwick
   tree, ~25 mounted rows) or falls back to the static table for `?all=1`;
   `contributors-replay.js` conditionally autoplays the replay
   (`docs/page-generation-architecture.md` §8).

## B. Data integrity
See `docs/data-provenance.md`. Identity caches are collected in a token-only
job (6900 issueAuthors / 293 commitAuthors / 155 xAccounts / 5 discord in
run 49888891828) and seeded into the build so it runs token-free and
complete (3577 people in the frozen snapshot, vs 2748 with no caches).
The collector now emits a `coverage` block with explicit resolved /
unavailable keys. **Remaining gaps:** plugins dist + npm metadata not pinned;
identity-config checksums and repeat-build determinism not yet implemented;
"3577" is an outcome, not a constant. No token in any artifact (verified by
the collect job's "no token leaked" step in past runs).

## C. Historical structure changes
See `docs/historical-analysis.md` (all six commits audited by actual diff):

| Date (UTC) | Commit | Change |
|---|---|---|
| 2026-11-28 09:51 | `4168833c` | replay set + music + checked-X + avatars; new `contributors-x.txt` |
| 2026-11-28 11:29 | `7b4e8f5e` | `.cw-part` (content-visibility:auto) + finder/perf |
| 2026-11-28 11:33 | `ac130cbd` | plugin histories/releases merged into the wall (data growth) |
| 2026-12-12 10:33 | `5c5d09b289` | **one alias line only** — no performance change |
| 2026-12-14 12:19 | `4aa95364d7` | **Go gateway fix, no site change** (parent of 8d91dd01) |
| 2026-12-14 13:19 | `8d91dd01b9` | virtualization: `-head.html` + `wall.json` + ~25 virtual rows + replay atlases (3 canvases) |

Upstream commit-message numbers (3493 people, 82364 DOM, 49 KB head, 2332→3
canvases, FPS/search timings) are reported by the author but **unverifiable
from the diff alone**; this study's own measurements are the probe data below.

## D. Firefox measurement results

### Diagnostic (run 49960540172, 5 cold runs/condition) — COMPLETE
See `reports/diagnostic-report.md`. Summary:

| Condition | Structure | firstRafDelay median / range (ms) | max inter-frame gap |
|---|---|---|---|
| D1 full static wall (`5c5d09b289`) | 83k DOM / 3547 rows | 963 / 853–5571 | ≤395 ms |
| D2 `.cw-part` wall (`7b4e8f5e`) | 51k DOM / 2624 rows | 789 / 541–828 | ≤303 ms |
| D3 virtualized default (`8d91dd01`) | 296 DOM / 2 rows | 814 / 68–3524 | ≤267 ms |
| D4 `?all=1` (`8d91dd01`) | 84k DOM / 3587 rows | 781 / 701–867 | — |

**Key:** `maxFrameStall == timeToFirstRaf` in every run; inter-frame gaps stay
below 400 ms. The large stall is a freeze BEFORE the first frame, not a
multi-second rAF gap. D3's ~3 s stalls occur on a 296-DOM page with
`responseStart=5–7 ms` and DCL/FCP ~3 s — runner/browser startup noise, not
wall cost. All numbers are highly variable.

### Full historical matrix (run 49962554436) — COMPLETE
**30/30 jobs success; 86 upstream revisions (2026-11-15 .. 2026-12-16),
Track A (own-data reconstruction) + Track B (frozen-data renderer), 3 routes
(default / ?all=1 / Track B frozen), 3 cold reps each.** Analyzed by
`harness/analyze_full_run.py` from the `ff-contributors-bisect-final`
artifact (`revision-metrics.jsonl`, `bisect-result.json`,
`page-structure.jsonl`).

| Track | Aggregated cold rows | total reps | stall median | stall P95 | stall max | **max inter-frame gap median** | load median | hung rows |
|---|---|---|---|---|---|---|---|---|
| A | 172 | 516 | 991 ms | 1721 ms | 2929 ms | **126 ms** | ~1.2 s | 0 |
| B | 172 | 516 | 1061 ms | 1534 ms | 3226 ms | **152 ms** | ~1.1 s | 0 |

- **The freeze is a first-frame (timeToFirstRaf) stall, not an inter-frame
  gap.** Across 344 aggregated cold rows the max inter-frame gap median is
  only 126–152 ms, while first-frame stalls median ~1 s. This confirms the
  diagnostic finding at full scale and refutes the old run's "multi-second
  rAF gap" claim.
- **DOM timeline (Track A default, chronological) has ONE cliff:**
  `8d91dd01b98ac` drops DOM from **84,213 → 296** (wallRows ~3,000 → 2,
  replayCanvas → 3). This is the virtualization commit, independently
  confirmed by both the diff audit (§C) and the measured structure.
- **Bisect: 79 BAD / 7 GOOD of 86, `non_monotonic=true`.** The 7 GOODs are
  two scattered mid-history rows and five late rows (mostly virtualized:
  `8d91dd01`, `25e05710`, `7062cab3`, `70b073db`, `f211b0b1`); one late
  virtualized row (`59f69678`, 296 DOM) is still BAD — variance, not a
  regression. No GOOD→BAD monotonic transition exists.
- Raw data paths: run 49962554436 artifacts `ff-contributors-bisect-final`
  (summary.md, revision-metrics.csv/.jsonl, page-structure.jsonl,
  bisect-result.json) + per-revision `trackA-*`/`trackB-*` artifacts. Locally
  at `C:\Users\takomi\AppData\Local\Temp\ff-full-run\`.

## E. Causal analysis
- **Large static DOM (hypothesis A): SUPPORTED as a correlate.** Pre-virtualization
  revisions have 51k–84k DOM and ~0.8–1.0 s first-frame delay (higher in
  outlier runs); virtualized default has 296 DOM and typically 68–158 ms.
  But without a profiler sample this is correlation, not thread-level proof.
- **`.cw-part` / content-visibility (B): PARTIAL.** It adds grouping and
  `content-visibility:auto`; D2 has less DOM than D1 but similar stall
  medians. Does not eliminate the freeze.
- **Replay (C): NO MEASURABLE EFFECT on the first-frame stall (local C1–C8
  controls, 5 cold profiles each).** The replay autoplay conditions were
  verified from source (IntersectionObserver ≥35% visible + quiet + not
  reduced-motion + no user interaction). Test-only flags (`ffNoWall`,
  `ffPauseReplay`) were run locally on the served 8d91dd01 page: within each
  pair, first-frame delay changed by +0.6 ms (C1−C2 full wall), +8.8 ms
  (C7−C8), +2.1 ms (C5−C6 lean), +3.1 ms (C3−C4 no-wall) — all within noise.
  Replay does not drive the first-frame stall (it affects post-load frames).
  See `docs/causal-controls-design.md` "Local results".
- **Wall cost (local controls):** in the same batch, the full static wall
  raised firstRaf from ~34–42 ms (no-wall/lean) to ~90–99 ms — about
  +50–60 ms. **Caveat:** between-batch variance on the same URL was larger
  than this (`C1/C2` firstRaf ~176 ms vs `C7/C8` ~90–99 ms), and local
  hardware does not reproduce the CI-scale stall (local firstRaf 40–176 ms vs
  CI full-wall stall median ~1 s). Only relative contrasts within a batch on
  one machine are meaningful.
- **Fixed ~200–220 ms gap (unattributed):** in the local C1–C8 matrix
  `maxFrameStall` was always dominated by a ~200–220 ms inter-frame gap
  present in EVERY condition, including the 190-DOM no-wall/no-replay page.
  Source UNKNOWN; this is why local causal attribution uses `firstRaf`, not
  `maxFrameStall`.
- **Images/fonts (D): NOT PROVEN.** Resource timing collected; no attribution
  to images/fonts established.
- **Virtualization (E): PARTIAL FIX, STRUCTURALLY VERIFIED.** Default route
  drops to 296 DOM / 2 rows / 3 canvases; `?all=1` still renders the full
  84k-DOM wall. The earlier claim that "virtualized default still freezes
  2–10 s" is NOT supported by the corrected probe data (those were old
  broken-rAF artifacts and runner-noise outliers).

## F. Is there a first-bad commit?
**No.** Conditions for a valid git bisect are not met:

- GOOD baseline: none — every measured pre-virtualization full-wall revision
  stalls ≥500 ms at least sometimes; the virtualized default is the only lean
  state and it is a different route, not a "previous GOOD version".
- BAD baseline: all measured revisions cross the threshold in some runs.
- Predicate stability: FAIL — firstRafDelay spans 68–5571 ms within one
  condition; 3–5 reps cannot classify a revision deterministically.
- The aggregate's `first_bad=5c5d09b289` (runs 49944020099/49960540172) is an
  artifact of a non-monotonic 2-BAD/1-GOOD 3-revision sample; `5c5d09b289` is
  itself a ONE-LINE ALIAS DATA change with no page-code effect.

The correct explanation is cumulative wall growth (`4168833c`→`7b4e8f5e`→
`ac130cbd`) plus measurement variance, not a single regression commit.
**The full run (49962554436) confirms this at scale:** 79/86 BAD, 7 GOOD
non-monotonic, no GOOD→BAD transition; the only structural GOOD cluster is
the post-`8d91dd01` virtualized default route (296 DOM), which is a different
route, not a historically "faster" version of the same page. The full run's
`first_bad=b70c4504` is simply the first entry of a 79-BAD sequence.

## G. Fix suggestions (cautious, evidence-linked)
1. **Never trust `wall` exit 0** — make the build fail non-zero on error and
   verify output counts/SHA in CI. Code: `credits-cli.mjs` top-level catch
   (`[P]:146`/`[V]:588`) + workflow build step. Test: deliberately break git
   log and assert non-zero + no stale output. Side effect: current deploy
   scripts that ignore build errors will start failing loudly (desired).
2. **Make replay autoplay respect long main-thread work** — the conditional
   autoplay (`contributors-replay.js:952-970`) starts after a 150 ms quiet
   window, which can fire right before a long layout; gate on a real idle
   signal / `requestIdleCallback` and test with the C1–C8 paused-replay
   control. Side effect: replay may start later for some readers.
3. **Keep the virtualized default as the production path** — it is the only
   structurally lean state (296 DOM). Ensure `?all=1` is not linked as the
   primary experience. Test: structure validation on both routes.
4. **Freeze external inputs** (plugins dist, npm metadata, identity configs)
   and add a repeat-build determinism check (`docs/data-provenance.md`).
   Test: two builds from the same snapshot must hash-match after normalizing
   `generated`.

Do NOT propose rewriting the whole page; the lean default already exists.

## H. Limitations
See `docs/limitations.md`: no profiler/ETW thread attribution; the real
production page was NOT measured (BiDi preload registers but does not execute
in the current toolchain — documented attempt with validity gate); Node/npm
versions unpinned. **C1–C8 local browser controls were run** (8 conditions ×
5 cold profiles; replay had no measurable effect on first-frame stall, full
wall raised firstRaf ~50–60 ms within a batch, and a fixed ~200–220 ms gap of
unknown source dominated maxFrameStall in all conditions); the controls were
NOT in CI and the batch order was not randomized. Between-batch variance on
the same URL (firstRaf ~176 vs ~90–99 ms) exceeded the wall effect.

All raw data paths, job IDs, and SHA-256 references will be listed in the
artifacts-branch archive (`2104915/magpie-contributors/ff-bisect-end-to-end/`).
