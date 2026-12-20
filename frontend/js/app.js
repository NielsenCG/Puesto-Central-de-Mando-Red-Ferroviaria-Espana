// Funcionamiento de la pantalla. Usamos una sola conexión a /api/stream que recibe dos eventos:
// positions llega cada 10 segundos con las posiciones de los trenes y los mueve en el mapa
// cycle llega cada 60 segundos cuando hay datos nuevos y recarga la pestaña que está abierta

const $ = id => document.getElementById(id);

const CAUSAS = {
  averia_infra: 'AVERÍA INFRAESTR.', averia_tren: 'AVERÍA MATERIAL', atropello: 'ARROLLAMIENTO', robo_cable: 'ROBO DE CABLE', meteo: 'METEOROLOGÍA',
  obras: 'OBRAS', operativa: 'OPERATIVA', accesibilidad: 'ACCESIBILIDAD', informativa: 'INFORMATIVA', otros: 'OTROS',
};
const NO_AFECTAN = ['accesibilidad', 'informativa'];
const FACTORES = {
  delay: 'retraso actual', trend: 'tendencia', alta_vel: 'alta vel.', media_dist: 'media dist.', cercanias: 'cercanías', inc_cerca: 'incidencia cerca',
  inc_sev: 'gravedad inc.', meteo: 'meteo', zona_retraso: 'zona congestionada', unidad_eventos: 'historial unidad', hora_punta: 'hora punta',
};
const CONSULTAS = [
  '¿Cómo está la red ahora mismo?',
  'Analiza la incidencia más grave: ¿por qué ha ocurrido y a qué trenes afectará?',
  '¿Qué trenes tienen más riesgo de superar 15 minutos de retraso?',
  '¿Qué unidades de material rodante tienen más riesgo de avería?',
  '¿Qué zonas tienen mayor incidencia y por qué?',
  'Trenes con más de 15 min de retraso en Madrid',
  '¿Qué protocolo aplica ante un arrollamiento?',
  '¿Qué derechos tienen los viajeros con 90 minutos de retraso?',
  '¿Los retrasos actuales son puntuales o se están propagando?',
];
const SESION = Math.random().toString(36).slice(2);

let pestana = 'general';
let unidadElegida = null;
let incidenciaElegida = null;
let rotulo = '';

async function api(ruta) {
  // Ponemos un límite de tiempo, si una petición no termina la pantalla dejaría de actualizarse
  const r = await fetch(ruta, { signal: AbortSignal.timeout(30000) });
  if (!r.ok) throw new Error(`${ruta}: ${r.status}`);
  return r.json();
}

// Cabecera
function ponerHora() {
  const d = new Date();
  dibujarReloj($('clock'));
  $('clock-time').textContent = d.toLocaleTimeString('es-ES');
  $('clock-date').textContent = d.toLocaleDateString('es-ES', { weekday: 'long', day: '2-digit', month: 'long' }).toUpperCase();
}

function piloto(id, color) {
  $(id).className = `lamp ${color}`;
}

function pintarCabecera(s, motor) {
  const demo = s.mode === 'demo', claude = motor === 'claude';
  const fuentes = Object.values(s.sources || {}), bien = fuentes.filter(f => f.ok).length;
  $('mode-tag').textContent = demo ? 'SIMULACIÓN' : 'TIEMPO REAL';
  $('attribution').textContent = s.attribution || '';
  $('engine-tag').textContent = claude ? 'Claude' : 'reglas, sin clave de API';
  piloto('mode-tag', demo ? 'demo' : 'live');
  piloto('lamp-data', bien === fuentes.length ? 'on' : bien ? 'warn' : 'err');
  piloto('lamp-alert', s.incidents_severe > 0 || s.alerts_open > 10 ? 'err' : s.alerts_open > 0 ? 'warn' : 'on');
  piloto('lamp-ai', claude ? 'on' : 'warn');
}

// Mapa
let mapa, capaTrenes, capaIncidencias, incidenciasPintadas;
// Guarda de cada tren { punto, desde, hasta, retraso, grupo }
const trenes = {};
// Cuándo ha empezado el último movimiento y cuánto dura
let salida = 0, duracion = 0;

const colorRetraso = min => min >= 15 ? '#e5483b' : min >= 5 ? '#f0ad24' : '#79cf6b';

