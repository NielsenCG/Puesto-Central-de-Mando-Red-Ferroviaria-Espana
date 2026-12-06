"""Agente centinela: vigila la red en cada ciclo de ingesta.

Flujo (determinista y auditable; el LLM es opcional):
1. Recibe las alertas detectadas por `analytics.anomalies`.
2. Las prioriza (severidad, nº de trenes, tipo).
3. Enriquece las importantes con: causa probable + estimación de impacto (`ImpactModel`)
   y el procedimiento aplicable recuperado del RAG (con su cita).
4. Opcionalmente (SENTINEL_USE_LLM=true) redacta un resumen en lenguaje natural con Claude.
"""

from __future__ import annotations

import logging

from app.models import Incident, NetworkAlert, NetworkSnapshot

log = logging.getLogger(__name__)

PROCEDURE_QUERIES = {
    "retraso_anomalo": "retraso anómalo de un tren umbrales actuación comunicación viajeros",
    "salto_retraso": "avería de material rodante tren detenido actuación",
    "retraso_propagado": "retrasos propagados regulación de la circulación varios trenes",
    "incidencia_multiservicio": "incidencia infraestructura afecta a varios servicios plan alternativo",
    "riesgo_meteo": "meteorología adversa aviso naranja rojo limitación de velocidad",
}
CAUSE_QUERIES = {
    "atropello": "arrollamiento persona en la vía protocolo",
    "robo_cable": "robo de cable señalización degradada",
    "averia_infra": "avería de infraestructura catenaria señalización desvío",
    "averia_tren": "avería de material rodante evacuación transbordo",
    "meteo": "meteorología adversa",
    "obras": "obras programadas servicio alternativo",
}
KIND_PRIORITY = {"incidencia_multiservicio": 5, "retraso_propagado": 4, "riesgo_meteo": 3, "salto_retraso": 2, "retraso_anomalo": 1}


def prioritize(alerts: list[NetworkAlert]) -> list[NetworkAlert]:
    return sorted(alerts, key=lambda a: (-a.severity, -KIND_PRIORITY.get(a.kind, 0), -len(a.trains)))


class Sentinel:
    def __init__(self, retriever, impact_model, llm=None) -> None:
        self.retriever = retriever
        self.impact = impact_model
        self.llm = llm
        self.last_summary: str | None = None
        self._last_key: tuple = ()

    def enrich(self, alerts: list[NetworkAlert], snap: NetworkSnapshot, store=None, prev_positions=None,
               max_enriched: int = 12) -> list[NetworkAlert]:
        incidents = {f"inc:{i.id}": i for i in snap.incidents}
        ordered = prioritize(alerts)
        for a in ordered[:max_enriched]:
            query = PROCEDURE_QUERIES.get(a.kind, a.title)
            inc: Incident | None = incidents.get(a.id)
            if inc is not None:
                query = CAUSE_QUERIES.get(inc.cause, query)
                exp = self.impact.explain(inc, snap, store)
                est = self.impact.estimate(inc, snap.trains, snap.ts, prev_positions)
                s = est["summary"]
                a.explanation = (
                    f"Causa probable: {exp['probable_cause_label']} (confianza {exp['confidence']}). "
                    f"Impacto estimado: {s.get('trains_at_risk', 0)} trenes en riesgo, "
                    f"~{s.get('delay_minutes_total', 0)} min de retraso acumulado; "
                    f"resolución prevista en {est.get('expected_remaining_min', '?')} min."
                )
            hits = self.retriever.search(query, k=1)
            if hits:
                h = hits[0]
                a.recommended_procedure = f"{h['doc_title']} › {h['section']} [fuente: {h['id']}]"
        key = tuple(a.id for a in ordered[:5])
        if self.llm is not None and ordered and key != self._last_key:  # solo si cambian las alertas principales
            self._last_key = key
            try:
                self.last_summary = self.llm.summarize_alerts(ordered[:5])
            except Exception as exc:  # el centinela nunca debe tumbar la ingesta
                log.warning("Resumen LLM del centinela no disponible: %s", exc)
        return ordered
