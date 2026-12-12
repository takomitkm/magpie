// The contributors page's finder, pagination and row links in real browsers:
// Chromium and WebKit, each language, 1280 and 390 wide, with script on and
// off. Not a *.test.mjs, so CI's `node --test site/*.test.mjs` (no browsers
// there) leaves it out; run it by hand where Playwright is on NODE_PATH,
// after `node site/credits-cli.mjs wall` has built public/contributors.json
// (or with WALL_JSON / REPLAY_JSON pointing at such files):
//   node site/wall.browser.mjs [screenshot-dir]
// The local server mirrors worker.js withWall: it renders the requested page
// (?p=N) or server search (?q=...) from the same fixture, and serves the
// generated search index at /contributors/search.json.
import { createServer } from "node:http";
import { readFile, mkdir } from "node:fs/promises";
import { createRequire } from "node:module";
import assert from "node:assert/strict";
import { renderWall, searchIndex, wallOrder, PAGE, SEARCH_MAX, wallPages } from "./credits.mjs";

const { chromium, webkit } = createRequire(import.meta.url)("playwright");
const pub = new URL("./public/", import.meta.url);
const shots = process.argv[2];
if (shots) await mkdir(shots, { recursive: true });
const data = JSON.parse(await readFile(process.env.WALL_JSON || new URL("contributors.json", pub), "utf8"));
const replay = await readFile(process.env.REPLAY_JSON || new URL("contributors/replay.json", pub)).then((b) => {
  const j = JSON.parse(b);
  // a build with no tagged releases has no replay frames to draw; treat it
  // the same as no replay.json rather than waiting for a button that never
  // appears (the replay data/code is covered by the unit tests regardless)
  return Array.isArray(j.v) && j.v.length ? b : null;
}).catch(() => null);
if (!replay) console.log("no replay data: the replay's checks are left out");
const index = searchIndex(data);
const indexJSON = JSON.stringify(index);
const pages = wallPages(data.people);
// the exact rows each page should hold, in the wall's own order
const order = wallOrder(data);
const expectedIds = (n) => order.ids.slice((n - 1) * PAGE, n * PAGE);

// A fixture's page, from the generated index, not from the old full DOM.
const pageOf = (id) => (index.find((e) => e.id === id) || {}).p || 1;
// Pick a fixture that is searchable by name and has enough changes to show
// details, so the test does not depend on one hard-coded historical name.
const fixture = index.find((e) => /^[A-Za-z][\w.-]{4,}$/.test(e.name) && e.k.length >= 1 && e.p > 1)
  || index.find((e) => /^[A-Za-z][\w.-]{4,}$/.test(e.name))
  || index[0];
const ROW = fixture.id;
const ROW_NAME = fixture.name;
const ROW_QUERY = ROW_NAME.replace(/[^A-Za-z0-9]/g, "").slice(0, 8).toLowerCase();
const ROW_PAGE = fixture.p;

const types = { html: "text/html; charset=utf-8", js: "text/javascript", css: "text/css", json: "application/json", svg: "image/svg+xml", png: "image/png", txt: "text/plain" };
const server = createServer(async (req, res) => {
  const url = new URL(req.url, "http://x");
  let p = decodeURIComponent(url.pathname).replace(/^\/+/, "");
  if (p === "contributors/replay.json" && replay) { res.writeHead(200, { "content-type": types.json }); res.end(replay); return; }
  if (p === "contributors/search.json") { res.writeHead(200, { "content-type": types.json }); res.end(indexJSON); return; }
  if (!/\.\w+$/.test(p)) p += ".html";
  try {
    let body = await readFile(new URL(p, pub));
    const m = p.match(/^docs\/(?:(zh|ja)\/)?contributors\.html$/);
    if (m) {
      const opts = { page: Number(url.searchParams.get("p")) || 1, q: url.searchParams.get("q") || "" };
      const table = renderWall(data, m[1] || "en", opts);
      body = String(body).replace(/<div id="wall">[\s\S]*?<\/div>/, () => `<div id="wall">${table}</div>`);
    }
    res.writeHead(200, { "content-type": types[p.split(".").pop()] || "application/octet-stream" });
    res.end(body);
  } catch {
    res.writeHead(404);
    res.end();
  }
});
await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
const base = `http://127.0.0.1:${server.address().port}`;

