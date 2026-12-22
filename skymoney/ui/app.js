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
const nf = d => new Intl.NumberFormat("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }), NF = [nf(0), nf(1), nf(2)];
const fmt = (v, d = 2) => v === null || v === undefined ? "–" : NF[d].format(v);
const rs = (v, d = 0) => v === null || v === undefined ? "–" : (v < 0 ? "−₹" : "₹") + fmt(Math.abs(v), d);
const signed = (v, d = 2, unit = "%") => v === null || v === undefined ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), d) + unit;
const short = v => Math.abs(v) >= 1e7 ? fmt(v / 1e7, 2) + " cr" : Math.abs(v) >= 1e5 ? fmt(v / 1e5, 1) + " L" : fmt(v, 0);
const tone = v => v > 0 ? "up" : v < 0 ? "down" : "";
const num = (v, cls = "") => h("span", { class: "n " + cls }, v);

const S = { boot: null, state: null, view: "large", settings: {}, sel: null, rows: [], results: null, sort: ["", 0], detail: null, style: "", bt: null, seen: 0,
  sectors: {}, scanAt: 0, btAt: 0, job: 0, form: {}, picks: {}, quoteTimer: 0 };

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
function dialog(build) { const d = $("dialog"); put(d, build(() => d.close())); if (!d.open) d.showModal(); }

