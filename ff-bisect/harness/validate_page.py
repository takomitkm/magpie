#!/usr/bin/env python3
"""Validate a served contributors page against expected historical structure.

Reads the served HTML (from curl or a saved file), extracts structure facts,
and checks them against validation criteria. Used by the workflow to ensure a
page that loads fast is genuinely the expected historical page and not a 404,
empty wall, or missing replay.

Usage:
  validate_page.py --html <file> --json <out.json> [--require-wall] \
    [--name <label>] [--replay-canvas-min 0] [--rows-min 0]

Exits 0 if valid, 1 if validation fails, 2 on usage error.
"""

import argparse
import json
import re
import sys


def extract_wall_div(s):
    """Extract the full <div id="wall">...</div> by tracking div depth."""
    start = s.find('<div id="wall">')
    if start < 0:
        return None
    start = start + len('<div id="wall">')
    depth = 1
    i = start
    while i < len(s):
        nxt = s.find('<div', i)
        end = s.find('</div>', i)
        if end < 0:
            return s[start:]
        if nxt >= 0 and nxt < end:
            depth += 1
            i = nxt + 4
        else:
            depth -= 1
            i = end + 6
            if depth == 0:
                return s[start:end]
    return s[start:]


def extract(s):
    """Extract page structure facts from the served HTML."""
    wall = extract_wall_div(s)
    # Early static-wall revisions emit plain <tr> without an id; counting only
    # '<tr id=' reported 0 rows for a valid full wall. Count all <tr> inside
    # #wall, and keep the id-bearing count as a separate diagnostic field.
    wall_rows_all = len(re.findall(r"<tr\b", wall)) if wall else -1
    wall_rows_id = len(re.findall(r"<tr id=", wall)) if wall else -1
    virtualized = '.cw-list' in s or 'cw-list' in s
    return {
        "bytes": len(s.encode("utf-8")),
        "title": (re.search(r"<title>(.*?)</title>", s, re.S) or [None, ""])[1],
        "domNodesApprox": len(re.findall(r"<", s)),
        "wallRows": wall_rows_all,
        "wallRowsWithId": wall_rows_id,
        "cwPart": s.count('class="cw-part"'),
        "details": s.count("<details"),
        "imgs": s.count("<img"),
        "hasCwFind": 'class="cw-find"' in s or "cw-find" in s,
        "hasReplayDiv": '<div id="replay"' in s,
        "hasNoscriptAll1": "all=1" in s,
        "hasTable": "<table" in s,
        "virtualized": virtualized,
        "wallDescendantApprox": len(re.findall(r"<", wall)) if wall else -1,
        "wallInjected": wall is not None and ("<table" in (wall or "") or virtualized),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", required=True, help="served HTML file")
    ap.add_argument("--json", required=True, help="output JSON file")
    ap.add_argument("--name", default="page", help="label for reporting")
    ap.add_argument("--require-wall", action="store_true", help="fail if #wall not injected")
    ap.add_argument("--rows-min", type=int, default=0, help="minimum wall rows")
    ap.add_argument("--expect-virtualized", action="store_true", help="expect lean head (<=50 rows)")
    ap.add_argument("--expect-full", action="store_true", help="expect full static table (>1000 rows)")
    ap.add_argument("--allow-absent", action="store_true",
                    help="classify a page with no replay div and no wall as "
                         "page_absent (valid, e.g. a revision that predates "
                         "the contributors wall) instead of failing")
    args = ap.parse_args()

    try:
        with open(args.html, encoding="utf-8") as f:
            s = f.read()
    except OSError as e:
        print(f"validate: cannot read {args.html}: {e}", file=sys.stderr)
        return 2

    facts = extract(s)
    problems = []
    absent = (not facts["hasReplayDiv"]) and (facts["wallRows"] < 0) and not facts["wallInjected"]
    if args.allow_absent and absent:
        # The revision predates the contributors wall (no replay, no wall
        # table). This is a valid historical state, not a measurement
        # failure: the page is simply absent of the feature.
        facts["absent"] = True
        facts["valid"] = True
        facts["problems"] = []
        facts["name"] = args.name
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(facts, f, indent=2, ensure_ascii=False)
        print(f"validate ABSENT [{args.name}]: no replay div and no wall (pre-wall revision)")
        return 0

    if args.require_wall and not facts["wallInjected"]:
        problems.append("#wall not injected with a table")
    if args.rows_min and facts["wallRows"] < args.rows_min:
        problems.append(f"wall rows {facts['wallRows']} < {args.rows_min}")
    if args.expect_virtualized and facts["wallRows"] > 50:
        problems.append(f"expected virtualized (<=50 rows), got {facts['wallRows']}")
    if args.expect_full and facts["wallRows"] < 1000:
        problems.append(f"expected full table (>1000 rows), got {facts['wallRows']}")
    if not facts["title"]:
        problems.append("no <title>")
    # The replay div was added to the page LATER than the wall. An early
    # wall page (pre-replay feature) is a valid historical wall: it has a
    # full static table in #wall but no #replay. Only require replay when
    # there is no wall table (the pre-wall/absent case is handled above).
    if not facts["hasReplayDiv"] and not facts["wallInjected"]:
        problems.append("no replay div")

    facts["valid"] = not problems
    facts["problems"] = problems
    facts["name"] = args.name

    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(facts, f, indent=2, ensure_ascii=False)

    if problems:
        for p in problems:
            print(f"validate FAIL [{args.name}]: {p}", file=sys.stderr)
        return 1
    print(f"validate OK [{args.name}]: rows={facts['wallRows']} cwpart={facts['cwPart']} bytes={facts['bytes']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
