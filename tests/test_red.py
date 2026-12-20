"""Pruebas del ciclo completo y de las posiciones del mapa."""

from datetime import timedelta

import pytest

from app import red as modulo_red
from app.bd import BD
from app.config import Ajustes, cfg
from tests.conftest import AHORA, crear_aviso, crear_crudo, crear_radar

SALTO = {'id': 'jump:03152', 'kind': 'jump', 'level': 1, 'trains': ['03152'], 'gained': 10, 'minutes': 5}


def ciclo(red, trenes, minutos=0, **datos):
    red.ciclo(crear_crudo(trenes, **datos), AHORA + timedelta(minutes=minutos), entrenar=False)


# Pruebas de los eventos y las alertas

def test_un_salto_repetido_cuenta_una_vez(crear_red):
    red = crear_red()
    # Trenalia repite el mismo aviso durante varios ciclos
    for m in range(5):
        ciclo(red, [crear_radar()], m, alertas=[SALTO])
    assert len(red.bd.eventos('112001')) == 1
    ciclo(red, [crear_radar()], 120, alertas=[SALTO])
    assert len(red.bd.eventos('112001')) == 2  # si pasan dos horas ya es otro salto


@pytest.mark.parametrize('ganado,esperado', [(12, 12), (None, 10)])
def test_minutos_de_un_salto_externo(crear_red, ganado, esperado):
    red = crear_red()
    ciclo(red, [crear_radar()], alertas=[{**SALTO, 'gained': ganado}])
    assert [e['delta'] for e in red.bd.eventos('112001')] == [esperado]


def test_una_averia_no_se_repite_al_reiniciar(crear_red):
    bd = BD(':memory:')
    # Se arranca dos veces con la misma base de datos
    for m in range(2):
        ciclo(crear_red(bd), [crear_radar()], m, incidencias=[crear_aviso(texto='Avería del tren 03152')])
    assert [e['kind'] for e in bd.eventos('112001')] == ['averia_reportada']


def test_las_alertas_se_cierran_pero_un_salto_aguanta_un_rato(crear_red):
    red = crear_red()
    ciclo(red, [crear_radar(retraso=2)])
    ciclo(red, [crear_radar(retraso=60)], 2)
    assert {a.kind for a in red.cache['alertas']} == {'salto_retraso', 'retraso_anomalo'}
    ciclo(red, [crear_radar(retraso=1)], 4)
    assert {a.kind for a in red.cache['alertas']} == {'salto_retraso'}


def test_el_historial_de_un_tren_no_mezcla_el_de_ayer(crear_red):
    red = crear_red()
    ciclo(red, [crear_radar(retraso=50)], -24 * 60)
    ciclo(red, [crear_radar(retraso=3)])
    assert [h['delay'] for h in red.tren('03152')['history']] == [3]


# Pruebas de cuando falla una fuente

def test_que_falle_una_fuente_no_significa_que_no_haya_incidencias(crear_red):
    red = crear_red()
    caida = {**crear_crudo([crear_radar()]), 'trenalia_incidents': None, 'errors': {'trenalia_incidents': 'timeout'}}
    ciclo(red, [crear_radar()], incidencias=[crear_aviso()])
    red.ciclo(caida, AHORA + timedelta(minutes=1), entrenar=False)
    assert [i.id for i in red.foto['incidencias']] == ['A1']
    # Tiene que seguir avisando de que la fuente falla
    assert not red.resumen()['sources']['trenalia_incidents']['ok']
    red.ciclo(caida, AHORA + timedelta(hours=2), entrenar=False)
    # Después de dos horas los datos ya no sirven
    assert red.foto['incidencias'] == []


