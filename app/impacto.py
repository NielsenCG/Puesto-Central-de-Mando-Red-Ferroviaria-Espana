"""Calcula por qué ha ocurrido una incidencia y cuánto va a retrasar al resto de trenes.

La fórmula es la siguiente:
retraso estimado = retraso típico de la causa × gravedad × cercanía × sentido de la marcha × tiempo que le queda
"""

import math
from collections import Counter
from datetime import datetime, timedelta

from app.anomalias import trenes_cerca
from app.utiles import distancia_km, iso

CAUSAS = {
    'averia_infra': 'Avería de infraestructura (señalización, catenaria, desvíos)',
    'averia_tren': 'Avería de material rodante',
    'atropello': 'Arrollamiento / persona en la vía',
    'robo_cable': 'Robo de cable',
    'meteo': 'Fenómeno meteorológico adverso',
    'obras': 'Obras programadas',
    'operativa': 'Incidencia operativa / regulación',
    'accesibilidad': 'Accesibilidad en estación (no afecta a la circulación)',
    'informativa': 'Aviso informativo',
    'otros': 'Causa no determinada',
}
# Retraso y duración en minutos de cada causa, los usamos hasta que haya histórico
BASE = {
    'averia_infra': (22, 120), 'averia_tren': (18, 60), 'atropello': (50, 100), 'robo_cable': (32, 180), 'meteo': (20, 240),
    'obras': (8, 600), 'operativa': (12, 45), 'otros': (8, 60), 'accesibilidad': (0, 600), 'informativa': (0, 120),
}
GRAVEDAD = {1: 0.6, 2: 1.0, 3: 1.6}
# Los valores de BASE pesan lo mismo que 5 incidencias reales
PESO_BASE = 5


def perfiles_base():
    return {causa: {'delay': r, 'duration': d, 'n_hist': 0, 'source': 'prior'} for causa, (r, d) in BASE.items()}


def calibrar(perfiles, bd, ahora):
    """Actualiza el retraso y la duración de cada causa con las incidencias cerradas de los últimos 14 días."""
    vistas = {}
    for h in bd.incidencias(ahora - timedelta(days=14)):
        if h['lat'] is None or h['active']:
            continue
        fin = datetime.fromisoformat(h['last_seen'])
        duracion = (fin - datetime.fromisoformat(h['first_seen'])).total_seconds() / 60
        # Limitamos la duración porque hay avisos que están abiertos durante meses
        duracion = max(5, min(duracion, 5 * BASE[h['cause']][1]))
        inicio = max(h['first_seen'], iso(fin - timedelta(hours=6)))
        cerca = bd.consulta('''SELECT AVG(delay) AS media FROM train_obs
                               WHERE ts BETWEEN ? AND ? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?''',
                            inicio, h['last_seen'], h['lat'] - 0.3, h['lat'] + 0.3, h['lon'] - 0.4, h['lon'] + 0.4)[0]['media']
        red = bd.consulta('SELECT AVG(median_delay) AS media FROM snapshots WHERE ts BETWEEN ? AND ?', inicio, h['last_seen'])[0]['media']
        if cerca is not None:
            vistas.setdefault(h['cause'], []).append((max(0, cerca - (red or 0)), duracion))

    for causa, obs in vistas.items():
        n = len(obs)
        retraso, duracion = BASE[causa]
        perfiles[causa] = {
            'delay': round((retraso * PESO_BASE + sum(o[0] for o in obs)) / (PESO_BASE + n), 1),
            'duration': round((duracion * PESO_BASE + sum(o[1] for o in obs)) / (PESO_BASE + n), 1),
            'n_hist': n, 'source': 'prior+histórico'}


def explicar(inc, foto, bd):
    """Obtiene la causa probable y las pruebas en las que se basa."""
    causa, confianza, pruebas = inc.cause, 'baja', []
    if inc.cause_evidence:
        confianza = 'alta'
        pruebas.append(f"El texto del aviso menciona: {', '.join(inc.cause_evidence)}.")
    if inc.typical_duration_min:
        pruebas.append(f'Duración típica de incidencias similares en el núcleo: {inc.typical_duration_min:.0f} min.')

    avisos = [w for w in foto['meteo'] if w.zone == inc.zone and w.level >= 1]
    if avisos:
        peor = max(avisos, key=lambda w: w.level)
        pruebas.append(f'Aviso meteorológico nivel {peor.level} ({peor.kind}) en {peor.area}.')
        if causa in ('otros', 'operativa') and peor.level >= 2:
            causa, confianza = 'meteo', 'media'

    if inc.lat is not None:
        eventos = [e for e in bd.eventos(desde=foto['ts'] - timedelta(hours=2), limite=300) if e['zone'] == inc.zone]
        if eventos:
            unidades = Counter(e['unit'] for e in eventos).most_common(3)
            pruebas.append(f"{len(eventos)} saltos de retraso de material rodante en {inc.zone} en las últimas 2 h "
                           f"(unidades: {', '.join(u for u, _ in unidades)}).")
            if causa in ('otros', 'operativa'):
                causa, confianza = 'averia_tren', 'media'
        historial = [h for h in bd.incidencias(foto['ts'] - timedelta(days=14)) if h['zone'] == inc.zone]
        if historial:
            iguales = sum(h['cause'] == inc.cause for h in historial)
            pruebas.append(f'Histórico 14 días en {inc.zone}: {len(historial)} incidencias, {iguales} de la misma causa.')

    retrasados = [t for t in trenes_cerca(inc, foto['trenes'], inc.radio_km) if t.delay_min >= 10]
    if retrasados:
        pruebas.append(f'{len(retrasados)} trenes con >=10 min de retraso dentro del radio de afección.')
    return {'incident_id': inc.id, 'probable_cause': causa, 'probable_cause_label': CAUSAS[causa], 'classified_cause': inc.cause,
            'confidence': confianza, 'evidence': pruebas, 'operational': inc.operativa}


