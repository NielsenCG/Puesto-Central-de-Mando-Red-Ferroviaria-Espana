"""Limpia los datos que llegan de las APIs y los convierte en trenes, incidencias, avisos y alertas."""

import re
import zlib
from datetime import UTC, datetime

from app.modelos import Alerta, AvisoMeteo, Incidencia, Tramo, Tren
from app.utiles import ZONAS, en_espana, hora_madrid, normalizar, zona_de, zona_de_texto

GRUPOS = {
    'alta velocidad': 'ave', 'ave': 'ave', 'avlo': 'avlo', 'avant': 'avant', 'alvia': 'alvia', 'euromed': 'euromed',
    'intercity': 'intercity', 'media distancia': 'md', 'regional': 'md', 'cercanias': 'cercanias',
    'rodalies': 'cercanias', 'ouigo': 'ouigo', 'iryo': 'iryo',
}

# Se queda con la primera causa que coincida con el texto
CAUSAS = [
    ('atropello', r'\b(arrollamiento|atropello|persona en la via|arrollad[oa])\b'),
    ('robo_cable', r'\b(robo de cable|sustraccion de cable|robo)\b'),
    ('meteo', r'\b(temporal|nieve|nevada|hielo|lluvia|inundaci\w+|viento|dana|tormenta|niebla|meteorolog\w+)\b'),
    ('averia_tren', r'\b(averia (del|de un|de|en el|en un) tren|tren averiado|material rodante|averia de material|incidencia (tecnica )?en el tren|fallo del tren)\b'),
    ('averia_infra', r'\b(catenaria|senalizacion|desvio|averia (en la|de la) (via|infraestructura|instalacion)|incidencia en la (via|infraestructura)|problema tecnico en la infraestructura|enclavamiento|circuito de via|averia)\b'),
    ('obras', r'\b(obras?|trabajos de (mejora|mantenimiento)|renovacion de via|mejora en la infraestructura)\b'),
    ('operativa', r'\b(incidencia operativa|regulacion|falta de personal|causas operativas|demoras?|retrasos?)\b'),
    ('accesibilidad', r'\b(ascensor|escalera mecanica|escaleras mecanicas|rampa|accesibilidad|fuera de servicio)\b'),
    ('informativa', r'\b(horario|nuevo servicio|cambio de anden|venta de billetes|informacion)\b'),
]
NIVELES = {'info': 1, 'aviso': 1, 'afecta': 2, 'grave': 3, 'warning': 2, 'critical': 3}
PALABRAS_GRAVES = r'\b(interrumpid\w+|suspendid\w+|cortad\w+|sin servicio|no prestar\w+ servicio|via unica)\b'
ATRIBUCION = 'Datos: Renfe y ADIF vía Trenalia (trenalia.org) y RadarDeTrenes (radardetrenes.com).'
FUENTES = ('trenalia_trains', 'trenalia_incidents', 'trenalia_alerts', 'trenalia_risks', 'radar_fleet')


def lista(datos, clave):
    valor = datos.get(clave) if isinstance(datos, dict) else None
    return [x for x in valor if isinstance(x, dict)] if isinstance(valor, list) else []


def intentar(funcion, *args):
    """Limpia cada registro. Si uno está mal se descarta y continúa con el siguiente."""
    try:
        return funcion(*args)
    except (TypeError, ValueError, AttributeError, KeyError):
        return None


def entero(valor, defecto=None):
    try:
        return int(valor)
    except (TypeError, ValueError, OverflowError):
        return defecto


def minutos(valor):
    """Convierte el retraso a minutos, como mínimo -15 y como máximo 720."""
    try:
        return max(-15, min(720, round(float(valor))))
    except (TypeError, ValueError, OverflowError):
        return None


def leer_fecha(texto):
    if not texto or not isinstance(texto, str):
        return None
    try:
        fecha = datetime.fromisoformat(re.sub(r'(\.\d{6})\d+', r'\1', texto.replace('Z', '+00:00')))
    except ValueError:
        return None
    return fecha if fecha.tzinfo else fecha.replace(tzinfo=UTC)


def leer_epoch(valor):
    try:
        return datetime.fromtimestamp(float(valor), tz=UTC) if valor else None
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def hhmm(texto):
    fecha = leer_fecha(texto)
    return hora_madrid(fecha).strftime('%H:%M') if fecha else None


def grupo_de(producto, grupo=None):
    if grupo and grupo.lower() in GRUPOS.values():
        return grupo.lower()
    producto = normalizar(producto)
    for nombre, g in GRUPOS.items():
        if nombre in producto:
            return g
    return 'otros'


def clasificar_causa(texto):
    """Devuelve la causa y las palabras del aviso por las que se ha elegido."""
    for causa, patron in CAUSAS:
        hallados = [m.group() for m in re.finditer(patron, normalizar(texto))]
        if hallados:
            return causa, sorted(set(hallados))[:5]
    return 'otros', []


