"""Agente sin LLM. Según las palabras de la pregunta llama a una herramienta y rellena una plantilla con el resultado.

Lo usamos cuando no hay clave de Claude o cuando Claude falla.
"""

import re

from app.impacto import CAUSAS, texto_fin
from app.utiles import ZONAS, hora_madrid, normalizar

# Nombres que puede tener cada zona en la pregunta. Importa el orden porque 'castilla y leon' es Valladolid y no León
NOMBRES_ZONA = {
    'castilla y leon': 'valladolid', 'castilla-la mancha': 'castilla-la mancha', 'castilla la mancha': 'castilla-la mancha',
    'toledo': 'castilla-la mancha', 'ciudad real': 'castilla-la mancha', 'cataluna': 'barcelona', 'pais vasco': 'bilbao', 'euskadi': 'bilbao',
    'san sebastian': 'bilbao', 'donostia': 'bilbao', 'santander': 'cantabria', 'badajoz': 'extremadura', 'oviedo': 'asturias',
    'gijon': 'asturias', 'a coruna': 'galicia', 'vigo': 'galicia', 'santiago': 'galicia', 'logrono': 'rioja', 'pamplona': 'navarra',
}
for nombre, _, _ in ZONAS:
    if nombre != 'Castilla-La Mancha':
        # Si el nombre tiene dos partes se separan, por ejemplo 'Navarra-La Rioja'
        for parte in re.split(r'-(?:la )?', normalizar(nombre)):
            NOMBRES_ZONA[parte] = parte
GRUPOS = {
    'ave': 'ave', 'avlo': 'avlo', 'avant': 'avant', 'alvia': 'alvia', 'euromed': 'euromed', 'cercanias': 'cercanias', 'rodalies': 'cercanias',
    'media distancia': 'md', 'regional': 'md', 'intercity': 'intercity', 'ouigo': 'ouigo', 'iryo': 'iryo',
}
AYUDA = ('Ejemplos de consulta: «¿cómo está la red?», «trenes con más de 15 min en Madrid», «analiza la incidencia más grave», '
         '«¿qué unidades tienen más riesgo de avería?», «protocolo ante arrollamiento» o «seguimiento de la unidad 103012».')
SIN_DATOS = 'Todavía no hay datos de la red; el primer ciclo de ingesta está en curso.'


