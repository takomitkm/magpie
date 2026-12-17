#!/usr/bin/env python3
"""Unit tests for the probe-poll / watchdog contract (task spec 15.4/15.5).

A blocking page must NOT be treated as a normal completion: wait_for_probe
returns (None, timed_out=True) at the deadline, and the caller force-kills
the driver. These tests use a mock driver (no real Firefox).

Run: python -m unittest discover -s ff-bisect/tests -p 'test_*.py'
"""

import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "harness"))

from measure_firefox import wait_for_probe  # noqa: E402


class FakeDriver:
    def __init__(self, scripted):
        self.scripted = list(scripted)
        self.calls = 0

    def execute_script(self, script):
        self.calls += 1
        if not self.scripted:
            return None
        item = self.scripted.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class TestWatchdogPoll(unittest.TestCase):
    def test_probe_settles(self):
        probe = {"done": True, "timeToFirstRaf": 120, "rafGaps": [16, 20],
                 "maxFrameStall": 120}
        driver = FakeDriver([True, json.dumps(probe)])
        got, timed_out = wait_for_probe(driver, time.monotonic() + 2, step=0.01)
        self.assertFalse(timed_out)
        self.assertEqual(got["maxFrameStall"], 120)
        self.assertEqual(driver.calls, 2)

    def test_timeout_is_not_normal_completion(self):
        # done never true -> (None, True); the caller must force-kill.
        driver = FakeDriver([False] * 100)
        got, timed_out = wait_for_probe(driver, time.monotonic() + 0.05, step=0.01)
        self.assertTrue(timed_out)
        self.assertIsNone(got)

    def test_transient_exception_then_recovery(self):
        # A navigation-in-progress exception must not abort the poll.
        probe = {"done": True, "maxFrameStall": 42}
        driver = FakeDriver([RuntimeError("no window yet"), True, json.dumps(probe)])
        got, timed_out = wait_for_probe(driver, time.monotonic() + 2, step=0.01)
        self.assertFalse(timed_out)
        self.assertEqual(got["maxFrameStall"], 42)

    def test_bad_json_is_not_silently_zero(self):
        # A probe that claims done but returns invalid JSON -> (None, False),
        # never a fabricated zero-valued result.
        driver = FakeDriver([True, "not json"])
        got, timed_out = wait_for_probe(driver, time.monotonic() + 2, step=0.01)
        self.assertFalse(timed_out)
        self.assertIsNone(got)


if __name__ == "__main__":
    unittest.main()