function iniciarMapa() {
  if (!window.L) { $('map').innerHTML = '<p class="muted">Mapa no disponible sin conexión a internet.</p>'; return; }
  mapa = L.map('map', { preferCanvas: true, scrollWheelZoom: 'center', minZoom: 5, maxBounds: [[33, -14], [46, 7]], maxBoundsViscosity: 0.8 })
    .setView([40.2, -3.7], 6);
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 12, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(mapa);
  capaTrenes = L.layerGroup().addTo(mapa);
  capaIncidencias = L.layerGroup().addTo(mapa);
  for (const id of ['f-cerc', 'f-ld', 'f-onlydelay']) $(id).onchange = filtrarTrenes;
  new ResizeObserver(() => mapa.invalidateSize()).observe($('map'));
  setInterval(moverTrenes, 50);
}

function filtrarTrenes() {
  for (const t of Object.values(trenes)) {
    const seVe = $(t.grupo === 'cercanias' ? 'f-cerc' : 'f-ld').checked && (t.retraso >= 5 || !$('f-onlydelay').checked);
    if (seVe) capaTrenes.addLayer(t.punto);
    else capaTrenes.removeLayer(t.punto);
  }
}

function posicion(t) {
  const k = duracion ? Math.min(1, (performance.now() - salida) / duracion) : 1;
  return [t.desde[0] + (t.hasta[0] - t.desde[0]) * k, t.desde[1] + (t.hasta[1] - t.desde[1]) * k];
}

function moverTrenes() {
  if (!duracion) return;
  for (const t of Object.values(trenes)) {
    if (t.desde[0] !== t.hasta[0] || t.desde[1] !== t.hasta[1]) t.punto.setLatLng(posicion(t));
  }
  if (performance.now() - salida >= duracion) duracion = 0;
}

// Mueve cada tren desde donde está hasta la nueva posición, tarda lo mismo que tardan en llegar los datos
function recibirPosiciones(datos) {
  if (!mapa) return;
  const vistos = new Set();
  for (const [id, lat, lon, retraso, grupo] of datos.trains) {
    vistos.add(id);
    const t = trenes[id];
    if (t) {
      t.desde = posicion(t);
      t.hasta = [lat, lon];
      if (t.retraso !== retraso) t.punto.setStyle({ fillColor: colorRetraso(retraso) });
      t.retraso = retraso;
    } else {
      const punto = L.circleMarker([lat, lon], {
        radius: grupo === 'cercanias' ? 3.5 : 5.5, color: '#000', weight: 1, fillColor: colorRetraso(retraso), fillOpacity: 0.95,
      });
      punto.bindPopup('').on('popupopen', () => fichaTren(id, punto));
      trenes[id] = { punto, desde: [lat, lon], hasta: [lat, lon], retraso, grupo };
    }
  }
  for (const id of Object.keys(trenes)) {
    if (vistos.has(id)) continue;
    capaTrenes.removeLayer(trenes[id].punto);
    delete trenes[id];
  }
  filtrarTrenes();
  const hueco = salida ? performance.now() - salida : (datos.interval_s || 10) * 1000;
  duracion = Math.min(Math.max(hueco, 2000), 45000);
  salida = performance.now();
}

async function fichaTren(id, punto) {
  punto.setPopupContent(`<b>${esc(id)}</b><br><span class="muted">cargando…</span>`);
  try {
    const t = await api(`/api/trains/${encodeURIComponent(id)}`);
    const tipo = t.delay_type ? ` (${t.delay_type === 'propagado' ? 'propagado' : 'aislado'})` : '';
    punto.setPopupContent(`<b>${esc(t.product)} ${esc(t.train_id)}</b><br>${esc(t.origin || '?')} → ${esc(t.destination || '?')}<br>
      Retraso: <b class="${claseRetraso(t.delay_min)}">${esc(t.delay_min)} min</b>${tipo}<br>
      Próxima: ${esc(t.next_station || '-')} ${esc(t.next_arrival)}<br>Zona: ${esc(t.zone)}<br>
      Unidades: ${esc(t.units.join(', ') || 'n/d')}`);
  } catch (e) {
    punto.setPopupContent(`<b>${esc(id)}</b><br>Ya no está en circulación.`);
  }
}

function pintarIncidencias(incidencias) {
  const resumen = JSON.stringify(incidencias.map(i => [i.id, i.lat, i.lon, i.severity, i.title, i.cause]));
  // Si no han cambiado no las volvemos a pintar, ya que se cerraría la ficha que esté abierta
  if (!mapa || resumen === incidenciasPintadas) return;
  incidenciasPintadas = resumen;
  capaIncidencias.clearLayers();
  for (const i of incidencias) {
    if (i.lat == null || NO_AFECTAN.includes(i.cause)) continue;
    L.marker([i.lat, i.lon], { icon: L.divIcon({ className: `inc-icon sev${i.severity}`, iconSize: [0, 0] }) })
      .bindPopup(`<b>${esc(i.title)}</b><br>${esc(CAUSAS[i.cause] || i.cause)} · sev ${esc(i.severity)}<br>${esc(i.text.slice(0, 220))}`)
      .addTo(capaIncidencias);
  }
}

