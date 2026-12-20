"""Rankings de las unidades y series con más eventos, las zonas con más incidencias y la puntualidad de cada producto."""

from collections import Counter
from datetime import timedelta

from app.prediccion import horas_servicio
from app.utiles import iso, serie_de

NOMBRES = {
    'ave': 'AVE', 'avlo': 'Avlo', 'avant': 'Avant', 'alvia': 'Alvia', 'euromed': 'Euromed', 'intercity': 'Intercity',
    'md': 'Media Dist./Regional', 'cercanias': 'Cercanías', 'ouigo': 'Ouigo', 'iryo': 'Iryo', 'otros': 'Otros',
}
PESOS_INDICE = {'delay_sum': 35, 'incident_severity': 25, 'events_24h': 20, 'pct_delayed': 20}


def ranking_unidades(bd, intervalo_s, ahora):
    desde = ahora - timedelta(days=14)
    servicio = bd.servicio(desde)
    filas = bd.consulta('''
        SELECT e.unit, e.series, COUNT(*) AS events, MAX(e.ts) AS last_event, AVG(e.delta) AS avg_jump,
               SUM(e.kind = 'averia_reportada') AS reported, o.n_obs, o.last_train, o.last_zone, o.last_delay
        FROM unit_events e LEFT JOIN unit_obs o ON o.unit = e.unit
        WHERE e.ts >= ? GROUP BY e.unit ORDER BY events DESC, last_event DESC LIMIT 500''', iso(desde))
    for f in filas:
        horas = horas_servicio(servicio.get(f['unit']), f['n_obs'], intervalo_s)
        f['service_hours'] = round(horas, 1)
        f['events_per_100h'] = round(f['events'] / horas * 100, 2)
        f['avg_jump'] = round(f['avg_jump'] or 0, 1)
    return filas


def ranking_series(bd, intervalo_s, ahora):
    desde = ahora - timedelta(days=14)
    eventos = {f['series']: f for f in bd.consulta('''
        SELECT series, COUNT(*) AS n, COUNT(DISTINCT unit) AS unidades FROM unit_events WHERE ts >= ? GROUP BY series''', iso(desde))}
    servicio = Counter()
    for unidad, segundos in bd.servicio(desde).items():
        servicio[serie_de(unidad)] += segundos
    ranking = []
    for f in bd.consulta('''SELECT series, COUNT(*) AS unidades, SUM(n_obs) AS n_obs, AVG(sum_delay * 1.0 / n_obs) AS retraso
                            FROM unit_obs GROUP BY series'''):
        e = eventos.get(f['series'], {'n': 0, 'unidades': 0})
        horas = horas_servicio(servicio[f['series']], f['n_obs'], intervalo_s)
        ranking.append({
            'series': f['series'], 'units_seen': f['unidades'], 'events': e['n'], 'units_with_events': e['unidades'],
            'service_hours': round(horas, 1), 'events_per_100h': round(e['n'] / horas * 100, 2), 'avg_delay': round(f['retraso'] or 0, 1)})
    return sorted(ranking, key=lambda r: (-r['events_per_100h'], -r['events']))


def ranking_zonas(trenes, incidencias, bd, ahora):
    """Calcula un índice de 0 a 100 comparando cada zona con la peor, cada apartado tiene su peso en PESOS_INDICE."""
    zonas = {}

    def zona(nombre):
        return zonas.setdefault(nombre, {'zone': nombre, 'trains': 0, 'delayed': 0, 'delay_sum': 0, 'max_delay': 0, 'incidents': 0,
                                         'incident_severity': 0, 'events_24h': 0, 'incidents_24h': 0,
                                         'avg_delay': 0, 'pct_delayed': 0})

    for t in trenes:
        z = zona(t.zone)
        z['trains'] += 1
        z['delayed'] += t.delay_min >= 5
        z['delay_sum'] += max(0, t.delay_min)
        z['max_delay'] = max(z['max_delay'], t.delay_min)
    for i in incidencias:
        if i.operativa:
            zona(i.zone)['incidents'] += 1
            zona(i.zone)['incident_severity'] += i.severity
    ayer = iso(ahora - timedelta(hours=24))
    for f in bd.consulta('SELECT zone, COUNT(*) AS n FROM unit_events WHERE ts >= ? GROUP BY zone', ayer):
        zona(f['zone'])['events_24h'] = f['n']
    for f in bd.consulta('''SELECT zone, COUNT(*) AS n FROM incidents WHERE last_seen >= ?
                            AND cause NOT IN ('accesibilidad', 'informativa') GROUP BY zone''', ayer):
        zona(f['zone'])['incidents_24h'] = f['n']

    for z in zonas.values():
        if z['trains']:
            z['avg_delay'] = round(z['delay_sum'] / z['trains'], 1)
            z['pct_delayed'] = round(100 * z['delayed'] / z['trains'], 1)
    peor = {campo: max((z[campo] for z in zonas.values()), default=0) or 1 for campo in PESOS_INDICE}
    for z in zonas.values():
        z['incidence_index'] = round(sum(peso * z[campo] / peor[campo] for campo, peso in PESOS_INDICE.items()), 1)
    return sorted(zonas.values(), key=lambda z: -z['incidence_index'])


def puntualidad(trenes):
    grupos = {}
    for t in trenes:
        grupos.setdefault(t.group, []).append(t.delay_min)
    tabla = [{'group': g, 'label': NOMBRES.get(g, g), 'trains': len(r), 'on_time_pct': round(100 * sum(x < 5 for x in r) / len(r), 1),
              'avg_delay': round(sum(r) / len(r), 1), 'max_delay': max(r)} for g, r in grupos.items()]
    return sorted(tabla, key=lambda g: -g['trains'])


def causas(incidencias):
    return [{'cause': causa, 'count': n} for causa, n in Counter(i.cause for i in incidencias).most_common()]
