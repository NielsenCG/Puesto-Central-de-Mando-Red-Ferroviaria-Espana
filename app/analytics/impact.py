"""Análisis de incidencias: por qué ha ocurrido (causa probable con evidencias) y estimación
de su impacto sobre el resto de trenes.

Modelo de impacto (explicable):

    retraso_estimado(tren) = R_causa · f_sev · exp(-d / radio) · f_dir · f_restante

* R_causa: retraso típico que añade una incidencia de esa causa (prior experto, recalibrado
  con el histórico local cuando hay observaciones suficientes — mezcla bayesiana).
* f_sev: 0.6 / 1.0 / 1.6 según severidad 1/2/3.
* exp(-d/radio): decaimiento con la distancia del tren al punto de la incidencia.
* f_dir: 1.0 si el tren se acerca a la incidencia (según su posición anterior), 0.35 si se aleja.
* f_restante: fracción de la duración esperada que aún queda (las incidencias se resuelven).
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import UTC, datetime, timedelta

from app.analytics.anomalies import incident_radius_km
from app.data.geo import haversine_km
from app.models import Incident, NetworkSnapshot, TrainState

CAUSE_LABELS = {
    "averia_infra": "Avería de infraestructura (señalización, catenaria, desvíos)",
    "averia_tren": "Avería de material rodante",
    "atropello": "Arrollamiento / persona en la vía",
    "robo_cable": "Robo de cable",
    "meteo": "Fenómeno meteorológico adverso",
    "obras": "Obras programadas",
    "operativa": "Incidencia operativa / regulación",
    "accesibilidad": "Accesibilidad en estación (no afecta a la circulación)",
    "informativa": "Aviso informativo",
    "otros": "Causa no determinada",
}

# prior: retraso añadido (min) y duración típica (min)
PRIOR = {
    "averia_infra": (22.0, 120.0),
    "averia_tren": (18.0, 60.0),
    "atropello": (50.0, 100.0),
    "robo_cable": (32.0, 180.0),
    "meteo": (20.0, 240.0),
    "obras": (8.0, 600.0),
    "operativa": (12.0, 45.0),
    "otros": (8.0, 60.0),
    "accesibilidad": (0.0, 600.0),
    "informativa": (0.0, 120.0),
}
SEV_FACTOR = {1: 0.6, 2: 1.0, 3: 1.6}
PRIOR_WEIGHT = 5.0  # "observaciones equivalentes" del prior


class ImpactModel:
    def __init__(self) -> None:
        self.profiles: dict[str, dict] = {
            c: {"delay": d, "duration": dur, "n_hist": 0, "source": "prior"} for c, (d, dur) in PRIOR.items()
        }

    def calibrate(self, store, now: datetime | None = None, days: int = 14) -> dict:
        """Recalibra retraso y duración por causa con incidencias históricas y observaciones de trenes."""
        now = now or datetime.now(UTC)
        hist = store.incidents_history(now - timedelta(days=days))
        by_cause: dict[str, list[tuple[float, float]]] = {}
        for h in hist:
            if h["lat"] is None or h["active"]:
                continue
            start, end = h["first_seen"], h["last_seen"]
            dur = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60
            rows = store.query(
                """SELECT AVG(delay) AS a FROM train_obs WHERE ts BETWEEN ? AND ?
                   AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?""",
                (start, end, h["lat"] - 0.3, h["lat"] + 0.3, h["lon"] - 0.4, h["lon"] + 0.4),
            )
            base = store.query("SELECT AVG(median_delay) AS m FROM snapshots WHERE ts BETWEEN ? AND ?", (start, end))
            if rows and rows[0]["a"] is not None:
                excess = max(0.0, rows[0]["a"] - (base[0]["m"] or 0))
                by_cause.setdefault(h["cause"], []).append((excess, max(dur, 5.0)))
        for cause, obs in by_cause.items():
            prior_d, prior_dur = PRIOR.get(cause, PRIOR["otros"])
            n = len(obs)
            mean_d = sum(o[0] for o in obs) / n
            mean_dur = sum(o[1] for o in obs) / n
            self.profiles[cause] = {
                "delay": round((prior_d * PRIOR_WEIGHT + mean_d * n) / (PRIOR_WEIGHT + n), 1),
                "duration": round((prior_dur * PRIOR_WEIGHT + mean_dur * n) / (PRIOR_WEIGHT + n), 1),
                "n_hist": n,
                "source": "prior+histórico",
            }
        return self.profiles

    # ------------------------------------------------------------------ explicación
    def explain(self, inc: Incident, snap: NetworkSnapshot, store=None) -> dict:
        evidence: list[str] = []
        cause = inc.cause
        confidence = "alta" if inc.cause_evidence else "baja"
        if inc.cause_evidence:
            evidence.append(f"El texto del aviso menciona: {', '.join(inc.cause_evidence)}.")
        if inc.typical_duration_min:
            evidence.append(f"Duración típica de incidencias similares en el núcleo: {inc.typical_duration_min:.0f} min.")

        w = [x for x in snap.weather if x.zone == inc.zone and x.level >= 1]
        if w:
            worst = max(w, key=lambda x: x.level)
            evidence.append(f"Aviso meteorológico nivel {worst.level} ({worst.kind}) en {worst.area}.")
            if cause in {"otros", "operativa"} and worst.level >= 2:
                cause, confidence = "meteo", "media"

        if store is not None and inc.lat is not None:
            since = snap.ts - timedelta(hours=2)
            ev = [e for e in store.unit_events(since=since, limit=300) if e["zone"] == inc.zone]
            if ev:
                units = Counter(e["unit"] for e in ev)
                evidence.append(
                    f"{len(ev)} saltos de retraso de material rodante en {inc.zone} en las últimas 2 h "
                    f"(unidades: {', '.join(u for u, _ in units.most_common(3))})."
                )
                if cause in {"otros", "operativa"}:
                    cause, confidence = "averia_tren", "media"
            hist = [h for h in store.incidents_history(snap.ts - timedelta(days=14)) if h["zone"] == inc.zone]
            same = sum(1 for h in hist if h["cause"] == inc.cause)
            if hist:
                evidence.append(f"Histórico 14 días en {inc.zone}: {len(hist)} incidencias, {same} de la misma causa.")

        near_delayed = [t for t in snap.trains if t.delay_min >= 10 and inc.lat is not None
                        and haversine_km(inc.lat, inc.lon, t.lat, t.lon) <= incident_radius_km(inc)]
        if near_delayed:
            evidence.append(f"{len(near_delayed)} trenes con >=10 min de retraso dentro del radio de afección.")

        return {
            "incident_id": inc.id,
            "probable_cause": cause,
            "probable_cause_label": CAUSE_LABELS.get(cause, cause),
            "classified_cause": inc.cause,
            "confidence": confidence,
            "evidence": evidence,
            "operational": inc.operational,
        }

    # ------------------------------------------------------------------ estimación de impacto
    def estimate(self, inc: Incident, trains: list[TrainState], now: datetime,
                 prev_positions: dict[str, dict] | None = None) -> dict:
        profile = self.profiles.get(inc.cause, self.profiles["otros"])
        if not inc.operational or inc.lat is None:
            return {"incident_id": inc.id, "affected": [], "summary": {
                "trains_at_risk": 0, "delay_minutes_total": 0, "note": "Incidencia sin efecto en la circulación o sin localización."}}
        radius = incident_radius_km(inc)
        duration = inc.typical_duration_min or profile["duration"]
        start = inc.start or inc.first_seen or now
        elapsed = max(0.0, (now - start).total_seconds() / 60)
        remaining = max(15.0, duration - elapsed)
        f_rem = min(1.0, remaining / max(duration, 1.0)) ** 0.5
        sev = SEV_FACTOR.get(inc.severity, 1.0)
        prev_positions = prev_positions or {}
        listed = set(inc.affected_trains)
        line_set = set(inc.lines)

        affected = []
        for t in trains:
            d = haversine_km(inc.lat, inc.lon, t.lat, t.lon)
            same_line = bool(line_set and t.line and t.line in line_set)
            if d > radius * 3 and t.train_id not in listed and not same_line:
                continue
            p = prev_positions.get(t.train_id)
            approaching = None
            if p and p.get("lat") is not None:
                d_prev = haversine_km(inc.lat, inc.lon, p["lat"], p["lon"])
                approaching = d < d_prev - 0.2
            f_dir = 1.0 if approaching in (True, None) else 0.35
            decay = math.exp(-d / radius)
            prob = min(0.98, decay * (1.0 if approaching is not False else 0.45))
            if t.train_id in listed:
                prob = max(prob, 0.9)
            if same_line:
                prob = max(prob, 0.6)
                decay = max(decay, 0.5)
            est = profile["delay"] * sev * decay * f_dir * f_rem
            if prob < 0.15 and est < 2:
                continue
            affected.append({
                "train_id": t.train_id, "product": t.product, "group": t.group, "distance_km": round(d, 1),
                "approaching": approaching, "current_delay": t.delay_min, "probability": round(prob, 2),
                "estimated_extra_delay_min": round(est, 1),
                "estimated_total_delay_min": round(t.delay_min + est * prob, 1),
                "units": t.units, "origin": t.origin, "destination": t.destination,
            })
        affected.sort(key=lambda a: (-a["probability"], -a["estimated_extra_delay_min"]))
        at_risk = [a for a in affected if a["probability"] >= 0.5]
        by_group = Counter(a["group"] for a in at_risk)
        return {
            "incident_id": inc.id,
            "cause": inc.cause,
            "model": {"base_delay_min": profile["delay"], "expected_duration_min": round(duration),
                      "calibration": profile["source"], "n_historical": profile["n_hist"],
                      "radius_km": radius, "severity_factor": sev},
            "elapsed_min": round(elapsed),
            "expected_remaining_min": round(remaining),
            "expected_resolution": (now + timedelta(minutes=remaining)).isoformat(timespec="minutes"),
            "affected": affected[:60],
            "summary": {
                "trains_at_risk": len(at_risk),
                "trains_considered": len(affected),
                "delay_minutes_total": round(sum(a["estimated_extra_delay_min"] * a["probability"] for a in affected)),
                "max_extra_delay_min": max((a["estimated_extra_delay_min"] for a in affected), default=0),
                "by_group": dict(by_group),
            },
        }
