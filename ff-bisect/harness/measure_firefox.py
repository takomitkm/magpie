#!/usr/bin/env python3
"""Firefox 162 measurement harness for the contributors page bisect.

Drives a genuine Firefox via geckodriver (Selenium), loads the locally
served page, and records:

  - Navigation timings (navigationStart, responseStart, domContentLoaded,
    load, firstContentfulPaint, largestContentfulPaint, document.fonts.ready)
  - Main-thread responsiveness (long tasks via PerformanceObserver when
    supported, a requestAnimationFrame heartbeat, max rAF gap,
    responsiveness probes). Firefox does NOT implement PerformanceLongTaskTiming,
    so longTaskTotal is null and longtaskSupported is false there.
  - Per-thread CPU utilization of the Firefox process tree (psutil),
    sampled at a fixed interval
  - Page structure facts (DOM nodes, #wall descendants, row counts,
    replay canvas count, image status, details count)

Two navigation modes:
  - cold: a completely fresh Firefox profile (no cache, no cookies, no
    localStorage) for the FIRST navigation
  - warm: the SAME profile, SECOND navigation (browser-cache effects)

Requires: selenium, geckodriver on PATH, psutil. Firefox 162.x.
"""

import argparse
import json
import os
import sys
import threading
import time
from collections import defaultdict

try:
    import psutil
except ImportError:
    psutil = None

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_REPEATS = 3
WATCHDOG_S = 15          # severe-hang watchdog (seconds)
CPU_INTERVAL_S = 0.05    # 50 ms CPU sampling interval
VIEWPORT_W = 1280
VIEWPORT_H = 800


