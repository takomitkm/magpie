# Historical commit audit (ff-bisect)

Do NOT trust commit messages alone. Each commit below was audited by its
actual diff in a local clone of upstream `yetone/magpie`
(`S:/apps/llm/agentwork/.tmp/magpie-upstream`; gateway blobs from
`magpie-dec12`). The six SHAs are absent from the fork-harness object store
and were recovered from untracked discovery artifacts
(`diag-results/discovery/commit-index.csv`). All timestamps are UTC;
author date and commit date are distinguished.

## Summary table

| Short | Full SHA | Author date (UTC) | Type | Effect on contributors page |
|---|---|---|---|---|
| `4168833c` | `4168833ceefd8da384b6a45799c6e6be517f9011` | 2026-11-28 09:51:29 | code + data | Adds replay set, music, checked-X, avatars, `contributors-x.txt` |
| `7b4e8f5e` | `7b4e8f5e6e6d9d3c5e697d48be20a5ee045cfa7c` | 2026-11-28 11:29:36 | code | `.cw-part` grouping (`content-visibility:auto`), wall.js finder/perf |
| `ac130cbd` | `ac130cbd0af960cdb842ae8320c23218079ad010` | 2026-11-28 11:33:28 | code + build config | Plugin histories/releases merged into wall |
| `5c5d09b289` | `5c5d09b289c9947c9ba4398e47afc4a4eff44afd` | 2026-12-12 10:33:26 | **data-only** | One alias line; NO performance change |
| `4aa95364d7` | `4aa95364d7de49ac22d77f0ee40be149c19db13a` | 2026-12-14 12:19:17 | code (Go gateway) | **No site change**; only parent of 8d91dd01 |
| `8d91dd01b9` | `8d91dd01b98ac7121c3e60827da2546dac7557d8` | 2026-12-14 13:19:55 | code | Virtualization (`-head.html`, `wall.json`, virtual window), replay atlases |

## 1. `4168833c` — replay introduced
- 10 files, +1587/−14. `credits.mjs`: `checkedX()` (`:414`), `avatar()` (`:425`),
  `"replay"` PAGE_ID (`:440`), `cw-who` avatars (`:489`),
  `replay(people,tags)` (`:539`). `credits-cli.mjs:245,249,255` reads
  `contributors-x.txt`, derives release times, writes `replay.json`.
- New `contributors-replay.js` (563 lines, fetches replay.json at `:53`;
  124 BPM / 256 steps; one 48px offscreen canvas per avatar at `:170-174`),
  new `contributors-music.js` (227 lines, Web Audio only, silent until click),
  new `contributors-x.txt` (599 lines).
- CSS `:187-216` replay stage/HUD/controls; three HTML shells gain
  `<div id="replay" … hidden>` + replay script.
- **Code + data.** First revision where replay exists; pre-`4168833c` walls
  legitimately have no replay (validated by `d864317` in the harness).

## 2. `7b4e8f5e` — `.cw-part` / table grouping
- 11 files, +352/−93. `credits.mjs`: `PART=40`; single table → 40-row
  `<div class="cw-part" style="--h:…">` blocks with an estimated height.
- `docs.css:162-171`: `.cw-part { content-visibility:auto;
  contain-intrinsic-size:auto var(--h,4000px) }`, `.cw-drawn` override,
  `contain:strict` on replay stage (`:197`).
- `wall.js` finder rework for parts; `contributors-replay.js` uses 48px table
  images + `img.decode()`, IntersectionObservers pause offscreen layers.
- `worker.js` PostHog `blockSelector:"[data-no-record]"`.
- **Code** (no committed data). This is the `.cw-part` / content-visibility
  revision (Q7).

## 3. `ac130cbd` — plugin data pipeline
- 7 files, +391/−40. Adds plugin clone (`credits-cli.mjs:73-79`), npm
  registry versions/gitHead/publish time (`:101`), `pluginCommits(gitDir)`
  (`:133`), merges plugin commits into magpie commits (`:390-411`), writes
  `pluginsHead`/`plugins` to contributors.json. `credits.mjs` gains
  `MAGPIE`/`PLUGINS`, `parse(subject,repo)`, `pluginRelease()`, release
  ordering by publish time; `replay(people,tags,times)`.
