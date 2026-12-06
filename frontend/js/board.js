/* Utilidades de UI: tableros de paletas con animación al cambiar, contadores, barras LED.
   Todo el texto que llega de las APIs se escapa (los avisos externos no son de confianza). */
"use strict";

const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const delayClass = (d) => (d == null ? "" : d >= 15 ? "delay-2" : d >= 5 ? "delay-1" : "delay-0");

const pad = (s, n) => String(s).padStart(n, " ");

/** Renderiza una tabla de paletas. columns: [{key,label,cls,fmt,num}], rows: objetos.
 *  Las celdas cuyo valor cambia respecto al render anterior hacen la animación de "flip". */
function renderBoard(el, columns, rows, opts = {}) {
  const prev = el._prev || {};
  const next = {};
  const rowKey = opts.rowKey || ((r, i) => i);
  let html = "<table><thead><tr>" + columns.map((c) => `<th>${esc(c.label)}</th>`).join("") + "</tr></thead><tbody>";
  if (!rows.length) {
    html += `<tr><td colspan="${columns.length}" class="yl">${esc(opts.empty || "SIN DATOS")}</td></tr>`;
  }
  rows.forEach((r, i) => {
    const k = rowKey(r, i);
    const sel = opts.selected && opts.selected === k ? " selected" : "";
    const click = opts.onClick ? " clickable" : "";
    html += `<tr class="${click}${sel}" data-key="${esc(k)}">`;
    columns.forEach((c) => {
      const raw = c.fmt ? c.fmt(r[c.key], r) : esc(r[c.key] ?? "");
      const id = `${k}|${c.key}`;
      next[id] = raw;
      const changed = prev[id] !== undefined && prev[id] !== raw;
      const cls = [c.cls ? (typeof c.cls === "function" ? c.cls(r[c.key], r) : c.cls) : "", c.num ? "num" : "", changed ? "flip" : ""].join(" ");
      html += `<td class="${cls}">${raw}</td>`;
    });
    html += "</tr>";
  });
  el.innerHTML = html + "</tbody></table>";
  el._prev = next;
  if (opts.onClick) {
    el.querySelectorAll("tr.clickable").forEach((tr) => tr.addEventListener("click", () => opts.onClick(tr.dataset.key)));
  }
}

/** Contador de paletas para KPIs */
function kpiHTML(label, value, sub = "", state = "") {
  const digits = String(value).split("").map((d) => `<span class="digit">${esc(d)}</span>`).join("");
  return `<div class="kpi ${state}"><div class="label">${esc(label)}</div><div class="value">${digits}</div><div class="sub">${esc(sub)}</div></div>`;
}

function renderKpis(el, items) {
  const prev = el._prev || {};
  el.innerHTML = items.map((k) => kpiHTML(k.label, k.value, k.sub, k.state)).join("");
  el.querySelectorAll(".kpi").forEach((node, i) => {
    if (prev[i] !== undefined && prev[i] !== String(items[i].value)) node.querySelectorAll(".digit").forEach((d) => d.classList.add("flip"));
  });
  el._prev = items.map((k) => String(k.value));
}

/** Barras LED horizontales */
function renderBars(el, rows, { label, value, max, color, suffix = "" }) {
  const m = max || Math.max(1, ...rows.map(value));
  el.innerHTML = rows.map((r) => {
    const v = value(r);
    const w = Math.max(2, Math.round((100 * v) / m));
    return `<div class="bar-row"><div class="name">${esc(label(r))}</div>
      <div class="led-bar"><span style="width:${w}%; --c:${color ? color(r) : "var(--amber)"}"></span></div>
      <div class="val">${esc(v)}${esc(suffix)}</div></div>`;
  }).join("") || `<p class="muted">Sin datos todavía.</p>`;
}

