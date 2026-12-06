"""Modelos de dominio ya limpios y normalizados que consume toda la aplicación."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class TrainState(BaseModel):
    """Estado de una circulación en un instante (fusión de varias fuentes)."""

    train_id: str
    product: str
    group: str  # ave, avlo, avant, alvia, euromed, intercity, md, cercanias, ouigo, iryo, otros
    operator: str = "Renfe"
    origin: str | None = None
    destination: str | None = None
    lat: float
    lon: float
    delay_min: int = 0
    projected_delay_min: int | None = None
    next_station: str | None = None
    next_arrival: str | None = None
    line: str | None = None
    units: list[str] = Field(default_factory=list)  # unidades de material rodante (p. ej. 120054)
    zone: str = "Otras"
    ts: datetime
    sources: list[str] = Field(default_factory=list)

    @property
    def series(self) -> list[str]:
        return [unit_series(u) for u in self.units]


class AffectedSegment(BaseModel):
    from_name: str | None = None
    to_name: str | None = None
    lat: float | None = None
    lon: float | None = None


class Incident(BaseModel):
    """Incidencia o aviso de servicio, normalizado y clasificado por causa."""

    id: str
    source: str
    title: str
    text: str
    level: str = "info"
    severity: int = 1  # 1 leve, 2 media, 3 grave
    kind: str | None = None  # access, info, bus, train, delay...
    cause: str = "otros"
    cause_evidence: list[str] = Field(default_factory=list)
    lines: list[str] = Field(default_factory=list)
    nucleo: str | None = None
    zone: str = "Otras"
    lat: float | None = None
    lon: float | None = None
    segments: list[AffectedSegment] = Field(default_factory=list)
    affected_trains: list[str] = Field(default_factory=list)
    typical_duration_min: float | None = None
    start: datetime | None = None
    first_seen: datetime | None = None
    active: bool = True

    @property
    def operational(self) -> bool:
        """Las incidencias de accesibilidad (ascensores, escaleras) no afectan a la circulación."""
        return self.cause not in {"accesibilidad", "informativa"}


class WeatherRisk(BaseModel):
    id: str
    level: int  # 1 amarillo, 2 naranja, 3 rojo
    kind: str
    area: str
    zone: str = "Otras"
    description: str = ""
    onset: str | None = None
    expires: str | None = None


class NetworkAlert(BaseModel):
    """Alerta generada por el agente centinela (o importada de Trenalia)."""

    id: str
    ts: datetime
    kind: str  # retraso_anomalo, salto_retraso, retraso_propagado, incidencia_multiservicio, riesgo_meteo...
    severity: int
    title: str
    detail: str = ""
    zone: str = "Otras"
    trains: list[str] = Field(default_factory=list)
    lat: float | None = None
    lon: float | None = None
    explanation: str | None = None
    recommended_procedure: str | None = None
    source: str = "centinela"


class NetworkSnapshot(BaseModel):
    ts: datetime
    mode: str
    trains: list[TrainState]
    incidents: list[Incident]
    weather: list[WeatherRisk] = Field(default_factory=list)
    external_alerts: list[NetworkAlert] = Field(default_factory=list)
    source_status: dict[str, dict] = Field(default_factory=dict)
    attribution: str = ""


def unit_series(unit: str) -> str:
    """'120054' -> '120'; '449012' -> '449'. Las unidades Renfe usan serie (3 díg.) + número."""
    digits = "".join(ch for ch in unit if ch.isdigit())
    return digits[:3] if len(digits) >= 4 else digits or unit
