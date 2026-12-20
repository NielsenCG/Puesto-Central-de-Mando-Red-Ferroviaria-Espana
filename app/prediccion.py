"""Predice qué trenes van a tener un retraso grave, qué unidades se pueden averiar y cuántos trenes retrasados habrá por zona."""

import math
from collections import Counter
from datetime import UTC, datetime, timedelta

import numpy as np

from app.anomalias import trenes_cerca
from app.impacto import BASE
from app.utiles import distancia_km, hora_madrid, iso

VARIABLES = ['delay', 'trend', 'alta_vel', 'media_dist', 'cercanias', 'inc_cerca', 'inc_sev', 'meteo', 'zona_retraso', 'unidad_eventos', 'hora_punta']
# Pesos puestos a mano, los usamos hasta que se pueda entrenar el modelo
PESOS = np.array([0.16, 0.9, -0.3, 0.2, -0.1, 0.8, 0.5, 0.45, 2.0, 0.6, 0.25])
SESGO = -3.4
GRAVE = 15  # minutos de retraso
HORIZONTE = 30  # minutos que miramos hacia delante
CICLOS_ENTRENAMIENTO = 36 * 60


def tipo_de_tren(grupo):
    return [int(grupo in ('ave', 'avlo', 'avant', 'ouigo', 'iryo', 'euromed')), int(grupo in ('md', 'alvia', 'intercity')), int(grupo == 'cercanias')]


def hora_punta(fecha):
    return int(hora_madrid(fecha).hour in (7, 8, 9, 18, 19, 20))


def tendencia(retraso, retraso_previo, intervalo):
    """Calcula cuánto retraso gana el tren por minuto."""
    if not 0 < intervalo <= 20:
        return 0
    return max(-2, min(4, (retraso - (retraso_previo or 0)) / intervalo))


def tasa_retrasados(retrasos):
    return sum(r >= 10 for r in retrasos) / len(retrasos)


def sigmoide(z):
    return 1 / (1 + np.exp(-np.clip(z, -30, 30)))


# Predicción del retraso grave en los próximos 30 minutos

class ModeloRetrasos:
    """Regresión logística. Empieza con los pesos puestos a mano y cuando hay suficiente histórico se entrena."""

    def __init__(self):
        self.sin_entrenar()

    def sin_entrenar(self, n=0, positivos=0, motivo=None):
        self.w, self.b = PESOS, SESGO
        self.media, self.desv = np.zeros(len(VARIABLES)), np.ones(len(VARIABLES))
        self.estado = {'mode': 'a priori', 'n_train': n, 'n_valid': 0, 'auc': None, 'positives': positivos, 'trained_at': None}
        if motivo:
            self.estado['reason'] = motivo

    def probabilidad(self, X):
        return sigmoide((X - self.media) / self.desv @ self.w + self.b)

    def factores(self, x):
        """Devuelve las cuatro variables que más influyen en la predicción de un tren."""
        pesos = (np.array(x) - self.media) / self.desv * self.w
        factores = [(v, round(float(p), 2)) for v, p in zip(VARIABLES, pesos, strict=True) if abs(p) > 0.05]
        return sorted(factores, key=lambda f: -abs(f[1]))[:4]

    def entrenar(self, X, y):
        n, positivos = len(y), int(y.sum())
        if n == 0:
            return self.sin_entrenar(motivo='sin histórico')
        if n < 200 or positivos < 10 or positivos == n:
            return self.sin_entrenar(n, positivos, 'ejemplos insuficientes para reentrenar')
        # Usamos un 80% para entrenar y el 20% más reciente para validar
        corte = int(n * 0.8)
        X_val, y_val = X[corte:], y[corte:]
        X, y = X[:corte], y[:corte]
        self.sin_entrenar()
        auc_previo = auc(self.probabilidad(X_val), y_val)

        media, desv = X.mean(0), X.std(0) + 1e-6
        Z = (X - media) / desv
        w, b = np.zeros(len(VARIABLES)), math.log((y.mean() + 1e-3) / (1 - y.mean() + 1e-3))
        # Los positivos pesan más ya que hay muy pocos
        peso = np.where(y == 1, (len(y) - y.sum()) / max(y.sum(), 1), 1.0)
        for _ in range(400):
            error = (sigmoide(Z @ w + b) - y) * peso
            w -= 0.3 * (Z.T @ error / len(y) + 1e-3 * w)
            b -= 0.3 * error.mean()
        self.w, self.b, self.media, self.desv = w, b, media, desv

        auc_nuevo = auc(self.probabilidad(X_val), y_val)
        estado = {'mode': 'entrenado', 'n_train': len(y), 'n_valid': len(y_val), 'positives': positivos, 'auc': auc_nuevo,
                  'auc_prior': auc_previo, 'trained_at': iso(datetime.now(UTC))}
        if auc_nuevo is None or (auc_previo is not None and auc_nuevo < auc_previo - 0.01):
            self.sin_entrenar()
            estado |= {'mode': 'a priori', 'auc': auc_previo, 'auc_trained_rejected': auc_nuevo,
                       'reason': 'el modelo reentrenado no mejora al a priori en validación'}
        self.estado = estado


