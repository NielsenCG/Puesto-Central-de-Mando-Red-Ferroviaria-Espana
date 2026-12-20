// Funciones para pintar las tablas, los indicadores, las barras, el reloj y el gráfico.
// El texto de los avisos viene de las APIs, por eso lo pasamos siempre por esc() antes de pintarlo

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const esc = texto => String(texto ?? '').replace(/[&<>"']/g, c => ESCAPES[c]);

const claseRetraso = min => min == null ? '' : min >= 15 ? 'delay-2' : min >= 5 ? 'delay-1' : 'delay-0';
const conSigno = min => `${min > 0 ? '+' : ''}${min}'`;
const mayus = texto => (texto || '-').toUpperCase();
const pct = valor => `${Math.round(valor * 100)}%`;
const hhmm = fecha => fecha ? new Date(fecha).toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' }) : '--:--';

// Si es de hoy devuelve la hora, si es de este año el día y la hora y si no la fecha
function cuando(fecha) {
  const d = new Date(fecha), hoy = new Date();
  if (d.toDateString() === hoy.toDateString()) return hhmm(fecha);
  if (d.getFullYear() !== hoy.getFullYear()) return d.toLocaleDateString('es-ES');
  return `${d.toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit' })} ${hhmm(fecha)}`;
}

const NOMBRES_CORTOS = {
  'cercanias': 'CERCANÍAS', 'rodalies': 'RODALIES', 'media distancia': 'MD', 'regional express': 'REG. EXPRÉS', 'regional': 'REGIONAL',
  'larga distancia': 'LD', 'alta velocidad': 'AVE', 'intercity': 'INTERCITY', 'euromed': 'EUROMED',
};

function nombreCorto(producto) {
  const clave = String(producto || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
  return NOMBRES_CORTOS[clave] || String(producto || '').split(/\s+/)[0].toUpperCase();
}

// Pinta una tabla, cada columna es { campo, titulo, clase, texto(valor, fila), html, num, ancha }. Con html: true no se usa esc()
// Las celdas que han cambiado giran como en los paneles antiguos de las estaciones
function pintarTabla(el, columnas, filas, { clave, alPulsar, elegida, vacio = 'SIN DATOS' }) {
  const antes = el.celdas || {};
  el.celdas = {};
  let html = `<table><thead><tr>${columnas.map(c => `<th>${esc(c.titulo)}</th>`).join('')}</tr></thead><tbody>`;
  if (!filas.length) html += `<tr><td colspan="${columnas.length}" class="yl">${esc(vacio)}</td></tr>`;

  for (const fila of filas) {
    const id = fila[clave];
    html += `<tr class="${alPulsar ? 'clickable' : ''} ${elegida && elegida === id ? 'selected' : ''}" data-key="${esc(id)}">`;
    for (const c of columnas) {
      const valor = fila[c.campo];
      const texto = c.texto ? c.texto(valor, fila) : valor;
      const celda = c.html ? texto : esc(texto);
      const nombre = `${id}|${c.campo}`;
      const gira = antes[nombre] !== undefined && antes[nombre] !== celda;
      const clase = typeof c.clase === 'function' ? c.clase(valor) : c.clase || '';
      html += `<td class="${clase} ${c.num ? 'num' : ''} ${c.ancha ? 'fill' : ''} ${gira ? 'flip' : ''}">${celda}</td>`;
      el.celdas[nombre] = celda;
    }
    html += '</tr>';
  }
  el.innerHTML = html + '</tbody></table>';
  if (alPulsar) el.querySelectorAll('tr.clickable').forEach(tr => tr.onclick = () => alPulsar(tr.dataset.key));
}

// Pinta los indicadores, cada uno es [nombre, valor, texto pequeño, estado]
function pintarIndicadores(el, lista) {
  const antes = el.valores || [];
  el.valores = lista.map(([, valor]) => String(valor));
  el.innerHTML = lista.map(([nombre, valor, detalle, estado], i) => `
    <div class="ind ${estado || ''} ${antes[i] !== undefined && antes[i] !== el.valores[i] ? 'chg' : ''}">
      <div class="ind-win">${esc(valor)}</div><div class="ind-lbl">${esc(nombre)}</div><div class="ind-sub">${esc(detalle)}</div></div>`).join('');
}

// Pinta las barras, cada una es [nombre, valor, nivel]. Si el nivel es 1 sale en marrón y si es 2 en rojo
function pintarBarras(el, barras, maximo) {
  const max = maximo || Math.max(1, ...barras.map(b => b[1]));
  el.innerHTML = barras.map(([nombre, valor, nivel]) => `
    <div class="bar-row lvl${nivel}"><span class="name">${esc(nombre)}</span>
      <span class="bar"><i style="width:${Math.max(1, Math.round(100 * valor / max))}%"></i></span><span class="val">${esc(valor)}</span></div>`).join('')
    || '<p class="muted">Sin datos todavía.</p>';
}

// Convierte el markdown de las respuestas del agente a HTML, solo listas, negrita, cursiva, código y citas
function markdown(texto) {
  let html = '', enLista = false;
  for (const linea of esc(texto).split('\n')) {
    const punto = linea.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/);
    if (!!punto !== enLista) html += punto ? '<ul>' : '</ul>';
    enLista = !!punto;
    const contenido = (punto ? punto[1] : linea)
      .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
      .replace(/(^|\s)_(\S.*?\S)_(?=\s|$)/g, '$1<i class="muted">$2</i>')
      .replace(/`(.+?)`/g, '<span class="yl">$1</span>')
      .replace(/\[fuente:\s*([^\]]+)\]/g, '<span class="source-tag">[fuente: $1]</span>');
    html += punto ? `<li>${contenido}</li>` : linea.trim() ? `<div>${contenido}</div>` : '<br>';
  }
  return html + (enLista ? '</ul>' : '');
}

function dibujarReloj(canvas) {
  const ctx = canvas.getContext('2d');
  const r = canvas.width / 2;
  const hora = new Date();
  const s = hora.getSeconds(), m = hora.getMinutes() + s / 60, h = hora.getHours() % 12 + m / 60;

  // Dibuja una línea entre dos distancias del centro, el ángulo va en vueltas y el 0 son las doce
  const raya = (vueltas, desde, hasta, grosor, color) => {
    const x = Math.sin(vueltas * 2 * Math.PI), y = -Math.cos(vueltas * 2 * Math.PI);
    ctx.beginPath(); ctx.moveTo(x * desde, y * desde); ctx.lineTo(x * hasta, y * hasta);
    ctx.lineWidth = grosor; ctx.strokeStyle = color; ctx.stroke();
  };
  const circulo = (x, y, radio, color) => {
    ctx.beginPath(); ctx.arc(x, y, radio, 0, 2 * Math.PI); ctx.fillStyle = color; ctx.fill();
  };

  ctx.setTransform(1, 0, 0, 1, r, r);
  ctx.clearRect(-r, -r, 2 * r, 2 * r);
  circulo(0, 0, r - 2, '#f7f5ee');
  ctx.lineWidth = 4; ctx.strokeStyle = '#111'; ctx.stroke();
  for (let i = 0; i < 60; i++) raya(i / 60, i % 5 ? r - 8 : r - 14, r - 5, i % 5 ? 1.2 : 3.5, '#111');
  raya(h / 12, -6, r * 0.5, 6, '#111');
  raya(m / 60, -6, r * 0.78, 4.5, '#111');
  raya(s / 60, -6, r * 0.62, 1.8, '#d12a1f');
  const a = s / 30 * Math.PI;
  circulo(Math.sin(a) * r * 0.62, -Math.cos(a) * r * 0.62, 5, '#d12a1f');
}

// Dibuja la evolución, en azul los trenes con retraso y en rojo la mediana multiplicada por 5
function dibujarEvolucion(canvas, puntos) {
  const ctx = canvas.getContext('2d');
  const ancho = canvas.width = canvas.clientWidth || 500, alto = canvas.height;
  if (!puntos.length) return;
  const azul = puntos.map(p => p.n_delayed), rojo = puntos.map(p => p.median_delay * 5);
  const max = Math.max(5, ...azul, ...rojo);

  for (const [valores, color] of [[azul, '#24458f'], [rojo, '#b02a1d']]) {
    ctx.beginPath();
    valores.forEach((v, i) => ctx.lineTo(i / Math.max(1, valores.length - 1) * (ancho - 12) + 6, alto - 8 - v / max * (alto - 26)));
    ctx.strokeStyle = color; ctx.lineWidth = 1.6; ctx.lineJoin = 'round'; ctx.stroke();
  }
  ctx.fillStyle = '#4d483b'; ctx.font = "12px 'IBM Plex Mono', monospace";
  ctx.fillText(`máx. ${Math.round(max)}`, 6, 14);
  ctx.fillText(hhmm(puntos[0].ts), 6, alto - 2);
  ctx.textAlign = 'right';
  ctx.fillText(hhmm(puntos[puntos.length - 1].ts), ancho - 6, alto - 2);
}