def misma_linea(inc, t, km):
    """Comprueba si son la misma línea. No vale solo con el nombre ya que hay una C1 en cada núcleo, las de Rodalies son únicas."""
    if not t.line or t.line not in inc.lines:
        return False
    return t.line.startswith('R') or t.zone == inc.zone or km <= 60


def estimar(perfiles, inc, trenes, ahora, previas=None):
    """Calcula los trenes afectados por la incidencia, su probabilidad y el retraso que se les añade."""
    if not inc.operativa or inc.lat is None:
        return {'incident_id': inc.id, 'affected': [], 'summary': {
            'trains_at_risk': 0, 'delay_minutes_total': 0, 'note': 'Incidencia sin efecto en la circulación o sin localización.'}}
    perfil = perfiles[inc.cause]
    gravedad = GRAVEDAD[inc.severity]
    radio = inc.radio_km
    duracion = inc.typical_duration_min or perfil['duration']
    abierta = max(0, (ahora - (inc.start or inc.first_seen or ahora)).total_seconds() / 60)
    queda = max(15, duracion - abierta)
    # Si lleva mucho más tiempo de lo normal no podemos saber cuándo acabará
    se_alarga = abierta > duracion * 1.5

    afectados = []
    for t in trenes:
        km = distancia_km(inc.lat, inc.lon, t.lat, t.lon)
        citado = t.train_id in inc.affected_trains
        linea = misma_linea(inc, t, km)
        if km > radio * 3 and not citado and not linea:
            continue
        se_acerca = None
        previa = (previas or {}).get(t.train_id)
        if previa:
            se_acerca = km < distancia_km(inc.lat, inc.lon, previa['lat'], previa['lon']) - 0.2
        cercania = math.exp(-km / radio)
        prob = min(0.98, cercania * (0.45 if se_acerca is False else 1))
        if citado:
            prob = max(prob, 0.9)
        if linea:
            prob = max(prob, 0.6)
            cercania = max(cercania, 0.5)
        extra = perfil['delay'] * gravedad * cercania * (0.35 if se_acerca is False else 1) * min(1, queda / max(duracion, 1)) ** 0.5
        if prob < 0.15 and extra < 2:
            continue
        afectados.append({
            'train_id': t.train_id, 'product': t.product, 'group': t.group, 'distance_km': round(km, 1), 'approaching': se_acerca,
            'current_delay': t.delay_min, 'probability': round(prob, 2), 'estimated_extra_delay_min': round(extra, 1),
            'estimated_total_delay_min': round(t.delay_min + extra * prob, 1), 'units': t.units, 'origin': t.origin, 'destination': t.destination})
    afectados.sort(key=lambda a: (-a['probability'], -a['estimated_extra_delay_min']))
    en_riesgo = [a for a in afectados if a['probability'] >= 0.5]
    return {
        'incident_id': inc.id,
        'cause': inc.cause,
        'model': {'base_delay_min': perfil['delay'], 'expected_duration_min': round(duracion), 'calibration': perfil['source'],
                  'n_historical': perfil['n_hist'], 'radius_km': radio, 'severity_factor': gravedad},
        'elapsed_min': round(abierta),
        'expected_remaining_min': None if se_alarga else round(queda),
        'expected_resolution': None if se_alarga else (ahora + timedelta(minutes=queda)).isoformat(timespec='minutes'),
        'affected': afectados[:60],
        'summary': {
            'trains_at_risk': len(en_riesgo),
            'trains_considered': len(afectados),
            'delay_minutes_total': round(sum(a['estimated_extra_delay_min'] * a['probability'] for a in afectados)),
            'max_extra_delay_min': max((a['estimated_extra_delay_min'] for a in afectados), default=0),
            'by_group': dict(Counter(a['group'] for a in en_riesgo)),
        },
    }


def texto_fin(estimacion):
    if estimacion.get('expected_remaining_min') is not None:
        return f"resolución prevista en {estimacion['expected_remaining_min']} min"
    horas = estimacion.get('elapsed_min', 0) / 60
    tiempo = f'{horas / 24:.0f} días' if horas >= 48 else f'{horas:.0f} h'
    return f'sin previsión de fin (lleva abierta {tiempo})'
