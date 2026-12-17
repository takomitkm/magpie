# Metrics definitions (ff-bisect)

All values are milliseconds on the document timebase unless noted. Every
metric must carry a schema/version so raw timestamps and deltas are never
mixed in one unlabeled array.

## 1. rAF metrics (authoritative freeze signals)

From the document-start probe (`ff-bisect/harness/probe.mjs`), installed by
the serve harness immediately after `<head>` and before any author script.

| Metric | Definition | Zero/null rule |
|---|---|---|
| `timeToFirstRaf` / `firstRafDelay` | probe-install time → FIRST rAF callback. NOT an inter-frame gap. | `null` if no callback ever fires. |
| `rafTimestamps` | raw callback timestamps on the document timebase. | `[]` if none. |
| `rafIntervals` | `t[i] - t[i-1]` for i≥1. Only the 2nd+ callbacks produce these. | `[]` if <2 callbacks. |
| `maxInterFrameGap` | `max(rafIntervals)`. | **`null` if no intervals** — never `0`, never the first absolute timestamp. |
| `maxFrameStall` | `max(timeToFirstRaf, maxInterFrameGap)` — the largest scheduling stall in the window. | `null` only if both components are null. |
| `rafCallbackCount` | number of rAF callbacks. | `0`. |
| `intervalsOver50/100/250/500/1000/2000ms` | counts above each threshold. | `0`. |

The legacy run 49888891828 mixed absolute timestamps into `rafGaps` and had
a `setTimeout` race writing `nav.maxRafGap`; those values are invalid. The
reanalysis function `metrics_from_old_raf_gaps()` in `raf_metrics.py`
normalizes that legacy format ([t0, t1, …] → first=t0, intervals=t1−t0, …)
and is the ONLY supported way to read those artifacts.

**Critical terminology**: a rAF callback gap is a callback *scheduling*
signal, NOT a compositor frame-presentation gap and NOT proof that "no frame
was shown". Terms must not be interchanged:

- rAF callback gap
- First rAF delay
- Main-thread long task
- Compositor frame stall
- Visual presentation gap

To claim a visual freeze, corroborate with Firefox Profiler / ETW / other
presentation evidence; rAF alone is insufficient.

## 2. Navigation & paint

From Navigation Timing / Paint Timing / Resource Timing in the probe:

`navigationStart`, `responseStart`, `responseEnd`, `domInteractive`,
`DOMContentLoaded`, `loadEventStart`, `loadEventEnd`, `FCP`, `LCP`
(PerformanceObserver, buffered), `fontsReady` (`document.fonts.ready`).

All on the document timebase. Never subtract a JS `performance.now()` value
from the Python-side `time.monotonic()` clock directly; conversion is done by
recording both clock bases explicitly on the same sample.

## 3. Long Tasks

Firefox 162 accepts `PerformanceObserver.observe({type:'longtask'})` but
delivered ZERO entries even during 5-second freezes (validation run
49944020099). Therefore:

| State | Encoding |
|---|---|
| supported and entries delivered | `longTaskSupported: true`, totals computed |
| registered but no entries | **UNKNOWN**: on FF162 do NOT interpret as "no long tasks"; report `longTaskSupported: true, longTasks: []` with a caveat |
| unsupported (observe threw) | `longTaskSupported: false`, `longTaskTotal: null`, `longTaskCount: null` |
| measurement failed | explicit `measurement_failed` state, not `0` |

Never encode unsupported as `{"longTaskTotal": 0, "longTaskCount": 0}`.

## 4. Timer drift (event-loop responsiveness)

A separate periodic `setTimeout(0/100ms)` probe records expected vs actual
firing time; `drift = actual - expected`. Report max, P95, P99, counts over
100/500/1000/2000ms. Timer drift and rAF gap are distinct metrics and must
be stored in separate fields.

## 5. CPU

`psutil` samples the whole Firefox process tree:

- process-level `cpu_times()` every 50 ms;
- per-thread breakdown on busy procs every ~250 ms (every 5th sample);
- aggregate core-equivalents = sum of per-PID CPU% / 100 per sample.

Rules:

- 100% CPU = one logical processor fully busy; do NOT normalize by machine
  core count.
- Aggregate process-tree CPU is NOT main-thread CPU. Thread roles are
  `thread_role=unknown` unless identified via profiler/ETW.
- To name a root cause (DOM build vs Style vs Layout vs Paint vs Canvas vs
  Fonts), retain a Firefox Profiler/ETW sample with symbolication; DOM count
  + CPU peak alone cannot prove attribution.

## 6. Stall severity thresholds (fixed BEFORE analysis)

| Level | rAF callback gap |
|---|---|
| Noticeable | > 50 ms |
| Severe | > 500 ms |
| Very severe | > 2 s |
| Extreme | > 5 s |

These grade callback gaps only; they do not by themselves assert visual
frame loss.

## 7. Per-run statistics

For every condition report: n, median, mean, stdev, IQR, min/max, P95/P99,
bootstrap CI where appropriate, explicit outliers + how handled, raw-data
path. Never drop extremes to improve the result; never reduce a whole
version to a single maximum.

## 8. Bisect preconditions

Traditional git bisect is allowed only when: GOOD baseline exists, BAD
baseline exists, measurement valid, page structure as expected, external
data frozen, predicate stable, and results repeat. If all BAD / all GOOD /
many INCONCLUSIVE / non-monotonic → report that; do NOT invent a first-bad
commit when there is no GOOD baseline.
