/* The automation switch, the bell, the Automation page and the order book panel. */
const MODE_NAME = { test: "TEST", power: "POWER", both: "BOTH" };
const dayName = iso => new Date(iso + "T12:00:00+05:30").toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata", weekday: "long", day: "numeric", month: "long" });
const clockTime = t => { const [a, b] = t.split(":").map(Number); return `${a % 12 || 12}:${String(b).padStart(2, "0")} ${a < 12 ? "am" : "pm"}`; };
const many = (n, word) => `${fmt(n, 0)} ${word}${n === 1 ? "" : "s"}`;
const A = { view: null, turn: 0, open: {}, past: {}, bell: false, book: 0 };

/* ---------- top bar ---------- */
function bellIcon() {
  const make = (tag, props) => { const el = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(props)) el.setAttribute(k, v); return el; };
  const svg = make("svg", { viewBox: "0 0 24 24", width: "19", height: "19", fill: "none", stroke: "currentColor", "stroke-width": "1.7", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" });
  svg.append(make("path", { d: "M6 9.5a6 6 0 0 1 12 0c0 5 2 6.5 2 6.5H4s2-1.5 2-6.5" }), make("path", { d: "M10 19.5a2.2 2.2 0 0 0 4 0" })); return svg;
}
function autoButtons(a) {
  return [h("button", { class: "switch", role: "switch", "aria-checked": String(a.on), title: a.on ? `${a.doing}. Press to turn off` : "Research every night, and suggested trades for you to approve", onclick: () => a.on ? automationOff() : automationDialog() }, h("i"), h("span", {}, "Automation", a.on && h("b", {}, " " + MODE_NAME[a.mode]))),
    h("button", { class: "bell-button", id: "bell-button", "aria-label": a.unseen ? `Notifications, ${a.unseen} new` : "Notifications", "aria-expanded": String(A.bell), title: "Notifications", onclick: () => toggleBell() }, bellIcon(), a.unseen > 0 && h("span", { class: "badge" }, a.unseen > 9 ? "9+" : a.unseen))];
}
const automationOff = () => attempt(() => ask("automation_set", false)).then(() => { toast("Automation is off. No night research, and approved trades will not be sent."); return poll(); }).then(() => S.view === "automation" && drawAutomation());
async function automationDialog() {
  const got = await attempt(() => Promise.all([ask("automation_accounts"), ask("automation")])); if (!got) return;
  const [cash, now] = got, state = x => x.error || (x.cash >= cash.least ? `${rs(x.cash)} cash. It will run here` : `${rs(x.cash)} cash. It needs ${rs(cash.least)}, so it will not run here for now`);
  let mode = now.on || S.boot.power_allowed ? now.mode : "test";
  dialog(close => {
    const boot = h("input", { type: "checkbox", checked: now.startup.on }), pick = (key, title, note) => h("label", { class: "option" }, h("input", { type: "radio", name: "auto-mode", checked: mode === key, onchange: () => mode = key }), h("div", {}, h("b", {}, title), h("p", { class: "dim" }, note)));
    return h("form", { onsubmit: e => { e.preventDefault(); attempt(async () => { await ask("automation_set", true, mode); if (now.startup.can && boot.checked !== now.startup.on) await ask("start_with_windows", boot.checked); close(); toast(`Automation is on for ${mode === "both" ? "TEST and POWER" : MODE_NAME[mode]}`, "good"); await poll(); go("automation"); }, e.submitter); } },
      h("h1", {}, "Turn on Automation"), h("p", { class: "dim" }, `Every night at ${clockTime(S.settings.auto_time)} it researches the market and suggests trades. It only trades what you approve, the next market day.`),
      h("div", { class: "options" }, pick("test", S.boot.test_only ? "TEST money" : "Only TEST", state(cash.test)), !S.boot.test_only && pick("power", "Only POWER, real money", state(cash.power)), !S.boot.test_only && pick("both", "Both", "Each account gets its own suggestions, sized to its own cash")),
      !S.boot.test_only && h("p", { class: "note" }, "Real trades also need POWER on, today's Zerodha sign-in, and Allow real orders on the Automation page. That switch is off each time Skymoney starts."),
      now.startup.can && h("label", { class: "row" }, boot, "Start Skymoney when I sign in to Windows"),
      h("div", { class: "foot" }, h("button", { class: "btn", type: "button", onclick: close }, "Not now"), h("button", { class: "btn main" }, "Turn on")));
  });
}

/* ---------- the bell ---------- */
async function toggleBell(open = !A.bell) {
  A.bell = open; $("bell").hidden = !open; $("bell-button")?.setAttribute("aria-expanded", String(open)); if (!open) return;
  await drawBell(); await ask("bell_seen").catch(() => 0); poll();
}
async function drawBell() {
  const d = await attempt(() => ask("bell")); if (!d || !A.bell) return;
  put($("bell"), h("div", { class: "row" }, h("h2", { class: "grow" }, "Notifications"), h("button", { class: "link", onclick: () => { toggleBell(false); go("automation"); } }, "Open Automation"), h("button", { class: "btn small", "aria-label": "Close notifications", onclick: () => toggleBell(false) }, "✕")),
    d.plans.length > 0 && h("div", { class: "bell-plans" }, h("h2", {}, "Waiting for your answer"), d.plans.map(p => h("div", { class: "bell-plan" }, planLine(p), decide(p)))),
    d.rows.length ? h("ul", { class: "bell-rows" }, d.rows.map(r => h("li", { class: `${r.tone} ${r.seen ? "" : "new"}` }, h("div", { class: "row" }, h("b", { class: "grow" }, r.title), h("span", { class: "faint" }, when(r.at))), h("p", { class: "dim" }, r.text)))) : h("p", { class: "dim" }, "Nothing yet. What the automation finds and does is listed here."));
}
document.addEventListener("pointerdown", e => { if (A.bell && !e.target.closest("#bell, #bell-button, #dialog")) toggleBell(false); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && A.bell && !$("dialog").open) toggleBell(false); });