// Pestaña general
async function verGeneral() {
  const d = await api('/api/panel/general');
  const s = d.summary;
  pintarIndicadores($('kpis'), [
    ['Trenes', s.trains, `datos de las ${hhmm(s.ts)}`],
    ['Con retraso', s.delayed_5, `${s.delayed_15} de 15 min o más`, s.delayed_15 > 10 ? 'bad' : ''],
    ['Puntualidad %', Math.round(s.on_time_pct), `mediana ${s.median_delay}' · p90 ${s.p90_delay}'`, s.on_time_pct >= 85 ? 'good' : s.on_time_pct < 70 ? 'bad' : ''],
    ['Incidencias', s.incidents_active, `${s.incidents_severe} graves`, s.incidents_severe ? 'bad' : ''],
    ['Alertas', s.alerts_open, 'abiertas', s.alerts_open > 10 ? 'bad' : ''],
    ['Propagados', s.delays_propagated, `${s.delays_isolated} retrasos aislados`],
  ]);

  pintarTabla($('board-delays'), [
    { campo: 'next_arrival', titulo: 'HORA', clase: 'yl', texto: v => v || '--:--' },
    { campo: 'product', titulo: 'TREN', texto: (v, t) => `${nombreCorto(v)} ${t.train_id}` },
    { campo: 'destination', titulo: 'DESTINO', ancha: true, texto: mayus },
    { campo: 'delay_min', titulo: 'RETRASO', num: true, clase: claseRetraso, texto: conSigno },
    { campo: 'delay_type', titulo: '', html: true, texto: v => v ? `<span class="pill ${esc(v)}">${v === 'propagado' ? 'PROPAG.' : 'AISLADO'}</span>` : '' },
  ], d.delayed, { clave: 'train_id', vacio: 'TODOS LOS TRENES EN HORA' });

  $('alert-count').textContent = s.alerts_open;
  $('alerts-list').innerHTML = d.alerts.map(a => `
    <div class="tp sev${a.severity}">
      <div class="tp-h">${cuando(a.ts)}  ${esc(a.zone)}  <b>${esc(a.kind.replace(/_/g, ' '))}</b></div>
      <div class="tp-t">${esc(a.title)}</div>
      <div class="tp-d">${esc(a.explanation || a.detail)}</div>
      ${a.recommended_procedure ? `<div class="tp-d">ver ${esc(a.recommended_procedure.replace(/\s*\[fuente:[^\]]*\]/g, ''))}</div>` : ''}</div>`).join('')
    || '<p class="muted">Sin alertas abiertas.</p>';
  rotulo = d.alerts.slice(0, 12).map(a => a.title).join('   ***   ') || 'Circulación sin alertas';
  $('ticker').textContent = rotulo;

  pintarBarras($('zones-bars'), d.zones.map(z => [z.zone, z.incidence_index, z.incidence_index >= 66 ? 2 : z.incidence_index >= 33 ? 1 : 0]), 100);
  pintarTabla($('products-board'), [
    { campo: 'label', titulo: 'PRODUCTO', clase: 'yl', ancha: true, texto: mayus },
    { campo: 'trains', titulo: 'TRENES', num: true },
    { campo: 'on_time_pct', titulo: '% PUNT.', num: true, clase: v => v >= 85 ? 'delay-0' : v >= 70 ? 'delay-1' : 'delay-2' },
    { campo: 'avg_delay', titulo: "MEDIA'", num: true },
    { campo: 'max_delay', titulo: "MÁX'", num: true, clase: claseRetraso },
  ], d.products, { clave: 'group' });
  dibujarEvolucion($('trend-chart'), d.history);
  pintarIncidencias(d.incidents);
}

