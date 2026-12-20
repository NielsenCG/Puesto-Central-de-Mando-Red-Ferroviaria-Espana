"""Comprueba que Grafana y Prometheus son los de este proyecto antes de poner los enlaces en la interfaz.

Lo comprobamos porque otras aplicaciones pueden usar los mismos puertos. Se hace en otro hilo ya que puede tardar.
"""

import threading
import time

import httpx

from app.config import cfg

# Identificador del dashboard de Grafana
PANEL = 'centro-control-ferroviario'
NOTAS = {
    'ok': '',
    'sin_servicio': 'no está en marcha (se arranca con docker compose)',
    'otro_servicio': 'en esa dirección responde otra aplicación; revisa el puerto configurado',
    'comprobando': 'comprobando',
}
estado = {'resultado': None, 'hora': 0, 'mirando': False}


def comprobar(cliente, url, es_nuestro, params=None):
    try:
        # Usamos 127.0.0.1 porque localhost prueba primero con IPv6 y tarda más
        r = cliente.get(url.replace('//localhost', '//127.0.0.1', 1), params=params)
    except httpx.HTTPError:
        return 'sin_servicio'
    try:
        return 'ok' if r.status_code == 200 and es_nuestro(r.json()) else 'otro_servicio'
    # Si la respuesta no es un JSON o es distinta a la que esperamos, es otra aplicación
    except (ValueError, AttributeError, TypeError):
        return 'otro_servicio'


def resultado(estado_grafana, estado_prometheus):
    grafana, prometheus = cfg.grafana_url.rstrip('/'), cfg.prometheus_url.rstrip('/')
    return {
        'grafana': {'status': estado_grafana, 'url': f'{grafana}/d/{PANEL}' if estado_grafana == 'ok' else None,
                    'address': grafana, 'note': NOTAS[estado_grafana]},
        'prometheus': {'status': estado_prometheus, 'url': prometheus if estado_prometheus == 'ok' else None,
                       'address': prometheus, 'note': NOTAS[estado_prometheus]},
    }


def comprobar_enlaces(cliente):
    grafana = comprobar(cliente, f"{cfg.grafana_url.rstrip('/')}/api/dashboards/uid/{PANEL}",
                        lambda r: (r.get('dashboard') or {}).get('uid') == PANEL)
    prometheus = comprobar(cliente, f"{cfg.prometheus_url.rstrip('/')}/api/v1/query",
                           lambda r: bool((r.get('data') or {}).get('result')), {'query': 'count({__name__=~"cc_.+"})'})
    return resultado(grafana, prometheus)


def refrescar():
    try:
        with httpx.Client(timeout=httpx.Timeout(1.5, connect=0.8), follow_redirects=True) as cliente:
            estado['resultado'] = comprobar_enlaces(cliente)
            estado['hora'] = time.monotonic()
    finally:
        estado['mirando'] = False


def enlaces():
    """Devuelve el último resultado y si es antiguo lo vuelve a comprobar, cada minuto si funciona y cada 10 segundos si no."""
    r = estado['resultado']
    espera = 60 if r and r['grafana']['status'] == r['prometheus']['status'] == 'ok' else 10
    if not estado['mirando'] and (not r or time.monotonic() - estado['hora'] > espera):
        estado['mirando'] = True
        threading.Thread(target=refrescar, daemon=True).start()
    return r or resultado('comprobando', 'comprobando')
