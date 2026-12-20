"""Pruebas del arranque, los enlaces a Grafana y Prometheus y los archivos de Docker."""

import socket
import time

import httpx
import pytest

import app.__main__ as arranque
from app import enlaces, metricas
from app.config import RAIZ

yaml = pytest.importorskip('yaml')


# Pruebas del arranque

def arrancar(monkeypatch, argumentos, modo):
    arrancados, abiertos = [], []
    monkeypatch.setattr('sys.argv', ['app', *argumentos])
    monkeypatch.setattr(arranque, 'modo_en_marcha', lambda url: modo)
    monkeypatch.setattr(arranque.uvicorn, 'run', lambda *a, **k: arrancados.append(k['port']))
    monkeypatch.setattr(arranque.webbrowser, 'open', abiertos.append)
    arranque.principal()
    return arrancados, abiertos


def test_puerto_ocupado(monkeypatch):
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        s.listen()
        puerto = s.getsockname()[1]
        # Si el puerto lo usa otra aplicación coge el siguiente que esté libre
        arrancados, _ = arrancar(monkeypatch, ['--port', str(puerto)], None)
        assert arrancados and arrancados[0] > puerto
        # Si lo usa esta misma aplicación no se arranca otra vez, solo se abre
        assert arrancar(monkeypatch, ['--port', str(puerto), '--open'], 'live') == ([], [f'http://127.0.0.1:{puerto}'])


# Pruebas de los enlaces

def comprobar(responder):
    with httpx.Client(transport=httpx.MockTransport(responder)) as cliente:
        return enlaces.comprobar_enlaces(cliente)


def test_enlaces_de_este_proyecto():
    def responder(peticion):
        # Con localhost se prueba primero IPv6 y en Windows tarda más
        assert peticion.url.host == '127.0.0.1'
        if 'dashboards' in peticion.url.path:
            return httpx.Response(200, json={'dashboard': {'uid': enlaces.PANEL}})
        return httpx.Response(200, json={'status': 'success', 'data': {'result': [{'value': [0, '42']}]}})

    r = comprobar(responder)
    assert r['grafana']['url'] == f'http://localhost:3300/d/{enlaces.PANEL}'
    assert r['prometheus']['url'] == 'http://localhost:9390'


def test_otra_aplicacion_en_esos_puertos():
    def responder(peticion):
        if 'dashboards' in peticion.url.path:
            return httpx.Response(404, json={'message': 'Dashboard not found'})
        return httpx.Response(200, text='<html>otra aplicación</html>')

    r = comprobar(responder)
    assert all(x['url'] is None and x['status'] == 'otro_servicio' for x in r.values())


def test_nada_en_esos_puertos():
    def responder(peticion):
        raise httpx.ConnectError('refused', request=peticion)

    r = comprobar(responder)
    assert all(x['status'] == 'sin_servicio' and 'docker compose' in x['note'] for x in r.values())


def test_la_peticion_no_espera_a_la_comprobacion(monkeypatch):
    def lenta(cliente):
        time.sleep(0.5)
        return enlaces.resultado('ok', 'ok')

    monkeypatch.setattr(enlaces, 'comprobar_enlaces', lenta)
    monkeypatch.setattr(enlaces, 'estado', {'resultado': None, 'hora': 0, 'mirando': False})
    t0 = time.perf_counter()
    assert enlaces.enlaces()['grafana']['status'] == 'comprobando'
    assert time.perf_counter() - t0 < 0.2
    limite = time.monotonic() + 5
    while enlaces.enlaces()['grafana']['status'] != 'ok' and time.monotonic() < limite:
        time.sleep(0.05)
    assert enlaces.enlaces()['grafana']['url'].endswith(enlaces.PANEL)


def test_los_contadores_empiezan_en_cero():
    # Si no empiezan en 0 Grafana no cuenta el primer evento de cada tipo
    valor = metricas.REGISTRO.get_sample_value
    assert valor('cc_rag_queries_total', {'hit': 'no'}) is not None
    assert valor('cc_agent_tool_calls_total', {'tool': 'ranking_zonas', 'status': 'error'}) is not None
    assert valor('cc_guardrail_events_total', {'stage': 'entrada', 'reason': 'inyeccion'}) is not None


# Pruebas de Docker

def leer(nombre):
    return yaml.safe_load((RAIZ / nombre).read_text('utf-8'))


@pytest.mark.parametrize('nombre', ['docker-compose.yml', 'docker-compose.monitoring.yml'])
def test_los_volumenes_existen(nombre):
    servicios = leer(nombre)['services']
    assert {'prometheus', 'grafana'} <= set(servicios)
    carpetas = [v.split(':')[0] for s in servicios.values() for v in s.get('volumes', [])]
    assert all((RAIZ / c).exists() for c in carpetas if c.startswith('./'))


def test_monitorizacion_en_sus_propios_puertos():
    servicios = leer('docker-compose.monitoring.yml')['services']
    assert 'app' not in servicios
    assert servicios['grafana']['ports'] == ['${GRAFANA_PORT:-3300}:3000']
    assert servicios['prometheus']['ports'] == ['${PROMETHEUS_PORT:-9390}:9090']
    assert leer('monitoring/prometheus.local.yml')['scrape_configs'][0]['static_configs'][0]['targets'] == ['host.docker.internal:8000']
    assert leer('monitoring/grafana/provisioning/datasources/prometheus.yml')['datasources'][0]['url'] == 'http://prometheus:9090'


def test_el_dockerfile_arranca_la_aplicacion():
    assert 'app.main:app' in (RAIZ / 'Dockerfile').read_text('utf-8')
