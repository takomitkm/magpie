#!/usr/bin/env node
// Track B harness: serve a revision's renderer (its public/ assets) with a
// FROZEN contributor-data snapshot, to isolate renderer-only changes from
// data-volume growth.
//
// Usage:
//   node serve_frozen.mjs <siteDir> <frozenDir> <port>
//
// siteDir: the revision's checkout site/ directory (its public/ holds the
//   renderer's CSS/JS/HTML templates; its credits.mjs provides the
//   renderWall / renderWallHead / wallData functions for that revision).
// frozenDir: holds the frozen contributors.json + replay.json (generated
//   once from the last pre-virtualization full-wall revision).
//
// Behavior:
//   - The revision's renderWall (pre-virt) or renderWallHead (post-virt,
//     when the revision's credits.mjs exports it) is applied to the FROZEN
//     contributors.json and injected into #wall, matching worker.js
//     withWall but with frozen data.
//   - /contributors/replay.json serves the FROZEN replay.json.
//   - /contributors/wall.json serves wallData(frozenData) when the
//     revision supports it (post-virt).
//   - All other assets (CSS/JS/HTML/img) come from the revision's public/.
//
// This isolates changes in DOM construction, CSS, layout, font handling,
// JS execution, replay initialization, and image handling — the frozen
// data never changes.

import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { join, normalize, extname, resolve, sep } from "node:path";
import { injectProbe, probeWindowFromEnv, applyTestFlags } from "./probe.mjs";

const [, , siteArg, frozenArg, portArg] = process.argv;
const siteDir = resolve(siteArg);
const frozenDir = resolve(frozenArg);
const port = Number(portArg || 0);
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
  ".txt": "text/plain",
  ".webp": "image/webp",
  ".tsv": "text/tab-separated-values",
};

const WALL_PAGE = /^\/?docs\/(?:(zh|ja)\/)?contributors(?:\.html)?$/;

// Load the revision's credits.mjs for its render functions.
let credits;
try {
  credits = await import(`file:///${siteDir.replace(/\\/g, "/")}/credits.mjs`);
} catch (e) {
  console.error(`serve_frozen: cannot import credits.mjs: ${e.message}`);
  process.exit(2);
}
const { renderWall, wallData } = credits;
const renderWallHead = credits.renderWallHead || null; // may not exist pre-virt

// Load the frozen data.
let frozen;
try {
  frozen = JSON.parse(await readFile(join(frozenDir, "contributors.json"), "utf8"));
} catch (e) {
  console.error(`serve_frozen: cannot read frozen contributors.json: ${e.message}`);
  process.exit(2);
}
let frozenReplay = null;
try {
  frozenReplay = await readFile(join(frozenDir, "replay.json"), "utf8");
} catch {}

// Precompute the per-language wall content from frozen data using this
// revision's render functions. This is EXPENSIVE for a full wall (the
// renderer builds a large HTML string per language), so it is computed
// LAZILY on first request and memoized. The server listens immediately;
// otherwise a slow renderWall at startup would leave the port unbound and
// the browser would get connectionFailure when the measurement starts.
let _frozenWall = null;
let _frozenHead = null;
let _frozenWallJson = null;
function frozenWallFor(lang) {
  if (!_frozenWall) _frozenWall = Object.fromEntries(["en", "zh", "ja"].map((l) => [l, renderWall(frozen, l)]));
  return _frozenWall[lang] || null;
}
function frozenHeadFor(lang) {
  if (!renderWallHead) return null;
  if (!_frozenHead) _frozenHead = Object.fromEntries(["en", "zh", "ja"].map((l) => [l, renderWallHead(frozen, l)]));
  return _frozenHead[lang] || null;
}
function frozenWallJsonFor() {
  if (typeof wallData !== "function") return null;
  if (!_frozenWallJson) _frozenWallJson = Buffer.from(JSON.stringify(wallData(frozen)));
  return _frozenWallJson;
}

async function readUnder(root, rel) {
  const parts = rel.split("/").filter(Boolean);
  const target = resolve(root, ...parts);
  if (!(target === resolve(root) || target.startsWith(resolve(root) + sep))) return null;
  try {
    const st = await stat(target);
    if (!st.isFile()) return null;
    return await readFile(target);
  } catch {
    return null;
  }
}

async function wallContent(lang, wantAll) {
  // Track B uses frozen data: prefer the revision's lean head if it has one
  // and !wantAll, else the full table. Both are built from frozen data.
  if (!wantAll && renderWallHead) return frozenHeadFor(lang);
  return frozenWallFor(lang);
}

async function handle(req, res) {
  const u = new URL(req.url, "http://x");
  let pathname = decodeURIComponent(u.pathname).replace(/^\/+/, "");

  if (pathname === "contributors/replay.json") {
    if (frozenReplay) {
      res.writeHead(200, { "content-type": TYPES[".json"] });
      res.end(frozenReplay);
      return;
    }
    res.writeHead(404, { "content-type": "text/plain" });
    res.end("not found");
    return;
  }
  if (pathname === "contributors/wall.json") {
    const wj = frozenWallJsonFor();
    if (wj) {
      res.writeHead(200, { "content-type": TYPES[".json"] });
      res.end(wj);
      return;
    }
    res.writeHead(404, { "content-type": "text/plain" });
    res.end("not found");
    return;
  }

  const m = pathname.match(WALL_PAGE);
  if (m) {
    const lang = m[1] || "en";
    const wantAll = u.searchParams.get("all") === "1";
    const wall = await wallContent(lang, wantAll);
    const page = await readUnder(join(siteDir, "public"), extname(pathname) ? pathname : pathname + ".html");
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
    // Inject the document-start probe (see serve.mjs).
    body = injectProbe(body, PROBE_WINDOW_MS, PROBE_SETTLE_MS);
    res.writeHead(200, {
      "content-type": TYPES[".html"],
      "x-ff-test-flags": JSON.stringify({ ffNoWall: noWall, ffPauseReplay: pauseReplay }),
    });
    res.end(body);
    return;
  }

  if (!pathname) pathname = "index.html";
  let rel = pathname;
  if (!extname(rel)) rel += ".html";
  const buf = await readUnder(join(siteDir, "public"), rel);
  if (!buf) {
    res.writeHead(404, { "content-type": "text/plain" });
    res.end("not found");
    return;
  }
  res.writeHead(200, { "content-type": TYPES[extname(rel)] || "application/octet-stream" });
  res.end(buf);
}

const server = createServer((req, res) => {
  handle(req, res).catch((e) => {
    console.error(`serve_frozen: error ${req.url}: ${e.message}`);
    if (!res.headersSent) {
      res.writeHead(500, { "content-type": "text/plain" });
      res.end("internal error");
    }
  });
});
await new Promise((ok) => server.listen(port, "127.0.0.1", ok));
const actual = server.address().port;
console.log(`serve_frozen: listening on http://127.0.0.1:${actual} siteDir=${siteDir} frozenDir=${frozenDir}`);
console.log(`PORT=${actual}`);
