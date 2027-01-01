"use strict";
/* All text reaches the page through text nodes, never as HTML, so a company
   name, headline or AI answer can never run as code. */
const $ = id => document.getElementById(id);
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") Object.assign(el.style, v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat(9).filter(x => x !== null && x !== undefined && x !== false));
  return el;
}
/* Like replaceChildren, but accepts nested lists and skips empty entries. */
const put = (el, ...kids) => el.replaceChildren(...kids.flat(9).filter(x => x !== null && x !== undefined && x !== false));
const nf = d => new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }), NF = [nf(0), nf(1), nf(2), nf(3)];
const fmt = (v, d = 2) => v === null || v === undefined ? "–" : NF[d].format(v);
const rs = (v, d = 0) => v === null || v === undefined ? "–" : (v < 0 ? "−₹" : "₹") + fmt(Math.abs(v), d);
const signed = (v, d = 2, unit = "%") => v === null || v === undefined ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), d) + unit;
const short = v => Math.abs(v) >= 1e7 ? fmt(v / 1e7, 2) + " cr" : Math.abs(v) >= 1e5 ? fmt(v / 1e5, 1) + " L" : fmt(v, 0);
const tone = v => v > 0 ? "up" : v < 0 ? "down" : "";
const num = (v, cls = "") => h("span", { class: "n " + cls }, v);

const S = { boot: null, state: null, view: "large", settings: {}, sel: null, rows: [], results: null, sort: ["", 0], detail: null, style: "", bt: null, seen: 0,
  lists: {}, scanAt: 0, btAt: 0, fetchAt: 0, reviewAt: 0, checkedAt: 0, span: "5M", candles: {}, only: "", movers: null, moverTimer: 0, ai: null, job: 0, shown: 0, want: "", index: null, form: {}, picks: {}, quoteTimer: 0 };

/* On the server a link opens here, in the browser that asked for it. */
const openLink = async (...args) => { const url = await ask("open_link", ...args); if (url) window.open(url, "_blank", "noopener"); };
async function ask(method, ...args) {
  let r;
  try { r = await window.pywebview.api[method](...args); } catch { r = { ok: false, error: "The app did not answer. Restart it if this continues" }; }
  if (!r.ok) { const e = new Error(r.error); e.kind = r.url_kind; throw e; }
  return r.data;
}
const attempt = async (fn, button) => {
  if (button) button.disabled = true;
  try { return await fn(); } catch (e) { toast(e.message, "bad"); if (e.kind === "cdsl") cdslDialog(); return undefined; } finally { if (button) button.disabled = false; }
};
function toast(text, kind = "info") {
  const el = h("div", { class: "toast " + kind }, h("span", { class: "grow" }, text), h("button", { "aria-label": "Dismiss", onclick: () => el.remove() }, "✕"));
  $("toasts").append(el); if (kind !== "bad") setTimeout(() => el.remove(), 7000); while ($("toasts").children.length > 5) $("toasts").firstChild.remove();
}
function dialog(build, wide) { const d = $("dialog"); d.className = wide ? "wide" : ""; put(d, build(() => d.close())); if (!d.open) d.showModal(); }

/* ---------- top bar and navigation ---------- */
const IST = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
function tick() { const c = $("clock"); if (c) c.textContent = IST.format(new Date()); const f = document.querySelector("#bar .feed"); if (f && S.state) { const now = feedCell(S.state); f.title = now.title; put(f, ...now.childNodes); } }
/* A price that follows the market by itself. show(price, day, ts) gives its new [text, class]. */
const live = (symbol, v, show, cls = "") => { const el = num(v, cls); el.dataset.live = symbol; el.show = show; return el; };
const livePrice = (symbol, v) => live(symbol, fmt(v), p => [fmt(p)]), liveDay = (symbol, v) => live(symbol, signed(v), (p, d) => [signed(d), tone(d)], tone(v));
/* Both halves of a holding's row: its profit moves with the price. */
const liveProfit = (x, text) => live(x.symbol, text(x.pnl, x.pnl_pct), p => { const pnl = x.pnl + (p - x.price) * x.qty; return [text(pnl, (x.qty < 0 ? -1 : 1) * 100 * (p / x.avg - 1)), tone(pnl)]; }, tone(x.pnl));
/* A sum over holdings that moves with their prices. show(change) gives its new [text, class]. */
const liveSum = (rows, show) => { const [text, cls] = show(0), el = h("span", { class: "sum " + (cls || "") }, text); el.sum = prices => { const [t, c = ""] = show(rows.reduce((n, x) => n + (prices[x.symbol] ? (prices[x.symbol][0] - x.price) * x.qty : 0), 0)); el.textContent = t; el.className = "sum " + c; }; return el; };
const liveDayProfit = x => x.day_pnl === null || x.day_pnl === undefined ? num("–") : follows(x) ? live(x.symbol, signed(x.day_pnl, 0, ""), p => { const v = x.day_pnl + (p - x.price) * x.qty; return [signed(v, 0, ""), tone(v)]; }, tone(x.day_pnl)) : num(signed(x.day_pnl, 0, ""), tone(x.day_pnl));
const follows = x => x.kind !== "mf" && x.kind !== "bond" && (!x.exchange || x.exchange === "NSE");
async function followPrices() {
  const s = S.state, open = s?.market === "Open" && s.realtime && !s.feed_error && !document.hidden;
  if (open) try {
    const t = await ask("ticks", [...new Set([...document.querySelectorAll("[data-live]")].map(e => e.dataset.live))]);
    if (t.tick_at && S.state === s) Object.assign(s, { tick_at: t.tick_at, tick_age: t.tick_age, stream: t.stream, got: Date.now() });
    for (const e of document.querySelectorAll("[data-live]")) {
      const q = t.prices[e.dataset.live]; if (!q) continue;
      const [text, cls = ""] = e.show(...q); if (e.textContent !== text) e.textContent = text; if (e.className !== "n " + cls) e.className = "n " + cls;
    }
    for (const e of document.querySelectorAll(".sum")) e.sum(t.prices);
  } catch { /* the price cell in the top bar reports it */ }
  setTimeout(followPrices, open ? S.state.stream ? 250 : 1000 : 2000);
}
function drawTop() {
  const s = S.state; if (!s) return;
  document.body.classList.toggle("power", s.power);
  const cell = (label, title, ...kids) => h("div", { class: "cell", title }, h("span", {}, label), h("div", {}, ...kids)), open = s.market === "Open";
  put($("bar"), h("div", { class: "brand" }, "Skymoney"), h("div", { class: "clock n", id: "clock", title: "Indian Standard Time" }),
    s.indices.map(x => h("button", { class: "cell plain", title: "Show all indices", onclick: () => go("index") }, h("span", {}, x.label), h("div", {}, livePrice(x.symbol, x.price), " ", live(x.symbol, signed(x.day), (p, d) => [signed(d), tone(d) + " day"], tone(x.day) + " day")))),
    h("div", { class: "cell", title: "Trading hours on NSE and BSE, Monday to Friday except exchange holidays" }, h("div", { class: "market " + (open ? "open" : s.market === "Closed" ? "shut" : "") }, s.holiday ? "Closed, holiday" : s.market), h("span", { class: "hours" }, "Open hours 9:15 am to 3:30 pm")),
    feedCell(s));
  put($("bar-end"),
    s.money ? cell("Account", s.power ? "Cash you can trade with in Zerodha" : "Pretend cash you can still spend", num(rs(s.money.cash))) : h("div", { class: "cell feed down cut", title: s.money_error || "" }, s.money_error || ""),
    s.power && h("button", { class: "btn bad small", disabled: s.halted, title: "Cancel open orders and block new buys", onclick: e => attempt(async () => { const r = await ask("halt"); toast(`Halted. ${r.cancelled} open orders cancelled${r.failed ? `, ${r.failed} could not be cancelled: check Kite` : ""}`, r.failed ? "bad" : "good"); poll(); }, e.target) }, s.halted ? "Halted" : "Halt trading"),
    autoButtons(s.auto), S.boot.test_only ? h("span", { class: "tag only", title: "This Skymoney never trades real money" }, "TEST money") : h("div", { class: "mode", role: "group", "aria-label": "Trading mode" },
      h("button", { "aria-pressed": String(!s.power), onclick: () => s.power && setMode(false) }, "TEST"),
      h("button", { "aria-pressed": String(s.power), onclick: () => s.power || powerDialog() }, "POWER")));
  const calm = s.score?.state !== "pause", key = JSON.stringify([s.alarms, calm || s.score.why]); if (key !== S.alarmKey) { S.alarmKey = key; put($("alarms"), (s.alarms || []).map(([k, text]) => h("div", {}, h("b", {}, "Check now"), h("span", { class: "grow" }, text), h("button", { class: "btn small", onclick: e => attempt(() => ask("dismiss_alarm", k), e.target).then(poll) }, "I have dealt with it"))),
    !calm && h("div", { class: "pause" }, h("b", {}, "Pause"), h("span", { class: "grow" }, s.score.why + "."), h("button", { class: "btn small", onclick: () => go("score") }, "See the scorecard"))); }
  tick();
}
/* Names the price source in use and when its latest NIFTY price traded. */
function feedCell(s) {
  const age = s.tick_age === null ? null : s.tick_age + (Date.now() - s.got) / 1000, watch = s.market === "Open" && s.realtime, stuck = watch && (age === null || age > 60), late = watch && age > 12;
  const [word, cls] = s.feed_error ? ["Price problem", "bad"] : !s.realtime ? ["15 min late", "late"] : stuck ? ["Not updating", "bad"] : late ? ["Prices delayed", "late"] : s.feed_note ? ["Backup, live", "late"] : ["Live prices", "good"];
  const why = s.feed_error || (s.feed_note ? `Using Upstox because: ${s.feed_note}` : s.feed_label + (watch && s.feed === "upstox" ? s.stream ? ", each price as it changes" : ", asking every few seconds while the live stream connects" : ""));
  return h("button", { class: "cell plain feed", title: `${why}${s.tick_at ? `. Latest NIFTY price traded at ${IST.format(s.tick_at * 1000)}` : ""}`, onclick: () => go("settings") }, h("span", { class: "source " + cls }, word), h("div", { class: "cut" }, s.feed_short, " ", s.tick_at ? num(IST.format(s.tick_at * 1000), "dim") : null));
}
/* Search lives outside drawTop so typing is never interrupted by a refresh. */
const KIND = { equity: "Stock", etf: "ETF", bond: "Bond", mf: "Mutual fund", index: "Index" };
function drawSearch() { searchBox($("search"), "found", "Search stocks, ETFs, bonds, funds, indices", "Search the market", openFound); }
function searchBox(slot, id, hint, label, open, only) {
  let found = [], at = -1, turn = 0, wait = 0;
  const list = h("div", { class: "found", id, role: "listbox", hidden: true });
  const box = h("input", { type: "text", placeholder: hint, "aria-label": label, role: "combobox", "aria-controls": id, "aria-expanded": "false", autocomplete: "off", spellcheck: "false" });
  const show = on => { list.hidden = !on; box.setAttribute("aria-expanded", String(on)); };
  const pickOne = r => { show(false); box.value = ""; box.blur(); open(r); };
  const paint = () => { put(list, found.length ? found.map((r, i) => h("button", { role: "option", "aria-selected": String(i === at), onmousedown: e => { e.preventDefault(); pickOne(r); } }, h("div", { class: "grow cut" }, h("b", {}, r.kind === "equity" || r.kind === "etf" ? r.symbol : r.name), (r.kind === "equity" || r.kind === "etf") && h("span", { class: "dim" }, "  " + r.name)), h("span", { class: "faint" }, r.kind === "equity" ? S.boot.segments[r.segment] : KIND[r.kind]), r.price !== null && num(fmt(r.price)))) : h("p", { class: "dim" }, "Nothing on NSE matches that.")); show(true); };
  const run = async () => { const text = box.value.trim(), mine = ++turn; if (!text) return show(false); try { const r = await ask("search", text); if (mine !== turn || !box.value.trim()) return; found = only ? r.filter(only) : r; at = found.length ? 0 : -1; paint(); } catch (e) { toast(e.message, "bad"); } };
  box.addEventListener("input", () => { clearTimeout(wait); wait = setTimeout(run, 160); });
  box.addEventListener("focus", () => box.value.trim() && run()); box.addEventListener("blur", () => show(false));
  box.addEventListener("keydown", e => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); if (found.length) { at = (at + (e.key === "ArrowDown" ? 1 : -1) + found.length) % found.length; paint(); } }
    else if (e.key === "Enter" && found[at] && !list.hidden) pickOne(found[at]);
    else if (e.key === "Escape") { e.stopPropagation(); box.value = ""; show(false); box.blur(); }
  });
  put(slot, box, list);
}
function openFound(r) { go(r.segment); r.kind === "index" ? selectIndex(r.symbol) : select(r.symbol); }
function drawNav() {
  const item = (key, label) => h("button", { "aria-current": S.view === key ? "page" : null, onclick: () => go(key) }, label);
  put($("nav"), item("movers", "Top performers"), ...Object.entries(S.boot.segments).map(([k, v]) => item(k, v)), item("index", "Index"), h("hr"), item("portfolio", "Portfolio"), item("automation", "Automation"), item("bot", "Live bot"), item("momentum", "Momentum"), item("backtest", "Backtest"), item("score", "Scorecard"), item("settings", "Settings"),
    h("p", { class: "maker" }, "Developed by:", h("b", {}, "Kunal Kashyap"), "Entrepreneur & Builder", h("br"), "Founder & CEO, Campus2Job"));
  $("nav").querySelector("[aria-current=page]")?.scrollIntoView({ inline: "center", block: "nearest" });  // on a phone the sections are a strip
}
function go(view) { S.view = view; S.sort = ["", 0]; S.shown = 0; closeSide(); drawNav(); draw(); }
function draw() { ({ portfolio: drawPortfolio, momentum: drawMomentum, backtest: drawBacktest, score: drawScore, settings: drawSettings, index: drawIndex, movers: drawMovers, bot: drawBot, automation: drawAutomation }[S.view] || drawScan)(); }
async function setMode(on, phrase) { const r = await attempt(() => ask("power", on, phrase || "").then(() => true)); if (r) { closeSide(); S.rows = []; S.results = null; await poll(); toast(on ? "POWER mode is on. Orders you confirm use real money." : "Back in TEST mode"); draw(); } return r; }
function powerDialog() {
  if (!S.boot.power_allowed) return toast("Real trading only works in the desktop app");
  if (!S.state.connections.kite) { toast("Connect Zerodha first, in Settings"); return go("settings"); }
  dialog(close => { const box = h("input", { type: "text", autocomplete: "off", placeholder: "POWER", "aria-label": "Type POWER" });
    return h("form", { onsubmit: async e => { e.preventDefault(); if (await setMode(true, box.value)) close(); } }, h("h1", {}, "Switch to real money"),
      h("p", { class: "dim" }, `Orders you confirm will go to your Zerodha account. Your limits: ${rs(S.settings.power_max_order)} per order, ${S.settings.power_max_daily_orders} orders a day, and no more buying after losing ${rs(S.settings.power_max_daily_loss)} in a day.`),
      h("p", { class: "dim" }, "The live bot only shows signals. Automation can send only real trades you approved one by one, and only after you also switch on Allow real orders on its page. The app always reopens in TEST mode."), h("label", { class: "field" }, "Type POWER to continue", box),
      h("div", { class: "foot" }, h("button", { class: "btn", type: "button", onclick: close }, "Stay in TEST"), h("button", { class: "btn real" }, "Turn on POWER"))); });
}
function cdslDialog() { dialog(close => h("div", { class: "stack" }, h("h1", {}, "Approve the sale at CDSL"), h("p", { class: "dim" }, "Selling shares from your demat needs your approval on the depository's own page. Approve it there, then place the sale again."), h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Not now"), h("button", { class: "btn main", onclick: () => { attempt(() => openLink("cdsl")); close(); } }, "Open approval page")))); }

/* ---------- scan ---------- */
const SMALLEST = 10, BIGGEST_TEST = 1000;
function loadList(key) {
  const have = S.lists[key]; if (have && !(have.why && Date.now() - have.at > 60000)) return have;  // a list that failed is asked for again after a minute
  const keep = l => { S.lists[key] = l; if (S.view === key || S.view === "backtest") draw(); return l; };
  return S.lists[key] = ask("listing", key).then(keep).catch(e => { toast(e.message, "bad"); return keep({ why: e.message, at: Date.now() }); });
}
const listOf = key => { const l = loadList(key); return l?.rows ? l : null; };
const waitTime = (n, key) => { const m = n * (["large", "mid", "small"].includes(key) ? .7 : .4) / 60; return m < 1.5 ? "about a minute" : `about ${Math.round(m)} minutes`; };
function controls(key, button, onrun, cap = Infinity) {
  const p = S.picks[key] ||= { count: 50, sector: "" }, list = listOf(key), why = S.lists[key]?.why, groups = {};
  for (const r of list?.rows || []) groups[r.sector] = (groups[r.sector] || 0) + 1;
  if (p.sector && list && !groups[p.sector]) p.sector = "";
  const total = list ? (p.sector ? groups[p.sector] : list.rows.length) : 0, most = Math.min(total || 200, cap), least = Math.min(SMALLEST, most);
  const clamp = v => Math.max(least, Math.min(most, Math.round(v) || least)), box = h("input", { type: "number", min: String(least), max: String(most), step: "1", value: String(clamp(p.count)), "aria-label": "How many to analyse" });
  const note = h("span", { class: "faint" }), say = () => { const n = clamp(p.count); set.disabled = Number(box.value) === n; note.textContent = !list ? why ? "List not loaded" : "Loading the list…" : `of ${fmt(most, 0)}` + (n > 200 && key !== "bond" ? `, ${waitTime(n, key)} the first time` : ""); };
  const commit = () => { const asked = Number(box.value), v = clamp(asked); p.count = v; box.value = v; say(); if (asked !== v) toast(asked > v ? `${fmt(v, 0)} is the most available here` : `${v} is the fewest: stocks are judged against each other`); };
  const set = h("button", { class: "btn small", title: "Use this number", onclick: commit }, "Set"), step = d => { const now = Number(box.value) || 0; box.value = clamp(d > 0 ? Math.floor(now / 10) * 10 + 10 : Math.ceil(now / 10) * 10 - 10); say(); };
  box.addEventListener("input", say); box.addEventListener("keydown", e => { if (e.key === "Enter") commit(); if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); step(e.key === "ArrowUp" ? 1 : -1); } }); say();
  const sector = h("select", { "aria-label": "Sector", onchange: e => { p.sector = e.target.value; S.shown = 0; draw(); } }, h("option", { value: "" }, key === "mf" ? "All categories" : "All sectors"), Object.entries(groups).sort((a, b) => b[1] - a[1]).map(([name, n]) => h("option", { value: name, selected: name === p.sector }, `${name} (${n})`)));
  return [h("div", { class: "count" }, h("span", { class: "dim" }, "Top"), h("div", { class: "spin" }, box, h("div", {}, h("button", { "aria-label": "10 more", onclick: () => step(1) }, "▲"), h("button", { "aria-label": "10 fewer", onclick: () => step(-1) }, "▼"))), set, note), sector,
    why ? h("button", { class: "btn main", onclick: () => { delete S.lists[key]; draw(); } }, "Try again") : h("button", { class: "btn main", disabled: S.state?.job.running || !list, onclick: e => { if (Number(box.value) !== p.count) commit(); attempt(() => onrun(p), e.target).then(poll); } }, button)];
}
const fetchButton = () => h("button", { class: "btn", disabled: S.state?.job.running, title: "Download the latest stock lists and find new or removed names", onclick: e => attempt(() => ask("fetch_market"), e.target).then(poll) }, "Fetch market");
function fetchDialog(r) {
  const when = new Date(r.since * 1000).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }), changed = r.sections.filter(x => x.added.length || x.left.length);
  const names = (label, list, cls) => list.length > 0 && h("p", {}, h("span", { class: cls }, `${label}: `), h("span", { class: "dim" }, list.slice(0, 25).map(x => x.symbol.startsWith("MF") && /\d$/.test(x.symbol) ? x.name : x.symbol).join(", ") + (list.length > 25 ? ` and ${list.length - 25} more` : "")));
  dialog(close => h("div", { class: "stack" }, h("h1", {}, "Market lists are up to date"), h("p", { class: "dim" }, changed.length ? `Changes since ${when}, using prices of ${r.day}.` : `Nothing has joined or left since ${when}. Prices are of ${r.day}.`),
    h("div", { class: "report" }, table([["Section"], ["Before", 1], ["Now", 1], ["Joined", 1], ["Left", 1]], r.sections.map(x => h("tr", {}, h("td", {}, x.label), [[x.before], [x.now], [x.added.length, x.added.length ? "up" : "faint"], [x.left.length, x.left.length ? "down" : "faint"]].map(([v, c]) => h("td", { class: "r" }, num(fmt(v, 0), c)))))),
      changed.map(x => h("details", {}, h("summary", {}, x.label), names("Joined", x.added, "up"), names("Left", x.left, "down")))),
    r.failed > 0 && h("p", { class: "note warn" }, "Some lists could not be downloaded, so an older copy is still in use. Try again later."),
    h("p", { class: "faint" }, "A new IPO appears here on the evening of its first trading day. Large cap is always the 100 biggest companies and mid cap the next 150, so a newcomer pushes another company down."),
    h("div", { class: "foot" }, h("button", { class: "btn main", onclick: close }, "Done"))));
}
function jobBar() { const j = S.state?.job; if (!j?.running) return null; return h("div", { class: "job" }, h("div", { class: "row" }, h("span", { class: "grow" }, j.text), j.total > 0 && num(`${fmt(j.done, 0)} of ${fmt(j.total, 0)}`, "dim"), h("button", { class: "btn small", onclick: e => { e.target.disabled = true; e.target.textContent = "Stopping…"; ask("stop_job"); } }, "Stop")), h("div", { class: "bar" }, h("i", { style: { width: (j.total ? 100 * j.done / j.total : 4) + "%" } }))); }
function voteBar(r, wide) {
  const part = (v, cls) => v > 0 && h("i", { class: cls, style: { flex: String(v) } });
  return h("div", { class: "vote" + (wide ? " wide" : "") }, h("div", { class: "track" }, part(r.buy, "i-up"), part(r.hold, "i-flat"), part(r.sell, "i-down")),
    h("div", { class: "row n" }, h("span", { class: "up" }, `Buy ${r.buy}%`), r.hold !== null && h("span", { class: "dim" }, `Hold ${r.hold}%`), h("span", { class: "grow" }), h("span", { class: "down" }, `Sell ${r.sell}%`)));
}
const INTRO = {
  large: "The 100 largest companies on NSE by market value, largest first.", mid: "The 150 companies after the largest 100.", small: "Every other company on NSE, largest first. Those far down the list are tiny and hard to sell.",
  penny: "Shares under your penny price, ranked by how much money trades in them. Many are cheap for good reason, and some are manipulated.",
  etf: "Exchange-traded funds, ranked by trading value. Also checks whether each trades above or below what it holds.",
  bond: "Government and sovereign gold bonds that trade on NSE, judged on yield against similar bonds.",
  mf: "Direct growth plans, ranked against their own category.", new: "Companies listed in the past year, including demergers. Short history means weaker signals.",
};
/* Rows arrive in blocks as you scroll: a section can hold thousands. */
const BLOCK = 120;
function rowsInto(body, scroller, rows, make) {
  let n = 0; const add = upto => { if (n >= rows.length) return; const part = rows.slice(n, upto); body.append(...part.map(make)); n += part.length; S.shown = n; };
  add(Math.max(BLOCK, S.shown)); scroller.addEventListener("scroll", () => { if (scroller.scrollTop + scroller.clientHeight > scroller.scrollHeight - 900) add(n + BLOCK); }, { passive: true });
}
function sorted(rows, val) {
  const [k, dir] = S.sort; if (!k) return rows;
  const blank = v => v === null || v === undefined || v === "";
  return [...rows].sort((a, b) => { const x = val(a, k), y = val(b, k); if (blank(x) || blank(y)) return blank(x) - blank(y); return (typeof x === "string" ? x.localeCompare(String(y)) : x - y) * dir; });
}
function heads(cols) { const [sk, dir] = S.sort; return h("thead", {}, h("tr", {}, cols.map(([label, k, right, wide]) => h("th", { class: (right ? "r " : "") + (wide ? "wide-only" : "") }, k ? h("button", { onclick: () => { S.sort = [k, sk === k ? -dir : k === "name" ? 1 : -1]; draw(); } }, label + (sk === k ? dir > 0 ? " ↑" : " ↓" : "")) : label)))); }
function drawScan() {
  const key = S.view, income = key === "bond" || key === "mf", list = listOf(key), main = $("main"), keep = main.dataset.view === key ? main.querySelector(".scroll")?.scrollTop || 0 : 0, sector = S.picks[key]?.sector;
  const top = h("div", { class: "head" }, h("h1", {}, S.boot.segments[key]), controls(key, "Analyse", p => ask("scan", key, p.count, p.sector)), h("div", { class: "grow" }), fetchButton());
  main.dataset.view = key; const fits = r => !sector || r.sector === sector, done = S.results?.segment === key ? S.rows.filter(fits) : [], seen = new Set(done.map(r => r.symbol)), rest = (list?.rows || []).filter(r => fits(r) && !seen.has(r.symbol));
  if (!list && !done.length) return put(main, top, jobBar(), h("div", { class: "empty" }, h("p", {}, S.lists[key]?.why ? `The list could not be loaded: ${S.lists[key].why}` : "Loading the list…")));
  const cols = income ? [["Name", "name"], ["Verdict", "action"], ["Price", "price", 1], ["Score", "buy"], ["Why", "", 0, 1]]
    : [["Name", "name"], ["Verdict", "action"], ["Price", "price", 1], ["Day", "day", 1, 1], ["60 days", "", 0, 1], ["Business", "health_score"], ["Votes", S.only === "SELL" ? "sell" : "buy"], ["Past hit rate", "hit", 1, 1], ["Target", "gain", 1], ["Stop", "risk", 1], ["Hold", "days", 1, 1]];
  const pl = r => r.action === "SELL" && !r.owned ? r.short : r.exact || r.plan, val = (r, k) => k === "gain" ? pl(r)?.gain_pct : k === "risk" ? pl(r)?.risk_pct : k === "days" ? pl(r)?.max_days : k === "name" && !income ? r.symbol : r[k];
  const make = r => h("tr", { class: "pick" + (r.action ? "" : " raw"), tabindex: "0", "data-symbol": r.symbol, "aria-selected": String(S.sel === r.symbol), onclick: () => select(r.symbol), onkeydown: e => e.key === "Enter" && select(r.symbol) },
    h("td", { class: "name" }, h("div", {}, h("b", {}, income ? r.name : r.symbol), r.owned && h("span", { class: "dim" }, "  owned")), h("div", { class: "faint" }, income ? r.sector : r.name)),
    h("td", {}, r.action && h("span", { class: "act " + r.action.split(" ")[0] }, r.action[0] + r.action.slice(1).toLowerCase()), r.top && h("span", { class: "rank", title: "Among the strongest Buys of this list. The backtest and the scorecard use only these" }, `#${r.top}`)), h("td", { class: "r" }, num(fmt(r.price))),
    income ? [h("td", {}, r.action && voteBar(r)), h("td", { class: "dim wide-only" }, r.action && h("div", { class: "cut", style: { maxWidth: "430px" } }, r.notes[0]))]
      : [h("td", { class: "r wide-only" }, num(signed(r.day), tone(r.day))), !r.action ? [h("td", { class: "wide-only" }), h("td"), h("td"), h("td", { class: "wide-only" }), h("td"), h("td"), h("td", { class: "wide-only" })] : [h("td", { class: "wide-only" }, spark(r.spark)), h("td", {}, r.health, r.health_score !== null && [" ", num(r.health_score, "faint")]), h("td", {}, voteBar(r)),
        h("td", { class: "r wide-only", title: `${r.base}% on average for this group` }, num(fmt(r.hit, 0) + "%")), levelCells(r, pl(r))]]);
  const count = a => done.filter(r => r.action === a).length, best = done.filter(r => r.top).length, shown = S.only && !income ? done.filter(r => S.only === "TOP" ? r.top : r.action === S.only) : done, body = h("tbody"), scroll = h("div", { class: "scroll" }, h("table", {}, heads(cols), body));
  const about = done.length ? `${fmt(done.length, 0)} analysed${rest.length ? `, ${fmt(rest.length, 0)} not analysed yet` : ""}. ` + (income ? key === "mf" ? "Scores rest on past returns against similar funds, and past winners often fade. Do not put everything into one hot sector." : "Yields are estimates: check the exact maturity date before buying." : `Prices to ${S.results.day}. "Votes" is the share of strategies on each side. "Past hit rate" is how often similar votes made money over the next ${tradingDays(S.results.view.days)}, after costs.` + (best ? ` #1 to #${best} are the strongest Buys, and the backtest buys only those.` : "") + (S.only === "SELL" ? S.results.view.key === "6M" ? " Sell means a steady fall that could be sold short for the same day. Target and stop are for that trade." : " Sell means most votes point down for that time. Where a target is shown, a short sale for the same day is possible." : ""))
    : `${INTRO[key]} Prices are the close of ${list.day}. Press Analyse for verdicts, targets and stop losses.`;
  const chips = done.length > 0 && !income && h("div", { class: "chips", role: "group", "aria-label": "Show only" }, [["", `All ${done.length}`], ...(best ? [["TOP", `Strongest ${best}`]] : []), ...["BUY", "SELL", "WATCH", "AVOID"].map(a => [a, `${word(a)} ${count(a)}`])].map(([a, l]) => h("button", { class: "act " + a, "aria-pressed": String(S.only === a), onclick: () => { S.only = a; S.shown = 0; S.sort = a === "SELL" ? ["buy", 1] : ["", 0]; draw(); } }, l)));
  put(main, top, jobBar(), h("div", { class: "about dim" }, chips, !income && moodLine(done.length > 0), h("p", {}, about)), scroll);
  rowsInto(body, scroll, sorted(S.only && done.length && !income ? shown : [...done, ...rest], val), make); scroll.scrollTop = keep;
}

