"""Pruebas de la limpieza de los datos, las zonas y la base de datos."""

from datetime import timedelta

import pytest

from app import limpieza
from app.bd import BD
from app.modelos import Alerta
from app.utiles import distancia_km, en_espana, serie_de, zona_de, zona_de_texto
from tests.conftest import AHORA, crear_aviso, crear_crudo, crear_radar, crear_tren


@pytest.mark.parametrize('valor,esperado', [('12.6', 13), (None, None), ('n/a', None), (-500, -15), (99999, 720)])
def test_minutos_de_retraso(valor, esperado):
    assert limpieza.minutos(valor) == esperado


def test_grupo_de_producto():
    assert limpieza.grupo_de('AVE') == 'ave'
    assert limpieza.grupo_de('Cercanías') == 'cercanias'
    assert limpieza.grupo_de('algo raro') == 'otros'


def test_causa_sin_tildes():
    causa, palabras = limpieza.clasificar_causa('Incidencia por ROBO DE CABLE entre Atocha y Villaverde')
    assert causa == 'robo_cable' and palabras
    assert limpieza.clasificar_causa('Texto sin pistas')[0] == 'otros'


def test_gravedad():
    assert limpieza.gravedad('grave', None, '', None) == 3
    assert limpieza.gravedad(None, None, '', 'train') == 2
    assert 1 <= limpieza.gravedad('info', 'nan', '', None) <= 3


def test_zonas():
    assert en_espana(40.4, -3.7)
    assert not en_espana(48.8, 2.35)  # París
    assert not en_espana(None, None) and not en_espana('40.4', None)
    assert 380 < distancia_km(40.4168, -3.7038, 41.3874, 2.1686) < 520  # Madrid-Barcelona
    assert zona_de(40.42, -3.70) == 'Madrid'
    assert serie_de('120054') == '120'


def test_zonas_como_las_escriben_las_fuentes():
    assert zona_de_texto('sansebastian') == 'Bilbao'
    assert zona_de_texto('Málaga') == 'Málaga'
    assert zona_de_texto(None, ['C. Valenciana']) == 'Valencia'
    assert zona_de_texto(None, ['Cataluña']) == zona_de_texto(None, ['Catalunya']) == 'Barcelona'


def test_trenes_de_las_dos_fuentes():
    radar = {'trains': [
        {'trainCode': '03141', 'productName': 'AVE', 'latitude': 40.0, 'longitude': -3.6, 'delayMinutes': 7, 'rollingStock': ['112014'],
         'type': 'longDistance'},
        {'trainCode': 'X', 'productName': 'AVE', 'latitude': 48.8, 'longitude': 2.3},  # fuera de España
        {'trainCode': '', 'latitude': 40.0, 'longitude': -3.6},  # sin código
    ]}
    trenalia = {'trains': [
        {'id': '03141', 'delay': 9, 'delaySource': 'renfe', 'projectedDelay': 11, 'company': 'Renfe'},
        {'id': '22001', 'product': 'Cercanías', 'lat': 41.38, 'lon': 2.17, 'delay': '4'},
    ]}
    trenes = {t.train_id: t for t in limpieza.limpiar_trenes(radar, trenalia, AHORA)}
    assert set(trenes) == {'03141', '22001'}
    ave = trenes['03141']
    assert ave.delay_min == 9 and ave.projected_delay_min == 11  # se usa el dato oficial de Renfe
    assert ave.units == ['112014'] and set(ave.sources) == {'radardetrenes', 'trenalia'}
    assert trenes['22001'].group == 'cercanias' and trenes['22001'].zone == 'Barcelona'


def test_tren_repetido_se_queda_con_el_que_trae_unidades():
    bueno, pobre = crear_radar('15036', 15), crear_radar('15036', 0, units=(), lat=41.1, lon=0.65, type='commuter')
    for orden in ([bueno, pobre], [pobre, bueno]):
        (t,) = limpieza.limpiar_trenes({'trains': orden}, None, AHORA)
        assert (t.delay_min, t.units, t.lat) == (15, ['112001'], 40.4)


def test_incidencias_caducadas_y_causas():
    crudo = {'incidents': [
        {'id': 1, 'source': 'adif', 'title': 'Madrid - Guadalajara', 'text': 'Avería del tren 21501 entre Alcalá y Torrejón', 'level': 'afecta',
         'svc': {'nucleo': 'Madrid', 'kind': 'train'}},
        {'id': 2, 'text': 'Ascensor fuera de servicio', 'svc': {'kind': 'access'}},
        {'id': 3, 'text': 'Ya resuelta', 'svc': {'expired': True}},
        {'id': 4, 'text': ''},
    ]}
    incidencias = {i.id: i for i in limpieza.limpiar_incidencias(crudo, AHORA)}
    assert set(incidencias) == {'1', '2'}
    assert incidencias['1'].cause == 'averia_tren' and incidencias['1'].zone == 'Madrid' and incidencias['1'].operativa
    assert incidencias['2'].cause == 'accesibilidad' and not incidencias['2'].operativa