// Pestaña de material rodante
async function verMaterial() {
  const buscado = $('unit-search').value.trim();
  const d = await api(`/api/panel/material${buscado ? `?q=${encodeURIComponent(buscado)}` : ''}`);
  pintarTabla($('board-units'), [
    { campo: 'unit', titulo: 'UNIDAD', clase: 'yl' },
    { campo: 'series', titulo: 'SERIE' },
    { campo: 'current_train', titulo: 'TREN', texto: (v, u) => v ? `${nombreCorto(u.product)} ${v}` : 'FUERA DE SERVICIO' },
    { campo: 'last_zone', titulo: 'ZONA', ancha: true, texto: mayus },
    { campo: 'current_delay', titulo: 'RETRASO', num: true, clase: claseRetraso, texto: v => v == null ? '-' : conSigno(v) },
    { campo: 'n_obs', titulo: 'OBS', num: true },
  ], d.units, { clave: 'unit', alPulsar: elegirUnidad, elegida: unidadElegida, vacio: 'SIN UNIDADES QUE COINCIDAN' });

  pintarTabla($('board-unit-ranking'), [
    { campo: 'unit', titulo: 'UNIDAD', clase: 'yl' },
    { campo: 'series', titulo: 'SERIE' },
    { campo: 'events', titulo: 'EVENTOS', num: true, clase: 'delay-2' },
    { campo: 'reported', titulo: 'AVERÍAS', num: true },
    { campo: 'avg_jump', titulo: "SALTO MEDIO'", num: true },
    { campo: 'events_per_100h', titulo: 'EV/100H', num: true },
    { campo: 'last_zone', titulo: 'ÚLT. ZONA', ancha: true, texto: mayus },
  ], d.ranking, { clave: 'unit', alPulsar: elegirUnidad, vacio: 'SIN EVENTOS REGISTRADOS AÚN' });

  pintarBarras($('series-bars'), d.series.map(s =>
    [`S-${s.series} (${s.units_seen} ud.)`, s.events_per_100h, s.events_per_100h > 20 ? 2 : s.events_per_100h > 8 ? 1 : 0]));

  pintarTabla($('board-failures'), [
    { campo: 'unit', titulo: 'UNIDAD', clase: 'yl' },
    { campo: 'series', titulo: 'SERIE' },
    { campo: 'probability_event_4h', titulo: 'PROB.', num: true, texto: pct },
    { campo: 'risk_level', titulo: 'RIESGO', html: true, texto: v => `<span class="pill ${esc(v)}">${esc(v)}</span>` },
    { campo: 'relative_to_series', titulo: '×SERIE', num: true, texto: v => v == null ? '-' : `×${v}` },
    { campo: 'events_24h', titulo: 'EV 24H', num: true },
    { campo: 'last_train', titulo: 'ÚLT. TREN', ancha: true },
  ], d.failures, { clave: 'unit', alPulsar: elegirUnidad });

  const unidad = unidadElegida || d.failures[0]?.unit || d.units[0]?.unit;
  if (unidad) elegirUnidad(unidad, true);
}

async function elegirUnidad(unidad, callado) {
  unidadElegida = unidad;
  let d = null;
  try { d = await api(`/api/units/${encodeURIComponent(unidad)}`); } catch (e) { console.error(e); }
  // Si se ha elegido otra unidad mientras llegaba la respuesta no hacemos nada
  if (unidadElegida !== unidad) return;
  if (!d) {
    if (!callado) $('unit-detail').innerHTML = '<p class="muted">Unidad no encontrada.</p>';
    return;
  }

  const t = d.current_train, r = d.risk || {};
  const situacion = t
    ? `<div>En servicio como <b>${esc(t.product)} ${esc(t.train_id)}</b> ${esc(t.origin)} → ${esc(t.destination)}</div>
      <div>Zona ${esc(t.zone)} · retraso <span class="${claseRetraso(t.delay_min)}">${esc(t.delay_min)} min</span> · próxima ${esc(t.next_station || '-')}</div>`
    : `<div>Fuera de servicio. Último tren ${esc(d.last_train)} (${esc(d.last_zone)}) (${cuando(d.last_seen)})</div>`;
  const eventos = d.events.slice(0, 12).map(e =>
    `<li>${cuando(e.ts)} · ${esc(e.kind.replace(/_/g, ' '))} · tren ${esc(e.train_id)} · ${esc(e.detail)} · ${esc(e.zone)}</li>`).join('');
  $('unit-detail').innerHTML = `
    <div class="big">UNIDAD ${esc(d.unit)} · SERIE ${esc(d.series)}</div>
    <h3>SITUACIÓN</h3>
    ${situacion}
    <div>Observaciones: ${esc(d.n_obs)} · ${((d.service_s || 0) / 3600).toFixed(1)} h de servicio vistas · retraso medio ${(d.sum_delay / Math.max(1, d.n_obs)).toFixed(1)} min</div>
    <h3>RIESGO DE AVERÍA (4 H DE SERVICIO)</h3>
    <div><span class="pill ${esc(r.risk_level || 'BAJO')}">${esc(r.risk_level || 'n/d')}</span>
      ${pct(r.probability_event_4h || 0)} · ${esc(r.rate_per_100h ?? '-')} ev/100h frente a ${esc(r.series_rate_per_100h ?? '-')} de su serie</div>
    <h3>EVENTOS REGISTRADOS (${d.events.length})</h3>
    <ul>${eventos || '<li>Ninguno</li>'}</ul>`;
  document.querySelectorAll('#board-units tr').forEach(tr => tr.classList.toggle('selected', tr.dataset.key === unidad));
}

