#!/usr/bin/env node
// ff-bisect harness: version-independent local server that reproduces
// worker.js withWall for the Chinese contributors page, across all
// historical revisions of yetone/magpie.
//
// Usage:
//   node serve.mjs <publicDir> <port>
//
// publicDir is the checkout's site/public directory at the revision under
// test (it must already contain the generated contributors outputs, i.e.
// credits-cli.mjs wall has been run at that revision).
//
// Behavior (mirrors worker.js withWall + credits-cli.mjs wall):
//   - Serve static files from publicDir.
//   - For /docs/zh/contributors (and en/ja), inject the wall content into
//     #wall. Post-virtualization (8d91dd01b98a) prefers the lean
//     <lang>-head.html, falling back to the full <lang>.html; ?all=1
//     always uses the full static table. Pre-virtualization only has
//     <lang>.html. This is detected by which files exist, so the harness
//     is version-independent.
//   - Serve /contributors/replay.json, /contributors/wall.json, and
//     /contributors/c/<id>.json when present.
//
// The server logs one line per request: METHOD PATH STATUS.
// Exit codes: 0 = served fine, 2 = publicDir missing/unusable.

import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { join, normalize, extname, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { injectProbe, probeWindowFromEnv, applyTestFlags } from "./probe.mjs";

const [, , pubArg, portArg] = process.argv;
const pub = normalize(pubArg);
const port = Number(portArg || 0);
// Document-start probe window: how long to run the rAF heartbeat and when
// to read the settle facts. Must exceed the page's worst freeze so the
// probe is still alive to record it. The measurement harness sets these via
// env so they match its own polling window.
const [PROBE_WINDOW_MS, PROBE_SETTLE_MS] = probeWindowFromEnv();

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".txt": "text/plain",
  ".webp": "image/webp",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".tsv": "text/tab-separated-values",
};

// The Chinese (and en/ja) contributors page routes. Mirrors WALL_PAGE.
// pathname has the leading slash stripped, so the regex allows it optional.
const WALL_PAGE = /^\/?docs\/(?:(zh|ja)\/)?contributors(?:\.html)?$/;

// Read a file under publicDir, returning null when missing. Guards against
// path traversal: the resolved path must stay under pub. rel uses forward
// slashes (URL style); on Windows the separator is backslash.
async function readUnder(rel) {
  const parts = rel.split("/").filter(Boolean);
  const target = resolve(pub, ...parts);
  const pubRoot = resolve(pub);
  if (!(target === pubRoot || target.startsWith(pubRoot + sep))) return null;
  try {
    const st = await stat(target);
    if (!st.isFile()) return null;
    return await readFile(target);
  } catch {
    return null;
  }
}

// Produce the wall content to inject into #wall, mirroring withWall's
// tryPaths logic: ?all=1 -> <lang>.html, else <lang>-head.html then
// <lang>.html. Returns the HTML string or null.
async function wallContent(lang, wantAll) {
  const candidates = wantAll
    ? [`contributors/${lang}.html`]
    : [`contributors/${lang}-head.html`, `contributors/${lang}.html`];
  for (const c of candidates) {
    const buf = await readUnder(c);
    if (buf && buf.toString("utf8").includes("<table")) return buf.toString("utf8");
  }
  return null;
}

async function handle(req, res) {
  const u = new URL(req.url, "http://x");
  let pathname = decodeURIComponent(u.pathname).replace(/^\/+/, "");

  // Data endpoints first (matches wall.browser.mjs ordering).
  if (pathname === "contributors/replay.json") {
    const buf = await readUnder("contributors/replay.json");
    if (buf) {
      res.writeHead(200, { "content-type": TYPES[".json"] });
      res.end(buf);
      return;
    }
    res.writeHead(404, { "content-type": "text/plain" });
    res.end("not found");
    return;
  }
  if (pathname === "contributors/wall.json") {
    const buf = await readUnder("contributors/wall.json");
    if (buf) {
      res.writeHead(200, { "content-type": TYPES[".json"] });
      res.end(buf);
      return;
    }
    res.writeHead(404, { "content-type": "text/plain" });
    res.end("not found");
    return;
  }
  const cm = pathname.match(/^contributors\/c\/([^/]+)\.json$/);
  if (cm) {
    const buf = await readUnder(`contributors/c/${cm[1]}.json`);
    if (buf) {
      res.writeHead(200, { "content-type": TYPES[".json"] });
      res.end(buf);
      return;
    }
    res.writeHead(404, { "content-type": "text/plain" });
    res.end("not found");
    return;
  }

  // The contributors page route: inject the wall.
  const m = pathname.match(WALL_PAGE);
  if (m) {
    const lang = m[1] || "en";
    const wantAll = u.searchParams.get("all") === "1";
    const wall = await wallContent(lang, wantAll);
    const page = await readUnder(extname(pathname) ? pathname : pathname + ".html");
    if (!page) {
      res.writeHead(404, { "content-type": "text/plain" });
      res.end("not found");
      return;
    }
    let body = page.toString("utf8");
    // TEST-ONLY interventions (task 9.2 C1-C8), via a tested pure function.
    const noWall = u.searchParams.get("ffNoWall") === "1";
    const pauseReplay = u.searchParams.get("ffPauseReplay") === "1";
    if (!noWall && wall) {
      body = body.replace(/<div id="wall">[\s\S]*?<\/div>/, () => `<div id="wall">${wall}</div>`);
    }
    body = applyTestFlags(body, { noWall, pauseReplay });
    // Inject the document-start probe BEFORE author scripts run, so the rAF
    // heartbeat captures the entire wall-construction freeze.
    body = injectProbe(body, PROBE_WINDOW_MS, PROBE_SETTLE_MS);
    const testFlags = { ffNoWall: noWall, ffPauseReplay: pauseReplay };
    res.writeHead(200, {
      "content-type": TYPES[".html"],
      "x-ff-test-flags": JSON.stringify(testFlags),
    });
    res.end(body);
    return;
  }

  // Static file.
  if (!pathname) pathname = "index.html";
  let rel = pathname;
  if (!extname(rel)) rel += ".html";
  const buf = await readUnder(rel);
  if (!buf) {
    res.writeHead(404, { "content-type": "text/plain" });
    res.end("not found");
    return;
  }
  res.writeHead(200, { "content-type": TYPES[extname(rel)] || "application/octet-stream" });
  res.end(buf);
}

// Verify the public dir is usable before serving.
try {
  const st = await stat(join(pub, "docs", "zh", "contributors.html"));
  if (!st.isFile()) throw new Error("docs/zh/contributors.html is not a file");
} catch (e) {
  console.error(`serve: public dir unusable: ${pub}: ${e.message}`);
  process.exit(2);
}

const server = createServer((req, res) => {
  const start = Date.now();
  handle(req, res).then(() => {
    console.log(`${req.method} ${req.url} ${res.statusCode} ${Date.now() - start}ms`);
  }).catch((e) => {
    console.error(`serve: error handling ${req.url}: ${e.message}`);
    if (!res.headersSent) {
      res.writeHead(500, { "content-type": "text/plain" });
      res.end("internal error");
    }
  });
});

await new Promise((ok) => server.listen(port, "127.0.0.1", ok));
const actual = server.address().port;
console.log(`serve: listening on http://127.0.0.1:${actual} (publicDir=${pub})`);
// Print the actual port on a line the runner can parse.
console.log(`PORT=${actual}`);
