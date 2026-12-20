"""Configuración de las pruebas. Usamos el simulador, la base de datos en memoria y el agente sin Claude."""

import os
from datetime import UTC, datetime

# Tiene que ir antes de importar la aplicación porque la configuración se lee al importarla
os.environ.update(DATA_MODE='demo', DB_PATH=':memory:', LLM_MODE='offline', ANTHROPIC_API_KEY='', SENTINEL_USE_LLM='false',
                  DEMO_HISTORY_HOURS='3', RATE_LIMIT_PER_MINUTE='1000')

import pytest

from app import agente, herramientas
from app import main as servidor
from app.config import cfg
from app.modelos import Incidencia, Tren
from app.red import Red, red

AHORA = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)


@pytest.fixture(scope='session')
def demo():
    """Devuelve la red con unas horas simuladas. La usan todas las pruebas, por lo que no hay que modificarla."""
    red.generar_historico()
    return red


@pytest.fixture
def crear_red(monkeypatch):
    """Crea una red vacía para meterle los datos a mano. Durante la prueba la usan también las herramientas y la API."""
    def crear(bd=None, modo='live'):
        monkeypatch.setattr(cfg, 'data_mode', modo)
        nueva = Red()
        if bd:
            nueva.bd = bd
            nueva.averias_apuntadas = bd.averias_ya_apuntadas()
        monkeypatch.setattr(herramientas, 'red', nueva)
        monkeypatch.setattr(servidor, 'red', nueva)
        return nueva
    return crear


@pytest.fixture
def preguntar():
    agente.sesiones.clear()
    return agente.preguntar


def crear_tren(codigo, retraso, lat=40.4, lon=-3.7, group='cercanias', **campos):
    return Tren(**{'train_id': codigo, 'product': group.upper(), 'group': group, 'lat': lat, 'lon': lon, 'delay_min': retraso,
                   'zone': 'Madrid', 'ts': AHORA, **campos})


def crear_incidencia(codigo='inc1', **campos):
    return Incidencia(**{'id': codigo, 'source': 'test', 'title': 'Incidencia de prueba', 'text': 'Avería en la señalización', 'severity': 3,
                         'cause': 'averia_infra', 'zone': 'Madrid', 'lat': 40.4, 'lon': -3.7, 'first_seen': AHORA, 'start': AHORA, **campos})


# Datos con el mismo formato que las APIs

def crear_radar(codigo='03152', retraso=12, units=('112001',), lat=40.4, lon=-3.7, **campos):
    return {'trainCode': codigo, 'type': 'long_distance', 'latitude': lat, 'longitude': lon, 'delayMinutes': retraso, 'productName': 'AVE',
            'rollingStock': list(units), **campos}


def crear_aviso(codigo='A1', texto='Avería en la señalización', **campos):
    return {'id': codigo, 'title': 'Aviso', 'text': texto, 'level': 'afecta', 'svc': {'nucleo': 'madrid'}, **campos}


def crear_crudo(trenes, alertas=(), incidencias=()):
    return {'radar_fleet': {'trains': trenes}, 'trenalia_trains': {'trains': []}, 'trenalia_alerts': {'alerts': list(alertas)},
            'trenalia_incidents': {'incidents': list(incidencias)}, 'trenalia_risks': {'warnings': []}, 'errors': {}}