// Pestaña de incidencias
async function verIncidencias() {
  const d = await api(`/api/panel/incidents?all=${$('inc-all').checked}`);
  const incidencias = d.incidents, prevision = d.predictions, modelo = prevision.model;

  $('incidents-list').innerHTML = incidencias.map(i => `
    <div class="item clickable sev${i.severity} ${incidenciaElegida === i.id ? 'selected' : ''}" data-id="${esc(i.id)}">
      <div class="t">${esc(i.title)}</div>
      <div class="d">${esc(i.text.slice(0, 200))}${i.text.length > 200 ? '…' : ''}</div>
      <div class="meta">${esc(CAUSAS[i.cause] || i.cause)} · SEV ${esc(i.severity)} · ${esc(i.zone)} · ${esc(i.source)}</div></div>`).join('')
    || '<p class="muted">No hay incidencias activas.</p>';
  document.querySelectorAll('#incidents-list .item').forEach(el => el.onclick = () => analizar(el.dataset.id));

  if (incidencias.some(i => i.id === incidenciaElegida)) analizar(incidenciaElegida, true);
  else if (incidencias.length && incidencias[0].severity >= 2) analizar(incidencias[0].id);
  else { incidenciaElegida = null; $('incident-analysis').innerHTML = '<p class="muted">Selecciona una incidencia.</p>'; }

  $('model-status').textContent = `modelo ${modelo.mode}${modelo.auc ? ` · AUC ${modelo.auc}` : ''}${modelo.n_train ? ` · n=${modelo.n_train}` : ''}`;
  pintarTabla($('board-pred'), [
    { campo: 'train_id', titulo: 'TREN', clase: 'yl', texto: (v, t) => `${nombreCorto(t.product)} ${v}` },
    { campo: 'zone', titulo: 'ZONA', texto: mayus },
    { campo: 'current_delay', titulo: 'AHORA', num: true, clase: claseRetraso, texto: conSigno },
    { campo: 'probability_severe_30min', titulo: "P(≥15')", num: true, clase: v => v >= 0.6 ? 'delay-2' : v >= 0.3 ? 'delay-1' : 'delay-0', texto: pct },
    { campo: 'drivers', titulo: 'FACTORES', ancha: true, texto: v => v.slice(0, 2).map(([f]) => FACTORES[f] || f).join(' + ').toUpperCase() },
  ], prevision.delays.slice(0, 14), { clave: 'train_id' });
  pintarTabla($('board-zone-forecast'), [
    { campo: 'zone', titulo: 'ZONA', clase: 'yl', ancha: true, texto: mayus },
    { campo: 'trains', titulo: 'TRENES', num: true },
    { campo: 'delayed_now', titulo: 'RETRAS. AHORA', num: true },
    { campo: 'forecast_delayed_1h', titulo: 'PREVISIÓN 1H', num: true, clase: 'yl' },
    { campo: 'direction', titulo: 'TENDENCIA', clase: v => v.includes('empeora') ? 'delay-2' : v.includes('mejora') ? 'delay-0' : '' },
  ], prevision.zones.slice(0, 12), { clave: 'zone' });

  const causas = Object.entries(prevision.impact_profiles).filter(([causa]) => !NO_AFECTAN.includes(causa))
    .map(([causa, perfil]) => ({ ...perfil, causa, n: incidencias.filter(i => i.cause === causa).length }));
  pintarTabla($('causes-board'), [
    { campo: 'causa', titulo: 'CAUSA', clase: 'yl', texto: v => CAUSAS[v] || v },
    { campo: 'n', titulo: 'ACTIVAS', num: true },
    { campo: 'delay', titulo: "RETRASO BASE'", num: true },
    { campo: 'duration', titulo: "DURACIÓN TÍPICA'", num: true },
    { campo: 'source', titulo: 'CALIBRACIÓN', ancha: true },
    { campo: 'n_hist', titulo: 'N HIST.', num: true },
  ], causas.sort((a, b) => b.n - a.n), { clave: 'causa' });
}

