"""Predicción de retrasos y de averías.

1. **Riesgo de retraso severo** (>= 15 min en los próximos 30 min) por tren.
   Regresión logística (numpy, sin dependencias pesadas). Arranca con pesos *a priori*
   razonados y se reentrena con el histórico local cuando hay ejemplos suficientes;
   se informa del AUC sobre un conjunto de validación temporal.

2. **Riesgo de avería por unidad de material rodante**. Modelo Gamma-Poisson
   (bayesiano empírico): tasa de eventos (saltos de retraso / averías) por hora de
   servicio, encogida hacia la tasa de su serie. P(evento en 4 h de servicio) = 1 - e^(-λ·4).

3. **Previsión por zona** de trenes retrasados para la próxima hora (tendencia lineal
   sobre la última hora + efecto de las incidencias abiertas).
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta

import numpy as np

from app.analytics.anomalies import incident_radius_km
from app.data.geo import haversine_km
from app.models import Incident, TrainState, WeatherRisk, unit_series

FEATURES = ["delay", "trend", "alta_vel", "media_dist", "cercanias", "inc_cerca", "inc_sev", "meteo",
            "zona_retraso", "unidad_eventos", "hora_punta"]
PRIOR_WEIGHTS = np.array([0.16, 0.9, -0.3, 0.2, -0.1, 0.8, 0.5, 0.45, 2.0, 0.6, 0.25])
PRIOR_BIAS = -3.4
SEVERE = 15
HORIZON_MIN = 30


def _hs(group: str) -> tuple[int, int, int]:
    return (int(group in {"ave", "avlo", "avant", "ouigo", "iryo", "euromed"}),
            int(group in {"md", "alvia", "intercity"}), int(group == "cercanias"))


def peak_hour(dt: datetime) -> int:
    h = (dt.hour + 1) % 24  # aprox. hora peninsular
    return int(h in {7, 8, 9, 18, 19, 20})


class DelayRiskModel:
    def __init__(self) -> None:
        self.w = PRIOR_WEIGHTS.copy()
        self.b = PRIOR_BIAS
        self.mu = np.zeros(len(FEATURES))
        self.sd = np.ones(len(FEATURES))
        self.status = {"mode": "a priori", "n_train": 0, "n_valid": 0, "auc": None, "positives": 0,
                       "trained_at": None}

    # ------------------------------------------------------------------ features
    @staticmethod
    def features(t: TrainState, ctx: dict) -> list[float]:
        hs, md, cer = _hs(t.group)
        incs = ctx.get("incidents", [])
        near = [i for i in incs if i.operational and i.lat is not None
                and haversine_km(i.lat, i.lon, t.lat, t.lon) <= incident_radius_km(i) * 1.5]
        weather = max((w.level for w in ctx.get("weather", []) if w.zone == t.zone), default=0)
        unit_ev = max((ctx.get("unit_events", {}).get(u, 0) for u in t.units), default=0)
        return [
            min(t.delay_min, 60), ctx.get("trends", {}).get(t.train_id, 0.0), hs, md, cer,
            min(len(near), 3), max((i.severity for i in near), default=0), weather,
            ctx.get("zone_rates", {}).get(t.zone, 0.0), min(unit_ev, 3), ctx.get("peak", 0),
        ]

    def _logit(self, X: np.ndarray) -> np.ndarray:
        if self.status["mode"] == "entrenado":
            X = (X - self.mu) / self.sd
        return X @ self.w + self.b

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        return 1 / (1 + np.exp(-np.clip(self._logit(X), -30, 30)))

    def contributions(self, x: list[float]) -> list[tuple[str, float]]:
        xa = np.array(x, dtype=float)
        if self.status["mode"] == "entrenado":
            xa = (xa - self.mu) / self.sd
        c = xa * self.w
        return sorted(((f, round(float(v), 2)) for f, v in zip(FEATURES, c, strict=True) if abs(v) > 0.05),
                      key=lambda kv: -abs(kv[1]))[:4]

    # ------------------------------------------------------------------ entrenamiento
    def fit(self, X: np.ndarray, y: np.ndarray, epochs: int = 400, lr: float = 0.3, l2: float = 1e-3) -> dict:
        n = len(y)
        if n < 200 or y.sum() < 10 or y.sum() == n:
            self.status.update({"mode": "a priori", "n_train": int(n), "positives": int(y.sum()),
                                "reason": "ejemplos insuficientes para reentrenar"})
            return self.status
        split = int(n * 0.8)  # validación temporal: el 20 % más reciente
        Xtr, ytr, Xva, yva = X[:split], y[:split], X[split:], y[split:]
        mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-6
        Z = (Xtr - mu) / sd
        w = np.zeros(X.shape[1])
        b = math.log((ytr.mean() + 1e-3) / (1 - ytr.mean() + 1e-3))
        pos_w = (len(ytr) - ytr.sum()) / max(ytr.sum(), 1)  # balanceo de clases
        sw = np.where(ytr == 1, pos_w, 1.0)
        for _ in range(epochs):
            p = 1 / (1 + np.exp(-np.clip(Z @ w + b, -30, 30)))
            g = (p - ytr) * sw
            w -= lr * (Z.T @ g / len(ytr) + l2 * w)
            b -= lr * g.mean()
        # selección de modelo: solo se adopta el entrenado si mejora al a priori en validación
        prior = DelayRiskModel()
        auc_prior = _auc(prior.predict_proba(Xva), yva)
        self.w, self.b, self.mu, self.sd = w, b, mu, sd
        self.status = {"mode": "entrenado", "n_train": len(ytr), "n_valid": len(yva),
                       "positives": int(y.sum()), "auc": None, "auc_prior": auc_prior,
                       "trained_at": datetime.now(UTC).isoformat(timespec="seconds")}
        auc_trained = _auc(self.predict_proba(Xva), yva)
        self.status["auc"] = auc_trained
        if auc_trained is None or (auc_prior is not None and auc_trained < auc_prior - 0.01):
            self.w, self.b, self.mu, self.sd = PRIOR_WEIGHTS.copy(), PRIOR_BIAS, np.zeros(len(FEATURES)), np.ones(len(FEATURES))
            self.status.update({"mode": "a priori", "auc": auc_prior, "auc_trained_rejected": auc_trained,
                                "reason": "el modelo reentrenado no mejora al a priori en validación"})
        return self.status

    def train_from_store(self, store, hours: int = 36, now: datetime | None = None) -> dict:
        X, y = build_training_set(store, hours=hours, now=now)
        if len(y) == 0:
            self.status.update({"mode": "a priori", "n_train": 0, "reason": "sin histórico"})
            return self.status
        return self.fit(X, y)


def build_training_set(store, hours: int = 36, now: datetime | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Pares (observación en t, observación del mismo tren en t+25..35 min).

    Etiqueta = 1 si el tren pasa a tener >= 15 min de retraso (y empeora >= 5 min).
    Las variables de contexto se reconstruyen con lo que se sabía en t (sin fuga de futuro).
    """
    now = now or datetime.now(UTC)
    since = (now - timedelta(hours=hours)).isoformat(timespec="seconds")
    rows = store.query(
        "SELECT ts, train_id, grp, zone, lat, lon, delay, units FROM train_obs WHERE ts >= ? ORDER BY ts", (since,)
    )
    if not rows:
        return np.zeros((0, len(FEATURES))), np.zeros(0)
    incs = store.query("SELECT first_seen, last_seen, severity, lat, lon, cause FROM incidents WHERE lat IS NOT NULL")
    events = store.query("SELECT ts, unit FROM unit_events WHERE ts >= ?", (since,))
    by_train: dict[str, list[dict]] = defaultdict(list)
    zone_ts: dict[tuple[str, str], list[int]] = defaultdict(list)
    for r in rows:
        by_train[r["train_id"]].append(r)
        zone_ts[(r["ts"], r["zone"])].append(r["delay"] or 0)
    zone_rate = {k: sum(1 for d in v if d >= 10) / len(v) for k, v in zone_ts.items()}
    ev_by_unit: dict[str, list[str]] = defaultdict(list)
    for e in events:
        ev_by_unit[e["unit"]].append(e["ts"])

    X, y, order = [], [], []
    for obs in by_train.values():
        times = [datetime.fromisoformat(o["ts"]) for o in obs]
        j = 0
        for i, o in enumerate(obs):
            if (o["delay"] or 0) >= SEVERE:
                continue
            target_t = times[i] + timedelta(minutes=HORIZON_MIN)
            while j < len(obs) and times[j] < target_t - timedelta(minutes=5):
                j += 1
            if j >= len(obs) or times[j] > target_t + timedelta(minutes=5):
                continue
            fut = obs[j]["delay"] or 0
            label = int(fut >= SEVERE and fut - (o["delay"] or 0) >= 5)
            trend = 0.0
            if i > 0:
                gap = (times[i] - times[i - 1]).total_seconds() / 60
                if 0 < gap <= 20:
                    trend = ((o["delay"] or 0) - (obs[i - 1]["delay"] or 0)) / gap
            near = [c for c in incs if c["first_seen"] <= o["ts"] <= c["last_seen"]
                    and haversine_km(c["lat"], c["lon"], o["lat"], o["lon"]) <= (15 + 15 * c["severity"]) * 1.5]
            units = [u for u in (o["units"] or "").split(",") if u]
            u_ev = max((sum(1 for ts in ev_by_unit.get(u, []) if ts < o["ts"]) for u in units), default=0)
            hs, md, cer = _hs(o["grp"])
            X.append([min(o["delay"] or 0, 60), max(-2.0, min(trend, 4.0)), hs, md, cer, min(len(near), 3),
                      max((c["severity"] for c in near), default=0), 0, zone_rate.get((o["ts"], o["zone"]), 0.0),
                      min(u_ev, 3), peak_hour(times[i])])
            y.append(label)
            order.append(times[i])
    if not X:
        return np.zeros((0, len(FEATURES))), np.zeros(0)
    idx = np.argsort(np.array([t.timestamp() for t in order]))
    return np.array(X, dtype=float)[idx], np.array(y, dtype=float)[idx]


