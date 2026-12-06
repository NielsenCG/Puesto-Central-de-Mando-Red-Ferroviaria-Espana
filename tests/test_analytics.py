"""Analítica: anomalías, clasificación puntual/propagado, impacto de incidencias y modelos predictivos."""

from __future__ import annotations

from datetime import timedelta

import numpy as np

from app.analytics import anomalies, prediction, rankings
from app.analytics.impact import ImpactModel
from tests.conftest import NOW, make_incident, make_train


def test_delay_outliers_use_group_baseline():
    trains = [make_train(f"c{i}", 2) for i in range(10)] + [make_train("late", 40)]
    out = anomalies.delay_outliers(trains)
    assert [t.train_id for t, _ in out] == ["late"]


def test_delay_jumps_detects_sudden_increase_only_within_window():
    t = make_train("A", 20)
    prev = {"A": {"ts": (NOW - timedelta(minutes=5)).isoformat(), "delay": 3}}
    assert len(anomalies.delay_jumps(prev, [t], NOW)) == 1
    stale = {"A": {"ts": (NOW - timedelta(hours=3)).isoformat(), "delay": 3}}
    assert anomalies.delay_jumps(stale, [t], NOW) == []


def test_clusters_split_propagated_from_isolated():
    near = [make_train(f"m{i}", 15, lat=40.40 + i * 0.01) for i in range(3)]
    far = make_train("bcn", 25, lat=41.38, lon=2.17)
    cls = anomalies.classify_delays([*near, far, make_train("ok", 1)])
    assert all(cls[t.train_id] == "propagado" for t in near)
    assert cls["bcn"] == "puntual"
    assert "ok" not in cls


def test_impact_estimate_decays_with_distance():
    model = ImpactModel()
    inc = make_incident(severity=3)
    close, far = make_train("close", 5, lat=40.41), make_train("far", 5, lat=40.80)
    est = model.estimate(inc, [close, far], NOW)
    by_id = {r["train_id"]: r for r in est["affected"]}
    assert "close" in by_id
    if "far" in by_id:
        assert by_id["close"]["estimated_extra_delay_min"] >= by_id["far"]["estimated_extra_delay_min"]
        assert by_id["close"]["probability"] >= by_id["far"]["probability"]
    assert est["summary"]["trains_at_risk"] >= 1 and est["summary"]["delay_minutes_total"] > 0


def test_risk_model_prior_is_monotonic_in_delay():
    model = prediction.DelayRiskModel()
    ctx = {"incidents": [], "weather": [], "zone_delay": {}, "unit_events": {}, "trend": {}, "now": NOW}
    low = model.features(make_train("a", 0), ctx)
    high = model.features(make_train("b", 14), ctx)
    p = model.predict_proba(np.array([low, high]))
    assert 0 <= p[0] < p[1] <= 1


def test_risk_model_learns_separable_data():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(600, len(prediction.FEATURES)))
    y = (X[:, 0] + 0.5 * X[:, 1] > 0.8).astype(float)
    status = prediction.DelayRiskModel().fit(X, y)
    assert status["auc"] is None or status["auc"] > 0.75


def test_auc_helper():
    assert prediction._auc(np.array([0.1, 0.2, 0.8, 0.9]), np.array([0, 0, 1, 1])) == 1.0


def test_pipeline_produces_rankings_and_predictions(network):
    c = network.cache
    assert network.ready and network.snapshot.trains
    assert c["zones_ranking"] and 0 <= c["zones_ranking"][0]["incidence_index"] <= 100
    assert c["delay_predictions"] and all(0 <= r["probability_severe_30min"] <= 1 for r in c["delay_predictions"])
    for r in c.get("failure_predictions", []):
        assert 0 <= r["probability_event_4h"] <= 1 and r["risk_level"] in {"ALTO", "MEDIO", "BAJO"}
    assert rankings.products_punctuality(network.snapshot.trains)


def test_incident_analysis_explains_and_estimates(network):
    ops = [i for i in network.snapshot.incidents if i.operational]
    assert ops, "el simulador debe generar incidencias operativas"
    analysis = network.incident_analysis(ops[0].id)
    assert analysis["explanation"]["classified_cause"] == ops[0].cause
    assert analysis["explanation"]["evidence"]
    assert "trains_at_risk" in analysis["impact"]["summary"]
    assert analysis["procedures"], "debe sugerir procedimientos de la base documental"
