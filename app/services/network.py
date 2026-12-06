"""Servicio de red: orquesta ingesta → limpieza → almacenamiento → analítica → alertas.

Es el único punto que muta el estado; la API y los agentes leen de aquí (solo lectura).
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta

from app.agents.sentinel import Sentinel
from app.analytics import anomalies, prediction, rankings
from app.analytics.impact import ImpactModel
from app.config import Settings
from app.data.cleaning import build_snapshot
from app.data.sources.public_apis import RadarSource, TrenaliaSource, fetch_raw
from app.data.sources.simulator import NetworkSimulator
from app.data.store import Store
from app.models import NetworkAlert, NetworkSnapshot
from app.monitoring.metrics import STATS
from app.rag.retriever import Retriever

log = logging.getLogger(__name__)

RETRAIN_EVERY = 30  # ciclos


class NetworkService:
    def __init__(self, settings: Settings, store: Store | None = None, retriever: Retriever | None = None) -> None:
        self.settings = settings
        if store is None:
            store = Store(self._db_path(settings))
        self.store = store
        self.retriever = retriever or Retriever(settings.knowledge_base_dir)
        self.impact = ImpactModel()
        self.risk_model = prediction.DelayRiskModel()
        self.sentinel = Sentinel(self.retriever, self.impact)
        self.mode = settings.data_mode
        self.simulator: NetworkSimulator | None = None
        self.snapshot: NetworkSnapshot | None = None
        self.prev_positions: dict[str, dict] = {}
        self.cache: dict = {}
        self.cycles = 0
        self.ready = False  # False mientras se genera el histórico demo
        self.last_cycle_s = 0.0
        self._lock = threading.RLock()
        self._seen_failure_incidents: set[str] = set()
        self._trenalia = TrenaliaSource(settings.trenalia_base_url, settings.http_timeout_s, settings.http_user_agent)
        self._radar = RadarSource(settings.radar_base_url, settings.http_timeout_s, settings.http_user_agent)
        if self.mode == "demo":
            self._init_simulator()

    # ------------------------------------------------------------------ arranque
    @staticmethod
    def _db_path(settings: Settings):
        """El modo demo usa su propia base (se regenera en cada arranque) para no mezclar datos simulados con reales."""
        path = settings.db_path
        if str(path) == ":memory:" or settings.data_mode != "demo":
            return path
        demo = path.with_name(path.stem + "_demo" + path.suffix)
        for suffix in ("", "-wal", "-shm"):
            p = demo.with_name(demo.name + suffix)
            if p.exists():
                p.unlink()
        return demo

    def _init_simulator(self, start: datetime | None = None) -> None:
        hours = self.settings.demo_history_hours
        self.simulator = NetworkSimulator(self.settings.demo_seed, start or datetime.now(UTC) - timedelta(hours=hours))

    def bootstrap_demo_history(self, step_min: int = 5) -> int:
        """Genera histórico simulado hasta 'ahora' para que rankings y modelos tengan datos."""
        assert self.simulator is not None
        n = 0
        now = datetime.now(UTC)
        while self.simulator.now < now - timedelta(minutes=step_min):
            self.simulator.advance(step_min)
            self.run_cycle(raw=self.simulator.raw(), now=self.simulator.now, retrain=False)
            n += 1
        self.retrain()
        self.ready = True
        return n

    # ------------------------------------------------------------------ ciclo
    def fetch(self) -> tuple[dict, datetime]:
        if self.mode == "demo":
            assert self.simulator is not None
            now = datetime.now(UTC)
            minutes = max(0.5, (now - self.simulator.now).total_seconds() / 60)
            self.simulator.advance(minutes)
            return self.simulator.raw(), self.simulator.now
        raw = fetch_raw(self._trenalia, self._radar)
        if raw.get("radar_fleet") is None and raw.get("trenalia_trains") is None:
            if self.snapshot is None and self.settings.fallback_to_demo:
                log.warning("APIs públicas no disponibles; se activa el simulador (modo demo).")
                self.mode = "demo"
                if str(self.settings.db_path) != ":memory:":  # nunca mezclar datos simulados con el histórico real
                    self.store.close()
                    self.store = Store(self._db_path(self.settings.model_copy(update={"data_mode": "demo"})))
                self._init_simulator()
                self.bootstrap_demo_history()
                return self.simulator.raw(), self.simulator.now  # type: ignore[union-attr]
            raise RuntimeError(f"Sin datos de trenes: {raw.get('errors')}")
        return raw, datetime.now(UTC)

    def run_cycle(self, raw: dict | None = None, now: datetime | None = None, retrain: bool = True) -> NetworkSnapshot:
        t0 = time.perf_counter()
        if raw is None:
            raw, now = self.fetch()
        now = now or datetime.now(UTC)
        snap = build_snapshot(raw, now=now, mode=self.mode)

        with self._lock:
            prev = self.store.last_obs_by_train(now)
            jumps = anomalies.delay_jumps(prev, snap.trains, now)
            jump_ids = {j["train"].train_id for j in jumps}
            by_id = {t.train_id: t for t in snap.trains}
            # saltos detectados por la fuente externa (Trenalia) que no hayamos visto ya
            for ext in snap.external_alerts:
                if ext.kind == "salto_retraso":
                    for tid in ext.trains:
                        if tid in by_id and tid not in jump_ids:
                            gained = _first_int(ext.detail) or 10
                            jumps.append({"train": by_id[tid], "delta": float(gained), "gap_min": 0})
                            jump_ids.add(tid)
            events = []
            for j in jumps:
                t = j["train"]
                for u in t.units:
                    events.append({"ts": now, "unit": u, "train_id": t.train_id, "kind": "salto_retraso",
                                   "delta": j["delta"], "zone": t.zone, "detail": f"+{int(j['delta'])} min"})
            for inc in snap.incidents:
                if inc.cause == "averia_tren" and inc.id not in self._seen_failure_incidents:
                    self._seen_failure_incidents.add(inc.id)
                    # se atribuye a los trenes citados en el texto; si no, solo si el aviso señala 1-2 trenes
                    named = [tid for tid in by_id if len(tid) >= 4 and tid in inc.text]
                    targets = named or (inc.affected_trains if len(inc.affected_trains) <= 2 else [])
                    for tid in targets:
                        t = by_id.get(tid)
                        for u in (t.units if t else []):
                            events.append({"ts": now, "unit": u, "train_id": tid, "kind": "averia_reportada",
                                           "delta": 0.0, "zone": t.zone, "detail": inc.id})
            self.store.add_unit_events(events)
            self.store.save_snapshot(now, self.mode, snap.trains, snap.incidents)

            alerts = anomalies.detect_alerts(snap.trains, snap.incidents, snap.weather, jumps, now)
            alerts = self.sentinel.enrich(alerts, snap, self.store, prev)
            self.store.upsert_alerts(alerts)
            self.store.close_alerts_except({a.id for a in alerts}, before=now - timedelta(minutes=30))

            self.prev_positions = prev
            self.snapshot = snap
            self.cycles += 1
            if retrain and self.cycles % RETRAIN_EVERY == 0:
                self.retrain()
            self._refresh_cache(now)
            if self.mode == "live":
                self.ready = True
            if self.cycles % 120 == 0:
                self.store.purge(self.settings.history_retention_days, now)

        delays = sorted(t.delay_min for t in snap.trains)
        STATS.record_network(
            now.timestamp(), len(snap.trains), sum(1 for d in delays if d >= 5),
            float(delays[len(delays) // 2]) if delays else 0.0,
            sum(1 for i in snap.incidents if i.operational), len(self.cache.get("alerts", [])),
        )
        self.last_cycle_s = round(time.perf_counter() - t0, 3)
        STATS.record_ingest("ciclo_completo", True, self.last_cycle_s, items=len(snap.trains))
        return snap

    def retrain(self) -> None:
        try:
            self.risk_model.train_from_store(self.store, now=self.snapshot.ts if self.snapshot else None)
            self.impact.calibrate(self.store, now=self.snapshot.ts if self.snapshot else None)
        except Exception as exc:
            log.exception("Fallo al reentrenar: %s", exc)
            STATS.record_error("reentrenamiento", str(exc))

    def _refresh_cache(self, now: datetime) -> None:
        snap = self.snapshot
        assert snap is not None
        poll = self.settings.poll_interval_s if self.mode == "live" else 300
        unit_ev = prediction.unit_event_counts(self.store, now=now)
        ctx = prediction.build_context(snap.trains, snap.incidents, snap.weather, self.prev_positions, unit_ev, now)
        self.cache = {
            "ts": now,
            "classification": anomalies.classify_delays(snap.trains),
            "alerts": self.store.alerts(open_only=True, limit=80),
            "delay_predictions": prediction.predict_delays(self.risk_model, snap.trains, ctx, top=40),
            "failure_predictions": prediction.unit_failure_risk(self.store, poll, now=now)[:40],
            "zone_forecast": prediction.zone_forecast(self.store, snap.trains, snap.incidents, now),
            "units_ranking": rankings.units_ranking(self.store, poll, now=now),
            "series_ranking": rankings.series_ranking(self.store, poll),
            "zones_ranking": rankings.zones_ranking(snap.trains, snap.incidents, self.store),
            "products": rankings.products_punctuality(snap.trains),
            "causes": rankings.causes_breakdown([i for i in snap.incidents]),
        }

    # ------------------------------------------------------------------ lectura (para API y agentes)
    @property
    def poll_seconds(self) -> int:
        return self.settings.poll_interval_s if self.mode == "live" else 300

    def summary(self) -> dict:
        snap = self.snapshot
        if snap is None:
            return {"ready": False}
        delays = sorted(t.delay_min for t in snap.trains)
        n = len(delays)
        op_inc = [i for i in snap.incidents if i.operational]
        cls = self.cache.get("classification", {})
        return {
            "ready": True,
            "ts": snap.ts.isoformat(timespec="seconds"),
            "mode": self.mode,
            "trains": n,
            "delayed_5": sum(1 for d in delays if d >= 5),
            "delayed_15": sum(1 for d in delays if d >= 15),
            "median_delay": delays[n // 2] if n else 0,
            "p90_delay": delays[int(0.9 * (n - 1))] if n else 0,
            "on_time_pct": round(100 * sum(1 for d in delays if d < 5) / n, 1) if n else 0,
            "incidents_active": len(op_inc),
            "incidents_total": len(snap.incidents),
            "incidents_severe": sum(1 for i in op_inc if i.severity >= 3),
            "alerts_open": len(self.cache.get("alerts", [])),
            "delays_propagated": sum(1 for v in cls.values() if v == "propagado"),
            "delays_isolated": sum(1 for v in cls.values() if v == "puntual"),
            "weather_warnings": len([w for w in snap.weather if w.level >= 2]),
            "sources": snap.source_status,
            "attribution": snap.attribution,
            "cycle_seconds": self.last_cycle_s,
            "model": self.risk_model.status,
        }

    def train(self, train_id: str) -> dict | None:
        snap = self.snapshot
        if snap is None:
            return None
        t = next((x for x in snap.trains if x.train_id == train_id), None)
        if t is None:
            return None
        hist = self.store.train_history(train_id, limit=90)
        near = [i for i in snap.incidents if i.operational and i.lat is not None
                and anomalies.haversine_km(i.lat, i.lon, t.lat, t.lon) <= anomalies.incident_radius_km(i) * 1.5]
        pred = next((p for p in self.cache.get("delay_predictions", []) if p["train_id"] == train_id), None)
        return {
            **t.model_dump(mode="json"),
            "delay_type": self.cache.get("classification", {}).get(train_id),
            "history": [{"ts": h["ts"], "delay": h["delay"]} for h in hist],
            "nearby_incidents": [{"id": i.id, "title": i.title, "cause": i.cause, "severity": i.severity} for i in near],
            "prediction": pred,
        }

    def incident(self, incident_id: str):
        snap = self.snapshot
        if snap is None:
            return None
        return next((i for i in snap.incidents if i.id == incident_id), None)

    def incident_analysis(self, incident_id: str) -> dict | None:
        inc = self.incident(incident_id)
        if inc is None or self.snapshot is None:
            return None
        from app.agents.sentinel import CAUSE_QUERIES

        explanation = self.impact.explain(inc, self.snapshot, self.store)
        impact = self.impact.estimate(inc, self.snapshot.trains, self.snapshot.ts, self.prev_positions)
        procedures = self.retriever.search(CAUSE_QUERIES.get(explanation["probable_cause"], inc.title), k=2)
        return {"incident": inc.model_dump(mode="json"), "explanation": explanation, "impact": impact,
                "procedures": procedures}

    def unit_detail(self, unit: str) -> dict | None:
        u = self.store.unit(unit)
        if u is None:
            return None
        events = self.store.unit_events(unit=unit, limit=100)
        risk = next((r for r in prediction.unit_failure_risk(self.store, self.poll_seconds) if r["unit"] == unit), None)
        current = None
        if self.snapshot:
            current = next((t.model_dump(mode="json") for t in self.snapshot.trains if unit in t.units), None)
        return {**u, "events": events, "risk": risk, "current_train": current}

    def alerts(self) -> list[NetworkAlert]:
        return self.cache.get("alerts", [])

    def close(self) -> None:
        self._trenalia.close()
        self._radar.close()
        self.store.close()


def _first_int(text: str) -> int | None:
    import re

    m = re.search(r"(\d+)", text or "")
    return int(m.group(1)) if m else None