def _auc(p: np.ndarray, y: np.ndarray) -> float | None:
    pos, neg = p[y == 1], p[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return None
    ranks = np.argsort(np.argsort(np.concatenate([pos, neg]))) + 1
    return round(float((ranks[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))), 3)


# ----------------------------------------------------------------------------- contexto

def build_context(trains: list[TrainState], incidents: list[Incident], weather: list[WeatherRisk],
                  prev: dict[str, dict], unit_events: dict[str, int], now: datetime) -> dict:
    trends = {}
    for t in trains:
        p = prev.get(t.train_id)
        if p:
            gap = (now - datetime.fromisoformat(p["ts"])).total_seconds() / 60
            if 0 < gap <= 20:
                trends[t.train_id] = max(-2.0, min((t.delay_min - (p["delay"] or 0)) / gap, 4.0))
    by_zone: dict[str, list[int]] = defaultdict(list)
    for t in trains:
        by_zone[t.zone].append(t.delay_min)
    zone_rates = {z: sum(1 for d in v if d >= 10) / len(v) for z, v in by_zone.items()}
    return {"incidents": incidents, "weather": weather, "trends": trends, "zone_rates": zone_rates,
            "unit_events": unit_events, "peak": peak_hour(now)}


def predict_delays(model: DelayRiskModel, trains: list[TrainState], ctx: dict, top: int = 30) -> list[dict]:
    if not trains:
        return []
    feats = [model.features(t, ctx) for t in trains]
    probs = model.predict_proba(np.array(feats, dtype=float))
    out = []
    for t, x, p in zip(trains, feats, probs, strict=True):
        if t.delay_min >= SEVERE:
            continue  # ya es severo: no es una predicción
        exp_delay = t.delay_min + max(0.0, ctx["trends"].get(t.train_id, 0.0)) * HORIZON_MIN * 0.5
        if t.projected_delay_min is not None:
            exp_delay = max(exp_delay, float(t.projected_delay_min))
        out.append({
            "train_id": t.train_id, "product": t.product, "group": t.group, "zone": t.zone,
            "current_delay": t.delay_min, "probability_severe_30min": round(float(p), 3),
            "expected_delay_30min": round(exp_delay, 1), "units": t.units,
            "drivers": model.contributions(x), "origin": t.origin, "destination": t.destination,
        })
    out.sort(key=lambda r: -r["probability_severe_30min"])
    return out[:top]


# ----------------------------------------------------------------------------- averías

def unit_failure_risk(store, poll_interval_s: int, days: int = 14, now: datetime | None = None,
                      horizon_service_h: float = 4.0, alpha_h: float = 6.0) -> list[dict]:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    units = store.query("SELECT * FROM unit_obs")
    events = store.unit_events(since=since, limit=100000)
    recent_cut = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    ev_n: dict[str, int] = defaultdict(int)
    ev_recent: dict[str, int] = defaultdict(int)
    last_ev: dict[str, str] = {}
    for e in events:
        ev_n[e["unit"]] += 1
        if e["ts"] >= recent_cut:
            ev_recent[e["unit"]] += 1
        last_ev[e["unit"]] = max(last_ev.get(e["unit"], ""), e["ts"])
    hours = {u["unit"]: max(u["n_obs"] * poll_interval_s / 3600, 0.05) for u in units}
    # tasa por serie (prior)
    s_ev: dict[str, float] = defaultdict(float)
    s_h: dict[str, float] = defaultdict(float)
    for u in units:
        s_ev[u["series"]] += ev_n.get(u["unit"], 0)
        s_h[u["series"]] += hours[u["unit"]]
    total_rate = (sum(s_ev.values()) + 1) / (sum(s_h.values()) + 10)
    out = []
    for u in units:
        s = u["series"]
        series_rate = (s_ev[s] + total_rate * 10) / (s_h[s] + 10)
        lam = (ev_n.get(u["unit"], 0) + alpha_h * series_rate) / (hours[u["unit"]] + alpha_h)
        p = 1 - math.exp(-lam * horizon_service_h)
        out.append({
            "unit": u["unit"], "series": s, "events": ev_n.get(u["unit"], 0), "events_24h": ev_recent.get(u["unit"], 0),
            "service_hours": round(hours[u["unit"]], 1), "rate_per_100h": round(lam * 100, 2),
            "series_rate_per_100h": round(series_rate * 100, 2),
            "probability_event_4h": round(p, 3),
            "risk_level": "ALTO" if p >= 0.5 else "MEDIO" if p >= 0.2 else "BAJO",
            "relative_to_series": round(lam / series_rate, 2) if series_rate else None,
            "last_event": last_ev.get(u["unit"]), "last_train": u["last_train"], "last_zone": u["last_zone"],
            "last_delay": u["last_delay"],
        })
    out.sort(key=lambda r: (-r["probability_event_4h"], -r["events"]))
    return out


def unit_event_counts(store, days: int = 14, now: datetime | None = None) -> dict[str, int]:
    since = ((now or datetime.now(UTC)) - timedelta(days=days)).isoformat(timespec="seconds")
    return {r["unit"]: r["n"] for r in store.query(
        "SELECT unit, COUNT(*) AS n FROM unit_events WHERE ts >= ? GROUP BY unit", (since,))}


# ----------------------------------------------------------------------------- zonas

def zone_forecast(store, trains: list[TrainState], incidents: list[Incident], now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    since = (now - timedelta(minutes=70)).isoformat(timespec="seconds")
    rows = store.query(
        "SELECT ts, zone, SUM(CASE WHEN delay >= 5 THEN 1 ELSE 0 END) AS d, COUNT(*) AS n "
        "FROM train_obs WHERE ts >= ? GROUP BY ts, zone ORDER BY ts", (since,))
    series: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for r in rows:
        t = (datetime.fromisoformat(r["ts"]) - now).total_seconds() / 60
        series[r["zone"]].append((t, float(r["d"])))
    current: dict[str, int] = defaultdict(int)
    total: dict[str, int] = defaultdict(int)
    for t in trains:
        total[t.zone] += 1
        if t.delay_min >= 5:
            current[t.zone] += 1
    out = []
    for zone in set(total) | set(series):
        pts = series.get(zone, [])
        slope = 0.0
        if len(pts) >= 3:
            xs = np.array([p[0] for p in pts])
            ys = np.array([p[1] for p in pts])
            if xs.std() > 0:
                slope = float(np.polyfit(xs, ys, 1)[0])
        open_inc = [i for i in incidents if i.zone == zone and i.operational]
        inc_effect = sum(0.8 * i.severity for i in open_inc)
        now_d = current.get(zone, 0)
        forecast = max(0.0, now_d + slope * 60 * 0.5 + inc_effect)
        out.append({
            "zone": zone, "trains": total.get(zone, 0), "delayed_now": now_d,
            "trend_per_hour": round(slope * 60, 2), "open_incidents": len(open_inc),
            "forecast_delayed_1h": round(forecast, 1),
            "direction": "▲ empeora" if forecast > now_d + 0.5 else "▼ mejora" if forecast < now_d - 0.5 else "= estable",
        })
    out.sort(key=lambda r: -r["forecast_delayed_1h"])
    return out


def series_of(units: list[str]) -> list[str]:
    return sorted({unit_series(u) for u in units})
