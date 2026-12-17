# Data provenance & reproducible snapshot scheme (ff-bisect)

Status: **design + partial implementation**. Facts below are drawn from the
harness source on branch `ff-research/end-to-end`; anything not verified is
marked `UNKNOWN`. This document must be reconciled with the source audit in
`page-generation-architecture.md` before the final report is written.

## 1. Why data must be frozen separately from source

A historical page is a function of (renderer source, data inputs). Two
revisions with identical renderer code can produce different walls if the
data inputs (Git history, tags, plugins, npm metadata, identity lookups) come
from "now" instead of the snapshot. The experiment therefore fixes them
separately:

- **Track A**: revision's own renderer + audited data snapshot.
- **Track B**: one frozen data snapshot + each revision's renderer.

Track A / Track B results are never merged into one sequence.

## 2. Current implementation (verified from harness source)

`ff-bisect/harness/collect_data.py` (token isolated to the collect job):

- Clones `magpie-community/plugins` **bare**, optionally pinned to
  `--plugins-rev` (workflow default pins
  `62149879d51f284f5a4d8228bd26bdf12beb89ac`). If the pinned rev is missing
  it logs a WARNING and falls back to main head — that fallback must be
  treated as a non-reproducible run.
- Enumerates commit authors (magpie + plugins), refs, unlinked authors, then
  queries GitHub GraphQL for issue authors, commit authors and public
  X/Discord profile links.
- Writes `cache.json` (sorted keys, UTF-8) + `cache.sha256`, and
  `manifest.json` with:
  - `generated` (UTC), `magpie_revision`, `plugins_revision`,
    `plugins_rev_pinned`
  - `counts`: commits/refs/unlinked/issue/commit/x/discord counts, plus
    `issue_authors_resolved` / `issue_authors_unresolved`
  - `requests`, `rate_limit_last`, `elapsed_s`, `token_used`
  - **new in this branch** `coverage`: for issue authors, commit authors and
    profile logins — the full `expected` key set plus explicit
    `resolved_keys` / `unavailable_keys`. This makes "queried but not found"
    distinguishable from "never queried" (task 4.2 items 5–6).
- Token contract: read only from `$GITHUB_CREDENTIALS` in the collect job;
  build jobs never receive it. The workflow uploads only the cache artifact;
  a "Verify no token leaked into the artifact" step exists.

`ff-bisect/harness/seed_caches.py` writes a `contributors.json` carrying the
four caches as the build's `before` map, with `_cacheSha256` provenance, so
`credits-cli.mjs wall` runs token-free AND complete.

`collect_data.py` + seeding were validated by run 49888891828: collect
resolved 6900 issueAuthors / 293 commitAuthors / 155 xAccounts / 5 discord;
the frozen snapshot had 3577 people (vs 2748 with no caches).

## 3. Known gaps (must be closed or explicitly declared LIMITATION)

| Requirement (task 4.x) | Status | Evidence / next step |
|---|---|---|
| Plugins **main** commit pinned | DONE | `--plugins-rev` + workflow default. |
| Plugins **dist** branch commit pinned | **UNKNOWN** — collector has no dist handling; see source audit for whether `credits.mjs` reads dist. If it does, add a dist mirror to the snapshot. |
| npm Registry metadata snapshot (version, publish time, gitHead) | **UNKNOWN** — no npm snapshot in harness. Must be added if the source audit confirms `credits.mjs` queries npm. |
| Identity config files (aliases/same/x/exclude) SHA-256 | **NOT YET** — add to snapshot manifest and checksum manifest. |
| All input JSON + generated outputs SHA-256 | PARTIAL — `cache.sha256` only. Add a `checksums.sha256` covering every snapshot input and every generated artifact. |
| Repeated-build determinism (two identical builds) | **NOT YET** — add a `--verify-repeat` build job that rebuilds and compares SHA-256 of contributors.json/replay.json/wall.json/en|zh|ja HTML. Normalize only the `generated` timestamp field; never delete real content to force a hash match. |
| "3577 people" treated as hard-coded truth | **AVOIDED** — final report must derive the number from the snapshot + build and state unresolved counts from `coverage`, not hard-code it. |

## 4. Proposed immutable snapshot layout

```
ff-bisect/data/snapshots/snapshot-<id>/
  manifest.json            # source/rev, plugins main+dist rev, npm query time, counts, coverage, SHA of everything
  magpie-source.json       # rev, commit/author date, checkout URL
  plugins-source.json      # main rev, dist rev
  npm/                     # raw registry metadata per package (version, time, gitHead)
  github/
    issue-authors.json     # from cache.json (split for readability)
    commit-authors.json
    x-accounts.json
    discord-accounts.json
  identity/
    aliases.txt  same.txt  x.txt  exclude.txt   # byte-for-byte from the revision
  contributors.json        # generated wall data (SHA recorded)
  replay.json
  checksums.sha256         # every file above + generated outputs
```

`snapshot-<id>` is content-addressed by the SHA-256 of `manifest.json` minus
its own generated timestamp (or by `cache.sha256` + source revs). Once
published, files are never edited; a correction creates a new snapshot id.

## 5. Token safety (non-negotiable)

- PAT exists only as a GitHub Actions secret; injected only into the collect
  job step via `$GITHUB_CREDENTIALS`.
- No build job, no historical-code checkout, and no artifact may receive a
  token with extra permissions (task 4.2 "不得让执行历史代码的任务拿到拥有额外权限的 PAT").
- Workflow step "Verify no token leaked into the artifact" must scan the
  uploaded cache/manifest for token-shaped strings and fail the job on hit.
- Report uses only counts and SHA-256; never prints the token.

## 6. Reproduction recipe (to be finalized after source audit)

1. Resolve upstream/fork HEADs and record UTC + full SHAs.
2. Build snapshot per §4; verify `checksums.sha256`.
3. For each revision: checkout full SHA → apply identity config from the
   revision (or record absence) → seed caches → run `credits-cli.mjs wall`
   with fixed inputs → verify output files + counts + SHA (never trust exit 0).
4. Repeat step 3 identically a second time; compare hashes (`generated`
   normalized) and record any non-determinism.
5. Serve via the validated harness (`serve.mjs` / `serve_frozen.mjs`) and
   measure; intermediate page state (`present` / `page_absent` /
   `build_failed` / `incomplete_data`) is recorded per revision, never
   inferred from a browser result.

`UNKNOWN` items in §3 must be resolved against the real source before this
recipe can be called complete.