async function analizar(id, callado) {
  incidenciaElegida = id;
  document.querySelectorAll('#incidents-list .item').forEach(el => el.classList.toggle('selected', el.dataset.id === id));
  if (!callado) $('incident-analysis').innerHTML = '<p class="muted cursor">Analizando</p>';
  let a = null;
  try { a = await api(`/api/incidents/${encodeURIComponent(id)}/analysis`); } catch (e) { console.error(e); }
  if (incidenciaElegida !== id) return;
  if (!a) { $('incident-analysis').innerHTML = '<p class="muted">La incidencia ya no está activa.</p>'; return; }

  const inc = a.incident, causa = a.explanation;
  const confianza = { alta: 'BAJO', media: 'MEDIO' }[causa.confidence] || 'ALTO';
  const procedimientos = a.procedures.map(p => `
    <div><b>${esc(p.doc_title)} › ${esc(p.section)}</b> <span class="source-tag">[fuente: ${esc(p.id)}]</span>
      <div class="d">${esc(p.text.slice(0, 420))}…</div></div>`).join('');
  $('incident-analysis').innerHTML = `
    <div class="big">${esc(inc.title)}</div>
    <div class="meta">${esc(inc.source)} · zona ${esc(inc.zone)} · severidad ${esc(inc.severity)} · líneas ${esc(inc.lines.join(', ') || 'n/d')}</div>
    <h3>CAUSA PROBABLE</h3>
    <div><b class="yl">${esc(causa.probable_cause_label)}</b> · confianza <span class="pill ${confianza}">${esc(causa.confidence.toUpperCase())}</span></div>
    <ul>${causa.evidence.map(e => `<li>${esc(e)}</li>`).join('') || '<li>Sin más datos.</li>'}</ul>
    <h3>EFECTO SOBRE EL RESTO DE TRENES</h3>
    ${causa.operational ? htmlImpacto(inc, a.impact) : '<div>No afecta a la circulación (aviso o accesibilidad).</div>'}
    <h3>PROCEDIMIENTO</h3>
    ${procedimientos || '<div>Sin documento aplicable.</div>'}
    <h3>TEXTO DEL AVISO</h3><div class="d">${esc(inc.text)}</div>`;
}

function htmlImpacto(inc, impacto) {
  const s = impacto.summary, m = impacto.model || {};
  const fin = impacto.expected_remaining_min == null
    ? `sin previsión de fin (abierta desde ${cuando(inc.start || inc.first_seen)})`
    : `fin estimado en <b>${esc(impacto.expected_remaining_min)} min</b>`;
  const filas = impacto.affected.slice(0, 12).map(t => `
    <tr><td class="yl">${esc(nombreCorto(t.product))} ${esc(t.train_id)}</td>
      <td class="num">${esc(t.distance_km)} km</td><td>${t.approaching == null ? '?' : t.approaching ? 'SÍ' : 'NO'}</td>
      <td class="num">${pct(t.probability)}</td><td class="num delay-1">+${esc(t.estimated_extra_delay_min)}'</td>
      <td class="num ${claseRetraso(t.estimated_total_delay_min)}">${esc(t.estimated_total_delay_min)}'</td></tr>`).join('');
  return `<div><span class="big">${esc(s.trains_at_risk)}</span> trenes en riesgo ·
      <span class="big">~${esc(s.delay_minutes_total)}'</span> de retraso acumulado previsto · ${fin}</div>
    <div class="meta">Retraso base ${esc(m.base_delay_min)}' · duración ${esc(m.expected_duration_min)}' · radio ${esc(m.radius_km)} km · ${esc(m.calibration)}</div>
    <table><thead><tr><th>TREN</th><th>DIST.</th><th>SE ACERCA</th><th>PROB.</th><th>+RETRASO</th><th>TOTAL EST.</th></tr></thead>
      <tbody>${filas || '<tr><td colspan="6">Ningún tren dentro del radio.</td></tr>'}</tbody></table>`;
}

// Pestaña de consulta
function escribir(tipo, quien, html, detalle) {
  const div = document.createElement('div');
  div.className = `msg ${tipo}`;
  div.innerHTML = `<div class="who">${quien}</div><div class="body">${html}</div>${detalle ? `<div class="meta">${esc(detalle)}</div>` : ''}`;
  $('chat-log').appendChild(div);
  $('chat-log').scrollTop = $('chat-log').scrollHeight;
  return div;
}

