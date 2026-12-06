"""Fixtures compartidas: configuración de test (modo demo, SQLite en memoria, sin LLM)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.config import BASE_DIR, Settings
from app.models import Incident, TrainState
from app.rag.retriever import Retriever
from app.services.network import NetworkService


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        data_mode="demo",
        db_path=":memory:",
        llm_mode="offline",
        anthropic_api_key=None,
        demo_history_hours=3,
        rate_limit_per_minute=1000,
    )


@pytest.fixture(scope="session")
def retriever() -> Retriever:
    return Retriever(BASE_DIR / "knowledge_base")


@pytest.fixture(scope="session")
def network(settings, retriever) -> NetworkService:
    """Red simulada con unas horas de histórico ya procesadas (se comparte entre tests: solo lectura)."""
    net = NetworkService(settings, retriever=retriever)
    net.bootstrap_demo_history()
    yield net
    net.close()


NOW = datetime(2026, 3, 2, 8, 30, tzinfo=UTC)


def make_train(train_id: str, delay: int, lat: float = 40.4, lon: float = -3.7, group: str = "cercanias",
               units: list[str] | None = None) -> TrainState:
    return TrainState(train_id=train_id, product=group.upper(), group=group, lat=lat, lon=lon, delay_min=delay,
                      units=units or [], zone="Madrid", ts=NOW)


def make_incident(inc_id: str = "inc1", cause: str = "averia_infra", severity: int = 3,
                  lat: float = 40.4, lon: float = -3.7) -> Incident:
    return Incident(id=inc_id, source="test", title="Incidencia de prueba", text="Avería en la señalización",
                    severity=severity, cause=cause, zone="Madrid", lat=lat, lon=lon, first_seen=NOW, start=NOW)