def gravedad(nivel, gravedad_fuente, texto, tipo):
    g = max(NIVELES.get((nivel or '').lower(), 1), entero(gravedad_fuente, 1))
    if tipo == 'train':
        g = max(g, 2)
    if tipo != 'access' and re.search(PALABRAS_GRAVES, normalizar(texto)):
        g = 3
    return max(1, min(3, g))


# Trenes

def flota_sin_repetidos(datos):
    """RadarDeTrenes repite algunos trenes, nos quedamos con el que tiene las unidades."""
    flota = {}
    for t in lista(datos, 'trains'):
        codigo = str(t.get('trainCode') or '').strip()
        if not codigo or not en_espana(t.get('latitude'), t.get('longitude')):
            continue
        if codigo not in flota or (t.get('rollingStock') and not flota[codigo].get('rollingStock')):
            flota[codigo] = t
    return flota


def tren_de_radar(codigo, t, ahora):
    return Tren(
        train_id=codigo, product=t.get('productName') or 'Desconocido',
        group='cercanias' if t.get('type') == 'commuter' else grupo_de(t.get('productName')),
        origin=t.get('originName'), destination=t.get('destinationName'),
        lat=float(t['latitude']), lon=float(t['longitude']), zone=zona_de(t['latitude'], t['longitude']),
        delay_min=minutos(t.get('delayMinutes')) or 0, next_station=t.get('nextStationName'), next_arrival=hhmm(t.get('nextStationArrival')),
        line=t.get('line'), units=list(dict.fromkeys(str(u) for u in t.get('rollingStock') or [] if u)),
        ts=leer_fecha(t.get('timestamp')) or ahora, sources=['radardetrenes'])


def tren_de_trenalia(codigo, t, ahora):
    siguiente = t.get('next') or {}
    return Tren(
        train_id=codigo, product=t.get('product') or 'Desconocido', group=grupo_de(t.get('product'), t.get('group')),
        operator=t.get('company') or 'Renfe', origin=(t.get('origin') or {}).get('name'), destination=(t.get('dest') or {}).get('name'),
        lat=float(t['lat']), lon=float(t['lon']), zone=zona_de(t['lat'], t['lon']),
        delay_min=minutos(t.get('delay')) or 0, projected_delay_min=minutos(t.get('projectedDelay')),
        next_station=siguiente.get('name'), next_arrival=siguiente.get('arrival'), ts=ahora, sources=['trenalia'])


def limpiar_trenes(radar, trenalia, ahora):
    """Une las dos fuentes por el número de tren. La posición y las unidades son de Radar y el retraso oficial de Trenalia."""
    trenes = {}
    for codigo, t in flota_sin_repetidos(radar).items():
        trenes[codigo] = intentar(tren_de_radar, codigo, t, ahora)
    trenes = {c: t for c, t in trenes.items() if t}

    for t in lista(trenalia, 'trains'):
        codigo = str(t.get('id') or '').strip()
        tren = trenes.get(codigo)
        if not codigo:
            continue
        if not tren:
            if en_espana(t.get('lat'), t.get('lon')):
                tren = intentar(tren_de_trenalia, codigo, t, ahora)
                if tren:
                    trenes[codigo] = tren
            continue
        tren.projected_delay_min = minutos(t.get('projectedDelay'))
        if t.get('delaySource') == 'renfe' and minutos(t.get('delay')) is not None:
            tren.delay_min = minutos(t.get('delay'))
        tren.operator = str(t.get('company') or tren.operator)
        if tren.group == 'otros':
            tren.group = intentar(grupo_de, t.get('product'), t.get('group')) or 'otros'
        if 'trenalia' not in tren.sources:
            tren.sources.append('trenalia')
    return list(trenes.values())


# Incidencias, meteorología y alertas

