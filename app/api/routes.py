"""Endpoints REST. Solo lectura sobre el estado de la red, salvo la consulta al agente."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from app.monitoring.metrics import REGISTRY, STATS

router = APIRouter(prefix="/api")


def _net(request: Request):
    net = request.app.state.network
    if net.snapshot is None or not net.ready:
        raise HTTPException(503, "Primer ciclo de ingesta en curso; reintenta en unos segundos.")
    return net


# ----------------------------------------------------------------------------- salud
@router.get("/health")
def health(request: Request) -> dict:
    net = request.app.state.network
    return {"status": "ok" if net.snapshot and net.ready else "starting", "mode": net.mode, "cycles": net.cycles,
            "engine": request.app.state.agents.engine, "store": net.store.counts()}


# ----------------------------------------------------------------------------- red
@router.get("/network/summary")
def summary(request: Request) -> dict:
    net = _net(request)
    return {**net.summary(), "products": net.cache.get("products", []), "causes": net.cache.get("causes", []),
            "sentinel_summary": net.sentinel.last_summary}


@router.get("/trains")
def trains(request: Request, min_delay: int = Query(-60, ge=-60, le=720), group: str | None = None,
           zone: str | None = None, limit: int = Query(2000, ge=1, le=5000)) -> dict:
    net = _net(request)
    cls = net.cache.get("classification", {})
    rows = [
        {**t.model_dump(mode="json", exclude={"sources"}), "delay_type": cls.get(t.train_id)}
        for t in net.snapshot.trains
        if t.delay_min >= min_delay and (not group or t.group == group) and (not zone or t.zone == zone)
    ]
    rows.sort(key=lambda r: -r["delay_min"])
    return {"ts": net.snapshot.ts, "count": len(rows), "trains": rows[:limit]}


@router.get("/trains/{train_id}")
def train(request: Request, train_id: str) -> dict:
    d = _net(request).train(train_id)
    if d is None:
        raise HTTPException(404, "Tren no encontrado en circulación")
    return d


@router.get("/incidents")
def incidents(request: Request, operational_only: bool = False) -> dict:
    net = _net(request)
    incs = [i for i in net.snapshot.incidents if i.operational or not operational_only]
    incs.sort(key=lambda i: (-int(i.operational), -i.severity))
    return {"count": len(incs), "incidents": [i.model_dump(mode="json") for i in incs]}


@router.get("/incidents/{incident_id}/analysis")
def incident_analysis(request: Request, incident_id: str) -> dict:
    d = _net(request).incident_analysis(incident_id)
    if d is None:
        raise HTTPException(404, "Incidencia no encontrada")
    return d


@router.get("/alerts")
def alerts(request: Request) -> dict:
    net = _net(request)
    return {"alerts": [a.model_dump(mode="json") for a in net.alerts()], "weather": [w.model_dump() for w in net.snapshot.weather]}


@router.get("/units")
def units(request: Request, q: str | None = Query(None, max_length=10), limit: int = Query(100, ge=1, le=500)) -> dict:
    net = _net(request)
    current = {u: t for t in net.snapshot.trains for u in t.units}
    rows = net.store.units(q, limit)
    for r in rows:
        t = current.get(r["unit"])
        r["in_service"] = t is not None
        r["current_train"] = t.train_id if t else None
        r["current_delay"] = t.delay_min if t else None
        r["product"] = t.product if t else None
        r["avg_delay"] = round(r["sum_delay"] / r["n_obs"], 1) if r["n_obs"] else 0
    rows.sort(key=lambda r: (not r["in_service"], -(r["current_delay"] or 0)))
    return {"count": len(rows), "units": rows}


@router.get("/units/{unit}")
def unit(request: Request, unit: str) -> dict:
    d = _net(request).unit_detail(unit)
    if d is None:
        raise HTTPException(404, "Unidad no observada")
    return d


@router.get("/rankings")
def rankings(request: Request) -> dict:
    net = _net(request)
    c = net.cache
    return {"units": c.get("units_ranking", []), "series": c.get("series_ranking", []),
            "zones": c.get("zones_ranking", []), "products": c.get("products", []), "causes": c.get("causes", [])}


@router.get("/predictions")
def predictions(request: Request) -> dict:
    net = _net(request)
    c = net.cache
    return {"model": net.risk_model.status, "delays": c.get("delay_predictions", []),
            "failures": c.get("failure_predictions", []), "zones": c.get("zone_forecast", []),
            "impact_profiles": net.impact.profiles}


@router.get("/history")
def history(request: Request, hours: int = Query(6, ge=1, le=72)) -> dict:
    from datetime import timedelta

    net = _net(request)
    return {"snapshots": net.store.snapshots(net.snapshot.ts - timedelta(hours=hours))}


# ----------------------------------------------------------------------------- RAG y agente
@router.get("/rag/search")
def rag_search(request: Request, q: str = Query(..., min_length=2, max_length=300), k: int = Query(4, ge=1, le=10)) -> dict:
    return {"results": request.app.state.retriever.search(q, k=k)}


@router.get("/rag/documents")
def rag_documents(request: Request) -> dict:
    return {"documents": request.app.state.retriever.documents()}


class AskBody(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    session_id: str = Field("default", max_length=64)


@router.post("/agent/ask")
def ask(request: Request, body: AskBody) -> dict:
    svc = request.app.state.agents
    client_key = request.client.host if request.client else "anon"
    a = svc.ask(body.question, body.session_id, client_key)
    return {"answer": a.answer, "engine": a.engine, "model": a.model, "tools_used": a.tools_used,
            "sources": a.sources, "notes": a.notes, "blocked": a.blocked, "latency_s": a.latency_s, "usage": a.usage}


# ----------------------------------------------------------------------------- monitorización
@router.get("/monitoring/summary")
def monitoring(request: Request) -> dict:
    net = request.app.state.network
    s = request.app.state.settings
    return {**STATS.summary(), "store": net.store.counts(), "mode": net.mode, "engine": request.app.state.agents.engine,
            "llm_model": s.llm_model if request.app.state.agents.engine == "claude" else None,
            "model": net.risk_model.status, "cycles": net.cycles, "last_cycle_s": net.last_cycle_s,
            "poll_interval_s": s.poll_interval_s, "grafana_url": s.grafana_url, "prometheus_url": s.prometheus_url}


metrics_router = APIRouter()


@metrics_router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    STATS.summary()  # refresca gauges derivados (antigüedad del dato)
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
