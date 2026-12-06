"""Almacenamiento local en SQLite (histórico para analítica y predicción).

SQLite es suficiente para el volumen de un centro de control académico (cientos de trenes
cada minuto) y no requiere un servicio adicional. El acceso está serializado con un lock.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.models import Incident, NetworkAlert, TrainState, unit_series

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    ts TEXT PRIMARY KEY, mode TEXT, n_trains INT, n_delayed INT, median_delay REAL, p90_delay REAL,
    n_incidents INT
);
CREATE TABLE IF NOT EXISTS train_obs (
    ts TEXT, train_id TEXT, product TEXT, grp TEXT, zone TEXT, lat REAL, lon REAL, delay INT,
    projected INT, units TEXT
);
CREATE INDEX IF NOT EXISTS ix_obs_train ON train_obs(train_id, ts);
CREATE INDEX IF NOT EXISTS ix_obs_ts ON train_obs(ts);
CREATE TABLE IF NOT EXISTS unit_obs (
    unit TEXT PRIMARY KEY, series TEXT, n_obs INT, last_seen TEXT, last_train TEXT, last_zone TEXT,
    last_lat REAL, last_lon REAL, last_delay INT, sum_delay REAL
);
CREATE TABLE IF NOT EXISTS unit_events (
    ts TEXT, unit TEXT, series TEXT, train_id TEXT, kind TEXT, delta REAL, zone TEXT, detail TEXT
);
CREATE INDEX IF NOT EXISTS ix_uev_unit ON unit_events(unit, ts);
CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY, first_seen TEXT, last_seen TEXT, source TEXT, title TEXT, text TEXT, cause TEXT,
    severity INT, zone TEXT, lat REAL, lon REAL, lines TEXT, active INT, payload TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY, ts TEXT, kind TEXT, severity INT, zone TEXT, title TEXT, payload TEXT, open INT
);
"""


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL") if self.path != ":memory:" else None
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------------ escritura
    def save_snapshot(self, ts: datetime, mode: str, trains: list[TrainState], incidents: list[Incident]) -> None:
        delays = sorted(t.delay_min for t in trains)
        n = len(delays)
        med = float(delays[n // 2]) if n else 0.0
        p90 = float(delays[int(0.9 * (n - 1))]) if n else 0.0
        t_iso = _iso(ts)
        with self._lock:
            c = self._conn
            c.execute(
                "INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?,?,?)",
                (t_iso, mode, n, sum(1 for d in delays if d >= 5), med, p90, sum(1 for i in incidents if i.operational)),
            )
            c.executemany(
                "INSERT INTO train_obs VALUES (?,?,?,?,?,?,?,?,?,?)",
                [(t_iso, t.train_id, t.product, t.group, t.zone, t.lat, t.lon, t.delay_min, t.projected_delay_min,
                  ",".join(t.units)) for t in trains],
            )
            for t in trains:
                for u in t.units:
                    c.execute(
                        """INSERT INTO unit_obs VALUES (?,?,1,?,?,?,?,?,?,?)
                           ON CONFLICT(unit) DO UPDATE SET n_obs=n_obs+1, last_seen=excluded.last_seen,
                           last_train=excluded.last_train, last_zone=excluded.last_zone, last_lat=excluded.last_lat,
                           last_lon=excluded.last_lon, last_delay=excluded.last_delay, sum_delay=sum_delay+excluded.sum_delay""",
                        (u, unit_series(u), t_iso, t.train_id, t.zone, t.lat, t.lon, t.delay_min, float(t.delay_min)),
                    )
            for inc in incidents:
                c.execute(
                    """INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?)
                       ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen, active=1, severity=excluded.severity,
                       payload=excluded.payload""",
                    (inc.id, _iso(inc.first_seen or ts), t_iso, inc.source, inc.title, inc.text, inc.cause, inc.severity,
                     inc.zone, inc.lat, inc.lon, ",".join(inc.lines), inc.model_dump_json()),
                )
            ids = [i.id for i in incidents]
            if ids:
                c.execute(f"UPDATE incidents SET active=0 WHERE id NOT IN ({','.join('?' * len(ids))})", ids)
            else:
                c.execute("UPDATE incidents SET active=0")
            c.commit()

    def add_unit_events(self, events: Iterable[dict]) -> int:
        rows = [
            (_iso(e["ts"]), e["unit"], unit_series(e["unit"]), e["train_id"], e["kind"], e.get("delta", 0.0),
             e.get("zone", "Otras"), e.get("detail", ""))
            for e in events
        ]
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany("INSERT INTO unit_events VALUES (?,?,?,?,?,?,?,?)", rows)
            self._conn.commit()
        return len(rows)

    def upsert_alerts(self, alerts: Iterable[NetworkAlert]) -> list[NetworkAlert]:
        """Inserta alertas nuevas; devuelve solo las que no existían (deduplicación)."""
        new = []
        with self._lock:
            for a in alerts:
                exists = self._conn.execute("SELECT 1 FROM alerts WHERE id=?", (a.id,)).fetchone()
                if exists:
                    self._conn.execute("UPDATE alerts SET open=1, payload=? WHERE id=?", (a.model_dump_json(), a.id))
                    continue
                self._conn.execute(
                    "INSERT INTO alerts VALUES (?,?,?,?,?,?,?,1)",
                    (a.id, _iso(a.ts), a.kind, a.severity, a.zone, a.title, a.model_dump_json()),
                )
                new.append(a)
            self._conn.commit()
        return new

    def close_alerts_except(self, open_ids: set[str], before: datetime) -> None:
        with self._lock:
            rows = self._conn.execute("SELECT id, ts FROM alerts WHERE open=1").fetchall()
            for r in rows:
                if r["id"] not in open_ids and r["ts"] < _iso(before):
                    self._conn.execute("UPDATE alerts SET open=0 WHERE id=?", (r["id"],))
            self._conn.commit()

    def purge(self, retention_days: int, now: datetime | None = None) -> None:
        limit = _iso((now or datetime.now(UTC)) - timedelta(days=retention_days))
        with self._lock:
            for table in ("train_obs", "snapshots", "unit_events"):
                self._conn.execute(f"DELETE FROM {table} WHERE ts < ?", (limit,))
            self._conn.commit()

    # ------------------------------------------------------------------ lectura
    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def last_obs_by_train(self, before_ts: datetime, max_age_min: int = 20) -> dict[str, dict]:
        """Última observación de cada tren anterior a `before_ts` (para detectar saltos de retraso)."""
        lo = _iso(before_ts - timedelta(minutes=max_age_min))
        hi = _iso(before_ts)
        rows = self.query(
            """SELECT o.* FROM train_obs o JOIN (
                   SELECT train_id, MAX(ts) AS mts FROM train_obs WHERE ts >= ? AND ts < ? GROUP BY train_id
               ) m ON o.train_id = m.train_id AND o.ts = m.mts""",
            (lo, hi),
        )
        return {r["train_id"]: r for r in rows}

    def train_history(self, train_id: str, limit: int = 120) -> list[dict]:
        rows = self.query("SELECT * FROM train_obs WHERE train_id=? ORDER BY ts DESC LIMIT ?", (train_id, limit))
        return list(reversed(rows))

    def snapshots(self, since: datetime) -> list[dict]:
        return self.query("SELECT * FROM snapshots WHERE ts >= ? ORDER BY ts", (_iso(since),))

    def unit(self, unit: str) -> dict | None:
        rows = self.query("SELECT * FROM unit_obs WHERE unit=?", (unit,))
        return rows[0] if rows else None

    def units(self, q: str | None = None, limit: int = 200) -> list[dict]:
        if q:
            return self.query("SELECT * FROM unit_obs WHERE unit LIKE ? OR series LIKE ? ORDER BY last_seen DESC LIMIT ?",
                              (f"%{q}%", f"{q}%", limit))
        return self.query("SELECT * FROM unit_obs ORDER BY last_seen DESC LIMIT ?", (limit,))

    def unit_events(self, unit: str | None = None, since: datetime | None = None, limit: int = 500) -> list[dict]:
        sql, params = "SELECT * FROM unit_events WHERE 1=1", []
        if unit:
            sql += " AND unit=?"
            params.append(unit)
        if since:
            sql += " AND ts >= ?"
            params.append(_iso(since))
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        return self.query(sql, tuple(params))

    def incidents_history(self, since: datetime) -> list[dict]:
        return self.query("SELECT id, first_seen, last_seen, cause, severity, zone, lat, lon, active FROM incidents WHERE last_seen >= ?",
                          (_iso(since),))

    def alerts(self, open_only: bool = True, limit: int = 100) -> list[NetworkAlert]:
        sql = "SELECT payload FROM alerts" + (" WHERE open=1" if open_only else "") + " ORDER BY ts DESC LIMIT ?"
        return [NetworkAlert.model_validate_json(r["payload"]) for r in self.query(sql, (limit,))]

    def counts(self) -> dict[str, int]:
        out = {}
        for t in ("snapshots", "train_obs", "unit_obs", "unit_events", "incidents", "alerts"):
            out[t] = self.query(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]
        return out

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def to_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