/** Markdown mínimo y seguro (se escapa primero) para las respuestas del agente */
function miniMarkdown(text) {
  const lines = esc(text).split("\n");
  let html = "", inList = false;
  for (const line of lines) {
    const m = line.match(/^\s*[-*]\s+(.*)$/) || line.match(/^\s*\d+\.\s+(.*)$/);
    if (m) {
      if (!inList) { html += "<ul>"; inList = true; }
      html += `<li>${inline(m[1])}</li>`;
    } else {
      if (inList) { html += "</ul>"; inList = false; }
      html += line.trim() ? `<div>${inline(line)}</div>` : "<br>";
    }
  }
  if (inList) html += "</ul>";
  return html;
  function inline(s) {
    return s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`(.+?)`/g, '<span class="yl">$1</span>')
      .replace(/\[fuente:\s*([^\]]+)\]/g, '<span class="source-tag">[fuente: $1]</span>');
  }
}

/** Reloj de andén analógico (dibujo genérico) */
function drawClock(canvas) {
  const ctx = canvas.getContext("2d");
  const r = canvas.width / 2;
  const now = new Date();
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.save();
  ctx.translate(r, r);
  ctx.beginPath(); ctx.arc(0, 0, r - 2, 0, 2 * Math.PI); ctx.fillStyle = "#efe6cf"; ctx.fill();
  ctx.lineWidth = 4; ctx.strokeStyle = "#111"; ctx.stroke();
  for (let i = 0; i < 60; i++) {
    const a = (i * Math.PI) / 30;
    ctx.beginPath();
    const inner = i % 5 === 0 ? r - 14 : r - 8;
    ctx.moveTo(Math.sin(a) * inner, -Math.cos(a) * inner);
    ctx.lineTo(Math.sin(a) * (r - 5), -Math.cos(a) * (r - 5));
    ctx.lineWidth = i % 5 === 0 ? 3.5 : 1.2; ctx.strokeStyle = "#111"; ctx.stroke();
  }
  const hand = (ang, len, w, col) => {
    ctx.beginPath(); ctx.moveTo(-Math.sin(ang) * 6, Math.cos(ang) * 6);
    ctx.lineTo(Math.sin(ang) * len, -Math.cos(ang) * len);
    ctx.lineWidth = w; ctx.strokeStyle = col; ctx.lineCap = "butt"; ctx.stroke();
  };
  const s = now.getSeconds(), m = now.getMinutes() + s / 60, h = (now.getHours() % 12) + m / 60;
  hand((h * Math.PI) / 6, r * 0.5, 6, "#111");
  hand((m * Math.PI) / 30, r * 0.78, 4.5, "#111");
  const sa = (s * Math.PI) / 30;
  hand(sa, r * 0.62, 1.8, "#d12a1f");
  ctx.beginPath(); ctx.arc(Math.sin(sa) * r * 0.62, -Math.cos(sa) * r * 0.62, 5, 0, 2 * Math.PI); ctx.fillStyle = "#d12a1f"; ctx.fill();
  ctx.restore();
}

/** Mini gráfico de líneas en canvas (estilo osciloscopio) */
function drawTrend(canvas, series) {
  const ctx = canvas.getContext("2d");
  const W = (canvas.width = canvas.clientWidth || 500), H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#ffffff10"; ctx.lineWidth = 1;
  for (let y = 0; y < H; y += 25) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
  if (!series.length) return;
  const lines = [
    { k: (p) => p.n_delayed, c: "#ffb81c" },
    { k: (p) => p.median_delay * 5, c: "#ff3b30" },
  ];
  const max = Math.max(5, ...series.flatMap((p) => lines.map((l) => l.k(p))));
  lines.forEach((l) => {
    ctx.beginPath();
    series.forEach((p, i) => {
      const x = (i / Math.max(1, series.length - 1)) * (W - 10) + 5;
      const y = H - 8 - (l.k(p) / max) * (H - 20);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.strokeStyle = l.c; ctx.lineWidth = 2; ctx.shadowColor = l.c; ctx.shadowBlur = 6; ctx.stroke(); ctx.shadowBlur = 0;
  });
  ctx.fillStyle = "#8a8574"; ctx.font = "15px VT323";
  ctx.fillText(`máx ${Math.round(max)}`, 6, 14);
}
