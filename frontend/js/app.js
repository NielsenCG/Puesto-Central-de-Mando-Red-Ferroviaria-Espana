/* Centro de Control Ferroviario IA — lógica de la interfaz */
"use strict";

const API = (p) => fetch(p).then((r) => (r.ok ? r.json() : Promise.reject(r)));
const $ = (id) => document.getElementById(id);
const REFRESH_MS = 15000;
const state = { tab: "general", selectedUnit: null, selectedIncident: null, map: null, layers: {}, summary: null, session: Math.random().toString(36).slice(2) };
const CAUSES = {
  averia_infra: "AVERÍA INFRAESTR.", averia_tren: "AVERÍA MATERIAL", atropello: "ARROLLAMIENTO", robo_cable: "ROBO DE CABLE",
  meteo: "METEOROLOGÍA", obras: "OBRAS", operativa: "OPERATIVA", accesibilidad: "ACCESIBILIDAD", informativa: "INFORMATIVA", otros: "OTROS",
};
const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" }) : "--:--");

/* ---------------------------------------------------------------- pestañas y reloj */
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab-page").forEach((p) => p.classList.toggle("active", p.id === `tab-${b.dataset.tab}`));
  state.tab = b.dataset.tab;
  refreshTab();
  if (state.tab === "general" && state.map) setTimeout(() => state.map.invalidateSize(), 50);
}));

function tick() {
  drawClock($("clock"));
  const d = new Date();
  $("clock-time").textContent = d.toLocaleTimeString("es-ES");
  $("clock-date").textContent = d.toLocaleDateString("es-ES", { weekday: "long", day: "2-digit", month: "long" }).toUpperCase();
}
setInterval(tick, 1000); tick();

function setLamp(id, cls) { const el = $(id); el.classList.remove("on", "warn", "err"); if (cls) el.classList.add(cls); }

/* ---------------------------------------------------------------- mapa */
function initMap() {
  if (!window.L) { $("map").innerHTML = '<p class="muted">Mapa no disponible sin conexión a internet.</p>'; return; }
  const map = L.map("map", { zoomControl: true, attributionControl: true, scrollWheelZoom: "center", minZoom: 5, maxBounds: [[33, -14], [46, 7]], maxBoundsViscosity: 0.8 }).setView([40.2, -3.7], 6);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 12, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);
  state.map = map;
  state.layers.trains = L.layerGroup().addTo(map);
  state.layers.incidents = L.layerGroup().addTo(map);
  ["f-cerc", "f-ld", "f-onlydelay"].forEach((id) => $(id).addEventListener("change", loadTrains));
}

async function loadTrains() {
  if (!state.map) return;
  const data = await API("/api/trains");
  const showC = $("f-cerc").checked, showLD = $("f-ld").checked, onlyD = $("f-onlydelay").checked;
  state.layers.trains.clearLayers();
  for (const t of data.trains) {
    if (t.group === "cercanias" ? !showC : !showLD) continue;
    if (onlyD && t.delay_min < 5) continue;
    const col = t.delay_min >= 15 ? "#ff3b30" : t.delay_min >= 5 ? "#ffb81c" : "#3ddc84";
    const m = L.circleMarker([t.lat, t.lon], {
      radius: t.group === "cercanias" ? 3.5 : 5.5, color: "#000", weight: 1, fillColor: col, fillOpacity: 0.95,
    });
    m.bindPopup(`<b>${esc(t.product)} ${esc(t.train_id)}</b><br>${esc(t.origin || "?")} → ${esc(t.destination || "?")}<br>
      Retraso: <b class="${delayClass(t.delay_min)}">${esc(t.delay_min)} min</b>${t.delay_type ? ` (${esc(t.delay_type)})` : ""}<br>
      Próxima: ${esc(t.next_station || "-")} ${esc(t.next_arrival || "")}<br>Zona: ${esc(t.zone)}<br>
      Unidades: ${esc((t.units || []).join(", ") || "n/d")}`);
    m.addTo(state.layers.trains);
  }
}

