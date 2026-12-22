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
  return box;
}

function ticks(lo, hi, count) {
  const raw = (hi - lo) / count, mag = 10 ** Math.floor(Math.log10(raw || 1)), step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || mag, out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

const RIGHT = 68;
/* Candles, volume, support and resistance, and the trade plan on one price axis. */
function candleChart(rows, zones, plan) {
  rows = rows.slice(-130);
  let lo = Math.min(...rows.map(r => r[3])), hi = Math.max(...rows.map(r => r[2]));
  if (plan) { lo = Math.min(lo, plan.stop); hi = Math.max(hi, plan.target); }
  const gap = (hi - lo) * 0.05 || 1; lo -= gap; hi += gap;
  const top = Math.max(...rows.map(r => r[5]), 1), H = 280, foot = 18, vol = 34, body = H - foot - vol;
  const y = v => 4 + (hi - v) / (hi - lo) * (body - 8);
  const slot = w => (w - RIGHT) / rows.length;
  return plot(H, (g, w, h, at) => {
    const s = slot(w), bar = Math.max(1, Math.min(9, s - 2)), edge = w - RIGHT;
    g.fillStyle = css("--ink-3"); g.strokeStyle = css("--line"); g.lineWidth = 1;
    const labels = plan ? [plan.target, plan.stop, plan.entry] : [];
    for (const v of ticks(lo, hi, 5)) {
      const p = Math.round(y(v)) + .5; g.beginPath(); g.moveTo(0, p); g.lineTo(edge, p); g.stroke();
      if (!labels.some(l => Math.abs(y(l) - p) < 14)) g.fillText(fmt(v), edge + 6, p);
    }
    g.setLineDash([2, 4]);
    for (const [list, color] of [[zones?.support, "--up"], [zones?.resistance, "--down"]]) for (const z of (list || []).slice(0, 3)) {
      if (z.price < lo || z.price > hi) continue;
      g.strokeStyle = css(color); g.beginPath(); g.moveTo(0, y(z.price)); g.lineTo(edge, y(z.price)); g.stroke();
    }
    g.setLineDash([]);
    rows.forEach((r, i) => {
      const x = i * s + s / 2, up = r[4] >= r[1];
      g.fillStyle = g.strokeStyle = css(up ? "--up" : "--down");
      g.beginPath(); g.moveTo(x, y(r[2])); g.lineTo(x, y(r[3])); g.stroke();
      const a = y(Math.max(r[1], r[4])), b = y(Math.min(r[1], r[4])); g.fillRect(x - bar / 2, a, bar, Math.max(1, b - a));
      g.fillStyle = css("--flat"); const v = r[5] / top * (vol - 4); g.fillRect(x - bar / 2, h - foot - v, bar, v);
    });
    g.fillStyle = css("--ink-3"); let last = "";
    rows.forEach((r, i) => { const m = r[0].slice(0, 7); if (m !== last && i * s < edge - 30 && i) g.fillText(new Date(r[0]).toLocaleString("en", { month: "short" }), i * s, h - 7); last = m; });
    if (plan) for (const [v, color, ink] of [[plan.target, "--up", "--up-ink"], [plan.stop, "--down", "--down-ink"], [plan.entry, "--ink-2", "--ink"]]) {
      g.strokeStyle = css(color); g.lineWidth = 1.5; g.beginPath(); g.moveTo(edge * .6, y(v)); g.lineTo(edge, y(v)); g.stroke(); g.lineWidth = 1;
      g.fillStyle = css(ink); g.fillText(fmt(v), edge + 6, y(v));
    }
    if (at && at.x < edge) { const i = Math.floor(at.x / s), x = i * s + s / 2; g.strokeStyle = css("--ink-3"); g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h - foot); g.moveTo(0, at.y); g.lineTo(edge, at.y); g.stroke(); }
  }, (at, w) => {
    const r = rows[Math.floor(at.x / slot(w))];
    return r && `${r[0]}\nOpen  ${fmt(r[1])}\nHigh  ${fmt(r[2])}\nLow   ${fmt(r[3])}\nClose ${fmt(r[4])}\nVol   ${short(r[5])}`;
  });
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