/* Which candles the votes come from. Results made in the other mood say so. */
const MOOD_NAME = { long: "Longterm", intraday: "Intraday" }, tradingDays = n => n === 1 ? "trading day" : `${n} trading days`, candleTo = v => v?.to ? ` up to ${new Date(v.to + "+05:30").toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" })}` : "";
const intraday = () => S.settings.mood === "intraday", moodRange = () => S.boot.moods[S.settings.mood];
function moodLine(done) {
  const v = done ? S.results.view : null, stale = v && v.key !== moodRange(), r = S.boot.ranges[moodRange()];
  return h("p", { class: "note" + (stale || intraday() ? " warn" : "") }, h("b", {}, `${MOOD_NAME[S.settings.mood]} mood. `), stale ? `These verdicts were made on ${v.candle}, for the next ${v.next}. Press Analyse to redo them on ${r.candle}. ` : intraday() ? `The strategies read ${r.candle}${v ? candleTo(v) : ""} and speak for the next trading day only. ${S.boot.short_range_note} ` : "The strategies read daily candles, for holds of months. ", h("button", { class: "link", onclick: () => go("settings") }, "Change"));
}
const word = a => ({ SHORT: "Short sale", COVER: "Buy back" }[a] || a[0] + a.slice(1).toLowerCase());
const levelCells = (r, p) => p ? [h("td", { class: "r" }, num(fmt(p.target)), h("div", { class: "faint n" }, (p.side === "SELL" ? "−" : "+") + fmt(p.gain_pct, 1) + "%")), h("td", { class: "r" }, num(fmt(p.stop)), h("div", { class: "faint n" }, (p.side === "SELL" ? "+" : "−") + fmt(p.risk_pct, 1) + "%")),
  h("td", { class: "r wide-only" }, h("div", {}, p.side === "SELL" ? "Today only" : p.label), h("div", { class: "faint" }, p.side === "SELL" ? "Short sale" : r.exact ? r.plan?.label || "" : ""))] : [h("td", { class: "r" }, "–"), h("td", { class: "r" }, "–"), h("td", { class: "r wide-only" }, "–")];

/* ---------- live charts ---------- */
const SPAN_TITLE = { "1D": "Today, or the last session", "5D": "Last 5 sessions", "1W": "One week", "1M": "One month", "5M": "Five months", "10M": "Ten months", "1Y": "One year", "5Y": "Five years, one candle a week", "10Y": "Ten years, one candle a month" };
const charts = new Set();
const planLines = p => p ? [{ name: "Target", value: p.target, color: "--up", ink: "--up-ink" }, { name: "Stop loss", value: p.stop, color: "--down", ink: "--down-ink" }, { name: p.side === "SELL" ? "Sell at" : "Entry", value: p.entry, color: "--ink-2", ink: "--ink" }] : [];
function myLines(m) {
  if (!m) return []; const out = [];
  if (m.qty) out.push({ name: m.qty < 0 ? "I sold short at" : "I bought at", value: m.entry, color: "--blue", ink: "--blue-ink" }, m.target && { name: "My target", value: m.target, color: "--up", ink: "--up-ink" }, m.stop && { name: "My stop loss", value: m.stop, color: "--down", ink: "--down-ink" });
  for (const o of m.orders || []) out.push(o.price && { name: `Waiting ${o.side.toLowerCase()}`, value: o.price, color: "--blue", ink: "--blue-ink", dash: true }, o.target && { name: "Its target", value: o.target, color: "--up", ink: "--up-ink", dash: true }, o.stop && { name: "Its stop loss", value: o.stop, color: "--down", ink: "--down-ink", dash: true });
  return out.filter(Boolean);
}
/* One chart with its range buttons. It follows live prices for as long as it is on the page. */
function chartBlock(kind, symbol, plan, zones, tall) {
  const spans = Object.keys(S.boot.spans).filter(k => kind !== "mf" || !S.boot.spans[k]); if (!spans.includes(S.span)) S.span = "5M";
  const holder = h("div", { class: "chart", style: { minHeight: (tall || 280) + "px" } }, h("p", { class: "dim" }, "Loading the chart…")), note = h("span", { class: "faint grow" }), tabs = h("div", { class: "tabs spans" }), c = { kind, symbol, view: null, at: 0 };
  const paint = d => {
    if (d.rows.length < 2) return put(holder, h("p", { class: "dim" }, "Too few trades to draw this range. Try a longer one."));
    const mine = myLines(d.marks), own = d.marks?.qty, lines = own && !S.both ? mine : [...mine, ...planLines(plan)];
    c.view = candleChart(d, zones, lines, tall || 280); c.view.show(lines, own ? d.marks.opened : null); put(holder, c.view);
    put(note, d.source + (d.live && S.state?.market === "Open" ? ", live" : ""), own && plan && h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!S.both, onchange: e => { S.both = e.target.checked; paint(d); } }), "Show the suggested plan too"));
  };
  c.load = async quiet => {
    const span = S.span, id = symbol + "|" + span, had = S.candles[id]; c.at = Date.now(); put(tabs, spans.map(k => h("button", { title: SPAN_TITLE[k], "aria-pressed": String(k === S.span), onclick: () => { S.span = k; c.view = null; c.load(); } }, k)));
    if (had && !quiet) paint(had); else if (!quiet) put(holder, h("p", { class: "dim" }, "Loading the chart…"));
    try { const d = await ask("chart", kind, symbol, span); S.candles[id] = d; if (span === S.span) paint(d); } catch (e) { if (!had && span === S.span) put(holder, h("p", { class: "dim" }, e.message)); }
  };
  c.el = h("div", { class: "chartbox" }, h("div", { class: "pickrow" }, h("span", { class: "faint" }, "Chart"), tabs), holder, h("div", { class: "row" }, note, !tall && h("button", { class: "link", onclick: () => chartDialog(kind, symbol, plan, zones) }, "Larger")));
  charts.add(c); c.load(); return c.el;
}
function chartDialog(kind, symbol, plan, zones) { dialog(close => h("div", { class: "stack" }, h("div", { class: "row" }, h("h1", { class: "grow" }, symbol), h("button", { class: "btn small", "aria-label": "Close chart", onclick: close }, "✕")), chartBlock(kind, symbol, plan, zones, Math.max(300, Math.min(560, window.innerHeight - 260)))), true); }
async function followCharts() {
  const open = S.state?.market === "Open", live = S.state?.realtime, asked = {};
  for (const c of [...charts]) {
    if (!c.el.isConnected) { if (Date.now() - c.at > 5000) charts.delete(c); continue; }
    if (!open || document.hidden) continue;
    if (Date.now() - c.at > (c.kind === "index" ? 15000 : 60000)) c.load(true);
    else if (live && c.view && ["equity", "etf", "bond", "index"].includes(c.kind)) { try { const q = await (asked[c.symbol] ||= ask("quote", c.symbol)); if (q) c.view?.tick(q.price, q.ts); } catch { /* the top bar already reports feed trouble */ } }
  }
}

