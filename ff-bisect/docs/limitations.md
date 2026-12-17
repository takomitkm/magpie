# Limitations & unresolved questions (ff-bisect)

This file is maintained throughout the experiment. An item here means the
evidence does NOT yet support a claim; it must not be silently upgraded to a
conclusion in the final report.

## Measurement methodology
- **BiDi `script.addPreloadScript` not used for the measured pages.** The task
  prefers WebDriver BiDi preload. This harness injects the probe via the
  serving harness (`serve.mjs`/`serve_frozen.mjs`) right after `<head>`, which
  was validated to run at document-start before author scripts
  (`test_probe_inject.mjs`, validation run 49944020099). This is a documented
  alternative, not BiDi. It DOES cover locally served pages only.
- **BiDi preload on the real production page: ATTEMPTED, DID NOT WORK.**
  Tested locally (2026-12-17) with selenium 4.55 + Firefox 162.0.1 +
  geckodriver 0.37.1: selenium's own `bidi_connection()` is CDP-only and
  explicitly rejects Firefox; a raw websocket BiDi connection to
  `webSocketUrl` (with `MOZ_REMOTE_ALLOW_SYSTEM_ACCESS=1`, Origin suppressed)
  let `script.addPreloadScript` REGISTER successfully but the sentinel NEVER
  executed on subsequent navigations (controlled page: author script ran,
  preload did not; global and explicit-context registration both failed).
  `harness/measure_production_bidi.py` is kept as a documented attempt with a
  hard validity gate (`instrumentationValid=false` ⇒ discard). **The real
  production page (usemagpie.ai) was therefore NOT measured with a proven
  document-start probe.** A WebExtension `document_start` content script is
  the remaining alternative but was not completed (Firefox's unsigned-
  extension restrictions make temporary loading non-trivial). This is a
  LIMITATION, not a substitute result.
- **Per-run `preloadInstalled`/`preloadExecuted`/`observerVersion`/
  `instrumentationValid` fields** are not yet emitted by every run. The
  probe tests prove the mechanism; the per-run attestation fields remain a
  gap to close before claiming "every sample valid".
- **rAF callback gap ≠ visual frame gap.** No Firefox Profiler / ETW /
  compositor-frame evidence is collected in the standard jobs. Claims about
  "no frame presented" are not supported by rAF data alone.
- **Long Tasks on FF162 unreliable.** PerformanceObserver accepts `longtask`
  but delivered 0 entries during 5 s freezes (run 49944020099). Treat as
  UNKNOWN, never "no long tasks".
- **CPU thread roles unknown.** psutil gives process/per-thread CPU but no
  Gecko main-thread identity. Root-cause attribution to DOM/Style/Layout/
  Paint requires a profiler sample; not collected in the standard matrix.
- **C1–C8 replay/wall controls: run LOCALLY only** (8 conditions × 5 cold
  profiles on one desktop machine; not in CI). Results in
  `docs/causal-controls-design.md`. Caveats: batch order not randomized;
  between-batch variance on the same URL was larger than the wall effect; a
  fixed ~200–220 ms gap of UNKNOWN source dominated `maxFrameStall` in every
  condition (so attribution used `firstRaf`). **No real production-page
  measurement** (task 9.1): BiDi preload failed — see above. These are
  reported as limitations, not as produced results.
- **Local serving harness vs upstream Worker output not byte-compared.** The
  task asks to compare `serve.mjs` output against the real Cloudflare Worker
  `withWall()` output; the harness mirrors the routing/injection logic and was
  validated by structure checks + tests, but no byte-level differential
  against the deployed Worker exists. UNKNOWN whether any header/body detail
  differs.

## Data provenance
- **Plugins dist branch commit and npm registry metadata** not pinned in the
  current collector (see `data-provenance.md` §3). If the revision's
  `credits.mjs` reads them, historical builds are NOT fully reproducible.
- **Identity config SHA-256** and **repeat-build determinism** checks not yet
  implemented.
- **"3577 people"** is an outcome of a specific snapshot/build, not a
  constant; the final report must derive it from the manifest + coverage.

## Architecture
- See `page-generation-architecture.md` §13: Node version, npm versions,
  `?all=1` cache separation, replay background-tab behavior, and the
  current upstream HEAD vs the bisected revisions are UNKNOWN / divergent.

## Historical attribution
- **No GOOD baseline**: all measured pre-virtualization full-wall revisions
  show stalls; the "regression" is cumulative wall growth + variance, not a
  single first-bad commit. Do not report a first-bad.
- **5c5d09b289** is a FULL SHA `5c5d09b289c9947c9ba4398e47afc4a4eff44afd`
  whose diff is a one-line alias change; the "extreme first-callback report"
  for it comes from earlier measurement data (old harness, invalid), not from
  the commit itself. The freeze at that revision is a wall property.
- Commit-level claims from upstream messages (e.g. 8d91dd01's "82364 DOM
  nodes", "2332→3 canvases") must be labeled as upstream-reported and
  independently verified only where the diff/probe data support them.

## Environment
- GitHub Actions `windows-latest` hardware is not fixed (CPU model varies).
  Per-run environment is recorded but cross-run comparisons carry variance.
- Local rebuild not attempted: `site/node_modules` absent and silent installs
  are prohibited without approval. Local Firefox 162.0.1 + geckodriver
  0.37.1 + selenium 4.55.0 are available for measuring already-built pages.

## Process
- Run 49888891828's freeze verdicts are invalid (observer after load,
  watchdog after get, maxRafGap race). Its build-history findings remain
  usable. All final claims must use the corrected probe (runs 49944020099 /
  49960540172) or later.
