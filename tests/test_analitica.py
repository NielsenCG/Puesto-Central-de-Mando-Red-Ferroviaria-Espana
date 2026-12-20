"""Pruebas de las anomalías, el impacto de las incidencias y las predicciones."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from app import anomalias, impacto, prediccion, rankings
from app.bd import BD
from tests.conftest import AHORA, crear_incidencia, crear_tren


def alertas_de(trenes, saltos=(), tipo=None):
    alertas = anomalias.detectar_alertas(trenes, [], [], list(saltos), AHORA)
    return [a for a in alertas if tipo in (None, a.kind)]


# Pruebas de las anomalías

def test_retraso_anomalo_frente_a_su_grupo():
    trenes = [crear_tren(f'c{i}', 2) for i in range(10)] + [crear_tren('tarde', 40)]
    assert [t.train_id for t, _ in anomalias.retrasos_anomalos(trenes)] == ['tarde']


@pytest.mark.parametrize('hace,saltos', [(timedelta(minutes=5), 1), (timedelta(hours=3), 0), (timedelta(seconds=20), 0)])
def test_salto_de_retraso(hace, saltos):
    previas = {'A': {'ts': (AHORA - hace).isoformat(), 'delay': 3}}
    assert len(anomalias.saltos_de_retraso(previas, [crear_tren('A', 20)], AHORA)) == saltos


def test_retraso_propagado_o_puntual():
    juntos = [crear_tren(f'm{i}', 15, lat=40.4 + i / 100) for i in range(3)]
    tipos = anomalias.clasificar_retrasos([*juntos, crear_tren('bcn', 25, lat=41.38, lon=2.17), crear_tren('en_hora', 1)])
    assert tipos == {'m0': 'propagado', 'm1': 'propagado', 'm2': 'propagado', 'bcn': 'puntual'}


def test_los_trenes_de_un_grupo_van_en_una_alerta():
    normales = [crear_tren(f'ok{i}', 2, lat=37.0, lon=-6.0 + i / 2) for i in range(10)]
    grupo = [crear_tren(f'm{i}', 20 + i, lat=40.4 + i / 100) for i in range(3)]
    alertas = alertas_de([*normales, *grupo, crear_tren('m_grave', 50, lat=40.45), crear_tren('bcn', 25, lat=41.38, lon=2.17)])
    assert {a.trains[0] for a in alertas if a.kind == 'retraso_anomalo'} == {'bcn', 'm_grave'}
    (propagado,) = [a for a in alertas if a.kind == 'retraso_propagado']
    assert 'm_grave' in propagado.detail


def test_dos_grupos_en_la_misma_zona_son_dos_alertas():
    trenes = [crear_tren(f'{lon}{i}', 20, lat=40.4 + i / 100, lon=lon) for lon in (-3.0, -4.5) for i in range(4)]
    assert len({a.id for a in alertas_de(trenes, tipo='retraso_propagado')}) == 2


def test_un_salto_sin_intervalo_no_se_lo_inventa():
    t = crear_tren('A', 20)
    (salto,) = alertas_de([t], saltos=[(t, 11, 0)], tipo='salto_retraso')
    assert 'en 0 min' not in salto.title and 'de golpe' in salto.title


# Pruebas del impacto

def estimar(inc, trenes):
    return impacto.estimar(impacto.perfiles_base(), inc, trenes, AHORA)


def test_el_impacto_baja_con_la_distancia():
    e = estimar(crear_incidencia(), [crear_tren('cerca', 5, lat=40.41), crear_tren('lejos', 5, lat=40.8)])
    cerca, lejos = (next(a for a in e['affected'] if a['train_id'] == i) for i in ('cerca', 'lejos'))
    assert cerca['estimated_extra_delay_min'] >= lejos['estimated_extra_delay_min'] and cerca['probability'] >= lejos['probability']
    assert e['summary']['trains_at_risk'] >= 1 and e['summary']['delay_minutes_total'] > 0


def test_la_c1_de_otra_ciudad_no_se_ve_afectada():
    lejos = crear_tren('bilbao', 0, lat=43.26, lon=-2.93, line='C1', zone='Bilbao')
    cerca = crear_tren('madrid', 0, lat=40.9, line='C1')
    e = estimar(crear_incidencia(severity=2, lines=['C1']), [lejos, cerca])
    assert [a['train_id'] for a in e['affected']] == ['madrid']


def test_una_incidencia_antigua_no_promete_acabar_en_15_minutos():
    vieja = estimar(crear_incidencia(start=AHORA - timedelta(days=300)), [crear_tren('a', 5)])
    assert vieja['expected_remaining_min'] is None and '300 días' in impacto.texto_fin(vieja)
    assert estimar(crear_incidencia(), [crear_tren('a', 5)])['expected_remaining_min'] > 60


def test_calibrar_no_se_deja_llevar_por_avisos_de_meses():
    bd = BD(':memory:')
    bd.guardar_ciclo(AHORA, 'live', [crear_tren('a', 20)], [crear_incidencia(first_seen=AHORA - timedelta(days=400))])
    bd.guardar_ciclo(AHORA + timedelta(minutes=1), 'live', [crear_tren('a', 20)], [])
    perfiles = impacto.perfiles_base()
    impacto.calibrar(perfiles, bd, AHORA + timedelta(minutes=1))
    assert perfiles['averia_infra']['n_hist'] == 1
    assert perfiles['averia_infra']['duration'] < 3 * impacto.BASE['averia_infra'][1]


# Pruebas del modelo de retrasos

def test_mas_retraso_es_mas_riesgo():
    foto = {'trenes': [crear_tren('a', 0), crear_tren('b', 14)], 'incidencias': [], 'meteo': []}
    b, a = prediccion.predecir_retrasos(prediccion.ModeloRetrasos(), foto, {}, {}, AHORA)
    assert (b['train_id'], a['train_id']) == ('b', 'a')
    assert 0 <= a['probability_severe_30min'] < b['probability_severe_30min'] <= 1


def test_el_modelo_aprende():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(600, len(prediccion.VARIABLES)))
    modelo = prediccion.ModeloRetrasos()
    modelo.entrenar(X, (X[:, 0] + 0.5 * X[:, 1] > 0.8).astype(float))
    assert modelo.estado['auc'] > 0.75


def test_sin_datos_el_modelo_vuelve_a_los_pesos_iniciales():
    rng = np.random.default_rng(1)
    X = rng.random((600, len(prediccion.VARIABLES))) * 10
    # Depende de una variable que al principio tiene poco peso
    y = (X[:, 10] > 7).astype(float)
    modelo = prediccion.ModeloRetrasos()
    modelo.entrenar(X, y)
    assert modelo.estado['mode'] == 'entrenado'
    # Con tan pocos datos no se puede entrenar, pasa si la aplicación ha estado varios días apagada
    modelo.entrenar(X[:5], y[:5])
    assert modelo.estado['mode'] == 'a priori' and modelo.estado['auc'] is None
    assert np.allclose(modelo.probabilidad(X), prediccion.ModeloRetrasos().probabilidad(X))


def test_se_entrena_con_el_historico_de_otra_semana():
    bd = BD(':memory:')
    for m in range(60):
        trenes = [crear_tren(str(i), 2 + (m // 2 if i % 4 == 0 else 0)) for i in range(40)]
        bd.guardar_ciclo(AHORA - timedelta(days=7) + timedelta(minutes=m), 'live', trenes, [])
    modelo = prediccion.ModeloRetrasos()
    modelo.entrenar(*prediccion.ejemplos(bd, AHORA))
    assert modelo.estado['n_train'] > 200


def test_auc():
    assert prediccion.auc(np.array([0.1, 0.2, 0.8, 0.9]), np.array([0, 0, 1, 1])) == 1
    p, y = np.full(6, 0.5), np.array([1, 0, 1, 0, 0, 1])
    # Si hay empates no importa el orden
    assert prediccion.auc(p, y) == prediccion.auc(p[::-1], y[::-1]) == 0.5


def test_hora_punta_en_hora_espanola():
    assert prediccion.hora_punta(datetime(2026, 7, 1, 5, 30, tzinfo=UTC)) == 1  # 07:30 en verano
    assert prediccion.hora_punta(datetime(2026, 1, 15, 5, 30, tzinfo=UTC)) == 0  # 06:30 en invierno


# Pruebas de las averías y las zonas

def test_horas_de_servicio():
    assert prediccion.horas_servicio(1200, 3, 60) == pytest.approx(1 / 3)
    assert prediccion.horas_servicio(None, 120, 60) == 2  # bases antiguas
    assert prediccion.horas_servicio(None, 0, 60) == 0.05  # para no dividir por cero


def test_la_tasa_de_averias_solo_cuenta_las_horas_recientes():
    bd = BD(':memory:')
    for inicio in (AHORA - timedelta(days=60), AHORA):
        for m in range(0, 61, 10):
            bd.guardar_ciclo(inicio + timedelta(minutes=m), 'live', [crear_tren('03152', 0, units=['112001'])], [])
    (r,) = prediccion.riesgo_averias(bd, 60, AHORA + timedelta(hours=1))
    assert r['service_hours'] == pytest.approx(1.25, abs=0.06)  # después del parón suma como máximo 15 min


def test_la_prevision_de_zona_no_se_infla():
    trenes = [crear_tren(str(i), 10 if i < 3 else 0) for i in range(10)]
    viejas = [crear_incidencia(str(i), start=AHORA - timedelta(days=90)) for i in range(20)]
    (z,) = prediccion.prevision_zonas(BD(':memory:'), trenes, viejas, AHORA)
    assert z['forecast_delayed_1h'] == 3
    (z,) = prediccion.prevision_zonas(BD(':memory:'), trenes, [crear_incidencia(str(i)) for i in range(20)], AHORA)
    assert 3 < z['forecast_delayed_1h'] <= 10  # no puede haber más retrasados que trenes


# Pruebas de todo junto con el simulador

def test_el_simulador_llena_los_rankings(demo):
    c = demo.cache
    assert demo.listo and demo.foto['trenes']
    assert 0 <= c['zonas'][0]['incidence_index'] <= 100
    assert c['retrasos'] and all(0 <= r['probability_severe_30min'] <= 1 for r in c['retrasos'])
    assert all(0 <= r['probability_event_4h'] <= 1 and r['risk_level'] in ('ALTO', 'MEDIO', 'BAJO') for r in c['averias'])
    assert rankings.puntualidad(demo.foto['trenes'])


def test_analisis_de_una_incidencia(demo):
    inc = next(i for i in demo.foto['incidencias'] if i.operativa)
    a = demo.analizar_incidencia(inc.id)
    assert a['explanation']['classified_cause'] == inc.cause and a['explanation']['evidence']
    assert 'trains_at_risk' in a['impact']['summary'] and a['procedures']