async function consultar(evento) {
  evento.preventDefault();
  const pregunta = $('chat-input').value.trim();
  const boton = document.querySelector('#chat-form button');
  // Solo se puede hacer una consulta a la vez
  if (!pregunta || boton.disabled) return;
  $('chat-input').value = '';
  boton.disabled = true;
  escribir('user', 'OPERADOR', esc(pregunta));
  const espera = escribir('bot', 'PUESTO DE MANDO', '<span class="cursor">Consultando</span>');
  try {
    const r = await fetch('/api/agent/ask', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: pregunta, session_id: SESION }),
    });
    const a = await r.json();
    if (!r.ok) throw new Error(typeof a.detail === 'string' ? a.detail : `respuesta ${r.status}`);
    const detalle = [a.model ? `${a.engine} ${a.model}` : a.engine, `${a.latency_s} s`];
    if (a.tools_used.length) detalle.push(`datos: ${a.tools_used.map(h => h.name + (h.ok ? '' : ' (error)')).join(', ')}`);
    if (a.sources.length) detalle.push(`fuentes: ${a.sources.join(', ')}`);
    escribir(a.blocked ? 'blocked' : 'bot', a.blocked ? 'RECHAZADA' : 'PUESTO DE MANDO', markdown(a.answer), [...detalle, ...a.notes].join(' · '));
  } catch (e) {
    escribir('blocked', 'ERROR', esc(`No se pudo completar la consulta: ${e.message}`));
  }
  espera.remove();
  boton.disabled = false;
  $('chat-input').focus();
}

async function verConsulta() {
  // Los documentos no cambian, por lo que solo los pedimos una vez
  if ($('docs-list').innerHTML) return;
  const d = await api('/api/rag/documents');
  $('docs-list').innerHTML = d.documents.map(x =>
    `<div class="item"><div class="t">${esc(x.title)}</div><div class="meta">${esc(x.doc)} · ${x.sections.length} secciones</div></div>`).join('');
}

// Pestaña de sistema
const enLinea = datos => Object.entries(datos).map(([k, v]) => `${k.replace(/_/g, ' ')}: ${v}`).join(' · ') || '-';

async function verSistema() {
  const m = await api('/api/monitoring/summary');
  const { http, llm, agent, model, store } = m;
  pintarIndicadores($('mon-kpis'), [
    ['PETICIONES HTTP', http.total, `${http.last_minute}/min`],
    ['LATENCIA P95 MS', Math.round(http.p95_ms), `p50 ${Math.round(http.p50_ms)} ms`],
    ['TASA ERROR 5XX %', (http.error_rate * 100).toFixed(1), '', http.error_rate > 0.01 ? 'bad' : 'good'],
    ['LLAMADAS LLM', Object.values(llm.calls).reduce((a, b) => a + b, 0), `p95 ${llm.p95_s}s`],
    ['TOKENS', (llm.tokens.input || 0) + (llm.tokens.output || 0), `coste ~$${llm.cost_usd_est}`],
    ['CICLOS INGESTA', m.cycles, `último ${m.last_cycle_s}s · ${m.mode}`],
  ]);
  pintarTabla($('board-ingest'), [
    { campo: 'fuente', titulo: 'FUENTE', clase: 'yl', ancha: true },
    { campo: 'last_status', titulo: 'ESTADO', clase: v => v === 'ok' ? 'delay-0' : 'delay-2', texto: mayus },
    { campo: 'runs', titulo: 'EJEC.', num: true },
    { campo: 'errors', titulo: 'ERR.', num: true, clase: v => v ? 'delay-2' : '' },
    { campo: 'last_latency_s', titulo: 'LAT. S', num: true },
    { campo: 'last_items', titulo: 'ELEM.', num: true },
    { campo: 'age_s', titulo: 'EDAD S', num: true, clase: v => v > 300 ? 'delay-2' : v > 120 ? 'delay-1' : 'delay-0' },
  ], Object.entries(m.ingest).map(([fuente, datos]) => ({ fuente, ...datos })), { clave: 'fuente' });
  pintarTabla($('board-llm'), [{ campo: 'nombre', titulo: 'MÉTRICA', clase: 'yl' }, { campo: 'valor', titulo: 'VALOR', ancha: true }], [
    { nombre: 'MOTOR', valor: m.engine },
    { nombre: 'MODELO', valor: m.llm_model || '-' },
    { nombre: 'LLAMADAS', valor: enLinea(llm.calls) },
    { nombre: 'TOKENS', valor: enLinea(llm.tokens) },
    { nombre: 'COSTE ESTIMADO', valor: `$${llm.cost_usd_est}` },
    { nombre: 'RESPUESTAS', valor: enLinea(agent.answers) },
    { nombre: 'MODELO RETRASOS', valor: `${model.mode} · AUC ${model.auc ?? '-'} · n=${model.n_train}` },
    { nombre: 'ALMACÉN', valor: `${store.train_obs} obs · ${store.unit_events} eventos · ${store.incidents} incid.` },
  ], { clave: 'nombre' });

  const usos = [
    ...Object.entries(agent.tool_calls).map(([nombre, n]) => ({ id: `h-${nombre}`, tipo: 'HERRAMIENTA', nombre, n })),
    ...Object.entries(agent.guardrails).map(([nombre, n]) => ({ id: `g-${nombre}`, tipo: 'GUARDRAIL', nombre, n })),
  ];
  pintarTabla($('board-tools'), [
    { campo: 'tipo', titulo: 'TIPO' },
    { campo: 'nombre', titulo: 'NOMBRE', clase: 'yl', ancha: true },
    { campo: 'n', titulo: 'N', num: true },
  ], usos, { clave: 'id', vacio: 'SIN ACTIVIDAD TODAVÍA' });

  $('errors-list').innerHTML = m.recent_errors.reverse().map(e => `
    <div class="item sev3"><div class="t">${esc(e.where)}</div><div class="d">${esc(e.error)}</div>
      <div class="meta">${new Date(e.ts * 1000).toLocaleTimeString('es-ES')}</div></div>`).join('') || '<p class="muted">Sin errores.</p>';
  $('ext-links').innerHTML = enlace('Grafana', m.links.grafana) + enlace('Prometheus', m.links.prometheus);
}