/* ---------- one suggested trade ---------- */
const account = p => h("span", { class: "tag " + p.mode }, p.mode === "test" ? "TEST" : "Real money");
const what = p => p.side === "BUY" ? "Buy" : p.body.short ? "Short sale" : "Sell", units = b => fmt(b.qty, b.kind === "mf" ? 3 : 0), costs = b => b.cost ? `Costs about ${rs(b.cost.rupees)}, ${fmt(b.cost.pct, 2)}%` : "";
const planLine = p => { const b = p.body, levels = b.stop ? `Stop loss ${fmt(b.stop)}, target ${fmt(b.target)}. ` : ""; return h("div", { class: "grow" }, h("div", { class: "row" }, h("span", { class: "act " + p.side }, what(p)), h("b", {}, `${units(b)} ${b.kind === "mf" ? b.name : p.symbol}`), account(p)), h("p", { class: "dim" }, p.side === "BUY" ? `Up to ${rs(b.value)}. ${levels}${costs(b)}` : b.short ? `Same day only, up to ${rs(b.value)}. ${levels}${costs(b)}` : `About ${rs(b.value)}. ${b.reasons[0] || ""}`)); };
function decide(p) {
  const answer = yes => e => attempt(async () => { await ask("automation_decide", p.id, p.version, yes); toast(yes && !S.state.auto.on ? `Approved, but Automation is off, so ${p.symbol} will not be sent until you turn it on` : yes ? `Approved. ${p.symbol} is checked again and sent on ${dayName(p.session)} from ${clockTime(S.settings.auto_enter)}.` : `${p.symbol} rejected`, yes ? "good" : "info"); return true; }, e.target).then(async ok => { await refreshAutomation(); if (!ok) return; if (yes) return openTrade(p); if (S.sel === p.symbol) { $("trade")?.remove(); S.form = {}; if (S.detail) { S.detail.trades = []; drawSide(); } } });
  return h("div", { class: "row" }, p.status === "waiting" && h("button", { class: "btn small " + (p.mode === "power" ? "real" : "main"), onclick: answer(true) }, p.mode === "power" ? "Approve, real money" : "Approve"), h("button", { class: "btn small", onclick: answer(false) }, p.status === "approved" ? "Take back" : "Reject"));
}
const refreshAutomation = async () => { await poll(); if (A.bell) drawBell(); if (S.view === "automation") drawAutomation(); };
const STATUS = { waiting: "Waiting for your answer", approved: "Approved", sending: "Being sent", sent: "Order placed", unsure: "Not sure yet", done: "Done", closed: "Bought and sold", hand: "Placed by you", withdrawn: "Taken back", skipped: "Not traded", failed: "Failed", rejected: "Rejected", expired: "Not answered in time" };
function planCard(p) {
  const b = p.body, buy = p.side === "BUY", short = !!b.short, plain = buy && !b.stop, key = p.id, day = b.product === "MIS", tone_ = { done: "up", hand: "up", failed: "down", unsure: "down" }[p.status] || "dim";
  const list = (title, xs, cls) => xs?.length > 0 && h("div", {}, h("span", { class: cls }, title), h("ul", {}, xs.map(x => h("li", {}, x))));
  const more = h("details", { open: !!A.open[key], ontoggle: e => A.open[key] = e.target.open }, h("summary", { class: "dim" }, "Why, and what could go wrong"),
    h("div", { class: "why-grid" }, list("Reasons", b.reasons, "up"), list("Risks", b.risks, "down"), list("Strategies that vote buy", b.votes_for, "up"), list("Strategies that vote sell", b.votes_against, "down")),
    b.pillars && Object.keys(b.pillars).length > 0 && h("p", { class: "dim" }, "Business: ", Object.entries(b.pillars).map(([k, v]) => `${k} ${v}`).join(", "), "."),
    b.ai?.status === "done" && h("div", { class: "note" }, h("b", {}, "The AI's reading. "), b.ai.summary, list("For", b.ai.for, "up"), list("Against", b.ai.against, "down")), b.ai?.status === "incomplete" && h("p", { class: "note warn" }, `The AI part is incomplete: ${b.ai.why}. The numbers do not depend on it.`),
    b.headlines?.length > 0 && h("div", {}, h("span", { class: "faint" }, "Recent headlines"), h("ul", {}, b.headlines.map(x => h("li", {}, x.title, h("span", { class: "faint" }, ` ${x.source}, ${x.date}`))))),
    h("p", { class: "faint" }, `Worked out from prices of ${b.day || "the last session"}, version ${p.version}, made ${when(p.made)}. The answer is needed before ${when(p.expires)}.`));
  return h("article", { class: "plan" }, h("div", { class: "row" }, h("span", { class: "act " + p.side }, short ? "Short sale, same day only" : buy ? "Buy" : "Sell"), h("button", { class: "link plain", title: "Open its details beside this page", onclick: () => ["waiting", "approved"].includes(p.status) ? openTrade(p) : openFound({ segment: b.segment || "large", kind: b.kind || "equity", symbol: p.symbol }) }, p.symbol), h("span", { class: "dim grow cut" }, b.name, b.sector && `, ${b.sector}`), account(p), h("b", { class: tone_ }, short && p.status === "closed" ? "Sold and bought back" : STATUS[p.status])),
    short && h("p", { class: "note warn" }, "You sell first and buy back later the same day. If the share locks at its upper daily limit, nobody sells and it cannot be bought back. The exchange then settles it in an auction, which can cost far more than the stop loss. You can lose more than you put in."),
    b.test_only && h("p", { class: "note warn" }, "TEST money only, always. TEST results for such shares look better than real life: many hit their daily limit, and then nobody trades."),
    h("dl", { class: "facts plan-facts" }, fact(b.kind === "mf" ? "Units" : "Shares", units(b)), plain ? fact("Bought at", "The next official price") : buy || short ? fact(short ? "Sell between" : "Buy between", `${fmt(b.entry_low)} and ${fmt(b.entry_high)}`) : fact("Sell above", fmt(b.entry_low)), buy ? fact("Money needed, at most", rs(b.value)) : short ? fact("Money set aside", rs(b.value)) : fact("Brings about", rs(b.value)),
      b.cost && fact("Costs, both ways", `${rs(b.cost.rupees)}, ${fmt(b.cost.pct, 2)}%`),
      plain ? [] : buy || short ? [fact(short ? "Stop loss, buy back" : "Stop loss", fmt(b.stop), "down"), fact("Target", fmt(b.target), "up"), fact("Reward to risk", `${fmt(b.rr, 1)} to 1`), fact("Loss at the stop", rs(b.at_risk), "down"), fact("Gain at the target", rs(b.at_target), "up"), day ? fact(short ? "Bought back" : "Sold", "Same day, by 3:15 pm") : fact("Hold for", b.period_label), fact("Expected after costs", signed(b.ev_real ?? b.ev_pct, 2), tone(b.ev_real ?? b.ev_pct))] : [fact("Bought at", fmt(b.avg)), fact("Result so far", signed(b.pnl_pct), tone(b.pnl_pct)), fact("Charges", rs(b.fees))],
      b.buy !== undefined && b.buy !== null && fact(short ? "Sell votes" : plain ? "Score" : "Buy votes", short ? `${b.sell}%` : plain ? `${b.buy} of 100` : `${b.buy}%`), b.health && fact("Business", b.health_score ? `${b.health}, ${b.health_score}` : b.health)),
    p.note && h("p", { class: "note" + (["failed", "unsure"].includes(p.status) ? " bad" : p.status === "approved" ? " warn" : "") }, p.status === "approved" ? `Waiting: ${p.note}` : p.note), ["waiting", "approved"].includes(p.status) && decide(p), more);
}