async function loadIncidentsLayer(incidents) {
  if (!state.map) return;
  state.layers.incidents.clearLayers();
  for (const i of incidents) {
    if (i.lat == null || !["averia_infra", "averia_tren", "atropello", "robo_cable", "meteo", "obras", "operativa", "otros"].includes(i.cause)) continue;
    const icon = L.divIcon({ className: `inc-icon sev${i.severity}`, iconSize: [0, 0] });
    L.marker([i.lat, i.lon], { icon }).bindPopup(`<b>${esc(i.title)}</b><br>${esc(CAUSES[i.cause] || i.cause)} · sev ${esc(i.severity)}<br>${esc(i.text.slice(0, 220))}`)
      .addTo(state.layers.incidents);
  }
}

/* ---------------------------------------------------------------- panel general */
async function loadGeneral() {
  const s = await API("/api/network/summary");
  state.summary = s;
  $("mode-tag").textContent = s.mode === "demo" ? "MODO DEMO · SIMULADO" : "EN VIVO";
  $("mode-tag").classList.toggle("demo", s.mode === "demo");
  $("attribution").textContent = s.attribution || "";
  const okSources = Object.values(s.sources || {}).filter((x) => x.ok).length;
  setLamp("lamp-data", okSources === Object.keys(s.sources || {}).length ? "on" : okSources ? "warn" : "err");
  setLamp("lamp-alert", s.incidents_severe > 0 || s.alerts_open > 10 ? "err" : s.alerts_open > 0 ? "warn" : "on");
  renderKpis($("kpis"), [
    { label: "TRENES EN CIRCULACIÓN", value: s.trains, sub: `datos ${hhmm(s.ts)}` },
    { label: "CON RETRASO ≥5'", value: s.delayed_5, sub: `≥15': ${s.delayed_15}`, state: s.delayed_15 > 10 ? "bad" : "" },
    { label: "PUNTUALIDAD %", value: Math.round(s.on_time_pct), sub: `mediana ${s.median_delay}' · p90 ${s.p90_delay}'`, state: s.on_time_pct >= 85 ? "good" : s.on_time_pct < 70 ? "bad" : "" },
    { label: "INCIDENCIAS ACTIVAS", value: s.incidents_active, sub: `${s.incidents_severe} graves`, state: s.incidents_severe ? "bad" : "" },
    { label: "ALERTAS ABIERTAS", value: s.alerts_open, sub: "centinela", state: s.alerts_open > 10 ? "bad" : "" },
    { label: "PROPAGADOS / PUNTUALES", value: `${s.delays_propagated}/${s.delays_isolated}`, sub: "tipo de retraso" },
  ]);

  const tr = await API("/api/trains?min_delay=5&limit=14");
  renderBoard($("board-delays"), [
    { key: "next_arrival", label: "HORA", cls: "yl", fmt: (v) => esc(v || "--:--") },
    { key: "product", label: "TREN", fmt: (v, r) => esc(`${(v || "").slice(0, 10).toUpperCase()} ${r.train_id}`) },
    { key: "destination", label: "DESTINO", fmt: (v) => esc((v || "-").toUpperCase().slice(0, 20)) },
    { key: "delay_min", label: "RETRASO", num: true, cls: (v) => delayClass(v), fmt: (v) => esc(`+${v}'`) },
    { key: "delay_type", label: "TIPO", fmt: (v) => (v ? `<span class="pill ${esc(v)}">${esc(v.toUpperCase())}</span>` : "") },
  ], tr.trains, { rowKey: (r) => r.train_id, empty: "TODOS LOS TRENES EN HORA" });

  const al = await API("/api/alerts");
  $("alert-count").textContent = al.alerts.length;
  $("alerts-list").innerHTML = al.alerts.slice(0, 30).map((a) => `
    <div class="item sev${a.severity}"><div class="t">${esc(a.title)}</div>
      <div class="d">${esc(a.explanation || a.detail)}</div>
      ${a.recommended_procedure ? `<div class="p">▶ ${esc(a.recommended_procedure)}</div>` : ""}
      <div class="meta">${esc(a.kind.replace(/_/g, " ").toUpperCase())} · ${esc(a.zone)} · ${hhmm(a.ts)}</div></div>`).join("")
    || '<p class="muted">Sin alertas abiertas.</p>';
  $("ticker").textContent = al.alerts.length
    ? al.alerts.slice(0, 12).map((a) => `▲ ${a.title.toUpperCase()}`).join("     ·     ")
    : "CIRCULACIÓN SIN ALERTAS RELEVANTES EN ESTE MOMENTO";

  const rk = await API("/api/rankings");
  renderBars($("zones-bars"), rk.zones.slice(0, 9), {
    label: (r) => `${r.zone}`, value: (r) => r.incidence_index, max: 100,
    color: (r) => (r.incidence_index >= 66 ? "var(--red)" : r.incidence_index >= 33 ? "var(--orange)" : "var(--amber)"),
  });
  renderBoard($("products-board"), [
    { key: "label", label: "PRODUCTO", cls: "yl", fmt: (v) => esc(v.toUpperCase()) },
    { key: "trains", label: "TRENES", num: true },
    { key: "on_time_pct", label: "% PUNTUAL", num: true, cls: (v) => (v >= 85 ? "delay-0" : v >= 70 ? "delay-1" : "delay-2") },
    { key: "avg_delay", label: "MEDIA'", num: true },
    { key: "max_delay", label: "MÁX'", num: true, cls: (v) => delayClass(v) },
  ], rk.products, { rowKey: (r) => r.group });

  const h = await API("/api/history?hours=8");
  drawTrend($("trend-chart"), h.snapshots);

  const incs = await API("/api/incidents?operational_only=true");
  loadIncidentsLayer(incs.incidents);
  loadTrains();
}

