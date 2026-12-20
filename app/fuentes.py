"""Descarga los datos de las APIs públicas, no hace falta clave.

De Trenalia (https://trenalia.org/api) obtenemos los trenes, incidencias, alertas y riesgos. Piden que se cite su campo attribution.
De RadarDeTrenes (https://radardetrenes.com/docs) obtenemos los trenes en circulación con sus unidades, también los de Cercanías.
"""

import time

import httpx

from app import metricas
from app.config import cfg

cliente = httpx.Client(timeout=cfg.http_timeout_s, follow_redirects=True,
                       headers={'User-Agent': cfg.http_user_agent, 'Accept': 'application/json'})


def contar(datos):
    if isinstance(datos, list):
        return len(datos)
    if isinstance(datos, dict):
        for clave in ('trains', 'incidents', 'alerts', 'warnings'):
            if isinstance(datos.get(clave), list):
                return len(datos[clave])
    return 1


def pedir(fuente, ruta, params=None):
    base = cfg.trenalia_base_url if fuente == 'trenalia' else cfg.radar_base_url
    nombre = f'{fuente}:{ruta}'
    t0 = time.perf_counter()
    try:
        r = cliente.get(f"{base.rstrip('/')}/{ruta}", params=params)
        r.raise_for_status()
        datos = r.json()
    except (httpx.HTTPError, ValueError) as e:
        metricas.apuntar_ingesta(nombre, False, time.perf_counter() - t0, error=str(e))
        raise RuntimeError(f'{nombre}: {e}') from e
    metricas.apuntar_ingesta(nombre, True, time.perf_counter() - t0, contar(datos))
    return datos


def descargar_flota():
    return pedir('radardetrenes', 'fleet')


def descargar_todo():
    """Descarga todas las fuentes. Si una falla se queda en None, se guarda el error y se continúa con las demás."""
    peticiones = {
        'trenalia_trains': ('trenalia', 'trains', {'limit': 1000}),
        'trenalia_incidents': ('trenalia', 'incidents'),
        'trenalia_alerts': ('trenalia', 'alerts'),
        'trenalia_risks': ('trenalia', 'risks'),
        'radar_fleet': ('radardetrenes', 'fleet'),
    }
    crudo = {'errors': {}}
    for clave, peticion in peticiones.items():
        try:
            crudo[clave] = pedir(*peticion)
        except RuntimeError as e:
            crudo[clave] = None
            crudo['errors'][clave] = str(e)
    return crudo
