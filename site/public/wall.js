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
  let index = null, loading = null, results = null;
  const loadIndex = () => {
    if (index) return Promise.resolve(index);
    if (loading) return loading;
    loading = fetch(INDEX).then((r) => (r.ok ? r.json() : [])).catch(() => []).then((v) => (index = v));
    return loading;
  };
  const closeResults = () => { if (results) { results.remove(); results = null; } };
  // the matches, a few at a time, as links to the page each one is on
  function showResults(q) {
    closeResults();
    q = norm(q);
    if (!q) return;
    const hits = (index || []).filter((e) => matches(e.k || [e.name], q)).slice(0, 12);
    if (!hits.length) { count.textContent = ""; return; }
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
    if (!q) { closeResults(); count.textContent = ""; return; }
    count.textContent = "…";
    timer = setTimeout(() => loadIndex().then(() => showResults(q)), 120);
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && input.value) { e.preventDefault(); input.value = ""; closeResults(); count.textContent = ""; }
  });
  addEventListener("click", (e) => { if (!e.target.closest(".cw-find, .cw-hit")) closeResults(); });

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