def auc(p, y):
    pos, neg = p[y == 1], p[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return None
    # Si hay empate usamos el rango medio para que no dependa del orden de las filas
    _, indice, veces = np.unique(np.concatenate([pos, neg]), return_inverse=True, return_counts=True)
    rangos = (np.cumsum(veces) - (veces - 1) / 2)[indice]
    return round(float((rangos[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))), 3)


def ejemplos(bd, ahora):
    """Crea los datos de entrenamiento. Para cada observación busca cómo iba el tren media hora después."""
    ultimos = bd.consulta('SELECT ts FROM snapshots WHERE ts <= ? ORDER BY ts DESC LIMIT ?', iso(ahora), CICLOS_ENTRENAMIENTO)
    desde = ultimos[-1]['ts'] if ultimos else iso(ahora)
    filas = bd.consulta('SELECT ts, train_id, grp, zone, lat, lon, delay, units FROM train_obs WHERE ts >= ? ORDER BY ts', desde)
    incidencias = bd.consulta('SELECT first_seen, last_seen, severity, lat, lon FROM incidents WHERE lat IS NOT NULL')
    por_tren, por_zona, eventos = {}, {}, {}
    for f in filas:
        f['delay'] = f['delay'] or 0
        por_tren.setdefault(f['train_id'], []).append(f)
        por_zona.setdefault((f['ts'], f['zone']), []).append(f['delay'])
    tasas = {clave: tasa_retrasados(retrasos) for clave, retrasos in por_zona.items()}
    for e in bd.consulta('SELECT ts, unit FROM unit_events WHERE ts >= ?', desde):
        eventos.setdefault(e['unit'], []).append(e['ts'])

    casos = []
    for obs in por_tren.values():
        fechas = [datetime.fromisoformat(o['ts']) for o in obs]
        j = 0
        for i, o in enumerate(obs):
            if o['delay'] >= GRAVE:
                continue
            while j < len(obs) and fechas[j] < fechas[i] + timedelta(minutes=HORIZONTE - 5):
                j += 1
            if j == len(obs) or fechas[j] > fechas[i] + timedelta(minutes=HORIZONTE + 5):
                continue
            despues = obs[j]['delay']
            empeora = int(despues >= GRAVE and despues - o['delay'] >= 5)
            tend = tendencia(o['delay'], obs[i - 1]['delay'], (fechas[i] - fechas[i - 1]).total_seconds() / 60) if i else 0
            # Solo podemos usar lo que se sabía en ese momento
            graves = [c['severity'] for c in incidencias if c['first_seen'] <= o['ts'] <= c['last_seen']
                      and distancia_km(c['lat'], c['lon'], o['lat'], o['lon']) <= (15 + 15 * c['severity']) * 1.5]
            averias = max(sum(ts < o['ts'] for ts in eventos.get(u, [])) for u in (o['units'] or '').split(','))
            x = [min(o['delay'], 60), tend, *tipo_de_tren(o['grp']), min(len(graves), 3), max(graves, default=0), 0,
                 tasas[o['ts'], o['zone']], min(averias, 3), hora_punta(fechas[i])]
            casos.append((fechas[i], x, empeora))
    casos.sort(key=lambda c: c[0])
    return np.array([c[1] for c in casos], dtype=float), np.array([c[2] for c in casos], dtype=float)


def predecir_retrasos(modelo, foto, previas, eventos, ahora):
    """Calcula la probabilidad de que cada tren llegue a 15 minutos de retraso en la próxima media hora."""
    por_zona = {}
    for t in foto['trenes']:
        por_zona.setdefault(t.zone, []).append(t.delay_min)
    # Guarda la gravedad de las incidencias que tiene cerca cada tren
    cerca = {}
    for i in foto['incidencias']:
        if i.operativa:
            for t in trenes_cerca(i, foto['trenes'], i.radio_km * 1.5):
                cerca.setdefault(t.train_id, []).append(i.severity)

    predicciones = []
    for t in foto['trenes']:
        if t.delay_min >= GRAVE:
            # Si el retraso ya es grave no hace falta predecirlo
            continue
        previa = previas.get(t.train_id)
        tend = tendencia(t.delay_min, previa['delay'], (ahora - datetime.fromisoformat(previa['ts'])).total_seconds() / 60) if previa else 0
        graves = cerca.get(t.train_id, [])
        meteo = max((w.level for w in foto['meteo'] if w.zone == t.zone), default=0)
        averias = max((eventos[u]['n'] for u in t.units if u in eventos), default=0)
        x = [min(t.delay_min, 60), tend, *tipo_de_tren(t.group), min(len(graves), 3), max(graves, default=0), meteo,
             tasa_retrasados(por_zona[t.zone]), min(averias, 3), hora_punta(ahora)]
        esperado = t.delay_min + max(0, tend) * HORIZONTE / 2
        if t.projected_delay_min is not None:
            esperado = max(esperado, t.projected_delay_min)
        predicciones.append({
            'train_id': t.train_id, 'product': t.product, 'group': t.group, 'zone': t.zone, 'current_delay': t.delay_min,
            'probability_severe_30min': round(float(modelo.probabilidad(np.array(x))), 3), 'expected_delay_30min': round(float(esperado), 1),
            'units': t.units, 'drivers': modelo.factores(x), 'origin': t.origin, 'destination': t.destination})
    return sorted(predicciones, key=lambda p: -p['probability_severe_30min'])


# Predicción de las averías de las unidades

def horas_servicio(segundos, observaciones, intervalo_s):
    """Calcula las horas de servicio. Las bases antiguas no guardaban los segundos, en ese caso usamos el número de observaciones."""
    return max((segundos or (observaciones or 1) * intervalo_s) / 3600, 0.05)


def riesgo_averias(bd, intervalo_s, ahora=None):
    """Calcula el riesgo de avería de cada unidad con un modelo Gamma-Poisson. Si tiene poco histórico se parece más a su serie."""
    ahora = ahora or datetime.now(UTC)
    eventos = bd.eventos_por_unidad(ahora)
    servicio = bd.servicio(ahora - timedelta(days=14))
    unidades = bd.consulta('SELECT * FROM unit_obs')
    eventos_serie, horas_serie = Counter(), Counter()
    for u in unidades:
        u['horas'] = horas_servicio(servicio.get(u['unit']), u['n_obs'], intervalo_s)
        u['eventos'] = eventos.get(u['unit'], {'n': 0, 'n24': 0, 'ultimo': None})
        eventos_serie[u['series']] += u['eventos']['n']
        horas_serie[u['series']] += u['horas']
    tasa_total = (sum(eventos_serie.values()) + 1) / (sum(horas_serie.values()) + 10)

    riesgos = []
    for u in unidades:
        tasa_serie = (eventos_serie[u['series']] + tasa_total * 10) / (horas_serie[u['series']] + 10)
        tasa = (u['eventos']['n'] + 6 * tasa_serie) / (u['horas'] + 6)
        p = 1 - math.exp(-tasa * 4)
        riesgos.append({
            'unit': u['unit'], 'series': u['series'], 'events': u['eventos']['n'], 'events_24h': u['eventos']['n24'],
            'service_hours': round(u['horas'], 1), 'rate_per_100h': round(tasa * 100, 2), 'series_rate_per_100h': round(tasa_serie * 100, 2),
            'probability_event_4h': round(p, 3), 'risk_level': 'ALTO' if p >= 0.5 else 'MEDIO' if p >= 0.2 else 'BAJO',
            'relative_to_series': round(tasa / tasa_serie, 2), 'last_event': u['eventos']['ultimo'],
            'last_train': u['last_train'], 'last_zone': u['last_zone'], 'last_delay': u['last_delay']})
    return sorted(riesgos, key=lambda r: (-r['probability_event_4h'], -r['events']))


# Predicción de los trenes retrasados por zona dentro de una hora

def sigue_creciendo(inc, ahora):
    """Comprueba si la incidencia es reciente. Si lleva mucho tiempo abierta su efecto ya se nota en los retrasos actuales."""
    abierta = (ahora - (inc.start or inc.first_seen or ahora)).total_seconds() / 60
    return abierta < (inc.typical_duration_min or BASE[inc.cause][1])


def prevision_zonas(bd, trenes, incidencias, ahora):
    """Suma la tendencia de la última hora y el efecto de las incidencias recientes."""
    filas = bd.consulta('''SELECT ts, zone, SUM(delay >= 5) AS n FROM train_obs WHERE ts >= ?
                           GROUP BY ts, zone ORDER BY ts''', iso(ahora - timedelta(minutes=70)))
    total = Counter(t.zone for t in trenes)
    retrasados = Counter(t.zone for t in trenes if t.delay_min >= 5)
    prevision = []
    for zona in total:
        if zona == 'Otras':
            continue
        puntos = [((datetime.fromisoformat(f['ts']) - ahora).total_seconds() / 60, f['n']) for f in filas if f['zone'] == zona]
        por_hora = float(np.polyfit(*zip(*puntos, strict=True), 1)[0]) * 60 if len(puntos) >= 3 else 0
        abiertas = [i for i in incidencias if i.zone == zona and i.operativa]
        efecto = sum(0.8 * i.severity for i in abiertas if sigue_creciendo(i, ahora))
        n = retrasados[zona]
        previstos = min(total[zona], max(0, n + por_hora * 0.5 + efecto))
        prevision.append({
            'zone': zona, 'trains': total[zona], 'delayed_now': n, 'trend_per_hour': round(por_hora, 2), 'open_incidents': len(abiertas),
            'forecast_delayed_1h': round(float(previstos), 1),
            'direction': '▲ empeora' if previstos > n + 0.5 else '▼ mejora' if previstos < n - 0.5 else '= estable'})
    return sorted(prevision, key=lambda z: -z['forecast_delayed_1h'])