/* ---------- the page ---------- */
function drawAutomation() {
  const main = $("main"), mine = ++A.turn;
  if (main.dataset.view !== "automation") { main.dataset.view = "automation"; put(main, h("div", { class: "head" }, h("h1", {}, "Automation")), h("div", { class: "empty" }, "Loading…")); }
  ask("automation").then(d => { if (S.view === "automation" && mine === A.turn) fillAutomation(d); }).catch(e => toast(e.message, "bad"));
}
function fillAutomation(d) {
  const main = $("main"), v = S.settings, old = main.querySelector(".scroll")?.scrollTop || 0, busy = S.state.job.running;
  const run = (stage, text, title) => h("button", { class: "btn", title, disabled: stage === "research" && busy, onclick: e => attempt(() => ask("automation_run", stage), e.target).then(refreshAutomation) }, text);
  put(main, h("div", { class: "head" }, h("h1", {}, "Automation"), h("span", { class: "dim grow" }, d.doing), run("research", "Run research now", "Research the whole market now instead of tonight"), run("check", "Check approved trades now", "Look at each approved trade once, with all the usual rules"), run("report", "Make today's report", "What was done and not done today")),
    h("div", { id: "job-slot" }, jobBar()), h("div", { class: "scroll pad" },
      !d.on && h("div", { class: "block" }, h("p", {}, "Automation is off. When it is on, Skymoney researches the market at night, suggests trades with the reasons, and trades only what you approve, the next market day. It follows the mood of the engine: trades for months in Longterm, same-day trades in Intraday."), h("div", {}, h("button", { class: "btn main", onclick: automationDialog }, "Turn on Automation"))),
      d.on && h("div", { class: "block" }, h("div", { class: "steps" }, [["Research", clockTime(v.auto_time), "the evening before"], ["Your answer", "Any time", `until ${clockTime(d.until)}`], ["Checked and sent", `${clockTime(v.auto_enter)} to ${clockTime(d.until)}`, "only what you approved"], ...(intraday() ? [["Sold", "Target or 3:10 pm", "or at the stop loss"]] : []), ["Report", "3:35 pm", intraday() ? "how each trade ended" : "positions stay open"]].map(([a, b, c]) => h("div", {}, h("span", {}, a), h("b", {}, b), h("span", {}, c)))), h("p", { class: "faint" }, `Works on ${d.mode === "both" ? "TEST and POWER" : MODE_NAME[d.mode]}. ${S.boot.web ? "The server" : "The computer"} must be on and online. Times and limits are in `, h("button", { class: "link", onclick: () => go("settings") }, "Settings"), ".")),
      d.on && d.mode !== "test" && realSwitch(d.real),
      d.days.map(x => dayBlock(x, d)), pastBlock(d.past)));
  main.querySelector(".scroll").scrollTop = old;
}
function realSwitch(r) {
  const set = on => attempt(() => ask("automation_real", on)).then(ok => ok !== undefined && toast(on ? "Approved real trades may now be sent" : "Real orders are off", on ? "good" : "info")).then(refreshAutomation);
  const confirm = () => dialog(close => h("div", { class: "stack" }, h("h1", {}, "Allow real orders?"), h("p", { class: "dim" }, `Skymoney will send the real trades you approved to Zerodha by itself, within your limits: ${rs(S.settings.power_max_order)} per order and ${S.settings.power_max_daily_orders} orders a day. It stays on until you switch it off, switch POWER off or quit Skymoney.`), h("div", { class: "foot" }, h("button", { class: "btn", onclick: close }, "Not now"), h("button", { class: "btn real", onclick: () => { close(); set(true); } }, "Allow real orders"))));
  return h("div", { class: "block real-block" + (r.allowed ? " on" : "") }, h("div", { class: "row" }, h("div", { class: "grow" }, h("h2", {}, "Allow real orders"), h("p", { class: "dim" }, r.allowed ? (r.why ? `On, but nothing can be sent yet: ${r.why}.` : "On. Approved real trades will be sent.") : !r.can ? "Real trading only works in the desktop app." : `Off, so no real trade can be sent.${r.power ? "" : " Switch POWER on first."}`)),
    h("button", { class: "switch", role: "switch", "aria-checked": String(r.allowed), "aria-label": "Allow real orders", disabled: !r.can || !r.power && !r.allowed, onclick: () => r.allowed ? set(false) : confirm() }, h("i"), h("span", {}, r.allowed ? "On" : "Off"))));
}
function dayBlock(x, d) {
  const r = x.runs.research, body = r?.body || {}, order = ["unsure", "failed", "waiting", "approved", "sending", "sent", "done", "closed", "hand", "skipped", "rejected", "expired", "withdrawn"], plans = [...x.plans].sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status)), today = x.session === d.today;
  if (today && !r && !plans.length) return null;
  const said = !r ? d.on ? `No research yet. ${d.doing}.` : "No research yet." : r.status === "done" ? `Looked at ${fmt(body.analysed, 0)}: ${fmt(body.buys, 0)} have a BUY signal and ${fmt(body.qualified, 0)} ${body.parts ? "passed every check and are among the strongest of their section" : "passed every check"}.${body.shorts ? ` ${many(body.shorts, "short sale")} passed the checks too.` : ""}` : r.status === "running" ? "Research is running." : r.status === "waiting" ? `Waiting: ${r.note}.` : r.status === "stopped" ? "You stopped the research." : `Research failed: ${r.note}.`;
  const why = Object.entries(body.turned_down || {}).sort((a, b) => b[1] - a[1]), sides = ["test", "power"].map(m => [m, x.runs["plans:" + m]]).filter(([, p]) => p);
  return h("div", { class: "block" }, h("h2", {}, `${today ? "Today" : "Next"}, ${dayName(x.session)}`), h("p", { class: r?.status === "failed" ? "note bad" : "dim" }, said),
    sides.map(([m, p]) => p.status !== "done" ? h("p", { class: "note warn" }, `${m === "test" ? "TEST" : "Real money"}: ${p.note || "being prepared"}.`) : p.body.left_out?.length > 0 && h("details", {}, h("summary", { class: "dim" }, `${m === "test" ? "TEST" : "Real money"}: ${many(p.body.left_out.length, "other suggestion")} passed but did not fit`), h("ul", {}, p.body.left_out.map(o => h("li", {}, `${o.symbol}: ${o.why}`))))),
    body.problems?.map(t => h("p", { class: "note warn" }, t + ".")),
    why.length > 0 && h("details", {}, h("summary", { class: "dim" }, "Why the other BUY signals were turned down"), h("ul", {}, why.map(([t, n]) => h("li", {}, `${t}: ${fmt(n, 0)}`))), body.parts?.length > 0 && table([["Section"], ["Looked at", 1], ["BUY signals", 1], ["Passed the checks", 1], ["Removed by"]], body.parts.map(x => h("tr", {}, h("td", {}, x.label), [x.analysed, x.buys, x.passed].map(n => h("td", { class: "r" }, num(fmt(n, 0)))), h("td", { class: "dim why" }, Object.entries(x.removed).map(([t, n]) => `${t} (${fmt(n, 0)})`).join(". ") || "Nothing"))))),
    plans.length ? h("div", { class: "plans" }, plans.map(planCard)) : r?.status === "done" && h("p", {}, body.view === "1D" ? "No same-day trades suggested. Real money gets one only if it is expected to pay after costs, and that is rare." : "No trades suggested. Doing nothing is a normal result."),
    x.runs.report && reportBlock(x.runs.report));
}
const reportBlock = r => h("div", { class: "note" }, h("b", {}, "Report. "), Object.entries(r.body.accounts || {}).map(([m, a]) => `${m === "test" ? "TEST" : "Real"} account: ${a.error || `${rs(a.total)}, ${rs(a.cash)} in cash, ${many(a.held.length, "holding")}`}. `), `${(r.body.count?.done || 0) + (r.body.count?.closed || 0)} done, ${(r.body.count?.skipped || 0) + (r.body.count?.failed || 0)} not traded, ${r.body.count?.rejected || 0} rejected.`);
function pastBlock(past) {
  const days = [...new Set(past.map(r => r.session))]; if (!days.length) return null;
  const row = s => { const r = past.find(x => x.session === s && x.stage === "research"), box = h("div", {}), fill = d => put(box, d.plans.length ? h("div", { class: "plans" }, d.plans.map(planCard)) : h("p", { class: "dim" }, "No trades were suggested."), d.runs.report && reportBlock(d.runs.report)); if (A.past[s]) fill(A.past[s]);
    return h("details", { open: !!A.past[s], ontoggle: e => { if (!e.target.open) delete A.past[s]; else if (!A.past[s]) attempt(() => ask("automation_day", s)).then(d => { if (d) { A.past[s] = d; fill(d); } }); } }, h("summary", {}, dayName(s), h("span", { class: "dim" }, r ? r.status === "done" ? `  ${fmt(r.body.qualified, 0)} passed of ${fmt(r.body.analysed, 0)}` : `  ${r.note || r.status}` : "")), box); };
  return h("div", { class: "block" }, h("h2", {}, "Earlier days"), days.map(row));
}

