#!/usr/bin/env bash
# Discover upstream commits relevant to the contributors page in a date
# window, compute page fingerprints, and emit the commit index + unique
# page-revision list.
#
# Usage: discover_commits.sh <repo> <start> <end> <outdir>
#   repo: path to full-history clone of yetone/magpie (fetch-depth 0)
#   start/end: YYYY-MM-DD (inclusive), e.g. 2026-11-15 2026-12-16
#   outdir: directory for commit-index.csv, page-revisions.txt, rel_shas.txt
#
# Outputs:
#   commit-index.csv: commit|author_date|committer_date|subject|fingerprint|touches_page
#   page-revisions.txt: unique page-relevant revisions (by fingerprint), one SHA per line
#   rel_shas.txt: SHAs of commits touching the page-relevant paths (for C/C^1 pairs)
#
# A page fingerprint = hash of the blob SHAs of the contributors-page files
# at a revision. It only changes when one of those files changes, so
# non-touching commits inherit the fingerprint of the previous touching
# commit — which keeps this fast (only ~87 commits are fingerprinted, not
# all ~4,100 in the window).

set -euo pipefail

REPO="$1"
START="$2"
END="$3"
OUT="$4"
# Resolve OUT to absolute before cd-ing into REPO: the outputs are written
# via "$OUT/..." after the cd, so a relative OUT would be resolved under
# REPO's cwd and the writes would fail (dir not created there).
OUT="$(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")"
mkdir -p "$OUT"

# The contributors-page-relevant paths.
PATHS=(
  site/credits.mjs site/credits-cli.mjs site/worker.js site/wrangler.jsonc
  site/public/docs.css site/public/docs.js site/public/wall.js
  site/public/contributors-replay.js site/public/contributors-music.js
  site/public/docs/zh/contributors.html site/public/docs/contributors.html
  site/public/docs/ja/contributors.html site/public/cards.js site/public/card.js
  site/contributors-aliases.txt site/contributors-exclude.txt site/contributors-same.txt site/contributors-x.txt
)

cd "$REPO"

# First-parent commits in the window, oldest first, with author + committer
# dates (both in ISO, timezone preserved).
git log --first-parent --reverse \
  --since="${START} 00:00:00 +0800" --until="${END} 23:59:59 +0800" \
  --format='%H|%ai|%ci|%s' origin/main > "$OUT/window_commits.txt"

# Commits touching the relevant paths.
git log --first-parent --reverse \
  --since="${START} 00:00:00 +0800" --until="${END} 23:59:59 +0800" \
  --format='%H|%ai|%ci|%s' origin/main -- "${PATHS[@]}" > "$OUT/rel_commits.txt"

# Fast fingerprint (blob SHAs only; no content reads).
fingerprint() {
  local rev="$1"
  local h m
  h=$(git ls-tree "$rev" "${PATHS[@]}" 2>/dev/null | awk '{print $3}' | sha256sum | cut -c1-16)
  m=$(git ls-tree "$rev" "${PATHS[@]}" 2>/dev/null | awk '{print $1":"$2}' | sha256sum | cut -c1-16)
  echo "${h}${m}"
}

# Build a map of touching-commit SHA -> fingerprint. Only these need real
# computation; non-touching commits inherit the last one.
declare -A FP
while IFS='|' read -r sha adate cdate subject; do
  fp=$(fingerprint "$sha")
  FP["$sha"]="$fp"
done < "$OUT/rel_commits.txt"

# The first fingerprint: the commit just before the window (the window's
# earliest relevant state). Use the first window commit's parent.
FIRST_SHA=$(head -1 "$OUT/window_commits.txt" | cut -d'|' -f1)
FIRST_PARENT=$(git rev-parse "$FIRST_SHA^" 2>/dev/null || echo "$FIRST_SHA")
FP[__start__]=$(fingerprint "$FIRST_PARENT")

# Now walk the window commits in order, assigning fingerprints.
echo "commit|author_date|committer_date|subject|fingerprint|touches_page" > "$OUT/commit-index.csv"
current_fp="${FP[__start__]:-}"
declare -A IS_TOUCHING
while IFS='|' read -r sha adate cdate subject; do
  IS_TOUCHING["$sha"]=1
done < "$OUT/rel_commits.txt"

while IFS='|' read -r sha adate cdate subject; do
  if [ -n "${FP[$sha]:-}" ]; then
    current_fp="${FP[$sha]}"
  fi
  touch_flag=$([ -n "${IS_TOUCHING[$sha]:-}" ] && echo yes || echo no)
  echo "$sha|$adate|$cdate|$subject|$current_fp|$touch_flag" >> "$OUT/commit-index.csv"
done < "$OUT/window_commits.txt"

# Unique page-relevant revisions (those touching page paths, deduped by fingerprint).
# Keep the FIRST commit of each unique fingerprint among touching commits, in
# CHRONOLOGICAL order (the commit-index walk is oldest-first). Using sort -u
# on the fingerprint would reorder by hash string, breaking the bisect.
awk -F'|' '$6=="yes" && !seen[$5]++ {print $1}' "$OUT/commit-index.csv" > "$OUT/page-revisions.txt"
awk -F'|' '$6=="yes"{print $1}' "$OUT/commit-index.csv" > "$OUT/rel_shas.txt"

echo "discover: window_commits=$(wc -l < "$OUT/window_commits.txt") rel_commits=$(wc -l < "$OUT/rel_commits.txt") unique_page_revisions=$(wc -l < "$OUT/page-revisions.txt")"
