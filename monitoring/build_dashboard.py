"""Genera monitoring/grafana/dashboards/centro-control.json (dashboard de Grafana versionado como código).

Uso: python monitoring/build_dashboard.py
"""

from __future__ import annotations

import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
OUT = Path(__file__).parent / "grafana" / "dashboards" / "centro-control.json"


def stat(pid, title, expr, x, y, unit="short", w=4, thresholds=None):
    return {
        "id": pid, "type": "stat", "title": title, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": 4},
        "targets": [{"refId": "A", "expr": expr, "datasource": DS}],
        "fieldConfig": {"defaults": {"unit": unit, "color": {"mode": "thresholds"},
                                     "thresholds": {"mode": "absolute", "steps": thresholds or [{"color": "orange", "value": None}]}},
                        "overrides": []},
        "options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area"},
    }


def ts(pid, title, targets, x, y, unit="short", w=12, h=8):
    return {
        "id": pid, "type": "timeseries", "title": title, "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": leg, "datasource": DS} for i, (e, leg) in enumerate(targets)],
        "fieldConfig": {"defaults": {"unit": unit, "custom": {"lineWidth": 2, "fillOpacity": 10}}, "overrides": []},
        "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}},
    }


def row(pid, title, y):
    return {"id": pid, "type": "row", "title": title, "collapsed": False, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


panels = [
    row(1, "Estado de la red (datos)", 0),
    stat(2, "Trenes en circulación", "cc_network_trains", 0, 1),
    stat(3, "Trenes con retraso ≥5'", "cc_network_delayed_trains", 4, 1,
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 20}, {"color": "red", "value": 50}]),
    stat(4, "Retraso mediano (min)", "cc_network_median_delay_minutes", 8, 1),
    stat(5, "Incidencias activas", "cc_network_active_incidents", 12, 1),
    stat(6, "Alertas abiertas", "cc_network_open_alerts", 16, 1),
    stat(7, "Antigüedad del dato", "max(cc_data_age_seconds)", 20, 1, unit="s",
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 120}, {"color": "red", "value": 300}]),
    ts(8, "Evolución de la red", [("cc_network_delayed_trains", "retrasados ≥5'"), ("cc_network_active_incidents", "incidencias"),
                                  ("cc_network_open_alerts", "alertas")], 0, 5),
    ts(9, "Ingesta: latencia p95 por fuente", [("histogram_quantile(0.95, sum by (le, source) (rate(cc_ingest_seconds_bucket[10m])))", "{{source}}")],
       12, 5, unit="s"),
    row(10, "Sistema (API)", 13),
    ts(11, "Peticiones por estado", [("sum by (status) (rate(cc_http_requests_total[5m]))", "{{status}}")], 0, 14, unit="reqps", w=8),
    ts(12, "Latencia HTTP p50/p95", [("histogram_quantile(0.5, sum by (le) (rate(cc_http_request_seconds_bucket[5m])))", "p50"),
                                     ("histogram_quantile(0.95, sum by (le) (rate(cc_http_request_seconds_bucket[5m])))", "p95")],
       8, 14, unit="s", w=8),
    ts(13, "Ingesta: ejecuciones por resultado", [("sum by (source, status) (increase(cc_ingest_runs_total[15m]))", "{{source}} {{status}}")],
       16, 14, w=8),
    row(14, "Agentes, LLM y guardrails", 22),
    ts(15, "Llamadas al LLM por resultado", [("sum by (outcome) (increase(cc_llm_requests_total[15m]))", "{{outcome}}")], 0, 23, w=8),
    ts(16, "Tokens consumidos", [("sum by (kind) (increase(cc_llm_tokens_total[1h]))", "{{kind}}")], 8, 23, w=8),
    ts(17, "Latencia LLM p95", [("histogram_quantile(0.95, sum by (le) (rate(cc_llm_request_seconds_bucket[15m])))", "p95")],
       16, 23, unit="s", w=8),
    ts(18, "Herramientas invocadas", [("sum by (tool) (increase(cc_agent_tool_calls_total[1h]))", "{{tool}}")], 0, 31, w=8),
    ts(19, "Guardrails activados", [("sum by (stage, reason) (increase(cc_guardrail_events_total[1h]))", "{{stage}}/{{reason}}")],
       8, 31, w=8),
    ts(20, "RAG: consultas con/sin resultados", [("sum by (hit) (increase(cc_rag_queries_total[1h]))", "hit={{hit}}")], 16, 31, w=8),
]

dashboard = {
    "uid": "centro-control-ferroviario",
    "title": "Centro de Control Ferroviario IA",
    "tags": ["ferrocarril", "ia", "monitorizacion"],
    "timezone": "browser",
    "schemaVersion": 39,
    "version": 1,
    "refresh": "30s",
    "time": {"from": "now-6h", "to": "now"},
    "panels": panels,
    "templating": {"list": []},
    "annotations": {"list": []},
}

if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(dashboard, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Dashboard escrito en {OUT}")
