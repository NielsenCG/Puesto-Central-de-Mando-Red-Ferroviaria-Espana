"""Rankings agregados: material rodante con más eventos, zonas con mayor incidencia y puntualidad."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from app.models import Incident, TrainState

GROUP_LABELS = {
    "ave": "AVE", "avlo": "Avlo", "avant": "Avant", "alvia": "Alvia", "euromed": "Euromed",
    "intercity": "Intercity", "md": "Media Dist./Regional", "cercanias": "Cercanías", "ouigo": "Ouigo",
    "iryo": "Iryo", "otros": "Otros",
}


def units_ranking(store, poll_interval_s: int, days: int = 14, limit: int = 25, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    since = (now - timedelta(days=days)).isoformat(timespec="seconds")
    rows = store.query(
        """SELECT e.unit, e.series, COUNT(*) AS events, MAX(e.ts) AS last_event, AVG(e.delta) AS avg_jump,
                  SUM(CASE WHEN e.kind='averia_reportada' THEN 1 ELSE 0 END) AS reported,
                  o.n_obs, o.last_train, o.last_zone, o.last_delay
           FROM unit_events e LEFT JOIN unit_obs o ON o.unit = e.unit
           WHERE e.ts >= ? GROUP BY e.unit ORDER BY events DESC, last_event DESC LIMIT ?""",
        (since, limit),
    )
    for r in rows:
        h = max((r["n_obs"] or 1) * poll_interval_s / 3600, 0.05)
        r["service_hours"] = round(h, 1)
        r["events_per_100h"] = round(r["events"] / h * 100, 2)
        r["avg_jump"] = round(r["avg_jump"] or 0, 1)
    return rows


def series_ranking(store, poll_interval_s: int, days: int = 14) -> list[dict]:
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
    ev = {r["series"]: r for r in store.query(
        "SELECT series, COUNT(*) AS events, COUNT(DISTINCT unit) AS units_with_events FROM unit_events WHERE ts >= ? GROUP BY series",
        (since,))}
    obs = store.query("SELECT series, COUNT(*) AS units, SUM(n_obs) AS n_obs, AVG(sum_delay*1.0/n_obs) AS avg_delay FROM unit_obs GROUP BY series")
    out = []
    for o in obs:
        e = ev.get(o["series"], {})
        h = max((o["n_obs"] or 1) * poll_interval_s / 3600, 0.05)
        out.append({
            "series": o["series"], "units_seen": o["units"], "events": e.get("events", 0),
            "units_with_events": e.get("units_with_events", 0), "service_hours": round(h, 1),
            "events_per_100h": round(e.get("events", 0) / h * 100, 2), "avg_delay": round(o["avg_delay"] or 0, 1),
        })
    out.sort(key=lambda r: (-r["events_per_100h"], -r["events"]))
    return out


def zones_ranking(trains: list[TrainState], incidents: list[Incident], store=None, hours: int = 24) -> list[dict]:
    z: dict[str, dict] = defaultdict(lambda: {"trains": 0, "delayed": 0, "delay_sum": 0, "max_delay": 0,
                                               "incidents": 0, "incident_severity": 0, "events_24h": 0,
                                               "incidents_24h": 0})
    for t in trains:
        d = z[t.zone]
        d["trains"] += 1
        d["delay_sum"] += max(0, t.delay_min)
        d["max_delay"] = max(d["max_delay"], t.delay_min)
        if t.delay_min >= 5:
            d["delayed"] += 1
    for i in incidents:
        if i.operational:
            z[i.zone]["incidents"] += 1
            z[i.zone]["incident_severity"] += i.severity
    if store is not None:
        since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
        for r in store.query("SELECT zone, COUNT(*) AS n FROM unit_events WHERE ts >= ? GROUP BY zone", (since,)):
            z[r["zone"]]["events_24h"] = r["n"]
        for r in store.query(
            "SELECT zone, COUNT(*) AS n FROM incidents WHERE last_seen >= ? AND cause NOT IN ('accesibilidad','informativa') GROUP BY zone",
            (since,)):
            z[r["zone"]]["incidents_24h"] = r["n"]
    out = []
    for zone, d in z.items():
        avg = d["delay_sum"] / d["trains"] if d["trains"] else 0
        out.append({"zone": zone, **d, "avg_delay": round(avg, 1),
                    "pct_delayed": round(100 * d["delayed"] / d["trains"], 1) if d["trains"] else 0.0})
    # índice compuesto 0-100, relativo a la peor zona en cada componente:
    # 35 % minutos de retraso, 25 % severidad de incidencias abiertas, 20 % eventos de material 24 h, 20 % % retrasados
    weights = {"delay_sum": 35, "incident_severity": 25, "events_24h": 20, "pct_delayed": 20}
    maxima = {k: max((r[k] for r in out), default=0) or 1 for k in weights}
    for r in out:
        r["incidence_index"] = round(sum(w * r[k] / maxima[k] for k, w in weights.items()), 1)
    out.sort(key=lambda r: -r["incidence_index"])
    return out


def products_punctuality(trains: list[TrainState]) -> list[dict]:
    g: dict[str, list[int]] = defaultdict(list)
    for t in trains:
        g[t.group].append(t.delay_min)
    out = []
    for grp, ds in g.items():
        out.append({
            "group": grp, "label": GROUP_LABELS.get(grp, grp), "trains": len(ds),
            "on_time_pct": round(100 * sum(1 for d in ds if d < 5) / len(ds), 1),
            "avg_delay": round(sum(ds) / len(ds), 1), "max_delay": max(ds),
        })
    out.sort(key=lambda r: -r["trains"])
    return out


def causes_breakdown(incidents: list[Incident]) -> list[dict]:
    c = Counter(i.cause for i in incidents)
    return [{"cause": k, "count": v} for k, v in c.most_common()]
