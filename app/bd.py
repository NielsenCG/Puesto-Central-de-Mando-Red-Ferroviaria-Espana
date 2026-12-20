"""Base de datos SQLite donde guardamos el histórico para los rankings, las predicciones y los agentes."""

import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.modelos import Alerta
from app.utiles import iso, serie_de

TABLAS = '''
CREATE TABLE IF NOT EXISTS snapshots (
    ts TEXT PRIMARY KEY, mode TEXT, n_trains INT, n_delayed INT, median_delay REAL, p90_delay REAL, n_incidents INT);
CREATE TABLE IF NOT EXISTS train_obs (
    ts TEXT, train_id TEXT, product TEXT, grp TEXT, zone TEXT, lat REAL, lon REAL, delay INT, projected INT, units TEXT);
CREATE INDEX IF NOT EXISTS ix_obs_train ON train_obs(train_id, ts);
CREATE INDEX IF NOT EXISTS ix_obs_ts ON train_obs(ts);
CREATE TABLE IF NOT EXISTS unit_obs (
    unit TEXT PRIMARY KEY, series TEXT, n_obs INT, last_seen TEXT, last_train TEXT, last_zone TEXT,
    last_lat REAL, last_lon REAL, last_delay INT, sum_delay REAL, service_s REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS unit_days (unit TEXT, day TEXT, service_s REAL, PRIMARY KEY (unit, day));
CREATE TABLE IF NOT EXISTS unit_events (
    ts TEXT, unit TEXT, series TEXT, train_id TEXT, kind TEXT, delta REAL, zone TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS ix_uev_unit ON unit_events(unit, ts);
CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY, first_seen TEXT, last_seen TEXT, source TEXT, title TEXT, text TEXT, cause TEXT,
    severity INT, zone TEXT, lat REAL, lon REAL, lines TEXT, active INT, payload TEXT);
CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY, ts TEXT, kind TEXT, severity INT, zone TEXT, title TEXT, payload TEXT, open INT);
'''

# El tiempo de servicio es lo que ha pasado desde la última vez que se vio la unidad, como máximo 15 minutos
SERVICIO = 'MIN(900, MAX(0, (julianday(?) - julianday(last_seen)) * 86400))'


def clave_horaria(alerta_id):
    """Quita la hora del final del id, de 'outlier:03152:2026121910' se queda con 'outlier:03152'."""
    if alerta_id.split(':')[0] in ('outlier', 'jump', 'cluster'):
        return alerta_id.rpartition(':')[0]
    return None


