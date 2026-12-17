#!/usr/bin/env node
// Shared document-start instrumentation probe for the ff-bisect harness.
//
// Injected by serve.mjs / serve_frozen.mjs immediately after the opening
// <head> tag, BEFORE any author-defined script. It runs at document-start
// and installs:
//
//   - a requestAnimationFrame heartbeat that records INTER-FRAME deltas
//     (t[i] - t[i-1]) plus the time from probe-install to the first frame
//     (timeToFirstRaf). The first absolute timestamp is NEVER treated as a
//     gap — it is timeToFirstRaf, a separate metric.
//   - a PerformanceObserver for long tasks (Firefox: unsupported, recorded
//     as longtaskSupported=false, never as "no long tasks").
//   - a document.fonts.ready timestamp.
//   - a smart settle detector: mark done after QUIET_MS of quiet following
//     the last long frame gap (and after load has fired), so it captures
//     both the wall-construction freeze AND the post-load replay freeze,
//     but returns quickly for a fast, quiet page. Hard cap: WINDOW_MS.
//
// The measurement harness (measure_firefox.py) polls window.__ffProbe.done
// after pageLoadStrategy='none' navigation returns, so the probe captures
// the ENTIRE freeze during wall construction (the old code injected the
// observer AFTER driver.get() returned, i.e. after load, missing the freeze
// entirely).
//
// The probe exposes:
//   window.__ffProbe = {
//     install: ms,               // performance.now() at install
//     timeToFirstRaf: ms|null,   // install -> first rAF callback
//     rafGaps: [ms...],          // inter-frame deltas ONLY
//     maxRafGap: ms,             // max(rafGaps), 0 if none
//     maxFrameStall: ms,         // max(timeToFirstRaf, maxRafGap)
//     longtaskSupported: bool,
//     longTasks: [{start,dur}...],
//     nav: {navigationStart, responseStart, domContentLoaded, load, type,
//           paint_*, fontsReady, maxRafGap, timeToFirstRaf},
//     structure: {...},
//     done: bool,
//     errors: [str...],
//   }
//
// windowMs / quietMs are substituted as literals by probeScript().