/* ---------- settings ---------- */
/* How many of each section to analyse. 0 is saved for MAX, so that it grows with the section. */
function sectionPicker(v, save) {
  const box = h("div", { class: "block" }, h("p", { class: "dim" }, "Reading how many there are…"));
  ask("automation_sections").then(rows => {
    const on = rows.filter(r => r.on && r.use), total = on.reduce((n, r) => n + r.use, 0), minutes = on.reduce((n, r) => n + r.use * r.pace, 0) / 60;
    put(box, h("div", {}, h("div", {}, "What to analyse"), h("p", { class: "faint" }, "A share that is in two sections is analysed and suggested once.")),
      table([["Section"], ["How many", 1], [""], ["There are", 1]], rows.map(r => h("tr", {}, h("td", {}, h("label", { class: "row" }, h("input", { type: "checkbox", checked: r.on, onchange: e => save(`auto_${r.key}`, e.target.checked) }), r.label), r.problem && h("p", { class: "down" }, r.problem), r.want > r.there && r.there !== null && h("p", { class: "faint" }, `You chose ${fmt(r.want, 0)}. There are ${fmt(r.there, 0)} now, so all are used.`)),
        h("td", { class: "r" }, h("input", { type: "number", min: "1", max: String(r.there || 5000), step: "1", value: r.want ? String(r.want) : "", placeholder: "MAX", "aria-label": `How many of ${r.label}`, onchange: e => { const n = Math.round(Number(e.target.value)); n >= 1 ? save(`auto_n_${r.key}`, Math.min(n, 5000)) : drawSettings(); } })),
        h("td", {}, h("button", { class: "btn small", "aria-pressed": String(!r.want), title: "Everything in this section, also when it grows", onclick: () => save(`auto_n_${r.key}`, 0) }, "MAX")), h("td", { class: "r" }, num(r.there === null ? "–" : `of ${fmt(r.there, 0)}`))))),
      h("p", {}, total ? `${fmt(total, 0)} to analyse, about ${minutes < 1.5 ? "a minute" : `${Math.round(minutes)} minutes`} on this computer.` : "Nothing is chosen, so there would be nothing to suggest."),
      h("p", { class: "faint" }, `${rows.some(r => r.key === "bond") ? "" : "Bonds and mutual funds are only for Longterm mood. "}The tests cover the biggest 100, 150 and 250. There is no evidence that analysing more improves results: in a five-year backtest, 500 small caps did no better than 250. Penny stocks and new arrivals use TEST money only, always.`));
    box.querySelector("table")?.classList.add("sections");
  }).catch(e => put(box, h("p", { class: "down" }, e.message)));
  return box;
}
function automationSettings(v, line, number, save) {
  const pick = (k, title, note) => line(title, note, h("select", { class: "grow", "aria-label": title, onchange: e => save(k, e.target.value) }, S.boot.limits[k][0].map(x => h("option", { value: x, selected: x === v[k] }, clockTime(x))))), check = (k, title, note) => line(title, note, h("input", { type: "checkbox", checked: v[k], "aria-label": title, onchange: e => save(k, e.target.checked) }));
  const boot = h("input", { type: "checkbox", "aria-label": "Start with Windows", disabled: true, onchange: e => attempt(() => ask("start_with_windows", e.target.checked)).then(ok => ok === undefined ? e.target.checked = !e.target.checked : toast("Saved", "good")) }), slot = line("Start Skymoney when I sign in to Windows", "It starts as an icon beside the clock", boot);
  ask("automation").then(d => { boot.checked = d.startup.on; boot.disabled = !d.startup.can; if (!d.startup.can) slot.querySelector("p").textContent = "Only in the Windows app"; }).catch(() => 0);
  return h("div", { class: "block" }, h("h2", {}, "Automation"), pick("auto_time", "Night research starts at", "NSE's prices for the day are out by about 7 pm"), pick("auto_enter", "Approved trades are sent from", "The first minutes after 9:15 have the widest gaps between buyers and sellers"), pick("auto_until", "No new entries after", "What was not bought by then is dropped"),
    sectionPicker(v, save), number("auto_top", "Strongest per section, at most", "Picked after every check. A higher number lets weaker Buys through. Only 10, and in some tests 15, were ever tried. The scorecard and the backtest keep their own 10"),
    !S.boot.test_only && check("auto_etf_real", "Let ETFs use real money too", "Off: TEST money only. Bonds, funds, penny stocks and new arrivals never use real money here"),
    v.mood === "intraday" && check("auto_short", "Also suggest short sales", S.boot.short_test),
    number("auto_max_new", "New trades a day, at most", "In each account"), number("auto_min_health", "Business score needed", "0 to 100. Weak companies never qualify"), number("auto_min_turnover", "Trading needed, ₹ crore a day", "So that you can get out again"), number("auto_max_sector", "Companies of one sector, at most", "Counting what you already hold"), number("auto_max_exposure", "Most of the account in shares, %", "The rest stays in cash"),
    number("auto_max_spread", "Widest gap allowed, in hundredths of a percent", "50 means 0.50% between the best buyer and seller. Wider than this, the trade waits"), check("auto_ai", "Let the AI comment on the finalists", "Text only. It never changes a number or approves anything"), !S.boot.web && slot);
}

