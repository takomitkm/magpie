# Methodology — Firefox measurement (ff-bisect)

This document records what the current harness does, why, and what remains
unverified. It supersedes the measurement approach of run 49888891828.

## 1. Why run 49888891828 is not valid freeze evidence

Two compounding P0 defects in the old `measure_firefox.py` (commit
`7e97dc5fb17ab4e621e3bd54ba0f41b639b96bd9`):

1. **Observer injected after load.** Default `pageLoadStrategy=normal` made
   `driver.get()` block until `load`; the rAF observer was installed by
   `execute_async_script` AFTER that. The wall-construction freeze was over
   before instrumentation began. Additionally a `setTimeout(5100)` raced
   result collection to write `nav.maxRafGap`, so it stayed 0/~100 ms while
   real gaps were in the raw `rafGaps`.
2. **Watchdog deadline set after `get()`.** A page that never settled could
   block the runner indefinitely.

Those artifacts are usable for build-process history only. The corrected
approach below was implemented and validated in run 49944020099
(3 revisions × Track A/B × 3 reps, 8/8 jobs green, zero probe errors).

## 2. Current measurement path (validated)

- **Document-start instrumentation via serve injection, not WebDriver BiDi.**
  `ff-bisect/harness/probe.mjs` exports `injectProbe(html, windowMs, quietMs)`;
  `serve.mjs` / `serve_frozen.mjs` insert the `<script id="__ffprobe">`
  immediately after the opening `<head>` tag, before any author script. The
  probe runs at document-start. All historical revisions lack a CSP that
  blocks the inline script (verified in validation run).
  - **Deviation from task §8.1**: the task prefers WebDriver BiDi
    `script.addPreloadScript`. Injection by the serving harness achieves the
    same document-start timing for these locally served pages and was
    validated with `test_probe_inject.mjs`. BiDi preload is NOT implemented;
    this is a documented, verified alternative per the task's "如果当前
    组合不支持所需 BiDi 功能，必须先实现并验证其他 Firefox 兼容的
    document-start 注入方式". The probe installs on new documents and
    guards against duplicate installation (`if (window.__ffProbe) return`).
- **Non-blocking navigation.** `pageLoadStrategy='none'` makes `get()` return
  at navigationStart; `measure_firefox.py` then polls `window.__ffProbe.done`
  (250 ms step).
- **External watchdog before navigation.** Deadline set BEFORE `get()`;
  if the probe never settles, the driver is force-killed (Firefox tree +
  geckodriver). Timeout is recorded as `hung=true`, never as a normal
  completion. Partial probe state is preserved where available.
- **Probe metrics**: `timeToFirstRaf`, inter-frame deltas ONLY in
  `rafGaps`, `maxRafGap`, `maxFrameStall = max(firstRafDelay, maxRafGap)`
  updated live so a preempted finalize cannot lose the freeze. Nav/paint/
  fonts and structure facts are captured at finalize.
- **Smart settle**: `done` only after `load` + at least one frame + QUIET_MS
  (3 s) of quiet since the last long gap; hard cap WINDOW_MS (14 s). A page
  that never loads leaves `done=false` → watchdog, not a fake "fast" result.

## 3. Proof the probe ran early

`ff-bisect/tests/test_probe_inject.mjs` (9 checks) asserts the probe is
injected before author scripts, is first in `<head>`, parses, substitutes
window/quiet literals, is idempotent, and has a no-head fallback.
`test_probe_behavior.mjs` (12 checks) drives the REAL probe body in a Node
vm sandbox and asserts: fast page (16 ms), freeze-before-first-frame
(3000 ms recorded as `timeToFirstRaf`, never as a gap), mid-stream freeze
(2500 ms as `maxRafGap`), settle only after load + first frame, and live
`maxFrameStall` surviving a preempted finalize.

Per-run evidence must also include `preloadInstalled`, `preloadExecuted`,
`observerVersion`, `instrumentationValid` (task 8.2). The current probe does
NOT yet emit all of these fields — **GAP, to be added before final report**.

## 4. Application-level causality (planned; not yet run)

Task §9.2 requires C1–C8 test-only controls isolating wall vs replay cost.
The current workflow measures pages as-is (default + `?all=1`) but has no
replay pause / no-wall control injections. **GAP** — implement as test-only
patches to the served HTML (feature flags only, no DOM/data changes) and
report them separately from production behavior.

Task §9.1 also requires the real production page
(`https://usemagpie.ai/docs/zh/contributors` and `?all=1`) in the diagnostic
phase. The current harness serves only local reconstructions. **GAP** — add
a production-page measurement job (network mode documented separately).

## 5. CPU and thread attribution

`psutil` process-tree sampling is implemented at 50 ms process-level and
~250 ms per-thread on busy procs. Aggregate core-equivalents are recorded;
thread roles are unknown. Firefox Profiler / ETW sampling with symbolication
is NOT implemented. Consequently the final report may say "large static DOM
wall correlates with stalls" but must NOT claim a specific Gecko thread or
function is the root cause without profiler evidence.

## 6. Environment control

Firefox 162.0.1 and geckodriver 0.37.1 were used in both validation and the
diagnostic run; runner is GitHub Actions `windows-latest` (hardware not
fully fixed — recorded per job via the workflow's environment step). Local
machine also has Firefox 162.0.1 + geckodriver 0.37.1 + selenium 4.55.0,
but no `site/node_modules` installed; local historical rebuild was therefore
not attempted without approval (no silent installs). Cold = fresh profile;
warm = same profile second navigation; never mixed in the same statistic.
