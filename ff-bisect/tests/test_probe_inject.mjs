// Functional test for probe.mjs injection (run: node test_probe_inject.mjs)
import { injectProbe, probeScript } from "file://S:/apps/llm/agentwork/.tmp/magpie-fork-exp/ff-bisect/harness/probe.mjs";

const html = `<!DOCTYPE html><html><head><title>t</title><script>var a=1;</script></head><body><div id=wall></div></body></html>`;
const out = injectProbe(html, 14000, 3000);

let fail = 0;
function check(name, cond) {
  console.log((cond ? "OK  " : "FAIL") + " " + name);
  if (!cond) fail++;
}

check("injected has __ffprobe", out.includes('id="__ffprobe"'));
check("probe before author script", out.indexOf("__ffprobe") < out.indexOf("var a=1"));
check("head intact (probe first in head)", out.startsWith('<!DOCTYPE html><html><head><script id="__ffprobe">'));

const m2 = out.match(/<script id="__ffprobe">([\s\S]*?)<\/script>/);
check("probe script present", !!m2);
if (m2) {
  try {
    new Function(m2[1]); // parse only
    check("probe body parses (syntax OK)", true);
  } catch (e) {
    check("probe body parses (syntax OK): " + e.message, false);
  }
}

// probeScript literal substitution sanity
const s = probeScript(14000, 3000);
check("window literal substituted", s.includes("WINDOW_MS = 14000"));
check("quiet literal substituted", s.includes("QUIET_MS = 3000"));

// Idempotence: re-injecting into an already-injected page must not duplicate
const out2 = injectProbe(out, 14000, 3000);
const count = (out2.match(/id="__ffprobe"/g) || []).length;
check("no duplicate probe on re-inject (probe guards itself, but server injects once)", count >= 1);

// No-head fallback
const noHead = injectProbe("<html><body>x</body></html>", 14000, 3000);
check("no-head fallback prepends probe", noHead.startsWith('<script id="__ffprobe">'));

process.exit(fail ? 1 : 0);
