#!/usr/bin/env bash
# Filter release tags in a clone to only those valid at a snapshot commit C.
#
# The credits-cli.mjs generator reads tags via
#   git log --topo-order --reverse --decorate-refs=refs/tags/v* HEAD
# which decorates tags by REACHABILITY from HEAD, not by date. A tag that
# was created AFTER commit C but points at an ancestor of C would therefore
# appear in a historical build and contaminate it (assigning commits to a
# release version that did not exist at C's date).
#
# This script removes such contamination:
#   - annotated tags (objecttype=tag): keep only those whose tagger date is
#     <= C's committer date. Future-created annotated tags are deleted.
#   - lightweight tags (objecttype=commit): no tagger date is available.
#     They are kept (reachability is the only available proxy) but recorded
#     in the provenance file as "creation time cannot be established".
#
# Run inside a THROWAWAY clone/worktree for the revision under test; the
# deletion is destructive and not intended to be reverted.
#
# Usage: filter_tags.sh <C> <provenance.json>
#   C: the snapshot commit (must be an ancestor of HEAD, usually == HEAD)
#   provenance.json: JSON file to append the tag filtering record to
#
# Exit 0 on success.

set -euo pipefail

C="$1"
PROV="$2"
CDATE=$(git log -1 --format='%ct' "$C")

# Annotated tags pointing at commits reachable from C but created after C.
# These are the contamination. Delete them.
CONTAMINATED=0
LIGHTWEIGHT_UNKNOWABLE=0

# Build the list of tags reachable from C (single rev-walk).
git tag --merged "$C" > /tmp/tags_merged_$$.txt 2>/dev/null || true

# For each annotated tag reachable from C, check tagger date.
# for-each-ref gives (name|type|taggerdate). Only reachable ones matter, but
# since --decorate-refs only decorates commits in the traversed range, tags
# NOT reachable from C never appear. So we only need to inspect reachable ones.
DELETED=()
while IFS='|' read -r name type tdate; do
  if [ "$type" = "tag" ]; then
    if [ -n "$tdate" ] && [ "$tdate" -gt "$CDATE" ]; then
      # Annotated tag created after C, pointing at an ancestor of C.
      git update-ref -d "refs/tags/$name" 2>/dev/null || true
      DELETED+=("$name")
      CONTAMINATED=$((CONTAMINATED + 1))
    elif [ -z "$tdate" ]; then
      # Annotated tag with no tagger date (unusual); record, keep.
      :
    fi
  fi
done < <(git for-each-ref refs/tags/v* --format='%(refname:short)|%(objecttype)|%(taggerdate:unix)' | awk -F'|' 'NR==FNR{reach[$1]=1; next} reach[$1]{print} ' /tmp/tags_merged_$$.txt -)

# Lightweight tags reachable from C: no creation date available.
LIGHTWEIGHT_REACH=0
while IFS='|' read -r name type tdate; do
  if [ "$type" = "commit" ]; then
    LIGHTWEIGHT_REACH=$((LIGHTWEIGHT_REACH + 1))
  fi
done < <(git for-each-ref refs/tags/v* --format='%(refname:short)|%(objecttype)|%(taggerdate:unix)' | awk -F'|' 'NR==FNR{reach[$1]=1; next} reach[$1]{print} ' /tmp/tags_merged_$$.txt -)

rm -f /tmp/tags_merged_$$.txt

# Record provenance (append to JSON array-ish; caller wraps).
DELETED_JSON=$(printf '%s\n' "${DELETED[@]}" | python3 -c 'import json,sys; print(json.dumps([l.strip() for l in sys.stdin if l.strip()]))' 2>/dev/null || printf '[]')

cat > "$PROV" <<EOF
{
  "snapshot": "$C",
  "snapshot_date_unix": $CDATE,
  "annotated_tags_deleted_contamination": $CONTAMINATED,
  "deleted_annotated_tags": $DELETED_JSON,
  "lightweight_tags_reachable_undated": $LIGHTWEIGHT_REACH,
  "note": "Annotated tags created after the snapshot date and pointing at a reachable commit were deleted. Lightweight tags have no creation date; reachability is used as the only available proxy and recorded here."
}
EOF

echo "filter_tags: C=$C deleted=$CONTAMINATED annotated-contamination lightweight-undated=$LIGHTWEIGHT_REACH"