def responder(pregunta, usar):
    """Elige la herramienta según la pregunta. La función usar(nombre, **argumentos) la ejecuta y devuelve su resultado."""
    q = normalizar(pregunta)

    def dice(patron):
        return re.search(patron, q)

    zona = next((z for nombre, z in NOMBRES_ZONA.items() if dice(rf'\b{nombre}\b')), None)
    grupo = next((g for nombre, g in GRUPOS.items() if dice(rf'\b{nombre}\b')), None)
    # Las unidades suelen tener 6 cifras pero también hay algunas como 6B17
    unidad = dice(r'\b(\d{6})\b') or dice(r'\bunidad\s+(?=\w*\d)(\w{3,10})\b')
    tren = dice(r'\b(\d{4,5})\b(?!\s*min)') if grupo or dice(r'\b(trenes|tren|donde)\b') else None
    incidencia = dice(r'\b(?:[a-z]+_\d+|(?:sim|est|sin-id)-\w+)\b')
    minutos = dice(r'(\d+)\s*min')

    if dice(r'\b(protocolo|procedimiento|como actuar|que hacer|que se hace|debo|deberia|actuacion|norma|derechos?|indemniza|compensa|reclama|reembols)'):
        return texto_procedimientos(usar('buscar_procedimientos', consulta=pregunta[:300]))
    if dice(r'\b(hola|buenas|ayuda|que puedes)') and len(q) < 40:
        return AYUDA
    if incidencia:
        return texto_incidencia(usar('analizar_incidencia', incidencia_id=incidencia.group()))
    if unidad:
        return texto_unidad(usar('seguimiento_unidad', unidad=unidad.group(1)))
    if tren:
        return texto_tren(usar('detalle_tren', tren=tren.group(1)))
    if dice(r'\bpropag'):
        return texto_propagacion(usar('estado_red'), usar('alertas_activas', limite=40, zona=zona))
    if dice(r'\b(averia|averias|fallo|material|unidad|unidades|serie|coches?)\b'):
        if dice(r'\b(predic|riesgo|probab|proxim|va a|futur)'):
            return texto_averias(usar('predecir_averias', limite=8))
        return texto_material(usar('ranking_material', limite=8, zona=zona))
    if dice(r'\b(zona|zonas|region|regiones)\b') and not dice(r'\bpredic'):
        return texto_zonas(usar('ranking_zonas', limite=8))
    if dice(r'(mas de|superior a|>=?)\s*\d+\s*min'):
        return texto_retrasados(usar('listar_trenes_retrasados', min_retraso=int(minutos.group(1)), grupo=grupo, zona=zona, limite=12))
    if dice(r'\bincidencia'):
        if dice(r'\b(por que|causa|impacto|afect|analiza|estima|grave)'):
            return texto_incidencia(usar('analizar_incidencia', zona=zona))
        return texto_incidencias(usar('listar_incidencias', zona=zona, solo_operativas=True, limite=10))
    if dice(r'\b(predic|prevision|riesgo|proxim|va a)'):
        return texto_predicciones(usar('predecir_retrasos', limite=8, zona=zona))
    if dice(r'\b(zona|zonas|donde|region)'):
        return texto_zonas(usar('ranking_zonas', limite=8))
    if dice(r'\balerta'):
        return texto_alertas(usar('alertas_activas', limite=10, zona=zona))
    if dice(r'\b(retras|demora)'):
        minimo = int(minutos.group(1)) if minutos else 10
        return texto_retrasados(usar('listar_trenes_retrasados', min_retraso=minimo, grupo=grupo, zona=zona, limite=12))
    if zona:
        return texto_zonas(usar('ranking_zonas', limite=3, zona=zona))
    return texto_estado(usar('estado_red'))


# Plantillas de las respuestas

def lista(lineas, si_vacia=''):
    return '\n'.join(lineas) or si_vacia


def texto_estado(d):
    r = d['resumen']
    if not r['ready']:
        return SIN_DATOS
    zonas = ', '.join(f"{z['zone']} ({z['incidence_index']})" for z in d['zonas_mas_afectadas'][:3])
    productos = '; '.join(f"{p['label']}: {p['on_time_pct']}% puntual" for p in d['puntualidad_por_producto'][:4])
    return (f"**Estado de la red a las {r['ts'][11:16]}**{' (simulación)' if r['mode'] == 'demo' else ''}: {r['trains']} trenes en circulación, "
            f"{r['delayed_5']} con ≥5 min y {r['delayed_15']} con ≥15 min (mediana {r['median_delay']} min, puntualidad {r['on_time_pct']}%).\n\n"
            f"- Incidencias operativas activas: {r['incidents_active']} ({r['incidents_severe']} graves)\n"
            f"- Alertas abiertas del centinela: {r['alerts_open']}\n"
            f"- Retrasos propagados / puntuales: {r['delays_propagated']} / {r['delays_isolated']}\n"
            f"- Zonas con mayor incidencia: {zonas or 'n/d'}\n- {productos}")


def texto_propagacion(d, alertas):
    r = d['resumen']
    if not r['ready']:
        return SIN_DATOS
    propagados, puntuales = r['delays_propagated'], r['delays_isolated']
    total = propagados + puntuales
    texto = 'No hay retrasos de 5 min o más.'
    if total:
        texto = (f"**{'La mayoría son puntuales' if puntuales >= propagados else 'La mayoría se están propagando'}:** de {total} trenes con 5 min o más, "
                 f'{puntuales} van retrasados de forma aislada y {propagados} forman parte de un grupo de trenes cercanos con retraso.')
    grupos = lista((f"- {a['title']}" for a in alertas['alertas'] if a['kind'] == 'retraso_propagado'), '- Ninguna zona con retraso propagado.')
    return f'{texto}\n\n**Dónde se concentran:**\n{grupos}'


