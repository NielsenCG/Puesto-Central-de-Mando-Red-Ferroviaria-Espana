"""Detección de situaciones anómalas en la red.

Métodos (sencillos, explicables y sin dependencia de un LLM):

* **Retraso anómalo**: z-score robusto (mediana/MAD) dentro de cada grupo de producto.
  Un AVE con 20 min es más anómalo que un Cercanías con 20 min si su grupo va puntual.
* **Salto de retraso**: incremento >= 8 min entre dos observaciones consecutivas (<= 20 min).
  Se registra como evento de las unidades de material rodante del tren (proxy de avería).
* **Retraso propagado vs puntual**: agrupación espacial de trenes retrasados; si >= 3 trenes
  retrasados están a menos de 35 km entre sí, el retraso se considera propagado.
* **Incidencia multiservicio**: incidencia operativa con varias líneas o >= 3 trenes en su radio.
* **Riesgo meteorológico**: aviso naranja/rojo en una zona con trenes circulando.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from statistics import median

from app.data.geo import haversine_km
from app.models import Incident, NetworkAlert, TrainState, WeatherRisk

JUMP_MIN_DELTA = 8
JUMP_MAX_GAP_MIN = 20
CLUSTER_RADIUS_KM = 35.0
CLUSTER_MIN_TRAINS = 3
CLUSTER_MIN_DELAY = 10
OUTLIER_Z = 3.5
OUTLIER_MIN_DELAY = 15


def robust_z(values: list[float]) -> tuple[float, float]:
    med = median(values)
    mad = median([abs(v - med) for v in values]) or 1.0
    return med, max(mad, 1.0)


def delay_outliers(trains: list[TrainState]) -> list[tuple[TrainState, float]]:
    """Devuelve (tren, z) para retrasos anómalos respecto a su grupo de producto."""
    by_group: dict[str, list[TrainState]] = defaultdict(list)
    for t in trains:
        by_group[t.group].append(t)
    out = []
    for _group, ts in by_group.items():
        if len(ts) >= 5:
            med, mad = robust_z([t.delay_min for t in ts])
            for t in ts:
                z = 0.6745 * (t.delay_min - med) / mad
                if z >= OUTLIER_Z and t.delay_min >= OUTLIER_MIN_DELAY:
                    out.append((t, round(z, 2)))
        else:
            out += [(t, 0.0) for t in ts if t.delay_min >= 30]
    return sorted(out, key=lambda x: -x[0].delay_min)


def delay_jumps(prev: dict[str, dict], trains: list[TrainState], now: datetime) -> list[dict]:
    """Compara con la observación previa de cada tren. Devuelve eventos de salto de retraso."""
    events = []
    for t in trains:
        p = prev.get(t.train_id)
        if not p:
            continue
        try:
            prev_ts = datetime.fromisoformat(p["ts"])
        except (TypeError, ValueError):
            continue
        gap = (now - prev_ts).total_seconds() / 60
        delta = t.delay_min - (p["delay"] or 0)
        if 0 < gap <= JUMP_MAX_GAP_MIN and delta >= JUMP_MIN_DELTA:
            events.append({"train": t, "delta": float(delta), "gap_min": round(gap, 1)})
    return events


def clusters(trains: list[TrainState]) -> list[list[TrainState]]:
    """Agrupación por enlace simple de trenes retrasados cercanos (componentes conexas)."""
    delayed = [t for t in trains if t.delay_min >= CLUSTER_MIN_DELAY]
    n = len(delayed)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if haversine_km(delayed[i].lat, delayed[i].lon, delayed[j].lat, delayed[j].lon) <= CLUSTER_RADIUS_KM:
                parent[find(i)] = find(j)
    groups: dict[int, list[TrainState]] = defaultdict(list)
    for i, t in enumerate(delayed):
        groups[find(i)].append(t)
    return sorted((g for g in groups.values() if len(g) >= CLUSTER_MIN_TRAINS), key=len, reverse=True)


def classify_delays(trains: list[TrainState]) -> dict[str, str]:
    """'propagado' si el tren retrasado pertenece a un clúster, 'puntual' en otro caso."""
    in_cluster = {t.train_id for g in clusters(trains) for t in g}
    return {
        t.train_id: ("propagado" if t.train_id in in_cluster else "puntual")
        for t in trains
        if t.delay_min >= 5
    }


def trains_near(lat: float | None, lon: float | None, trains: list[TrainState], radius_km: float) -> list[tuple[TrainState, float]]:
    if lat is None or lon is None:
        return []
    out = [(t, haversine_km(lat, lon, t.lat, t.lon)) for t in trains]
    return sorted([x for x in out if x[1] <= radius_km], key=lambda x: x[1])


def incident_radius_km(inc: Incident) -> float:
    return 15.0 + 15.0 * inc.severity


def detect_alerts(
    trains: list[TrainState],
    incidents: list[Incident],
    weather: list[WeatherRisk],
    jumps: list[dict],
    now: datetime,
) -> list[NetworkAlert]:
    hour = now.strftime("%Y%m%d%H")
    alerts: list[NetworkAlert] = []

    for t, z in delay_outliers(trains)[:25]:
        alerts.append(NetworkAlert(
            id=f"outlier:{t.train_id}:{hour}", ts=now, kind="retraso_anomalo",
            severity=3 if t.delay_min >= 45 else 2,
            title=f"{t.product} {t.train_id} acumula {t.delay_min} min ({t.origin or '?'} → {t.destination or '?'})",
            detail=f"z robusto={z} frente a su grupo '{t.group}'. Próxima parada: {t.next_station or '?'}",
            zone=t.zone, trains=[t.train_id], lat=t.lat, lon=t.lon,
        ))

    for j in jumps:
        t: TrainState = j["train"]
        units = ", ".join(t.units) or "sin unidad publicada"
        alerts.append(NetworkAlert(
            id=f"jump:{t.train_id}:{hour}", ts=now, kind="salto_retraso",
            severity=3 if j["delta"] >= 20 else 2,
            title=f"{t.product} {t.train_id} gana {int(j['delta'])} min en {j['gap_min']} min",
            detail=f"Posible incidencia técnica o de circulación. Unidades: {units}",
            zone=t.zone, trains=[t.train_id], lat=t.lat, lon=t.lon,
        ))

    for g in clusters(trains)[:8]:
        zone = max({t.zone for t in g}, key=lambda z: sum(1 for t in g if t.zone == z))
        lat = sum(t.lat for t in g) / len(g)
        lon = sum(t.lon for t in g) / len(g)
        avg = sum(t.delay_min for t in g) / len(g)
        near_inc = [i for i in incidents if i.operational and i.lat is not None
                    and haversine_km(lat, lon, i.lat, i.lon) <= CLUSTER_RADIUS_KM + incident_radius_km(i)]
        cause = f" Posible origen: {near_inc[0].title[:90]}" if near_inc else " Sin incidencia publicada cerca."
        alerts.append(NetworkAlert(
            id=f"cluster:{zone}:{hour}", ts=now, kind="retraso_propagado",
            severity=3 if len(g) >= 6 or avg >= 30 else 2,
            title=f"Retraso propagado en {zone}: {len(g)} trenes, media {avg:.0f} min",
            detail="Retrasos concentrados geográficamente (no puntuales)." + cause,
            zone=zone, trains=[t.train_id for t in g], lat=lat, lon=lon,
        ))

    for inc in incidents:
        if not inc.operational or inc.severity < 2:
            continue
        near = trains_near(inc.lat, inc.lon, trains, incident_radius_km(inc))
        affected = {t.train_id for t, _ in near} | set(inc.affected_trains)
        if len(inc.lines) >= 2 or len(affected) >= 3 or inc.severity >= 3:
            alerts.append(NetworkAlert(
                id=f"inc:{inc.id}", ts=now, kind="incidencia_multiservicio",
                severity=inc.severity,
                title=f"{inc.title[:90]} · {len(affected)} trenes en el área",
                detail=f"Causa clasificada: {inc.cause}. Líneas: {', '.join(inc.lines) or 'n/d'}",
                zone=inc.zone, trains=sorted(affected)[:30], lat=inc.lat, lon=inc.lon,
            ))

    by_zone = defaultdict(int)
    for t in trains:
        by_zone[t.zone] += 1
    for w in weather:
        if w.level >= 2 and by_zone.get(w.zone, 0) > 0:
            alerts.append(NetworkAlert(
                id=f"meteo:{w.id}", ts=now, kind="riesgo_meteo", severity=w.level,
                title=f"Aviso {'rojo' if w.level >= 3 else 'naranja'} por {w.kind} en {w.area}",
                detail=f"{by_zone[w.zone]} trenes circulando en la zona {w.zone}. {w.description[:150]}",
                zone=w.zone,
            ))
    return alerts