// dir, "1 person", finder placeholder, no-match, found(n), capped(n), "Page 1 of N"
const langs = {
  en: ["/docs/", "1 person", "Find a name", "No one matches that search.", (n) => `Found ${n}`, (n) => `Showing the first ${n} matches`, (p, n) => `Page ${p} of ${n}`],
  zh: ["/docs/zh/", "1 人", "查找名字", "没有找到匹配的人。", (n) => `找到 ${n} 人`, (n) => `仅显示前 ${n} 条结果`, (p, n) => `第 ${p} 页，共 ${n} 页`],
  ja: ["/docs/ja/", "1 人", "名前で探す", "一致する人はいません。", (n) => `${n} 人見つかりました`, (n) => `最初の ${n} 件のみ表示`, (p, n) => `${p} / ${n} ページ`],
};
let fails = 0, runs = 0;
const check = (name, fn) => { runs++; return Promise.resolve().then(fn).catch((e) => { fails++; console.log(`FAIL ${name}: ${e.message}`); }); };

const visible = (page, sel) => page.$eval(sel, (el) => {
  const r = el.getBoundingClientRect();
  const pad = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
  return { top: r.top, bottom: r.bottom, pad, h: innerHeight };
});
const rowsOf = (p) => p.locator("table.cw tbody tr");