class BD:
    def __init__(self, ruta):
        if str(ruta) != ':memory:':
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.con = sqlite3.connect(str(ruta), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute('PRAGMA journal_mode=WAL')
        self.con.executescript(TABLAS)
        self.actualizar_base_antigua()
        self.con.commit()

    def actualizar_base_antigua(self):
        """Actualiza las bases de datos que se crearon con las primeras versiones de la aplicación."""
        cur = self.con.cursor()
        if 'service_s' not in [c['name'] for c in cur.execute('PRAGMA table_info(unit_obs)')]:
            cur.execute('ALTER TABLE unit_obs ADD COLUMN service_s REAL DEFAULT 0')
        if not cur.execute('SELECT 1 FROM unit_days LIMIT 1').fetchone():
            cur.execute('INSERT INTO unit_days SELECT unit, substr(last_seen, 1, 10), service_s FROM unit_obs WHERE service_s > 0')
        # Antes se guardaba el mismo salto en cada ciclo, por lo que dejamos solo el primero
        cur.execute('''DELETE FROM unit_events WHERE rowid IN (
            SELECT b.rowid FROM unit_events a JOIN unit_events b ON a.unit = b.unit AND a.train_id = b.train_id
                AND a.kind = b.kind AND a.detail = b.detail AND a.rowid < b.rowid
            WHERE b.kind = 'salto_retraso' AND julianday(b.ts) - julianday(a.ts) BETWEEN 0 AND 5.0 / 1440)''')

    def cerrar(self):
        with self.lock:
            self.con.close()

    def consulta(self, sql, *params):
        with self.lock:
            return [dict(f) for f in self.con.execute(sql, params).fetchall()]

    # Funciones para guardar datos

    def guardar_ciclo(self, ahora, modo, trenes, incidencias):
        retrasos = sorted(t.delay_min for t in trenes)
        n = len(retrasos)
        mediana = retrasos[n // 2] if n else 0
        p90 = retrasos[int(0.9 * (n - 1))] if n else 0
        ts = iso(ahora)
        with self.lock:
            cur = self.con.cursor()
            cur.execute('INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?,?,?)',
                        (ts, modo, n, sum(r >= 5 for r in retrasos), mediana, p90, sum(i.operativa for i in incidencias)))
            for t in trenes:
                cur.execute('INSERT INTO train_obs VALUES (?,?,?,?,?,?,?,?,?,?)',
                            (ts, t.train_id, t.product, t.group, t.zone, t.lat, t.lon, t.delay_min, t.projected_delay_min, ','.join(t.units)))
                for u in t.units:
                    self.guardar_unidad(cur, ts, u, t)
            for i in incidencias:
                cur.execute('''INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?)
                    ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen, active=1, severity=excluded.severity, title=excluded.title,
                        text=excluded.text, cause=excluded.cause, zone=excluded.zone, lat=excluded.lat, lon=excluded.lon,
                        lines=excluded.lines, payload=excluded.payload''',
                            (i.id, iso(i.first_seen or ahora), ts, i.source, i.title, i.text, i.cause, i.severity, i.zone, i.lat, i.lon,
                             ','.join(i.lines), i.model_dump_json()))
            ids = [i.id for i in incidencias]
            cur.execute(f"UPDATE incidents SET active=0 WHERE id NOT IN ({','.join('?' * len(ids))})", ids)
            self.con.commit()

    def guardar_unidad(self, cur, ts, unidad, t):
        cur.execute(f'''INSERT INTO unit_days SELECT unit, ?, {SERVICIO} FROM unit_obs WHERE unit = ?
            ON CONFLICT(unit, day) DO UPDATE SET service_s = service_s + excluded.service_s''', (ts[:10], ts, unidad))
        cur.execute(f'UPDATE unit_obs SET service_s = COALESCE(service_s, 0) + {SERVICIO} WHERE unit = ?', (ts, unidad))
        cur.execute('''INSERT INTO unit_obs VALUES (?,?,1,?,?,?,?,?,?,?,0)
            ON CONFLICT(unit) DO UPDATE SET n_obs=n_obs+1, last_seen=excluded.last_seen, last_train=excluded.last_train,
                last_zone=excluded.last_zone, last_lat=excluded.last_lat, last_lon=excluded.last_lon,
                last_delay=excluded.last_delay, sum_delay=sum_delay+excluded.sum_delay''',
                    (unidad, serie_de(unidad), ts, t.train_id, t.zone, t.lat, t.lon, t.delay_min, t.delay_min))

    def guardar_eventos(self, ahora, eventos):
        """Guarda los eventos, cada uno es (unidad, tren, tipo, minutos ganados, detalle)."""
        with self.lock:
            for unidad, tren, tipo, delta, detalle in eventos:
                self.con.execute('INSERT INTO unit_events VALUES (?,?,?,?,?,?,?,?)',
                                 (iso(ahora), unidad, serie_de(unidad), tren.train_id, tipo, delta, tren.zone, detalle))
            self.con.commit()

    def guardar_alertas(self, alertas):
        with self.lock:
            for a in alertas:
                previa = self.con.execute('SELECT ts FROM alerts WHERE id=? AND open=1', (a.id,)).fetchone()
                # Si la alerta ya estaba abierta se mantiene la hora a la que se abrió
                if previa:
                    a.ts = datetime.fromisoformat(previa['ts'])
                self.con.execute('''INSERT INTO alerts VALUES (?,?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET
                    open=1, ts=excluded.ts, severity=excluded.severity, title=excluded.title, payload=excluded.payload''',
                                 (a.id, iso(a.ts), a.kind, a.severity, a.zone, a.title, a.model_dump_json()))
            self.con.commit()

    def cerrar_alertas(self, abiertas, limite):
        """Cierra las alertas que ya no están en abiertas. Los saltos solo se ven en un ciclo, por eso se dejan hasta el limite."""
        horarias = {clave_horaria(i) for i in abiertas} - {None}
        cerrar = []
        for a in self.consulta('SELECT id, ts, kind FROM alerts WHERE open=1'):
            reciente = a['kind'] == 'salto_retraso' and a['ts'] >= iso(limite) and clave_horaria(a['id']) not in horarias
            if a['id'] not in abiertas and not reciente:
                cerrar.append((a['id'],))
        with self.lock:
            self.con.executemany('UPDATE alerts SET open=0 WHERE id=?', cerrar)
            self.con.commit()

    def purgar(self, dias, ahora=None):
        limite = iso((ahora or datetime.now(UTC)) - timedelta(days=dias))
        with self.lock:
            for tabla in ('train_obs', 'snapshots', 'unit_events'):
                self.con.execute(f'DELETE FROM {tabla} WHERE ts < ?', (limite,))
            self.con.execute('DELETE FROM unit_days WHERE day < ?', (limite[:10],))
            self.con.execute('DELETE FROM alerts WHERE open=0 AND ts < ?', (limite,))
            self.con.execute('DELETE FROM incidents WHERE active=0 AND last_seen < ?', (limite,))
            self.con.commit()

    # Funciones para leer datos

    def ultimas_posiciones(self, ahora):
        """Obtiene la última observación de cada tren en los 20 minutos anteriores."""
        filas = self.consulta('''SELECT o.* FROM train_obs o JOIN (
                SELECT train_id, MAX(ts) AS ultima FROM train_obs WHERE ts >= ? AND ts < ? GROUP BY train_id) m
            ON o.train_id = m.train_id AND o.ts = m.ultima''', iso(ahora - timedelta(minutes=20)), iso(ahora))
        return {f['train_id']: f for f in filas}

    def historial_tren(self, tren, desde, limite=90):
        # El número de tren se repite cada día, si no usamos desde se mezclaría con el viaje de ayer
        filas = self.consulta('SELECT ts, delay FROM train_obs WHERE train_id=? AND ts >= ? ORDER BY ts DESC LIMIT ?', tren, iso(desde), limite)
        return filas[::-1]

    def ciclos(self, desde):
        return self.consulta('SELECT * FROM snapshots WHERE ts >= ? ORDER BY ts', iso(desde))

    def unidades(self, q=None):
        if not q:
            return self.consulta('SELECT * FROM unit_obs ORDER BY last_seen DESC')
        q = q.strip().upper()
        return self.consulta('''SELECT * FROM unit_obs WHERE instr(upper(unit), ?) OR instr(upper(series), ?) = 1
                                ORDER BY last_seen DESC''', q, q)

    def servicio(self, desde):
        """Obtiene los segundos de servicio de cada unidad."""
        return {f['unit']: f['s'] for f in self.consulta('SELECT unit, SUM(service_s) AS s FROM unit_days WHERE day >= ? GROUP BY unit', iso(desde)[:10])}

    def eventos(self, unidad=None, desde=None, limite=500):
        sql, params = 'SELECT * FROM unit_events WHERE ts >= ?', [iso(desde) if desde else '']
        if unidad:
            sql += ' AND unit = ?'
            params.append(unidad)
        return self.consulta(sql + ' ORDER BY ts DESC LIMIT ?', *params, limite)

    def eventos_por_unidad(self, ahora, dias=14):
        """Cuenta los eventos de cada unidad. Devuelve un diccionario {unidad: {n, n24, ultimo}}."""
        filas = self.consulta('SELECT unit, COUNT(*) AS n, SUM(ts >= ?) AS n24, MAX(ts) AS ultimo FROM unit_events WHERE ts >= ? GROUP BY unit',
                              iso(ahora - timedelta(hours=24)), iso(ahora - timedelta(days=dias)))
        return {f['unit']: f for f in filas}

    def averias_ya_apuntadas(self):
        return {f['detail'] for f in self.consulta("SELECT DISTINCT detail FROM unit_events WHERE kind='averia_reportada'")}

    def trenes_con_salto(self, desde):
        return {f['train_id'] for f in self.consulta("SELECT DISTINCT train_id FROM unit_events WHERE kind='salto_retraso' AND ts >= ?", iso(desde))}

    def incidencias(self, desde):
        return self.consulta('''SELECT id, first_seen, last_seen, cause, severity, zone, lat, lon, active
                                FROM incidents WHERE last_seen >= ?''', iso(desde))

    def alertas(self, limite=500):
        filas = self.consulta('SELECT payload FROM alerts WHERE open=1 ORDER BY severity DESC, ts DESC LIMIT ?', limite)
        return [Alerta.model_validate_json(f['payload']) for f in filas]

    def recuento(self):
        tablas = ('snapshots', 'train_obs', 'unit_obs', 'unit_events', 'incidents', 'alerts')
        return {t: self.consulta(f'SELECT COUNT(*) AS n FROM {t}')[0]['n'] for t in tablas}
