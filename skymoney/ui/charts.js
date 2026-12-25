"use strict";
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/* A canvas that redraws at screen resolution and on resize. */
function plot(height, draw, hover) {
  const box = document.createElement("div"), cv = document.createElement("canvas"), tip = document.createElement("div");
  box.className = "plot"; tip.className = "tip"; tip.hidden = true; box.append(cv, tip); cv.style.height = height + "px";
  let at = null;
  const paint = () => {
    const w = cv.clientWidth, k = window.devicePixelRatio || 1;
    if (!w) return;
    cv.width = Math.round(w * k); cv.height = Math.round(height * k);
    const g = cv.getContext("2d"); g.scale(k, k); g.font = "11px " + css("--num"); g.textBaseline = "middle"; g.lineJoin = "round";
    draw(g, w, height, at);
  };
  new ResizeObserver(paint).observe(cv);
  cv.addEventListener("pointermove", e => {
    const r = cv.getBoundingClientRect(); at = { x: e.clientX - r.left, y: e.clientY - r.top }; paint();
    const text = hover(at, r.width);
    tip.hidden = !text;
    if (text) { tip.textContent = text; tip.style.top = "6px"; const left = at.x > r.width / 2; tip.style.left = left ? "6px" : "auto"; tip.style.right = left ? "auto" : "74px"; }
  });
  cv.addEventListener("pointerleave", () => { at = null; tip.hidden = true; paint(); });
  box.paint = paint;
  return box;
}

function ticks(lo, hi, count) {
  const raw = (hi - lo) / count, mag = 10 ** Math.floor(Math.log10(raw || 1)), step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || mag, out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

const RIGHT = 68;
const DAY_NAME = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", day: "numeric", month: "short" }), CLOCK = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const MONTH = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", month: "short" }), YEAR = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", year: "numeric" }), FULL = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric" });
/* Candles, volume, support and resistance, and trade levels on one price axis.
   data: { rows: [[seconds, open, high, low, close, volume]], step, minutes }
   levels: [{ name, value, color, ink, dash }]. The returned element has show() and tick(). */
