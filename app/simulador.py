"""Simulador de la red para el modo demo. Devuelve los datos con el mismo formato que las APIs reales.

Para comprobar que las predicciones funcionan hemos hecho que unas unidades se averíen más que otras, que las incidencias
retrasen a los trenes cercanos y que con mal tiempo haya más incidencias.
"""

import math
import random
from datetime import timedelta
from itertools import pairwise

from app.utiles import distancia_km, hora_madrid

ESTACIONES = {
    'atocha': ('Madrid Pta. Atocha', 40.4065, -3.6895),
    'chamartin': ('Madrid Chamartín', 40.4720, -3.6820),
    'guadalajara': ('Guadalajara-Yebes', 40.5911, -3.1797),
    'calatayud': ('Calatayud', 41.3530, -1.6431),
    'zaragoza': ('Zaragoza Delicias', 41.6580, -0.9110),
    'lleida': ('Lleida Pirineus', 41.6205, 0.6330),
    'camptgn': ('Camp de Tarragona', 41.1130, 1.1840),
    'sants': ('Barcelona Sants', 41.3790, 2.1400),
    'ciudadreal': ('Ciudad Real', 38.9850, -3.9270),
    'puertollano': ('Puertollano', 38.6870, -4.1100),
    'cordoba': ('Córdoba', 37.8880, -4.7890),
    'sevilla': ('Sevilla Santa Justa', 37.3920, -5.9750),
    'antequera': ('Antequera Santa Ana', 37.0180, -4.5600),
    'malaga': ('Málaga María Zambrano', 36.7120, -4.4320),
    'cuenca': ('Cuenca Fernando Zóbel', 40.0570, -2.1250),
    'requena': ('Requena-Utiel', 39.4940, -1.1000),
    'valencia': ('València Joaquín Sorolla', 39.4600, -0.3800),
    'segovia': ('Segovia Guiomar', 40.9100, -4.0960),
    'valladolid': ('Valladolid Campo Grande', 41.6450, -4.7300),
    'leon': ('León', 42.5930, -5.5770),
    'oviedo': ('Oviedo', 43.3680, -5.8560),
    'burgos': ('Burgos Rosa Manzano', 42.3460, -3.6880),
    'vitoria': ('Vitoria-Gasteiz', 42.8410, -2.6720),
    'bilbao': ('Bilbao Abando', 43.2610, -2.9300),
    'tarragona': ('Tarragona', 41.1110, 1.2530),
    'castello': ('Castelló de la Plana', 39.9880, -0.0510),
    'zamora': ('Zamora', 41.5100, -5.7400),
    'ourense': ('Ourense', 42.3530, -7.8650),
    'santiago': ('Santiago de Compostela', 42.8700, -8.5450),
    'coruna': ('A Coruña', 43.3540, -8.4100),
    'pamplona': ('Pamplona/Iruña', 42.8240, -1.6620),
    'cadiz': ('Cádiz', 36.5280, -6.2880),
    'huelva': ('Huelva', 37.2650, -6.9450),
    'alcala': ('Alcalá de Henares', 40.4870, -3.3660),
    'fuenlabrada': ('Fuenlabrada', 40.2840, -3.7940),
    'villalba': ('Villalba de Guadarrama', 40.6370, -4.0080),
    'mataro': ('Mataró', 41.5380, 2.4440),
    'granollers': ('Granollers Centre', 41.5980, 2.2880),
    'gandia': ('Gandia', 38.9970, -0.1660),
    'utrera': ('Utrera', 37.1840, -5.7800),
    'muskiz': ('Muskiz', 43.3200, -3.1100),
    'alicante': ('Alacant Terminal', 38.3440, -0.4950),
    'murcia': ('Murcia del Carmen', 37.9750, -1.1290),
}