/* ---------- top bar and navigation ---------- */
function drawTop() {
  const s = S.state; if (!s) return;
  document.body.classList.toggle("power", s.power);
  const cell = (label, ...kids) => h("div", { class: "cell" }, h("span", {}, label), ...kids);
  put($("top"), 
    h("div", { class: "brand" }, "Skymoney"),
    cell("NIFTY 50", s.nifty ? [num(fmt(s.nifty.price)), " ", num(signed(s.nifty.day), tone(s.nifty.day))] : num("–")),
    cell(s.market, num(s.time)),
    h("div", { class: "cell cut", title: s.feed_error || "" }, h("span", {}, "Prices"), s.feed_error ? h("span", { class: "down" }, s.feed_label + ": problem") : s.feed_label),
    h("div", { class: "grow" }),
    s.money ? [cell(s.power ? "Zerodha funds" : "TEST cash", num(rs(s.money.cash))), cell("Account", num(rs(s.money.total)), !!s.money.pnl && [" ", num(signed(s.money.pnl, 0, ""), tone(s.money.pnl))])]
      : h("span", { class: "down cut" }, s.money_error || ""),
    s.power && h("button", { class: "btn bad small", disabled: s.halted, title: "Cancel open orders and block new buys", onclick: e => attempt(async () => { const r = await ask("halt"); toast(`Halted. ${r.cancelled} open orders cancelled${r.failed ? `, ${r.failed} could not be cancelled: check Kite` : ""}`, r.failed ? "bad" : "good"); poll(); }, e.target) }, s.halted ? "Halted" : "Halt trading"),
    h("div", { class: "mode", role: "group", "aria-label": "Trading mode" },
      h("button", { "aria-pressed": String(!s.power), onclick: () => s.power && setMode(false) }, "TEST"),
      h("button", { "aria-pressed": String(s.power), onclick: () => s.power || powerDialog() }, "POWER")));
}
function drawNav() {
  const item = (key, label) => h("button", { "aria-current": S.view === key ? "page" : null, onclick: () => go(key) }, label);
  put($("nav"), ...Object.entries(S.boot.segments).map(([k, v]) => item(k, v)), h("hr"), item("portfolio", "Portfolio"), item("backtest", "Backtest"), item("settings", "Settings"));
}
function go(view) { S.view = view; closeSide(); drawNav(); draw(); }
function draw() { ({ portfolio: drawPortfolio, backtest: drawBacktest, settings: drawSettings }[S.view] || drawScan)(); }
async function setMode(on, phrase) { const r = await attempt(() => ask("power", on, phrase || "").then(() => true)); if (r) { closeSide(); S.rows = []; S.results = null; await poll(); toast(on ? "POWER mode is on. Orders you confirm use real money." : "Back in TEST mode"); draw(); } return r; }
function powerDialog() {
  if (!S.boot.power_allowed) return toast("Real trading only works in the desktop app");
  if (!S.state.connections.kite) { toast("Connect Zerodha first, in Settings"); return go("settings"); }
  dialog(close => { const box = h("input", { type: "text", autocomplete: "off", placeholder: "POWER", "aria-label": "Type POWER" });
    return h("form", { onsubmit: async e => { e.preventDefault(); if (await setMode(true, box.value)) close(); } }, h("h1", {}, "Switch to real money"),
      h("p", { class: "dim" }, `Orders you confirm will go to your Zerodha account. Your limits: ${rs(S.settings.power_max_order)} per order, ${S.settings.power_max_daily_orders} orders a day, and no more buying after losing ${rs(S.settings.power_max_daily_loss)} in a day.`),
      h("p", { class: "dim" }, "Skymoney never trades on its own. The app always reopens in TEST mode."), h("label", { class: "field" }, "Type POWER to continue", box),
      h("div", { class: "foot" }, h("button", { class: "btn", type: "button", onclick: close }, "Stay in TEST"), h("button", { class: "btn real" }, "Turn on POWER"))); });
}
function cdslDialog() { dialog(close => h("div", { class: "stack" }, h("h1", {}, "Approve the sale at CDSL"), h("p", { class: "dim" }, "Selling shares from your demat needs your approval on the depository's own page. Approve it there, then place the sale again."), h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Not now"), h("button", { class: "btn main", onclick: () => { attempt(() => ask("open_link", "cdsl")); close(); } }, "Open approval page")))); }

/* ---------- scan ---------- */
function controls(key, button, onrun, note) {
  const p = S.picks[key] ||= { count: 50, sector: "" }, out = num(p.count), range = h("input", { type: "range", min: "10", max: "200", step: "10", value: String(p.count), "aria-label": "How many to analyse", oninput: e => set(+e.target.value) });
  const set = v => { p.count = v; range.value = v; out.textContent = v; };
  const sector = h("select", { "aria-label": "Sector", onchange: e => p.sector = e.target.value }, h("option", { value: "" }, key === "mf" ? "All categories" : "All sectors"));
  const fill = list => { for (const s of list) sector.append(h("option", { value: s.name, selected: s.name === p.sector }, `${s.name} (${s.count})`)); };
  S.sectors[key] ? fill(S.sectors[key]) : ask("sectors", key).then(l => { S.sectors[key] = l; fill(l); }).catch(e => toast(e.message, "bad"));
  return [h("div", { class: "slider" }, h("span", { class: "dim" }, "Top"), range, out), h("div", { class: "stops" }, [50, 100, 200].map(v => h("button", { class: "btn small", onclick: () => set(v) }, String(v)))), sector,
    h("button", { class: "btn main", disabled: S.state?.job.running, onclick: e => attempt(() => onrun(p), e.target).then(poll) }, button), note];
}
function jobBar() { const j = S.state?.job; if (!j?.running) return null; return h("div", { class: "job" }, h("div", { class: "row" }, h("span", { class: "grow" }, j.text), j.total > 0 && num(`${j.done} of ${j.total}`, "dim")), h("div", { class: "bar" }, h("i", { style: { width: (j.total ? 100 * j.done / j.total : 4) + "%" } }))); }
function voteBar(r, wide) {
  const part = (v, cls) => v > 0 && h("i", { class: cls, style: { flex: String(v) } });
  return h("div", { class: "vote" + (wide ? " wide" : "") }, h("div", { class: "track" }, part(r.buy, "i-up"), part(r.hold, "i-flat"), part(r.sell, "i-down")),
    h("div", { class: "row n" }, h("span", { class: "up" }, `Buy ${r.buy}%`), r.hold !== null && h("span", { class: "dim" }, `Hold ${r.hold}%`), h("span", { class: "grow" }), h("span", { class: "down" }, `Sell ${r.sell}%`)));
}
const INTRO = {
  large: "The 100 largest listed companies.", mid: "The 150 companies after the largest 100.", small: "The next 250 companies by size.",
  penny: "Shares under your penny price, ranked by how much money trades in them. Many are cheap for good reason, and some are manipulated.",
  etf: "Exchange-traded funds, ranked by trading value. Also checks whether each trades above or below what it holds.",
  bond: "Government and sovereign gold bonds that trade on NSE, judged on yield against similar bonds.",
  mf: "Direct growth plans, ranked against their own category.", new: "Companies listed in the past year, including demergers. Short history means weaker signals.",
};
function drawScan() {
  const key = S.view, mine = S.results?.segment === key, income = key === "bond" || key === "mf";
  const top = h("div", { class: "head" }, h("h1", {}, S.boot.segments[key]), controls(key, "Analyse", p => ask("scan", key, p.count, p.sector)));
  if (!mine || !S.rows.length) return put($("main"), ...[top, jobBar(), h("div", { class: "empty" }, h("h1", {}, S.boot.segments[key]), h("p", {}, INTRO[key]), h("p", {}, "Choose how many to check and, if you like, one sector. Skymoney reads each company's accounts, runs 20 strategies on five years of prices, then suggests a target, stop loss and holding time."))].filter(Boolean));
  const cols = income ? [["Name", "name"], ["Verdict", "action"], ["Price", "price", 1], ["Score", "buy"], ["Why", "", 0, 1]]
    : [["Name", "name"], ["Verdict", "action"], ["Price", "price", 1], ["Day", "day", 1, 1], ["60 days", "", 0, 1], ["Business", "health_score"], ["Votes", "buy"], ["Past hit rate", "hit", 1, 1], ["Target", "gain", 1], ["Stop", "risk", 1], ["Hold", "days", 1, 1]];
  const val = (r, k) => k === "gain" ? r.plan?.gain_pct : k === "risk" ? r.plan?.risk_pct : k === "days" ? r.plan?.days : r[k];
  let rows = [...S.rows]; const [sk, dir] = S.sort;
  if (sk) rows.sort((a, b) => { const x = val(a, sk) ?? -1e9, y = val(b, sk) ?? -1e9; return (typeof x === "string" ? String(x).localeCompare(String(y)) : x - y) * dir; });
  const body = rows.map(r => h("tr", { class: "pick", tabindex: "0", "data-symbol": r.symbol, "aria-selected": String(S.sel === r.symbol), onclick: () => select(r.symbol), onkeydown: e => e.key === "Enter" && select(r.symbol) },
    h("td", { class: "name" }, h("div", {}, h("b", {}, income ? r.name : r.symbol), r.owned && h("span", { class: "dim" }, "  owned")), h("div", { class: "faint" }, income ? r.sector : r.name)),
    h("td", {}, h("span", { class: "act " + r.action.split(" ")[0] }, r.action[0] + r.action.slice(1).toLowerCase())), h("td", { class: "r" }, num(fmt(r.price))),
    income ? [h("td", {}, voteBar(r)), h("td", { class: "dim wide-only" }, h("div", { class: "cut", style: { maxWidth: "430px" } }, r.notes[0]))]
      : [h("td", { class: "r wide-only" }, num(signed(r.day), tone(r.day))), h("td", { class: "wide-only" }, spark(r.spark)), h("td", {}, r.health, r.health_score !== null && [" ", num(r.health_score, "faint")]), h("td", {}, voteBar(r)),
        h("td", { class: "r wide-only", title: `${r.base}% on average for this group` }, num(fmt(r.hit, 0) + "%")), h("td", { class: "r" }, r.plan ? [num(fmt(r.plan.target)), h("div", { class: "faint n" }, "+" + fmt(r.plan.gain_pct, 1) + "%")] : "–"),
        h("td", { class: "r" }, r.plan ? [num(fmt(r.plan.stop)), h("div", { class: "faint n" }, "−" + fmt(r.plan.risk_pct, 1) + "%")] : "–"), h("td", { class: "r wide-only" }, r.plan ? [num(r.plan.max_days === 1 ? "Today" : `~${r.plan.days} days`), h("div", { class: "faint" }, r.plan.label)] : "–")]));
  const count = a => S.rows.filter(r => r.action === a).length;
  put($("main"), ...[top, jobBar(), h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, cols.map(([label, k, right, wide]) => h("th", { class: (right ? "r " : "") + (wide ? "wide-only" : "") }, k ? h("button", { onclick: () => { S.sort = [k, sk === k ? -dir : k === "name" ? 1 : -1]; drawScan(); } }, label + (sk === k ? dir > 0 ? " ↑" : " ↓" : "")) : label)))), h("tbody", {}, body)),
    h("p", { class: "pad faint" }, income ? `${S.rows.length} checked. ${key === "mf" ? "Scores rest on past returns against similar funds, and past winners often fade. Do not put everything into one hot sector." : "Yields are estimates: check the exact maturity date before buying."}` : `${S.rows.length} checked: ${count("BUY")} buy, ${count("WATCH")} watch, ${count("AVOID")} avoid. Prices to ${S.results.day}. "Votes" is the share of strategies on each side. "Past hit rate" is how often similar votes made money over the next 10 trading days, after costs.`))].filter(Boolean));
}