/* ---------------------------------------------------------------- material rodante */
async function loadMaterial() {
  const q = $("unit-search").value.trim();
  const units = await API(`/api/units?limit=60${q ? `&q=${encodeURIComponent(q)}` : ""}`);
  renderBoard($("board-units"), [
    { key: "unit", label: "UNIDAD", cls: "yl" },
    { key: "series", label: "SERIE" },
    { key: "current_train", label: "TREN", fmt: (v, r) => esc(v ? `${(r.product || "").slice(0, 8).toUpperCase()} ${v}` : "FUERA DE SERVICIO") },
    { key: "last_zone", label: "ZONA", fmt: (v) => esc((v || "-").toUpperCase()) },
    { key: "current_delay", label: "RETRASO", num: true, cls: (v) => delayClass(v), fmt: (v) => (v == null ? "-" : esc(`+${v}'`)) },
    { key: "n_obs", label: "OBS", num: true },
  ], units.units, { rowKey: (r) => r.unit, onClick: selectUnit, selected: state.selectedUnit });

  const rk = await API("/api/rankings");
  renderBoard($("board-unit-ranking"), [
    { key: "unit", label: "UNIDAD", cls: "yl" },
    { key: "series", label: "SERIE" },
    { key: "events", label: "EVENTOS", num: true, cls: "delay-2" },
    { key: "reported", label: "AVERÍAS", num: true },
    { key: "avg_jump", label: "SALTO MEDIO'", num: true },
    { key: "events_per_100h", label: "EV/100H", num: true },
    { key: "last_zone", label: "ÚLT. ZONA", fmt: (v) => esc((v || "-").toUpperCase()) },
  ], rk.units.slice(0, 15), { rowKey: (r) => r.unit, onClick: selectUnit, empty: "SIN EVENTOS REGISTRADOS AÚN" });

  renderBars($("series-bars"), rk.series.slice(0, 16), {
    label: (r) => `S-${r.series} (${r.units_seen} ud.)`, value: (r) => r.events_per_100h,
    color: (r) => (r.events_per_100h > 20 ? "var(--red)" : r.events_per_100h > 8 ? "var(--orange)" : "var(--green)"),
  });

  const pr = await API("/api/predictions");
  renderBoard($("board-failures"), [
    { key: "unit", label: "UNIDAD", cls: "yl" },
    { key: "series", label: "SERIE" },
    { key: "probability_event_4h", label: "PROB.", num: true, fmt: (v) => esc(`${Math.round(v * 100)}%`) },
    { key: "risk_level", label: "RIESGO", fmt: (v) => `<span class="pill ${esc(v)}">${esc(v)}</span>` },
    { key: "relative_to_series", label: "×SERIE", num: true, fmt: (v) => esc(v == null ? "-" : `×${v}`) },
    { key: "events_24h", label: "EV 24H", num: true },
    { key: "last_train", label: "ÚLT. TREN" },
  ], pr.failures.slice(0, 15), { rowKey: (r) => r.unit, onClick: selectUnit });
  const first = state.selectedUnit || (pr.failures[0] && pr.failures[0].unit) || (units.units[0] && units.units[0].unit);
  if (first) selectUnit(first, true);
}