def limpiar_incidencia(i, ahora):
    texto = (i.get('text') or i.get('title') or '').strip()
    titulo = (i.get('title') or texto[:80]).strip()
    svc = i.get('svc') or {}
    if not texto or svc.get('expired'):
        return None
    causa, pistas = clasificar_causa(f'{titulo}. {texto}')
    if svc.get('kind') == 'access':
        causa, pistas = 'accesibilidad', pistas or ['acceso']

    tramos = []
    for s in svc.get('segments') or []:
        for p in (s.get('from') or {}, s.get('to') or {}):
            if en_espana(p.get('lat'), p.get('lon')):
                tramos.append(Tramo(from_name=p.get('name'), lat=p['lat'], lon=p['lon']))
    puntos = [(t.lat, t.lon) for t in tramos]
    puntos += [(e['lat'], e['lon']) for e in svc.get('stations') or [] if en_espana(e.get('lat'), e.get('lon'))]

    lat = lon = None
    zona = 'Otras'
    if puntos:
        lat = sum(p[0] for p in puntos) / len(puntos)
        lon = sum(p[1] for p in puntos) / len(puntos)
        zona = zona_de(lat, lon)
    if zona == 'Otras':
        zona = zona_de_texto(svc.get('nucleo'), i.get('regions')) or 'Otras'
    if lat is None and zona != 'Otras':
        lat, lon = next((zlat, zlon) for nombre, zlat, zlon in ZONAS if nombre == zona)

    lineas = (svc.get('lines') or []) + ([i['line']] if i.get('line') else [])
    duracion = (svc.get('typical') or {}).get('medianMin')
    return Incidencia(
        id=str(i.get('id') or f"sin-id-{zlib.crc32(f'{titulo}|{texto}'.encode()):08x}"), source=i.get('source') or 'desconocida',
        title=titulo, text=texto, level=i.get('level') or 'info', severity=gravedad(i.get('level'), svc.get('severity'), texto, svc.get('kind')),
        kind=svc.get('kind'), cause=causa, cause_evidence=pistas, lines=list(dict.fromkeys(lineas)), nucleo=svc.get('nucleo'),
        zone=zona, lat=lat, lon=lon, segments=tramos,
        affected_trains=[str(t.get('matched')) for t in svc.get('trains') or [] if t.get('matched')],
        typical_duration_min=float(duracion) if duracion else None,
        start=leer_epoch(i.get('start')) or leer_fecha(i.get('pubDate')), first_seen=leer_fecha(i.get('firstSeen')) or ahora)


def limpiar_incidencias(datos, ahora):
    incidencias = [intentar(limpiar_incidencia, i, ahora) for i in lista(datos, 'incidents')]
    return list({i.id: i for i in incidencias if i}.values())


def limpiar_aviso(w):
    area, tipo = w.get('area') or '?', w.get('type') or 'meteo'
    zona = zona_de_texto(None, [w['region']] if w.get('region') else None)
    if not zona:
        zona = next((nombre for nombre, _, _ in ZONAS if normalizar(nombre) in normalizar(area)), 'Otras')
    return AvisoMeteo(id=str(w.get('id') or f'{area}-{tipo}'), level=entero(w.get('levelN') or 1, 1), kind=tipo, area=area, zone=zona,
                      description=(w.get('description') or '')[:300], onset=w.get('onset'), expires=w.get('expires'))


def limpiar_meteo(datos):
    """Limpia los avisos. Si hay varios de la misma área y tipo se queda con el de mayor nivel."""
    avisos = {}
    for w in lista(datos, 'warnings'):
        a = intentar(limpiar_aviso, w)
        if a and ((a.area, a.kind) not in avisos or avisos[a.area, a.kind].level < a.level):
            avisos[a.area, a.kind] = a
    return list(avisos.values())


def limpiar_alerta(a, ahora):
    return Alerta(
        id=f"trenalia:{a.get('id')}", ts=ahora, kind='salto_retraso' if a.get('kind') == 'jump' else str(a.get('kind') or 'aviso'),
        severity=min(3, entero(a.get('level') or 1, 1) + 1), title=a.get('title') or 'Alerta de red', trains=[str(t) for t in a.get('trains') or []],
        lat=a.get('lat'), lon=a.get('lon'), zone=zona_de(a.get('lat'), a.get('lon')), source='trenalia',
        detail=f"+{a.get('gained', '?')} min en {a.get('minutes', '?')} min (inferencia de Trenalia)")


def limpiar_todo(crudo, ahora=None, modo='live'):
    """Limpia todos los datos y devuelve la foto de la red en ese momento, es la que usa el resto del código."""
    ahora = ahora or datetime.now(UTC)
    atribucion = ATRIBUCION
    for clave in ('trenalia_incidents', 'trenalia_trains'):
        if isinstance(crudo.get(clave), dict) and crudo[clave].get('attribution'):
            atribucion = str(crudo[clave]['attribution'])
    alertas = [intentar(limpiar_alerta, a, ahora) for a in lista(crudo.get('trenalia_alerts'), 'alerts')]
    return {
        'ts': ahora,
        'modo': modo,
        'trenes': limpiar_trenes(crudo.get('radar_fleet'), crudo.get('trenalia_trains'), ahora),
        'incidencias': limpiar_incidencias(crudo.get('trenalia_incidents'), ahora),
        'meteo': limpiar_meteo(crudo.get('trenalia_risks')),
        'alertas_externas': [a for a in alertas if a],
        'fuentes': {f: {'ok': crudo.get(f) is not None, 'error': crudo.get('errors', {}).get(f)} for f in FUENTES},
        'atribucion': atribucion,
    }