# Cada corredor tiene: producto, grupo, paradas, velocidad media (km/h), series, número de trenes, línea y núcleo
CORREDORES = [
    ('AVE', 'ave', ['atocha', 'guadalajara', 'calatayud', 'zaragoza', 'lleida', 'camptgn', 'sants'], 230, ['103', '112', '102'], 9, None, None),
    ('Avlo', 'avlo', ['atocha', 'zaragoza', 'sants'], 235, ['106', '112'], 3, None, None),
    ('AVE', 'ave', ['atocha', 'ciudadreal', 'puertollano', 'cordoba', 'sevilla'], 215, ['100', '112', '103'], 7, None, None),
    ('AVE', 'ave', ['atocha', 'ciudadreal', 'cordoba', 'antequera', 'malaga'], 205, ['103', '112'], 5, None, None),
    ('AVE', 'ave', ['atocha', 'cuenca', 'requena', 'valencia'], 210, ['112', '102'], 5, None, None),
    ('Alvia', 'alvia', ['chamartin', 'segovia', 'valladolid', 'leon', 'oviedo'], 150, ['130', '730', '120'], 5, None, None),
    ('Alvia', 'alvia', ['chamartin', 'valladolid', 'burgos', 'vitoria', 'bilbao'], 140, ['130', '120'], 4, None, None),
    ('Alvia', 'alvia', ['chamartin', 'zamora', 'ourense', 'santiago', 'coruna'], 165, ['730', '130'], 4, None, None),
    ('Euromed', 'euromed', ['sants', 'tarragona', 'castello', 'valencia'], 135, ['130', '112'], 3, None, None),
    ('Alvia', 'alvia', ['zaragoza', 'pamplona'], 110, ['120'], 2, None, None),
    ('Media Distancia', 'md', ['sevilla', 'utrera', 'cadiz'], 85, ['449', '599'], 4, None, None),
    ('Media Distancia', 'md', ['sevilla', 'huelva'], 80, ['599', '449'], 3, None, None),
    ('Regional Express', 'md', ['valencia', 'alicante', 'murcia'], 85, ['449', '594'], 3, None, None),
    ('Avant', 'avant', ['cordoba', 'sevilla'], 170, ['104', '114'], 3, None, None),
    ('Cercanías', 'cercanias', ['chamartin', 'atocha', 'alcala', 'guadalajara'], 55, ['465', '463'], 10, 'C2', 'madrid'),
    ('Cercanías', 'cercanias', ['atocha', 'fuenlabrada'], 45, ['465', '446'], 8, 'C5', 'madrid'),
    ('Cercanías', 'cercanias', ['atocha', 'chamartin', 'villalba'], 50, ['463', '450'], 7, 'C8', 'madrid'),
    ('Rodalies', 'cercanias', ['sants', 'mataro'], 45, ['447', '450'], 7, 'R1', 'barcelona'),
    ('Rodalies', 'cercanias', ['sants', 'granollers'], 45, ['447', '463'], 6, 'R2', 'barcelona'),
    ('Cercanías', 'cercanias', ['valencia', 'gandia'], 50, ['447', '463'], 5, 'C1', 'valencia'),
    ('Cercanías', 'cercanias', ['sevilla', 'utrera'], 50, ['446', '463'], 4, 'C1', 'sevilla'),
    ('Cercanías', 'cercanias', ['bilbao', 'muskiz'], 40, ['446'], 4, 'C1', 'bilbao'),
]
# Primeras cifras del número de tren
PREFIJOS = {'ave': '03', 'avlo': '06', 'alvia': '04', 'euromed': '01', 'md': '18', 'avant': '08', 'cercanias': '2'}

# Cada causa tiene su frecuencia, gravedad, duración y retraso en minutos
CAUSAS = {
    'averia_infra': (0.27, 2, 120, 20),
    'averia_tren': (0.20, 2, 60, 15),
    'operativa': (0.18, 1, 45, 12),
    'obras': (0.12, 1, 600, 6),
    'robo_cable': (0.08, 2, 200, 30),
    'meteo': (0.09, 2, 240, 18),
    'atropello': (0.06, 3, 100, 45),
}
TEXTOS = {
    'averia_infra': [
        'Avería en la instalación de señalización entre {a} y {b}. Los trenes circulan con retrasos.',
        'Incidencia en la catenaria entre {a} y {b}. Circulación por vía única con demoras.',
        'Avería de un desvío en las proximidades de {a}. Se prevén retrasos en los trenes del tramo.',
    ],
    'averia_tren': [
        'Avería del tren {tren} entre {a} y {b}. Se ha procedido a la evacuación y transbordo de viajeros.',
        'Incidencia técnica en el tren {tren} a la altura de {a}. Afecta a la circulación del tramo.',
    ],
    'atropello': ['Arrollamiento de una persona entre {a} y {b}. Circulación interrumpida en ambas vías.'],
    'robo_cable': ['Robo de cable entre {a} y {b}. Los trenes circulan con retrasos mientras se repara.'],
    'meteo': [
        'Temporal de viento y lluvia en el entorno de {a}. Limitaciones temporales de velocidad.',
        'Nevada intensa entre {a} y {b}. Circulación con precaución y demoras.',
    ],
    'obras': ['Por obras de mejora en la infraestructura entre {a} y {b}, se modifica el servicio.'],
    'operativa': ['A causa de una incidencia operativa, los trenes con destino {b} circulan con demoras.'],
}
ATRIBUCION = 'Datos simulados (modo demo): no reflejan la red real.'