/* ---------- detail ---------- */
function closeSide() { S.sel = null; S.detail = null; $("side").hidden = true; document.body.classList.remove("open"); clearInterval(S.quoteTimer); }
async function select(symbol) {
  S.sel = symbol; S.form = {}; document.querySelectorAll("tr.pick").forEach(t => t.setAttribute("aria-selected", String(t.dataset.symbol === symbol)));
  const d = await attempt(() => ask("detail", symbol)); if (!d || S.sel !== symbol) return;
  S.detail = d; S.style = d.row.plan?.style || Object.keys(d.plans || {})[0] || ""; drawSide(); $("side").scrollTop = 0;
  clearInterval(S.quoteTimer); S.quoteTimer = setInterval(() => S.state?.realtime && liveQuote(symbol), 3000); if (S.state?.realtime) liveQuote(symbol);
}
async function liveQuote(symbol) {
  const box = $("live"); if (!box || S.sel !== symbol) return;
  try { const q = await ask("quote", symbol); if (!q || S.sel !== symbol || !$("live")) return;
    put($("live"), num(fmt(q.price)), num(signed(100 * (q.price / q.prev_close - 1)), tone(q.price - q.prev_close)), ...(q.imbalance !== undefined ? [h("span", { class: "dim" }, `Order book leans ${q.imbalance > .1 ? "to buyers" : q.imbalance < -.1 ? "to sellers" : "neither way"}`), num(signed(100 * q.imbalance, 0)), h("span", { class: "faint" }, `spread ${fmt(q.spread_bps, 1)} bps`)] : []));
  } catch { /* the top bar already reports feed trouble */ }
}
const fact = (k, v, cls = "") => h("div", {}, h("dt", {}, k), h("dd", { class: "n " + cls }, v));
function drawSide() {
  const d = S.detail, r = d.row, p = d.plans?.[S.style], side = $("side"); side.hidden = false; document.body.classList.add("open");
  const out = [h("section", { class: "title" }, h("div", { class: "row" }, h("div", { class: "grow" }, h("h1", { class: "cut" }, r.kind === "equity" || r.kind === "etf" ? r.symbol : r.name), h("div", { class: "dim cut" }, `${r.kind === "equity" || r.kind === "etf" ? r.name + ", " : ""}${r.sector}`)),
    r.kind === "equity" && h("button", { class: "link", onclick: () => attempt(() => ask("open_link", "screener", r.symbol)) }, "Screener"), h("button", { class: "btn small", "aria-label": "Close details", onclick: () => { closeSide(); draw(); } }, "✕")), h("div", { class: "row", id: "live" }, num(fmt(r.price)), r.day !== null && num(signed(r.day), tone(r.day)))),
  h("section", {}, h("div", { class: "row" }, h("span", { class: "act " + r.action.split(" ")[0], style: { fontSize: "18px" } }, r.action[0] + r.action.slice(1).toLowerCase()), h("span", { class: "grow dim" }, r.action_why)), voteBar(r, true),
    d.edge && h("p", { class: "note" }, `Similar votes made money ${fmt(d.edge.hit, 0)}% of the time over the next 10 trading days, against ${fmt(d.edge.base, 0)}% for this group overall. Average result ${signed(d.edge.mean)} after costs.`),
    (r.notes || []).map(t => h("p", { class: "note" }, t)), r.warnings.map(t => h("p", { class: "note warn" }, t)))];
  if (r.advice) { const a = r.advice; out.push(h("section", {}, h("h2", {}, "Your position"), h("dl", { class: "facts" }, fact("Quantity", fmt(a.qty, 0)), fact("Average price", fmt(a.avg)), fact("Gain", signed(a.gain_pct), tone(a.gain_pct))), h("ul", {}, a.notes.map(t => h("li", {}, t))),
    a.sell_qty > 0 ? h("p", { class: "note warn" }, a.sell_qty >= a.qty ? `Suggested: sell all ${fmt(a.qty, 0)}.` : `Suggested: sell ${fmt(a.sell_qty, 0)} of ${fmt(a.qty, 0)}, keep the rest with a stop loss at ${fmt(a.trail_stop)}.`) : h("p", { class: "note" }, `Suggested: hold, with the stop loss raised to ${fmt(a.trail_stop)}.`))); }
  if (d.plans && Object.keys(d.plans).length) out.push(h("section", {}, h("div", { class: "row" }, h("h2", { class: "grow" }, "Trade plan"), h("span", { class: "faint" }, r.plan && S.style === r.plan.style ? "Suggested for this stock" : "Alternative")),
    h("div", { class: "tabs" }, Object.entries(d.plans).map(([k, x]) => h("button", { "aria-pressed": String(k === S.style), onclick: () => { S.style = k; S.form = {}; drawSide(); } }, x.label))), candleChart(d.candles, d.zones, p), h("p", { class: "legend" }, h("span", {}, "Dotted green: support"), h("span", {}, "Dotted red: resistance")),
    p && h("dl", { class: "facts" }, fact("Entry", fmt(p.entry)), fact("Target", `${fmt(p.target)}  +${fmt(p.gain_pct, 1)}%`, "up"), fact("Stop loss", `${fmt(p.stop)}  −${fmt(p.risk_pct, 1)}%`, "down"), fact("Reward to risk", fmt(p.rr, 1) + " to 1"), fact("Hits target first", fmt(100 * p.p_target, 0) + "%"), fact("Hits stop first", fmt(100 * p.p_stop, 0) + "%"),
      fact("Likely holding", p.max_days === 1 ? "Same day" : `${p.low_days} to ${p.high_days} days`), fact("Exit by", p.max_days === 1 ? "3:15 pm" : `${p.max_days} trading days`), fact("Average outcome", signed(p.ev_pct), tone(p.ev_pct))),
    p && h("p", { class: "faint" }, `Target set ${p.target_why === "volatility" ? "from the stock's usual range" : p.target_why}, stop ${p.stop_why === "volatility" ? "from the stock's usual range" : p.stop_why}. Odds come from 1,200 futures simulated from its last 300 days. The rest of the time neither is hit.${p.max_days === 1 && !S.state.realtime ? " Do not day trade on 15-minute delayed prices: connect Upstox first." : ""}`)));
  else if (d.candles?.length > 5) out.push(h("section", {}, h("h2", {}, "Price"), candleChart(d.candles, null, null)));
  out.push(orderForm(r, p));
  if (r.kind === "equity") out.push(aiPanel(d));
  if (d.health?.metrics?.length) out.push(h("section", {}, h("div", { class: "row" }, h("h2", { class: "grow" }, `Business: ${d.health.verdict}`), num(`${d.health.score} of 100`)), Object.entries(d.health.pillars).map(([k, v]) => h("div", { class: "strat" }, h("span", {}, k), h("div", { class: "bar", style: { height: "6px" } }, h("i", { style: { width: v + "%", background: "var(--ink-2)" } })), num(v, "r"))),
    h("dl", { class: "facts two" }, d.health.metrics.map(([k, v, u]) => h("div", {}, h("dt", {}, k), h("dd", { class: "n" }, v === null ? "–" : `${v}${u}`)))), h("p", { class: "faint" }, `Accounts to ${d.health.asof}, from Yahoo Finance. Pledged shares are not covered: check them on Screener.`)));
  if (d.votes) out.push(h("section", {}, h("h2", {}, "What each strategy says"), [...d.votes].sort((a, b) => (b.score ?? -9) - (a.score ?? -9)).map(v => h("div", { class: "strat", title: `${v.idea}. Weight ${v.weight}, track record t = ${v.record}` }, h("span", { class: v.weight < .2 ? "faint" : "" }, v.label), v.score === null ? h("span", { class: "faint" }, "Not enough history") : h("div", { class: "axis" }, h("i", { class: v.score >= 0 ? "i-up" : "i-down", style: { left: (v.score >= 0 ? 50 : 50 + 50 * v.score) + "%", width: 50 * Math.abs(v.score) + "%", opacity: v.weight < .2 ? ".35" : "1" } })), num(v.score === null ? "" : signed(v.score, 2, ""), "r"))), h("p", { class: "faint" }, "Left is sell, right is buy. Faded strategies have a poor record in this group and barely count.")));
  put(side, ...out);
}
function aiPanel(d) {
  const a = d.ai, r = d.row, box = h("section", {}, h("div", { class: "row" }, h("h2", { class: "grow" }, "AI view"), a && h("span", { class: "faint" }, a.model)));
  if (!a) { box.append(h("div", { class: "row" }, h("span", { class: "grow dim" }, S.settings.ai_enabled ? "Reads the accounts, signals and recent headlines on your own GPU." : "Switched off in Settings."), h("button", { class: "btn", disabled: !S.settings.ai_enabled, onclick: async e => { e.target.textContent = "Thinking…"; const out = await attempt(() => ask("ask_ai", r.symbol), e.target); if (S.sel !== r.symbol) return; if (out) { d.ai = out; drawSide(); } else e.target.textContent = "Ask the AI"; } }, "Ask the AI"))); return box; }
  box.append(h("p", {}, a.summary), a.for.length ? h("div", {}, h("span", { class: "up" }, "For"), h("ul", {}, a.for.map(t => h("li", {}, t)))) : "", a.against.length ? h("div", {}, h("span", { class: "down" }, "Against"), h("ul", {}, a.against.map(t => h("li", {}, t)))) : "",
    h("p", { class: "dim" }, a.tilt ? `It would move the buy vote from ${r.buy}% to ${a.buy}%.` : "It would leave the buy vote unchanged.", a.stop && a.target ? ` Its pick from the computed levels: target ${fmt(a.target)}, stop ${fmt(a.stop)}.` : ""),
    a.headlines.length ? h("details", {}, h("summary", { class: "dim" }, `${a.headlines.length} headlines it read`), h("ul", {}, a.headlines.map(n => h("li", {}, `${n.date}  ${n.title} (${n.source})`)))) : "", h("p", { class: "faint" }, "A small local model. It can be wrong or make things up, so it never changes the verdict or places orders."));
  return box;
}
function orderForm(r, p) {
  const power = S.state.power, f = S.form, own = r.advice, mf = r.kind === "mf", plain = mf || r.kind === "bond"; f.side ||= own && ["SELL", "PART SELL"].includes(r.action) ? "SELL" : "BUY"; f.type ||= power ? "LIMIT" : "MARKET";
  const def = { limit: r.price, stop: p?.stop ?? "", target: p?.target ?? "", qty: f.side === "SELL" ? own?.sell_qty || own?.qty || "" : "" }; const v = k => f[k] ?? def[k], buy = f.side === "BUY";
  const input = (k, off) => h("input", { type: "number", step: "any", min: "0", value: String(v(k) ?? ""), disabled: off, oninput: e => f[k] = e.target.value }), qty = input("qty"), hint = h("p", { class: "faint" });
  const suggest = async () => { if (!buy) return; try { const s = await ask("size", r.symbol, f.type === "LIMIT" ? v("limit") : r.price, plain ? null : v("stop") || null); if (f.qty === undefined) qty.value = s.qty; hint.textContent = s.at_risk ? `${fmt(s.qty, 0)} shares risks ${rs(s.at_risk)}. Set by your ${s.limit}.` : `Suggested size from your ${s.limit}.`; } catch (e) { hint.textContent = e.message; } }; suggest();
  const send = e => attempt(async () => {
    const n = Number(qty.value); if (!(n > 0)) throw new Error("Enter a quantity");
    const args = [r.symbol, f.side, n, f.type, f.type === "LIMIT" ? v("limit") : null, buy && S.style === "intraday" && !plain ? "MIS" : own && !buy ? own.product || "CNC" : "CNC", buy && !plain ? v("stop") || null : null, buy && !plain ? v("target") || null : null];
    if (power) return liveDialog(await ask("prepare_order", ...args));
    await ask("test_order", ...args); toast(`TEST order placed. It fills on the next fresh ${plain ? "daily price" : "price"}${S.state.market === "Session hours" ? "" : ", once the market opens"}.`, "good"); f.qty = undefined; poll();
  }, e.target);
  const change = () => { const form = orderForm(r, p); box.replaceWith(form); };
  const box = h("section", {}, h("div", { class: "row" }, h("h2", { class: "grow" }, power ? "Real order" : "TEST order"), h("div", { class: "tabs", style: { width: "150px" } }, ["BUY", "SELL"].map(x => h("button", { "aria-pressed": String(f.side === x), onclick: () => { f.side = x; f.qty = undefined; change(); } }, x === "BUY" ? "Buy" : "Sell")))),
    power && mf ? h("div", { class: "row" }, h("span", { class: "grow dim" }, "Zerodha's API cannot buy mutual funds."), h("button", { class: "btn", onclick: () => ask("open_link", "coin") }, "Open Coin")) :
      [h("div", { class: "form" }, h("label", {}, mf ? "Units" : "Quantity", qty), h("label", {}, "Order type", h("select", { onchange: e => { f.type = e.target.value; change(); } }, h("option", { value: "MARKET", selected: f.type === "MARKET" }, "Market"), h("option", { value: "LIMIT", selected: f.type === "LIMIT" }, "Limit"))), h("label", {}, "Limit price", input("limit", f.type !== "LIMIT")), buy && !plain && [h("label", {}, "Stop loss", input("stop")), h("label", {}, "Target", input("target"))]), hint,
        h("button", { class: "btn " + (power ? "real" : "main"), onclick: send }, power ? "Review real order" : `Place TEST ${buy ? "buy" : "sale"}`)]);
  return box;
}
function liveDialog(t) {
  dialog(close => { const left = h("span", { class: "faint grow" }), go = h("button", { class: "btn real" }, `${t.side === "BUY" ? "Buy" : "Sell"} with real money`); let n = t.seconds;
    const timer = setInterval(() => { left.textContent = `Expires in ${--n}s`; if (n <= 0 || !$("dialog").open) { clearInterval(timer); if (n <= 0) { go.disabled = true; left.textContent = "Expired. Review again."; } } }, 1000);
    go.onclick = () => attempt(async () => { clearInterval(timer); try { const r = await ask("confirm_order", t.ticket); toast(`Order ${r.order_id} sent to Zerodha${r.amo ? " for the next session" : ""}`, "good"); } finally { close(); } poll(); }, go);
    return h("div", { class: "stack" }, h("h1", {}, `${t.side === "BUY" ? "Buy" : "Sell"} ${fmt(t.qty, 0)} ${t.symbol}`), h("div", { class: "dim" }, t.name), h("dl", { class: "facts" }, fact("Order", t.type === "LIMIT" ? "Limit " + fmt(t.price) : "Market"), fact("Last price", fmt(t.ref)), fact("Value", rs(t.value)), fact("Charges", rs(t.fees, 2)), t.stop && fact("Stop loss", fmt(t.stop), "down"), t.target && fact("Target", fmt(t.target), "up"), t.at_risk && fact("Loss if stopped", rs(t.at_risk), "down"), fact("Product", t.product === "MIS" ? "Intraday" : "Delivery"), t.amo && fact("Timing", "Next session")),
      t.exit_note && h("p", { class: "note" }, t.exit_note), h("div", { class: "foot" }, left, h("button", { class: "btn", onclick: close }, "Cancel"), go)); });
}

