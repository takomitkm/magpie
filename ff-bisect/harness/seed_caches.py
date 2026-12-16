#!/usr/bin/env python3
"""Prepare a token-free historical build by seeding the identity caches.

The historical `credits-cli.mjs wall` reads `before` from the existing
`contributors.json` at the output path and consumes `before.issueAuthors`,
`before.commitAuthors`, `before.xAccounts`, `before.discordAccounts` as
"known" maps, only querying GitHub for what is missing. To run a build
token-free AND complete, place a contributors.json carrying those caches
(and an empty people list) at the output path before the build runs. The
build then reuses every cache entry and never needs the token.

Usage:
  seed_caches.py --cache <cache.json> --out <contributors.json>
    --head <sha> [--plugins-head <sha>] [--plugins '{}']

Writes out a contributors.json shaped like the build's input: the four
caches from cache.json, an empty people list, and provenance markers. The
sha256 of cache.json is embedded so the report can state which snapshot
was used.
"""

import argparse
import hashlib
import json
import os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True, help="collect_data.py cache.json")
    ap.add_argument("--out", required=True, help="contributors.json to write")
    ap.add_argument("--head", default="", help="magpie revision sha (for provenance)")
    ap.add_argument("--plugins-head", default="")
    args = ap.parse_args()

    with open(args.cache, encoding="utf-8") as f:
        cache = json.load(f)
    cache_digest = hashlib.sha256(
        json.dumps(cache, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    data = {
        "generated": "FROZEN-DATA-SEED (token-free build cache)",
        "head": args.head,
        "pluginsHead": args.plugins_head,
        "plugins": {},
        "issueAuthors": cache.get("issueAuthors", {}),
        "commitAuthors": cache.get("commitAuthors", {}),
        "xAccounts": cache.get("xAccounts", {}),
        "discordAccounts": cache.get("discordAccounts", {}),
        "discordNames": {},
        "people": [],
        "_cacheSha256": cache_digest,
        "_cacheSource": "collect_data.py snapshot (current identity enrichment)",
    }
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False) + "\n")
    print(f"seeded {args.out} (cache sha256={cache_digest[:16]})")


if __name__ == "__main__":
    main()
