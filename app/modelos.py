"""Clases con los datos ya limpios: tren, incidencia, aviso meteorológico y alerta."""

from datetime import datetime

from pydantic import BaseModel


class Tren(BaseModel):
    train_id: str
    product: str
    # Puede ser ave, avlo, avant, alvia, euromed, intercity, md, cercanias, ouigo, iryo u otros
    group: str
    operator: str = 'Renfe'
    origin: str | None = None
    destination: str | None = None
    lat: float
    lon: float
    delay_min: int = 0
    projected_delay_min: int | None = None
    next_station: str | None = None
    next_arrival: str | None = None
    line: str | None = None
    units: list[str] = []
    zone: str = 'Otras'
    ts: datetime
    sources: list[str] = []


class Tramo(BaseModel):
    from_name: str | None = None
    to_name: str | None = None
    lat: float | None = None
    lon: float | None = None


class Incidencia(BaseModel):
    id: str
    source: str
    title: str
    text: str
    level: str = 'info'
    severity: int = 1  # 1 es leve, 2 media y 3 grave
    kind: str | None = None
    cause: str = 'otros'
    cause_evidence: list[str] = []
    lines: list[str] = []
    nucleo: str | None = None
    zone: str = 'Otras'
    lat: float | None = None
    lon: float | None = None
    segments: list[Tramo] = []
    affected_trains: list[str] = []
    typical_duration_min: float | None = None
    start: datetime | None = None
    first_seen: datetime | None = None
    active: bool = True

    @property
    def operativa(self):
        """Comprueba si afecta a la circulación, los ascensores averiados y los avisos informativos no afectan."""
        return self.cause not in ('accesibilidad', 'informativa')

    @property
    def radio_km(self):
        return 15 + 15 * self.severity


class AvisoMeteo(BaseModel):
    id: str
    level: int  # 1 es amarillo, 2 naranja y 3 rojo
    kind: str
    area: str
    zone: str = 'Otras'
    description: str = ''
    onset: str | None = None
    expires: str | None = None


class Alerta(BaseModel):
    id: str
    ts: datetime
    kind: str
    severity: int
    title: str
    detail: str = ''
    zone: str = 'Otras'
    trains: list[str] = []
    lat: float | None = None
    lon: float | None = None
    explanation: str | None = None
    recommended_procedure: str | None = None
    source: str = 'centinela'