/* ---------- portfolio ---------- */
const table = (heads, rows) => h("table", {}, h("thead", {}, h("tr", {}, heads.map(([t, r]) => h("th", { class: r ? "r" : "" }, t)))), h("tbody", {}, rows));
const tile = (label, value, cls = "") => h("div", {}, h("span", {}, label), h("div", { class: "big " + cls }, value));
async function drawPortfolio() {
  const main = $("main"); if (!main.querySelector("[data-view=portfolio]")) put(main, h("div", { class: "pad dim", "data-view": "portfolio" }, "Loading your account…"));
  const d = await attempt(() => ask("portfolio")); if (!d || S.view !== "portfolio") return;
  const cell = (v, cls) => h("td", { class: "r" }, num(v, cls)), blocks = [];
  if (d.power) {
    const held = [...d.holdings, ...d.positions];
    blocks.push(h("div", { class: "tiles" }, tile("Account", rs(d.total)), tile("Available", rs(d.funds.available)), tile("Holdings", String(held.length))),
      h("div", { class: "block" }, h("h2", {}, "Holdings and positions"), held.length ? table([["Stock"], ["Quantity", 1], ["Average", 1], ["Price", 1], ["Profit", 1], ["Type"]], held.map(x => h("tr", {}, h("td", {}, h("b", {}, x.symbol)), cell(fmt(x.qty, 0)), cell(fmt(x.avg)), cell(fmt(x.price)), cell(rs(x.pnl), tone(x.pnl)), h("td", {}, x.product === "MIS" ? "Intraday" : "Delivery")))) : h("p", { class: "dim" }, "Nothing held.")),
      h("div", { class: "block" }, h("h2", {}, "Automatic exits (GTT)"), d.gtts.length ? table([["Stock"], ["Quantity", 1], ["Triggers", 1], ["Status"]], d.gtts.map(g => h("tr", {}, h("td", {}, g.symbol), cell(fmt(g.qty, 0)), cell(g.triggers.map(x => fmt(x)).join(" or ")), h("td", {}, g.status)))) : h("p", { class: "dim" }, "None set.")),
      h("div", { class: "block" }, h("h2", {}, "Today's orders"), d.orders.length ? table([["Stock"], ["Side"], ["Filled", 1], ["Price", 1], ["Status"], [""]], d.orders.reverse().map(o => h("tr", {}, h("td", {}, o.tradingsymbol), h("td", {}, o.transaction_type), cell(`${o.filled_quantity} of ${o.quantity}`), cell(fmt(o.average_price || o.price)), h("td", { title: o.status_message || "" }, o.status), h("td", { class: "r" }, ["OPEN", "TRIGGER PENDING", "AMO REQ RECEIVED"].includes(o.status) && h("button", { class: "btn small", onclick: e => attempt(() => ask("cancel_live", o.variety, String(o.order_id)), e.target).then(drawPortfolio) }, "Cancel"))))) : h("p", { class: "dim" }, "None today.")));
  } else {
    const wait = d.orders.filter(o => o.status === "PENDING"), done = d.orders.filter(o => o.status !== "PENDING");
    blocks.push(h("div", { class: "tiles" }, tile("Account", rs(d.total)), tile("Profit", `${signed(d.pnl, 0, "")}  ${signed(100 * d.pnl / d.start)}`, tone(d.pnl)), tile("Cash", rs(d.cash)), tile("Closed trades", String(d.closed)), tile("Won", d.closed ? fmt(100 * d.wins / d.closed, 0) + "%" : "–")),
      d.curve.length > 2 && h("div", { class: "block" }, h("h2", {}, "Account value"), lineChart(d.curve.map(x => [x.day, x.value]), [["Account", "--accent"]], 180)),
      h("div", { class: "block" }, h("h2", {}, "Open positions"), d.positions.length ? table([["Stock"], ["Quantity", 1], ["Average", 1], ["Price", 1], ["Profit", 1], ["Stop", 1], ["Target", 1], [""]], d.positions.map(x => h("tr", {}, h("td", { class: "name" }, h("div", {}, h("b", {}, x.kind === "mf" ? x.name : x.symbol))), cell(fmt(x.qty, x.kind === "mf" ? 2 : 0)), cell(fmt(x.avg)), cell(fmt(x.price)), cell(`${rs(x.pnl)}  ${signed(x.pnl_pct, 1)}`, tone(x.pnl)), cell(fmt(x.stop)), cell(fmt(x.target)), h("td", { class: "r" }, h("button", { class: "btn small", onclick: () => exitDialog(x) }, "Manage"))))) : h("p", { class: "dim" }, "Nothing held yet. Analyse a section and place a TEST order.")),
      wait.length > 0 && h("div", { class: "block" }, h("h2", {}, "Waiting orders"), table([["Stock"], ["Side"], ["Quantity", 1], ["Price", 1], ["Note"], [""]], wait.map(o => h("tr", {}, h("td", {}, h("b", {}, o.symbol)), h("td", {}, o.side), cell(fmt(o.qty, 0)), cell(o.price ? fmt(o.price) : "Market"), h("td", { class: "dim" }, o.note), h("td", { class: "r" }, h("button", { class: "btn small", onclick: e => attempt(() => ask("test_cancel", o.id), e.target).then(drawPortfolio) }, "Cancel")))))),
      done.length > 0 && h("div", { class: "block" }, h("h2", {}, "History"), table([["Date"], ["Stock"], ["Side"], ["Quantity", 1], ["Price", 1], ["Charges", 1], ["Profit", 1], ["Note"]], done.map(o => h("tr", {}, h("td", { class: "n" }, new Date(o.done * 1000).toLocaleDateString("en-IN")), h("td", {}, o.symbol), h("td", {}, o.side), cell(fmt(o.qty, 0)), cell(fmt(o.fill)), cell(rs(o.fees, 2)), cell(o.pnl === null ? "–" : rs(o.pnl), tone(o.pnl)), h("td", { class: "dim" }, o.status === "FILLED" ? o.note : `${o.status.toLowerCase()}: ${o.note}`))))));
  }
  const old = main.querySelector(".scroll")?.scrollTop || 0; put(main, h("div", { class: "head", "data-view": "portfolio" }, h("h1", { class: "grow" }, d.power ? "Zerodha portfolio" : "TEST portfolio"), h("button", { class: "btn", onclick: drawPortfolio }, "Refresh")), h("div", { class: "scroll pad" }, h("div", { class: "block" }, blocks))); main.querySelector(".scroll").scrollTop = old;
}
function exitDialog(x) {
  dialog(close => { const n = v => h("input", { type: "number", step: "any", min: "0", value: v === null ? "" : String(v) }), stop = n(x.stop), target = n(x.target), qty = n(x.qty), can = x.kind === "equity" || x.kind === "etf";
    const sell = q => e => attempt(async () => { await ask("test_order", x.symbol, "SELL", q ?? Number(qty.value), "MARKET", null, "CNC", null, null); toast("TEST sale placed. It fills on the next fresh price.", "good"); close(); drawPortfolio(); }, e.target);
    return h("div", { class: "stack" }, h("h1", {}, x.symbol), can && [h("div", { class: "form" }, h("label", {}, "Stop loss", stop), h("label", {}, "Target", target), h("label", {}, " ", h("button", { class: "btn", onclick: e => attempt(async () => { await ask("test_exits", x.symbol, stop.value, target.value); toast("Exits updated", "good"); close(); drawPortfolio(); }, e.target) }, "Save exits")))], h("div", { class: "form" }, h("label", {}, "Sell quantity", qty), h("label", {}, " ", h("button", { class: "btn", onclick: sell() }, "Sell part")), h("label", {}, " ", h("button", { class: "btn main", onclick: sell(x.qty) }, "Sell all"))), h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Close"))); });
}

/* ---------- backtest ---------- */
function drawBacktest() {
  const p = S.picks.bt ||= { seg: "large", o: { enter: 70, max_positions: 10, stop_atr: 2.5, target_r: 2, max_days: 30, risk_pct: 1 } }, b = S.bt;
  const seg = h("select", { "aria-label": "Section", onchange: e => { p.seg = e.target.value; drawBacktest(); } }, ["large", "mid", "small", "penny", "etf"].map(k => h("option", { value: k, selected: k === p.seg }, S.boot.segments[k])));
  const opt = (k, label, step) => h("label", { class: "field" }, label, h("input", { type: "number", step: String(step), value: String(p.o[k]), style: { width: "104px" }, oninput: e => p.o[k] = Number(e.target.value) }));
  const top = h("div", { class: "head" }, h("h1", {}, "Backtest"), seg, controls(p.seg, "Run test", x => ask("backtest", p.seg, x.count, x.sector, { ...p.o, enter: p.o.enter / 100 })));
  const rules = h("div", { class: "head" }, opt("enter", "Buy votes from, %", 1), opt("max_positions", "Positions at once", 1), opt("risk_pct", "Risk per trade, %", .1), opt("stop_atr", "Stop, in ATRs", .1), opt("target_r", "Target, times risk", .1), opt("max_days", "Longest hold, days", 1));
  const out = [top, rules, jobBar()];
  if (!b) out.push(h("div", { class: "empty" }, h("h1", {}, "Test before you trust"), h("p", {}, "Replays about four years, one day at a time, buying at the next morning's price with every tax and fee included. The combined engine runs first, then all 20 strategies alone, so you can see which ones earned their place.")));
  else {
    const s = b.stats, k = b.basket_stats, n = b.index_stats, beat = s.cagr - k.cagr;
    out.push(h("div", { class: "scroll pad" }, h("div", { class: "block" }, h("h2", {}, `${b.count} ${b.sector || S.boot.segments[b.segment].toLowerCase()} names over ${s.years} years`),
      h("p", { class: "note " + (beat < 0 ? "warn" : "") }, beat < 0 ? `The engine made ${fmt(s.cagr, 1)}% a year. Buying all these stocks equally and holding made ${fmt(k.cagr, 1)}%, so trading did worse than simply holding.` : `The engine made ${fmt(s.cagr, 1)}% a year, ${fmt(beat, 1)} points more than buying all these stocks equally and holding.`),
      table([[""], ["Return a year", 1], ["Total", 1], ["Sharpe", 1], ["Worst fall", 1]], [["Skymoney engine", s], ["NIFTY 50", n], ["Same stocks, held equally", k]].map(([l, x]) => h("tr", {}, h("td", {}, l), [signed(x.cagr, 1), signed(x.total, 0), fmt(x.sharpe), fmt(x.fall, 1) + "%"].map(v => h("td", { class: "r" }, num(v)))))),
      h("div", { class: "tiles" }, tile("Trades", String(s.trades)), tile("Won", s.win_rate === null ? "–" : fmt(s.win_rate, 0) + "%"), tile("Profit factor", fmt(s.profit_factor)), tile("Average hold", s.avg_days ? fmt(s.avg_days, 0) + " days" : "–"), tile("Chance it is skill", s.confidence + "%"))),
      h("div", { class: "block" }, h("div", { class: "legend" }, [["Skymoney engine", "--accent"], ["NIFTY 50", "--blue"], ["Same stocks, held", "--ink-3"]].map(([l, c]) => h("span", {}, h("i", { style: { background: `var(${c})` } }), l))), lineChart(b.curve, [["Skymoney engine", "--accent"], ["NIFTY 50", "--blue"], ["Same stocks, held", "--ink-3"]])),
      h("p", { class: "note" }, `These are today's members of the group. Some are here because they did well, and failures have been removed, so every result except NIFTY's looks better than it would have been. "Chance it is skill" already allows for having tried ${S.boot.strategies.length} strategies. Above 95% is good evidence.`),
      h("div", { class: "block" }, h("h2", {}, "Each strategy alone"), table([["Strategy"], ["Return a year", 1], ["Sharpe", 1], ["Worst fall", 1], ["Won", 1], ["Trades", 1], ["Profit factor", 1], ["Chance it is skill", 1]], b.lab.map(r => h("tr", { title: S.boot.strategies.find(x => x.key === r.key).idea }, h("td", {}, r.label), [[signed(r.cagr, 1), tone(r.cagr)], [fmt(r.sharpe)], [fmt(r.fall, 1) + "%"], [r.win_rate === null ? "–" : fmt(r.win_rate, 0) + "%"], [String(r.trades)], [fmt(r.profit_factor)], [r.confidence + "%"]].map(([v, c]) => h("td", { class: "r" }, num(v, c))))))),
      h("div", { class: "block" }, h("h2", {}, "Latest trades"), table([["Stock"], ["Bought"], ["Sold"], ["Days", 1], ["In", 1], ["Out", 1], ["Profit", 1], ["Why it sold"]], b.trades.slice(0, 60).map(t => h("tr", {}, h("td", {}, h("b", {}, t.symbol)), h("td", { class: "n" }, t.opened), h("td", { class: "n" }, t.closed), [String(t.days), fmt(t.entry), fmt(t.exit)].map(v => h("td", { class: "r" }, num(v))), h("td", { class: "r" }, num(signed(t.pct, 1), tone(t.pct))), h("td", { class: "dim" }, t.why)))))));
  }
  put($("main"), ...out.filter(Boolean));
}

/* ---------- settings ---------- */
function drawSettings() {
  const c = S.state.connections, v = S.settings, save = (k, val) => attempt(async () => { S.settings = await ask("save_settings", { [k]: val }); toast("Saved", "good"); await poll(); }).then(drawSettings);
  const line = (title, note, ...kids) => h("div", { class: "line" }, h("div", {}, h("div", {}, title), note && h("p", {}, note)), h("div", { class: "row" }, kids));
  const number = (k, title, note) => line(title, note, h("input", { type: "number", step: "any", value: String(v[k]), "aria-label": title, class: "grow", onchange: e => save(k, Number(e.target.value)) }));
  const key = (name, title, note) => { const box = h("input", { type: "password", autocomplete: "off", spellcheck: "false", class: "grow", "aria-label": title, placeholder: "Paste here" }); return line(title, note, box, h("button", { class: "btn small", onclick: e => attempt(async () => { await ask("save_key", name, box.value); box.value = ""; toast("Saved", "good"); await poll(); drawSettings(); }, e.target) }, "Save")); };
  const model = h("select", { class: "grow", "aria-label": "AI model", onchange: e => save("ai_model", e.target.value) }, h("option", {}, v.ai_model));
  ask("models").then(l => put(model, ...(l.includes(v.ai_model) ? l : [v.ai_model, ...l]).map(m => h("option", { selected: m === v.ai_model }, m)))).catch(() => { });
  const link = (kind, text) => h("button", { class: "link", onclick: () => attempt(() => ask("open_link", kind)) }, text);
  const old = $("main").querySelector(".scroll")?.scrollTop || 0;
  put($("main"), h("div", { class: "head" }, h("h1", {}, "Settings")), h("div", { class: "scroll pad" }, h("div", { class: "settings" },
    h("div", { class: "block" }, h("h2", {}, "Live prices"), h("div", { class: "tabs" }, [["public", "Public, 15 min late"], ["upstox", "Upstox"], ["kite", "Zerodha Kite"]].map(([k, l]) => h("button", { "aria-pressed": String(v.feed === k), onclick: () => save("feed", k) }, l))), h("p", { class: "dim" }, "Switch any time. Upstox prices are free. Kite prices need the paid Connect plan (₹500 a month).")),
    h("div", { class: "block" }, h("h2", {}, "Upstox"), c.upstox ? line("Connected", c.upstox_days !== null ? `Token expires in ${c.upstox_days} days. It can read prices but cannot trade.` : "Read-only token saved", h("button", { class: "btn", onclick: () => attempt(() => ask("forget_key", "upstox_token")).then(poll).then(async () => { S.settings = (await ask("boot")).settings; drawSettings(); }) }, "Remove")) :
      [h("ol", {}, h("li", {}, "Open a free Upstox account if you do not have one. ", link("upstox_signup", "Upstox sign-up")), h("li", {}, "Go to ", link("upstox_token", "your Upstox developer page"), ", open the Analytics tab and choose Generate Token."), h("li", {}, "Paste the token below. It lasts a year and cannot place orders.")), key("upstox_token", "Analytics token")]),
    h("div", { class: "block" }, h("h2", {}, "Zerodha"), c.kite ? line("Signed in", "Zerodha ends every session at 6 am, so you sign in once a day.", h("button", { class: "btn", onclick: () => attempt(() => ask("forget_key", "kite")).then(poll).then(drawSettings) }, "Disconnect")) : c.kite_keys ? line("Sign in for today", c.login.state === "idle" ? "Opens Zerodha's own page in your browser." : c.login.message, h("button", { class: "btn main", onclick: e => attempt(() => ask("kite_login"), e.target).then(poll).then(drawSettings) }, "Sign in"), h("button", { class: "btn small", onclick: () => attempt(() => ask("forget_key", "kite")).then(poll).then(drawSettings) }, "Remove keys")) :
      [h("ol", {}, h("li", {}, "At ", link("kite_apps", "developers.kite.trade"), ", create an app of type Personal (free)."), h("li", {}, "Set its redirect URL to ", h("code", {}, c.callback)), h("li", {}, "Add your static IP to your Kite developer profile. Zerodha refuses orders from any other address."), h("li", {}, "Paste the key and secret below. Never paste your Zerodha password or PIN here.")), key("kite_api_key", "API key"), key("kite_api_secret", "API secret")], !c.vault && h("p", { class: "note warn" }, "This computer has no secure key store, so keys are forgotten when you close the app.")),
    h("div", { class: "block" }, h("h2", {}, "Risk"), number("risk_per_trade_pct", "Risk per trade, %", "What you lose of your account if a stop loss is hit"), number("max_position_pct", "Largest position, %", "Most of your account in one stock"), number("max_open_positions", "Most positions at once"), number("min_buy_pct", "Buy votes needed, %", "Below this the verdict is Watch"), number("slippage_bps", "Slippage, basis points", "How much worse than the quoted price you expect to trade")),
    h("div", { class: "block" }, h("h2", {}, "POWER limits"), number("power_max_order", "Largest real order, ₹"), number("power_max_daily_orders", "Real orders a day"), number("power_max_daily_loss", "Daily loss limit, ₹", "Buying stops for the day once you are down this much. Selling always works")),
    h("div", { class: "block" }, h("h2", {}, "Sections"), number("penny_price", "Penny stock price, ₹", "Shares below this price"), number("new_listing_days", "New arrival age, days")),
    h("div", { class: "block" }, h("h2", {}, "AI"), line("Use the local AI", "Runs through Ollama on this computer. Nothing is sent out.", h("input", { type: "checkbox", checked: v.ai_enabled, "aria-label": "Use the local AI", onchange: e => save("ai_enabled", e.target.checked) })), line("Model", "qwen3.5:4b fits your GPU", model), number("ai_auto_top", "Analyse the best few after a scan", "How many. 0 waits until you ask")),
    h("div", { class: "block" }, h("h2", {}, "TEST account"), number("test_capital", "Starting money, ₹", "Applies after a reset"), line("Reset", "Clears all TEST positions and history", h("button", { class: "btn bad", onclick: () => dialog(close => { const box = h("input", { type: "text", "aria-label": "Type RESET" }); return h("form", { onsubmit: e => { e.preventDefault(); attempt(async () => { await ask("test_reset", box.value); toast("TEST account reset", "good"); close(); poll(); }); } }, h("h1", {}, "Reset the TEST account"), h("p", { class: "dim" }, "This deletes every TEST position and order. It cannot be undone. Real holdings are not touched."), h("label", { class: "field" }, "Type RESET to continue", box), h("div", { class: "foot" }, h("button", { class: "btn", type: "button", onclick: close }, "Keep it"), h("button", { class: "btn bad" }, "Reset"))); }) }, "Reset TEST account"))),
    h("p", { class: "faint" }, `Skymoney ${S.boot.version}. Zerodha charges as of ${S.boot.rates}. Income tax on profits is not included anywhere.`))));
  $("main").querySelector(".scroll").scrollTop = old;
}

/* ---------- heartbeat ---------- */
let polling = null;
function poll() {
  return polling ||= (async () => {
    try {
      const was = S.state, s = S.state = await ask("state", S.seen);
      for (const n of s.notices) { S.seen = Math.max(S.seen, n.id); toast(n.text, n.tone); if (S.view === "portfolio") drawPortfolio(); }
      drawTop();
      if (s.job.error && s.job.id !== S.job && !s.job.running) { S.job = s.job.id; toast(s.job.error, "bad"); }
      const moved = JSON.stringify(was?.job) !== JSON.stringify(s.job);
      if (s.scan_at !== S.scanAt) { S.scanAt = s.scan_at; S.results = await ask("results"); S.rows = S.results.rows; S.sort = ["", 0]; if (S.view === S.results.segment) { closeSide(); draw(); } }
      else if (s.backtest_at !== S.btAt) { S.btAt = s.backtest_at; S.bt = await ask("backtest_result"); if (S.view === "backtest") draw(); }
      else if (moved && !["portfolio", "settings"].includes(S.view)) { const bar = document.querySelector(".job"), now = jobBar(); if (bar && now) bar.replaceWith(now); else draw(); }
      if (S.view === "settings" && JSON.stringify(was?.connections) !== JSON.stringify(s.connections)) drawSettings();
      if (S.detail && !S.detail.ai && S.sel) { const a = await ask("ai_ready", S.sel); if (a && S.detail) { const old = [...$("side").children].find(x => x.querySelector("h2")?.textContent === "AI view"); S.detail.ai = a; old?.replaceWith(aiPanel(S.detail)); } }
    } catch (e) { if (!S.state) toast(e.message, "bad"); }
  })().finally(() => polling = null);
}
async function start() {
  S.boot = await ask("boot"); S.settings = S.boot.settings; drawNav(); put($("main"), h("div", { class: "empty" }, h("p", {}, "Connecting to market data…")));
  await poll(); draw(); (function again() { setTimeout(async () => { await poll(); again(); }, S.state?.job.running ? 700 : 2500); })();
}
document.addEventListener("keydown", e => { if (e.key === "Escape" && !$("dialog").open && S.sel) { closeSide(); draw(); } });
if (window.pywebview?.api) start().catch(e => toast(e.message, "bad")); else window.addEventListener("pywebviewready", () => start().catch(e => toast(e.message, "bad")));
