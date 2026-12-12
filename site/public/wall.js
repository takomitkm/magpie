// The contributors page's finder, for a wall the server paginates (credits.mjs
// renderWall, worker.js withWall: ?p=N shows PAGE rows, ?q= shows a search).
// The finder is a GET form, so it works with no script: typing a name and
// pressing Enter loads ?q=name, and the server renders every matching row
// (across all pages, capped at SEARCH_MAX). With script, the finder searches
// the whole list at once — it reads /contributors/search.json (credits-cli.mjs
// search index: every person's keys and the page their row is on) — and
// shows the matches as links to the page each one is on, so no search needs
// every row in the DOM. A row a link or the replay lands on (#rowid) that
// sits on another page is found the same way and the page is loaded for it.
(function () {
  function norm(s) {
    return String(s == null ? "" : s).normalize("NFKC").trim().replace(/^@+/, "").trim().toLowerCase();
  }
  // keys are what a row is found by, normalised; q as typed
  function matches(keys, q) {
    q = norm(q);
    if (!q) return true;
    for (const k of keys) if (k.includes(q)) return true;
    return false;
  }
  function rowKeys(name, also) {
    return [norm(name)].concat(String(also || "").split(/\s+/).filter(Boolean).map(norm));
  }
  if (typeof module === "object" && module.exports) module.exports = { norm, matches, rowKeys };
  if (typeof document === "undefined") return;

  // words the finder says, in the page's language (credits.mjs WORDS has the
  // same server-side search strings); the status is the form's aria-live span
  const L = { zh: { more: (n) => `还有 ${n} 人`, none: "没有找到匹配的人。", found: (n) => `找到 ${n} 人`, capped: (n) => `仅显示前 ${n} 条结果` }, ja: { more: (n) => `ほか ${n} 人`, none: "一致する人はいません。", found: (n) => `${n} 人見つかりました`, capped: (n) => `最初の ${n} 件のみ表示` } }[(document.documentElement.lang || "").slice(0, 2)] || { more: (n) => `${n} more`, none: "No one matches that search.", found: (n) => `Found ${n}`, capped: (n) => `Showing the first ${n} matches` };

  const form = document.querySelector(".cw-find");
  const wrap = document.querySelector(".cw-wrap");
  if (!form || !wrap) return;
  const input = form.querySelector("input");
  const count = form.querySelector(".cw-n");
  const rows = Array.from(wrap.querySelectorAll("tbody tr"), (el) => {
    const b = el.cells[0] && el.cells[0].querySelector("b");
    return { el, keys: rowKeys(b ? b.textContent : "", el.dataset.k) };
  });

  // --- a whole-list search, read once, lazily ---
  const INDEX = "/contributors/search.json";
  let index = null, loading = null, results = null, gen = 0;
  const loadIndex = () => {
    if (index) return Promise.resolve(index);
    if (loading) return loading;
    loading = fetch(INDEX).then((r) => (r.ok ? r.json() : [])).catch(() => []).then((v) => (index = v));
    return loading;
  };
  const closeResults = () => { if (results) { results.remove(); results = null; } };
  // the matches, a few at a time, as links to the page each one is on
  function showResults(q, since) {
    closeResults();
    q = norm(q);
    // A query that changed while the index was loading owns this render;
    // a superseded one must not reopen after Escape or a newer keystroke.
    if (!q || since !== gen) return;
    const all = (index || []).filter((e) => matches(e.k || [e.name], q));
    if (!all.length) { count.textContent = L.none; return; }
    const hits = all.slice(0, 12);
    count.textContent = all.length > hits.length
      ? `${L.found(all.length)} — ${L.capped(hits.length)} · ${L.more(all.length - hits.length)}`
      : L.found(all.length);
    results = document.createElement("div");
    results.className = "cw-hit";
    for (const h of hits) {
      const a = document.createElement("a");
      a.href = "?p=" + h.p + "#" + encodeURIComponent(h.id);
      a.textContent = h.name;
      results.appendChild(a);
    }
    form.after(results);
  }
  let timer = 0;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = norm(input.value);
    gen++;
    if (!q) { closeResults(); count.textContent = ""; return; }
    count.textContent = "…";
    const since = gen;
    timer = setTimeout(() => loadIndex().then(() => showResults(q, since)), 120);
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && input.value) {
      e.preventDefault();
      gen++;
      clearTimeout(timer);
      input.value = "";
      closeResults();
      count.textContent = "";
      // A page the server rendered from ?q= still shows filtered rows; the
      // cleared input alone can't bring the ordinary list back. Go to the
      // page's own path (preserving its language) without a history entry.
      if (new URL(location.href).searchParams.has("q")) {
        location.replace(location.pathname);
      }
    }
  });
  addEventListener("click", (e) => { if (!e.target.closest(".cw-find, .cw-hit")) { gen++; closeResults(); count.textContent = ""; } });

  // --- a row's card (usemagpie.ai/c/<id>, cards.js): its link is put in the
  // row a pointer or focus reaches and the row a link lands on, so the
  // page's HTML carries none of them ---
  const CARD = { zh: "贡献卡", ja: "カード" }[(document.documentElement.lang || "").slice(0, 2)] || "Card";
  function card(tr) {
    if (!tr || !tr.id || tr.dataset.card) return;
    const via = tr.querySelector(".cw-via");
    if (!via) return;
    tr.dataset.card = "1";
    const a = document.createElement("a");
    a.className = "cw-card";
    a.href = "/c/" + encodeURIComponent(tr.id);
    a.textContent = CARD;
    via.after(a);
  }
  const rowOf = (e) => e.target.closest && e.target.closest(".cw-wrap tbody tr");
  wrap.addEventListener("pointerover", (e) => card(rowOf(e)));
  wrap.addEventListener("focusin", (e) => card(rowOf(e)));

  // --- a row a link, the replay or the finder lands on (#rowid) ---
  function land() {
    let h;
    try { h = decodeURIComponent(location.hash.slice(1)); } catch (e) { return; }
    if (!h) return;
    const el = document.getElementById(h);
    if (el) {
      if (el.closest(".cw-wrap") === wrap) { card(el); el.scrollIntoView(); }
      return;
    }
    // not on this page (another page, or an id that isn't a row's): find
    // the page it is on and go there, then the row lands on load
    loadIndex().then(() => {
      const e = (index || []).find((x) => x.id === h) || (index || []).find((x) => matches(x.k || [x.name], h));
      if (e) location.replace("?p=" + e.p + "#" + encodeURIComponent(e.id));
    });
  }
  addEventListener("hashchange", land);
  land();
})();
