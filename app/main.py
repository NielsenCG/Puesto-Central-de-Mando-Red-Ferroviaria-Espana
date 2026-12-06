"""Punto de entrada FastAPI: API, UI estática, métricas y bucle de ingesta en segundo plano."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.agents.service import AgentService
from app.api.routes import metrics_router, router
from app.config import Settings, get_settings
from app.monitoring.metrics import STATS
from app.rag.retriever import Retriever
from app.services.network import NetworkService

log = logging.getLogger("app")


async def ingestion_loop(app: FastAPI) -> None:
    net: NetworkService = app.state.network
    s: Settings = app.state.settings
    if net.mode == "demo" and net.snapshot is None:
        n = await asyncio.to_thread(net.bootstrap_demo_history)
        log.info("Histórico simulado generado: %s ciclos", n)
    while True:
        try:
            await asyncio.to_thread(net.run_cycle)
        except Exception as exc:
            log.exception("Ciclo de ingesta fallido: %s", exc)
            STATS.record_ingest("ciclo_completo", False, 0.0, error=str(exc))
        await asyncio.sleep(s.poll_interval_s)


def create_app(settings: Settings | None = None, start_ingestion: bool = True) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = asyncio.create_task(ingestion_loop(app)) if start_ingestion else None
        yield
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        app.state.network.close()

    app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan,
                  description="Centro de control ferroviario asistido por IA agéntica (datos abiertos de la red española).")
    retriever = Retriever(settings.knowledge_base_dir)
    network = NetworkService(settings, retriever=retriever)
    app.state.settings = settings
    app.state.retriever = retriever
    app.state.network = network
    app.state.agents = AgentService(settings, network, retriever)
    if settings.sentinel_use_llm and app.state.agents.claude is not None:
        network.sentinel.llm = app.state.agents.claude

    @app.middleware("http")
    async def metrics_middleware(request: Request, call_next):
        t0 = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")
            path = getattr(route, "path", None) or ("/static" if request.url.path.startswith("/static") else "otros")
            if path != "/metrics":
                STATS.record_http(path, request.method, status, time.perf_counter() - t0)

    app.include_router(router)
    app.include_router(metrics_router)
    app.mount("/static", StaticFiles(directory=settings.frontend_dir), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(settings.frontend_dir / "index.html")

    return app
# Arranque: uvicorn app.main:create_app --factory