- **Code + build config**; generated `contributors.json` is gitignored (no
  data blob committed). This is the main **data-volume growth** driver.

## 4. `5c5d09b289` — NOT a performance commit
- Full SHA `5c5d09b289c9947c9ba4398e47afc4a4eff44afd`, 2026-12-12 10:33:26
  UTC, subject `contributors: enocxzlw on X is cxzlw on GitHub`.
- **One file, one line** (`site/contributors-aliases.txt`):
  `+enocxzlw cxzlw  # said on X, 2026-12-12 …`.
- **Data-only.** There is NO "first-callback report" in the diff or message.
  The extreme 11.3 s first-callback in the earlier report is a MEASUREMENT of
  a later full-wall build with the OLD invalid harness, not something this
  commit introduced.
- Page state at this revision: full static `.cw-part` wall (`credits.mjs:565,
  693-706`), replay present (`docs/contributors.html:99`), no `renderWallHead`
  / `wall.json` / `?all=1` / virtual window. Exact row count UNKNOWN
  (contributors.json gitignored); bounds ~2.7–3.0k rows in that era.

## 5. `4aa95364d7` — pre-virtualization parent, Go-only
- Full SHA `4aa95364d7de49ac22d77f0ee40be149c19db13a`, 2026-12-14 12:19:17
  UTC. Subject: gateway accepted-size proxy HTML retry fix (#10191).
- 4 files, all `internal/gateway/*` + docs. **No `site/` files changed.**
- Its significance is purely: immediate parent of `8d91dd01`, and the
  revision used for the fork's frozen full-wall snapshot.

## 6. `8d91dd01b9` — virtualization
- Full SHA `8d91dd01b98ac7121c3e60827da2546dac7557d8`, 2026-12-14 13:19:55
  UTC. 15 files, +1415/−517.
- `credits.mjs`: `HEAD_ROWS=30` (`:566`), `renderWallHead()` (`:737-750`)
  first 30 rows + `data-wall="/contributors/wall.json"` + `?all=1` link;
  `wallData()` (`:758-793`) compact `{p,v,t,r}`. Full `renderWall()` kept for
  `?all=1`.
- `credits-cli.mjs` writes `-head.html` + `wall.json`; `worker.js:495-512`
  serves `-head.html` by default, full `.html` for `?all=1`.
- `wall.js` rewritten: `startVirtual()` (`:165`), Fenwick tree (`:233-270`),
  viewport window with `overscan=max(600,0.75*vh)` and a forced 26-row center
  window (`:380-404`), lazy `<details>` fetch, canonical hash landing, static
  fallback for `?all=1`.
- Replay: shared atlases (2048px, 42 cols = 1764 faces/atlas), exactly three
  stage canvases (`rp-fx`, `rp-layer`, histogram) vs one offscreen canvas per
  avatar before, face layer in DOM with transforms.
- **Claim verification** (upstream message vs diff):
  - "first 30 rows" — **VERIFIED** (`HEAD_ROWS=30`; browser test asserts 30).
  - "`wall.json`" — **VERIFIED** (generator + fetch path + preload).
  - "3493 contributors", "3.5 MB SSR", "82364 DOM", "49 KB head", "374 DOM",
    "2332→3 canvases", all FPS/search/theme numbers — **UNVERIFIABLE from
    diff alone** (commit-message assertions; no committed measurement). Only
    the design (one-canvas-per-avatar → 3 atlased canvases) is verified; the
    exact before-count 2332 is a runtime number.
  - "15–30 virtualized rows" — **partially supported**: ~25 in header
    comment, forced center window 26, but normal window is viewport-dependent
    with no hard 30 cap (test only asserts `0<mounted<80`).
- **Code** (plus generated sitemap metadata).

## Implications for the final report
1. No single "first-bad" commit: `4168833c`/`7b4e8f5e`/`ac130cbd` add replay,
   `.cw-part`, plugin-data growth in the same period; `5c5d09b289` and
   `4aa95364` are irrelevant to page performance. The freeze is a property of
   the growing full wall, present at every measured revision.
2. Distinguish upstream-reported numbers (cite commit message) from
   independently verified facts (cite diff/probe). Never present the former
   as this study's measurement.
3. Virtualization is a partial fix (lean default route; `?all=1` still full
   wall). Confirm against the corrected-probe diagnostic run before finalizing.