def texto_retrasados(d):
    if not d.get('trenes'):
        return 'No hay trenes que cumplan ese criterio de retraso ahora mismo.'
    filas = lista(f"- **{t['producto']} {t['tren']}** {t['origen']} → {t['destino']}: {t['retraso_min']} min "
                  f"({t['tipo_retraso'] or 'n/d'}), zona {t['zona']}" for t in d['trenes'])
    return f"**{d['total']} trenes** cumplen el criterio (datos de las {d['datos_a'][11:16]}):\n\n{filas}"


def texto_tren(d):
    if 'error' in d:
        return d['error']
    prediccion = ''
    if d['prediction']:
        prediccion = f" Probabilidad de superar 15 min en 30 min: {round(100 * d['prediction']['probability_severe_30min'])}%."
    cerca = '; '.join(f"{i['title'][:60]} ({i['cause']})" for i in d['nearby_incidents']) or 'ninguna'
    return (f"**{d['product']} {d['train_id']}** {d['origin']} → {d['destination']}: {d['delay_min']} min de retraso "
            f"({d['delay_type'] or 'sin retraso relevante'}), zona {d['zone']}, próxima parada {d['next_station'] or 'n/d'}. "
            f"Unidades: {', '.join(d['units']) or 'no publicadas'}.{prediccion}\n\nIncidencias cercanas: {cerca}.")


def texto_incidencias(d):
    if not d.get('incidencias'):
        return 'No hay incidencias operativas activas con ese filtro.'
    filas = lista(f"- [sev {i['severidad']}] **{i['titulo'][:80]}** — {CAUSAS[i['causa']]}, zona {i['zona']} (id `{i['id']}`)" for i in d['incidencias'])
    return f"**{d['total']} incidencias operativas activas:**\n\n{filas}\n\nPide «analiza la incidencia <id>» para ver causa e impacto."


def texto_incidencia(d):
    if 'error' in d or 'mensaje' in d:
        return d.get('error') or d['mensaje']
    i, causa, impacto = d['incident'], d['explanation'], d['impact']
    total = impacto['summary']
    pruebas = lista((f'  - {p}' for p in causa['evidence']), '  - Sin evidencias adicionales.')
    trenes = lista((f"  - {t['product']} {t['train_id']}: +{t['estimated_extra_delay_min']} min "
                    f"(prob. {round(100 * t['probability'])}%, a {t['distance_km']} km)" for t in impacto['affected'][:6]), '  - Sin trenes en el radio.')
    documentos = lista((f"  - {p['doc_title']} › {p['section']} [fuente: {p['id']}]" for p in d['procedures']), '  - Sin documento aplicable.')
    return (f"**{i['title']}** (zona {i['zone']}, severidad {i['severity']})\n\n"
            f"**Causa probable:** {causa['probable_cause_label']} — confianza {causa['confidence']}.\n{pruebas}\n\n"
            f"**Impacto estimado:** {total['trains_at_risk']} trenes en riesgo, ~{total['delay_minutes_total']} min de retraso acumulado; "
            f'{texto_fin(impacto)}.\n{trenes}\n\n**Procedimiento aplicable:**\n{documentos}')