function candleChart(data, zones, levels, H = 280) {
  let rows = data.rows, lines = levels || [], from = null; const foot = 18, vol = Math.round(H * .12), body = H - foot - vol;
  const slot = w => (w - RIGHT) / Math.max(rows.length, 12);
  const label = data.minutes ? (rows.length && rows[rows.length - 1][0] - rows[0][0] < 86400 ? CLOCK : DAY_NAME) : data.step >= 7 * 86400 ? YEAR : MONTH;
  const box = plot(H, (g, w, h, at) => {
    if (!rows.length) return;
    let lo = Math.min(...rows.map(r => r[3])), hi = Math.max(...rows.map(r => r[2])); const span = hi - lo || hi * .01, wide = [Math.min(lo, ...lines.map(l => l.value)), Math.max(hi, ...lines.map(l => l.value))];
    /* Levels far away would squash the candles flat. Then they are named at the edge instead. */
    if (wide[1] - wide[0] <= 2.6 * span) [lo, hi] = wide; else for (const l of lines) if (l.value > lo - .5 * span && l.value < hi + .5 * span) { lo = Math.min(lo, l.value); hi = Math.max(hi, l.value); }
    const gap = (hi - lo) * .05 || 1; lo -= gap; hi += gap;
    const y = v => 4 + (hi - v) / (hi - lo) * (body - 8), top = Math.max(...rows.map(r => r[5]), 1), s = slot(w), bar = Math.max(1, Math.min(9, s - (s > 3 ? 2 : .4))), edge = w - RIGHT, last = rows[rows.length - 1];
    /* Right-hand labels are pushed apart so none covers another. */
    const tags = lines.map(l => ({ ...l, at: Math.max(8, Math.min(body - 6, y(l.value))), off: l.value > hi ? " ↑" : l.value < lo ? " ↓" : "" })); tags.push({ value: last[4], ink: last[4] >= (rows.length > 1 && !data.minutes ? rows[rows.length - 2][4] : rows[0][1]) ? "--up" : "--down", at: y(last[4]), now: true, off: "" });
    tags.sort((a, b) => a.at - b.at); for (let k = 0; k < 6; k++) for (let i = 1; i < tags.length; i++) { const d = 15 - (tags[i].at - tags[i - 1].at); if (d > 0) { tags[i].at += d / 2; tags[i - 1].at -= d / 2; } }
    g.strokeStyle = css("--line"); g.fillStyle = css("--ink-3"); g.lineWidth = 1;
    for (const v of ticks(lo, hi, 5)) { const p = Math.round(y(v)) + .5; g.beginPath(); g.moveTo(0, p); g.lineTo(edge, p); g.stroke(); if (!tags.some(t => Math.abs(t.at - p) < 14)) g.fillText(fmt(v), edge + 6, p); }
    g.setLineDash([2, 4]);
    for (const [list, color] of [[zones?.support, "--up"], [zones?.resistance, "--down"]]) for (const z of (list || []).slice(0, 3)) if (z.price > lo && z.price < hi) { g.strokeStyle = css(color); g.beginPath(); g.moveTo(0, y(z.price)); g.lineTo(edge, y(z.price)); g.stroke(); }
    g.setLineDash([]);
    rows.forEach((r, i) => {
      const x = i * s + s / 2, up = r[4] >= r[1]; g.fillStyle = g.strokeStyle = css(up ? "--up" : "--down");
      g.beginPath(); g.moveTo(x, y(r[2])); g.lineTo(x, y(r[3])); g.stroke();
      const a = y(Math.max(r[1], r[4])), b = y(Math.min(r[1], r[4])); g.fillRect(x - bar / 2, a, bar, Math.max(1, b - a));
      g.fillStyle = css("--flat"); const v = r[5] / top * (vol - 4); g.fillRect(x - bar / 2, h - foot - v, bar, v);
    });
    g.fillStyle = css("--ink-3"); let was = "", free = 0;
    rows.forEach((r, i) => { const m = label === CLOCK ? Math.floor((r[0] + 19800) / 3600) : label.format(r[0] * 1000), x = i * s; if (m !== was && i && x >= free && x < edge - 34) { g.fillText(label.format(r[0] * 1000), x, h - 7); free = x + 46; } was = m; });
    if (from) { const i = rows.findIndex(r => r[0] + data.step > from); if (i > 0 || (i === 0 && from > rows[0][0])) { const x = i * s + s / 2; g.setLineDash([3, 3]); g.strokeStyle = css("--ink-3"); g.beginPath(); g.moveTo(x, 0); g.lineTo(x, body); g.stroke(); g.setLineDash([]); g.fillStyle = css("--ink-2"); g.fillText("Bought", Math.min(x + 4, edge - 48), 10); } }
    for (const l of lines) if (l.value > lo && l.value < hi) { g.strokeStyle = css(l.color); g.lineWidth = 1.5; if (l.dash) g.setLineDash([6, 4]); g.beginPath(); g.moveTo(0, y(l.value)); g.lineTo(edge, y(l.value)); g.stroke(); g.setLineDash([]); g.lineWidth = 1; const p = y(l.value) + (y(l.value) < 16 ? 9 : -8); g.fillStyle = css("--panel"); g.globalAlpha = .8; g.fillRect(2, p - 7, g.measureText(l.name).width + 4, 13); g.globalAlpha = 1; g.fillStyle = css(l.ink); g.fillText(l.name, 4, p); }
    g.setLineDash([1, 3]); g.strokeStyle = css("--ink-2"); g.beginPath(); g.moveTo(0, y(last[4])); g.lineTo(edge, y(last[4])); g.stroke(); g.setLineDash([]);
    for (const t of tags) if (t.now) { g.fillStyle = css(t.ink); g.fillRect(edge + 2, t.at - 8, RIGHT - 3, 16); g.fillStyle = css("--bg"); g.fillText(fmt(t.value), edge + 6, t.at); } else { g.fillStyle = css(t.ink); g.fillText(fmt(t.value) + t.off, edge + 6, t.at); }
    if (at && at.x < edge && at.x < rows.length * s) { const i = Math.floor(at.x / s), x = i * s + s / 2; g.strokeStyle = css("--ink-3"); g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h - foot); g.moveTo(0, at.y); g.lineTo(edge, at.y); g.stroke(); }
  }, (at, w) => {
    const r = rows[Math.floor(at.x / slot(w))];
    return r && `${data.minutes ? DAY_NAME.format(r[0] * 1000) + ", " + CLOCK.format(r[0] * 1000) : (data.step >= 28 * 86400 ? "Month of " : data.step >= 7 * 86400 ? "Week of " : "") + FULL.format(r[0] * 1000)}\nOpen  ${fmt(r[1])}\nHigh  ${fmt(r[2])}\nLow   ${fmt(r[3])}\nClose ${fmt(r[4])}\nVol   ${short(r[5])}`;
  });
  box.show = (more, since) => { lines = more; from = since || null; box.paint(); };
  /* A fresh trade moves the last candle, or opens the next one. */
  box.tick = (price, ts) => {
    const last = rows[rows.length - 1]; if (!last || !(price > 0) || Math.abs(price / last[4] - 1) > .4) return;
    const turn = data.minutes ? Math.floor((ts - last[0]) / data.step) : data.step === 86400 ? Math.floor((ts + 19800) / 86400) - Math.floor((last[0] + 19800) / 86400) : 0;
    if (turn < 0) return;
    if (turn > 0) { const t = data.minutes ? last[0] + turn * data.step : Math.floor((ts + 19800) / 86400) * 86400 - 19800; rows = data.rows = [...rows, [t, price, price, price, price, 0]]; }
    else { last[4] = price; last[2] = Math.max(last[2], price); last[3] = Math.min(last[3], price); }
    box.paint();
  };
  return box;
}