def test_vuelve_a_los_datos_reales_cuando_responden(crear_red, tmp_path, monkeypatch):
    respuestas = {'ahora': {'radar_fleet': None, 'trenalia_trains': None, 'errors': {'x': 'sin red'}}}
    monkeypatch.setattr(modulo_red.fuentes, 'descargar_todo', lambda: respuestas['ahora'])
    monkeypatch.setattr(modulo_red, 'CICLOS_REINTENTO', 1)
    monkeypatch.setattr(cfg, 'db_path', tmp_path / 't.db')
    monkeypatch.setattr(cfg, 'demo_history_hours', 1)
    red = crear_red()
    red.ciclo()
    assert red.modo == 'demo' and len(red.foto['trenes']) > 1
    respuestas['ahora'] = crear_crudo([crear_radar()])
    red.ciclo()
    assert red.modo == 'live' and [t.train_id for t in red.foto['trenes']] == ['03152']
    # En la base de datos real no puede haber datos simulados
    assert red.bd.recuento()['train_obs'] == 1
    red.ciclo()
    red.cerrar()


def test_base_del_simulador_en_uso(tmp_path, monkeypatch):
    def bloqueado(self, missing_ok=False):
        raise PermissionError('WinError 32')

    monkeypatch.setattr('pathlib.Path.unlink', bloqueado)
    monkeypatch.setattr(cfg, 'db_path', tmp_path / 't.db')
    assert modulo_red.ruta_bd('demo') == ':memory:'


def test_entrena_en_el_primer_ciclo(crear_red, monkeypatch):
    red, llamadas = crear_red(), []

    def entrenar():
        red.toca_entrenar = False
        llamadas.append(1)

    monkeypatch.setattr(red, 'entrenar', entrenar)
    for m in range(3):
        red.ciclo(crear_crudo([crear_radar()]), AHORA + timedelta(minutes=m))
    assert llamadas == [1]


def test_el_env_no_depende_de_la_carpeta_actual():
    assert Ajustes.model_config['env_file'].is_absolute()


# Pruebas de las posiciones del mapa

@pytest.fixture
def red_simulada(crear_red, monkeypatch):
    monkeypatch.setattr(cfg, 'demo_history_hours', 1)
    red = crear_red(modo='demo')
    red.generar_historico()
    return red


def test_cada_ciclo_publica_las_posiciones(red_simulada):
    pos = red_simulada.posiciones
    assert pos['seq'] >= 1 and pos['ts'] and len(pos['trains']) == len(red_simulada.foto['trenes'])
    assert [type(x) for x in pos['trains'][0]] == [str, float, float, int, str]


def test_si_nada_se_mueve_no_se_publica(red_simulada, monkeypatch):
    red, seq = red_simulada, red_simulada.posiciones['seq']
    movidos = {t.train_id: (t.lat + 0.01, t.lon + 0.01) for t in red.foto['trenes']}
    monkeypatch.setattr(red.sim, 'posiciones', lambda fecha: movidos)
    assert red.refrescar_posiciones() and red.posiciones['seq'] == seq + 1
    assert not red.refrescar_posiciones() and red.posiciones['seq'] == seq + 1


def test_el_simulador_mueve_los_trenes(red_simulada):
    sim = red_simulada.sim
    antes, despues = sim.posiciones(sim.ahora), sim.posiciones(sim.ahora + timedelta(minutes=10))
    assert antes.keys() == despues.keys()
    assert sum(antes[c] != despues[c] for c in antes) > len(antes) / 2


def test_posiciones_reales(crear_red, monkeypatch):
    red = crear_red()
    ciclo(red, [crear_radar('1001'), crear_radar('1002', lat=41.0)])
    flota = {'trains': [{'trainCode': '1001', 'latitude': 40.0, 'longitude': -3.5}, {'trainCode': 'FUERA', 'latitude': 0.0, 'longitude': 0.0}]}
    monkeypatch.setattr(modulo_red.fuentes, 'descargar_flota', lambda: flota)
    assert red.refrescar_posiciones()
    assert {t[0]: (t[1], t[2]) for t in red.posiciones['trains']} == {'1001': (40.0, -3.5), '1002': (41.0, -3.7)}