def texto_predicciones(d):
    modelo = d['modelo']
    trenes = lista((f"- **{t['product']} {t['train_id']}** ({t['zone']}): {round(100 * t['probability_severe_30min'])}% — ahora {t['current_delay']} min; "
                    f"factores: {', '.join(f[0] for f in t['drivers'][:3])}" for t in d['trenes']), '- Sin trenes en riesgo.')
    zonas = lista(f"- {z['zone']}: {z['delayed_now']} → {z['forecast_delayed_1h']} retrasados {z['direction']}" for z in d['prevision_zonas'][:5])
    auc = f", AUC validación {modelo['auc']}" if modelo['auc'] else ''
    return (f"**Riesgo de retraso severo (≥15 min en 30 min)** — modelo {modelo['mode']}{auc}:\n\n{trenes}"
            f'\n\n**Previsión por zona (próxima hora):**\n{zonas}')


def texto_averias(d):
    unidades = lista((f"- **Unidad {u['unit']}** (serie {u['series']}): riesgo {u['risk_level']} ({round(100 * u['probability_event_4h'])}% en 4 h de servicio), "
                      f"{u['events']} eventos, {u['rate_per_100h']} ev/100h vs {u['series_rate_per_100h']} de su serie; último tren {u['last_train']}"
                      for u in d['unidades']), '- Sin histórico suficiente todavía.')
    return f"**Unidades con mayor riesgo de avería** ({d['metodo']})\n\n{unidades}"


def texto_material(d):
    unidades = lista((f"- **{u['unit']}** (serie {u['series']}): {u['events']} eventos, {u['events_per_100h']} ev/100h, último en {u['last_zone']}"
                      for u in d['unidades']), '- Sin eventos registrados.')
    series = lista(f"- Serie {s['series']}: {s['events']} eventos en {s['units_seen']} unidades ({s['events_per_100h']} ev/100h)" for s in d['series'][:5])
    return f'**Material rodante con más eventos (14 días):**\n\n{unidades}\n\n**Por serie:**\n{series}'


def texto_unidad(d):
    if 'error' in d:
        return d['error']
    tren, riesgo = d['current_train'], d['risk'] or {}
    donde = f"última vez en tren {d['last_train']} ({d['last_zone']})"
    if tren:
        donde = f"circula ahora como {tren['product']} {tren['train_id']} en {tren['zone']} con {tren['delay_min']} min"
    eventos = lista((f"- {hora_madrid(e['ts']):%d/%m %H:%M} {e['kind'].replace('_', ' ')} tren {e['train_id']} {e['detail']}"
                     for e in d['events'][:6]), '- Ninguno.')
    return (f"**Unidad {d['unit']}** (serie {d['series']}): {donde}. Observaciones: {d['n_obs']}. "
            f"Riesgo de avería: {riesgo.get('risk_level', 'n/d')} ({round(100 * riesgo.get('probability_event_4h', 0))}%).\n\nEventos recientes:\n{eventos}")


def texto_zonas(d):
    zonas = lista(f"- **{z['zone']}** índice {z['incidence_index']}: {z['delayed']}/{z['trains']} retrasados, media {z['avg_delay']} min, "
                  f"{z['incidents']} incidencias, {z['events_24h']} eventos de material 24h" for z in d['zonas'])
    return f'**Zonas con mayor incidencia ahora:**\n\n{zonas}'


def texto_alertas(d):
    alertas = lista((f"- [sev {a['severity']}] **{a['title']}** — {a['explanation'] or a['detail']}"
                     + (f"\n  Procedimiento: {a['recommended_procedure']}" if a['recommended_procedure'] else '') for a in d['alertas']), '- Ninguna.')
    return f"**{d['total']} alertas abiertas:**\n\n{alertas}"


def texto_procedimientos(d):
    if not d.get('resultados'):
        return 'La base documental no contiene un procedimiento aplicable a esa consulta.'
    partes = []
    for r in d['resultados'][:2]:
        cuerpo = re.sub(r'\s+', ' ', r['text'])[:600]
        partes.append(f"**{r['doc_title']} › {r['section']}**\n{cuerpo} [fuente: {r['id']}]")
    return 'Según la documentación de procedimientos:\n\n' + '\n\n'.join(partes)
