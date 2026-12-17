# Firefox contributors-page research (end-to-end, `ff-research/end-to-end`)

Reconstructs the historical Chinese contributors page
(`/docs/zh/contributors`) across upstream `yetone/magpie` revisions,
audits the production page-generation chain, measures each revision in a
clean Firefox 162 profile via a document-start rAF probe, and determines
whether a single first-bad commit exists. **No first-bad is assumed.**

**Lineage.** This branch is based on `ff-fix/measure-methodology`
(`967102a`, validated in run 49944020099), which fixed the run-49888891828
measurement defects (observer injected after load; watchdog after `get()`;
`maxRafGap` setTimeout race). Run 49888891828's freeze verdicts are invalid;
its build-history findings remain usable. The corrected measurement path is
documented in `docs/methodology.md`。

## Documentation (start here)

- `docs/page-generation-architecture.md` — complete build/injection chain
  (two checkouts: fork host @`967102a` vs full page @`8d91dd01`).
- `docs/historical-analysis.md` — 6 key commits audited by actual diff
  (`5c5d09b289` is alias-only; `4aa95364` is Go-only).
- `docs/metrics.md` — precise metric definitions; firstRafDelay vs
  maxInterFrameGap; terminology; bisect preconditions.
- `docs/methodology.md` — document-start probe, watchdog, deviations,
  remaining gaps (C1–C8 controls, production page, profiler).
- `docs/data-provenance.md` / `docs/limitations.md` — snapshot scheme and
  explicit UNKNOWN register.
- `docs/causal-controls-design.md` — planned C1–C8 wall/replay contrasts.

## Tracks

**Track A — Historical reconstruction.** For each relevant revision, the
page is rebuilt from that revision's own source, build pipeline
(`credits-cli.mjs wall`), reachable release tags (filtered to those that
existed at the revision's date), and available data inputs. The
production-equivalent route `/docs/zh/contributors` (and `?all=1`) is
served and measured.

**Track B — Frozen-data renderer.** One frozen contributor-data snapshot
(generated once from the last pre-virtualization full-wall revision,
`4aa95364d7`) is reused across all compatible historical renderers. This
isolates renderer-only changes (DOM construction, CSS, layout, fonts, JS
execution, replay init, image handling) from data-volume growth.

## Harness files

- `serve.mjs` — version-independent local server reproducing `worker.js
  withWall` (injects `<lang>.html` or `<lang>-head.html` + `wall.json`).
- `serve_frozen.mjs` — Track B server: a revision's renderer + frozen data.
- `measure_firefox.py` — Firefox 162 measurement (Selenium + geckodriver,
  per-thread CPU via psutil, navigation timings, long tasks, rAF heartbeat).
- `validate_page.py` — page-structure validation (rejects 404 / empty wall;
  `--allow-absent` accepts a pre-wall revision; a wall page is valid even
  before the replay div was added).
- `collect_data.py` — builds the GitHub identity caches
  (`issueAuthors`/`commitAuthors`/`xAccounts`/`discordAccounts`) the wall
  build needs; token isolated to the collect job, never written to files.
- `seed_caches.py` — writes a `contributors.json` carrying those caches so
  `credits-cli.mjs wall` runs token-free AND complete (no one left out).
- `filter_tags.sh` — removes future-created tags from a historical build.
- `discover_commits.sh` — enumerates relevant commits + page fingerprints.
- `aggregate.py` / `bisect_run.py` / `summary.py` — result aggregation,
  bisect predicate, and the final report.
- `probe.mjs` — document-start rAF probe injected by the servers (installed
  before author scripts); `timeToFirstRaf` and inter-frame deltas are separate.
- `raf_metrics.py` — shared metric computation (single callback ⇒
  `maxInterFrameGap=null`, never the absolute timestamp).
- `analyze_diagnostic.py` — per-condition statistics for D1–D4 (cold/warm
  kept separate).
- `tests/` — 16 unit tests (rAF metrics, page validation, probe injection
  and behavior). Run: `python -m unittest discover -s ff-bisect/tests`.

## Running

Trigger `.github/workflows/ff-contributors-history-bisect.yml` manually
(`workflow_dispatch`) on this branch. It runs entirely on the fork and
needs no upstream write access. Inputs include `revisions_override` (exact
revisions), `repeats`, `commit_limit`, `max_parallel`, `gh_token_secret`,
`plugins_rev`. The document-start probe window/watchdog are fixed in the
workflow env (`FF_PROBE_WINDOW_MS=14000`, `FF_PROBE_QUIET_MS=3000`).

## Token-free complete build

The historical `credits-cli.mjs wall` resolves issue/PR authors, commit
authors, and X/Discord profiles from GitHub. In CI without a token these
queries fail and contributors are left out of the wall (measured 2748
people; the complete wall is 3574+). The workflow's `collect` job builds
the four identity caches with a fine-grained PAT (via the
`gh_token_secret` input), and the build jobs seed them into
`contributors.json` before running `wall` — the build then reuses every
cache entry and never needs the token. Verified: the token-free build of
the frozen-data revision produces 3577 people (full wall), matching the
local token build. This number is an outcome of a specific snapshot, not a
hard-coded constant (see `docs/data-provenance.md`).
