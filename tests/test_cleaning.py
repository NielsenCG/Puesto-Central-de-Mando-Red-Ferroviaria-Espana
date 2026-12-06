"""Limpieza y normalización de datos crudos de las fuentes públicas."""

from __future__ import annotations

from app.data.cleaning import (
    build_snapshot,
    clamp_delay,
    classify_cause,
    clean_incidents,
    clean_trains,
    incident_severity,
    product_group,
)
from app.data.geo import assign_zone, haversine_km, in_spain
from app.models import unit_series
from tests.conftest import NOW


def test_clamp_delay_handles_garbage_and_limits():
    assert clamp_delay("12.6") == 13
    assert clamp_delay(None) is None
    assert clamp_delay("n/a") is None
    assert clamp_delay(-500) == -15
    assert clamp_delay(99999) == 720


def test_product_group_normalizes_names():
    assert product_group("AVE") == "ave"
    assert product_group("Cercanías") == "cercanias"
    assert product_group("algo raro") == "otros"


def test_classify_cause_detects_keywords_without_accents():
    cause, evidence = classify_cause("Incidencia por ROBO DE CABLE entre Atocha y Villaverde")
    assert cause == "robo_cable"
    assert evidence
    assert classify_cause("Texto sin pistas")[0] == "otros"


def test_incident_severity_bounds():
    assert incident_severity("grave", None, "", None) == 3
    assert incident_severity(None, None, "", "train") == 2
    assert 1 <= incident_severity("info", "nan", "", None) <= 3


def test_geo_helpers():
    assert in_spain(40.4, -3.7)
    assert not in_spain(48.8, 2.35)  # París
    assert not in_spain(None, None)
    assert 380 < haversine_km(40.4168, -3.7038, 41.3874, 2.1686) < 520  # Madrid-Barcelona
    assert assign_zone(40.42, -3.70) == "Madrid"


def test_unit_series():
    assert unit_series("120054") == "120"


def test_clean_trains_merges_sources_and_drops_invalid():
    radar = {"trains": [
        {"trainCode": "03141", "productName": "AVE", "latitude": 40.0, "longitude": -3.6, "delayMinutes": 7,
         "rollingStock": ["112014"], "type": "longDistance"},
        {"trainCode": "X", "productName": "AVE", "latitude": 48.8, "longitude": 2.3},  # fuera de España
        {"trainCode": "", "latitude": 40.0, "longitude": -3.6},  # sin código
    ]}
    trenalia = {"trains": [
        {"id": "03141", "delay": 9, "delaySource": "renfe", "projectedDelay": 11, "company": "Renfe"},
        {"id": "22001", "product": "Cercanías", "lat": 41.38, "lon": 2.17, "delay": "4"},
    ]}
    trains = {t.train_id: t for t in clean_trains(radar, trenalia, NOW)}
    assert set(trains) == {"03141", "22001"}
    ave = trains["03141"]
    assert ave.delay_min == 9 and ave.projected_delay_min == 11  # el dato oficial de Renfe prevalece
    assert ave.units == ["112014"] and set(ave.sources) == {"radardetrenes", "trenalia"}
    assert trains["22001"].group == "cercanias" and trains["22001"].zone == "Barcelona"


def test_clean_incidents_skips_expired_and_classifies():
    raw = {"incidents": [
        {"id": 1, "source": "adif", "title": "Madrid - Guadalajara", "text": "Avería del tren 21501 entre Alcalá y Torrejón", "level": "afecta",
         "svc": {"nucleo": "Madrid", "kind": "train"}},
        {"id": 2, "text": "Ascensor fuera de servicio", "svc": {"kind": "access"}},
        {"id": 3, "text": "Ya resuelta", "svc": {"expired": True}},
        {"id": 4, "text": ""},
    ]}
    incs = {i.id: i for i in clean_incidents(raw, NOW)}
    assert set(incs) == {"1", "2"}
    assert incs["1"].cause == "averia_tren" and incs["1"].zone == "Madrid" and incs["1"].operational
    assert incs["2"].cause == "accesibilidad" and not incs["2"].operational


def test_build_snapshot_tolerates_missing_sources():
    snap = build_snapshot({"radar_fleet": None, "trenalia_trains": None}, NOW, mode="live")
    assert snap.trains == [] and snap.incidents == []
