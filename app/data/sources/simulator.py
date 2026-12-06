"""Simulador reproducible de la red (modo `demo` y tests).

Genera datos con **la misma forma** que las APIs reales, de modo que recorren exactamente
el mismo pipeline de limpieza, almacenamiento y análisis. Todo lo que produce va marcado
como simulado. Incluye efectos causales deliberados para poder validar la analítica:

* Algunas unidades de material rodante son "frágiles" (más saltos de retraso / averías).
* Las incidencias añaden retraso a los trenes que pasan cerca, decreciendo con la distancia.
* Los avisos meteorológicos aumentan la probabilidad de incidencias en su zona.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.data.geo import haversine_km

S = {
    "atocha": ("Madrid Pta. Atocha", 40.4065, -3.6895),
    "chamartin": ("Madrid Chamartín", 40.4720, -3.6820),
    "guadalajara": ("Guadalajara-Yebes", 40.5911, -3.1797),
    "calatayud": ("Calatayud", 41.3530, -1.6431),
    "zaragoza": ("Zaragoza Delicias", 41.6580, -0.9110),
    "lleida": ("Lleida Pirineus", 41.6205, 0.6330),
    "camptgn": ("Camp de Tarragona", 41.1130, 1.1840),
    "sants": ("Barcelona Sants", 41.3790, 2.1400),
    "ciudadreal": ("Ciudad Real", 38.9850, -3.9270),
    "puertollano": ("Puertollano", 38.6870, -4.1100),
    "cordoba": ("Córdoba", 37.8880, -4.7890),
    "sevilla": ("Sevilla Santa Justa", 37.3920, -5.9750),
    "antequera": ("Antequera Santa Ana", 37.0180, -4.5600),
    "malaga": ("Málaga María Zambrano", 36.7120, -4.4320),
    "cuenca": ("Cuenca Fernando Zóbel", 40.0570, -2.1250),
    "requena": ("Requena-Utiel", 39.4940, -1.1000),
    "valencia": ("València Joaquín Sorolla", 39.4600, -0.3800),
    "segovia": ("Segovia Guiomar", 40.9100, -4.0960),
    "valladolid": ("Valladolid Campo Grande", 41.6450, -4.7300),
    "leon": ("León", 42.5930, -5.5770),
    "oviedo": ("Oviedo", 43.3680, -5.8560),
    "burgos": ("Burgos Rosa Manzano", 42.3460, -3.6880),
    "vitoria": ("Vitoria-Gasteiz", 42.8410, -2.6720),
    "bilbao": ("Bilbao Abando", 43.2610, -2.9300),
    "tarragona": ("Tarragona", 41.1110, 1.2530),
    "castello": ("Castelló de la Plana", 39.9880, -0.0510),
    "zamora": ("Zamora", 41.5100, -5.7400),
    "ourense": ("Ourense", 42.3530, -7.8650),
    "santiago": ("Santiago de Compostela", 42.8700, -8.5450),
    "coruna": ("A Coruña", 43.3540, -8.4100),
    "pamplona": ("Pamplona/Iruña", 42.8240, -1.6620),
    "cadiz": ("Cádiz", 36.5280, -6.2880),
    "huelva": ("Huelva", 37.2650, -6.9450),
    "alcala": ("Alcalá de Henares", 40.4870, -3.3660),
    "fuenlabrada": ("Fuenlabrada", 40.2840, -3.7940),
    "villalba": ("Villalba de Guadarrama", 40.6370, -4.0080),
    "mataro": ("Mataró", 41.5380, 2.4440),
    "granollers": ("Granollers Centre", 41.5980, 2.2880),
    "gandia": ("Gandia", 38.9970, -0.1660),
    "utrera": ("Utrera", 37.1840, -5.7800),
    "muskiz": ("Muskiz", 43.3200, -3.1100),
    "alicante": ("Alacant Terminal", 38.3440, -0.4950),
    "murcia": ("Murcia del Carmen", 37.9750, -1.1290),
}

# (código, producto, grupo, paradas, velocidad media km/h, series posibles, nº servicios, línea, núcleo)
CORRIDORS: list[tuple[str, str, str, list[str], float, list[str], int, str | None, str | None]] = [
    ("MAD-BCN", "AVE", "ave", ["atocha", "guadalajara", "calatayud", "zaragoza", "lleida", "camptgn", "sants"], 230, ["103", "112", "102"], 9, None, None),
    ("MAD-BCN-L", "Avlo", "avlo", ["atocha", "zaragoza", "sants"], 235, ["106", "112"], 3, None, None),
    ("MAD-SEV", "AVE", "ave", ["atocha", "ciudadreal", "puertollano", "cordoba", "sevilla"], 215, ["100", "112", "103"], 7, None, None),
    ("MAD-MAL", "AVE", "ave", ["atocha", "ciudadreal", "cordoba", "antequera", "malaga"], 205, ["103", "112"], 5, None, None),
    ("MAD-VLC", "AVE", "ave", ["atocha", "cuenca", "requena", "valencia"], 210, ["112", "102"], 5, None, None),
    ("MAD-LEON", "Alvia", "alvia", ["chamartin", "segovia", "valladolid", "leon", "oviedo"], 150, ["130", "730", "120"], 5, None, None),
    ("MAD-BIO", "Alvia", "alvia", ["chamartin", "valladolid", "burgos", "vitoria", "bilbao"], 140, ["130", "120"], 4, None, None),
    ("MAD-GAL", "Alvia", "alvia", ["chamartin", "zamora", "ourense", "santiago", "coruna"], 165, ["730", "130"], 4, None, None),
    ("BCN-VLC", "Euromed", "euromed", ["sants", "tarragona", "castello", "valencia"], 135, ["130", "112"], 3, None, None),
    ("ZGZ-PAM", "Alvia", "alvia", ["zaragoza", "pamplona"], 110, ["120"], 2, None, None),
    ("SEV-CAD", "Media Distancia", "md", ["sevilla", "utrera", "cadiz"], 85, ["449", "599"], 4, None, None),
    ("SEV-HUE", "Media Distancia", "md", ["sevilla", "huelva"], 80, ["599", "449"], 3, None, None),
    ("VLC-ALC", "Regional Express", "md", ["valencia", "alicante", "murcia"], 85, ["449", "594"], 3, None, None),
    ("CORD-SEV", "Avant", "avant", ["cordoba", "sevilla"], 170, ["104", "114"], 3, None, None),
    ("C2-MAD", "Cercanías", "cercanias", ["chamartin", "atocha", "alcala", "guadalajara"], 55, ["465", "463"], 10, "C2", "madrid"),
    ("C5-MAD", "Cercanías", "cercanias", ["atocha", "fuenlabrada"], 45, ["465", "446"], 8, "C5", "madrid"),
    ("C8-MAD", "Cercanías", "cercanias", ["atocha", "chamartin", "villalba"], 50, ["463", "450"], 7, "C8", "madrid"),
    ("R1-BCN", "Rodalies", "cercanias", ["sants", "mataro"], 45, ["447", "450"], 7, "R1", "barcelona"),
    ("R2-BCN", "Rodalies", "cercanias", ["sants", "granollers"], 45, ["447", "463"], 6, "R2", "barcelona"),
    ("C1-VLC", "Cercanías", "cercanias", ["valencia", "gandia"], 50, ["447", "463"], 5, "C1", "valencia"),
    ("C1-SEV", "Cercanías", "cercanias", ["sevilla", "utrera"], 50, ["446", "463"], 4, "C1", "sevilla"),
    ("C1-BIO", "Cercanías", "cercanias", ["bilbao", "muskiz"], 40, ["446"], 4, "C1", "bilbao"),
]

INCIDENT_TEMPLATES = {
    "averia_infra": [
        "Avería en la instalación de señalización entre {a} y {b}. Los trenes circulan con retrasos.",
        "Incidencia en la catenaria entre {a} y {b}. Circulación por vía única con demoras.",
        "Avería de un desvío en las proximidades de {a}. Se prevén retrasos en los trenes del tramo.",
    ],
    "averia_tren": [
        "Avería del tren {tren} entre {a} y {b}. Se ha procedido a la evacuación y transbordo de viajeros.",
        "Incidencia técnica en el tren {tren} a la altura de {a}. Afecta a la circulación del tramo.",
    ],
    "atropello": ["Arrollamiento de una persona entre {a} y {b}. Circulación interrumpida en ambas vías."],
    "robo_cable": ["Robo de cable entre {a} y {b}. Los trenes circulan con retrasos mientras se repara."],
    "meteo": [
        "Temporal de viento y lluvia en el entorno de {a}. Limitaciones temporales de velocidad.",
        "Nevada intensa entre {a} y {b}. Circulación con precaución y demoras.",
    ],
    "obras": ["Por obras de mejora en la infraestructura entre {a} y {b}, se modifica el servicio."],
    "operativa": ["A causa de una incidencia operativa, los trenes con destino {b} circulan con demoras."],
}
CAUSE_WEIGHTS = {"averia_infra": 0.27, "averia_tren": 0.20, "operativa": 0.18, "obras": 0.12, "robo_cable": 0.08, "meteo": 0.09, "atropello": 0.06}
CAUSE_SEVERITY = {"averia_infra": 2, "averia_tren": 2, "atropello": 3, "robo_cable": 2, "meteo": 2, "obras": 1, "operativa": 1}
CAUSE_DURATION = {"averia_infra": 120, "averia_tren": 60, "atropello": 100, "robo_cable": 200, "meteo": 240, "obras": 600, "operativa": 45}
CAUSE_DELAY = {"averia_infra": 20, "averia_tren": 15, "atropello": 45, "robo_cable": 30, "meteo": 18, "obras": 6, "operativa": 12}


@dataclass
class SimTrain:
    code: str
    corridor: int
    reverse: bool
    phase_km: float
    units: list[str]
    delay: float = 0.0
    trend: float = 0.0
    lat: float = 0.0
    lon: float = 0.0
    seg_idx: int = 0


@dataclass
class SimIncident:
    id: str
    cause: str
    corridor: int
    lat: float
    lon: float
    a: str
    b: str
    start: datetime
    duration_min: float
    train: str | None = None
    severity: int = 1


@dataclass
class SimState:
    trains: list[SimTrain] = field(default_factory=list)
    incidents: list[SimIncident] = field(default_factory=list)
    weather: list[dict] = field(default_factory=list)
    jumps: list[dict] = field(default_factory=list)


class NetworkSimulator:
    def __init__(self, seed: int = 2026, start: datetime | None = None) -> None:
        self.rng = random.Random(seed)
        self.now = start or datetime.now(UTC)
        self.state = SimState()
        self.fragility: dict[str, float] = {}
        self.health: dict[str, float] = {}
        self._inc_seq = 0
        self._build()

    # ------------------------------------------------------------------ construcción
    def _build(self) -> None:
        unit_counter: dict[str, int] = {}
        for ci, (cid, _prod, group, stops, _speed, series, n, _line, _nuc) in enumerate(CORRIDORS):
            length = self._length(stops)
            for k in range(n):
                s = self.rng.choice(series)
                pool = 8 if group == "cercanias" else 6
                unit_counter[s] = unit_counter.get(s, 0)
                num = self.rng.randint(1, max(pool * 3, 12))
                unit = f"{s}{num:03d}"
                units = [unit]
                if group in {"ave", "alvia"} and self.rng.random() < 0.12:
                    units.append(f"{s}{self.rng.randint(1, 30):03d}")
                for u in units:
                    if u not in self.fragility:
                        # la mayoría ~1; unas pocas unidades "problemáticas"
                        self.fragility[u] = self.rng.choice([0.6, 0.8, 1.0, 1.0, 1.2]) if self.rng.random() > 0.1 else self.rng.uniform(3.0, 5.5)
                prefix = {"ave": "03", "avlo": "06", "alvia": "04", "euromed": "01", "md": "18", "avant": "08", "cercanias": "2"}[group]
                code = f"{prefix}{ci:02d}{k:02d}" if group != "cercanias" else f"{prefix}{ci:02d}{k:02d}"
                self.state.trains.append(
                    SimTrain(code=code, corridor=ci, reverse=bool(k % 2), phase_km=self.rng.uniform(0, length), units=units,
                             delay=max(0.0, self.rng.gauss(3, 4)))
                )
        self._place_all()

    @staticmethod
    def _length(stops: list[str]) -> float:
        return sum(haversine_km(S[a][1], S[a][2], S[b][1], S[b][2]) for a, b in zip(stops, stops[1:], strict=False))

    def _position(self, stops: list[str], km: float) -> tuple[float, float, int]:
        acc = 0.0
        for i, (a, b) in enumerate(zip(stops, stops[1:], strict=False)):
            seg = haversine_km(S[a][1], S[a][2], S[b][1], S[b][2])
            if acc + seg >= km:
                f = (km - acc) / seg if seg else 0
                return S[a][1] + f * (S[b][1] - S[a][1]), S[a][2] + f * (S[b][2] - S[a][2]), i
            acc += seg
        last = stops[-1]
        return S[last][1], S[last][2], len(stops) - 2

    def _place_all(self) -> None:
        for t in self.state.trains:
            stops = CORRIDORS[t.corridor][3]
            if t.reverse:
                stops = list(reversed(stops))
            t.lat, t.lon, t.seg_idx = self._position(stops, t.phase_km)

    # ------------------------------------------------------------------ dinámica
    def advance(self, minutes: float) -> None:
        self.now += timedelta(minutes=minutes)
        rng = self.rng
        # 1. caducan incidencias
        self.state.incidents = [i for i in self.state.incidents if self.now < i.start + timedelta(minutes=i.duration_min)]
        # 2. meteo (cambia lentamente)
        if rng.random() < 0.04 * minutes / 5 or not self.state.weather:
            zone_stop = rng.choice(["leon", "burgos", "ourense", "valencia", "malaga", "zaragoza", "bilbao", "cuenca"])
            self.state.weather = [w for w in self.state.weather if rng.random() > 0.3][:3]
            self.state.weather.append({"stop": zone_stop, "level": rng.choice([1, 1, 2, 2, 3]), "type": rng.choice(["lluvia", "viento", "nieve", "tormentas"])})
        # 3. nuevas incidencias (más probables con meteo adversa)
        p_new = 0.10 * minutes / 5
        if rng.random() < p_new and len(self.state.incidents) < 9:
            self._spawn_incident()
        # 4. trenes
        self.state.jumps = []
        for t in self.state.trains:
            cid, _prod, group, stops, speed, *_ = CORRIDORS[t.corridor]
            length = self._length(stops)
            effective_speed = speed * (0.55 if t.trend > 0.3 else 1.0)
            t.phase_km += effective_speed * minutes / 60
            if t.phase_km >= length:  # fin de recorrido: nuevo viaje en sentido contrario
                t.phase_km = 0.0
                t.reverse = not t.reverse
                t.delay = max(0.0, rng.gauss(2, 3))
                t.trend = 0.0
            seq = list(reversed(stops)) if t.reverse else stops
            t.lat, t.lon, t.seg_idx = self._position(seq, t.phase_km)
            # recuperación natural + ruido
            t.delay = max(0.0, t.delay - 0.2 * minutes + rng.gauss(0, 0.6))
            # degradación oculta de las unidades: las frágiles se degradan antes; una unidad degradada
            # pierde tiempo poco a poco (precursor observable) y tiene más probabilidad de averiarse
            frag = max(self.fragility.get(u, 1.0) for u in t.units)
            for u in t.units:
                self.health[u] = max(0.0, self.health.get(u, 1.0) - rng.uniform(0, 0.012 * self.fragility.get(u, 1.0)) * minutes / 5)
            health = min(self.health.get(u, 1.0) for u in t.units)
            if health < 0.45:
                t.delay += rng.uniform(0.2, 0.9) * minutes / 5
            p_jump = 0.0025 * frag * (1 + 5 * (health < 0.3)) * minutes / 5
            if rng.random() < p_jump:
                gain = rng.uniform(8, 28)
                t.delay += gain
                self.state.jumps.append({"train": t.code, "gain": gain, "lat": t.lat, "lon": t.lon})
                for u in t.units:
                    self.health[u] = 1.0  # intervención de mantenimiento tras la avería
                if frag > 2.5 and rng.random() < 0.35 and len(self.state.incidents) < 10:
                    self._spawn_incident(cause="averia_tren", train=t)
            # impacto de incidencias cercanas
            gained = 0.0
            for inc in self.state.incidents:
                d = haversine_km(t.lat, t.lon, inc.lat, inc.lon)
                radius = 25 + 15 * inc.severity
                if d < radius:
                    # efecto mayor al principio de la incidencia y en los trenes más cercanos
                    age = (self.now - inc.start).total_seconds() / 60
                    fresh = 1.0 if age < inc.duration_min * 0.6 else 0.4
                    gained += CAUSE_DELAY[inc.cause] / 6 * math.exp(-d / (radius / 2)) * fresh * minutes / 5
            t.delay += gained
            t.trend = 0.7 * t.trend + 0.3 * (gained / max(minutes, 1))
            t.delay = min(t.delay, 300)

    def _spawn_incident(self, cause: str | None = None, train: SimTrain | None = None) -> None:
        rng = self.rng
        weather_stops = {w["stop"] for w in self.state.weather if w["level"] >= 2}
        if cause is None:
            causes, weights = zip(*CAUSE_WEIGHTS.items(), strict=False)
            cause = rng.choices(causes, weights=weights)[0]
            if weather_stops and rng.random() < 0.35:
                cause = "meteo"
        if train is not None:
            ci = train.corridor
            stops = CORRIDORS[ci][3]
            seq = list(reversed(stops)) if train.reverse else stops
            a, b = seq[train.seg_idx], seq[min(train.seg_idx + 1, len(seq) - 1)]
            lat, lon = train.lat, train.lon
        else:
            if cause == "meteo" and weather_stops:
                stop = rng.choice(sorted(weather_stops))
                options = [i for i, c in enumerate(CORRIDORS) if stop in c[3]] or [0]
                ci = rng.choice(options)
            else:
                ci = rng.randrange(len(CORRIDORS))
            stops = CORRIDORS[ci][3]
            j = rng.randrange(len(stops) - 1)
            a, b = stops[j], stops[j + 1]
            f = rng.uniform(0.2, 0.8)
            lat = S[a][1] + f * (S[b][1] - S[a][1])
            lon = S[a][2] + f * (S[b][2] - S[a][2])
        self._inc_seq += 1
        sev = CAUSE_SEVERITY[cause] + (1 if rng.random() < 0.15 and cause != "atropello" else 0)
        self.state.incidents.append(
            SimIncident(
                id=f"SIM-{self._inc_seq:04d}", cause=cause, corridor=ci, lat=lat, lon=lon, a=a, b=b,
                start=self.now, duration_min=CAUSE_DURATION[cause] * rng.uniform(0.5, 1.4),
                train=train.code if train else None, severity=min(3, sev),
            )
        )

    # ------------------------------------------------------------------ salida con forma de API
    def raw(self) -> dict[str, Any]:
        fleet, ld = [], []
        ts = self.now.isoformat().replace("+00:00", "Z")
        for t in self.state.trains:
            _cid, prod, group, stops, _speed, _series, _n, line, _nuc = CORRIDORS[t.corridor]
            seq = list(reversed(stops)) if t.reverse else stops
            nxt = seq[min(t.seg_idx + 1, len(seq) - 1)]
            arrival = (self.now + timedelta(minutes=12 + t.delay)).isoformat()
            delay = int(round(t.delay))
            fleet.append({
                "trainCode": t.code, "type": "commuter" if group == "cercanias" else "long_distance",
                "latitude": round(t.lat, 6), "longitude": round(t.lon, 6), "timestamp": ts,
                "originName": S[seq[0]][0], "destinationName": S[seq[-1]][0],
                "nextStationName": S[nxt][0], "nextStationArrival": arrival,
                "productName": prod, "delayMinutes": delay, "rollingStock": t.units, "line": line,
            })
            if group != "cercanias":
                ld.append({
                    "id": t.code, "product": prod, "group": group, "company": "Renfe",
                    "delay": delay, "projectedDelay": int(round(t.delay + max(0, t.trend) * 30)), "delaySource": "renfe",
                    "lat": t.lat, "lon": t.lon, "origin": {"name": S[seq[0]][0]}, "dest": {"name": S[seq[-1]][0]},
                    "next": {"name": S[nxt][0], "arrival": arrival[11:16]},
                })
        incidents = []
        for inc in self.state.incidents:
            tmpl = self.rng.choice(INCIDENT_TEMPLATES[inc.cause])
            text = tmpl.format(a=S[inc.a][0], b=S[inc.b][0], tren=inc.train or "")
            _cid, _prod, group, _stops, *_rest, line, nuc = CORRIDORS[inc.corridor]
            affected = [t.code for t in self.state.trains if haversine_km(t.lat, t.lon, inc.lat, inc.lon) < 20 + 10 * inc.severity]
            incidents.append({
                "id": inc.id, "source": "Simulador (datos sintéticos)",
                "title": f"[SIMULADO] {S[inc.a][0]} - {S[inc.b][0]}", "text": text,
                "level": "afecta" if inc.severity >= 2 else "aviso", "start": inc.start.timestamp(),
                "regions": [], "line": line,
                "svc": {
                    "kind": "delay", "severity": inc.severity, "lines": [line] if line else [], "nucleo": nuc,
                    "segments": [{"role": "affected", "from": {"name": S[inc.a][0], "lat": inc.lat, "lon": inc.lon},
                                  "to": {"name": S[inc.b][0], "lat": inc.lat, "lon": inc.lon}}],
                    "stations": [], "trains": [{"matched": c} for c in affected],
                    "typical": {"medianMin": CAUSE_DURATION[inc.cause]}, "expired": False,
                },
            })
        warnings = [
            {"id": f"SIM-MET-{w['stop']}-{w['type']}", "levelN": w["level"], "type": w["type"], "area": S[w["stop"]][0],
             "region": None, "description": f"[SIMULADO] Aviso de {w['type']} nivel {w['level']}"}
            for w in self.state.weather
        ]
        alerts = [
            {"id": f"jump:{j['train']}", "kind": "jump", "level": 1 if j["gain"] < 15 else 2, "trains": [j["train"]],
             "gained": round(j["gain"]), "minutes": 5, "lat": j["lat"], "lon": j["lon"],
             "title": f"[SIMULADO] Tren {j['train']} ha ganado {round(j['gain'])} min de retraso"}
            for j in self.state.jumps
        ]
        attribution = "Datos SIMULADOS por el propio sistema (modo demo). No reflejan la red real."
        return {
            "radar_fleet": {"trains": fleet},
            "trenalia_trains": {"trains": ld, "attribution": attribution},
            "trenalia_incidents": {"incidents": incidents, "attribution": attribution},
            "trenalia_alerts": {"alerts": alerts},
            "trenalia_risks": {"warnings": warnings},
            "errors": {},
        }
