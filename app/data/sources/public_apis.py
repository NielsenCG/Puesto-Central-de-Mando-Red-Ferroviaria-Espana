"""Conectores a las APIs públicas (sin clave):

* Trenalia (https://trenalia.org/api) — trenes, incidencias de ADIF/Renfe, alertas y riesgos.
  Límite: 120 peticiones/min por IP. Exige citar el campo `attribution`.
* RadarDeTrenes (https://radardetrenes.com/docs) — flota en circulación con las unidades
  de material rodante (`rollingStock`), Cercanías incluidas.

Los datos son estimaciones de uso informativo; nunca deben usarse para la seguridad ferroviaria.
"""

from __future__ import annotations

from typing import Any

from app.data.sources.http import JsonSource, SourceError


class TrenaliaSource(JsonSource):
    name = "trenalia"

    def trains(self) -> dict[str, Any]:
        return self.get("trains", {"limit": 1000})

    def incidents(self) -> dict[str, Any]:
        return self.get("incidents")

    def alerts(self) -> dict[str, Any]:
        return self.get("alerts")

    def risks(self) -> dict[str, Any]:
        return self.get("risks")


class RadarSource(JsonSource):
    name = "radardetrenes"

    def fleet(self) -> dict[str, Any]:
        return self.get("fleet")

    def rolling_stock(self) -> dict[str, Any]:
        return self.get("rolling-stock")


def fetch_raw(trenalia: TrenaliaSource, radar: RadarSource) -> dict[str, Any]:
    """Descarga todo lo necesario para un ciclo. Cada fuente falla de forma independiente."""
    raw: dict[str, Any] = {"errors": {}}
    calls = {
        "trenalia_trains": trenalia.trains,
        "trenalia_incidents": trenalia.incidents,
        "trenalia_alerts": trenalia.alerts,
        "trenalia_risks": trenalia.risks,
        "radar_fleet": radar.fleet,
    }
    for key, fn in calls.items():
        try:
            raw[key] = fn()
        except SourceError as exc:
            raw[key] = None
            raw["errors"][key] = str(exc)
    return raw