def test_sin_respuesta_de_las_fuentes():
    foto = limpieza.limpiar_todo({'radar_fleet': None, 'trenalia_trains': None}, AHORA)
    assert foto['trenes'] == [] and foto['incidencias'] == []


def test_los_registros_rotos_se_saltan():
    crudo = crear_crudo([crear_radar(), None, {'trainCode': '9', 'latitude': 40.0, 'longitude': -3.0, 'originName': {'x': 1}}],
                        incidencias=[crear_aviso(), 'texto', crear_aviso('B', svc='x'), {'id': None, 'text': 'Avería sin identificador'}])
    crudo['trenalia_risks'] = {'warnings': [{'area': 'Madrid', 'type': ['a']}, {'area': 'Madrid', 'type': 'nieve', 'levelN': 2}]}
    crudo['trenalia_trains'] = ['no es un objeto']
    foto = limpieza.limpiar_todo(crudo, AHORA)
    assert [t.train_id for t in foto['trenes']] == ['03152']
    assert len(foto['incidencias']) == 2 and all(i.id != 'None' for i in foto['incidencias'])
    assert [w.kind for w in foto['meteo']] == ['nieve']
    (aviso,) = limpieza.limpiar_meteo({'warnings': [{'area': 'Madrid', 'type': 'nieve', 'levelN': 'naranja'}]})
    assert aviso.level == 1


def test_llegadas_en_hora_espanola():
    assert limpieza.hhmm('2026-07-01T10:00:00Z') == '12:00'
    assert limpieza.hhmm('2026-12-19T11:40:00+01:00') == '11:40'


# Pruebas de la base de datos

def crear_alerta(i, ts=AHORA, gravedad=2, tipo='incidencia_multiservicio'):
    return Alerta(id=i, ts=ts, kind=tipo, severity=gravedad, title=i)


def test_una_alerta_no_sale_dos_veces_al_cambiar_la_hora():
    bd = BD(':memory:')
    ids = ['outlier:03152:2026121909', 'outlier:03152:2026121910', 'inc:A:1', 'inc:A:2']
    bd.guardar_alertas([crear_alerta(i, tipo='salto_retraso') for i in ids])
    bd.cerrar_alertas({ids[1], ids[2]}, AHORA - timedelta(minutes=30))
    # Las alertas de las incidencias no se tienen que mezclar entre ellas
    assert {a.id for a in bd.alertas()} == set(ids[1:])


def test_las_alertas_guardan_su_hora_y_las_graves_van_primero():
    bd, luego = BD(':memory:'), AHORA + timedelta(hours=1)
    bd.guardar_alertas([crear_alerta('inc:grave', gravedad=3)])
    bd.guardar_alertas([crear_alerta('inc:grave', luego, 3), crear_alerta('inc:leve', luego)])
    primera, segunda = bd.alertas()
    assert (primera.id, primera.ts) == ('inc:grave', AHORA) and segunda.id == 'inc:leve'


def test_purgar_borra_las_alertas_cerradas():
    bd = BD(':memory:')
    bd.guardar_alertas([crear_alerta(i, AHORA - timedelta(days=30)) for i in ('abierta', 'cerrada')])
    bd.con.execute("UPDATE alerts SET open=0 WHERE id='cerrada'")
    bd.purgar(14, AHORA)
    assert [f['id'] for f in bd.consulta('SELECT id FROM alerts')] == ['abierta']


def test_buscar_unidades():
    bd = BD(':memory:')
    bd.guardar_ciclo(AHORA, 'live', [crear_tren('a', 0, units=['112001', '6B17'])], [])
    assert [u['unit'] for u in bd.unidades('6b17 ')] == ['6B17']
    # El % se busca como texto normal
    assert bd.unidades('%') == [] and len(bd.unidades()) == 2


def test_tiempo_de_servicio():
    bd = BD(':memory:')
    # 5 minutos de servicio y después 3 horas sin verla, que solo cuentan como 15 minutos
    for m in (0, 5, 185):
        bd.guardar_ciclo(AHORA + timedelta(minutes=m), 'demo', [crear_tren('A', 3, units=['103012'])], [])
    (u,) = bd.unidades('103012')
    assert u['n_obs'] == 3 and u['service_s'] == pytest.approx(300 + 900, abs=1)


def test_base_antigua_sin_columna_de_servicio(tmp_path):
    bd = BD(tmp_path / 't.db')
    bd.con.execute('ALTER TABLE unit_obs DROP COLUMN service_s')
    bd.con.commit()
    bd.cerrar()
    bd = BD(tmp_path / 't.db')
    assert 'service_s' in [c['name'] for c in bd.consulta('PRAGMA table_info(unit_obs)')]
    bd.cerrar()


def test_base_antigua_con_saltos_repetidos(tmp_path):
    bd = BD(tmp_path / 't.db')
    for m in (0, 1, 2, 3, 4, 5, 6, 180):
        bd.guardar_eventos(AHORA + timedelta(minutes=m), [('130033', crear_tren('00621', 10), 'salto_retraso', 10, '+10 min')])
    bd.cerrar()
    bd = BD(tmp_path / 't.db')
    assert len(bd.eventos('130033')) == 2  # el primer salto y el de tres horas después
    bd.cerrar()