for (const [ename, engine] of [["chromium", chromium], ["webkit", webkit]]) {
  const browser = await engine.launch();
  for (const width of [1280, 390]) {
    for (const [lang, [dir, one, ph, none, found, capped, of]] of Object.entries(langs)) {
      const name = `${ename} ${width} ${lang}`;
      const ctx = await browser.newContext({ viewport: { width, height: 800 } });
      const page = await ctx.newPage();
      const errors = [];
      page.on("pageerror", (e) => errors.push(String(e)));
      await check(name, async () => {
        // --- a cross-page anchor lands on the row, under the sticky bar ---
        await page.goto(base + dir + `contributors?p=${ROW_PAGE}#${ROW}`, { waitUntil: "load" });
        await page.waitForTimeout(200);
        let r = await visible(page, "#" + ROW);
        assert.ok(r.top >= r.pad - 2 && r.top < r.h / 2, `the linked row isn't in view: ${JSON.stringify(r)}`);
        assert.equal(await page.$eval("#" + ROW, (el) => el.matches(":target")), true, "not the target");
        const bg = await page.$eval(`#${ROW} > td`, (td) => getComputedStyle(td).backgroundColor);
        const plain = await page.$eval("table.cw tbody tr:not(:target) > td", (td) => getComputedStyle(td).backgroundColor);
        assert.notEqual(bg, plain, "the linked row isn't highlighted");
        // the row keeps its details: release links, a change list and a count
        assert.ok((await page.locator(`#${ROW} td ul li a`).count()) >= 1, "row has no release links");
        assert.ok((await page.locator(`#${ROW} .cw-who b`).textContent()).length > 0, "row has no name");
        if (shots) await page.screenshot({ path: `${shots}/${ename}-${width}-${lang}-anchor.png` });

        // --- initial page: bounded, paginated, finder visible ---
        await page.goto(base + dir + "contributors", { waitUntil: "load" });
        const input = page.locator("#cw-q");
        assert.equal(await input.isVisible(), true, "the field is hidden");
        assert.equal(await input.getAttribute("placeholder"), ph);
        const first = await rowsOf(page).count();
        assert.ok(first > 0 && first <= PAGE, `initial page has ${first} rows`);
        const ids1 = await rowsOf(page).evaluateAll((rs) => rs.map((r) => r.id));
        assert.deepEqual(ids1, expectedIds(1), "page 1 is not the wall's first slice");
        assert.equal(await page.locator(".cw-n").textContent(), "");
        assert.equal(await page.locator(".cw-nav").count(), 1, "no pagination navigation");
        assert.match(await page.locator(".cw-where").textContent(), /Page 1 of|第 1 页|1 \/ \d+ ページ|页码|ページ/);
        assert.ok((await page.locator('a.cw-pg[href="?p=2"]').count()) >= 1, "no next-page link");
        assert.equal(await page.locator('a.cw-pg[href="?p=1"]').count(), 0, "previous link on page 1");
        const fb = await input.boundingBox();
        assert.ok(fb.x >= 0 && fb.x + fb.width <= width, `field off screen: ${JSON.stringify(fb)}`);
        assert.ok((await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)) <= 0, "the page scrolls sideways");

        // --- page 2, a middle page and the last page: correct slices, bounded ---
        if (pages > 1) {
          await page.goto(base + dir + "contributors?p=2", { waitUntil: "load" });
          const second = await rowsOf(page).count();
          assert.ok(second > 0 && second <= PAGE, `page 2 has ${second} rows`);
          const ids2 = await rowsOf(page).evaluateAll((rs) => rs.map((r) => r.id));
          assert.deepEqual(ids2, expectedIds(2), "page 2 is not the wall's second slice");
          assert.ok((await page.locator('a.cw-pg[href="?p=1"]').count()) >= 1, "no previous-page link");
          const mid = Math.max(1, Math.floor(pages / 2));
          await page.goto(base + dir + `contributors?p=${mid}`, { waitUntil: "load" });
          assert.deepEqual(await rowsOf(page).evaluateAll((rs) => rs.map((r) => r.id)), expectedIds(mid), "middle page is not its slice");
          await page.goto(base + dir + `contributors?p=${pages}`, { waitUntil: "load" });
          const last = await rowsOf(page).count();
          assert.ok(last > 0 && last <= PAGE, `last page has ${last} rows`);
          assert.deepEqual(await rowsOf(page).evaluateAll((rs) => rs.map((r) => r.id)), expectedIds(pages), "last page is not the wall's last slice");
          if (data.people.length % PAGE) assert.ok(last < PAGE, `last page is full: ${last}`);
          assert.equal(await page.locator('a.cw-pg[href="?p=' + (pages + 1) + '"]').count(), 0, "next link past the last page");
          // out-of-range and invalid pages clamp to a bounded page
          await page.goto(base + dir + `contributors?p=${pages + 10}`, { waitUntil: "load" });
          assert.ok((await rowsOf(page).count()) <= PAGE, "out-of-range page is unbounded");
          await page.goto(base + dir + "contributors?p=abc", { waitUntil: "load" });
          assert.ok((await rowsOf(page).count()) <= PAGE, "invalid page is unbounded");
        }

        // --- global live search: links to the right page and row anchor ---
        await page.goto(base + dir + "contributors", { waitUntil: "load" });
        await input.fill(ROW_QUERY);
        await page.waitForSelector(".cw-hit a");
        const hits = await page.locator(".cw-hit a").evaluateAll((as) => as.map((a) => ({ href: a.getAttribute("href"), text: a.textContent })));
        assert.ok(hits.some((h) => h.href === `?p=${ROW_PAGE}#${ROW}` && h.text.toLowerCase().includes(ROW_QUERY.slice(0, 5))), JSON.stringify(hits));
        assert.match(await page.locator(".cw-n").textContent(), /^Found|^找到|見つかり/, "status not updated after search");
        if (shots) await page.screenshot({ path: `${shots}/${ename}-${width}-${lang}-find.png` });

        // clicking the cross-page result navigates to that page and row
        await page.locator(`.cw-hit a[href="?p=${ROW_PAGE}#${ROW}"]`).click();
        await page.waitForFunction((id) => !!document.getElementById(id), ROW);
        assert.match(page.url(), new RegExp(`\\?p=${ROW_PAGE}#`));
        r = await visible(page, "#" + ROW);
        assert.ok(r.top >= r.pad - 2 && r.top < r.h / 2, "the result didn't land on the row");

        // any case, a leading @, and NFKC-equivalent full-width characters
        await input.fill("@" + ROW_NAME.toUpperCase());
        await page.waitForSelector(".cw-hit a");
        assert.match(await page.locator(".cw-n").textContent(), /^Found|^找到|^.+見つかり/, "no hit count");
        const full = String(ROW_NAME).replace(/[A-Za-z0-9]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 0xfee0));
        await input.fill("＠" + full);
        await page.waitForFunction(() => {
          const t = document.querySelector(".cw-n").textContent;
          return t.startsWith("Found") || t.startsWith("找到") || t.includes("見つかり");
        });
        assert.ok((await page.locator(".cw-hit a").count()) >= 1, "Unicode query did not find the row");

        // aliases: a GitHub login, an X handle and a Discord name all find
        // the same person (the index carries all three, as data-k does)
        const aliasOf = (obj, login) => obj && (obj[login] ?? obj[login.toLowerCase()]);
        const aliasesOf = (obj, login) => {
          const v = aliasOf(obj, login);
          return (Array.isArray(v) ? v : [v]).filter(Boolean).map(String);
        };
        const withAliases = data.people.find((p) => p.github && aliasesOf(data.xAccounts, p.github).length && aliasesOf(data.discordNames, p.github).length);
        if (withAliases) {
          const aliases = [withAliases.github, ...aliasesOf(data.xAccounts, withAliases.github), ...aliasesOf(data.discordNames, withAliases.github)];
          for (const alias of aliases) {
            await input.fill(alias);
            await page.waitForTimeout(250);
            assert.ok((await page.locator(".cw-hit a").count()) > 0, `alias ${alias} did not find its person`);
          }
        }

        // a query matching many entries says more exist (12 suggestions shown)
        await input.fill("a");
        await page.waitForTimeout(300);
        const many = await page.locator(".cw-n").textContent();
        assert.ok(many.includes(capped(12)) || many.includes("Found") || many.includes("找到") || many.includes("見つかり"), `no status for broad query: ${many}`);
        assert.ok((await page.locator(".cw-hit a").count()) <= 12, "more than 12 suggestions");

        // no live match: useful message, no suggestions, page rows untouched
        const before = await rowsOf(page).count();
        await input.fill("zzqqxx-nobody");
        await page.waitForFunction((msg) => document.querySelector(".cw-n").textContent === msg, none);
        assert.equal(await page.locator(".cw-hit a").count(), 0, "suggestions left for no-match query");
        assert.equal(await rowsOf(page).count(), before, "live search must not remove page rows");
        assert.ok((await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)) <= 0, "the page scrolls sideways");

        // Escape on an ordinary page clears the field and suggestions in place
        await input.fill(ROW_QUERY);
        await page.waitForSelector(".cw-hit a");
        const urlBefore = page.url();
        await page.keyboard.press("Escape");
        assert.equal(await input.inputValue(), "");
        assert.equal(await page.locator(".cw-hit a").count(), 0);
        assert.equal(await page.locator(".cw-n").textContent(), "");
        assert.equal(page.url(), urlBefore, "Escape navigated on an ordinary page");

        // Escape on a server-rendered ?q= page returns to the ordinary list
        await page.goto(base + dir + `contributors?q=${encodeURIComponent(ROW_NAME)}`, { waitUntil: "load" });
        assert.equal(await input.inputValue(), ROW_NAME);
        const searched = await rowsOf(page).count();
        assert.ok(searched > 0 && searched <= SEARCH_MAX, `server search has ${searched} rows`);
        await input.focus();
        await page.keyboard.press("Escape");
        await page.waitForFunction(() => !new URL(location.href).searchParams.has("q"));
        assert.equal(page.url(), base + dir + "contributors", "Escape did not restore the plain path");
        assert.ok((await rowsOf(page).count()) <= PAGE, "the restored list is unbounded");

        // server no-match and truncation feedback, localized, in three paths
        await page.goto(base + dir + "contributors?q=zzqqxx-nobody", { waitUntil: "load" });
        assert.ok((await page.locator(".cw-wrap.cw-empty").textContent()).includes(none), "wrong no-match message");
        await page.goto(base + dir + "contributors?q=a", { waitUntil: "load" });
        const cappedStatus = await page.locator(".cw-n").textContent();
        if (index.filter((e) => e.k.some((k) => k.includes("a"))).length > SEARCH_MAX) {
          assert.ok(cappedStatus.includes(capped(SEARCH_MAX)), `no truncation feedback: ${cappedStatus}`);
          assert.ok((await page.locator(".cw-n").textContent()).includes(found(index.filter((e) => e.k.some((k) => k.includes("a"))).length)));
        }
        assert.ok((await rowsOf(page).count()) <= SEARCH_MAX, "server search is unbounded");

        // an empty-normalized server query is a bounded ordinary page
        for (const q of ["@", "@@", "%20", "%E3%80%80"]) {
          await page.goto(base + dir + `contributors?q=${q}`, { waitUntil: "load" });
          assert.ok((await rowsOf(page).count()) <= PAGE, `?q=${q} rendered every row`);
          assert.equal(await page.locator(".cw-nav").count(), 1, `?q=${q} hid pagination`);
        }

        // --- the replay still works with one page of rows ---
        if (replay) {
          await page.goto(base + dir + `contributors?p=${ROW_PAGE}`, { waitUntil: "load" });
          await page.waitForSelector("#replay .rp-full");
          await page.evaluate(() => scrollTo({ top: document.getElementById("replay").offsetTop - 120, behavior: "instant" }));
          const beforeR = await page.evaluate(() => ({ y: scrollY, h: document.getElementById("replay").getBoundingClientRect().height, top: document.getElementById("list").getBoundingClientRect().top }));
          await page.click("#replay .rp-full");
          await page.waitForTimeout(400);
          const big = await page.evaluate(() => {
            const b = document.getElementById("replay").getBoundingClientRect(), st = document.querySelector("#replay .rp-stage"), bar = document.querySelector("#replay .rp-bar").getBoundingClientRect();
            return { x: b.left, y: b.top, w: b.width, h: b.height, vw: innerWidth, vh: innerHeight, cv: st.querySelector("canvas").width / Math.min(2, devicePixelRatio || 1), sw: st.clientWidth, barBottom: bar.bottom, pressed: document.querySelector("#replay .rp-full").getAttribute("aria-pressed"), list: document.getElementById("list").getBoundingClientRect().top, sy: scrollY, ov: getComputedStyle(document.documentElement).overflow };
          });
          assert.ok(Math.abs(big.x) < 1 && Math.abs(big.y) < 1 && Math.abs(big.w - big.vw) < 1 && Math.abs(big.h - big.vh) < 1, `not the whole window: ${JSON.stringify(big)}`);
          assert.ok(Math.abs(big.barBottom - big.vh) < 1, `the bar isn't at the bottom: ${JSON.stringify(big)}`);
          assert.ok(Math.abs(big.cv - big.sw) < 2, `the picture wasn't drawn at the new size: ${JSON.stringify(big)}`);
          assert.equal(big.pressed, "true");
          assert.equal(big.ov, "hidden", "the page behind still scrolls");
          assert.ok(Math.abs(big.sy - beforeR.y) < 1 && Math.abs(big.list - beforeR.top) < 1, `the page behind moved: ${JSON.stringify([beforeR, big])}`);
          if (shots) await page.screenshot({ path: `${shots}/${ename}-${width}-${lang}-full.png` });
          await page.keyboard.press("Escape");
          const back = await page.evaluate(() => ({ y: scrollY, h: document.getElementById("replay").getBoundingClientRect().height, big: document.getElementById("replay").classList.contains("rp-big"), focus: document.activeElement.className, top: document.getElementById("list").getBoundingClientRect().top }));
          assert.ok(!back.big && Math.abs(back.h - beforeR.h) < 1 && Math.abs(back.y - beforeR.y) < 1 && Math.abs(back.top - beforeR.top) < 1, `not given back as it was: ${JSON.stringify([beforeR, back])}`);
          assert.match(back.focus, /rp-full/);
        }
        assert.equal(errors.length, 0, errors.join("\n"));
      });
      await ctx.close();

      // --- a stale index response cannot reopen suggestions after clearing ---
      runs++;
      const raceCtx = await browser.newContext({ viewport: { width, height: 800 } });
      const rp = await raceCtx.newPage();
      await check(`${name} stale index`, async () => {
        await rp.route("**/contributors/search.json", async (route) => {
          await new Promise((ok) => setTimeout(ok, 600));
          await route.fulfill({ status: 200, contentType: "application/json", body: indexJSON });
        });
        await rp.goto(base + dir + "contributors", { waitUntil: "load" });
        const rin = rp.locator("#cw-q");
        await rin.fill(ROW_QUERY);
        await rp.waitForTimeout(180); // debounce fires, index fetch is delayed
        await rin.fill("");           // the query is cleared before it resolves
        await rp.keyboard.press("Escape");
        await rp.waitForTimeout(800); // the old response resolves here
        assert.equal(await rp.locator(".cw-hit a").count(), 0, "a stale result reopened after clearing");
        assert.equal(await rp.locator(".cw-n").textContent(), "", "stale status left behind");
      });
      await raceCtx.close();

      // --- no script: ordinary links and GET search, still bounded ---
      const off = await browser.newContext({ viewport: { width, height: 800 }, javaScriptEnabled: false });
      const p2 = await off.newPage();
      await check(`${name} no script`, async () => {
        await p2.goto(base + dir + "contributors", { waitUntil: "load" });
        assert.equal(await p2.locator(".cw-find").isVisible(), true, "the field is hidden without script");
        const n = await rowsOf(p2).count();
        assert.ok(n > 0 && n <= PAGE, `no-script page has ${n} rows`);
        assert.equal(await p2.locator(".cw-nav a.cw-pg").count() > 0, true, "no pagination links without script");
        if (shots) await p2.screenshot({ path: `${shots}/${ename}-${width}-${lang}-noscript.png` });
        // pagination is an ordinary link: WebKit does not always commit a
        // click on a query-only href without JS, so check the link is a real
        // <a href="?p=2"> and follow that same href to prove the server
        // renders page 2 from it
        const nextHref = await p2.locator('a.cw-pg[href="?p=2"]').first().getAttribute("href");
        assert.ok(nextHref && nextHref.includes("p=2"), "no page-2 link without script");
        await p2.goto(base + dir + "contributors" + nextHref, { waitUntil: "load" });
        assert.ok(p2.url().includes("p=2"), "the page-2 link did not lead to page 2");
        assert.ok((await rowsOf(p2).count()) <= PAGE, "no-script page 2 is unbounded");
        // the finder submits a GET search, rendered by the server
        await p2.goto(base + dir + "contributors", { waitUntil: "load" });
        await p2.fill("#cw-q", ROW_NAME);
        await p2.press("#cw-q", "Enter");
        await p2.waitForURL(/[?]q=/);
        assert.ok((await rowsOf(p2).evaluateAll((rs) => rs.map((r) => r.id))).includes(ROW), "no-script search missed the row");
        assert.ok((await rowsOf(p2).count()) <= SEARCH_MAX, "no-script search is unbounded");
        assert.equal(await p2.inputValue("#cw-q"), ROW_NAME);
        // no-match, and an ordinary row anchor on its own page
        await p2.goto(base + dir + "contributors?q=zzqqxx-nobody", { waitUntil: "load" });
        assert.ok((await p2.locator(".cw-wrap.cw-empty").textContent()).includes(none));
        await p2.goto(base + dir + `contributors?p=${ROW_PAGE}#${ROW}`, { waitUntil: "load" });
        const r = await visible(p2, "#" + ROW);
        assert.ok(r.top >= 0 && r.top < r.h, `the linked row isn't in view without script: ${JSON.stringify(r)}`);
      });
      await off.close();
    }
  }
  await browser.close();
}
server.close();
console.log(`${runs - fails}/${runs} ok`);
process.exit(fails ? 1 : 0);
