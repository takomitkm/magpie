#!/usr/bin/env python3
"""Unit tests for rAF metric computation (task spec section 15.1).

Run: python -m unittest discover -s ff-bisect/tests -p 'test_*.py'
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "harness"))

from raf_metrics import (  # noqa: E402
    interval_histogram,
    metrics_from_intervals,
    metrics_from_old_raf_gaps,
    metrics_from_timestamps,
)


class TestRafMetrics(unittest.TestCase):
    def test_single_callback_with_old_format(self):
        # [11289] => firstRafDelay=11289, maxInterFrameGap=null, intervalCount=0.
        # The 11289 must NEVER be reported as a frame gap.
        m = metrics_from_old_raf_gaps([11289])
        self.assertEqual(m["firstRafDelay"], 11289)
        self.assertIsNone(m["maxInterFrameGap"])
        self.assertEqual(m["intervalCount"], 0)
        self.assertEqual(m["rafIntervals"], [])
        self.assertEqual(m["maxFrameStall"], 11289)

    def test_normal_frame_sequence(self):
        # [100, 116, 133] => first=100, intervals=[16,17], max=17.
        m = metrics_from_old_raf_gaps([100, 116, 133])
        self.assertEqual(m["firstRafDelay"], 100)
        self.assertEqual(m["rafIntervals"], [16.0, 17.0])
        self.assertEqual(m["maxInterFrameGap"], 17.0)
        self.assertEqual(m["intervalCount"], 2)
        self.assertEqual(m["maxFrameStall"], 100.0)

    def test_real_long_interval(self):
        # [100, 116, 133, 900] => intervals=[16,17,767], max=767.
        m = metrics_from_old_raf_gaps([100, 116, 133, 900])
        self.assertEqual(m["firstRafDelay"], 100)
        self.assertEqual(m["rafIntervals"], [16.0, 17.0, 767.0])
        self.assertEqual(m["maxInterFrameGap"], 767.0)
        self.assertEqual(m["maxFrameStall"], 767.0)

    def test_no_callback(self):
        m = metrics_from_old_raf_gaps([])
        self.assertIsNone(m["firstRafDelay"])
        self.assertIsNone(m["maxInterFrameGap"])
        self.assertEqual(m["intervalCount"], 0)
        self.assertIsNone(m["maxFrameStall"])
        self.assertFalse(m["monitoringValid"])

    def test_timestamps_with_explicit_origin(self):
        # Origin is the probe install time on the same timebase.
        m = metrics_from_timestamps([1100, 1120, 1400], origin_ms=1000)
        self.assertEqual(m["firstRafDelay"], 100)
        self.assertEqual(m["rafIntervals"], [20.0, 280.0])
        self.assertEqual(m["maxInterFrameGap"], 280.0)
        self.assertEqual(m["maxFrameStall"], 280.0)

    def test_intervals_mode_keeps_first_separate(self):
        m = metrics_from_intervals(6000, [16, 20, 3000])
        self.assertEqual(m["firstRafDelay"], 6000)
        self.assertEqual(m["maxInterFrameGap"], 3000)
        self.assertEqual(m["maxFrameStall"], 6000)

    def test_intervals_mode_no_intervals(self):
        # One callback, no inter-frame gap: maxInterFrameGap is null, but
        # maxFrameStall still reflects the first-callback delay.
        m = metrics_from_intervals(5000, [])
        self.assertEqual(m["firstRafDelay"], 5000)
        self.assertIsNone(m["maxInterFrameGap"])
        self.assertEqual(m["maxFrameStall"], 5000)
        self.assertTrue(m["monitoringValid"])

    def test_duplicate_timestamps(self):
        # Duplicate t -> zero interval is a real measured delta, not an error.
        m = metrics_from_timestamps([100, 100, 116])
        self.assertEqual(m["firstRafDelay"], 100)
        self.assertEqual(m["rafIntervals"], [0.0, 16.0])
        self.assertEqual(m["maxInterFrameGap"], 16.0)

    def test_negative_interval_flagged_by_monotonicity(self):
        # A negative delta means non-monotonic timestamps; record it as-is so
        # downstream validity checks can see it (never silently clamp to 0).
        m = metrics_from_timestamps([100, 90, 110])
        self.assertEqual(m["rafIntervals"], [-10.0, 20.0])
        self.assertEqual(m["maxInterFrameGap"], 20.0)

    def test_histogram_thresholds(self):
        h = interval_histogram([10, 60, 120, 300, 600, 1500, 3000])
        self.assertEqual(h["over50ms"], 6)
        self.assertEqual(h["over100ms"], 5)
        self.assertEqual(h["over250ms"], 4)
        self.assertEqual(h["over500ms"], 3)
        self.assertEqual(h["over1000ms"], 2)
        self.assertEqual(h["over2000ms"], 1)


if __name__ == "__main__":
    unittest.main()
