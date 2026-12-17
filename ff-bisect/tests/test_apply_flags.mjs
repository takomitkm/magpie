// Unit tests for test-only server flags (task spec 9.2 C1-C8).
// Run: node test_apply_flags.mjs
import { applyTestFlags } from "../harness/probe.mjs";

const page = (wall, replay) => `<html><head>
<script src="/contributors-replay.js"></script></head><body>
<div id="wall">${wall}</div>${replay ? '<div id="replay"></div>' : ''}</body></html>`;

let fail = 0;
function check(name, cond) {
  console.log((cond ? "OK  " : "FAIL") + " " + name);
  if (!cond) fail++;
}

const full = page('<table><tbody><tr><td>x</td></tr></tbody></table>', true);

check("no flags: wall intact", applyTestFlags(full, {}).includes("<table>"));
check("no flags: replay script intact", applyTestFlags(full, {}).includes("contributors-replay.js"));

const noWall = applyTestFlags(full, { noWall: true });
check("ffNoWall empties wall", noWall.includes('<div id="wall"></div>') && !noWall.includes("<table>"));
check("ffNoWall keeps replay script", noWall.includes("contributors-replay.js"));

const paused = applyTestFlags(full, { pauseReplay: true });
check("ffPauseReplay removes replay script", !paused.includes("contributors-replay.js"));
check("ffPauseReplay keeps wall DOM", paused.includes("<table>") && paused.includes('<div id="replay">'));

const both = applyTestFlags(full, { noWall: true, pauseReplay: true });
check("both: wall empty", both.includes('<div id="wall"></div>') && !both.includes("<table>"));
check("both: replay script gone", !both.includes("contributors-replay.js"));

// Idempotence
check("idempotent", applyTestFlags(both, { noWall: true, pauseReplay: true }) === both);

process.exit(fail ? 1 : 0);
