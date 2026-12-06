"""Limpieza, normalización y fusión de los datos crudos de las fuentes.

Pasos:
1. Validación de coordenadas (dentro de España) y de retrasos (rango plausible).
2. Normalización del producto a un grupo común (ave, md, cercanias...).
3. Fusión por número de tren: posición/unidades de RadarDeTrenes + retraso proyectado de Trenalia.
4. Clasificación de la causa de cada incidencia por reglas sobre el texto (con evidencias).
5. Asignación de zona operativa y de coordenadas a cada incidencia.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from typing import Any

from app.data.geo import ZONE_NODES, assign_zone, in_spain, zone_from_text
from app.models import AffectedSegment, Incident, NetworkAlert, NetworkSnapshot, TrainState, WeatherRisk

MIN_DELAY, MAX_DELAY = -15, 720

PRODUCT_GROUPS = {
    "alta velocidad": "ave",
    "ave": "ave",
    "avlo": "avlo",
    "avant": "avant",
    "alvia": "alvia",
    "euromed": "euromed",
    "intercity": "intercity",
    "media distancia": "md",
    "regional express": "md",
    "regional exprés": "md",
    "regional": "md",
    "cercanias": "cercanias",
    "cercanías": "cercanias",
    "rodalies": "cercanias",
    "ouigo": "ouigo",
    "iryo": "iryo",
}

# Reglas de causa: (causa, patrón). Orden = prioridad. Se guardan las palabras que casan como evidencia.
CAUSE_RULES: list[tuple[str, str]] = [
    ("atropello", r"\b(arrollamiento|atropello|persona en la via|arrollad[oa])\b"),
    ("robo_cable", r"\b(robo de cable|sustraccion de cable|robo)\b"),
    ("meteo", r"\b(temporal|nieve|nevada|hielo|lluvia|inundaci\w+|viento|dana|tormenta|niebla|meteorolog\w+)\b"),
    ("averia_tren", r"\b(averia (del|de un|de|en el|en un) tren|tren averiado|material rodante|averia de material|incidencia (tecnica )?en el tren|fallo del tren)\b"),
    ("averia_infra", r"\b(catenaria|senalizacion|desvio|averia (en la|de la) (via|infraestructura|instalacion)|incidencia en la (via|infraestructura)|problema tecnico en la infraestructura|enclavamiento|circuito de via|averia)\b"),
    ("obras", r"\b(obras?|trabajos de (mejora|mantenimiento)|renovacion de via|mejora en la infraestructura)\b"),
    ("operativa", r"\b(incidencia operativa|regulacion|falta de personal|causas operativas|demoras?|retrasos?)\b"),
    ("accesibilidad", r"\b(ascensor|escalera mecanica|escaleras mecanicas|rampa|accesibilidad|fuera de servicio)\b"),
    ("informativa", r"\b(horario|nuevo servicio|cambio de anden|venta de billetes|informacion)\b"),
]

LEVEL_SEVERITY = {"info": 1, "aviso": 1, "afecta": 2, "grave": 3, "warning": 2, "critical": 3}
SEVERE_WORDS = re.compile(r"\b(interrumpid\w+|suspendid\w+|cortad\w+|sin servicio|no prestar\w+ servicio|via unica)\b")


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def norm_text(text: str | None) -> str:
    return strip_accents((text or "").lower()).replace("\u0092", "'")


def product_group(name: str | None, fallback: str | None = None) -> str:
    if fallback and fallback.lower() in set(PRODUCT_GROUPS.values()):
        return fallback.lower()
    key = (name or "").strip().lower()
    if key in PRODUCT_GROUPS:
        return PRODUCT_GROUPS[key]
    nk = norm_text(name)
    for k, g in PRODUCT_GROUPS.items():
        if norm_text(k) in nk:
            return g
    return "otros"


def clamp_delay(value: Any) -> int | None:
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return max(MIN_DELAY, min(MAX_DELAY, v))


def classify_cause(text: str) -> tuple[str, list[str]]:
    t = norm_text(text)
    for cause, pattern in CAUSE_RULES:
        hits = re.findall(pattern, t)
        if hits:
            words = sorted({h if isinstance(h, str) else " ".join(x for x in h if x) for h in hits})
            return cause, words[:5]
    return "otros", []


def incident_severity(level: str | None, svc_sev: Any, text: str, kind: str | None) -> int:
    sev = LEVEL_SEVERITY.get((level or "").lower(), 1)
    try:
        if svc_sev is not None:
            sev = max(sev, int(svc_sev))
    except (TypeError, ValueError):
        pass
    if kind == "train":
        sev = max(sev, 2)
    if SEVERE_WORDS.search(norm_text(text)):
        sev = max(sev, 3 if kind != "access" else sev)
    return max(1, min(3, sev))


# ----------------------------------------------------------------------------- trenes

def clean_trains(radar_fleet: dict | None, trenalia_trains: dict | None, now: datetime) -> list[TrainState]:
    merged: dict[str, TrainState] = {}

    for t in (radar_fleet or {}).get("trains", []) or []:
        lat, lon = t.get("latitude"), t.get("longitude")
        code = str(t.get("trainCode") or "").strip()
        if not code or not in_spain(lat, lon):
            continue
        delay = clamp_delay(t.get("delayMinutes"))
        units = [str(u) for u in (t.get("rollingStock") or []) if u]
        group = "cercanias" if t.get("type") == "commuter" else product_group(t.get("productName"))
        merged[code] = TrainState(
            train_id=code,
            product=t.get("productName") or "Desconocido",
            group=group,
            origin=t.get("originName"),
            destination=t.get("destinationName"),
            lat=float(lat),
            lon=float(lon),
            delay_min=delay or 0,
            next_station=t.get("nextStationName"),
            next_arrival=_hhmm(t.get("nextStationArrival")),
            line=t.get("line"),
            units=units,
            zone=assign_zone(lat, lon),
            ts=_parse_dt(t.get("timestamp")) or now,
            sources=["radardetrenes"],
        )

    for t in (trenalia_trains or {}).get("trains", []) or []:
        code = str(t.get("id") or "").strip()
        lat, lon = t.get("lat"), t.get("lon")
        if not code:
            continue
        delay = clamp_delay(t.get("delay"))
        proj = clamp_delay(t.get("projectedDelay"))
        if code in merged:
            cur = merged[code]
            cur.projected_delay_min = proj
            if delay is not None and t.get("delaySource") == "renfe":
                cur.delay_min = delay
            cur.operator = t.get("company") or cur.operator
            cur.group = product_group(t.get("product"), t.get("group")) if cur.group == "otros" else cur.group
            cur.sources.append("trenalia")
            continue
        if not in_spain(lat, lon):
            continue
        nxt = t.get("next") or {}
        merged[code] = TrainState(
            train_id=code,
            product=t.get("product") or "Desconocido",
            group=product_group(t.get("product"), t.get("group")),
            operator=t.get("company") or "Renfe",
            origin=(t.get("origin") or {}).get("name"),
            destination=(t.get("dest") or {}).get("name"),
            lat=float(lat),
            lon=float(lon),
            delay_min=delay or 0,
            projected_delay_min=proj,
            next_station=nxt.get("name"),
            next_arrival=nxt.get("arrival"),
            zone=assign_zone(lat, lon),
            ts=now,
            sources=["trenalia"],
        )
    return list(merged.values())


# ----------------------------------------------------------------------------- incidencias

def clean_incidents(raw: dict | None, now: datetime) -> list[Incident]:
    out: dict[str, Incident] = {}
    for i in (raw or {}).get("incidents", []) or []:
        text = (i.get("text") or i.get("title") or "").strip()
        title = (i.get("title") or text[:80]).strip()
        if not text:
            continue
        svc = i.get("svc") or {}
        if svc.get("expired"):
            continue
        cause, evidence = classify_cause(f"{title}. {text}")
        if svc.get("kind") == "access":
            cause, evidence = "accesibilidad", evidence or ["acceso"]
        segments = []
        for s in svc.get("segments") or []:
            for end in ("from", "to"):
                p = s.get(end) or {}
                if in_spain(p.get("lat"), p.get("lon")):
                    segments.append(AffectedSegment(from_name=p.get("name"), lat=p["lat"], lon=p["lon"]))
        lat = lon = None
        pts = [(s.lat, s.lon) for s in segments]
        pts += [(st.get("lat"), st.get("lon")) for st in svc.get("stations") or [] if in_spain(st.get("lat"), st.get("lon"))]
        if pts:
            lat = sum(p[0] for p in pts) / len(pts)
            lon = sum(p[1] for p in pts) / len(pts)
        zone = assign_zone(lat, lon) if lat is not None else None
        zone = zone if zone and zone != "Otras" else zone_from_text(svc.get("nucleo"), i.get("regions"))
        if lat is None and zone:
            lat, lon = _zone_center(zone)
        lines = list(dict.fromkeys((svc.get("lines") or []) + ([i["line"]] if i.get("line") else [])))
        typical = (svc.get("typical") or {}).get("medianMin")
        inc = Incident(
            id=str(i.get("id")),
            source=i.get("source") or "desconocida",
            title=title,
            text=text,
            level=i.get("level") or "info",
            severity=incident_severity(i.get("level"), svc.get("severity"), text, svc.get("kind")),
            kind=svc.get("kind"),
            cause=cause,
            cause_evidence=evidence,
            lines=lines,
            nucleo=svc.get("nucleo"),
            zone=zone or "Otras",
            lat=lat,
            lon=lon,
            segments=segments,
            affected_trains=[str(t.get("matched")) for t in svc.get("trains") or [] if t.get("matched")],
            typical_duration_min=float(typical) if typical else None,
            start=_parse_epoch(i.get("start")) or _parse_dt(i.get("pubDate")),
            first_seen=_parse_dt(i.get("firstSeen")) or now,
            active=True,
        )
        out[inc.id] = inc
    return list(out.values())


def clean_weather(raw: dict | None) -> list[WeatherRisk]:
    best: dict[tuple[str, str], WeatherRisk] = {}
    for w in (raw or {}).get("warnings", []) or []:
        area = w.get("area") or "?"
        kind = w.get("type") or "meteo"
        level = int(w.get("levelN") or 1)
        zone = zone_from_text(None, [w.get("region")] if w.get("region") else None) or _zone_by_name(area) or "Otras"
        key = (area, kind)
        if key not in best or best[key].level < level:
            best[key] = WeatherRisk(
                id=str(w.get("id") or f"{area}-{kind}"), level=level, kind=kind, area=area, zone=zone,
                description=(w.get("description") or "")[:300], onset=w.get("onset"), expires=w.get("expires"),
            )
    return list(best.values())


def clean_external_alerts(raw: dict | None, now: datetime) -> list[NetworkAlert]:
    out = []
    for a in (raw or {}).get("alerts", []) or []:
        lat, lon = a.get("lat"), a.get("lon")
        out.append(
            NetworkAlert(
                id=f"trenalia:{a.get('id')}",
                ts=now,
                kind="salto_retraso" if a.get("kind") == "jump" else str(a.get("kind") or "aviso"),
                severity=min(3, int(a.get("level") or 1) + 1),
                title=a.get("title") or "Alerta de red",
                trains=[str(t) for t in a.get("trains") or []],
                lat=lat, lon=lon,
                zone=assign_zone(lat, lon),
                source="trenalia",
                detail=f"+{a.get('gained', '?')} min en {a.get('minutes', '?')} min (inferencia de Trenalia)",
            )
        )
    return out


def build_snapshot(raw: dict[str, Any], now: datetime | None = None, mode: str = "live") -> NetworkSnapshot:
    now = now or datetime.now(UTC)
    attribution = ""
    for key in ("trenalia_trains", "trenalia_incidents"):
        if raw.get(key) and raw[key].get("attribution"):
            attribution = raw[key]["attribution"]
            break
    status = {}
    for key in ("trenalia_trains", "trenalia_incidents", "trenalia_alerts", "trenalia_risks", "radar_fleet"):
        status[key] = {"ok": raw.get(key) is not None, "error": raw.get("errors", {}).get(key)}
    return NetworkSnapshot(
        ts=now,
        mode=mode,
        trains=clean_trains(raw.get("radar_fleet"), raw.get("trenalia_trains"), now),
        incidents=clean_incidents(raw.get("trenalia_incidents"), now),
        weather=clean_weather(raw.get("trenalia_risks")),
        external_alerts=clean_external_alerts(raw.get("trenalia_alerts"), now),
        source_status=status,
        attribution=attribution or "Datos: Renfe y ADIF vía Trenalia (trenalia.org) y RadarDeTrenes (radardetrenes.com).",
    )


# ----------------------------------------------------------------------------- helpers

def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        v = value.replace("Z", "+00:00")
        # recorta nanosegundos a microsegundos
        v = re.sub(r"(\.\d{6})\d+", r"\1", v)
        dt = datetime.fromisoformat(v)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _parse_epoch(value: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(value), tz=UTC) if value else None
    except (TypeError, ValueError, OSError):
        return None


def _hhmm(value: Any) -> str | None:
    dt = _parse_dt(value)
    return dt.strftime("%H:%M") if dt else None


def _zone_center(zone: str) -> tuple[float | None, float | None]:
    for name, lat, lon in ZONE_NODES:
        if name == zone:
            return lat, lon
    return None, None


def _zone_by_name(area: str) -> str | None:
    na = norm_text(area)
    for name, _, _ in ZONE_NODES:
        if norm_text(name) in na:
            return name
    return None
