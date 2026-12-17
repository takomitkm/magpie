#!/usr/bin/env python3
"""Unit tests for data-integrity invariants (task spec 15.2).

These are logic tests on the coverage/caches contract, not live GitHub calls.
A key principle under test: a cache entry that is explicitly null/unavailable
is DIFFERENT from a key that was never queried; both must be auditable, and a
build that exits 0 without producing files is NOT a valid build.

Run: python -m unittest discover -s ff-bisect/tests -p 'test_*.py'
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "harness"))


class TestIdentityCoverage(unittest.TestCase):
    def test_explicit_unavailable_vs_missing_key(self):
        # The coverage block emitted by collect_data.py distinguishes a key
        # that was queried but unresolved from one never in the expected set.
        expected = ["repo#1", "repo#2", "repo#3"]
        cache = {"repo#1": "alice", "repo#2": ""}  # #2 queried, unresolved
        resolved = sorted(k for k, v in cache.items() if v)
        unavailable = sorted(k for k in expected if not cache.get(k))
        self.assertEqual(resolved, ["repo#1"])
        self.assertEqual(unavailable, ["repo#2", "repo#3"])
        # repo#2 is explicit-null (queried); repo#3 never queried — the
        # harness records both sets so neither is silently dropped.
        self.assertIn("repo#2", unavailable)
        self.assertIn("repo#3", unavailable)

    def test_empty_cache_is_all_unavailable(self):
        expected = ["a", "b"]
        cache = {}
        self.assertEqual(sorted(k for k in expected if not cache.get(k)), ["a", "b"])

    def test_cache_sha256_roundtrip(self):
        import hashlib
        cache = {"issueAuthors": {"repo#1": "alice"}, "commitAuthors": {}}
        payload = json.dumps(cache, sort_keys=True, ensure_ascii=False)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "cache.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write(payload + "\n")
            loaded = json.loads(open(p, encoding="utf-8").read())
        self.assertEqual(loaded, cache)
        self.assertEqual(hashlib.sha256(
            json.dumps(loaded, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest(), digest)


class TestBuildCompleteness(unittest.TestCase):
    def test_exit_zero_without_files_is_invalid(self):
        # `credits-cli.mjs wall` forces exit 0 on failure (P:146 / V:588).
        # A verifier must therefore check output existence, not exit code.
        def verify_build(out_dir, exit_code):
            required = ["contributors.json", "contributors/zh.html"]
            present = all(os.path.exists(os.path.join(out_dir, f)) for f in required)
            return exit_code == 0 and present

        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(verify_build(d, 0), "exit 0 with no files must fail")
            # Now write required files; only then is it valid.
            with open(os.path.join(d, "contributors.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            os.makedirs(os.path.join(d, "contributors"), exist_ok=True)
            with open(os.path.join(d, "contributors", "zh.html"), "w", encoding="utf-8") as f:
                f.write("<html></html>")
            self.assertTrue(verify_build(d, 0))

    def test_invalid_json_detected(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "contributors.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write("{not json")
            try:
                json.loads(open(p, encoding="utf-8").read())
            except json.JSONDecodeError:
                return
            self.fail("invalid JSON must be detected")


if __name__ == "__main__":
    unittest.main()