async function selectUnit(unit, silent) {
  state.selectedUnit = unit;
  let d;
  try { d = await API(`/api/units/${encodeURIComponent(unit)}`); } catch { if (!silent) $("unit-detail").innerHTML = '<p class="muted">Unidad no encontrada.</p>'; return; }
  const cur = d.current_train;
  const r = d.risk || {};
  $("unit-detail").innerHTML = `
    <div class="big">UNIDAD ${esc(d.unit)} · SERIE ${esc(d.series)}</div>
    <h3>SITUACIÓN</h3>
    ${cur ? `<div>En servicio como <b>${esc(cur.product)} ${esc(cur.train_id)}</b> ${esc(cur.origin || "")} → ${esc(cur.destination || "")}</div>
      <div>Zona ${esc(cur.zone)} · retraso <span class="${delayClass(cur.delay_min)}">${esc(cur.delay_min)} min</span> · próxima ${esc(cur.next_station || "-")}</div>`
      : `<div>Fuera de servicio. Último tren ${esc(d.last_train)} (${esc(d.last_zone)}) a las ${hhmm(d.last_seen)}</div>`}
    <div>Observaciones: ${esc(d.n_obs)} · retraso medio ${esc((d.sum_delay / Math.max(1, d.n_obs)).toFixed(1))} min</div>
    <h3>RIESGO DE AVERÍA (4 H DE SERVICIO)</h3>
    <div><span class="pill ${esc(r.risk_level || "BAJO")}">${esc(r.risk_level || "n/d")}</span>
      ${esc(Math.round((r.probability_event_4h || 0) * 100))}% · ${esc(r.rate_per_100h ?? "-")} ev/100h frente a ${esc(r.series_rate_per_100h ?? "-")} de su serie</div>
    <h3>EVENTOS REGISTRADOS (${esc(d.events.length)})</h3>
    <ul>${d.events.slice(0, 12).map((e) => `<li>${hhmm(e.ts)} · ${esc(e.kind.replace("_", " "))} · tren ${esc(e.train_id)} · ${esc(e.detail)} · ${esc(e.zone)}</li>`).join("") || "<li>Ninguno</li>"}</ul>`;
  loadMaterialSelection();
}
function loadMaterialSelection() {
  document.querySelectorAll("#board-units tr").forEach((tr) => tr.classList.toggle("selected", tr.dataset.key === state.selectedUnit));
}
let searchTimer;
$("unit-search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadMaterial, 350); });

/* ---------------------------------------------------------------- incidencias y predicción */
const FACTOR_LABELS = {
  delay: "retraso actual", trend: "tendencia", alta_vel: "alta vel.", media_dist: "media dist.", cercanias: "cercanías",
  inc_cerca: "incidencia cerca", inc_sev: "gravedad inc.", meteo: "meteo", zona_retraso: "zona congestionada",
  unidad_eventos: "historial unidad", hora_punta: "hora punta",
};
async function loadIncidents() {
  const all = $("inc-all").checked;
  const data = await API(`/api/incidents?operational_only=${!all}`);
  $("incidents-list").innerHTML = data.incidents.map((i) => `
    <div class="item clickable sev${i.severity} ${state.selectedIncident === i.id ? "selected" : ""}" data-id="${esc(i.id)}">
      <div class="t">${esc(i.title)}</div>
      <div class="d">${esc(i.text.slice(0, 200))}${i.text.length > 200 ? "…" : ""}</div>
      <div class="meta">${esc(CAUSES[i.cause] || i.cause)} · SEV ${esc(i.severity)} · ${esc(i.zone)} · ${esc(i.source)}</div></div>`).join("")
    || '<p class="muted">No hay incidencias activas.</p>';
  $("incidents-list").querySelectorAll(".item").forEach((n) => n.addEventListener("click", () => analyzeIncident(n.dataset.id)));
  if (!state.selectedIncident && data.incidents.length && data.incidents[0].severity >= 2) analyzeIncident(data.incidents[0].id);

  const pr = await API("/api/predictions");
  const m = pr.model;
  $("model-status").textContent = `modelo ${m.mode}${m.auc ? ` · AUC ${m.auc}` : ""}${m.n_train ? ` · n=${m.n_train}` : ""}`;
  renderBoard($("board-pred"), [
    { key: "train_id", label: "TREN", cls: "yl", fmt: (v, r) => esc(`${(r.product || "").slice(0, 9).toUpperCase()} ${v}`) },
    { key: "zone", label: "ZONA", fmt: (v) => esc(v.toUpperCase()) },
    { key: "current_delay", label: "AHORA", num: true, cls: (v) => delayClass(v), fmt: (v) => esc(`+${v}'`) },
    { key: "probability_severe_30min", label: "P(≥15')", num: true, cls: (v) => (v >= 0.6 ? "delay-2" : v >= 0.3 ? "delay-1" : "delay-0"), fmt: (v) => esc(`${Math.round(v * 100)}%`) },
    { key: "drivers", label: "FACTORES", fmt: (v) => esc((v || []).slice(0, 2).map((d) => FACTOR_LABELS[d[0]] || d[0]).join(" + ").toUpperCase()) },
  ], pr.delays.slice(0, 14), { rowKey: (r) => r.train_id });
  renderBoard($("board-zone-forecast"), [
    { key: "zone", label: "ZONA", cls: "yl", fmt: (v) => esc(v.toUpperCase()) },
    { key: "trains", label: "TRENES", num: true },
    { key: "delayed_now", label: "RETRAS. AHORA", num: true },
    { key: "forecast_delayed_1h", label: "PREVISIÓN 1H", num: true, cls: "yl" },
    { key: "direction", label: "TENDENCIA", cls: (v) => (v.includes("empeora") ? "delay-2" : v.includes("mejora") ? "delay-0" : "") },
  ], pr.zones.slice(0, 12), { rowKey: (r) => r.zone });

  const causes = {};
  data.incidents.forEach((i) => { causes[i.cause] = (causes[i.cause] || 0) + 1; });
  renderBoard($("causes-board"), [
    { key: "cause", label: "CAUSA", cls: "yl", fmt: (v) => esc(CAUSES[v] || v) },
    { key: "n", label: "ACTIVAS", num: true },
    { key: "delay", label: "RETRASO BASE'", num: true },
    { key: "duration", label: "DURACIÓN TÍPICA'", num: true },
    { key: "source", label: "CALIBRACIÓN" },
    { key: "n_hist", label: "N HIST.", num: true },
  ], Object.entries(pr.impact_profiles).filter(([c]) => !["accesibilidad", "informativa"].includes(c))
    .map(([c, p]) => ({ cause: c, n: causes[c] || 0, ...p })).sort((a, b) => b.n - a.n), { rowKey: (r) => r.cause });
}
$("inc-all").addEventListener("change", loadIncidents);

async function analyzeIncident(id) {
  state.selectedIncident = id;
  document.querySelectorAll("#incidents-list .item").forEach((n) => n.classList.toggle("selected", n.dataset.id === id));
  $("incident-analysis").innerHTML = '<p class="muted cursor">Analizando</p>';
  let a;
  try { a = await API(`/api/incidents/${encodeURIComponent(id)}/analysis`); } catch { $("incident-analysis").innerHTML = '<p class="muted">Incidencia ya no activa.</p>'; return; }
  const inc = a.incident, ex = a.explanation, im = a.impact, s = im.summary || {};
  $("incident-analysis").innerHTML = `
    <div class="big">${esc(inc.title)}</div>
    <div class="meta">${esc(inc.source)} · zona ${esc(inc.zone)} · severidad ${esc(inc.severity)} · líneas ${esc(inc.lines.join(", ") || "n/d")}</div>
    <h3>¿POR QUÉ HA OCURRIDO? · CAUSA PROBABLE</h3>
    <div><b class="yl">${esc(ex.probable_cause_label)}</b> — confianza <span class="pill ${ex.confidence === "alta" ? "BAJO" : ex.confidence === "media" ? "MEDIO" : "ALTO"}">${esc(ex.confidence.toUpperCase())}</span></div>
    <ul>${ex.evidence.map((e) => `<li>${esc(e)}</li>`).join("") || "<li>Sin evidencias adicionales.</li>"}</ul>
    <h3>ESTIMACIÓN PARA EL RESTO DE TRENES</h3>
    ${ex.operational ? `<div><span class="big">${esc(s.trains_at_risk ?? 0)}</span> trenes en riesgo ·
      <span class="big">~${esc(s.delay_minutes_total ?? 0)}'</span> de retraso acumulado esperado ·
      resolución prevista en <b>${esc(im.expected_remaining_min ?? "?")} min</b></div>
      <div class="meta">Modelo: retraso base ${esc(im.model?.base_delay_min)}' · duración ${esc(im.model?.expected_duration_min)}' · radio ${esc(im.model?.radius_km)} km · ${esc(im.model?.calibration)}</div>
      <div class="board compact"><table><thead><tr><th>TREN</th><th>DIST.</th><th>SE ACERCA</th><th>PROB.</th><th>+RETRASO</th><th>TOTAL EST.</th></tr></thead><tbody>
      ${(im.affected || []).slice(0, 12).map((t) => `<tr><td class="yl">${esc(t.product.slice(0, 9).toUpperCase())} ${esc(t.train_id)}</td>
        <td class="num">${esc(t.distance_km)} km</td><td>${t.approaching == null ? "?" : t.approaching ? "SÍ" : "NO"}</td>
        <td class="num">${esc(Math.round(t.probability * 100))}%</td><td class="num delay-1">+${esc(t.estimated_extra_delay_min)}'</td>
        <td class="num ${delayClass(t.estimated_total_delay_min)}">${esc(t.estimated_total_delay_min)}'</td></tr>`).join("") || '<tr><td colspan="6">Sin trenes en el radio de afección.</td></tr>'}
      </tbody></table></div>` : "<div>Esta incidencia no afecta a la circulación (accesibilidad/aviso).</div>"}
    <h3>PROTOCOLO APLICABLE (RAG)</h3>
    ${(a.procedures || []).map((p) => `<div><b>${esc(p.doc_title)} › ${esc(p.section)}</b> <span class="source-tag">[fuente: ${esc(p.id)}]</span>
      <div class="d">${esc(p.text.slice(0, 420))}…</div></div>`).join("") || "<div>Sin documento aplicable.</div>"}
    <h3>TEXTO ORIGINAL DEL AVISO</h3><div class="d">${esc(inc.text)}</div>`;
}

/* ---------------------------------------------------------------- consulta (chat) */
const SUGGESTIONS = [
  "¿Cómo está la red ahora mismo?",
  "Analiza la incidencia más grave: ¿por qué ha ocurrido y a qué trenes afectará?",
  "¿Qué trenes tienen más riesgo de superar 15 minutos de retraso?",
  "¿Qué unidades de material rodante tienen más riesgo de avería?",
  "¿Qué zonas tienen mayor incidencia y por qué?",
  "Trenes con más de 15 min de retraso en Madrid",
  "¿Qué protocolo aplica ante un arrollamiento?",
  "¿Qué derechos tienen los viajeros con 90 minutos de retraso?",
  "¿Los retrasos actuales son puntuales o se están propagando?",
];
$("suggestions").innerHTML = SUGGESTIONS.map((s) => `<button type="button">${esc(s)}</button>`).join("");
$("suggestions").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { $("chat-input").value = b.textContent; $("chat-form").requestSubmit(); }));