def distancia(a, b):
    return distancia_km(*ESTACIONES[a][1:], *ESTACIONES[b][1:])


def longitud(paradas):
    return sum(distancia(a, b) for a, b in pairwise(paradas))


def entre(a, b, f):
    """Calcula el punto entre dos estaciones, f es la parte del camino recorrida."""
    (_, lat1, lon1), (_, lat2, lon2) = ESTACIONES[a], ESTACIONES[b]
    return lat1 + f * (lat2 - lat1), lon1 + f * (lon2 - lon1)


def paradas_de(tren):
    """Devuelve las paradas en el sentido en el que va el tren."""
    paradas = CORREDORES[tren['corredor']][2]
    return paradas[::-1] if tren['vuelta'] else paradas


def velocidad(tren):
    return CORREDORES[tren['corredor']][3] * (0.55 if tren['tendencia'] > 0.3 else 1.0)


def posicion(paradas, km):
    """Calcula la latitud, la longitud y el tramo en el que está el tren según los km que lleva."""
    for i, (a, b) in enumerate(pairwise(paradas)):
        tramo = distancia(a, b)
        if km <= tramo:
            return *entre(a, b, km / tramo), i
        km -= tramo
    return *ESTACIONES[paradas[-1]][1:], len(paradas) - 2


class Simulador:
    def __init__(self, semilla, inicio):
        # Con la misma semilla siempre salen los mismos datos
        self.rng = random.Random(semilla)
        self.ahora = inicio
        self.trenes, self.incidencias, self.meteo, self.saltos = [], [], [], []
        self.fragilidad, self.salud = {}, {}
        self.num_incidencia = 0
        self.crear_trenes()

    def crear_trenes(self):
        rng = self.rng
        for c, (_, grupo, paradas, _, series, n, _, _) in enumerate(CORREDORES):
            for k in range(n):
                serie = rng.choice(series)
                unidades = [f"{serie}{rng.randint(1, 24 if grupo == 'cercanias' else 18):03d}"]
                # Algunos trenes llevan dos unidades
                if grupo in ('ave', 'alvia') and rng.random() < 0.12:
                    unidades.append(f'{serie}{rng.randint(1, 30):03d}')
                for u in unidades:
                    # Una de cada diez unidades da muchos más problemas
                    if u not in self.fragilidad:
                        self.fragilidad[u] = rng.choice([0.6, 0.8, 1.0, 1.0, 1.2]) if rng.random() > 0.1 else rng.uniform(3.0, 5.5)
                tren = {'codigo': f'{PREFIJOS[grupo]}{c:02d}{k:02d}', 'corredor': c, 'vuelta': k % 2 == 1, 'unidades': unidades,
                        'km': rng.uniform(0, longitud(paradas)), 'retraso': max(0.0, rng.gauss(3, 4)), 'tendencia': 0.0}
                tren['lat'], tren['lon'], tren['tramo'] = posicion(paradas_de(tren), tren['km'])
                self.trenes.append(tren)

    def posiciones(self, fecha):
        """Calcula dónde está cada tren en esa fecha sin avanzar la simulación, se usa para mover el mapa entre ciclos."""
        horas = max(0.0, (fecha - self.ahora).total_seconds() / 3600)
        return {t['codigo']: posicion(paradas_de(t), min(t['km'] + velocidad(t) * horas, longitud(paradas_de(t))))[:2] for t in self.trenes}

    # Avance de la simulación

    def avanzar(self, minutos):
        rng = self.rng
        self.ahora += timedelta(minutes=minutos)
        self.incidencias = [i for i in self.incidencias if self.ahora < i['inicio'] + timedelta(minutes=i['duracion'])]
        if rng.random() < 0.04 * minutos / 5 or not self.meteo:
            parada = rng.choice(['leon', 'burgos', 'ourense', 'valencia', 'malaga', 'zaragoza', 'bilbao', 'cuenca'])
            self.meteo = [w for w in self.meteo if rng.random() > 0.3][:3]
            self.meteo.append({'parada': parada, 'nivel': rng.choice([1, 1, 2, 2, 3]), 'tipo': rng.choice(['lluvia', 'viento', 'nieve', 'tormentas'])})
        if rng.random() < 0.10 * minutos / 5 and len(self.incidencias) < 9:
            self.nueva_incidencia()
        self.saltos = []
        for t in self.trenes:
            self.avanzar_tren(t, minutos)

    def avanzar_tren(self, t, minutos):
        rng = self.rng
        t['km'] += velocidad(t) * minutos / 60
        # Si ha llegado al final del recorrido vuelve en sentido contrario
        if t['km'] >= longitud(paradas_de(t)):
            t.update(km=0.0, vuelta=not t['vuelta'], retraso=max(0.0, rng.gauss(2, 3)), tendencia=0.0)
        t['lat'], t['lon'], t['tramo'] = posicion(paradas_de(t), t['km'])
        t['retraso'] = max(0.0, t['retraso'] - 0.2 * minutos + rng.gauss(0, 0.6))

        # Las unidades se van desgastando, primero pierden tiempo poco a poco y al final se averían
        for u in t['unidades']:
            desgaste = rng.uniform(0, 0.012 * self.fragilidad[u]) * minutos / 5
            self.salud[u] = max(0.0, self.salud.get(u, 1.0) - desgaste)
        fragilidad = max(self.fragilidad[u] for u in t['unidades'])
        salud = min(self.salud[u] for u in t['unidades'])
        if salud < 0.45:
            t['retraso'] += rng.uniform(0.2, 0.9) * minutos / 5
        if rng.random() < 0.0025 * fragilidad * (6 if salud < 0.3 else 1) * minutos / 5:
            minutos_perdidos = rng.uniform(8, 28)
            t['retraso'] += minutos_perdidos
            self.saltos.append({'tren': t['codigo'], 'minutos': minutos_perdidos, 'lat': t['lat'], 'lon': t['lon']})
            for u in t['unidades']:
                self.salud[u] = 1.0  # se repara
            if fragilidad > 2.5 and rng.random() < 0.35 and len(self.incidencias) < 10:
                self.nueva_incidencia('averia_tren', t)

        ganado = 0.0
        for i in self.incidencias:
            km = distancia_km(t['lat'], t['lon'], i['lat'], i['lon'])
            radio = 25 + 15 * i['gravedad']
            if km < radio:
                abierta = (self.ahora - i['inicio']).total_seconds() / 60
                fuerza = 1.0 if abierta < i['duracion'] * 0.6 else 0.4
                ganado += CAUSAS[i['causa']][3] / 6 * math.exp(-km / (radio / 2)) * fuerza * minutos / 5
        t['tendencia'] = 0.7 * t['tendencia'] + 0.3 * (ganado / max(minutos, 1))
        t['retraso'] = min(t['retraso'] + ganado, 300)

    def nueva_incidencia(self, causa=None, tren=None):
        rng = self.rng
        mal_tiempo = sorted({w['parada'] for w in self.meteo if w['nivel'] >= 2})
        if not causa:
            causa = rng.choices(list(CAUSAS), weights=[c[0] for c in CAUSAS.values()])[0]
            if mal_tiempo and rng.random() < 0.35:
                causa = 'meteo'
        if tren:
            c, paradas, j = tren['corredor'], paradas_de(tren), tren['tramo']
            lat, lon = tren['lat'], tren['lon']
        else:
            if causa == 'meteo' and mal_tiempo:
                parada = rng.choice(mal_tiempo)
                c = rng.choice([n for n, corredor in enumerate(CORREDORES) if parada in corredor[2]])
            else:
                c = rng.randrange(len(CORREDORES))
            paradas = CORREDORES[c][2]
            j = rng.randrange(len(paradas) - 1)
            lat, lon = entre(paradas[j], paradas[j + 1], rng.uniform(0.2, 0.8))
        _, gravedad, duracion, _ = CAUSAS[causa]
        self.num_incidencia += 1
        self.incidencias.append({
            'id': f'SIM-{self.num_incidencia:04d}', 'causa': causa, 'corredor': c, 'lat': lat, 'lon': lon, 'a': paradas[j], 'b': paradas[j + 1],
            'gravedad': min(3, gravedad + (rng.random() < 0.15)), 'inicio': self.ahora, 'duracion': duracion * rng.uniform(0.5, 1.4),
            'tren': tren['codigo'] if tren else ''})

    # Datos con el mismo formato que las APIs

    def datos(self):
        trenes = [self.tren_radar(t) for t in self.trenes]
        largos = [self.tren_trenalia(t) for t in self.trenes if CORREDORES[t['corredor']][1] != 'cercanias']
        avisos = [{'id': f"SIM-MET-{w['parada']}-{w['tipo']}", 'levelN': w['nivel'], 'type': w['tipo'], 'area': ESTACIONES[w['parada']][0],
                   'region': None, 'description': f"Aviso de {w['tipo']} nivel {w['nivel']}"} for w in self.meteo]
        alertas = [{'id': f"jump:{s['tren']}", 'kind': 'jump', 'level': 1 if s['minutos'] < 15 else 2, 'trains': [s['tren']],
                    'gained': round(s['minutos']), 'minutes': 5, 'lat': s['lat'], 'lon': s['lon'],
                    'title': f"Tren {s['tren']} ha ganado {round(s['minutos'])} min de retraso"} for s in self.saltos]
        return {
            'radar_fleet': {'trains': trenes},
            'trenalia_trains': {'trains': largos, 'attribution': ATRIBUCION},
            'trenalia_incidents': {'incidents': [self.incidencia(i) for i in self.incidencias], 'attribution': ATRIBUCION},
            'trenalia_alerts': {'alerts': alertas},
            'trenalia_risks': {'warnings': avisos},
            'errors': {},
        }

    def llegada(self, t):
        return hora_madrid(self.ahora + timedelta(minutes=12 + t['retraso'])).isoformat()

    def tren_radar(self, t):
        producto, grupo, _, _, _, _, linea, _ = CORREDORES[t['corredor']]
        paradas = paradas_de(t)
        return {
            'trainCode': t['codigo'], 'type': 'commuter' if grupo == 'cercanias' else 'long_distance',
            'latitude': round(t['lat'], 6), 'longitude': round(t['lon'], 6), 'timestamp': self.ahora.isoformat().replace('+00:00', 'Z'),
            'originName': ESTACIONES[paradas[0]][0], 'destinationName': ESTACIONES[paradas[-1]][0],
            'nextStationName': ESTACIONES[paradas[t['tramo'] + 1]][0], 'nextStationArrival': self.llegada(t),
            'productName': producto, 'delayMinutes': round(t['retraso']), 'rollingStock': t['unidades'], 'line': linea}

    def tren_trenalia(self, t):
        producto, grupo = CORREDORES[t['corredor']][:2]
        paradas = paradas_de(t)
        return {
            'id': t['codigo'], 'product': producto, 'group': grupo, 'company': 'Renfe', 'delay': round(t['retraso']),
            'projectedDelay': round(t['retraso'] + t['tendencia'] * 30), 'delaySource': 'renfe', 'lat': t['lat'], 'lon': t['lon'],
            'origin': {'name': ESTACIONES[paradas[0]][0]}, 'dest': {'name': ESTACIONES[paradas[-1]][0]},
            'next': {'name': ESTACIONES[paradas[t['tramo'] + 1]][0], 'arrival': self.llegada(t)[11:16]}}

    def incidencia(self, i):
        a, b = ESTACIONES[i['a']][0], ESTACIONES[i['b']][0]
        linea, nucleo = CORREDORES[i['corredor']][6:]
        cerca = [t['codigo'] for t in self.trenes if distancia_km(t['lat'], t['lon'], i['lat'], i['lon']) < 20 + 10 * i['gravedad']]
        return {
            'id': i['id'], 'source': 'Simulador (datos sintéticos)', 'title': f'{a} - {b}',
            'text': self.rng.choice(TEXTOS[i['causa']]).format(a=a, b=b, tren=i['tren']),
            'level': 'afecta' if i['gravedad'] >= 2 else 'aviso', 'start': i['inicio'].timestamp(), 'regions': [], 'line': linea,
            'svc': {
                'kind': 'delay', 'severity': i['gravedad'], 'lines': [linea] if linea else [], 'nucleo': nucleo,
                'segments': [{'role': 'affected', 'from': {'name': a, 'lat': i['lat'], 'lon': i['lon']},
                              'to': {'name': b, 'lat': i['lat'], 'lon': i['lon']}}],
                'stations': [], 'trains': [{'matched': codigo} for codigo in cerca],
                'typical': {'medianMin': CAUSAS[i['causa']][2]}, 'expired': False}}