/* Several lines on one scale. rows: [date, v1, v2...]; series: [label, colour var] */
function lineChart(rows, series, height = 250) {
  const all = rows.flatMap(r => r.slice(1)); let lo = Math.min(...all), hi = Math.max(...all); const gap = (hi - lo) * .06 || 1; lo -= gap; hi += gap;
  const y = v => 4 + (hi - v) / (hi - lo) * (height - 26), x = (i, w) => i / Math.max(1, rows.length - 1) * (w - RIGHT);
  return plot(height, (g, w, h, at) => {
    const edge = w - RIGHT; g.fillStyle = css("--ink-3"); g.strokeStyle = css("--line");
    for (const v of ticks(lo, hi, 5)) { g.beginPath(); g.moveTo(0, y(v)); g.lineTo(edge, y(v)); g.stroke(); g.fillText(short(v), edge + 6, y(v)); }
    let last = ""; rows.forEach((r, i) => { const k = r[0].slice(0, 4); if (k !== last && i && x(i, w) < edge - 30) g.fillText(k, x(i, w), h - 7); last = k; });
    g.lineWidth = 2;
    series.forEach(([, color], n) => { g.strokeStyle = css(color); g.beginPath(); rows.forEach((r, i) => i ? g.lineTo(x(i, w), y(r[n + 1])) : g.moveTo(0, y(r[n + 1]))); g.stroke(); });
    g.lineWidth = 1;
    if (at && at.x < edge) { const i = Math.round(at.x / edge * (rows.length - 1)); g.strokeStyle = css("--ink-3"); g.beginPath(); g.moveTo(x(i, w), 0); g.lineTo(x(i, w), h - 20); g.stroke(); }
  }, (at, w) => { const r = rows[Math.round(at.x / (w - RIGHT) * (rows.length - 1))]; return r && [r[0], ...series.map(([l], n) => `${l.padEnd(18)} ₹${fmt(r[n + 1], 0)}`)].join("\n"); });
}

function spark(values) {
  const cv = document.createElement("canvas"), k = window.devicePixelRatio || 1, w = 74, h = 22; cv.width = w * k; cv.height = h * k; cv.style.width = w + "px"; cv.style.height = h + "px";
  if (values.length < 2) return cv;
  const g = cv.getContext("2d"), lo = Math.min(...values), hi = Math.max(...values); g.scale(k, k); g.strokeStyle = css("--ink-3"); g.lineWidth = 1.5; g.beginPath();
  values.forEach((v, i) => g.lineTo(i / (values.length - 1) * (w - 2) + 1, h - 2 - (v - lo) / (hi - lo || 1) * (h - 4))); g.stroke(); return cv;
}