function addMsg(kind, who, html, meta = "") {
  const div = document.createElement("div");
  div.className = `msg ${kind}`;
  div.innerHTML = `<div class="who">${esc(who)}</div><div class="body">${html}</div>${meta ? `<div class="meta">${meta}</div>` : ""}`;
  $("chat-log").appendChild(div);
  $("chat-log").scrollTop = $("chat-log").scrollHeight;
  return div;
}
addMsg("bot", "CENTRO DE CONTROL", miniMarkdown("Terminal operativo. Pregunta por el estado de la red, retrasos, incidencias, material rodante, predicciones o protocolos de actuación."));

$("chat-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const q = $("chat-input").value.trim();
  if (!q) return;
  $("chat-input").value = "";
  addMsg("user", "OPERADOR", esc(q));
  const wait = addMsg("bot", "AGENTE", '<span class="cursor">Consultando la red</span>');
  const btn = ev.submitter || document.querySelector("#chat-form button");
  btn.disabled = true;
  try {
    const r = await fetch("/api/agent/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q, session_id: state.session }) });
    const a = await r.json();
    if (!r.ok) throw new Error(a.detail || r.status);
    wait.remove();
    const tools = (a.tools_used || []).map((t) => `${t.name}${t.ok ? "" : "✗"}`).join(", ");
    const meta = [
      `<b>motor</b> ${esc(a.engine)}${a.model ? ` (${esc(a.model)})` : ""}`, `<b>t</b> ${esc(a.latency_s)} s`,
      tools ? `<b>herramientas</b> ${esc(tools)}` : "", a.sources?.length ? `<b>fuentes</b> ${esc(a.sources.join(", "))}` : "",
      ...(a.notes || []).map((n) => `<b>guardrail</b> ${esc(n)}`),
    ].filter(Boolean).join(" · ");
    addMsg(a.blocked ? "blocked" : "bot", a.blocked ? "GUARDRAIL" : "AGENTE", miniMarkdown(a.answer), meta);
  } catch (e) {
    wait.remove();
    addMsg("blocked", "ERROR", esc(`No se pudo completar la consulta: ${e.message || e}`));
  } finally { btn.disabled = false; $("chat-input").focus(); }
});

