"""Herramientas de los agentes. TODAS son de solo lectura (guardrail estructural):
ningún agente puede modificar datos, alertas ni enviar órdenes a la circulación.

Cada herramienta declara su esquema JSON (para Claude) y valida sus argumentos con Pydantic.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.monitoring.metrics import RAG_QUERIES, STATS

MAX_RESULT_CHARS = 7000


class NoArgs(BaseModel):
    pass


class DelayedArgs(BaseModel):
    min_retraso: int = Field(10, ge=0, le=600)
    grupo: str | None = None
    zona: str | None = None
    limite: int = Field(15, ge=1, le=50)


class TrainArgs(BaseModel):
    tren: str = Field(..., min_length=2, max_length=12)


class IncidentsArgs(BaseModel):
    zona: str | None = None
    solo_operativas: bool = True
    limite: int = Field(20, ge=1, le=60)


class IncidentArgs(BaseModel):
    incidencia_id: str | None = Field(None, max_length=120)


class LimitArgs(BaseModel):
    limite: int = Field(10, ge=1, le=40)
    zona: str | None = None


class FailureArgs(BaseModel):
    limite: int = Field(10, ge=1, le=40)
    serie: str | None = Field(None, max_length=6)


class UnitArgs(BaseModel):
    unidad: str = Field(..., min_length=3, max_length=10)


class SearchArgs(BaseModel):
    consulta: str = Field(..., min_length=2, max_length=300)


@dataclass
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    fn: Callable[..., Any]

    def schema(self) -> dict:
        s = self.args.model_json_schema()
        s.pop("title", None)
        for p in s.get("properties", {}).values():
            p.pop("title", None)
        s.setdefault("properties", {})
        s["additionalProperties"] = False
        return {"name": self.name, "description": self.description, "input_schema": s}


class ToolBox:
    def __init__(self, network, retriever) -> None:
        self.net = network
        self.rag = retriever
        self.retrieved_ids: set[str] = set()
        self.tools: dict[str, Tool] = {t.name: t for t in [
            Tool("estado_red", "Resumen actual de la red: trenes en circulación, retrasos, incidencias, alertas, "
                 "puntualidad por producto y zonas más afectadas. Úsala primero para preguntas generales.", NoArgs, self.estado_red),
            Tool("listar_trenes_retrasados", "Trenes con retraso igual o superior a `min_retraso` minutos. Filtros opcionales: "
                 "grupo (ave, avlo, avant, alvia, euromed, intercity, md, cercanias, ouigo, iryo) y zona (p. ej. Madrid).",
                 DelayedArgs, self.listar_retrasados),
            Tool("detalle_tren", "Detalle de un tren por su número: posición, retraso, unidades de material, histórico de "
                 "retraso, tipo de retraso (puntual/propagado), incidencias cercanas y predicción.", TrainArgs, self.detalle_tren),
            Tool("listar_incidencias", "Incidencias y avisos activos (ADIF/Renfe), clasificados por causa y severidad.",
                 IncidentsArgs, self.listar_incidencias),
            Tool("analizar_incidencia", "Análisis de una incidencia: causa probable con evidencias, y estimación del impacto "
                 "sobre el resto de trenes (trenes en riesgo, minutos de retraso, resolución prevista). Sin id, analiza la "
                 "incidencia operativa más grave.", IncidentArgs, self.analizar_incidencia),
            Tool("alertas_activas", "Alertas abiertas del agente centinela (retrasos anómalos, saltos de retraso, retrasos "
                 "propagados, incidencias multiservicio, riesgo meteorológico) con explicación y procedimiento sugerido.",
                 LimitArgs, self.alertas),
            Tool("predecir_retrasos", "Trenes con mayor probabilidad de alcanzar >=15 min de retraso en los próximos 30 min, "
                 "con los factores que más pesan, y previsión de trenes retrasados por zona para la próxima hora.",
                 LimitArgs, self.predecir_retrasos),
            Tool("predecir_averias", "Unidades de material rodante con mayor riesgo de avería/incidencia técnica "
                 "(modelo bayesiano sobre su historial de saltos de retraso y averías reportadas).", FailureArgs, self.predecir_averias),
            Tool("seguimiento_unidad", "Seguimiento de una unidad de material rodante (p. ej. 103012): dónde está, en qué "
                 "tren, eventos registrados y riesgo de avería.", UnitArgs, self.seguimiento_unidad),
            Tool("ranking_material", "Ranking de unidades y series de material rodante con más eventos (saltos de retraso "
                 "y averías reportadas) en los últimos 14 días.", LimitArgs, self.ranking_material),
            Tool("ranking_zonas", "Zonas operativas con mayor incidencia ahora (índice compuesto de retraso, incidencias, "
                 "eventos de material y % de trenes retrasados).", LimitArgs, self.ranking_zonas),
            Tool("buscar_procedimientos", "Busca en la base documental (protocolos y manuales de actuación). Devuelve "
                 "fragmentos con un `id` que DEBES citar como [fuente: id] al usar su contenido.", SearchArgs, self.buscar),
        ]}

    # ------------------------------------------------------------------ infraestructura
    def schemas(self) -> list[dict]:
        return [t.schema() for t in self.tools.values()]

    def run(self, name: str, raw_args: dict | None) -> tuple[str, bool]:
        tool = self.tools.get(name)
        if tool is None:
            STATS.record_guardrail("tool", "herramienta_no_permitida")
            return json.dumps({"error": f"Herramienta '{name}' no permitida."}, ensure_ascii=False), False
        try:
            args = tool.args.model_validate(raw_args or {})
        except ValidationError as exc:
            STATS.record_tool(name, False)
            return json.dumps({"error": "argumentos inválidos", "detalle": exc.errors()[:3]}, ensure_ascii=False, default=str), False
        t0 = time.perf_counter()
        try:
            result = tool.fn(**args.model_dump())
            ok = True
        except Exception as exc:
            result, ok = {"error": f"{type(exc).__name__}: {exc}"}, False
            STATS.record_error(f"tool:{name}", str(exc))
        STATS.record_tool(name, ok)
        text = json.dumps(result, ensure_ascii=False, default=str)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + '..."[truncado]"'
        _ = time.perf_counter() - t0
        return text, ok

    def _snap(self):
        if self.net.snapshot is None:
            raise RuntimeError("Aún no hay datos de la red (primer ciclo de ingesta en curso).")
        return self.net.snapshot

    # ------------------------------------------------------------------ implementaciones
    def estado_red(self) -> dict:
        s = self.net.summary()
        s.pop("sources", None)
        return {"resumen": s, "puntualidad_por_producto": self.net.cache.get("products", [])[:10],
                "zonas_mas_afectadas": self.net.cache.get("zones_ranking", [])[:5],
                "causas_incidencias": self.net.cache.get("causes", [])}

    def listar_retrasados(self, min_retraso: int, grupo: str | None, zona: str | None, limite: int) -> dict:
        snap = self._snap()
        cls = self.net.cache.get("classification", {})
        ts = [t for t in snap.trains if t.delay_min >= min_retraso
              and (not grupo or t.group == grupo.lower())
              and (not zona or zona.lower() in t.zone.lower())]
        ts.sort(key=lambda t: -t.delay_min)
        return {"total": len(ts), "datos_a": snap.ts.isoformat(timespec="minutes"), "trenes": [
            {"tren": t.train_id, "producto": t.product, "retraso_min": t.delay_min, "retraso_proyectado": t.projected_delay_min,
             "origen": t.origin, "destino": t.destination, "zona": t.zone, "proxima_parada": t.next_station,
             "tipo_retraso": cls.get(t.train_id), "unidades": t.units} for t in ts[:limite]]}

    def detalle_tren(self, tren: str) -> dict:
        d = self.net.train(tren.strip())
        if d is None:
            return {"error": f"El tren {tren} no está en circulación ahora mismo (o no publica posición)."}
        d["history"] = d["history"][-20:]
        return d

    def listar_incidencias(self, zona: str | None, solo_operativas: bool, limite: int) -> dict:
        snap = self._snap()
        incs = [i for i in snap.incidents if (not solo_operativas or i.operational) and (not zona or zona.lower() in i.zone.lower())]
        incs.sort(key=lambda i: (-i.severity, i.zone))
        return {"total": len(incs), "incidencias": [
            {"id": i.id, "titulo": i.title, "texto": i.text[:280], "causa": i.cause, "severidad": i.severity,
             "zona": i.zone, "lineas": i.lines, "fuente": i.source, "trenes_señalados": i.affected_trains[:8]}
            for i in incs[:limite]]}

    def analizar_incidencia(self, incidencia_id: str | None) -> dict:
        snap = self._snap()
        if not incidencia_id:
            ops = sorted([i for i in snap.incidents if i.operational], key=lambda i: (-i.severity, -len(i.affected_trains)))
            if not ops:
                return {"mensaje": "No hay incidencias operativas activas."}
            incidencia_id = ops[0].id
        a = self.net.incident_analysis(incidencia_id)
        if a is None:
            cands = [i.id for i in snap.incidents if incidencia_id.lower() in (i.id + i.title).lower()]
            if len(cands) == 1:
                a = self.net.incident_analysis(cands[0])
        if a is None:
            return {"error": f"No encuentro la incidencia '{incidencia_id}'."}
        a["impact"]["affected"] = a["impact"]["affected"][:10]
        for p in a.get("procedures", []):
            self.retrieved_ids.add(p["id"])
            p["text"] = p["text"][:700]
        return a

    def alertas(self, limite: int, zona: str | None) -> dict:
        al = [a for a in self.net.alerts() if not zona or zona.lower() in a.zone.lower()]
        for a in al:
            if a.recommended_procedure and "[fuente:" in a.recommended_procedure:
                self.retrieved_ids.add(a.recommended_procedure.split("[fuente:")[1].strip(" ]"))
        return {"total": len(al), "alertas": [a.model_dump(mode="json", exclude={"lat", "lon"}) for a in al[:limite]]}

    def predecir_retrasos(self, limite: int, zona: str | None) -> dict:
        preds = [p for p in self.net.cache.get("delay_predictions", []) if not zona or zona.lower() in p["zone"].lower()]
        return {"modelo": self.net.risk_model.status, "horizonte_min": 30, "umbral_min": 15,
                "trenes": preds[:limite], "prevision_zonas": self.net.cache.get("zone_forecast", [])[:8]}

    def predecir_averias(self, limite: int, serie: str | None) -> dict:
        rows = [r for r in self.net.cache.get("failure_predictions", []) if not serie or r["series"] == serie]
        return {"metodo": "Gamma-Poisson: eventos por hora de servicio encogidos hacia la tasa de la serie; "
                          "P = 1 - exp(-λ·4h). Evento = salto de retraso >= 8 min o avería reportada.",
                "unidades": rows[:limite], "series": self.net.cache.get("series_ranking", [])[:8]}

    def seguimiento_unidad(self, unidad: str) -> dict:
        d = self.net.unit_detail(unidad.strip())
        if d is None:
            return {"error": f"La unidad {unidad} no se ha observado todavía."}
        d["events"] = d["events"][:15]
        return d

    def ranking_material(self, limite: int, zona: str | None) -> dict:
        rows = [r for r in self.net.cache.get("units_ranking", []) if not zona or (r.get("last_zone") or "").lower().startswith(zona.lower())]
        return {"unidades": rows[:limite], "series": self.net.cache.get("series_ranking", [])[:10]}

    def ranking_zonas(self, limite: int, zona: str | None) -> dict:
        return {"zonas": self.net.cache.get("zones_ranking", [])[:limite]}

    def buscar(self, consulta: str) -> dict:
        hits = self.rag.search(consulta, k=4)
        RAG_QUERIES.labels("si" if hits else "no").inc()
        for h in hits:
            self.retrieved_ids.add(h["id"])
        if not hits:
            return {"resultados": [], "nota": "No hay documentación aplicable en la base de conocimiento."}
        return {"resultados": hits}