/* ---------- top performers ---------- */
const STOPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 2700, 3600], UNIT = { sec: 1, min: 60, hrs: 3600 };
const everyText = s => s < 60 ? `${s} second${s === 1 ? "" : "s"}` : s < 3600 ? `${fmt(s / 60, s % 60 ? 1 : 0)} minute${s === 60 ? "" : "s"}` : "1 hour";
function drawMovers() {
  const main = $("main"); main.dataset.view = "movers"; clearTimeout(S.moverTimer);
  const chosen = S.settings.movers_every, unit = S.unit ||= chosen < 60 ? "sec" : chosen < 3600 ? "min" : "hrs", near = STOPS.reduce((a, b) => Math.abs(b - chosen) < Math.abs(a - chosen) ? b : a);
  const keep = async v => { const n = Math.max(1, Math.min(3600, Math.round(v))); const r = await attempt(() => ask("save_settings", { movers_every: n })); if (r) { S.settings = r; S.unit = n < 60 ? "sec" : n < 3600 ? "min" : "hrs"; toast(`Refreshing every ${everyText(n)}`, "good"); } drawMovers(); };
  const slide = h("input", { type: "range", min: "0", max: String(STOPS.length - 1), step: "1", value: String(STOPS.indexOf(near)), "aria-label": "Refresh every", oninput: e => told.textContent = everyText(STOPS[e.target.value]), onchange: e => keep(STOPS[e.target.value]) }), told = h("span", { class: "n told" }, everyText(chosen));
  const box = h("input", { type: "number", min: "0", step: "any", value: String(+(chosen / UNIT[unit]).toFixed(2)), "aria-label": "Refresh time", onkeydown: e => e.key === "Enter" && keep(Number(e.target.value) * UNIT[S.unit]), onchange: e => keep(Number(e.target.value) * UNIT[S.unit]) });
  const units = h("div", { class: "tabs" }, ["sec", "min", "hrs"].map(u => h("button", { "aria-pressed": String(u === unit), onclick: () => { S.unit = u; const n = Number(box.value) * UNIT[u]; n >= 1 && n <= 3600 ? keep(n) : drawMovers(); } }, u.toUpperCase())));
  const show = S.settings.movers_show, sizes = h("div", { class: "tabs" }, [10, 20].map(n => h("button", { "aria-pressed": String(show === n), onclick: async () => { S.settings = await attempt(() => ask("save_settings", { movers_show: n })) || S.settings; drawMovers(); } }, `Top ${n}`)));
  put(main, h("div", { class: "head" }, h("h1", {}, "Top performers"), sizes, h("div", { class: "refresh" }, h("span", { class: "dim" }, "Refresh every"), slide, told, box, units), h("button", { class: "btn", onclick: async e => { const d = await attempt(() => ask("movers", true), e.target); if (d) fillMovers(d); } }, "Refresh now"),
      h("button", { class: "btn main", id: "movers-go", disabled: S.state?.job.running, title: "Run the full analysis on the shares listed here, and on nothing else", onclick: e => attempt(() => ask("analyse_movers"), e.target).then(poll) }, "Analyse these")),
    h("div", { id: "job-slot" }, [jobBar()].filter(Boolean)), h("div", { class: "about dim", id: "movers-note" }, "Loading today's moves…"), h("div", { class: "scroll pad" }, h("div", { id: "movers" }), h("div", { id: "mood", class: "block" })));
  if (S.movers) fillMovers(S.movers);
  followMovers(); ask("market_news").then(fillMood).catch(() => { });
}
async function followMovers() {
  clearTimeout(S.moverTimer); if (S.view !== "movers") return;
  try { const d = await ask("movers"); if (S.view !== "movers") return; if (!S.movers || d.at !== S.movers.at || d.error !== S.movers.error || !$("movers").firstChild) fillMovers(d); S.movers = d; } catch (e) { const n = $("movers-note"); if (n) n.textContent = e.message; }
  S.moverTimer = setTimeout(followMovers, S.state?.market === "Open" ? Math.max(1000, Math.min(5000, S.settings.movers_every * 1000)) : 15000);
}
function fillMovers(d) {
  S.movers = d; const show = S.settings.movers_show, at = d.at ? IST.format(d.at * 1000) : "–", day = x => new Date(x.day + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
  const slower = d.live && d.every > d.chosen + .5 ? ` Right now it refreshes every ${everyText(Math.round(d.every))}, because ${S.state?.realtime ? "Upstox allows only 2,000 requests in 30 minutes" : "free prices are 15 minutes late anyway"}.` : "";
  put($("movers-note"), d.error && h("p", { class: "down" }, d.error), h("p", {}, d.live ? `Live, last refreshed at ${at}.` : `The market is closed, so these are final prices. They refresh by themselves from 9:15 am on the next trading day.`, slower, ` Only shares above ₹${fmt(S.settings.penny_price, 0)} that trade at least ₹2 crore a day are counted.`, d.note && ` ${d.note}.`),
    d.checked.at > 0 && h("p", {}, `Analysed at ${CLOCK_SHORT.format(d.checked.at * 1000)}.`, d.checked.missed.length > 0 && ` Not possible for ${d.checked.missed.join(", ")}: no price history, or in no section the engine judges.`));
  const block = (rows, buy, title, now) => h("div", { class: "block" }, h("h2", {}, h("span", { class: "act " + (buy ? "BUY" : "SELL") }, buy ? "Buy side" : "Sell side"), h("span", { class: "dim" }, `  ${title}`)), rows.length ? table([["", 1], ["Stock"], ["Price", 1], ["Change", 1], ["Traded", 1], ["Engine says"]], rows.slice(0, show).map((r, i) =>
    h("tr", { class: "pick", tabindex: "0", "data-symbol": r.symbol, "aria-selected": String(S.sel === r.symbol), onclick: () => openMover(r), onkeydown: e => e.key === "Enter" && openMover(r) }, h("td", { class: "r" }, num(String(i + 1), "faint")), h("td", { class: "name" }, h("div", {}, h("b", {}, r.symbol)), h("div", { class: "faint" }, r.locked || r.name)), h("td", { class: "r" }, now ? livePrice(r.symbol, r.price) : num(fmt(r.price))), h("td", { class: "r" }, now ? liveDay(r.symbol, r.day) : num(signed(r.day), tone(r.day))), h("td", { class: "r" }, num("₹" + short(r.turnover), "dim")), h("td", {}, r.verdict ? h("span", { class: "act " + r.verdict.split(" ")[0] }, word(r.verdict)) : h("span", { class: "faint" }, "Not analysed"))))) : h("p", { class: "dim" }, "None."));
  const part = (x, name) => x && [h("h1", { class: "when" }, name, h("span", { class: "dim" }, `  ${day(x)}`)), h("div", { class: "pair" }, block(x.up, true, `highest rise, top ${show}`, x.live), block(x.down, false, `biggest fall, top ${show}`, x.live))];
  put($("movers"), part(d.today, d.live ? "Today" : "Latest trading day"), part(d.before, "The trading day before"), h("p", { class: "note" }, "These lists show what already moved, not what will move next. Press Analyse these to see what the engine says about each one: it often disagrees with the price move. Then click a share for the full details."));
}
function fillMood(m) { const box = $("mood"); if (!box || !m.rows.length) return; put(box, h("h2", {}, "Market news"), h("p", { class: "dim" }, `${m.count} market headlines in two days. By a simple count of good and bad words, the mood is ${m.word.toLowerCase()}.`), newsList(m.rows.slice(0, 15))); }
const newsList = rows => h("ul", { class: "news" }, rows.map(n => h("li", {}, h("span", { class: "act " + (n.tone > .12 ? "BUY" : n.tone < -.12 ? "SELL" : "") }, n.tone > .12 ? "Good" : n.tone < -.12 ? "Bad" : "Neutral"), h("div", {}, n.title, h("div", { class: "faint" }, `${n.source}, ${n.at ? DAY_NAME.format(n.at * 1000) : n.date}`)))));
function openMover(r) {
  const symbol = r.symbol; if (r.seen_in === "board") return select(symbol, true);
  if (r.seen_in && S.rows.some(x => x.symbol === symbol) && S.results) { go(S.results.segment); return select(symbol); }
  S.sel = symbol; S.form = {}; document.querySelectorAll("tr.pick").forEach(t => t.setAttribute("aria-selected", String(t.dataset.symbol === symbol))); drawPreview(symbol);
}

/* ---------- indices ---------- */
async function drawIndex() {
  const main = $("main"), stale = !S.index || Date.now() - S.index.at > (S.state?.realtime ? 5000 : 60000);
  if (main.dataset.view !== "index") put(main, h("div", { class: "head" }, h("h1", {}, "Index")), h("div", { class: "empty" }, h("p", {}, "Loading the indices…")));
  main.dataset.view = "index";
  if (stale) { const rows = await attempt(() => ask("indices")); if (!rows) return; S.index = { rows, at: Date.now() }; if (S.view !== "index") return; }
  const p = S.picks.index ||= { sector: "" }, all = S.index.rows, groups = [...new Set(all.map(r => r.sector))], rows = all.filter(r => !p.sector || r.sector === p.sector), keep = main.querySelector(".scroll")?.scrollTop || 0;
  const cols = [["Index", "name"], ["Type", "sector", 0, 1], ["Value", "price", 1], ["Day", "day", 1], ["P/E", "pe", 1, 1], ["P/B", "pb", 1, 1], ["Dividend yield", "dy", 1, 1], ["Updated", "at", 1]], body = h("tbody"), cell = (v, cls) => h("td", { class: "r" + (cls || "") }, v);
  const make = r => h("tr", { class: "pick", tabindex: "0", "data-symbol": r.symbol, "aria-selected": String(S.sel === r.symbol), onclick: () => selectIndex(r.symbol), onkeydown: e => e.key === "Enter" && selectIndex(r.symbol) }, h("td", { class: "name long" }, h("b", {}, r.name)), h("td", { class: "dim wide-only" }, r.sector), cell(r.chart ? livePrice(r.symbol, r.price) : num(fmt(r.price))), cell(r.chart ? liveDay(r.symbol, r.day) : num(signed(r.day), tone(r.day))), cell(num(r.pe ? fmt(r.pe) : ""), " wide-only"), cell(num(r.pb ? fmt(r.pb) : ""), " wide-only"), cell(num(r.dy ? fmt(r.dy) + "%" : ""), " wide-only"), cell(num(r.at, "faint")));
  const scroll = h("div", { class: "scroll" }, h("table", {}, heads(cols), body));
  put(main, h("div", { class: "head" }, h("h1", {}, "Index"), h("select", { "aria-label": "Type", onchange: e => { p.sector = e.target.value; drawIndex(); } }, h("option", { value: "" }, `All types (${all.length})`), groups.map(g => h("option", { value: g, selected: g === p.sector }, g)))),
    h("p", { class: "about dim" }, "Every index NSE publishes, plus the main BSE ones. The well-known ones update through the day. The rest show their last close."), scroll);
  S.shown = rows.length; rowsInto(body, scroll, sorted(rows, (r, k) => r[k]), make); scroll.scrollTop = keep;
}
async function selectIndex(name) {
  S.sel = name; S.detail = null; clearInterval(S.quoteTimer);
  const d = await attempt(() => ask("index_detail", name)); if (!d || S.sel !== name) return;
  if (!S.index) { const rows = await attempt(() => ask("indices")); if (!rows || S.sel !== name) return; S.index = { rows, at: Date.now() }; }
  const r = S.index.rows.find(x => x.symbol === name); if (!r) return toast("No recent value for that index", "bad");
  document.querySelectorAll("tr.pick").forEach(t => t.setAttribute("aria-selected", String(t.dataset.symbol === name)));
  const side = $("side"); side.hidden = false; document.body.classList.add("open");
  put(side, h("section", { class: "title" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", { class: "cut" }, r.name), h("div", { class: "dim" }, `${r.exchange}, ${r.sector.toLowerCase()}`)), closeButton()), h("div", { class: "row" }, num(fmt(r.price)), num(signed(r.day), tone(r.day)), num(r.at, "faint"))),
    r.chart && h("section", {}, chartBlock("index", r.name, null, null)),
    (r.pe || r.pb || r.dy) && h("section", {}, h("dl", { class: "facts" }, fact("P/E", r.pe ? fmt(r.pe) : "–"), fact("P/B", r.pb ? fmt(r.pb) : "–"), fact("Dividend yield", r.dy ? fmt(r.dy) + "%" : "–"))),
    h("section", {}, h("p", { class: "note" }, "An index is a measure of the market, so it cannot be bought itself." + (d.etfs.length ? " These ETFs follow it:" : "")), d.etfs.map(x => h("button", { class: "link left", onclick: () => openFound({ segment: "etf", kind: "etf", symbol: x.symbol }) }, `${x.symbol}, ${x.name}`))));
  side.scrollTop = 0;
}

/* ---------- detail ---------- */
/* The details pane keeps at least SIDE_LEAST, and the list LIST_LEAST. Dragged further than that, the pane covers the list. */
const SIDE_LEAST = 340, LIST_LEAST = 320;
function sideWidth(px) {
  const most = innerWidth - $("nav").offsetWidth - LIST_LEAST, full = px > most + LIST_LEAST / 3, body = document.body; body.classList.toggle("full", full);
  if (!full) { S.settings.side_width = px ? Math.round(Math.min(most, Math.max(SIDE_LEAST, px))) : 0; if (px) body.style.setProperty("--side", S.settings.side_width + "px"); else body.style.removeProperty("--side"); }
  const b = $("wide"); if (b) { b.textContent = full ? "⇥" : "⇤"; b.title = full ? "Show the list again" : "Cover the list"; b.setAttribute("aria-label", b.title); }
}
const keepWidth = () => { if (!document.body.classList.contains("full")) ask("save_settings", { side_width: S.settings.side_width }).catch(() => {}); };
const sideFull = on => sideWidth(on ? Infinity : S.settings.side_width);
function gripReady() {
  const g = $("grip"), body = document.body; g.title = "Drag to change the width. Double-click for the usual width"; sideWidth(S.settings.side_width);
  g.addEventListener("pointerdown", e => { if (e.button) return; e.preventDefault(); g.focus(); g.setPointerCapture(e.pointerId); body.classList.add("dragging"); });
  g.addEventListener("pointermove", e => { if (body.classList.contains("dragging")) sideWidth(Math.max(1, innerWidth - e.clientX)); });
  g.addEventListener("lostpointercapture", () => { body.classList.remove("dragging"); keepWidth(); });
  g.addEventListener("dblclick", () => { sideWidth(0); keepWidth(); });
  g.addEventListener("keydown", e => { const step = { ArrowLeft: 40, ArrowRight: -40 }[e.key]; if (!step) return; e.preventDefault(); const full = body.classList.contains("full"); if (full) { if (step < 0) sideFull(false); } else sideWidth($("side").offsetWidth + step); keepWidth(); });
}
function closeSide() { S.sel = null; S.auto = null; S.detail = null; $("side").hidden = true; document.body.classList.remove("open"); sideFull(false); clearInterval(S.quoteTimer); }
/* An approved trade of the automation opens beside whatever is on the screen: its numbers at
   once, and the full analysis as soon as it is ready. */
async function openTrade(p) {
  if (A.bell) toggleBell(false);
  const b = p.body, symbol = p.symbol, period = b.period && b.period !== "SHORT" ? b.period : b.product === "MIS" ? "intraday" : "6M", range = rangeOf(period), style = b.short ? "SHORT" : b.period || "";
  if (b.kind === "mf" || b.kind === "bond") return drawPreview(symbol, true);
  const ready = await ask("detail", symbol, false, range).catch(() => null);
  if (ready && ready.at * 1000 > Date.now() - 6 * 3600e3) return select(symbol, false, range, style);
  S.auto = { symbol, period, style }; await drawPreview(symbol, true); loadTrade();
}
/* The app does one long job at a time, so this waits for its turn. */
function loadTrade() { const a = S.auto; if (!a) return; if (S.sel !== a.symbol) { S.auto = null; return; } if (S.state.job.running || S.wantRange) return; S.auto = null; S.wantRange = { symbol: a.symbol, period: a.period, style: a.style, board: false }; attempt(() => ask("analyse_range", a.symbol, a.period)).then(id => { if (id === undefined && S.wantRange?.symbol === a.symbol) S.wantRange = null; poll(); }); }
const myTrade = trades => trades?.find(p => p.status === "approved" && (p.mode === "power") === S.state.power);
/* Put the approved numbers into the order form. */
function fillTrade(trades) {
  const p = myTrade(trades), b = p?.body; if (!p || b.short && !S.detail?.plans?.SHORT) return;
  const buy = p.side === "BUY", priced = !!b.entry_low; S.form = { side: b.short ? "SHORT" : p.side, qty: b.qty, type: priced ? "LIMIT" : "MARKET", trade: true }; if (priced) S.form.limit = buy ? b.entry_high : b.entry_low;
  if (b.stop) Object.assign(S.form, { stop: b.stop, target: b.target }); if (b.product === "MIS") S.form.product = "MIS"; if (buy && b.period) S.form.why = { period: b.period, advised: b.period, p_target: b.p_target };
}
function tradeBox(trades, price) {
  if (!trades?.length) return null;
  return h("div", { id: "trade" }, trades.map(p => { const b = p.body, buy = p.side === "BUY", same = (p.mode === "power") === S.state.power, yes = p.status === "approved";
    return h("section", {}, h("div", { class: "row" }, h("h2", { class: "grow" }, yes ? "The trade you approved" : "Suggested trade"), account(p)), h("dl", { class: "facts" }, fact(b.short ? "Sell short" : buy ? "Buy" : "Sell", `${units(b)} ${b.kind === "mf" ? "units" : "shares"}`), b.entry_low && fact(buy || b.short ? `${buy ? "Buy" : "Sell"} between` : "Sell above", buy || b.short ? `${fmt(b.entry_low)} and ${fmt(b.entry_high)}` : fmt(b.entry_low)), b.value && fact(buy ? "Money needed, at most" : "Value", rs(b.value)), b.stop && fact("Stop loss", fmt(b.stop), "down"), b.target && fact("Target", fmt(b.target), "up"), b.period_label && fact("Hold for", b.product === "MIS" ? "Same day" : b.period_label)),
      !yes ? h("p", { class: "dim" }, "Approve it and these numbers go into the order form below.") : !same ? h("p", { class: "note warn" }, p.mode === "power" ? "This one is for real money. To place it yourself, switch to POWER at the top right." : "This one is for TEST money. To place it yourself, switch to TEST at the top right.") : h("p", { class: "note" }, `These numbers are in the order form below. ${S.state.auto.on ? `You do not have to do anything: it is sent by itself on ${dayName(p.session)} from ${clockTime(S.settings.auto_enter)}. If you place the order yourself, the automation leaves it to you, so it is never ordered twice.` : "Automation is off, so nothing is sent by itself. Place the order below when you are ready."}`),
      b.entry_low && (price < b.entry_low || b.entry_high && price > b.entry_high) && h("p", { class: "note warn" }, `The last price, ${fmt(price)}, is ${price < b.entry_low ? "below" : "above"} the approved range. ${(buy ? price > b.entry_high : price < b.entry_low) ? `The order below waits until it is back at ${fmt(buy ? b.entry_high : b.entry_low)}` : "The order below would fill at once, at a price that was not part of the plan"}.`),
      h("div", { class: "row" }, yes && same && h("button", { class: "btn small main", onclick: () => $("order-form")?.scrollIntoView({ block: "center" }) }, "Go to the order"), decide(p))); }));
}
async function select(symbol, board = false, view = "", style = "") {
  S.sel = symbol; S.form = {}; document.querySelectorAll("tr.pick").forEach(t => t.setAttribute("aria-selected", String(t.dataset.symbol === symbol)));
  if (!board && !view && !(S.results?.segment === S.view && S.rows.some(r => r.symbol === symbol))) return drawPreview(symbol);
  const d = await attempt(() => ask("detail", symbol, board, view)); if (!d || S.sel !== symbol) return;
  if (d.view && (view || d.view.key !== "6M")) S.span = SPAN_OF[d.view.key];
  S.detail = d; S.style = d.plans?.[style] ? style : d.row.action === "SELL" && d.row.short && d.plans?.SHORT ? "SHORT" : d.row.period || d.row.plan?.style || Object.keys(d.plans || {})[0] || ""; fillTrade(d.trades); drawSide(); $("side").scrollTop = 0;
  clearInterval(S.quoteTimer); S.quoteTimer = setInterval(() => S.state?.realtime && liveQuote(symbol), 500); if (S.state?.realtime) liveQuote(symbol);
}
/* Every holding time has candles of its own. Votes from one range say little about another. */
const SPAN_OF = { "1D": "1D", "1W": "5D", "2W": "1M", "1M": "1M", "3M": "5M", "6M": "5M" };
const periodName = k => S.boot.periods[k]?.label || S.boot.styles[k].toLowerCase(), rangeOf = k => S.boot.range_of[k];
const runRange = (symbol, k, button) => attempt(async () => { await ask("analyse_range", symbol, k); S.wantRange = { symbol, period: k, board: !!S.detail?.board }; toast(`Reading ${S.boot.ranges[rangeOf(k)].candle} of ${symbol} and its neighbours`); }, button).then(poll);
function pickPeriod(k) {
  const d = S.detail, symbol = d.row.symbol, range = rangeOf(k), show = () => { S.style = k; S.form = {}; drawSide(); };
  if (k === "SHORT" || !d.view || range === d.view.key) return show();
  if (range === d.base) return select(symbol, d.board, "", k);
  if (d.ready.includes(range)) return select(symbol, d.board, range, k);
  if (!intraday() || ["intraday", "1D", "1W"].includes(k)) return show();
  const r = S.boot.ranges[range], busy = S.state.job.running;
  dialog(close => h("div", { class: "stack" }, h("h1", {}, `${periodName(k)} is a longer trade`), h("p", {}, `You are in Intraday mood, so the votes on this page come from ${d.view.candle} and speak for the next ${d.view.next} only. They say nothing about ${periodName(k)}.`),
    h("p", {}, `Run the strategies again on ${r.candle} first? You then get Buy and Sell votes, a target and a stop for that time.`), busy && h("p", { class: "note" }, "Something else is running. Let it finish first."),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Stay on intraday"), h("button", { class: "btn main", disabled: busy, onclick: e => { runRange(symbol, k, e.target); close(); } }, `Analyse for ${periodName(k)}`))));
}
function rangeNote(d) {
  const k = S.style, v = d.view; if (!v || k === "SHORT" || !k) return null; const need = rangeOf(k), r = S.boot.ranges[need];
  if (need !== v.key) return h("div", { class: "note warn" }, h("p", {}, `The votes above come from ${v.candle}, for the next ${v.next}. For ${periodName(k)} the strategies should read ${r.candle}, and may say something else.`), h("button", { class: "btn main", disabled: S.state.job.running, onclick: e => runRange(d.row.symbol, k, e.target) }, `Analyse for ${periodName(k)}`));
  return v.key !== d.base ? h("p", { class: "note" }, `Analysed on ${v.candle}${candleTo(v)}. `, h("button", { class: "link", onclick: () => select(d.row.symbol, d.board) }, `Back to the ${S.boot.ranges[d.base].label} view`)) : null;
}
const closeButton = () => { const full = document.body.classList.contains("full"), says = full ? "Show the list again" : "Cover the list"; return [h("button", { class: "btn small", id: "wide", title: says, "aria-label": says, onclick: () => sideFull(!document.body.classList.contains("full")) }, full ? "⇥" : "⇤"), h("button", { class: "btn small", "aria-label": "Close details", onclick: () => { closeSide(); draw(); } }, "✕")]; };
/* Something picked before it has been analysed: show the basics and say what to do. */
async function drawPreview(symbol, trade = false) {
  if (trade) { S.sel = symbol; S.form = {}; } S.detail = null; S.style = ""; clearInterval(S.quoteTimer); const d = await attempt(() => ask("preview", symbol)); if (!d || S.sel !== symbol) return; const segment = S.boot.segments[S.view] ? S.view : d.row.segment, soon = S.auto?.symbol === symbol; fillTrade(d.trades);
  const r = { ...d.row, plan: null }, side = $("side"), stock = r.kind === "equity" || r.kind === "etf", busy = S.state.job.running; side.hidden = false; document.body.classList.add("open");
  put(side, h("section", { class: "title" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", { class: "cut" }, stock ? r.symbol : r.name), h("div", { class: "dim cut" }, `${stock ? r.name + ", " : ""}${r.sector}`)), r.kind === "equity" && h("button", { class: "link", onclick: () => attempt(() => openLink("screener", r.symbol)) }, "Screener"), closeButton()), h("div", { class: "row", id: "live" }, num(fmt(r.price)), r.day !== null && num(signed(r.day), tone(r.day)))),
    tradeBox(d.trades, r.price), soon ? h("section", {}, h("p", { class: "note" }, "Loading the full analysis. It appears here by itself, usually within a minute.")) : h("section", {}, h("p", { class: "note warn" }, `Not analysed yet. Press Analyse at the top for the detailed view: verdict, buy and sell votes${stock ? ", target, stop loss and holding time" : ""}.`), h("div", { class: "row" }, h("span", { class: "dim grow" }, "Or check just this one. It is judged beside the 29 nearest it in rank."), h("button", { class: "btn main", disabled: busy, onclick: e => attempt(async () => { await ask("analyse_one", segment, symbol); S.want = symbol; }, e.target).then(poll) }, "Analyse this"))),
    h("section", {}, chartBlock(r.kind, r.symbol, null, null)),
    h("section", {}, h("dl", { class: "facts" }, r.mcap > 0 && fact("Market value", "₹" + short(r.mcap)), r.kind !== "mf" && fact("Traded that day", "₹" + short(r.turnover)), fact("Type", KIND[r.kind]), r.listed && fact("Listed", r.listed))), bookPanel(r), orderForm(r, null));
  side.scrollTop = 0; S.quoteTimer = setInterval(() => S.state?.realtime && liveQuote(symbol), 500); if (S.state?.realtime) liveQuote(symbol);
}
async function liveQuote(symbol) {
  const box = $("live"); if (!box || S.sel !== symbol) return;
  try { const q = await ask("quote", symbol); if (!q || S.sel !== symbol || !$("live")) return;
    put($("live"), num(fmt(q.price)), num(signed(100 * (q.price / q.prev_close - 1)), tone(q.price - q.prev_close))); liveBook(symbol);
  } catch { /* the top bar already reports feed trouble */ }
}
const fact = (k, v, cls = "") => h("div", {}, h("dt", {}, k), h("dd", { class: "n " + cls }, v));
function drawSide() {
  const d = S.detail, r = d.row, p = d.plans?.[S.style], side = $("side"), said = d.mine?.action || r.action; side.hidden = false; document.body.classList.add("open");
  const out = [h("section", { class: "title" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", { class: "cut" }, r.kind === "equity" || r.kind === "etf" ? r.symbol : r.name), h("div", { class: "dim cut" }, `${r.kind === "equity" || r.kind === "etf" ? r.name + ", " : ""}${r.sector}`)),
    ["equity", "etf"].includes(r.kind) && h("button", { class: "link", title: "Add it to the Live bot's list", onclick: e => attempt(() => ask("bot_add", [r.symbol]), e.target).then(n => typeof n === "number" && toast(n ? `The live bot will watch ${r.symbol}` : `The live bot already watches ${r.symbol}`, "good")) }, "Watch live"),
    r.kind === "equity" && h("button", { class: "link", onclick: () => attempt(() => openLink("screener", r.symbol)) }, "Screener"), closeButton()), h("div", { class: "row", id: "live" }, num(fmt(r.price)), r.day !== null && num(signed(r.day), tone(r.day)))),
  h("section", {}, h("div", { class: "row" }, h("span", { class: "act " + said.split(" ")[0], style: { fontSize: "18px" } }, word(said)), h("span", { class: "grow dim" }, d.mine?.why || r.action_why)), voteBar(r, true), d.view && h("p", { class: "faint" }, `For the next ${d.view.key === "6M" ? "months" : d.view.next}, from ${d.view.candle}${candleTo(d.view)}.`, d.view.key !== "6M" && " This is the mood of the moment, not a forecast."),
    r.top ? h("p", { class: "note" }, `Number ${r.top} of the strongest Buys in this list. The backtest buys only these.`) : d.board ? h("p", { class: "note" }, "Judged beside companies of its own size, not ranked against a whole section. The backtest results come from the strongest 10 of a section, so they say little about this one.") : r.action === "BUY" && S.rows.some(x => x.top) && h("p", { class: "note" }, "A Buy, but not one of the strongest 10. The backtest takes the strongest first, so its results say little about this one."),
    d.edge && h("p", { class: "note" }, `Similar votes made money ${fmt(d.edge.hit, 0)}% of the time over the next ${tradingDays(d.view.days)}, against ${fmt(d.edge.base, 0)}% for this group overall. Average result ${signed(d.edge.mean)} after costs.`),
    (r.notes || []).map(t => h("p", { class: "note" }, t)), r.warnings.map(t => h("p", { class: "note warn" }, t)))];
  if (d.trades?.length) out.splice(1, 0, tradeBox(d.trades, r.price));
  if (d.gauge && ["equity", "etf"].includes(r.kind)) out.push(gaugeSection(d));
  if (r.advice) { const a = r.advice; out.push(h("section", {}, h("h2", {}, "Your position"), h("dl", { class: "facts" }, fact("Quantity", fmt(a.qty, 0)), fact("Average price", fmt(a.avg)), fact("Gain", signed(a.gain_pct), tone(a.gain_pct))), h("ul", {}, a.notes.map(t => h("li", {}, t))),
    a.sell_qty > 0 ? h("p", { class: "note warn" }, a.sell_qty >= a.qty ? `Suggested: sell all ${fmt(a.qty, 0)}.` : `Suggested: sell ${fmt(a.sell_qty, 0)} of ${fmt(a.qty, 0)}, keep the rest with a stop loss at ${fmt(a.trail_stop)}.`) : h("p", { class: "note" }, `Suggested: hold, with the stop loss raised to ${fmt(a.trail_stop)}.`))); }
  if (d.plans && Object.keys(d.plans).length) out.push(planBlock(d, r, p));
  else out.push(h("section", {}, chartBlock(r.kind, r.symbol, null, null)));
  out.push(bookPanel(r), orderForm(r, p));
  if (d.news) out.push(newsPanel(d));
  if (r.kind === "equity") out.push(aiPanel(d));
  if (d.health?.metrics?.length) out.push(h("section", {}, h("div", { class: "row" }, h("h2", { class: "grow" }, `Business: ${d.health.verdict}`), num(`${d.health.score} of 100`)), Object.entries(d.health.pillars).map(([k, v]) => h("div", { class: "strat" }, h("span", {}, k), h("div", { class: "bar", style: { height: "6px" } }, h("i", { style: { width: v + "%", background: "var(--ink-2)" } })), num(v, "r"))),
    h("dl", { class: "facts two" }, d.health.metrics.map(([k, v, u]) => h("div", {}, h("dt", {}, k), h("dd", { class: "n" }, v === null ? "–" : `${v}${u}`)))), h("p", { class: "faint" }, `Accounts to ${d.health.asof}, from Yahoo Finance. Pledged shares are not covered: check them on Screener.`)));
  if (d.value) out.push(valuePanel(d));
  if (d.votes) out.push(h("section", {}, h("h2", {}, "What each strategy says"), [...d.votes].sort((a, b) => (b.score ?? -9) - (a.score ?? -9)).map(v => h("div", { class: "strat", title: `${v.idea}. Weight ${v.weight}, track record t = ${v.record}` }, h("span", { class: v.weight < .2 ? "faint" : "" }, v.label), v.score === null ? h("span", { class: "faint" }, "Not enough history") : h("div", { class: "axis" }, h("i", { class: v.score >= 0 ? "i-up" : "i-down", style: { left: (v.score >= 0 ? 50 : 50 + 50 * v.score) + "%", width: 50 * Math.abs(v.score) + "%", opacity: v.weight < .2 ? ".35" : "1" } })), num(v.score === null ? "" : signed(v.score, 2, ""), "r"))), h("p", { class: "faint" }, "Left is sell, right is buy. Faded strategies have a poor record in this group and barely count.")));
  put(side, ...out); A.book = 0; if (S.state.realtime) liveBook(r.symbol);
}
/* The trade plan for the chosen holding time, with every other holding time one click away. */
function planBlock(d, r, p) {
  const pick = pickPeriod, quiet = d.view?.key !== "6M", far = k => intraday() && !["intraday", "1D", "1W", "SHORT"].includes(k), tab = (k, l) => h("button", { class: (k === r.period || k === r.plan?.style || (k === "SHORT" && r.action === "SELL" && r.short) ? "best" : "") + (far(k) ? " far" : ""), disabled: !d.plans[k], title: d.plans[k]?.span || "No fair plan for this", "aria-pressed": String(k === S.style), onclick: () => pick(k) }, l), sell = p?.side === "SELL", days = n => n === 1 ? "1 trading day" : `${n} trading days`;
  const advice = quiet ? `These votes speak for the next ${d.view.next}${r.action === "BUY" ? ", so that is the time to hold it" : ". The engine does not suggest buying for that time"}.` : r.action === "SELL" && r.short ? "The engine suggests a short sale, for today only." : r.period ? `${["WATCH", "AVOID", "SELL", "PART SELL"].includes(r.action) ? "The engine does not suggest buying now. If you do, the best fit is" : "The engine suggests"} ${r.period === "intraday" ? "a same-day trade, out by 3:15 pm." : `${S.boot.styles[r.plan.style].toLowerCase()}, and ${S.boot.periods[r.period].label} as the exact period.`}` : r.plan ? `Best fit if you buy: ${S.boot.styles[r.plan.style].toLowerCase()}. No exact period is suggested, because the engine does not suggest buying.` : "";
  const all = Object.entries(d.plans).filter(([k]) => S.boot.periods[k]);
  return h("section", {}, h("h2", {}, "Trade plan"), h("p", { class: "dim" }, advice, d.ai?.period_label && r.action !== "SELL" && ` The AI would hold for ${d.ai.period_label}.`),
    h("div", { class: "pickrow" }, h("span", { class: "faint" }, "Hold"), h("div", { class: "tabs" }, Object.entries(S.boot.styles).map(([k, l]) => tab(k, l))), h("span", { class: "faint" }, "or"), h("div", { class: "tabs ten" }, Object.keys(S.boot.periods).map(k => tab(k, k === "1W" && intraday() ? "5D" : k))), d.plans.SHORT && [h("span", { class: "faint" }, "or"), h("div", { class: "tabs" }, tab("SHORT", "Short sale, same day only"))]),
    rangeNote(d), chartBlock(r.kind, r.symbol, p, d.zones),
    p && h("dl", { class: "facts" }, fact(sell ? "Sell at" : "Entry", fmt(p.entry)), fact(sell ? "Buy back, target" : "Target", `${fmt(p.target)}  ${sell ? "−" : "+"}${fmt(p.gain_pct, 1)}%`, "up"), fact("Stop loss", `${fmt(p.stop)}  ${sell ? "+" : "−"}${fmt(p.risk_pct, 1)}%`, "down"), fact("Reward to risk", fmt(p.rr, 1) + " to 1"), fact("Hits target first", fmt(100 * p.p_target, 0) + "%"), fact("Hits stop first", fmt(100 * p.p_stop, 0) + "%"),
      fact("Likely holding", p.max_days === 1 ? "Same day" : `${p.low_days} to ${p.high_days} days`), fact("Exit by", sell || p.style === "intraday" ? "3:15 pm today" : days(p.max_days)), fact("Average outcome", signed(p.ev_pct), tone(p.ev_pct))),
    p && ["equity", "etf"].includes(r.kind) && h("p", { class: "faint" }, `The average outcome counts the costs of a trade of ${rs(50000)}. What your own size costs is shown with the order below.`),
    p && h("p", { class: "faint" }, `Target set ${p.target_why === "volatility" ? "from the stock's usual range" : p.target_why}, stop ${p.stop_why === "volatility" ? "from the stock's usual range" : p.stop_why}. Odds come from ${p.sim}. The rest of the time neither is hit.${(sell || p.max_days === 1) && !S.state.realtime ? " Do not day trade on 15-minute delayed prices: connect Upstox first." : ""}${p.style === "5Y" ? " Five years is a rough guess: no share's past two years can say much about the next five." : ""}`),
    sell && h("p", { class: "note warn" }, S.boot.short_note), all.length > 2 && h("details", {}, h("summary", { class: "dim" }, "Compare all holding periods"), h("div", { class: "side-scroll" }, table([["Hold"], ["Target", 1], ["Stop", 1], ["Target hit", 1], ["Stop hit", 1], ["Average", 1]], all.map(([k, x]) => h("tr", { class: "pick", tabindex: "0", "aria-selected": String(k === S.style), onclick: () => pick(k), onkeydown: e => e.key === "Enter" && pick(k) }, h("td", {}, x.label, k === r.period && h("div", { class: "up" }, "Suggested")), [["+" + fmt(x.gain_pct, 1) + "%"], ["−" + fmt(x.risk_pct, 1) + "%"], [fmt(100 * x.p_target, 0) + "%"], [fmt(100 * x.p_stop, 0) + "%"], [signed(x.ev_pct), tone(x.ev_pct)]].map(([v, c]) => h("td", { class: "r" }, num(v, c))))))), h("p", { class: "faint" }, "Average is the average result after costs. A longer hold gives a wider stop, so fewer shares fit the same risk.")));
}
const aiName = () => S.settings.ai_provider === "ollama" ? "your own computer" : S.boot.ai[S.settings.ai_provider].label;
function aiPanel(d) {
  const a = d.ai, r = d.row, box = h("section", {}, h("div", { class: "row" }, h("h2", { class: "grow" }, "AI view"), a && h("span", { class: "faint" }, a.model)));
  if (!a) { box.append(h("div", { class: "row" }, h("span", { class: "grow dim" }, !S.settings.ai_enabled ? "Switched off in Settings." : S.settings.ai_provider === "ollama" ? "Reads the accounts, signals and recent news on your own computer." : `Sends the accounts, signals and recent news of this company to ${aiName()}. Never your holdings.`), h("button", { class: "btn", disabled: !S.settings.ai_enabled, onclick: async e => { e.target.textContent = "Thinking…"; const out = await attempt(() => ask("ask_ai", r.symbol, d.board, d.asked), e.target); if (S.sel !== r.symbol) return; if (out) { d.ai = out; drawSide(); } else e.target.textContent = "Ask the AI"; } }, "Ask the AI"))); return box; }
  box.append(h("p", {}, a.summary), a.for.length ? h("div", {}, h("span", { class: "up" }, "For"), h("ul", {}, a.for.map(t => h("li", {}, t)))) : "", a.against.length ? h("div", {}, h("span", { class: "down" }, "Against"), h("ul", {}, a.against.map(t => h("li", {}, t)))) : "",
    h("p", { class: "dim" }, a.news_tone === "none" ? "It found no news about this company." : `It reads the recent news as ${a.news_tone}.`, a.tilt ? ` It would move the buy vote from ${r.buy}% to ${a.buy}%.` : " It would leave the buy vote unchanged.", a.period_label ? ` It would hold for ${a.period_label}.` : "", a.stop && a.target ? ` Its pick from the computed levels: target ${fmt(a.target)}, stop ${fmt(a.stop)}.` : ""),
    h("p", { class: "faint" }, `${a.cloud ? "Any AI" : "A small local model. It"} can be wrong or make things up, so it never changes the verdict or places orders.`));
  return box;
}
/* What the company may be worth beside its price. Plain colours on purpose: it is not a signal. */
function valuePanel(d) {
  const v = d.value, methods = [["Future cash", v.cash], ["Similar companies", v.peers], ["Together", v.low && v]].filter(([, x]) => x), all = methods.flatMap(([, x]) => [x.low, x.high]).concat(v.price), lo = Math.min(...all) * .94, hi = Math.max(...all) * 1.03, at = x => 100 * (x - lo) / (hi - lo);
  const line = ([name, x]) => h("div", { class: "worth" }, h("span", {}, name), h("div", { class: "track" }, h("i", { style: { left: at(x.low) + "%", width: Math.max(1, at(x.high) - at(x.low)) + "%" } }), h("b", { style: { left: at(v.price) + "%" } })), num(`${fmt(x.low, 0)} to ${fmt(x.high, 0)}`));
  const grew = v.past_growth !== undefined && `Sales and profit ${v.past_growth < 0 ? "shrank" : "grew"} by about ${fmt(Math.abs(v.past_growth), 0)}% a year over the past ${v.past_years} years. `, need = grew && (v.needed_growth === null ? `Today's price needs profit to grow by more than ${v.needed_most}% a year for ten years.` : v.needed_growth < 0 ? `Today's price would be justified even if profit shrank by ${fmt(-v.needed_growth, 0)}% a year for ten years.` : `Today's price needs profit to grow by about ${fmt(v.needed_growth, 0)}% a year for ten years.`);
  return h("section", { id: "fair-value" }, h("div", { class: "row" }, h("h2", { class: "grow" }, `Fair value: ${v.verdict}`), h("span", { class: "faint" }, "Information only")), h("p", {}, v.low ? `Rough worth ₹${fmt(v.low, 0)} to ₹${fmt(v.high, 0)} a share, against a price of ₹${fmt(v.price)}. ${v.why}.` : `${v.why}.`),
    methods.length > 0 && [methods.map(line), h("p", { class: "faint" }, "The upright line is today's price.")], grew && h("p", {}, grew, need),
    d.ai?.value && h("p", { class: "note" }, `The AI explains: ${d.ai.value}`),
    h("details", {}, h("summary", { class: "dim" }, "How it is worked out"), h("ul", {}, h("li", {}, "Future cash: what owners could take out over the years, in today's money", v.return_asked ? `. It asks for a return of ${v.return_asked}% a year and lets growth move towards 10%, like the whole economy` : "", ". This method is strict, so it finds most shares expensive."),
      h("li", {}, v.peers ? `Similar companies: what the market pays for profit and net worth at ${v.peers.count} companies in ${v.peers.group}, nearest in size. If they are all expensive, this looks expensive too.` : "Similar companies: what the market pays for the profit and net worth of companies alike."), h("li", {}, "Both use yearly accounts from Yahoo Finance", v.asof ? ` to ${v.asof}` : "", ", at most four years."))),
    h("p", { class: "faint" }, "It never changes a verdict, vote or order. In a check over 2026, shares it called undervalued did not do better than the rest."));
}
function newsPanel(d) {
  const m = d.row.news; if (d.row.kind !== "equity") return null;
  return h("section", {}, h("div", { class: "row" }, h("h2", { class: "grow" }, "Recent news"), d.news.length > 0 && h("span", { class: "act " + ({ Good: "BUY", Bad: "SELL" }[m.word] || "") }, m.word === "None" ? "Mixed" : m.word)), d.news.length ? [newsList(d.news.slice(0, 6)), d.news.length > 6 && h("details", {}, h("summary", { class: "dim" }, `${d.news.length - 6} more`), newsList(d.news.slice(6))), h("p", { class: "faint" }, m.shift ? `It moved the buy vote by ${m.shift > 0 ? "+" : "−"}${Math.abs(m.shift)} points. News may never move it by more than 5.` : "It did not change the votes. News may never move them by more than 5 points.")] : h("p", { class: "dim" }, "No headlines about it in the past week."));
}
/* What a trade of this exact size costs. Small delivery trades pay a fixed fee that hardly shows in large ones. */
function costNote(c, p, short) {
  if (!c) return null; const ev = p ? p.ev_pct + c.typical_pct - c.pct : null, move = short ? "fall" : "rise";
  return [h("p", { class: c.heavy ? "note warn" : "faint" }, `Costs about ${rs(c.rupees)}, ${fmt(c.pct, c.pct < 1 ? 2 : 1)}% of this trade. The price must ${move} ${fmt(c.pct, c.pct < 1 ? 2 : 1)}% before you earn anything.`,
    c.small ? ` That is a lot for ${rs(c.value)}. From about ${rs(c.better_from)} it is no longer too much.` : c.heavy && c.of_gain ? ` That is ${fmt(c.of_gain, 0)}% of the gain at the target, at any size.` : "",
    ev !== null && Math.abs(ev - p.ev_pct) >= .05 && ` The average outcome is ${signed(ev, 2)} at this size, against ${signed(p.ev_pct, 2)} for a trade of ${rs(c.typical)}.`),
    c.small && h("p", { class: "faint" }, "Fewer and larger positions cost less each, but put more of your money in one share. That is your choice: Settings, Risk.")];
}
const tickBox = (label, on, change) => h("label", { class: "tick" }, h("input", { type: "checkbox", checked: !!on, onchange: e => change(e.target.checked) }), label);
/* What a stop that waits for the closing price does, in prices. */
function closingText(entry, stop) {
  const line = entry - S.settings.closing_line * (entry - stop); if (!(entry > 0) || !(stop > 0) || !(stop < entry)) return "This needs a stop loss below the price.";
  return line > 0 ? `Dips during the day do not sell it. If it closes below ${fmt(stop)}, it is sold the next trading day. If it falls to ${fmt(line)}, it is sold at once.` : "This stop loss is too far away for that.";
}
/* When a trailing stop begins to follow, in prices. */
function trailText(entry, stop, short) {
  const risk = short ? stop - entry : entry - stop, { trail_start: start, trail_gap: gap } = S.settings; if (!(entry > 0) || !(stop > 0) || !(risk > 0)) return "A trailing stop needs a stop loss to start from.";
  const from = short ? entry - start * risk : entry + start * risk, first = short ? from + gap * risk : from - gap * risk;
  return `Trailing stop: when the price reaches ${fmt(from)}, the stop loss moves to ${fmt(first)}. Then it stays ₹${fmt(gap * risk)} ${short ? "above the lowest" : "below the highest"} price and never moves back.`;
}
function orderForm(r, p) {
  const power = S.state.power, f = S.form, own = r.advice, mf = r.kind === "mf", plain = mf || r.kind === "bond", canShort = !own && S.detail?.plans?.SHORT; f.side ||= own && ["SELL", "PART SELL"].includes(r.action) ? "SELL" : S.style === "SHORT" && canShort ? "SHORT" : "BUY"; f.type ||= power ? "LIMIT" : "MARKET";
  const brief = f.side === "SHORT"; if (brief) p = S.detail.plans.SHORT; else if (p?.side === "SELL") p = null;
  const def = { limit: r.price, stop: p?.stop ?? "", target: p?.target ?? "", qty: f.side === "SELL" ? own?.sell_qty || own?.qty || "" : "" }; const v = k => f[k] ?? def[k], buy = f.side === "BUY", entry = buy || brief;
  const input = (k, off) => h("input", { type: "number", step: "any", min: "0", value: String(v(k) ?? ""), disabled: off, oninput: e => { f[k] = e.target.value; follow(); clearTimeout(S.costTimer); S.costTimer = setTimeout(recount, 250); } }), qty = input("qty"), hint = h("p", { class: "faint" }), costs = h("div", { class: "costs" }), day = S.style === "intraday" || intraday() && S.style === "1D" && !!S.detail?.plans?.intraday, product = brief || (buy && !plain && (f.product || own?.product || (day ? "MIS" : "CNC")) === "MIS") ? "MIS" : "CNC", at = () => f.type === "LIMIT" ? v("limit") : r.price;
  const trails = entry && !plain && !power, trail = trails && (f.trail ?? S.settings[product === "MIS" ? "trail_day" : "trail_long"]), waits = trails && buy && product === "CNC", closing = waits && (f.closing ?? !!(S.detail?.closing ?? r.closing)), trailing = h("p", { class: "faint" }), closed = h("p", { class: "faint" });
  const follow = () => { put(trailing, trail ? trailText(Number(at()), Number(v("stop")), brief) : ""); put(closed, closing ? closingText(Number(at()), Number(v("stop"))) : ""); };
  const recount = async () => { if (!entry || plain) return; try { const c = await ask("trade_cost", r.symbol, Number(qty.value), at(), v("target") || null, product); put(costs, costNote(c, p, brief)); } catch { put(costs); } };
  const suggest = async () => { if (!entry) return; try { const s = await ask("size", r.symbol, at(), plain ? null : v("stop") || null, brief, plain ? null : v("target") || null, product); if (f.qty === undefined) { qty.value = s.qty; put(costs, costNote(s.cost, p, brief)); } else recount(); hint.textContent = s.at_risk ? `${fmt(s.qty, 0)} shares risks ${rs(s.at_risk)}. Set by your ${s.limit}.` : `Suggested size from your ${s.limit}.`; } catch (e) { hint.textContent = e.message; } }; suggest();
  const send = e => attempt(async () => {
    const n = Number(qty.value); if (!(n > 0)) throw new Error("Enter a quantity");
    const why = buy && f.why ? f.why : buy && p ? { period: p.style, advised: r.period || r.plan?.style, p_target: p.p_target } : null;
    const args = [r.symbol, buy ? "BUY" : "SELL", n, f.type, f.type === "LIMIT" ? v("limit") : null, own && !buy && !brief ? own.product || "CNC" : product, entry && !plain ? v("stop") || null : null, entry && !plain ? v("target") || null : null, why, brief, ...(power ? [] : [trail, closing])];
    if (power) return liveDialog(await ask("prepare_order", ...args));
    const done = await ask("test_order", ...args); nowYours(done); toast(`TEST order placed. It fills on the next fresh ${plain ? "daily price" : "price"}${S.state.market === "Open" ? "" : ", once the market opens"}.`, "good"); f.qty = undefined; poll();
  }, e.target);
  const change = () => { const form = orderForm(r, S.detail?.plans?.[S.style] || p); box.replaceWith(form); };
  const box = h("section", { id: "order-form" }, h("div", { class: "row" }, h("h2", { class: "grow" }, power ? "Real order" : "TEST order"), h("div", { class: "tabs", style: { width: canShort ? "210px" : "150px" } }, ["BUY", "SELL", canShort && "SHORT"].filter(Boolean).map(x => h("button", { "aria-pressed": String(f.side === x), onclick: () => { f.side = x; f.qty = f.stop = f.target = f.why = f.product = f.trail = f.closing = undefined; if (f.trade) f.limit = f.trade = undefined; change(); } }, word(x))))),
    power && mf ? h("div", { class: "row" }, h("span", { class: "grow dim" }, "Zerodha's API cannot buy mutual funds."), h("button", { class: "btn", onclick: () => openLink("coin") }, "Open Coin")) :
      [h("div", { class: "form" }, h("label", {}, mf ? "Units" : "Quantity", qty), h("label", {}, "Order type", h("select", { onchange: e => { f.type = e.target.value; change(); } }, h("option", { value: "MARKET", selected: f.type === "MARKET" }, "Market"), h("option", { value: "LIMIT", selected: f.type === "LIMIT" }, "Limit"))), h("label", {}, "Limit price", input("limit", f.type !== "LIMIT")), buy && !plain && h("label", {}, "Sell by", h("select", { onchange: e => { f.product = e.target.value; change(); } }, h("option", { value: "MIS", selected: product === "MIS" }, "3:15 pm"), h("option", { value: "CNC", selected: product === "CNC" }, "Later"))), entry && !plain && [h("label", {}, "Stop loss", input("stop")), h("label", {}, "Target", input("target"))],), trails && h("div", { class: "ticks" }, tickBox("Use a trailing stop loss", trail, on => { f.trail = on; change(); }), trailing, waits && [tickBox("Count the stop loss only at the closing price", closing, on => { f.closing = on; change(); }), closed]), entry && !plain && power && h("p", { class: "faint" }, "The trailing stop works with TEST money only. At Zerodha the stop loss stays where you set it."), hint, costs, brief && h("p", { class: "faint" }, "You sell first and must buy back today. Skymoney does it at your stop, your target or 3:15 pm in TEST. With real money it guards the stop, and you buy back yourself."),
        h("button", { class: "btn " + (power ? "real" : "main"), onclick: send }, power ? "Review real order" : `Place TEST ${buy ? "buy" : brief ? "short sale" : "sale"}`)]);
  follow(); return box;
}
/* The automation had the same trade: it is yours now. */
function nowYours(r) { if (!r.taken) return; $("trade")?.remove(); if (S.detail) S.detail.trades = []; toast("You placed this one yourself, so the automation will not send it", "info"); }
function liveDialog(t) {
  dialog(close => { const left = h("span", { class: "faint grow" }), go = h("button", { class: "btn real" }, `${t.exits ? "Change real exits" : t.short ? "Sell short with real money" : `${t.side === "BUY" ? "Buy" : "Sell"} with real money`}`); let n = t.seconds;
    const timer = setInterval(() => { left.textContent = `Expires in ${--n}s`; if (n <= 0 || !$("dialog").open) { clearInterval(timer); if (n <= 0) { go.disabled = true; left.textContent = "Expired. Review again."; } } }, 1000);
    go.onclick = () => attempt(async () => { clearInterval(timer); try { const r = await ask("confirm_order", t.ticket); nowYours(r); if (t.exits) { toast(`${t.symbol}: stop loss and target changed at Zerodha`, "good"); drawPortfolio(); } else toast(`Order ${r.order_id} sent to Zerodha${r.amo ? " for the next session" : ""}`, "good"); } finally { close(); } poll(); }, go);
    return h("div", { class: "stack" }, h("h1", {}, t.exits ? `Change the exits of ${t.symbol}` : `${t.cover ? "Buy back" : t.short ? "Sell short" : t.side === "BUY" ? "Buy" : "Sell"} ${fmt(t.qty, 0)} ${t.symbol}`), h("div", { class: "dim" }, t.name),
      t.exits ? h("dl", { class: "facts" }, fact("Quantity", fmt(t.qty, 0)), fact("Last price", fmt(t.ref)), fact("Now set", t.old_stop ? `${fmt(t.old_stop)} / ${fmt(t.old_target)}` : "Nothing"), fact("New stop loss", fmt(t.stop), "down"), fact("New target", fmt(t.target), "up")) : h("dl", { class: "facts" }, fact("Order", t.type === "LIMIT" ? "Limit " + fmt(t.price) : "Market"), fact("Last price", fmt(t.ref)), fact("Value", rs(t.value)), fact("Charges", rs(t.fees, 2)), t.stop && fact("Stop loss", fmt(t.stop), "down"), t.target && fact("Target", fmt(t.target), "up"), t.at_risk && fact("Loss if stopped", rs(t.at_risk), "down"), fact("Product", t.product === "MIS" ? "Intraday" : "Delivery"), t.amo && fact("Timing", "Next session")),
      t.exit_note && h("p", { class: "note" }, t.exit_note), h("div", { class: "foot" }, left, h("button", { class: "btn", onclick: close }, "Cancel"), go)); });
}

/* ---------- portfolio ---------- */
/* Holding time chosen, what the engine advised, and the days gone and left. */
function heldCells(x) {
  const p = x.plan; if (x.product === "MIS") return [h("td", {}, "Same day"), h("td", { class: "dim" }, "Closes by 3:15 pm")];
  if (!p) return [h("td", { class: "faint" }, "Not set"), h("td", { class: "faint" }, "Reanalyze to get one")];
  return [h("td", {}, h("div", {}, p.label), h("div", { class: "faint" }, p.advised_label ? p.advised === p.period ? "As the engine advised" : `Engine advised ${p.advised_label.toLowerCase()}` : "")), h("td", { style: { minWidth: "130px" } }, h("div", { class: "row n" }, h("span", { class: "grow" }, `${p.passed} of ${p.days} days`), h("span", { class: p.over ? "down" : "dim" }, p.over ? "Time is up" : `${p.left} left`)), h("div", { class: "bar thick" }, h("i", { style: { width: Math.min(100, 100 * p.passed / p.days) + "%" } })), p.restarted && h("div", { class: "faint" }, `Held ${p.held} days in all`))];
}
const reButton = (symbol, label = "Reanalyze") => h("button", { class: "btn small", disabled: S.state?.job.running, title: "Is it still worth holding? Checks with today's prices", onclick: e => attempt(() => ask("reanalyze", symbol || ""), e.target).then(poll) }, label);
const SIZES = { large: "Large cap", mid: "Mid cap", small: "Small cap", etf: "ETF", bond: "Bond", mf: "Mutual fund", penny: "Penny stock", new: "New arrival" };
/* What kind of share it is: its size, and whether it is a penny stock or a new arrival too. */
const badges = (b, kind) => { const all = b ? [b.size, ...b.also] : ["etf", "bond", "mf"].includes(kind) ? [kind] : []; return all.length > 0 && h("div", { class: "sizes" }, all.map(k => h("span", { class: `size ${k}` }, SIZES[k]))); };
const nameCell = (x, b) => h("td", { class: "name" }, h("button", { class: "link plain", title: "Open the live chart", onclick: () => chartDialog(x.kind || "equity", x.symbol, null, null) }, x.kind === "mf" ? x.name : x.symbol), badges(b, x.kind), x.qty < 0 && h("div", { class: "act SELL" }, "Sold short"), x.hit > 0 && h("div", { class: "rides", title: `Reached its target of ${fmt(x.target)} on ${stamp(x.hit)}, early in its planned time. It is held on to gain more, and ${x.qty < 0 ? "bought back" : "sold"} if ${x.closing ? "it closes below" : "the price turns to"} ${fmt(x.stop)}.` }, "Target hit, holding for more"));
const stamp = at => new Date(at * 1000).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", weekday: "short", hour: "numeric", minute: "2-digit" });
const whenSaid = rows => { const t = rows.map(r => r.at), a = Math.min(...t), b = Math.max(...t); return b - a < 60 ? `Reanalyzed ${stamp(b)}` : `Reanalyzed between ${stamp(a)} and ${stamp(b)}`; }, whenEnds = at => stamp(at);
const VERDICT = { keep: ["BUY", "Keep holding"], change: ["WATCH", "Change the plan"], sell: ["SELL", "Consider selling"] };
/* The kept answers above the holdings, and the reminder on a day without trading. */
function reviewBar(v) {
  const bad = v.rows.filter(r => r.news?.word === "Bad"), n = k => v.rows.filter(r => r.verdict === k).length;
  return [v.due.length > 0 && h("div", { class: "note warn" }, h("p", {}, `The market is closed today, but news still comes out. Reanalyze to search today's news about ${v.due.slice(0, 6).join(", ")}${v.due.length > 6 ? " and others" : ""}.`), h("button", { class: "btn main", disabled: S.state?.job.running, onclick: e => attempt(() => ask("reanalyze", ""), e.target).then(poll) }, "Reanalyze and check the news")),
    v.rows.length > 0 && h("div", { class: "note row" }, h("span", { class: "grow" }, `${whenSaid(v.rows)}: ${n("keep")} to keep, ${n("change")} to change, ${n("sell")} to consider selling${bad.length ? `. Mostly bad news about ${bad.map(r => r.symbol).join(", ")}` : ""}. Kept until ${whenEnds(v.until)}.`), h("button", { class: "btn small", onclick: () => reviewDialog(v) }, "Show results"))];
}
/* The kept answer about one holding, as a link in its row. */
const saidOf = (v, x) => { const r = v.rows.find(r => r.symbol === x.symbol), t = r && VERDICT[r.verdict]; return t && h("button", { class: "link plain act " + t[0], title: `${whenSaid([r])}. Press to read it`, onclick: () => reviewDialog({ rows: [r], until: v.until }) }, r.stop !== x.stop || r.target !== x.target ? "Plan changed since" : t[1]); };
/* What Reanalyze found: keep the plan, change it, or sell, with the odds behind that. */
function reviewDialog(d) {
  const power = S.state.power, use = (r, p) => attempt(async () => {
    const why = { period: p.style, advised: r.options.find(o => o.style === (r.best || p.style)).style, p_target: p.p_target };
    if (power) return liveDialog(await ask("prepare_exits", r.symbol, p.stop, p.target, why));
    await ask("test_exits", r.symbol, p.stop, p.target, why); toast(`${r.symbol}: now ${p.label}, stop ${fmt(p.stop)}, target ${fmt(p.target)}`, "good"); $("dialog").close(); drawPortfolio();
  });
  const title = VERDICT;
  const card = r => h("div", { class: "block" }, h("div", { class: "row" }, h("h2", {}, r.symbol), title[r.verdict] && h("span", { class: "act " + title[r.verdict][0] }, title[r.verdict][1]), h("span", { class: "grow" }), r.price && h("span", { class: "dim" }, "Bought at ", num(fmt(r.avg)), ", now ", num(fmt(r.price)), " ", num(signed(100 * (r.price / r.avg - 1), 1), tone(r.price - r.avg)))), h("p", {}, r.why + "."),
    r.now && h("dl", { class: "facts" }, fact("Chance it ends higher than today", fmt(100 * r.now.p_gain, 0) + "%"), fact("Average result from here", signed(r.now.ev_pct, 1), tone(r.now.ev_pct)), fact("Days left", `${r.left} of ${r.plan.days}`), fact("Hits your target first", fmt(100 * r.now.p_target, 0) + "%"), fact("Hits your stop first", fmt(100 * r.now.p_stop, 0) + "%"), fact("Votes now", `Buy ${r.buy}%, sell ${r.sell}%`)),
    r.headlines?.length > 0 ? h("details", { open: r.news?.word === "Bad" }, h("summary", { class: r.news?.word === "Bad" ? "down" : "dim" }, `News of the past week: ${{ Good: "mostly good", Bad: "mostly bad" }[r.news?.word] || "mixed"}`), newsList(r.headlines)) : r.headlines && h("p", { class: "faint" }, "No headlines about it in the past week."),
    r.options?.length > 0 && h("details", { open: r.verdict === "change" }, h("summary", { class: "dim" }, "Every holding period, starting today"), h("div", { class: "side-scroll" }, table([["Hold"], ["Stop", 1], ["Target", 1], ["Hits target", 1], ["Hits stop", 1], ["Average, after costs", 1], [""]], r.options.map(p => h("tr", {}, h("td", {}, p.label, p.style === r.best && h("span", { class: "up" }, "  suggested")), h("td", { class: "r", title: r.stop && p.stop < r.stop ? "Lower than your present stop loss, so you could lose more" : "" }, num(fmt(p.stop), r.stop && p.stop < r.stop ? "down" : "")), [[fmt(p.target)], [fmt(100 * p.p_target, 0) + "%"], [fmt(100 * p.p_stop, 0) + "%"], [signed(p.ev_pct), tone(p.ev_pct)]].map(([v, c]) => h("td", { class: "r" }, num(v, c))), h("td", { class: "r" }, h("button", { class: "btn small" + (p.style === r.best && r.verdict === "change" ? " main" : ""), onclick: () => use(r, p) }, "Use this")))))),
      h("p", { class: "faint" }, "Using one sets its stop and target and restarts the day count. A stop in red is lower than your present one, so you could lose more.")));
  dialog(close => h("div", { class: "stack" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", {}, d.rows.length > 1 ? "Your holdings, reanalyzed" : `${d.rows[0]?.symbol || ""}, reanalyzed`), d.rows[0]?.at && h("div", { class: "faint" }, `${whenSaid(d.rows)}, kept until ${whenEnds(d.until)}`)), h("button", { class: "btn small", "aria-label": "Close", onclick: close }, "✕")), d.market && h("p", { class: d.rows.some(r => r.news?.word === "Bad") ? "note warn" : "note" }, `The market's own headlines are ${{ Good: "mostly good", Bad: "mostly bad" }[d.market.word] || "mixed"}. `, d.rows.some(r => r.news?.word === "Bad") ? `The news is mostly bad about ${d.rows.filter(r => r.news?.word === "Bad").map(r => r.symbol).join(", ")}. Read it below before the market opens.` : "None of these holdings has mostly bad news. ", " News is judged by a simple count of good and bad words."), h("div", { class: "scroll tall" }, d.rows.map(card)), h("p", { class: "faint" }, "Worked out from the newest prices at that time. These are chances, not promises. Five years is never suggested, because no share's history here is long enough to check it.")), true);
}
const table = (heads, rows) => h("table", {}, h("thead", {}, h("tr", {}, heads.map(([t, r]) => h("th", { class: r ? "r" : "" }, t)))), h("tbody", {}, rows));
const tile = (label, value, cls = "") => h("div", {}, h("span", {}, label), h("div", { class: "big " + cls }, value));
/* Close a real day trade. The usual preview still comes first. */
const closeDay = (x, button) => attempt(async () => liveDialog(await ask("prepare_order", x.symbol, x.qty < 0 ? "BUY" : "SELL", Math.abs(x.qty), S.state.realtime && S.state.market === "Open" ? "MARKET" : "LIMIT", x.price, "MIS", null, null)), button);
async function drawPortfolio() {
  const main = $("main"); if (!main.querySelector("[data-view=portfolio]")) put(main, h("div", { class: "pad dim", "data-view": "portfolio" }, "Loading your account…"));
  const d = await attempt(() => ask("portfolio")); if (!d || S.view !== "portfolio") return;
  if (!S.badged && !Object.keys(d.badges).length && (d.positions.length || d.holdings?.length)) { S.badged = true; setTimeout(() => S.view === "portfolio" && !$("dialog").open && drawPortfolio(), 6000); }  // the lists were still loading
  const cell = (v, cls) => h("td", { class: "r" }, num(v, cls)), blocks = [], all = [...(d.holdings?.length === undefined ? [] : d.holdings), ...d.positions].filter(follows), day = d.day;
  const dayTile = !day ? tile("Day's profit", "–") : tile(`${day.today ? "Today's profit" : "Profit on " + new Date(day.day + "T12:00:00+05:30").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" }).replace(",", "")}`, liveSum(day.today ? all : [], x => [`${signed(day.pnl + x, 0, "")}  ${signed(day.base > 0 ? 100 * (day.pnl + x) / day.base : 0)}`, tone(day.pnl + x)]));
  if (d.power) {
    const held = [...d.holdings, ...d.positions];
    blocks.push(h("div", { class: "tiles" }, tile("Account", rs(d.total)), dayTile, tile("Available", rs(d.funds.available)), tile("Holdings", String(held.length))), h("p", { class: "faint" }, "The day's profit is before charges. Outside trading days it stays that of the last trading day."), reviewBar(d.review),
      h("div", { class: "block" }, h("h2", {}, "Holdings and positions"), held.length ? table([["Stock"], ["Quantity", 1], ["Average", 1], ["Price", 1], ["Day", 1], ["Profit", 1], ["Stop", 1], ["Target", 1], ["Holding period"], ["Days"], [""]], held.map(x => h("tr", {}, nameCell(x, d.badges[x.symbol]), cell(fmt(x.qty, 0)), cell(fmt(x.avg)), h("td", { class: "r" }, follows(x) ? livePrice(x.symbol, x.price) : num(fmt(x.price))), h("td", { class: "r" }, liveDayProfit(x)), h("td", { class: "r" }, follows(x) ? liveProfit(x, v => rs(v)) : num(rs(x.pnl), tone(x.pnl))), cell(fmt(x.stop)), cell(fmt(x.target)), heldCells(x), h("td", { class: "r" }, saidOf(d.review, x), x.product !== "MIS" ? reButton(x.symbol) : x.exchange === "NSE" && h("button", { class: "btn small", onclick: e => closeDay(x, e.target) }, x.qty < 0 ? "Buy back" : "Sell all"))))) : h("p", { class: "dim" }, "Nothing held.")),
      h("div", { class: "block" }, h("h2", {}, "Automatic exits (GTT)"), d.gtts.length ? table([["Stock"], ["Quantity", 1], ["Triggers", 1], ["Status"]], d.gtts.map(g => h("tr", {}, h("td", {}, g.symbol), cell(fmt(g.qty, 0)), cell(g.triggers.map(x => fmt(x)).join(" or ")), h("td", {}, g.status)))) : h("p", { class: "dim" }, "None set.")),
      h("div", { class: "block" }, h("h2", {}, "Today's orders"), d.orders.length ? table([["Stock"], ["Side"], ["Filled", 1], ["Price", 1], ["Status"], [""]], d.orders.reverse().map(o => h("tr", {}, h("td", {}, o.tradingsymbol), h("td", {}, o.transaction_type), cell(`${o.filled_quantity} of ${o.quantity}`), cell(fmt(o.average_price || o.price)), h("td", { title: o.status_message || "" }, o.status), h("td", { class: "r" }, ["OPEN", "TRIGGER PENDING", "AMO REQ RECEIVED"].includes(o.status) && o.tag !== "skymoneysl" && h("button", { class: "btn small", onclick: e => attempt(() => ask("cancel_live", String(o.order_id)), e.target).then(drawPortfolio) }, "Cancel"))))) : h("p", { class: "dim" }, "None today.")));
  } else {
    const wait = d.orders.filter(o => o.status === "PENDING"), done = d.orders.filter(o => o.status !== "PENDING");
    blocks.push(h("div", { class: "tiles" }, tile("Account", liveSum(all, x => [rs(d.total + x)])), dayTile, tile("Total profit", liveSum(all, x => [`${signed(d.pnl + x, 0, "")}  ${signed(100 * (d.pnl + x) / d.start)}`, tone(d.pnl + x)])), tile("Cash", rs(d.cash)), tile("Closed trades", String(d.closed)), tile("Won", d.closed ? fmt(100 * d.wins / d.closed, 0) + "%" : "–")), reviewBar(d.review),
      d.curve.length > 2 && h("div", { class: "block" }, h("h2", {}, "Account value"), lineChart(d.curve.map(x => [x.day, x.value]), [["Account", "--accent"]], 180)),
      h("div", { class: "block" }, h("h2", {}, "Open positions"), d.positions.length ? table([["Stock"], ["Quantity", 1], ["Average", 1], ["Price", 1], ["Day", 1], ["Profit", 1], ["Stop", 1], ["Target", 1], ["Holding period"], ["Days"], [""]], d.positions.map(x => h("tr", {}, nameCell(x, d.badges[x.symbol]), cell(fmt(x.qty, x.kind === "mf" ? 2 : 0)), cell(fmt(x.avg)), h("td", { class: "r" }, follows(x) ? livePrice(x.symbol, x.price) : num(fmt(x.price))), h("td", { class: "r" }, liveDayProfit(x)), h("td", { class: "r" }, follows(x) ? liveProfit(x, (v, pct) => `${rs(v)}  ${signed(pct, 1)}`) : num(`${rs(x.pnl)}  ${signed(x.pnl_pct, 1)}`, tone(x.pnl))), stopCell(x), cell(fmt(x.target)), heldCells(x), h("td", { class: "r" }, h("div", { class: "row end" }, saidOf(d.review, x), x.product !== "MIS" && (x.kind === "equity" || x.kind === "etf") && reButton(x.symbol), h("button", { class: "btn small", onclick: () => exitDialog(x) }, "Manage")))))) : h("p", { class: "dim" }, "Nothing held yet. Analyse a section and place a TEST order.")),
      wait.length > 0 && h("div", { class: "block" }, h("h2", {}, "Waiting orders"), table([["Stock"], ["Side"], ["Quantity", 1], ["Price", 1], ["Note"], [""]], wait.map(o => h("tr", {}, h("td", {}, h("b", {}, o.symbol)), h("td", {}, o.short ? o.side === "SELL" ? "Short sale" : "Buy back" : word(o.side)), cell(fmt(o.qty, 0)), cell(o.price ? fmt(o.price) : "Market"), h("td", { class: "dim" }, o.note), h("td", { class: "r" }, h("button", { class: "btn small", onclick: e => attempt(() => ask("test_cancel", o.id), e.target).then(drawPortfolio) }, "Cancel")))))),
      done.length > 0 && h("div", { class: "block" }, h("h2", {}, "History"), table([["Date"], ["Stock"], ["Side"], ["Quantity", 1], ["Price", 1], ["Charges", 1], ["Profit", 1], ["Note"]], done.map(o => h("tr", {}, h("td", { class: "n" }, new Date(o.done * 1000).toLocaleDateString("en-IN")), h("td", {}, o.symbol), h("td", {}, o.short ? o.side === "SELL" ? "Short sale" : "Buy back" : word(o.side)), cell(fmt(o.qty, 0)), cell(fmt(o.fill)), cell(rs(o.fees, 2)), cell(o.pnl === null ? "–" : rs(o.pnl), tone(o.pnl)), h("td", { class: "dim" }, o.status === "FILLED" ? o.note : `${o.status.toLowerCase()}: ${o.note}`))))));
  }
  const old = main.querySelector(".scroll")?.scrollTop || 0; put(main, h("div", { class: "head", "data-view": "portfolio" }, h("h1", { class: "grow" }, d.power ? "Zerodha portfolio" : "TEST portfolio"), (d.positions.length > 0 || d.holdings?.length > 0) && h("button", { class: "btn main", disabled: S.state?.job.running, onclick: e => attempt(() => ask("reanalyze", ""), e.target).then(poll) }, "Reanalyze all"), h("button", { class: "btn", onclick: drawPortfolio }, "Refresh")), h("div", { id: "job-slot" }, [jobBar()].filter(Boolean)), h("div", { class: "scroll pad" }, h("div", { class: "block" }, blocks))); main.querySelector(".scroll").scrollTop = old;
}
/* A stop loss that follows says so: where it began, or the price from which it starts to move. */
function stopCell(x) {
  const moved = x.trail && x.first_stop && (x.qty < 0 ? x.stop < x.first_stop : x.stop > x.first_stop);
  return h("td", { class: "r" }, num(fmt(x.stop)), x.trail > 0 && h("div", { class: "faint" }, x.hit ? `trailing, target was ${fmt(x.target)}` : moved ? `trailing, was ${fmt(x.first_stop)}` : `trails from ${fmt(x.trail_from)}`), x.line > 0 && h("div", { class: "faint", title: `Dips during the day do not sell it. If it falls to ${fmt(x.line)}, it is sold at once.` }, "counts at the close"));
}
function exitDialog(x) {
  dialog(close => { const n = v => h("input", { type: "number", step: "any", min: "0", value: v === null ? "" : String(v) }), stop = n(x.stop), target = n(x.target), qty = n(x.qty), can = x.kind === "equity" || x.kind === "etf", owe = x.qty < 0; if (owe) qty.value = String(-x.qty);
    const sell = q => e => attempt(async () => { await ask("test_order", x.symbol, owe ? "BUY" : "SELL", Math.abs(q ?? Number(qty.value)), "MARKET", null, owe ? "MIS" : "CNC", null, null); toast(owe ? "TEST buy-back placed. It fills on the next fresh price." : "TEST sale placed. It fills on the next fresh price.", "good"); close(); drawPortfolio(); }, e.target);
    const flip = (what, label, on, text) => { const said = h("p", { class: "faint" }, text), box = tickBox(label, on, now => attempt(async () => { try { await ask("test_switch", x.symbol, what, now); toast(`${x.symbol}: ${label[0].toLowerCase()}${label.slice(1)} is ${now ? "on" : "off"}`, "good"); drawPortfolio(); } catch (err) { box.firstChild.checked = !now; throw err; } })); return h("div", {}, box, said); };
    const convert = e => attempt(async () => { await ask("test_convert", x.symbol); toast(`${x.symbol} is now a longterm holding. Checking which holding period fits…`, "good"); close(); drawPortfolio(); await ask("reanalyze", x.symbol); poll(); }, e.target);
    return h("div", { class: "stack" }, h("h1", {}, x.symbol), can && [h("div", { class: "form" }, h("label", {}, "Stop loss", stop), h("label", {}, "Target", target), h("label", {}, " ", h("button", { class: "btn", onclick: e => attempt(async () => { await ask("test_exits", x.symbol, stop.value, target.value); toast("Exits updated", "good"); close(); drawPortfolio(); }, e.target) }, "Save exits"))), h("div", { class: "ticks" }, flip("trail", "Trailing stop loss", x.trail, x.hit ? "It follows the best price since the target was hit." : trailText(x.avg, x.first_stop || x.stop, owe)), !owe && x.product !== "MIS" && flip("closing", "Count the stop loss only at the closing price", x.closing, x.closing && x.line ? `Dips during the day do not sell it. If it closes below ${fmt(x.stop)}, it is sold the next trading day. If it falls to ${fmt(x.line)}, it is sold at once.` : closingText(x.avg, x.first_stop || x.stop)))], h("div", { class: "form" }, h("label", {}, owe ? "Buy back quantity" : "Sell quantity", qty), h("label", {}, " ", h("button", { class: "btn", onclick: sell() }, owe ? "Buy back part" : "Sell part")), h("label", {}, " ", h("button", { class: "btn main", onclick: sell(x.qty) }, owe ? "Buy back all" : "Sell all"))), can && !owe && x.product !== "MIS" && h("div", { class: "row" }, h("span", { class: "dim grow" }, "To change the holding period, let the engine work out the stop and target for each one."), reButton(x.symbol)), can && !owe && x.product === "MIS" && h("div", { class: "note row" }, h("span", { class: "grow" }, "This trade is sold by 3:15 pm today. Convert it to longterm and you keep the shares. Delivery charges are a little higher. The stop loss and target stay until you choose a holding period."), h("button", { class: "btn", onclick: convert }, "Convert to longterm")), h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Close"))); });
}

/* ---------- momentum ---------- */
async function drawMomentum() {
  const seg = S.momSeg ||= "small", main = $("main"), ready = () => main.querySelector("[data-view=momentum]");
  if (!ready()) put(main, h("div", { class: "pad dim", "data-view": "momentum" }, "Loading the momentum pot…"));
  const d = await attempt(() => ask("momentum", seg)); if (!d || S.view !== "momentum" || seg !== S.momSeg) return;
  const cell = (v, cls) => h("td", { class: "r" }, num(v, cls)), busy = S.state?.job.running, power = S.state?.power, cap = S.boot.segments[seg].toLowerCase();
  const go = label => h("button", { class: "btn main", disabled: busy || power, onclick: e => attempt(() => ask("momentum_update", seg), e.target).then(poll) }, label);
  const act = !d.started ? go("Start with TEST money") : d.waiting.length ? h("span", { class: "dim" }, "Orders are waiting") : d.left ? h("span", { class: "dim" }, `Next change in ${d.left} trading day${d.left > 1 ? "s" : ""}`) : go("Make this month's changes");
  const head = h("div", { class: "head", "data-view": "momentum" }, h("h1", {}, "Momentum"), h("select", { "aria-label": "Section", onchange: e => { S.momSeg = e.target.value; drawMomentum(); } }, ["small", "mid"].map(k => h("option", { value: k, selected: k === seg }, S.boot.segments[k]))), h("span", { class: "grow" }), act, d.started && h("button", { class: "btn", disabled: busy, onclick: () => momentumReset(seg) }, "Start again"));
  const facts = seg === "small" ? "In small caps the test from 2008 to 2022 gave 18.6% a year against 5.4% for simply holding the group. It also fell 79% from its peak along the way." : "In mid caps the test from 2008 to 2022 gave 11.1% a year against 7.1% for simply holding the group. It also fell 74% from its peak along the way, and the lead could still be luck.";
  const risk = h("p", { class: "note warn" }, `${facts} Tax on short-term gains is not counted.`), blocks = [];
  if (power) blocks.push(h("p", { class: "note" }, "This page only ever uses virtual money. Switch to TEST to make changes."));
  if (intraday()) blocks.push(h("p", { class: "note" }, "Momentum does not follow the Intraday mood. It is a rule about the past year and holds shares for months, with TEST money of its own."));
  if (!d.started) blocks.push(h("div", { class: "block" }, h("h2", {}, "How it works"), h("p", {}, `Once a month it holds the ${d.most} strongest of ${d.group} ${cap} stocks: the ones that rose most over the past year, leaving out the latest month. Each gets an equal amount.`),
      h("p", {}, `It starts with its own ${rs(d.capital)} of virtual money, separate from your TEST account. There are no stop losses, because the tested rule had none.`), h("p", {}, "When a change is due, this page tells you, and nothing happens until you press the button. Orders fill at the next fresh price, with normal costs.")), risk);
  else {
    const mine = 100 * d.pnl / d.start;
    blocks.push(h("div", { class: "tiles" }, tile("Pot", rs(d.total)), tile("Profit", signed(mine), tone(mine)), tile("NIFTY 50, no dividends", signed(d.nifty_pct), tone(d.nifty_pct)), tile("Below its peak", signed(d.fall, 1), tone(d.fall)), tile("Cash", rs(d.cash))),
      d.curve.length > 2 && h("div", { class: "block" }, h("div", { class: "legend" }, [["Momentum", "--accent"], ["NIFTY 50", "--blue"]].map(([l, c]) => h("span", {}, h("i", { style: { background: `var(${c})` } }), l))), lineChart(d.curve, [["Momentum", "--accent"], ["NIFTY 50", "--blue"]], 180)),
      d.waiting.length > 0 && h("div", { class: "block" }, h("h2", {}, `Waiting orders (${d.waiting.length})`), h("p", { class: "dim" }, "They fill at the first price traded after the order was placed. When the market is closed, that means the next session."), table([["Stock"], ["Side"], ["Quantity", 1], ["Last close", 1], ["About", 1]], d.waiting.map(o => h("tr", {}, h("td", { title: o.name }, h("b", {}, o.symbol)), h("td", {}, o.side === "BUY" ? "Buy" : "Sell"), cell(fmt(o.qty, 0)), cell(fmt(o.ref)), cell(rs(o.qty * o.ref)))))),
      d.lots.length > 0 && h("div", { class: "block" }, h("h2", {}, `Holding ${d.lots.length} stocks`), table([["Stock"], ["Rank", 1], ["Quantity", 1], ["Average", 1], ["Price", 1], ["Value", 1], ["Profit", 1]], d.lots.map(x => h("tr", {}, h("td", { title: x.name }, h("b", {}, x.symbol)), cell(x.rank ? String(x.rank) : "–"), cell(fmt(x.qty, 0)), cell(fmt(x.avg)), cell(fmt(x.price)), cell(rs(x.value)), cell(`${rs(x.pnl)}  ${signed(x.pnl_pct, 1)}`, tone(x.pnl)))))),
      h("div", { class: "block" }, h("h2", {}, `The list chosen on ${d.checked}`), table([["Rank", 1], ["Stock"], ["Company"], ["Sector"], ["Rise over the year", 1]], d.picks.map((x, n) => h("tr", {}, cell(String(n + 1)), h("td", {}, h("b", {}, x.symbol)), h("td", { class: "dim" }, x.name), h("td", { class: "dim" }, x.sector), cell(signed(x.rise, 0), tone(x.rise)))))), risk,
      d.history.length > 0 && h("div", { class: "block" }, h("h2", {}, "History"), table([["Date"], ["Stock"], ["Side"], ["Quantity", 1], ["Price", 1], ["Charges", 1], ["Profit", 1], ["Note"]], d.history.map(o => h("tr", {}, h("td", { class: "n" }, new Date(o.done * 1000).toLocaleDateString("en-IN")), h("td", {}, o.symbol), h("td", {}, o.side === "BUY" ? "Buy" : "Sell"), cell(fmt(o.qty, 0)), cell(fmt(o.fill)), cell(rs(o.fees, 2)), cell(o.pnl === null ? "–" : rs(o.pnl), tone(o.pnl)), h("td", { class: "dim" }, o.status === "FILLED" ? "Filled" : `Cancelled: ${o.note}`))))));
  }
  const old = main.querySelector(".scroll")?.scrollTop || 0; put(main, head, ...[jobBar()].filter(Boolean), h("div", { class: "scroll pad" }, h("div", { class: "block" }, blocks))); main.querySelector(".scroll").scrollTop = old;
}
function momentumReset(seg) {
  dialog(close => { const box = h("input", { type: "text", autocomplete: "off", placeholder: "RESET", "aria-label": "Type RESET" });
    return h("form", { onsubmit: e => { e.preventDefault(); attempt(async () => { await ask("momentum_reset", seg, box.value); close(); drawMomentum(); }); } }, h("h1", {}, `Clear the ${S.boot.segments[seg].toLowerCase()} pot?`), h("p", { class: "dim" }, "Its holdings, history and record are deleted. This cannot be undone. Your TEST account is not touched."), h("label", { class: "field" }, "Type RESET to continue", box),
      h("div", { class: "foot" }, h("button", { class: "btn", type: "button", onclick: close }, "Keep it"), h("button", { class: "btn main" }, "Clear the pot"))); });
}

/* ---------- live bot ---------- */
const CLOCK_SHORT = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const when = at => { const d = new Date(at * 1000), day = x => x.toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short" }); return day(d) === day(new Date()) ? CLOCK_SHORT.format(d) : `${day(d)}, ${CLOCK_SHORT.format(d)}`; };
const says = v => v.score === null ? ["–", "faint"] : v.score > .1 ? ["Buy", "act BUY"] : v.score < -.1 ? ["Sell", "act SELL"] : ["Hold", "dim"];
function drawBot() {
  const main = $("main"); main.dataset.view = "bot"; const slot = h("div", { class: "pick-box" });
  const add = async (what, button) => { const n = await attempt(() => ask("bot_add", what), button); if (n !== undefined && n !== null) { toast(n ? `${n} added` : "Already on the list", n ? "good" : "info"); followBot(); } };
  put(main, h("div", { class: "head" }, h("h1", {}, "Live bot"), h("span", { id: "bot-switch" }), slot, h("button", { class: "btn", onclick: e => add("mine", e.target) }, "Add my holdings"), h("button", { class: "btn", title: "The strongest Buys of the newest analysis, 10 at most", onclick: e => add("buys", e.target) }, "Add the strongest BUYs")),
    h("div", { id: "job-slot" }, [jobBar()].filter(Boolean)), h("div", { class: "about", id: "bot-note" }, "Loading…"), h("div", { class: "scroll pad" }, h("div", { class: "block" }, h("div", { id: "bot-list" }), h("div", { id: "bot-log" }))));
  searchBox(slot, "found-bot", "Add a share or ETF", "Add a share to the live bot", r => add([r.symbol]), r => ["large", "mid", "small", "etf"].includes(r.segment));
  S.botSeen = {}; followBot();
}
async function followBot() {
  clearTimeout(S.botTimer); if (S.view !== "bot") return;
  try { const d = await ask("bot"); if (S.view === "bot") fillBot(d); } catch (e) { const n = $("bot-note"); if (n) put(n, h("p", { class: "down" }, e.message)); }
  if (S.view === "bot") S.botTimer = setTimeout(followBot, S.state?.market === "Open" ? 2000 : 5000);
}
function fillBot(d) {
  const once = (id, data, make) => { const key = JSON.stringify(data); if (S.botSeen[id] !== key) { S.botSeen[id] = key; put($(id), make()); } }, cell = (v, cls) => h("td", { class: "r" }, num(v, cls));
  const flip = async e => { const r = await attempt(() => ask("save_settings", { bot_on: !d.on }), e.target); if (r) { S.settings = r; followBot(); } };
  once("bot-switch", d.on, () => h("button", { class: d.on ? "btn" : "btn main", onclick: flip }, d.on ? "Stop the bot" : "Start the bot"));
  const state = !d.on ? "The bot is off." : d.error ? "" : !d.rows.length ? "The bot is on. Add shares for it to watch." : d.stage ? `${d.stage}…` : d.open ? `Live. Prices ${d.every < 1 ? "arrive as they change" : `every ${Math.round(d.every)} seconds`}, last at ${IST.format(d.at * 1000)}. Strategies checked at ${IST.format(d.looked * 1000)}. ${d.next ? `Signals can change at ${d.next}.` : "The last signals of the day are in."}` : "The bot is on and waits for the market. It starts by itself at 9:15 am on the next trading day, if the app is open.";
  put($("bot-note"), d.on && d.error && h("p", { class: "down" }, d.error), state && h("p", {}, state), h("p", { class: "dim" }, (d.view === "1D" ? "Intraday mood: each Buy or short sale is for the same day, and ends by 3:15 pm. " : "Longterm mood: each Buy is meant for months. ") + "It only shows signals. It never buys or sells anything, not even in TEST. Acting on a signal is up to you."));
  once("bot-list", [d.rows, d.on, d.view, S.botOpen, S.botVotes], () => d.rows.length ? table([["Stock"], ["Price", 1], ["Day", 1], ["Signal"], ["Since"], ["Buy votes", 1], ["Stop", 1], ["Target", 1], ["Why"]], d.rows.flatMap(r => [
    h("tr", { class: "pick", tabindex: "0", "aria-expanded": String(S.botOpen === r.symbol), onclick: () => openVotes(r.symbol), onkeydown: e => e.key === "Enter" && openVotes(r.symbol) },
      h("td", { class: "name", title: r.name || "" }, h("b", {}, r.symbol), r.levels && h("div", { class: "faint" }, `${r.shorted ? "Sold short" : "Buy"} at ${fmt(r.levels.price)}, ${signed((r.shorted ? -100 : 100) * (r.price / r.levels.price - 1))}`)),
      h("td", { class: "r" }, livePrice(r.symbol, r.price)), h("td", { class: "r" }, liveDay(r.symbol, r.day)), h("td", {}, r.signal ? h("span", { class: "act " + r.signal.split(" ")[0] }, word(r.signal)) : h("span", { class: "faint" }, "Not checked"), r.signal && r.leaning && h("div", { class: "faint" }, `Leaning to ${word(r.leaning).toLowerCase()}`)),
      h("td", {}, num(r.since ? when(r.since) : "–", "faint")), h("td", { class: "r" }, r.gauge && gauge(r.buy, `bot:${r.symbol}`, { size: 62, held: followed(r) }), num(r.buy === null || r.buy === undefined ? "–" : `${r.buy}%`), r.for !== null && r.for !== undefined && h("div", { class: "faint" }, `${r.for} buy, ${r.against} sell`)), cell(fmt(r.levels?.stop)), cell(fmt(r.levels?.target)), h("td", { class: "dim why" }, r.locked === "up" ? "Locked at its upper limit. " : r.locked === "down" ? "Locked at its lower limit. " : "", r.why || "")),
    S.botOpen === r.symbol && h("tr", {}, h("td", { colspan: "9" }, r.gauge && h("div", { class: "bot-gauge" }, gauge(r.buy, `bot-large:${r.symbol}`, { size: 260, held: followed(r), labels: true }), h("div", {}, sidesLine({ ...r.gauge, buy: r.buy }), familyGauges(r.gauge, `bot:${r.symbol}`, followed(r)), h("p", { class: "faint" }, d.view === "1D" ? "Votes from 15-minute candles. The needle and the signal both move only when a candle closes." : "Votes from daily candles. The needle may move every minute, but the signal changes only when a 15-minute candle closes."))), !S.botVotes ? h("p", { class: "dim" }, "Loading…") : S.botVotes.length ? h("div", { class: "says" }, S.botVotes.map(v => { const [w, c] = says(v); return h("div", { title: v.idea }, h("span", {}, v.label), h("span", { class: c }, w)); })) : h("p", { class: "dim" }, "The strategies have not run on this share yet."),
      h("button", { class: "btn small", onclick: e => attempt(() => ask("bot_remove", r.symbol).then(followBot), e.target) }, `Stop watching ${r.symbol}`))) || null].filter(Boolean)))
    : h("div", {}, h("h2", {}, "How it works"), h("p", {}, "Add the shares you want to follow and start the bot. While the market is open, it follows live prices and runs all 20 strategies " + (d.view === "1D" ? "each time a 15-minute candle closes." : "once a minute.")), h("p", {}, "The signal changes only when a 15-minute candle closes, so it does not flip back and forth all day. After a Buy, the share stays on Buy or Hold until it reaches its stop or target, " + (d.view === "1D" ? "it is 3:15 pm" : "its time is over") + ", or buy votes fall below 35%. Then it says Sell. " + (d.view === "1D" ? "A short sale is followed in the same way, turned around, and ends with Buy back. " : "") + "Every change is written down with its reason."), h("p", {}, "It needs live prices from Upstox and an open app.")));
  once("bot-log", [d.log, d.ended, d.changes, d.ai, d.view], () => [h("h2", {}, "Changes of signal"), h("p", { class: "dim" }, d.log.length ? `${d.changes} today.` : "None yet."), d.ended.map(x => h("p", {}, `Finished ${x.short ? "short sales" : "Buys"}: ${fmt(x.n, 0)}. ${fmt(x.up, 0)} ended with a gain. Average ${signed(x.mean, 2)}, before costs${d.view === "1D" ? " of about 0.3%" : ""}.`)), h("p", { class: "note" }, (d.view === "1D" ? `Votes on 15-minute candles are weak evidence. ${S.boot.short_range_note} Costs come on top. ` : "In a replay of 2025 and 2026 on 60 mid caps, the average Buy ended 0.2% lower, before costs, and 29 in 100 ended higher. ") + "Use these signals to watch the market, not as proof of a profit."), d.log.length > 0 && table([["Time"], ["Stock"], ["Change"], ["Price", 1], ["Buy votes", 1], ["Why"]], d.log.map(x => h("tr", {}, h("td", { class: "n" }, when(x.at)), h("td", {}, h("b", {}, x.symbol)), h("td", {}, `${word(x.was)} to `, h("span", { class: "act " + x.now.split(" ")[0] }, word(x.now))), cell(fmt(x.price)), cell(`${x.buy}%`), h("td", { class: "dim why" }, x.why, x.ai && h("div", {}, h("b", {}, "AI: "), x.ai)))))]);
  if (S.botOpen && d.looked !== S.botVotesAt) loadVotes(d.looked);
}
const followed = r => r.signal === "HOLD" || !!r.levels && !r.shorted;
async function loadVotes(at) { const symbol = S.botOpen; S.botVotesAt = at; const v = await attempt(() => ask("bot_votes", symbol)); if (S.botOpen === symbol) S.botVotes = v || []; }
async function openVotes(symbol) { S.botOpen = S.botOpen === symbol ? "" : symbol; S.botVotes = null; if (S.botOpen) await loadVotes(S.botVotesAt || 0); followBot(); }

/* ---------- backtest ---------- */
function dayTest(b) {
  const s = b.stats, k = b.basket_stats, cost = s.gross_pct === null ? null : s.gross_pct - s.avg_pct, cell = (v, cls) => h("td", { class: "r" }, num(v, cls)), pays = b.paying_stats;
  const row = ([l, x]) => h("tr", {}, h("td", {}, l), cell(signed(x.total, 1), tone(x.total)), cell(fmt(x.fall, 1) + "%"), cell(x.trades ? fmt(x.trades, 0) : "–"), cell(x.win_rate === null ? "–" : fmt(x.win_rate, 0) + "%"), cell(x.avg_pct === null ? "–" : signed(x.avg_pct, 2), tone(x.avg_pct)), cell(fmt(x.good_days, 0) + "%"));
  return h("div", { class: "scroll pad" }, h("div", { class: "block" }, h("h2", {}, `Same-day trading, ${b.sector || S.boot.segments[b.segment]}: ${b.count} names, ${b.days} trading days from ${b.curve[0][0]} to ${b.curve[b.curve.length - 1][0]}`),
    h("p", { class: "dim" }, "Bought at 9:30 am after the votes of the evening before, sold at the stop, at the target or at 3:15 pm. Nothing is kept overnight and nothing is borrowed."),
    h("p", { class: "note " + (s.total <= 0 || s.total < k.total ? "warn" : "") }, `The engine ${s.total < 0 ? "lost" : "made"} ${fmt(Math.abs(s.total), 1)}% in these ${b.days} days. Holding all these stocks ${k.total < 0 ? "lost" : "made"} ${fmt(Math.abs(k.total), 1)}%.${cost === null ? "" : ` The average trade moved ${signed(s.gross_pct, 2)} before costs, and costs took ${fmt(cost, 2)}%. All costs together were ${fmt(s.costs, 1)}% of the account.`}`),
    table([[""], ["Total", 1], ["Worst fall", 1], ["Trades", 1], ["Won", 1], ["Average trade", 1], ["Days in profit", 1]], [["Skymoney engine", s], ["Only trades its own plan expects to pay", pays], ["Engine, if slippage were double", b.stress_stats], ["NIFTY 50, held", b.index_stats], ["Same group, held", k]].map(row)),
    !pays.trades && h("p", { class: "dim" }, "Not one trade was expected to pay after costs, so an engine that waits for such a trade would not have traded."),
    h("div", { class: "tiles" }, tile("Sold at the target", String(b.stops.Target)), tile("Sold at the stop", String(b.stops["Stop loss"])), b.stops["Trailing stop"] > 0 && tile("Sold at the trailing stop", String(b.stops["Trailing stop"])), b.stops["Past the target"] > 0 && tile("Held on past the target", String(b.stops["Past the target"])), tile("Sold at 3:15 pm", String(b.stops["3:15 pm"])), tile("Profit factor", s.profit_factor === null ? "–" : fmt(s.profit_factor)))),
    h("div", { class: "block" }, h("div", { class: "legend" }, [["Skymoney engine", "--accent"], ["NIFTY 50", "--blue"], ["Same group, held", "--ink-3"]].map(([l, c]) => h("span", {}, h("i", { style: { background: `var(${c})` } }), l))), lineChart(b.curve, [["Skymoney engine", "--accent"], ["NIFTY 50", "--blue"], ["Same group, held", "--ink-3"]])),
    h("p", { class: "note" }, `${b.days} days are very few, so luck plays a large part. Free 15-minute candles go back about 60 trading days. Skymoney keeps the ones it downloads, so this test grows longer with time. It uses today's list of companies, and assumes that you get the 9:30 price, a little worse for slippage. If a candle touches both stop and target, the stop counts.`),
    h("div", { class: "block" }, h("h2", {}, "Each strategy alone, with a fixed stop and target"), table([["Strategy"], ["Total", 1], ["Worst fall", 1], ["Trades", 1], ["Won", 1], ["Average trade", 1], ["Days in profit", 1]], b.lab.map(r => row([r.label, r])))),
    b.shorts && h("div", { class: "block" }, h("h2", {}, "Short sales, counted apart"), h("p", { class: "dim" }, "Sold at 9:30 am when Sell votes reach your Buy border, bought back the same day at the stop, at the target or at 3:15 pm. None of this is in the results above."),
      table([[""], ["Total", 1], ["Worst fall", 1], ["Trades", 1], ["Won", 1], ["Average trade", 1], ["Days in profit", 1]], [["Short sales", b.shorts.stats], ["Only those its own plan expects to pay", b.shorts.paying_stats], ["If slippage were double", b.shorts.stress_stats]].map(row)),
      h("p", { class: "note " + (b.shorts.stats.total <= 0 ? "warn" : "") }, b.shorts.stats.trades ? `The average short sale moved ${signed(b.shorts.stats.gross_pct, 2)} before costs and ${signed(b.shorts.stats.avg_pct, 2)} after them.` : "No short sale was made.", " Real life is a little worse: a share locked at its upper limit cannot be bought back.")),
    b.trades.length > 0 && h("div", { class: "block" }, h("h2", {}, "Latest trades"), table([["Stock"], ["Day"], ["Sold at"], ["In", 1], ["Out", 1], ["Profit", 1], ["Why it sold"]], b.trades.slice(0, 60).map(t => h("tr", {}, h("td", {}, h("b", {}, t.symbol)), h("td", { class: "n" }, t.day), h("td", { class: "n" }, t.at), cell(fmt(t.entry)), cell(fmt(t.exit)), cell(signed(t.pct, 2), tone(t.pct)), h("td", { class: "dim" }, t.why))))));
}
function drawBacktest() {
  const usual = k => { const x = S.settings[`hold_${k}`]; return !x || x === "best" || x === "6M" ? "positional" : x; };  // six months was tested as the positional plan
  const trailing = S.settings[intraday() ? "trail_day" : "trail_long"], p = S.picks.bt ||= { seg: "large", o: { exits: usual("large"), enter: S.settings.min_buy_pct, max_positions: S.settings.max_open_positions, stop_atr: 2.5, target_r: 2, max_days: 30, futures: 1200, risk_pct: S.settings.risk_per_trade_pct, capital: S.settings.test_capital } }, day = intraday(), b = S.bt && (S.bt.mood === "intraday") === day ? S.bt : null;
  if (!p.picked) p.o.exits = usual(p.seg);  // follows Settings until you choose another
  const seg = h("select", { "aria-label": "Section", onchange: e => { p.seg = e.target.value; p.picked = false; p.closing = undefined; drawBacktest(); } }, (day ? ["large", "mid", "small", "etf"] : ["large", "mid", "small", "penny", "etf"]).map(k => h("option", { value: k, selected: k === p.seg }, S.boot.segments[k])));
  const opt = (k, label, step) => h("label", { class: "field" }, label, h("input", { type: "number", step: String(step), value: String(p.o[k]), style: { width: "104px" }, oninput: e => p.o[k] = Number(e.target.value) }));
  const top = h("div", { class: "head" }, h("h1", {}, "Backtest"), seg, controls(p.seg, "Run test", x => ask("backtest", p.seg, x.count, x.sector, { ...p.o, trail: p.trail ?? trailing, ride: p.ride ?? S.settings.ride, closing: !day && (p.closing ?? (p.seg === "small" && S.settings.closing_small)), enter: p.o.enter / 100, ...(!day && p.years && { years: p.years }) }), BIGGEST_TEST));
  const exits = h("label", { class: "field" }, "Stops and targets", h("select", { onchange: e => { p.o.exits = e.target.value; p.picked = true; drawBacktest(); } }, [["short", "Live plan, short swing"], ["swing", "Live plan, swing"], ["positional", "Live plan, positional"], ...Object.entries(S.boot.periods).map(([k, x]) => [k, `Live plan, ${x.label}`]), ["fixed", "Fixed distances"]].map(([k, l]) => h("option", { value: k, selected: k === p.o.exits }, k === usual(p.seg) ? `${l}, usual here` : l))));
  const [oldest, latest] = S.boot.backtest_years, pickYear = (n, label) => h("label", { class: "field" }, label, h("select", { onchange: e => { p.years[n] = Number(e.target.value); if (p.years[0] > p.years[1]) p.years[1 - n] = p.years[n]; drawBacktest(); } }, Array.from({ length: latest - oldest + 1 }, (_, i) => latest - i).map(y => h("option", { value: String(y), selected: y === p.years[n] }, String(y)))));
  const period = [h("label", { class: "field" }, "Period", h("select", { onchange: e => { p.years = e.target.value ? [latest - 5, latest] : null; drawBacktest(); } }, h("option", { value: "", selected: !p.years }, "Last 4 years"), h("option", { value: "1", selected: !!p.years }, "Choose years"))), p.years && [pickYear(0, "From"), pickYear(1, "To, included")]];
  const rules = h("div", { class: "head" }, !day && [period, exits], opt("enter", "Buy votes from, %", 1), opt("max_positions", day ? "Trades a day, at most" : "Positions at once", 1), opt("risk_pct", "Risk per trade, %", .1), opt("capital", "Starting money, ₹", 1000), h("label", { class: "field" }, "Trailing stop", h("select", { onchange: e => p.trail = e.target.value === "1" }, h("option", { value: "1", selected: p.trail ?? trailing }, "On"), h("option", { value: "", selected: !(p.trail ?? trailing) }, "Off"))), h("label", { class: "field" }, "Early target", h("select", { onchange: e => p.ride = e.target.value === "1" }, h("option", { value: "1", selected: p.ride ?? S.settings.ride }, "Hold for more"), h("option", { value: "", selected: !(p.ride ?? S.settings.ride) }, "Sell"))), !day && h("label", { class: "field" }, "Stop loss counts", h("select", { onchange: e => p.closing = e.target.value === "1" }, h("option", { value: "", selected: !(p.closing ?? (p.seg === "small" && S.settings.closing_small)) }, "At every touch"), h("option", { value: "1", selected: p.closing ?? (p.seg === "small" && S.settings.closing_small) }, "At the close"))), (day || p.o.exits !== "fixed") && h("label", { class: "field", title: "More futures make each target and stop choice steadier. The test takes longer." }, "Simulated futures", h("input", { type: "number", min: "500", max: "10000", step: "100", value: String(p.o.futures), style: { width: "104px" }, oninput: e => { p.o.futures = Number(e.target.value); slow.textContent = slowText(); } })), !day && p.o.exits === "fixed" && [opt("stop_atr", "Stop, in ATRs", .1), opt("target_r", "Target, times risk", .1), opt("max_days", "Longest hold, days", 1)]);
  const slowText = () => p.o.exits !== "fixed" && p.o.futures > 1500 ? `${fmt(p.o.futures, 0)} futures make this test slower than the usual 1,200. The choice of targets gets steadier, not better.` : "", slow = h("p", { class: "about dim slow" }, slowText());
  const out = [top, rules, slow, jobBar()];
  if (day) out.push(b ? dayTest(b) : h("div", { class: "empty" }, h("h1", {}, "Test before you trust"), h("p", {}, "The engine is in Intraday mood, so this tests same-day trading: buy at 9:30 am, sell the same day, on 15-minute candles, with every tax and fee. The engine runs first, then all 20 strategies alone."), h("p", { class: "dim" }, "Free 15-minute candles go back only about 60 trading days. For a test over years, switch to Longterm in Settings.")));
  else if (!b) out.push(h("div", { class: "empty" }, h("h1", {}, "Test before you trust"), h("p", {}, "Replays the last four years, or any years you choose since 2008, one day at a time, with the companies that were in the group back then, the same stops and targets as the live plan, and every tax and fee. The combined engine runs first, then all 20 strategies alone, so you can see which ones earned their place."), h("p", { class: "dim" }, "Analyse never runs this. It works only when you press Run test. A long period takes several minutes, because it downloads older prices the first time.")));
  else {
    const s = b.stats, k = b.basket_stats, n = b.index_stats, beat = s.cagr - k.cagr, c = b.cover, nifty = b.index_fund ? "NIFTY 50 fund" : "NIFTY 50, no dividends";
    const scope = c ? `The group is rebuilt every half-year from ${c.by_value ? "AMFI's official size lists, which start in 2018. Before that, companies are ranked by how much money traded in them each day" : "AMFI's official size lists"}: ${c.names} companies in all, including ${c.left.length} no longer on NSE. Prices cover ${fmt(c.priced_pct, 1)}% of it${c.missing.length ? `. No prices for ${c.missing.slice(0, 8).join(", ")}${c.missing.length > 8 ? ` and ${c.missing.length - 8} more` : ""}` : ""}.${c.late ? ` The newest list is from ${c.last_list}, so later changes are missing.` : ""}` : b.segment === "penny" ? "These are today's penny stocks. Many are here because their price fell, so the past result of trading or holding them looks worse than it would have been for the penny stocks of that time." : "These are today's members of the section. Some are here because they did well, and failures have been removed, so every result except NIFTY's looks better than it would have been.";
    out.push(h("div", { class: "scroll pad" }, h("div", { class: "block" }, h("h2", {}, `${b.sector || S.boot.segments[b.segment]}: ${b.count} names from ${b.curve[0][0]} to ${b.curve[b.curve.length - 1][0]}`), b.exits && h("p", { class: "dim" }, `Started with ${rs(b.capital)}. Fees are counted on the real size of each trade, and only whole shares are bought. `, b.exits === "fixed" ? "Stops and targets at fixed distances." : `Holding time: ${S.boot.styles[b.exits] || S.boot.periods[b.exits].label}. Each plan came from ${fmt(b.futures, 0)} simulated futures.`),
      h("p", { class: "note " + (beat < 0 ? "warn" : "") }, beat < 0 ? `The engine made ${fmt(s.cagr, 1)}% a year. Buying all these stocks equally and holding made ${fmt(k.cagr, 1)}%, so trading did worse than simply holding.` : `The engine made ${fmt(s.cagr, 1)}% a year, ${fmt(beat, 1)} points more than buying all these stocks equally and holding.`),
      table([[""], ["Return a year", 1], ["Total", 1], ["Sharpe", 1], ["Worst fall", 1]], [["Skymoney engine", s], ["Engine, if slippage were double", b.stress_stats], [nifty, n], ["Same group, held equally", k], ["Plain 12-month momentum", b.momentum_stats]].map(([l, x]) => h("tr", {}, h("td", {}, l), [signed(x.cagr, 1), signed(x.total, 0), fmt(x.sharpe), fmt(x.fall, 1) + "%"].map(v => h("td", { class: "r" }, num(v)))))),
      h("div", { class: "tiles" }, tile("Trades", String(s.trades)), tile("Won", s.win_rate === null ? "–" : fmt(s.win_rate, 0) + "%"), tile("Profit factor", fmt(s.profit_factor)), tile("Average hold", s.avg_days ? fmt(s.avg_days, 0) + " days" : "–"), tile("Money at work", b.invested + "%"), tile("Costs a year", fmt(b.cost_pct, 1) + "%"), b.waited > 0 && tile("Sales delayed by a price limit", String(b.waited)), tile("Chance it is skill", s.confidence + "%"))),
      b.after_tax && h("div", { class: "block" }, h("h2", {}, "After income tax, a year"), h("div", { class: "tiles" }, tile("Skymoney engine", signed(b.after_tax.engine, 1), tone(b.after_tax.engine)), tile("Engine, idle cash earning 6%", signed(b.after_tax.with_cash, 1), tone(b.after_tax.with_cash)), tile(`${nifty}, sold at the end`, signed(b.after_tax.index, 1), tone(b.after_tax.index))),
        h("p", { class: "dim" }, `Profit on shares held up to a year is taxed at 20%, plus 4% cess on the tax. Longer holds pay 12.5% above ₹1.25 lakh a year. Losses reduce later tax. ${fmt(100 - b.invested, 0)}% of the money sat idle on average. The middle figure puts it in a liquid fund, taxed at 30%. All other figures on this page are before tax.`)),
      h("div", { class: "block" }, h("div", { class: "legend" }, [["Skymoney engine", "--accent"], [nifty, "--blue"], ["Same group, held", "--ink-3"]].map(([l, c]) => h("span", {}, h("i", { style: { background: `var(${c})` } }), l))), lineChart(b.curve, [["Skymoney engine", "--accent"], [nifty, "--blue"], ["Same group, held", "--ink-3"]])),
      h("div", { class: "block" }, h("h2", {}, "Year by year"), table([["Year"], ["Engine", 1], ["Same group, held", 1], ["Momentum", 1], [nifty, 1]], b.years.map(([y, ...v]) => h("tr", {}, h("td", { class: "n" }, String(y)), v.map(x => h("td", { class: "r" }, num(signed(x, 1), tone(x)))))))),
      h("p", { class: "note" }, `${scope} Held portfolios are rebalanced every three months and momentum every month, both with costs and dividends.${b.stretches > 1 ? ` This long test runs in ${b.stretches} parts, and all trades close at the end of each part.` : ""} "Chance it is skill" allows for the ${b.tries} versions of the rules tried while building this engine, because the best of many looks good by luck alone. Above 95% is good evidence.`),
      h("div", { class: "block" }, h("h2", {}, "Each strategy alone, with a fixed stop and target"), table([["Strategy"], ["Return a year", 1], ["Sharpe", 1], ["Worst fall", 1], ["Won", 1], ["Trades", 1], ["Profit factor", 1], ["Chance it is skill", 1]], b.lab.map(r => h("tr", { title: S.boot.strategies.find(x => x.key === r.key).idea }, h("td", {}, r.label), [[signed(r.cagr, 1), tone(r.cagr)], [fmt(r.sharpe)], [fmt(r.fall, 1) + "%"], [r.win_rate === null ? "–" : fmt(r.win_rate, 0) + "%"], [String(r.trades)], [fmt(r.profit_factor)], [r.confidence + "%"]].map(([v, c]) => h("td", { class: "r" }, num(v, c))))))),
      h("div", { class: "block" }, h("h2", {}, "Latest trades"), table([["Stock"], ["Bought"], ["Sold"], ["Days", 1], ["In", 1], ["Out", 1], ["Profit", 1], ["Why it sold"]], b.trades.slice(0, 60).map(t => h("tr", {}, h("td", {}, h("b", {}, t.symbol)), h("td", { class: "n" }, t.opened), h("td", { class: "n" }, t.closed), [String(t.days), fmt(t.entry), fmt(t.exit)].map(v => h("td", { class: "r" }, num(v))), h("td", { class: "r" }, num(signed(t.pct, 1), tone(t.pct))), h("td", { class: "dim" }, t.why)))))));
  }
  put($("main"), ...out.filter(Boolean));
}

/* ---------- scorecard ---------- */
const MOOD = { good: ["As promised", "BUY"], early: ["Too early to say", "WATCH"], careful: ["Be careful", "AVOID"], pause: ["Pause", "SELL"] };
async function drawScore() {
  const main = $("main"), ready = () => main.querySelector("[data-view=score]");
  if (!ready()) put(main, h("div", { class: "pad dim", "data-view": "score" }, "Loading the scorecard…"));
  const d = await attempt(() => ask("scorecard")); if (!d || S.view !== "score") return;
  const cell = (v, cls) => h("td", { class: "r" }, num(v, cls)), pct = (v, n = 0) => v === null ? "–" : fmt(v, n) + "%", [word, cls] = MOOD[d.state], a = d.all, day = d.view === "1D", names = { large: "Large cap", mid: "Mid cap", small: "Small cap", ...Object.fromEntries(d.more.map(g => [g.key, g.label])) }, blocks = [];
  blocks.push(h("div", { class: "note " + ({ pause: "bad", careful: "warn" }[d.state] || "") }, h("p", { class: "act " + cls }, word), h("p", {}, d.why + ".")));
  if (!a.made) blocks.push(h("div", { class: "block" }, h("h2", {}, "How it works"), h("p", {}, "Every time you analyse large, mid or small caps, Skymoney writes down the promises of its strongest Buys: the chance of the target, the chance of the stop loss and the average result." + (day ? " In Intraday mood, each promise is for one day: bought when the next 15-minute candle opens, sold by 3:15 pm." : "")), h("p", {}, "It then follows each one on real prices to its end, whether or not you bought it. Nothing can be changed or removed afterwards."), h("p", { class: "dim" }, "Analyse a section to write down the first promises.")));
  else {
    const row = (label, g) => h("tr", {}, h("td", {}, label), cell(fmt(g.made, 0)), cell(fmt(g.done, 0)), cell(signed(g.promised, 1)), cell(signed(g.real, 1), tone(g.real)), cell(signed(g.nifty, 1)), cell(`${pct(g.p_target)} / ${pct(g.hit)}`), cell(`${pct(g.p_stop)} / ${pct(g.stopped)}`), cell(g.running ? signed(g.so_far, 1) : "–", tone(g.so_far)), cell(g.running ? signed(g.nifty_far, 1) : "–"));
    blocks.push(h("div", { class: "block" }, h("h2", {}, "Promised against real"), table([["Section"], ["Made", 1], ["Finished", 1], ["Promised", 1], ["Real", 1], ["NIFTY 50", 1], ["Target hit", 1], ["Stop hit", 1], ["Running", 1], ["NIFTY 50", 1]], [...Object.entries(d.groups).filter(([, g]) => g.made).map(([k, g]) => row(names[k], g)), row("All", a)]),
        h("p", { class: "dim" }, `"Promised" and "Real" are the average result of a finished trade, after costs and before tax. "Target hit" and "Stop hit" show the promised share first, then the real one. "Running" is the average so far of trades that have not ended. NIFTY 50 is over the same ${day ? "hours" : "days"}.${day ? "" : ` Stops are often hit early, so early losses can look bad. The verdict above therefore counts only the ${a.judged} promises whose whole planned time is over, takes off what the market did better or worse than usual, and treats promises made around the same days as partly the same event.`}`)),
      h("div", { class: "block" }, h("h2", {}, "Below its best"), h("div", { class: "tiles" }, ...Object.entries(d.groups).filter(([, g]) => g.made).map(([k, g]) => tile(names[k], pct(g.fall, 1))), tile("Your TEST account", pct(d.account, 1))), h("p", { class: "dim" }, `The app says to be careful at ${d.careful}% and to pause at ${d.pause}%. ` + (day ? "These two limits are a cautious choice. No long test of same-day trading stands behind them." : `In 19 years of tests the engine was more than ${d.careful}% below its best on 6 to 9 days in 100, and more than ${d.pause}% below on 1 in 100.`))),
      d.curve.length > 2 && h("div", { class: "block" }, h("h2", {}, "₹1 lakh in each section, a tenth in each promise"), h("div", { class: "legend" }, [["Large cap", "--accent"], ["Mid cap", "--blue"], ["Small cap", "--up"]].map(([l, c]) => h("span", {}, h("i", { style: { background: `var(${c})` } }), l))), lineChart(d.curve, [["Large cap", "--accent"], ["Mid cap", "--blue"], ["Small cap", "--up"]], 180)),
      h("div", { class: "block" }, h("h2", {}, "Latest promises"), table([["Written down"], ["Stock"], ["Section"], ["Price", 1], ["Target", 1], ["Stop", 1], ["Days", 1], ["Promised", 1], ["Result", 1], ["How it ended"]], d.rows.map(x => h("tr", {}, h("td", { class: "n" }, when(x.at)), h("td", { title: x.name }, h("b", {}, x.symbol)), h("td", { class: "dim" }, names[x.segment]), cell(fmt(x.price)), cell(fmt(x.target)), cell(fmt(x.stop)), cell(`${x.passed} of ${x.days}`), cell(signed(x.ev, 1)), cell(signed(x.ended ? x.result : x.now, 1), tone(x.ended ? x.result : x.now)), h("td", { class: "dim" }, x.ended ? `${x.end}, ${x.ended}` : "Still running"))))));
  }
  if (d.more.length) blocks.push(h("div", { class: "block" }, h("h2", {}, "Followed apart"), h("p", { class: "dim" }, "New and bigger sections from the automation, and short sales. No long test stands behind them, so they do not count in the verdict above."), table([["Group"], ["Made", 1], ["Finished", 1], ["Promised", 1], ["Real", 1], ["NIFTY 50", 1], ["Target hit", 1], ["Stop hit", 1]], d.more.map(g => h("tr", {}, h("td", {}, g.label), cell(fmt(g.made, 0)), cell(fmt(g.done, 0)), cell(signed(g.promised, 1)), cell(signed(g.real, 1), tone(g.real)), cell(signed(g.nifty, 1)), cell(`${pct(g.p_target)} / ${pct(g.hit)}`), cell(`${pct(g.p_stop)} / ${pct(g.stopped)}`))))));
  const old = main.querySelector(".scroll")?.scrollTop || 0; put(main, h("div", { class: "head", "data-view": "score" }, h("h1", {}, "Scorecard"), h("span", { class: "dim" }, `${day ? "Intraday" : "Longterm"} mood. What the engine promised, and what really happened`)), ...[jobBar()].filter(Boolean), h("div", { class: "scroll pad" }, h("div", { class: "block" }, blocks))); main.querySelector(".scroll").scrollTop = old;
}

/* ---------- the server's sign-in ---------- */
const signOut = everywhere => attempt(() => window.door("/logout", { everywhere }));
function passwordDialog() {
  dialog(close => { const box = (label, name) => h("input", { type: "password", "aria-label": label, autocomplete: name, required: true }), old = box("Current password", "current-password"), one = box("New password", "new-password"), two = box("New password again", "new-password");
    return h("form", { onsubmit: e => { e.preventDefault(); attempt(async () => { if (one.value !== two.value) throw new Error("The two new passwords are not the same"); await window.door("/password", { old: old.value, new: one.value }); }, e.submitter); } },
      h("h1", {}, "Change the password"), h("p", { class: "dim" }, "Every other browser is signed out."), h("label", { class: "field" }, "Current password", old), h("label", { class: "field" }, "New password, at least 12 characters", one), h("label", { class: "field" }, "New password again", two),
      h("div", { class: "foot" }, h("button", { class: "btn", type: "button", onclick: close }, "Cancel"), h("button", { class: "btn main" }, "Change it"))); });
}
const doorBlock = line => h("div", { class: "block" }, h("h2", {}, "Sign-in"), line("This browser", "You stay signed in for 30 days, or until a week without a visit", h("button", { class: "btn", onclick: () => signOut(false) }, "Sign out")),
  line("Every browser", "Use this if you lost a phone or laptop", h("button", { class: "btn", onclick: () => signOut(true) }, "Sign out everywhere")), line("Password", "", h("button", { class: "btn", onclick: passwordDialog }, "Change password")));

/* ---------- settings ---------- */
function drawSettings() {
  const c = S.state.connections, v = S.settings, save = (k, val) => attempt(async () => { S.settings = await ask("save_settings", { [k]: val }); if (["penny_price", "new_listing_days"].includes(k)) S.lists = {}; toast("Saved", "good"); await poll(); }).then(drawSettings);
  const line = (title, note, ...kids) => h("div", { class: "line" }, h("div", {}, h("div", {}, title), note && h("p", {}, note)), h("div", { class: "row" }, kids));
  const number = (k, title, note) => line(title, note, h("input", { type: "number", step: "any", value: String(v[k]), "aria-label": title, class: "grow", onchange: e => save(k, Number(e.target.value)) }));
  const key = (name, title, note) => { const box = h("input", { type: "password", autocomplete: "off", spellcheck: "false", class: "grow", "aria-label": title, placeholder: "Paste here" }); return line(title, note, box, h("button", { class: "btn small", onclick: e => attempt(async () => { await ask("save_key", name, box.value); box.value = ""; S.settings = (await ask("boot")).settings; toast(name === "upstox_token" ? "Saved. Prices now come from " + (S.settings.feed === "upstox" ? "Upstox" : "your chosen source") : "Saved", "good"); await poll(); drawSettings(); }, e.target) }, "Save")); };
  const link = (kind, text) => h("button", { class: "link", onclick: () => attempt(() => openLink(kind)) }, text);
  const forget = name => attempt(() => ask("forget_key", name)).then(poll).then(async () => { S.settings = (await ask("boot")).settings; drawSettings(); });
  const ago = sec => sec < 90 ? `${Math.max(0, Math.round(sec))} seconds ago` : sec < 5400 ? `${Math.round(sec / 60)} minutes ago` : "at the last session";
  const zerodha = (plan, title, slot, type) => { const p = c.plans[plan], mine = c.login.plan === plan && c.login.state !== "idle"; return h("div", { class: "block" }, h("h2", {}, title), p.on ? line("Signed in", "Zerodha ends every session at 6 am, so you sign in once a day.", h("button", { class: "btn", onclick: () => forget(slot) }, "Remove keys")) :
    p.keys ? line("Sign in for today", mine ? c.login.message : "Opens Zerodha's own page in your browser.", h("button", { class: "btn main", onclick: e => attempt(() => ask("kite_login", plan), e.target).then(poll).then(drawSettings) }, "Sign in"), h("button", { class: "btn small", onclick: () => forget(slot) }, "Remove keys")) :
      [h("ol", {}, h("li", {}, "At ", link("kite_apps", "developers.kite.trade"), `, create an app of type ${type}.`), h("li", {}, "Set its redirect URL to ", h("code", {}, c.callback), " and leave the postback URL empty."), h("li", {}, "Add your static IP to your Kite developer profile. Zerodha refuses orders from any other address."), h("li", {}, "Paste the key and secret below. Never paste your Zerodha password or PIN here.")), key(slot + "_api_key", `${title}: API key`), key(slot + "_api_secret", `${title}: API secret`)]); };
  const who = v.ai_provider, local = who === "ollama", modelKey = local ? "ai_model" : `ai_model_${who}`, status = h("span", { class: "dim" }, "Checking…"), start = h("button", { class: "btn main", hidden: true }, "Start Ollama");
  const model = h("select", { class: "grow", "aria-label": "AI model", onchange: e => save(modelKey, e.target.value) }, h("option", {}, v[modelKey] || "Loading…")), fill = l => put(model, ...(l.includes(v[modelKey]) || !v[modelKey] ? l : [v[modelKey], ...l]).map(m => h("option", { selected: m === v[modelKey] }, m)));
  const tell = o => { S.ai = o; put(status, h("span", { class: "act " + (o.running ? "BUY" : "SELL") }, o.running ? "Running" : o.installed ? "Stopped" : "Not installed"), o.running && ` Version ${o.version}, ${o.models.length} model${o.models.length === 1 ? "" : "s"} on ${S.boot.web ? "the server" : "this computer"}.`, S.boot.web && o.installed && !o.running && " Start it on the server with: sudo systemctl start ollama", !o.installed && [" ", h("button", { class: "link", onclick: () => openLink("ollama") }, "Get Ollama, it is free")]); start.hidden = o.running || !o.installed || S.boot.web; fill(o.models); };
  start.onclick = () => { status.textContent = "Starting…"; attempt(() => ask("ollama", true), start).then(o => o ? (tell(o), toast("Ollama is running", "good")) : ask("ollama").then(tell)); };
  if (local) ask("ollama").then(tell).catch(e => status.textContent = e.message); else if (c.ai[who]) ask("cloud_models", who).then(fill).catch(e => toast(e.message, "bad"));
  const cloud = local ? null : S.boot.ai[who];
  const brain = h("div", { class: "block" }, h("h2", {}, "AI"), line("Use the AI", "It explains and gives a view. It never changes the verdict or places orders.", h("input", { type: "checkbox", checked: v.ai_enabled, "aria-label": "Use the AI", onchange: e => save("ai_enabled", e.target.checked) })),
    !S.boot.test_only && h("div", { class: "tabs wrap" }, [["ollama", "On this computer"], ...Object.entries(S.boot.ai).map(([k, x]) => [k, x.label])].map(([k, l]) => h("button", { "aria-pressed": String(who === k), onclick: () => who !== k && save("ai_provider", k) }, l))),
    local ? [line("Ollama", status, start, h("button", { class: "btn small", onclick: () => { status.textContent = "Checking…"; ask("ollama").then(tell); } }, "Check")), h("p", { class: "dim" }, S.boot.web ? "Runs the AI on the server's own graphics card. Free, and nothing is sent out. A larger model writes better explanations. It does not make the picks more accurate, because the AI never changes them." : "Runs the AI on your own graphics card. Free, and nothing is sent out."), line("Model", S.boot.web ? "Every model that Ollama has on the server" : "qwen3.5:4b fits your GPU", model)]
      : [h("p", { class: "note" }, `${cloud.label} runs on ${cloud.maker}'s computers. For each company you ask about, Skymoney sends its accounts, signals and headlines. Your holdings, balance and name are never sent. ${cloud.maker.split(",")[0]} charges your own account for each answer.`),
        c.ai[who] ? [line("Connected", "Your key is in this computer's password store.", h("button", { class: "btn", onclick: () => forget(who + "_api_key") }, "Remove key")), line("Model", "From the list your key can use", model)] : [key(who + "_api_key", `${cloud.label} API key`, "Kept in this computer's password store"), h("p", { class: "dim" }, "Create one at ", link(who + "_keys", `${cloud.maker.split(",")[0]}'s key page`), ". This is separate from a chat subscription.")]],
    number("ai_auto_top", "Ask about the best few after each Analyse", local ? "How many. 0 waits until you ask" : "How many. Each one costs a little. 0 waits until you ask"),
    line("Let the live bot ask too", `It asks about a new Buy or Sell, at most 10 times a day.${local ? "" : " Each one costs a little."}`, h("input", { type: "checkbox", checked: v.bot_ai, "aria-label": "Let the live bot ask the AI", onchange: e => save("bot_ai", e.target.checked) })));
  const old = $("main").querySelector(".scroll")?.scrollTop || 0;
  put($("main"), h("div", { class: "head" }, h("h1", {}, "Settings")), h("div", { class: "scroll pad" }, h("div", { class: "settings" },
    h("div", { class: "block" }, h("h2", {}, "Mood of the engine"), h("div", { class: "row" }, h("div", { class: "tabs moods" }, ["long", "intraday"].map(m => h("button", { "aria-pressed": String(v.mood === m), onclick: () => v.mood !== m && save("mood", m) }, MOOD_NAME[m])))),
      h("p", {}, v.mood === "intraday" ? `All 20 strategies read ${S.boot.ranges["1D"].candle} and vote on the next trading day only.` : "All 20 strategies read daily candles and vote for holds of months. This is the version tested on 19 years."),
      h("p", { class: "dim" }, "The whole engine follows it: Analyse, Top performers, the Automation, the Live bot, the Scorecard and the Backtest. Each mood keeps its own scorecard and its own signals. When you switch, suggested trades of the other mood that were not sent yet are taken back. Shares you already hold are left alone. Company accounts, fair value and news are the same in both, and Momentum is always a one-year rule."),
      v.mood === "intraday" && h("p", { class: "note warn" }, `Intraday votes are weaker evidence. ${S.boot.short_range_note} Costs of about 0.3% a trade come on top. The Automation suggests same-day trades for real money only when they are expected to pay after costs, which is rare. With TEST money it suggests them anyway, so that you can see how they do.`)),
    h("div", { class: "block" }, h("h2", {}, "Prices come from"), h("div", { class: "tabs" }, [["public", "Public, 15 min late"], ["upstox", "Upstox, free"], !S.boot.test_only && ["kite", "Kite Connect, ₹500"]].filter(Boolean).map(([k, l]) => h("button", { "aria-pressed": String(v.feed === k), onclick: () => save("feed", k) }, l))),
      S.state.feed_note ? h("p", { class: "note warn" }, `Upstox is standing in, still live. ${S.state.feed_note}`) : h("p", { class: "dim" }, v.feed === "kite" ? "If Zerodha prices stop, Upstox takes over and the top bar says so." : S.boot.test_only ? "Upstox gives live prices. Without it they are 15 minutes late." : "Upstox and Kite Connect are live. A Personal Zerodha app has no prices at all, live or delayed."),
      h("div", { class: "row" }, h("button", { class: "btn", onclick: e => attempt(async () => { const r = await ask("feed_check"); put($("checked"), h("b", {}, r.label), r.rows.length ? r.rows.map(x => h("div", {}, x.name, " ", num(fmt(x.price)), h("span", { class: "dim" }, ` traded at ${IST.format(x.at * 1000)}, ${ago(x.age)}`))) : h("div", {}, "No prices came back.")); }, e.target) }, "Check prices now"), h("div", { id: "checked", class: "grow" }))),
    !S.boot.test_only && h("div", { class: "block" }, h("h2", {}, "Real orders go through"), h("div", { class: "tabs" }, [["personal", "Zerodha Personal, free"], ["connect", "Zerodha Connect, ₹500"]].map(([k, l]) => h("button", { "aria-pressed": String(v.kite_plan === k), onclick: () => v.kite_plan !== k && save("kite_plan", k) }, l))), h("p", { class: "dim" }, "Both reach the same Zerodha account, funds and holdings. Switching turns POWER off, so you turn it on again yourself. You confirm every real order.")),
    h("div", { class: "block" }, h("h2", {}, "Upstox"), c.upstox ? line("Connected", c.upstox_days !== null ? `Token expires in ${c.upstox_days} days. It can read prices but cannot trade.` : "Read-only token saved", h("button", { class: "btn", onclick: () => forget("upstox_token") }, "Remove")) :
      [h("ol", {}, h("li", {}, "Open a free Upstox account if you do not have one. ", link("upstox_signup", "Upstox sign-up")), h("li", {}, "Go to ", link("upstox_token", "your Upstox developer page"), ", open the Analytics tab and choose Generate Token."), h("li", {}, "Paste the token below. It lasts a year and cannot place orders."), S.boot.web && h("li", {}, "If your laptop already uses a token, paste the same one here. Upstox allows one at a time, and a new one ends the old one.")), key("upstox_token", "Analytics token")]),
    !S.boot.test_only && zerodha("personal", "Zerodha Personal app", "kite", "Personal (free)"), !S.boot.test_only && zerodha("connect", "Zerodha Connect app", "kite_connect", "Connect (₹500 a month)"),
    !c.vault && h("p", { class: "note warn" }, S.boot.web ? "The encrypted key file is not working, so the token is forgotten when Skymoney restarts. Run the installer again." : "This computer has no secure key store, so keys are forgotten when you close the app."),
    !S.boot.test_only && h("div", { class: "block" }, h("h2", {}, "Changing plans"),
      h("div", {}, h("b", {}, "Moving everything to Zerodha")), h("ol", {}, h("li", {}, "Subscribe to Connect, then save its key and secret under Zerodha Connect app and sign in."), h("li", {}, "Set prices to Kite Connect and orders to Zerodha Connect.")),
      h("div", {}, h("b", {}, "Going back to free")), h("ol", {}, h("li", {}, "Set prices to Upstox and orders to Zerodha Personal."), h("li", {}, "Sign in under Zerodha Personal app, then stop the plan at Zerodha. Your keys stay saved for next time.")), h("p", { class: "faint" }, "If Zerodha upgraded your existing app instead of giving you a new one, save the same key under both.")),
    h("div", { class: "block" }, h("h2", {}, "Risk"), number("risk_per_trade_pct", "Risk per trade, %", "What you lose of your account if a stop loss is hit"), number("max_position_pct", "Largest position, %", "Most of your account in one stock"), number("max_open_positions", "Most positions at once"), number("min_buy_pct", "Buy votes needed, %", "Below this the verdict is Watch"), number("futures", "Simulated futures", "500 to 10,000. More gives steadier target and stop chances, not higher ones, and a slower Analyse. Backtest has its own number on its page"), number("slippage_bps", "Slippage, basis points", "How much worse than the quoted price you expect to trade")),
    h("div", { class: "block" }, h("h2", {}, "Trailing stop loss"), h("p", { class: "dim" }, "The stop loss follows the best price of a trade and never moves back, so a good profit is not given away completely. It works in TEST and in Backtest. Real orders at Zerodha keep the stop loss you set. You can switch it on or off for each trade."),
      line("Use it for same-day trades", "In a test it ended a few more trades in profit, and earned about the same", h("input", { type: "checkbox", checked: v.trail_day, "aria-label": "Trailing stop for same-day trades", onchange: e => save("trail_day", e.target.checked) })),
      line("Use it for longer trades", "In a test it won more often but usually earned a little less, because it also ends trades that would have gone on to the target", h("input", { type: "checkbox", checked: v.trail_long, "aria-label": "Trailing stop for longer trades", onchange: e => save("trail_long", e.target.checked) })),
      number("trail_start", "Begin to follow at this profit", "Counted in risks. One risk is the distance from your entry to the first stop loss. Bought at 100 with a stop of 98, a profit of 1 risk is a price of 102"), number("trail_gap", "Stay this far behind the best price", "Also in risks. With 0.5, the best price of 102 gives a stop of 101. A smaller number keeps more profit but sells sooner")),
    h("div", { class: "block" }, h("h2", {}, "Stop loss at the closing price"), h("p", { class: "dim" }, "Small caps often dip below their stop loss during the day and close above it again. With this rule only the closing price counts, and the share is sold the next trading day. A big fall to the emergency line still sells it at once. It works in TEST and in Backtest, for trades kept longer than a day. You can switch it on or off for each trade."),
      line("Use it for new small cap trades", "In a test over 19 years it earned about 0.5% more a trade. Penny stocks are left out", h("input", { type: "checkbox", checked: v.closing_small, "aria-label": "Closing-price stop for small caps", onchange: e => save("closing_small", e.target.checked) })),
      number("closing_line", "Emergency line", "Counted in risks below your entry. Bought at 100 with a stop of 90, a line of 2 is a price of 80")),
    h("div", { class: "block" }, h("h2", {}, "When the target is hit early"), h("p", { class: "dim" }, "If a trade reaches its target in the first half of its planned time, the stop loss moves up to the target and the trade is held on. From there the stop follows the best price. The portfolio marks such a trade in blue. It works in TEST and in Backtest. Real orders at Zerodha are sold at the target."),
      line("Hold on for more", "Switched off, every trade is sold at its target", h("input", { type: "checkbox", checked: v.ride, "aria-label": "Hold on after an early target", onchange: e => save("ride", e.target.checked) })),
      number("ride_room", "Room below the target", "Counted in risks, like above. 0 puts the stop exactly at the target: you never give the target back, but in a test most same-day trades were sold within 5 minutes. With 0.2 they stay longer, and you may end a little below the target")),
    !S.boot.test_only && h("div", { class: "block" }, h("h2", {}, "POWER limits"), number("power_max_order", "Largest real order, ₹"), number("power_max_daily_orders", "Real orders a day"), number("power_max_daily_loss", "Daily loss limit, ₹", "Buying stops for the day once you are down this much. Selling always works")),
    automationSettings(v, line, number, save),
    h("div", { class: "block" }, h("h2", {}, "Usual holding time"), h("p", { class: "dim" }, "What the engine suggests for strong and average companies, and where a backtest starts. Weak companies keep their short trades. You can still pick any period on each trade. A change shows after the next Analyse."),
      [["large", "Large cap", "6 months did best in tests"], ["mid", "Mid cap", "9 months looked better at first, but a later check found no real gain"], ["small", "Small cap", "3 months made a little more in tests, with much deeper falls"]].map(([k, title, note]) => line(title, note, h("select", { class: "grow", "aria-label": `Usual holding time, ${title}`, onchange: e => save(`hold_${k}`, e.target.value) }, S.boot.limits[`hold_${k}`][0].map(x => h("option", { value: x, selected: x === v[`hold_${k}`] }, x === "best" ? "Best for each share" : S.boot.periods[x].label)))))),
    h("div", { class: "block" }, h("h2", {}, "Sections"), number("penny_price", "Penny stock price, ₹", "Shares below this price"), number("new_listing_days", "New arrival age, days")),
    brain,
    h("div", { class: "block" }, h("h2", {}, "TEST account"), number("test_capital", "Starting money, ₹", "Applies after a reset"), line("Reset", "Clears all TEST positions and history", h("button", { class: "btn bad", onclick: () => dialog(close => { const box = h("input", { type: "text", "aria-label": "Type RESET" }); return h("form", { onsubmit: e => { e.preventDefault(); attempt(async () => { await ask("test_reset", box.value); toast("TEST account reset", "good"); close(); poll(); }); } }, h("h1", {}, "Reset the TEST account"), h("p", { class: "dim" }, "This deletes every TEST position and order. It cannot be undone. Real holdings are not touched."), h("label", { class: "field" }, "Type RESET to continue", box), h("div", { class: "foot" }, h("button", { class: "btn", type: "button", onclick: close }, "Keep it"), h("button", { class: "btn bad" }, "Reset"))); }) }, "Reset TEST account"))),
    S.boot.web && doorBlock(line),
    h("p", { class: "faint" }, `Skymoney ${S.boot.version}. Zerodha charges as of ${S.boot.rates}. Income tax on profits is counted only in a backtest, in its own rows.`))));
  $("main").querySelector(".scroll").scrollTop = old;
}

/* ---------- heartbeat ---------- */
let polling = null;
function poll() {
  return polling ||= (async () => {
    try {
      const was = S.state, s = await ask("state", S.seen); s.got = Date.now(); S.state = s;
      for (const n of s.notices) { S.seen = Math.max(S.seen, n.id); toast(n.text, n.tone); if (S.view === "portfolio") drawPortfolio(); }
      drawTop();
      if (was && s.auto.changed !== was.auto.changed) { if (s.auto.unseen > was.auto.unseen && !A.bell) ask("bell").then(b => b.rows[0] && toast(`${b.rows[0].title}. The bell has the details`, b.rows[0].tone === "bad" ? "bad" : "info")).catch(() => 0); if (A.bell) drawBell(); if (S.view === "automation") drawAutomation(); }
      if (was && was.feed_note !== s.feed_note) s.feed_note ? toast(`Prices now come from Upstox. ${s.feed_note}`, "bad") : s.feed === "kite" && toast("Prices come from Zerodha Kite again", "good");
      if (s.job.error && s.job.id !== S.job && !s.job.running) { S.job = s.job.id; S.want = ""; S.wantRange = null; toast(s.job.error, "bad"); if (S.detail) drawSide(); }
      if (s.job.stopped && s.job.id !== S.job && !s.job.running) { S.job = s.job.id; S.want = ""; S.wantRange = null; if (S.detail) drawSide(); toast("Stopped. What was already downloaded is kept, so the next try is faster."); }
      if (S.auto) loadTrade();
      if (was && was.market !== s.market && S.view === "portfolio") drawPortfolio();
      const moved = JSON.stringify(was?.job) !== JSON.stringify(s.job);
      const asked = S.wantRange; if (asked && s.ranged.symbol === asked.symbol && s.ranged.view === rangeOf(asked.period) && s.ranged.at !== S.rangedAt) { S.rangedAt = s.ranged.at; S.wantRange = null; if (S.sel === asked.symbol) select(asked.symbol, asked.board, rangeOf(asked.period), asked.style ?? asked.period); else toast(`${asked.symbol} is analysed for ${periodName(asked.period)}`, "good"); }
      if (s.scan_at !== S.scanAt) { S.scanAt = s.scan_at; S.results = await ask("results"); S.rows = S.results.rows; S.sort = ["", 0]; S.shown = 0; if (S.want && S.view === "movers") go(S.results.segment); if (S.view === S.results.segment) { S.only = ""; closeSide(); $("main").dataset.view = ""; draw(); if (S.want) select(S.want); } S.want = ""; }
      else if (s.checked_at !== S.checkedAt) { S.checkedAt = s.checked_at; if (was) { toast("Top performers analysed", "good"); if (S.view === "movers") { const d = await ask("movers"); fillMovers(d); const r = [d.today, d.before].filter(Boolean).flatMap(x => [...x.up, ...x.down]).find(x => x.symbol === S.sel); if (r?.seen_in === "board") select(S.sel, true); } } }
      else if (s.fetch_at !== S.fetchAt) { S.fetchAt = s.fetch_at; S.lists = {}; S.index = null; fetchDialog(await ask("fetch_result")); draw(); }
      else if (s.backtest_at !== S.btAt) { S.btAt = s.backtest_at; S.bt = await ask("backtest_result"); if (S.view === "backtest") draw(); }
      else if (s.review_at !== S.reviewAt) { S.reviewAt = s.review_at; if (was) { const d = await ask("review"); if (S.view === "portfolio") drawPortfolio(); if (d) reviewDialog({ ...d, rows: d.rows.map(r => ({ ...r, at: d.at })) }); } }
      else if (was && (was.momentum_at !== s.momentum_at && S.view === "momentum" || was.score?.at !== s.score?.at && S.view === "score")) draw();
      else if (moved && ["portfolio", "movers", "bot", "automation"].includes(S.view)) { const slot = $("job-slot"), press = $("movers-go"); if (press) press.disabled = s.job.running; if (slot) put(slot, jobBar()); if (was?.job.running !== s.job.running) S.view === "portfolio" ? drawPortfolio() : S.view === "automation" && drawAutomation(); }
      else if (moved && !["settings", "index"].includes(S.view)) { const bar = document.querySelector(".job"), now = jobBar(); if (bar && now) bar.replaceWith(now); else draw(); }
      if (was && was.lists_at !== s.lists_at) { S.lists = {}; if (S.boot.segments[S.view]) draw(); }
      if (S.view === "index" && !document.hidden && (!S.index || Date.now() - S.index.at > (s.realtime ? 5000 : 60000))) drawIndex();
      if (S.view === "settings" && JSON.stringify(was?.connections) !== JSON.stringify(s.connections)) drawSettings();
      if (S.detail && !S.detail.ai && S.sel) { const a = await ask("ai_ready", S.sel, S.detail.board, S.detail.asked); if (a && S.detail) { const old = [...$("side").children].find(x => x.querySelector("h2")?.textContent === "AI view"); S.detail.ai = a; old?.replaceWith(aiPanel(S.detail)); } }
    } catch (e) { if (!S.state) toast(e.message, "bad"); }
  })().finally(() => polling = null);
}
async function start() {
  S.boot = await ask("boot"); S.settings = S.boot.settings; gripReady(); drawNav(); drawSearch(); (function beat() { tick(); setTimeout(beat, 1000 - Date.now() % 1000); })(); put($("main"), h("div", { class: "empty" }, h("p", {}, "Connecting to market data…")));
  await poll(); draw(); setInterval(followCharts, 500); followPrices(); (function again() { setTimeout(async () => { await poll(); again(); }, S.state?.job.running ? 700 : 2500); })();
}
document.addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("search").querySelector("input")?.focus(); return; }
  if (e.key === "Escape" && !$("dialog").open && S.sel) { closeSide(); draw(); } });
if (window.pywebview?.api) start().catch(e => toast(e.message, "bad")); else window.addEventListener("pywebviewready", () => start().catch(e => toast(e.message, "bad")));
