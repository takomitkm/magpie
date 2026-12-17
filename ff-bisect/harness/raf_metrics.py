#!/usr/bin/env python3
"""rAF metric computation for the FF contributors-page experiment.

Semantics (see methodology doc, and task spec section 8.3/15.1):

  - ``timeToFirstRaf`` / ``firstRafDelay``: time from the monitoring origin
    (document-start) to the FIRST rAF callback. It is NOT an inter-frame gap.
  - ``rafIntervals`` / ``interFrameGaps``: t[i] - t[i-1] for i >= 1. Only the
    second and later callbacks produce these. The first absolute timestamp
    must NEVER be placed in this list.
  - ``maxInterFrameGap``: max(rafIntervals), or None if there are fewer than
    two callbacks. Zero intervals => None (NOT 0).
  - ``maxFrameStall``: max(firstRafDelay, maxInterFrameGap), i.e. the largest
    scheduling stall in the monitoring window. Both components are optional
    (None) so a page with no callbacks yields maxFrameStall=None, not 0.

Input normalization: the instrument may emit either
  * absolute timestamps on the document timebase (``rafTimestamps``), or
  * precomputed inter-frame deltas (``rafIntervals``), or
  * an old-format ``rafGaps`` array that MIXES the first absolute timestamp
    with deltas (the pre-fix harness format). We expose an explicit function
    for each so callers cannot accidentally mix timebases in one array.

All numbers are milliseconds. No clock conversions happen here.
"""

from __future__ import annotations

from typing import Any


def metrics_from_timestamps(timestamps: list[float], *, origin_ms: float = 0.0) -> dict[str, Any]:
    """Compute metrics from absolute rAF callback timestamps.

    ``origin_ms`` is the monitoring start on the SAME timebase as
    ``timestamps`` (e.g. probe install time in performance.now() ms).
    """
    stamps = [float(t) for t in timestamps if t is not None]
    if not stamps:
        return {
            "firstRafDelay": None,
            "rafTimestamps": [],
            "rafIntervals": [],
            "intervalCount": 0,
            "maxInterFrameGap": None,
            "maxFrameStall": None,
            "monitoringValid": False,
        }
    first_delay = max(0.0, stamps[0] - float(origin_ms))
    intervals = [round(stamps[i] - stamps[i - 1], 6) for i in range(1, len(stamps))]
    max_gap = max(intervals) if intervals else None
    return {
        "firstRafDelay": round(first_delay, 6),
        "rafTimestamps": stamps,
        "rafIntervals": intervals,
        "intervalCount": len(intervals),
        "maxInterFrameGap": max_gap,
        "maxFrameStall": max(first_delay, max_gap) if max_gap is not None else first_delay,
        "monitoringValid": True,
    }


def metrics_from_intervals(first_raf_delay: float | None, intervals: list[float]) -> dict[str, Any]:
    """Compute metrics when the instrument already separated the two concepts.

    ``first_raf_delay`` is install -> first frame (None if no callback).
    ``intervals`` contains ONLY inter-frame deltas (t[i] - t[i-1], i >= 1).
    """
    ivs = [float(x) for x in intervals if x is not None]
    max_gap = max(ivs) if ivs else None
    first = None if first_raf_delay is None else float(first_raf_delay)
    return {
        "firstRafDelay": None if first is None else round(first, 6),
        "rafTimestamps": [],
        "rafIntervals": [round(x, 6) for x in ivs],
        "intervalCount": len(ivs),
        "maxInterFrameGap": None if max_gap is None else round(max_gap, 6),
        "maxFrameStall": (
            None
            if first is None and max_gap is None
            else round(max(first or 0.0, max_gap or 0.0), 6)
        ),
        "monitoringValid": first is not None or len(ivs) > 0,
    }


def metrics_from_old_raf_gaps(raf_gaps: list[float]) -> dict[str, Any]:
    """Normalize the OLD mixed-format ``rafGaps`` array.

    The pre-fix harness stored absolute timestamps in ``rafGaps`` (the old
    INSTRUMENT_JS pushed ``t`` values, not deltas). Under that format:

      * a single element ``[t0]`` means one frame at t0 -> firstRafDelay=t0,
        maxInterFrameGap=None (NOT t0).
      * ``[t0, t1, ...]`` -> firstRafDelay=t0, intervals=[t1-t0, ...].

    This is provided ONLY for re-analyzing legacy artifacts; new code must
    use ``metrics_from_timestamps`` or ``metrics_from_intervals``.
    """
    vals = [float(x) for x in raf_gaps if x is not None]
    if not vals:
        return {
            "firstRafDelay": None,
            "rafTimestamps": [],
            "rafIntervals": [],
            "intervalCount": 0,
            "maxInterFrameGap": None,
            "maxFrameStall": None,
            "monitoringValid": False,
        }
    return metrics_from_timestamps(vals, origin_ms=0.0)


def interval_histogram(intervals: list[float]) -> dict[str, int]:
    """Count intervals above the predefined severity thresholds (task 13.2)."""
    ivs = [float(x) for x in intervals if x is not None]
    return {
        "over50ms": sum(1 for x in ivs if x > 50),
        "over100ms": sum(1 for x in ivs if x > 100),
        "over250ms": sum(1 for x in ivs if x > 250),
        "over500ms": sum(1 for x in ivs if x > 500),
        "over1000ms": sum(1 for x in ivs if x > 1000),
        "over2000ms": sum(1 for x in ivs if x > 2000),
    }