/* ---------- order book ---------- */
const bookPanel = r => ["equity", "etf"].includes(r.kind) && h("section", { id: "order-book" }, h("div", { class: "row" }, h("h2", { class: "grow" }, "Order book"), h("span", { class: "faint" }, "Information only")), h("div", { id: "book-body" }, h("p", { class: "dim" }, S.state.realtime ? "Loading…" : "Needs live prices. Connect Upstox in Settings, it is free.")),
  h("details", {}, h("summary", { class: "dim" }, "How to read it"), h("ul", {}, h("li", {}, "The gap is what you lose by buying and selling again at once. A narrow gap is good for you."), h("li", {}, "The bars show how many shares people offer to buy or sell at each of the five best prices. They can vanish without trading."), h("li", {}, "A lean to one side fades within seconds to minutes. It says nothing about the coming weeks."), h("li", {}, "The balance price is the middle price, pulled towards the side with fewer shares on show.")), h("p", { class: "faint" }, "It never changes a verdict, vote or plan. The automation uses it only to wait for a better moment.")));
async function liveBook(symbol) {
  if (!$("book-body") || document.hidden || Date.now() - A.book < 1000) return; A.book = Date.now();
  let d; try { d = await ask("order_book", symbol, Number(S.form.qty) || null); } catch { return; }
  const box = $("book-body"); if (!box || S.sel !== symbol) return;
  if (!d.ok) return put(box, h("p", { class: "dim" }, d.why + "."));
  const most = Math.max(...d.bids.map(x => x[1]), ...d.asks.map(x => x[1])), lean = 100 * d.lean_five, rows = Math.max(d.bids.length, d.asks.length), usual = d.usual.n >= 30, cell = (x, side) => h("div", { class: "depth-" + side }, x && [h("i", { style: { width: 100 * x[1] / most + "%" } }), num(fmt(x[1], 0), "dim"), num(fmt(x[0]), side === "buy" ? "up" : "down")]);
  const cost = (w, word) => w && (w.missing > 0 ? `Only ${fmt(w.filled, 0)} of your ${fmt(w.filled + w.missing, 0)} shares are on show to ${word}.` : `${word === "buy" ? "Buying" : "Selling"} ${fmt(w.filled, 0)} now: about ₹${fmt(w.average)} each.`);
  put(box, h("p", {}, `The gap between the best buyer and seller is ₹${fmt(d.spread)}, or ${fmt(d.spread_bps / 100, 2)}%.`, usual && ` Usual for this share: ${fmt(d.usual.spread / 100, 2)}%.`),
    h("div", { class: "depth" }, h("span", { class: "faint" }, "Buyers"), h("span", { class: "faint r" }, "Sellers"), Array.from({ length: rows }, (_, i) => [cell(d.bids[i], "buy"), cell(d.asks[i], "sell")])),
    h("p", {}, Math.abs(lean) < 10 ? "Buyers and sellers show about the same number of shares." : `${lean > 0 ? "Buyers" : "Sellers"} show more shares: ${fmt(Math.max(d.bids_total, d.asks_total), 0)} against ${fmt(Math.min(d.bids_total, d.asks_total), 0)}.`, ` Balance price ₹${fmt(d.micro)}.`),
    (d.buy || d.sell) && h("p", { class: "dim" }, [cost(d.buy, "buy"), cost(d.sell, "sell")].filter(Boolean).join(" ")), d.notes.length > 0 && h("ul", {}, d.notes.map(t => h("li", {}, t))),
    h("p", { class: "faint" }, `${d.source}, ${IST.format(d.at * 1000)}.${usual ? "" : " What is usual for this share shows after about half an hour of watching it."}`));
}
