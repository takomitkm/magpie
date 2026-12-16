# Firefox contributors-page history bisect (experiment)

Reconstructs the historical Chinese contributors page
(`/docs/zh/contributors`) across upstream `yetone/magpie` revisions,
measures it in a clean Firefox 162 profile, and bisects the commit that
first introduced the severe rendering stall reported upstream.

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
local token build.

## Running

Trigger `.github/workflows/ff-contributors-history-bisect.yml` manually
(`workflow_dispatch`) on this branch. It runs entirely on the fork and
needs no upstream write access. Use `commit_limit` for a diagnostic run.