const PROBE_TEMPLATE = (windowMs, quietMs) => `(function () {
  if (window.__ffProbe) return; // already installed (re-navigation)
  var P = window.__ffProbe = {
    install: 0, timeToFirstRaf: null, rafGaps: [], maxRafGap: 0,
    maxFrameStall: 0, longtaskSupported: false, longTasks: [],
    nav: {}, structure: {}, done: false, errors: []
  };
  var WINDOW_MS = ${windowMs};
  var QUIET_MS = ${quietMs};
  var LONG_GAP_MS = 500;
  try {
    var perf = window.performance;
    var install = perf.now();
    P.install = install;

    // rAF heartbeat from the very first frame. rAF callback timestamps are
    // on the same timebase as performance.now() (time origin), so
    // timeToFirstRaf = t0 - install.
    var first = null, last = null, count = 0;
    // End time of the most recent long frame gap (install if none yet). A
    // long gap is either the initial freeze (timeToFirstRaf >= 500ms) or a
    // consecutive-frame delta >= 500ms. The settle detector waits QUIET_MS
    // after this before marking done.
    var lastSpikeEnd = install;
    var tick = function (t) {
      if (first === null) {
        first = t; P.timeToFirstRaf = t - install;
        if (P.timeToFirstRaf >= LONG_GAP_MS) lastSpikeEnd = t;
      } else {
        var gap = t - last;
        P.rafGaps.push(gap);
        if (gap >= LONG_GAP_MS) lastSpikeEnd = t;
        // Live max: even if finalize is delayed (a long freeze pushes the
        // settle check past the harness watchdog), the metric is current.
        if (gap > P.maxRafGap) P.maxRafGap = gap;
      }
      // Live maxFrameStall = max(timeToFirstRaf, maxRafGap): updated as
      // frames arrive, so a preempted finalize never loses the freeze.
      var stall = Math.max(P.timeToFirstRaf || 0, P.maxRafGap);
      if (stall > P.maxFrameStall) P.maxFrameStall = stall;
      last = t; count++;
      if (t - install < WINDOW_MS) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);

    // Long tasks. Firefox does not implement PerformanceLongTaskTiming, so
    // observe() throws; we record supported=false (never "0 long tasks").
    try {
      new PerformanceObserver(function (list) {
        for (var i = 0; i < list.getEntries().length; i++) {
          var e = list.getEntries()[i];
          P.longTasks.push({ start: e.startTime, dur: e.duration });
        }
      }).observe({ type: 'longtask', buffered: true });
      P.longtaskSupported = true;
    } catch (e) { P.errors.push('longtask:' + e); }

    try { document.fonts.ready.then(function () { P.nav.fontsReady = perf.now(); }); }
    catch (e) { P.errors.push('fonts:' + e); }

    // Smart settle detector: mark done after QUIET_MS of quiet following
    // the last long gap, once load has fired. Hard cap: WINDOW_MS (only if
    // load fired; a true hang leaves done=false for the harness watchdog).
    var finalized = false;
    var finalize = function () {
      if (finalized) return;
      finalized = true;
      try {
        var nt = perf.getEntriesByType('navigation')[0] || {};
        P.nav.navigationStart = nt.startTime || 0;
        P.nav.responseStart = nt.responseStart || 0;
        P.nav.domContentLoaded = nt.domContentLoadedEventEnd || 0;
        P.nav.load = nt.loadEventEnd || 0;
        P.nav.type = nt.type || '';
        var paints = perf.getEntriesByType('paint');
        for (var i = 0; i < paints.length; i++) {
          P.nav['paint_' + paints[i].name] = paints[i].startTime;
        }
        // Largest Contentful Paint (buffered).
        try {
          var lcp = null;
          new PerformanceObserver(function (list) {
            var es = list.getEntries();
            if (es.length) lcp = es[es.length - 1].startTime;
          }).observe({ type: 'largest-contentful-paint', buffered: true });
          P.nav.lcp = lcp;
        } catch (e) { P.errors.push('lcp:' + e); }
      } catch (e) { P.errors.push('nav:' + e); }
      try {
        var wall = document.getElementById('wall');
        var root = document.documentElement;
        P.structure = {
          domNodes: root.getElementsByTagName('*').length,
          wallDescendants: wall ? wall.getElementsByTagName('*').length : -1,
          wallRows: wall ? wall.querySelectorAll('table.cw tbody tr, .cw-list tbody tr').length : -1,
          wallVirtualizedRows: wall ? wall.querySelectorAll('.cw-list tbody tr').length : -1,
          cwPart: wall ? wall.querySelectorAll('.cw-part').length : -1,
          details: document.querySelectorAll('details').length,
          imgs: document.querySelectorAll('img').length,
          imgFailed: Array.prototype.filter.call(document.querySelectorAll('img'), function (i) { return i.complete && !i.naturalWidth; }).length,
          replayCanvas: document.querySelectorAll('#replay canvas').length,
          hasReplayHidden: (function () { var r = document.getElementById('replay'); return r ? r.hidden : null; })(),
          hasWallJson: !!document.querySelector('#wall .cw-list'),
          title: document.title,
          finalUrl: location.href,
          lang: document.documentElement.lang
        };
      } catch (e) { P.errors.push('structure:' + e); }
      // Final recompute (idempotent with the live updates above).
      P.maxRafGap = P.rafGaps.length ? Math.max.apply(null, P.rafGaps) : 0;
      P.maxFrameStall = Math.max(P.timeToFirstRaf || 0, P.maxRafGap);
      P.nav.maxRafGap = P.maxRafGap;
      P.nav.timeToFirstRaf = P.timeToFirstRaf;
      P.nav.maxFrameStall = P.maxFrameStall;
      P.done = true;
    };
    var check = function () {
      var now = perf.now();
      var loadFired = false;
      try {
        var nt = perf.getEntriesByType('navigation')[0];
        loadFired = !!(nt && nt.loadEventEnd > 0);
      } catch (e) {}
      var quiet = (now - lastSpikeEnd) >= QUIET_MS && (now - install) >= QUIET_MS;
      // Require at least one frame (timeToFirstRaf !== null) before settling:
      // a page that "loads" before its first frame must not be reported as
      // settled with a null timeToFirstRaf (that would hide a freeze).
      var firstFrameRendered = (P.timeToFirstRaf !== null);
      if (firstFrameRendered && loadFired && quiet) { finalize(); return; }
      if (firstFrameRendered && loadFired && (now - install) >= WINDOW_MS) { finalize(); return; }
      // Not settled yet: keep checking. If load never fires, done stays
      // false and the harness watchdog classifies it as hung.
      setTimeout(check, 250);
    };
    setTimeout(check, 250);
  } catch (e) { P.errors.push('probe:' + e); P.done = true; }
})();`;

/** Return the inline <script> element holding the probe. */
export function probeScript(windowMs = 14000, quietMs = 3000) {
  return `<script id="__ffprobe">${PROBE_TEMPLATE(windowMs, quietMs)}</script>`;
}

/** Inject the probe immediately after the opening <head> tag (document-start). */
export function injectProbe(html, windowMs = 14000, quietMs = 3000) {
  const s = probeScript(windowMs, quietMs);
  if (/<head[^>]*>/i.test(html)) {
    return html.replace(/<head[^>]*>/i, (m) => m + s);
  }
  // No <head> (should not happen); fall back to the very top.
  return s + html;
}

/**
 * TEST-ONLY feature switches (task 9.2 C1-C8). Pure function so it can be
 * unit-tested independently of the server. Never edits renderer source:
 *   - noWall: leave the #wall placeholder empty (skip server injection);
 *   - pauseReplay: remove the replay script tag only (wall DOM untouched).
 * The caller decides whether to inject a wall fragment before calling this.
 */
export function applyTestFlags(body, { noWall = false, pauseReplay = false } = {}) {
  let out = body;
  if (noWall) {
    // Empty the injected wall if the caller already put one in; the caller
    // also skips injection. This makes the function idempotent and safe.
    out = out.replace(/<div id="wall">[\s\S]*?<\/div>/, '<div id="wall"></div>');
  }
  if (pauseReplay) {
    out = out.replace(/<script[^>]*contributors-replay\.js[^>]*><\/script>/gi, "");
  }
  return out;
}

/** Parse FF_PROBE_WINDOW_MS / FF_PROBE_QUIET_MS from env (Node-side). */
export function probeWindowFromEnv() {
  const w = Number(process.env.FF_PROBE_WINDOW_MS || 14000);
  const q = Number(process.env.FF_PROBE_QUIET_MS || 3000);
  return [Number.isFinite(w) && w > 0 ? w : 14000,
          Number.isFinite(q) && q > 0 ? q : 3000];
}