async function loadDocs() {
  const d = await API("/api/rag/documents");
  $("docs-list").innerHTML = d.documents.map((x) => `<div class="item"><div class="t">${esc(x.title)}</div><div class="meta">${esc(x.doc)} · ${x.sections.length} secciones</div></div>`).join("");
}

/* ---------------------------------------------------------------- monitorización */
const fmtDict = (o) => Object.entries(o || {}).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(" · ") || "-";
async function loadMonitor() {
  const m = await API("/api/monitoring/summary");
  setLamp("lamp-ai", m.engine === "claude" ? "on" : "warn");
  $("engine-tag").textContent = m.engine === "claude" ? `MOTOR: CLAUDE (${m.llm_model})` : "MOTOR: DETERMINISTA (sin clave de API)";
  if (state.tab !== "monitor") return;
  const llmCalls = Object.values(m.llm.calls).reduce((a, b) => a + b, 0);
  renderKpis($("mon-kpis"), [
    { label: "PETICIONES HTTP", value: m.http.total, sub: `${m.http.last_minute}/min` },
    { label: "LATENCIA P95 MS", value: Math.round(m.http.p95_ms), sub: `p50 ${Math.round(m.http.p50_ms)} ms` },
    { label: "TASA ERROR 5XX %", value: (m.http.error_rate * 100).toFixed(1), state: m.http.error_rate > 0.01 ? "bad" : "good" },
    { label: "LLAMADAS LLM", value: llmCalls, sub: `p95 ${m.llm.p95_s}s` },
    { label: "TOKENS", value: (m.llm.tokens.input || 0) + (m.llm.tokens.output || 0), sub: `coste ~$${m.llm.cost_usd_est}` },
    { label: "CICLOS INGESTA", value: m.cycles, sub: `último ${m.last_cycle_s}s · ${m.mode}` },
  ]);
  renderBoard($("board-ingest"), [
    { key: "src", label: "FUENTE", cls: "yl" },
    { key: "last_status", label: "ESTADO", cls: (v) => (v === "ok" ? "delay-0" : "delay-2"), fmt: (v) => esc((v || "-").toUpperCase()) },
    { key: "runs", label: "EJEC.", num: true },
    { key: "errors", label: "ERR.", num: true, cls: (v) => (v ? "delay-2" : "") },
    { key: "last_latency_s", label: "LAT. S", num: true },
    { key: "last_items", label: "ELEM.", num: true },
    { key: "age_s", label: "EDAD S", num: true, cls: (v) => (v > 300 ? "delay-2" : v > 120 ? "delay-1" : "delay-0") },
  ], Object.entries(m.ingest).map(([src, v]) => ({ src, ...v })), { rowKey: (r) => r.src });
  renderBoard($("board-llm"), [{ key: "k", label: "MÉTRICA", cls: "yl" }, { key: "v", label: "VALOR" }], [
    { k: "MOTOR", v: m.engine }, { k: "MODELO", v: m.llm_model || "-" },
    { k: "LLAMADAS", v: fmtDict(m.llm.calls) }, { k: "TOKENS", v: fmtDict(m.llm.tokens) },
    { k: "COSTE ESTIMADO", v: `$${m.llm.cost_usd_est}` }, { k: "RESPUESTAS", v: fmtDict(m.agent.answers) },
    { k: "MODELO RETRASOS", v: `${m.model.mode} · AUC ${m.model.auc ?? "-"} · n=${m.model.n_train}` },
    { k: "ALMACÉN", v: `${m.store.train_obs} obs · ${m.store.unit_events} eventos · ${m.store.incidents} incid.` },
  ], { rowKey: (r) => r.k });
  renderBoard($("board-tools"), [{ key: "k", label: "HERRAMIENTA / GUARDRAIL", cls: "yl" }, { key: "v", label: "N", num: true }],
    [...Object.entries(m.agent.tool_calls).map(([k, v]) => ({ k: `⚙ ${k}`, v })), ...Object.entries(m.agent.guardrails).map(([k, v]) => ({ k: `⛔ ${k}`, v }))],
    { rowKey: (r) => r.k, empty: "SIN ACTIVIDAD TODAVÍA" });
  $("errors-list").innerHTML = m.recent_errors.slice().reverse().map((e) => `<div class="item sev3"><div class="t">${esc(e.where)}</div><div class="d">${esc(e.error)}</div><div class="meta">${new Date(e.ts * 1000).toLocaleTimeString("es-ES")}</div></div>`).join("") || '<p class="muted">Sin errores.</p>';
  $("lnk-grafana").href = m.grafana_url; $("lnk-prom").href = m.prometheus_url;
}

/* ---------------------------------------------------------------- ciclo */
async function refreshTab() {
  try {
    if (state.tab === "general") await loadGeneral();
    else if (state.tab === "material") await loadMaterial();
    else if (state.tab === "incidencias") await loadIncidents();
    else if (state.tab === "consulta") await loadDocs();
    await loadMonitor();
  } catch (e) {
    if (e && e.status === 503) { $("ticker").textContent = "PRIMER CICLO DE INGESTA EN CURSO · ESPERE UNOS SEGUNDOS…"; setLamp("lamp-data", "warn"); }
    else console.error(e);
  }
}
async function waitReady() {
  // Evita peticiones que devolverian 503 mientras el primer ciclo de ingesta esta en curso.
  for (;;) {
    try { const h = await API("/api/health"); if (h.status === "ok") return; } catch { /* servidor arrancando */ }
    $("ticker").textContent = "PRIMER CICLO DE INGESTA EN CURSO · ESPERE UNOS SEGUNDOS…"; setLamp("lamp-data", "warn");
    await new Promise((done) => setTimeout(done, 2000));
  }
}
initMap();
waitReady().then(() => { refreshTab(); setInterval(refreshTab, REFRESH_MS); });