// Solo se pone el enlace si el servidor ha comprobado que es el de este proyecto
function enlace(nombre, x) {
  if (x?.url) return `<div><a href="${esc(x.url)}" target="_blank" rel="noopener">${nombre}</a> <span class="muted">${esc(x.address)}</span></div>`;
  return `<div>${nombre}: <span class="muted">${esc(x ? `${x.note} (${x.address})` : 'sin comprobar')}</span></div>`;
}

// Pestañas y conexión con el servidor
const VISTAS = { general: verGeneral, material: verMaterial, incidencias: verIncidencias, consulta: verConsulta, monitor: verSistema };
let cargando = false, otraVez = false;

async function recargar() {
  // Si ya se está recargando esperamos a que termine
  if (cargando) { otraVez = true; return; }
  cargando = true;
  do {
    otraVez = false;
    try { await VISTAS[pestana](); } catch (e) { console.error(e); }
  } while (otraVez);
  cargando = false;
}

function abrirPestana(nombre) {
  pestana = nombre;
  document.querySelectorAll('.keys .tab').forEach(b => b.classList.toggle('active', b.dataset.tab === nombre));
  document.querySelectorAll('.tab-page').forEach(p => p.classList.toggle('active', p.id === `tab-${nombre}`));
  recargar();
}

function conectar() {
  $('ticker').textContent = 'CONECTANDO CON EL PUESTO DE MANDO…';
  const es = new EventSource('/api/stream');
  es.addEventListener('positions', e => recibirPosiciones(JSON.parse(e.data)));
  es.addEventListener('cycle', e => {
    const d = JSON.parse(e.data);
    pintarCabecera(d.summary, d.engine);
    if (rotulo) $('ticker').textContent = rotulo;
    recargar();
  });
  es.onerror = () => {
    piloto('lamp-data', 'warn');
    $('ticker').textContent = 'SIN CONEXIÓN CON EL SERVIDOR · REINTENTANDO…';
    // Si se cae la red el navegador lo vuelve a intentar, pero si el servidor da error tenemos que volver a conectar nosotros
    if (es.readyState === EventSource.CLOSED) setTimeout(conectar, 5000);
  };
}

document.querySelectorAll('.keys .tab').forEach(b => b.onclick = () => abrirPestana(b.dataset.tab));
$('inc-all').onchange = recargar;
let esperaBusqueda;
$('unit-search').oninput = () => { clearTimeout(esperaBusqueda); esperaBusqueda = setTimeout(recargar, 350); };

$('suggestions').innerHTML = CONSULTAS.map(c => `<button type="button">${esc(c)}</button>`).join('');
document.querySelectorAll('#suggestions button').forEach(b => b.onclick = () => {
  $('chat-input').value = b.textContent;
  $('chat-form').requestSubmit();
});
$('chat-form').onsubmit = consultar;
escribir('bot', 'PUESTO DE MANDO', 'Escriba su consulta o elija una de la lista.');

setInterval(ponerHora, 1000);
ponerHora();
iniciarMapa();
conectar();
