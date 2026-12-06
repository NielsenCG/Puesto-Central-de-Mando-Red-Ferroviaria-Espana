"""Utilidades geográficas: distancias y asignación de zonas operativas.

Las "zonas" son áreas operativas aproximadas alrededor de los grandes nodos de la red
(no son límites administrativos exactos). Cada punto se asigna al nodo más cercano,
con un radio máximo; si queda fuera, se etiqueta por cuadrante peninsular.
"""

from __future__ import annotations

import math

# (nombre de zona, lat, lon)
ZONE_NODES: list[tuple[str, float, float]] = [
    ("Madrid", 40.4168, -3.7038),
    ("Barcelona", 41.3851, 2.1734),
    ("Valencia", 39.4699, -0.3763),
    ("Sevilla", 37.3891, -5.9845),
    ("Málaga", 36.7213, -4.4214),
    ("Bilbao", 43.2630, -2.9350),
    ("Zaragoza", 41.6488, -0.8891),
    ("Valladolid", 41.6523, -4.7245),
    ("Galicia", 42.8782, -8.5448),
    ("Asturias", 43.3614, -5.8494),
    ("Murcia", 37.9922, -1.1307),
    ("Alicante", 38.3452, -0.4810),
    ("Córdoba", 37.8882, -4.7794),
    ("Extremadura", 38.8794, -6.9707),
    ("Castilla-La Mancha", 39.8628, -4.0273),
    ("Cantabria", 43.4623, -3.8100),
    ("Navarra-La Rioja", 42.6, -2.0),
    ("León", 42.5987, -5.5671),
    ("Tarragona", 41.1189, 1.2445),
    ("Girona", 41.9794, 2.8214),
    ("Granada-Almería", 37.1773, -3.5986),
    ("Cádiz", 36.5271, -6.2886),
    ("Huelva", 37.2614, -6.9447),
    ("Burgos", 42.3439, -3.6969),
    ("Salamanca", 40.9701, -5.6635),
]

NUCLEO_ZONES = {
    "madrid": "Madrid",
    "barcelona": "Barcelona",
    "rodalies": "Barcelona",
    "valencia": "Valencia",
    "sevilla": "Sevilla",
    "malaga": "Málaga",
    "bilbao": "Bilbao",
    "san sebastian": "Bilbao",
    "asturias": "Asturias",
    "santander": "Cantabria",
    "cantabria": "Cantabria",
    "murcia": "Murcia",
    "murcia/alicante": "Murcia",
    "cadiz": "Cádiz",
    "zaragoza": "Zaragoza",
}

REGION_ZONES = {
    "madrid": "Madrid",
    "cataluña": "Barcelona",
    "catalunya": "Barcelona",
    "valencia": "Valencia",
    "comunidad valenciana": "Valencia",
    "andalucía": "Sevilla",
    "andalucia": "Sevilla",
    "norte": "Bilbao",
    "país vasco": "Bilbao",
    "galicia": "Galicia",
    "asturias": "Asturias",
    "aragón": "Zaragoza",
    "castilla y león": "Valladolid",
    "murcia": "Murcia",
    "extremadura": "Extremadura",
    "cantabria": "Cantabria",
    "navarra": "Navarra-La Rioja",
}

SPAIN_BBOX = (27.0, -18.5, 44.5, 4.6)  # lat_min, lon_min, lat_max, lon_max (incluye Canarias)
MAX_ZONE_RADIUS_KM = 140.0


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def in_spain(lat: float | None, lon: float | None) -> bool:
    if lat is None or lon is None:
        return False
    lat_min, lon_min, lat_max, lon_max = SPAIN_BBOX
    return lat_min <= lat <= lat_max and lon_min <= lon <= lon_max


def assign_zone(lat: float | None, lon: float | None) -> str:
    if not in_spain(lat, lon):
        return "Otras"
    best, best_d = "Otras", float("inf")
    for name, zlat, zlon in ZONE_NODES:
        d = haversine_km(lat, lon, zlat, zlon)  # type: ignore[arg-type]
        if d < best_d:
            best, best_d = name, d
    return best if best_d <= MAX_ZONE_RADIUS_KM else "Otras"


def zone_from_text(nucleo: str | None = None, regions: list[str] | None = None) -> str | None:
    if nucleo:
        z = NUCLEO_ZONES.get(nucleo.strip().lower())
        if z:
            return z
    for reg in regions or []:
        z = REGION_ZONES.get(reg.strip().lower())
        if z:
            return z
    return None
