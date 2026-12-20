"""Funciones auxiliares de texto, fechas, distancias y zonas."""

import math
import unicodedata
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

MADRID = ZoneInfo('Europe/Madrid')

# Cada tren o incidencia pertenece a la zona más cercana, si está a menos de RADIO_ZONA_KM
ZONAS = [
    ('Madrid', 40.4168, -3.7038), ('Barcelona', 41.3851, 2.1734), ('Valencia', 39.4699, -0.3763), ('Sevilla', 37.3891, -5.9845),
    ('Málaga', 36.7213, -4.4214), ('Bilbao', 43.2630, -2.9350), ('Zaragoza', 41.6488, -0.8891), ('Valladolid', 41.6523, -4.7245),
    ('Galicia', 42.8782, -8.5448), ('Asturias', 43.3614, -5.8494), ('Murcia', 37.9922, -1.1307), ('Alicante', 38.3452, -0.4810),
    ('Córdoba', 37.8882, -4.7794), ('Extremadura', 38.8794, -6.9707), ('Castilla-La Mancha', 39.8628, -4.0273),
    ('Cantabria', 43.4623, -3.8100), ('Navarra-La Rioja', 42.6, -2.0), ('León', 42.5987, -5.5671), ('Tarragona', 41.1189, 1.2445),
    ('Girona', 41.9794, 2.8214), ('Granada-Almería', 37.1773, -3.5986), ('Cádiz', 36.5271, -6.2886), ('Huelva', 37.2614, -6.9447),
    ('Burgos', 42.3439, -3.6969), ('Salamanca', 40.9701, -5.6635),
]
RADIO_ZONA_KM = 140

# Nombres que usan las fuentes para cada núcleo o región, sin tildes
NUCLEOS = {
    'madrid': 'Madrid', 'barcelona': 'Barcelona', 'rodalies': 'Barcelona', 'valencia': 'Valencia', 'sevilla': 'Sevilla',
    'malaga': 'Málaga', 'bilbao': 'Bilbao', 'san sebastian': 'Bilbao', 'sansebastian': 'Bilbao', 'asturias': 'Asturias',
    'santander': 'Cantabria', 'cantabria': 'Cantabria', 'murcia': 'Murcia', 'murcia/alicante': 'Murcia', 'cadiz': 'Cádiz',
    'zaragoza': 'Zaragoza',
}
REGIONES = {
    'madrid': 'Madrid', 'cataluna': 'Barcelona', 'catalunya': 'Barcelona', 'valencia': 'Valencia', 'comunidad valenciana': 'Valencia',
    'c. valenciana': 'Valencia', 'andalucia': 'Sevilla', 'norte': 'Bilbao', 'pais vasco': 'Bilbao', 'galicia': 'Galicia',
    'asturias': 'Asturias', 'aragon': 'Zaragoza', 'castilla y leon': 'Valladolid', 'castilla-la mancha': 'Castilla-La Mancha',
    'murcia': 'Murcia', 'extremadura': 'Extremadura', 'cantabria': 'Cantabria', 'navarra': 'Navarra-La Rioja',
}


def normalizar(texto):
    """Pasa el texto a minúsculas y le quita las tildes."""
    texto = unicodedata.normalize('NFD', (texto or '').lower())
    return ''.join(c for c in texto if unicodedata.category(c) != 'Mn').replace('\x92', "'")


def iso(fecha):
    return fecha.astimezone(UTC).isoformat(timespec='seconds')


def hora_madrid(fecha):
    """Pasa la fecha a la hora española, ya que en el código usamos siempre UTC."""
    if isinstance(fecha, str):
        fecha = datetime.fromisoformat(fecha)
    if not fecha.tzinfo:
        fecha = fecha.replace(tzinfo=UTC)
    return fecha.astimezone(MADRID)


def distancia_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(a))


def en_espana(lat, lon):
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return False
    return 27 <= lat <= 44.5 and -18.5 <= lon <= 4.6


def zona_de(lat, lon):
    if not en_espana(lat, lon):
        return 'Otras'
    km, zona = min((distancia_km(lat, lon, zlat, zlon), nombre) for nombre, zlat, zlon in ZONAS)
    return zona if km <= RADIO_ZONA_KM else 'Otras'


def zona_de_texto(nucleo=None, regiones=None):
    if nucleo and normalizar(nucleo.strip()) in NUCLEOS:
        return NUCLEOS[normalizar(nucleo.strip())]
    for region in regiones or []:
        if normalizar(region.strip()) in REGIONES:
            return REGIONES[normalizar(region.strip())]
    return None


def serie_de(unidad):
    """Obtiene la serie de la unidad, que son las tres primeras cifras. La unidad 120054 es de la serie 120."""
    cifras = ''.join(c for c in unidad if c.isdigit())
    return cifras[:3] if len(cifras) >= 4 else cifras or unidad