def log(msg):
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# CPU sampler: per-thread CPU of the Firefox process tree, via psutil
# ---------------------------------------------------------------------------
class CpuSampler(threading.Thread):
    """Samples per-thread CPU times of a process tree at a fixed interval.

    Each sample records, per PID, per thread: user+system CPU seconds and
    the wall-clock timestamp. From consecutive samples we derive
    per-thread CPU percentage = thread CPU delta / wall elapsed * 100.

    thread CPU percentage is per-thread (100% == one logical processor
    fully busy); it is NOT normalized by the machine's logical processor
    count.
    """

    def __init__(self, root_pid, interval=CPU_INTERVAL_S):
        super().__init__(daemon=True)
        self.root_pid = root_pid
        self.root_pids = [root_pid] if root_pid else []
        self.interval = interval
        # Samples: (wall_ts, {pid: (user_cpu, sys_cpu, thread_breakdown|None)})
        # thread_breakdown is None for procs sampled at process level only.
        self.samples = []
        self.stop_event = threading.Event()
        self.errors = []
        # How often to refresh the process tree (samples).
        self._refresh_every = 10
        # How often to take per-thread breakdowns on busy procs (samples).
        self._thread_every = 5
        # Per-proc thread cache to avoid re-walking on refresh.
        self._last_cpu = {}

    def _tree_pids(self):
        pids = set()
        try:
            seen = set()
            stack = [p for p in self.root_pids if p and p > 0]
            while stack:
                p = stack.pop()
                if p in seen or p <= 0:
                    continue
                seen.add(p)
                pids.add(p)
                try:
                    proc = psutil.Process(p)
                    for child in proc.children(recursive=False):
                        stack.append(child.pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
        except Exception as e:  # noqa: BLE001
            self.errors.append(f"tree walk: {e}")
        return pids

    def run(self):
        if psutil is None:
            self.errors.append("psutil not available; CPU sampling disabled")
            return
        pids_cache = None
        refresh_count = 0
        sample_count = 0
        while not self.stop_event.is_set():
            try:
                if pids_cache is None or refresh_count >= self._refresh_every:
                    pids_cache = self._tree_pids()
                    refresh_count = 0
                refresh_count += 1
                snap = {}
                # First pass: process-level cpu_times (fast) for all.
                for pid in pids_cache:
                    try:
                        ct = psutil.Process(pid).cpu_times()
                        snap[pid] = (ct.user, ct.system, None)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                # Second pass: per-thread breakdown on procs whose CPU is
                # rising (busy), at a slower cadence.
                if sample_count % self._thread_every == 0:
                    for pid in list(snap.keys()):
                        prev = self._last_cpu.get(pid)
                        cur = snap[pid][0] + snap[pid][1]
                        if prev is not None and (cur - prev) > 0.01:  # busy
                            try:
                                ths = psutil.Process(pid).threads()
                                snap[pid] = (snap[pid][0], snap[pid][1],
                                             {t.id: t.user_time + t.system_time for t in ths})
                            except (psutil.NoSuchProcess, psutil.AccessDenied):
                                pass
                self._last_cpu = {pid: snap[pid][0] + snap[pid][1] for pid in snap}
                self.samples.append((time.monotonic(), snap))
                sample_count += 1
            except Exception as e:  # noqa: BLE001
                self.errors.append(f"sample: {e}")
            self.stop_event.wait(self.interval)

    def stop(self):
        self.stop_event.set()
        self.join(timeout=5)

    # ---- analysis ----
    def analyze(self, label, wall_start, wall_end):
        """Return a dict summarizing per-thread CPU utilization.

        wall_start/wall_end are monotonic seconds bounding the load window.
        """
        if not self.samples:
            return {
                "label": label, "samples": 0, "error": "no samples",
                "peak_thread_cpu_pct": None, "p95_thread_cpu_pct": None,
                "p99_thread_cpu_pct": None, "aggregate_core_eq": None,
                "sustained_high_s": None, "high_threshold_pct": 90.0,
                "content_procs": [], "sample_interval_s": self.interval,
            }
        # Process-level aggregate (all samples): per-PID cpu over time.
        # Sample format: (wall_ts, {pid: (user, sys, threads|None)}).
        # Slice to the navigation window so browser-startup CPU is excluded.
        win = [s for s in self.samples if s[0] >= wall_start - 0.2 and s[0] <= wall_end + 0.2]
        proc_series = defaultdict(list)  # pid -> [(t, cpu)]
        thread_series = defaultdict(list)  # (pid,tid) -> [(t, cpu)]
        for (ts, snap) in win:
            for pid, (u, s, thr) in snap.items():
                proc_series[pid].append((ts, u + s))
                if thr:
                    for tid, tcpu in thr.items():
                        thread_series[(pid, tid)].append((ts, tcpu))
        # Aggregate core-equivalents at each sample: sum of per-PID CPU% in
        # the interval ending at that sample.
        agg_by_ts = defaultdict(float)
        for _pid, series in proc_series.items():
            series.sort()
            for i in range(1, len(series)):
                dt = series[i][0] - series[i - 1][0]
                dcpu = series[i][1] - series[i - 1][1]
                if dt > 0:
                    pct = (dcpu / dt) * 100.0
                    if pct <= 300.0:
                        agg_by_ts[series[i][0]] += pct / 100.0
        # Per-thread CPU% (from thread breakdowns on busy procs).
        thread_pcts = []  # (pct, pid, tid)
        for (pid, tid), series in thread_series.items():
            series.sort()
            for i in range(1, len(series)):
                dt = series[i][0] - series[i - 1][0]
                dcpu = series[i][1] - series[i - 1][1]
                if dt > 0:
                    pct = (dcpu / dt) * 100.0
                    if pct <= 300.0:
                        thread_pcts.append((pct, pid, tid))
        if thread_pcts:
            thread_pcts.sort(key=lambda x: x[0])
            n = len(thread_pcts)
            def q(frac):
                return thread_pcts[min(n - 1, int(frac * n))][0]
            peak = thread_pcts[-1][0]
            p95 = q(0.95)
            p99 = q(0.99)
            content_procs = sorted({pid for _, pid, _ in thread_pcts})
        else:
            peak = p95 = p99 = None
            content_procs = []
        if agg_by_ts:
            peak_agg = max(agg_by_ts.values())
            # Sustained high: longest span where aggregate >= 1 core.
            times = sorted(agg_by_ts)
            sustained = 0.0
            run_start = None
            for t in times:
                if agg_by_ts[t] >= 1.0:
                    if run_start is None:
                        run_start = t
                else:
                    if run_start is not None:
                        sustained = max(sustained, t - run_start)
                        run_start = None
            if run_start is not None:
                sustained = max(sustained, times[-1] - run_start)
        else:
            peak_agg = None
            sustained = 0.0
        return {
            "label": label, "samples": len(self.samples),
            "peak_thread_cpu_pct": round(peak, 2) if peak is not None else None,
            "p95_thread_cpu_pct": round(p95, 2) if p95 is not None else None,
            "p99_thread_cpu_pct": round(p99, 2) if p99 is not None else None,
            "aggregate_core_eq": round(peak_agg, 3) if peak_agg is not None else None,
            "sustained_high_s": round(sustained, 3),
            "high_threshold_pct": 90.0,
            "content_procs": content_procs,
            "sample_interval_s": self.interval,
            "errors": self.errors[:5],
        }


# ---------------------------------------------------------------------------
# Firefox driver (Selenium + geckodriver)
# ---------------------------------------------------------------------------
class FirefoxRunner:
    def __init__(self, firefox_bin, geckodriver_bin, profile_dir, viewport_w, viewport_h):
        self.firefox_bin = firefox_bin
        self.geckodriver_bin = geckodriver_bin
        self.profile_dir = profile_dir
        self.viewport_w = viewport_w
        self.viewport_h = viewport_h
        self.driver = None
        self._profile = None

    def _make_profile(self):
        from selenium.webdriver.firefox.options import Options
        opts = Options()
        opts.binary_location = self.firefox_bin
        if self.profile_dir:
            opts.profile = self.profile_dir
        opts.add_argument("-private-window")
        # Reduce motion must be NO-PREFERENCE (normal autoplay path).
        prefs = {
            "general.useragent.override": None,
            "dom.disable_beforeunload": False,
            "browser.cache.disk.enable": True,
            "browser.cache.memory.enable": True,
            "extensions.enabledScopes": 0,
            "extensions.autoDisableScopes": 0,
            "toolkit.telemetry.enabled": False,
            "datareporting.policy.dataSubmissionPolicyBypassNotification": True,
            "browser.shell.checkDefaultBrowser": False,
            "browser.startup.homepage_override.mstone": "ignore",
            "browser.privatebrowsing.autostart": False,
            "dom.disable_open_during_load": False,
        }
        for k, v in prefs.items():
            if v is None:
                continue
            opts.set_preference(k, v)
        return opts

    def start(self):
        from selenium import webdriver
        from selenium.webdriver.firefox.service import Service
        svc = Service(executable_path=self.geckodriver_bin)
        opts = self._make_profile()
        self.driver = webdriver.Firefox(service=svc, options=opts)
        self.driver.set_window_size(self.viewport_w, self.viewport_h)
        return self.driver

    def stop(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception:  # noqa: BLE001
                pass
            self.driver = None


# ---------------------------------------------------------------------------
# In-page instrumentation: we inject a script via execute_async_script that
# collects timings, long tasks, rAF heartbeat, and structure facts.
# ---------------------------------------------------------------------------
INSTRUMENT_JS = r"""
const done = arguments[arguments.length - 1];
const out = { nav: {}, longTasks: [], rafGaps: [], probes: [], structure: {}, errors: [], longtaskSupported: false, longTaskTotal: null, longTaskCount: null };
const perf = window.performance;
try {
  const nt = perf.getEntriesByType('navigation')[0] || {};
  out.nav = {
    navigationStart: nt.startTime || 0,
    responseStart: nt.responseStart || 0,
    domContentLoaded: nt.domContentLoadedEventEnd || 0,
    load: nt.loadEventEnd || 0,
    type: nt.type || ''
  };
  const n = perf.getEntriesByName('navigation', 'navigation')[0];
  if (n) out.nav.navigationStartAbs = n.startTime || 0;
} catch (e) { out.errors.push('nav:' + e); }

// Paint timings
try {
  const paints = perf.getEntriesByType('paint');
  for (const p of paints) out.nav['paint_' + p.name] = p.startTime;
} catch (e) { out.errors.push('paint:' + e); }
// Largest Contentful Paint
try {
  let lcp = null;
  new PerformanceObserver((list) => {
    const entries = list.getEntries();
    if (entries.length) lcp = entries[entries.length - 1].startTime;
  }).observe({ type: 'largest-contentful-paint', buffered: true });
  setTimeout(() => { out.nav.lcp = lcp; }, 2000);
} catch (e) { out.errors.push('lcp:' + e); }

// Long tasks. Firefox does not implement PerformanceLongTaskTiming (the
// "longtask" entry type), so observe() throws. Record supported=false and
// leave longTasks empty; the reporter must not treat 0 as "no long tasks".
let longtaskSupported = false;
try {
  new PerformanceObserver((list) => {
    for (const e of list.getEntries()) {
      out.longTasks.push({ start: e.startTime, dur: e.duration });
    }
  }).observe({ type: 'longtask', buffered: true });
  longtaskSupported = true;
} catch (e) { out.errors.push('longtask:' + e); }
out.longtaskSupported = longtaskSupported;
out.longTaskTotal = longtaskSupported
  ? out.longTasks.reduce((a, t) => a + t.dur, 0)
  : null;
out.longTaskCount = longtaskSupported ? out.longTasks.length : null;

// rAF heartbeat: track gaps between frames for 5s (watchdog window)
try {
  let last = 0;
  const tick = (t) => {
    if (last) out.rafGaps.push(t - last);
    last = t;
    if (t < 5000) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
} catch (e) { out.errors.push('raf:' + e); }

// Responsiveness probes: measure event-loop latency at intervals
try {
  let probes = [];
  const probe = () => {
    const t0 = performance.now();
    setTimeout(() => probes.push(performance.now() - t0), 0);
  };
  for (let i = 0; i < 20; i++) setTimeout(probe, i * 100);
  setTimeout(() => { out.probes = probes; }, 2300);
} catch (e) { out.errors.push('probe:' + e); }

// document.fonts.ready
try {
  document.fonts.ready.then(() => { out.nav.fontsReady = performance.now(); });
} catch (e) { out.errors.push('fonts:' + e); }

// Structure facts (read after load settles)
setTimeout(() => {
  try {
    const wall = document.getElementById('wall');
    const root = document.documentElement;
    out.structure = {
      domNodes: root.getElementsByTagName('*').length,
      wallDescendants: wall ? wall.getElementsByTagName('*').length : -1,
      wallRows: wall ? wall.querySelectorAll('table.cw tbody tr, .cw-list tbody tr').length : -1,
      wallVirtualizedRows: wall ? wall.querySelectorAll('.cw-list tbody tr').length : -1,
      cwPart: wall ? wall.querySelectorAll('.cw-part').length : -1,
      details: document.querySelectorAll('details').length,
      imgs: document.querySelectorAll('img').length,
      imgFailed: Array.from(document.querySelectorAll('img')).filter(i => i.complete && !i.naturalWidth).length,
      replayCanvas: document.querySelectorAll('#replay canvas').length,
      hasReplayHidden: (() => { const r = document.getElementById('replay'); return r ? r.hidden : null; })(),
      hasWallJson: !!document.querySelector('#wall .cw-list'),
      title: document.title,
      finalUrl: location.href,
      lang: document.documentElement.lang,
    };
  } catch (e) { out.errors.push('structure:' + e); }
}, 3000);

// Return after the settle window. maxRafGap is computed here from the
// collected rafGaps deltas (NOT via a racing setTimeout), so it always
// reflects the largest actual frame gap within the heartbeat window.
setTimeout(() => {
  out.nav.maxRafGap = out.rafGaps.length ? Math.max(...out.rafGaps) : 0;
  done(JSON.stringify(out));
}, 5100);
"""


def find_firefox_pids():
    """Return PIDs of all Firefox processes (browser + content + utility).

    Scans psutil process table for processes whose name contains 'firefox'.
    Returns a list of candidate root PIDs; the sampler walks the tree from
    each of them (deduplicated).
    """
    pids = []
    if psutil is None:
        return pids
    try:
        for p in psutil.process_iter(['pid', 'name', 'cmdline']):
            nm = (p.info.get('name') or '').lower()
            if 'firefox' in nm:
                pids.append(p.info['pid'])
    except Exception:  # noqa: BLE001
        pass
    return pids


def measure_firefox(runner, url, label, fresh_profile, out_dir):
    """Run one navigation measurement. Returns a result dict."""
    t_start = time.monotonic()
    # Start CPU sampler before navigation (it watches the Firefox tree).
    sampler = CpuSampler(None)  # root set after driver starts
    # We need the firefox pid; grab it from the driver's capabilities.
    driver = runner.start()
    # Determine firefox PIDs: all processes with 'firefox' in the name. We
    # sample the union of their process trees so content/utility processes
    # (children of the browser parent) are included.
    root_pids = find_firefox_pids()
    if root_pids:
        sampler.root_pids = root_pids
    sampler.start()

    nav_result = {"label": label, "mode": "cold" if fresh_profile else "warm"}
    try:
        # Navigate with watchdog
        nav_start = time.monotonic()
        driver.get(url)
        # Wait for the page to reach a settled state (up to watchdog)
        deadline = time.monotonic() + WATCHDOG_S
        # Inject instrumentation
        result = driver.execute_async_script(INSTRUMENT_JS, 5100 + 5000)
        data = json.loads(result)
        nav_result.update(data)
        # Detect hung / unresponsive
        nav_result["hung"] = time.monotonic() > deadline
        # Record wall-clock load window for CPU analysis. The window STARTS
        # at navigation (not browser launch), so browser startup CPU is not
        # attributed to the page. nav_start is monotonic; the sampler's
        # samples are also monotonic, so they can be sliced on it.
        nav_result["nav_start"] = nav_start
        nav_result["nav_end"] = time.monotonic()
        nav_result["wall_start"] = nav_start
        nav_result["wall_end"] = time.monotonic()
    except Exception as e:  # noqa: BLE001
        nav_result["error"] = str(e)
        nav_result["hung"] = True
        nav_result["nav_end"] = time.monotonic()
        nav_result["wall_start"] = nav_start if "nav_start" in nav_result else t_start
        nav_result["wall_end"] = time.monotonic()
    finally:
        sampler.stop()
        runner.stop()

    # CPU analysis, bounded to the navigation window (excludes browser
    # startup). The sampler keeps all samples; analyze() slices by wall time.
    cpu = sampler.analyze(label, nav_result.get("wall_start", t_start), nav_result.get("wall_end", time.monotonic()))
    nav_result["cpu"] = cpu
    # Attach raw samples for the artifact (compressed later). Keep the
    # samples within the navigation window so browser-startup CPU is not in
    # the artifact either.
    raw = []
    wstart = nav_result.get("wall_start", t_start)
    wend = nav_result.get("wall_end", time.monotonic())
    for (ts, snap) in sampler.samples:
        if ts < wstart or ts > wend:
            continue
        for pid, (u, s, thr) in snap.items():
            raw.append({"t": round(ts - t_start, 4), "pid": pid, "user": round(u, 6),
                        "sys": round(s, 6),
                        "threads": {str(tid): round(c, 6) for tid, c in thr.items()} if thr else None})
    nav_result["raw_cpu_samples"] = raw
    return nav_result


# ---------------------------------------------------------------------------
# Orchestration: run a full measurement suite for one page
# ---------------------------------------------------------------------------
def run_suite(args):
    """Run repeats x (cold, warm) navigations for the given URL."""
    results = []
    # Ensure the profile base dir exists
    os.makedirs(args.profile_base, exist_ok=True)
    for rep in range(args.repeats):
        # Fresh profile per cold sample
        profile_dir = os.path.join(args.profile_base, f"prof-{rep}")
        # Create a clean profile dir (Firefox creates it fresh)
        os.makedirs(profile_dir, exist_ok=True)
        runner = FirefoxRunner(args.firefox, args.geckodriver, profile_dir, args.viewport_w, args.viewport_h)
        cold = measure_firefox(runner, args.url, f"{args.name}-rep{rep}-cold", True, args.out_dir)
        cold["repeat"] = rep
        results.append(cold)

        # Warm: same profile, second navigation
        runner2 = FirefoxRunner(args.firefox, args.geckodriver, profile_dir, args.viewport_w, args.viewport_h)
        warm = measure_firefox(runner2, args.url, f"{args.name}-rep{rep}-warm", False, args.out_dir)
        warm["repeat"] = rep
        results.append(warm)
    return results


def main():
    ap = argparse.ArgumentParser(description="Firefox contributors-page measurement")
    ap.add_argument("--firefox", required=True, help="path to firefox.exe")
    ap.add_argument("--geckodriver", required=True, help="path to geckodriver.exe")
    ap.add_argument("--url", required=True, help="page URL to load")
    ap.add_argument("--name", required=True, help="run label (e.g. previrt-4aa95364)")
    ap.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    ap.add_argument("--out-dir", required=True, help="directory for JSON results")
    ap.add_argument("--profile-base", required=True, help="base dir for fresh profiles")
    ap.add_argument("--viewport-w", type=int, default=VIEWPORT_W)
    ap.add_argument("--viewport-h", type=int, default=VIEWPORT_H)
    ap.add_argument("--firefox-version", default="162")
    ap.add_argument("--raw-samples-jsonl", default="", help="path to write raw CPU samples (JSONL)")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    results = run_suite(args)

    # Write results
    out_file = os.path.join(args.out_dir, f"{args.name}.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"name": args.name, "url": args.url, "results": results}, f, indent=2, ensure_ascii=False)
    log(f"wrote {out_file}")

    # Write raw CPU samples (JSONL) if requested.
    if args.raw_samples_jsonl:
        with open(args.raw_samples_jsonl, "w", encoding="utf-8") as f:
            for r in results:
                for s in r.get("raw_cpu_samples", []):
                    s["label"] = r.get("label")
                    f.write(json.dumps(s, ensure_ascii=False) + "\n")
        log(f"wrote raw samples {args.raw_samples_jsonl}")
    print(out_file)


if __name__ == "__main__":
    main()
