"""Agente determinista (sin LLM). Se usa cuando no hay clave de API, en tests y como
respaldo si la API de Claude falla. Enruta la intención por reglas, llama a las MISMAS
herramientas que el agente LLM y redacta la respuesta con plantillas, citando fuentes."""

from __future__ import annotations

import json
import re

from app.agents.llm_agent import AgentAnswer
from app.agents.tools import ToolBox
from app.analytics.impact import CAUSE_LABELS
from app.data.cleaning import norm_text

ZONES = ["madrid", "barcelona", "valencia", "sevilla", "malaga", "bilbao", "zaragoza", "valladolid", "galicia",
         "asturias", "murcia", "alicante", "cordoba", "extremadura", "cantabria", "leon", "tarragona", "girona",
         "cadiz", "huelva", "burgos", "salamanca"]
GROUPS = {"ave": "ave", "avlo": "avlo", "avant": "avant", "alvia": "alvia", "euromed": "euromed",
          "cercanias": "cercanias", "rodalies": "cercanias", "media distancia": "md", "regional": "md",
          "intercity": "intercity", "ouigo": "ouigo", "iryo": "iryo"}


def _zone(q: str) -> str | None:
    return next((z for z in ZONES if z in q), None)


def _group(q: str) -> str | None:
    return next((g for k, g in GROUPS.items() if re.search(rf"\b{k}\b", q)), None)


class OfflineAgent:
    def ask(self, question: str, toolbox: ToolBox, history: list[dict] | None = None) -> AgentAnswer:
        q = norm_text(question)
        used: list[dict] = []

        def call(name: str, **args) -> dict:
            out, ok = toolbox.run(name, args)
            used.append({"name": name, "input": args, "ok": ok})
            try:
                return json.loads(out.replace('..."[truncado]"', '"'))
            except json.JSONDecodeError:
                return {}

        zone, group = _zone(q), _group(q)
        unit = re.search(r"\b(\d{6})\b", q)
        train = re.search(r"\b(\d{4,5})\b", q)

        if re.search(r"\b(protocolo|procedimiento|como actuar|que hacer|que se hace|debo|deberia|actuacion|norma|derechos?|indemniza|compensa|reclama|reembols)", q):
            text = self._procedures(call("buscar_procedimientos", consulta=question))
        elif re.search(r"\b(hola|buenas|ayuda|que puedes)", q) and len(q) < 40:
            text = ("Soy el asistente del centro de control (modo sin LLM). Prueba: «¿cómo está la red?», "
                    "«trenes con más de 15 min en Madrid», «analiza la incidencia más grave», «¿qué unidades tienen "
                    "más riesgo de avería?», «protocolo ante arrollamiento» o «seguimiento de la unidad 103012».")
        elif unit and re.search(r"\b(unidad|material|coche|serie|seguimiento)", q):
            text = self._unit(call("seguimiento_unidad", unidad=unit.group(1)))
        elif re.search(r"\b(averia|averias|fallo|material|unidad|unidades|serie|coches?)\b", q):
            if re.search(r"\b(predic|riesgo|probab|proxim|va a|futur)", q):
                text = self._failures(call("predecir_averias", limite=8))
            else:
                text = self._material(call("ranking_material", limite=8))
        elif re.search(r"\b(zona|zonas|region|regiones)\b", q) and not re.search(r"\bpredic", q):
            text = self._zones(call("ranking_zonas", limite=8))
        elif re.search(r"(mas de|superior a|>=?)\s*\d+\s*min", q):
            m = re.search(r"(\d+)\s*min", q)
            text = self._delayed(call("listar_trenes_retrasados", min_retraso=int(m.group(1)), grupo=group,
                                      zona=zone, limite=12))
        elif re.search(r"\bincidencia", q) and re.search(r"\b(por que|causa|impacto|afect|analiza|estima|grave)", q):
            m = re.search(r"\b([a-z]+[-_]\w+|aviso_\d+)\b", q)
            text = self._incident(call("analizar_incidencia", incidencia_id=m.group(1).upper() if m else None))
        elif re.search(r"\bincidencia", q):
            text = self._incidents(call("listar_incidencias", zona=zone, solo_operativas=True, limite=10))
        elif re.search(r"\b(predic|prevision|riesgo|proxim|va a)", q):
            text = self._predictions(call("predecir_retrasos", limite=8, zona=zone))
        elif re.search(r"\b(zona|zonas|donde|region)", q):
            text = self._zones(call("ranking_zonas", limite=8))
        elif re.search(r"\balerta", q):
            text = self._alerts(call("alertas_activas", limite=10, zona=zone))
        elif train and re.search(r"\btren\b", q):
            text = self._train(call("detalle_tren", tren=train.group(1)))
        elif re.search(r"\b(retras|demora)", q):
            m = re.search(r"(\d+)\s*min", q)
            text = self._delayed(call("listar_trenes_retrasados", min_retraso=int(m.group(1)) if m else 10,
                                      grupo=group, zona=zone, limite=12))
        else:
            text = self._status(call("estado_red"))
        return AgentAnswer(answer=text, engine="offline", tools_used=used, sources=sorted(toolbox.retrieved_ids))

    # ------------------------------------------------------------------ plantillas
    @staticmethod
    def _status(d: dict) -> str:
        r = d.get("resumen", {})
        if not r.get("ready"):
            return "Todavía no hay datos de la red; el primer ciclo de ingesta está en curso."
        zones = ", ".join(f"{z['zone']} ({z['incidence_index']})" for z in d.get("zonas_mas_afectadas", [])[:3])
        prods = "; ".join(f"{p['label']}: {p['on_time_pct']}% puntual" for p in d.get("puntualidad_por_producto", [])[:4])
        demo = " **(datos simulados, modo demo)**" if r.get("mode") == "demo" else ""
        return (f"**Estado de la red a las {r['ts'][11:16]} UTC**{demo}: {r['trains']} trenes en circulación, "
                f"{r['delayed_5']} con ≥5 min y {r['delayed_15']} con ≥15 min (mediana {r['median_delay']} min, "
                f"puntualidad {r['on_time_pct']}%).\n\n"
                f"- Incidencias operativas activas: {r['incidents_active']} ({r['incidents_severe']} graves)\n"
                f"- Alertas abiertas del centinela: {r['alerts_open']}\n"
                f"- Retrasos propagados / puntuales: {r['delays_propagated']} / {r['delays_isolated']}\n"
                f"- Zonas con mayor incidencia: {zones or 'n/d'}\n- {prods}")

    @staticmethod
    def _delayed(d: dict) -> str:
        ts = d.get("trenes", [])
        if not ts:
            return "No hay trenes que cumplan ese criterio de retraso ahora mismo."
        rows = "\n".join(f"- **{t['producto']} {t['tren']}** {t['origen']} → {t['destino']}: {t['retraso_min']} min "
                         f"({t.get('tipo_retraso') or 'n/d'}), zona {t['zona']}" for t in ts)
        return f"**{d['total']} trenes** cumplen el criterio (datos de las {d['datos_a'][11:16]} UTC):\n\n{rows}"

    @staticmethod
    def _train(d: dict) -> str:
        if "error" in d:
            return d["error"]
        pred = d.get("prediction") or {}
        p = f" Probabilidad de superar 15 min en 30 min: {round(100 * pred['probability_severe_30min'])}%." if pred else ""
        near = "; ".join(f"{i['title'][:60]} ({i['cause']})" for i in d.get("nearby_incidents", [])) or "ninguna"
        return (f"**{d['product']} {d['train_id']}** {d.get('origin')} → {d.get('destination')}: {d['delay_min']} min de "
                f"retraso ({d.get('delay_type') or 'sin retraso relevante'}), zona {d['zone']}, próxima parada "
                f"{d.get('next_station') or 'n/d'}. Unidades: {', '.join(d.get('units') or []) or 'no publicadas'}.{p}\n\n"
                f"Incidencias cercanas: {near}.")

    @staticmethod
    def _incidents(d: dict) -> str:
        incs = d.get("incidencias", [])
        if not incs:
            return "No hay incidencias operativas activas con ese filtro."
        rows = "\n".join(f"- [sev {i['severidad']}] **{i['titulo'][:80]}** — {CAUSE_LABELS.get(i['causa'], i['causa'])}, "
                         f"zona {i['zona']} (id `{i['id']}`)" for i in incs)
        return f"**{d['total']} incidencias operativas activas:**\n\n{rows}\n\nPide «analiza la incidencia <id>» para ver causa e impacto."

    @staticmethod
    def _incident(d: dict) -> str:
        if "error" in d or "mensaje" in d:
            return d.get("error") or d.get("mensaje")
        inc, ex, im = d["incident"], d["explanation"], d["impact"]
        s = im["summary"]
        ev = "\n".join(f"  - {e}" for e in ex["evidence"]) or "  - Sin evidencias adicionales."
        top = "\n".join(f"  - {a['product']} {a['train_id']}: +{a['estimated_extra_delay_min']} min "
                        f"(prob. {round(100 * a['probability'])}%, a {a['distance_km']} km)" for a in im.get("affected", [])[:6])
        procs = "\n".join(f"  - {p['doc_title']} › {p['section']} [fuente: {p['id']}]" for p in d.get("procedures", []))
        return (f"**{inc['title']}** (zona {inc['zone']}, severidad {inc['severity']})\n\n"
                f"**Causa probable:** {ex['probable_cause_label']} — confianza {ex['confidence']}.\n{ev}\n\n"
                f"**Impacto estimado:** {s.get('trains_at_risk', 0)} trenes en riesgo, ~{s.get('delay_minutes_total', 0)} min "
                f"de retraso acumulado; resolución prevista en {im.get('expected_remaining_min', '?')} min.\n{top or '  - Sin trenes en el radio.'}\n\n"
                f"**Procedimiento aplicable:**\n{procs or '  - Sin documento aplicable.'}")

    @staticmethod
    def _predictions(d: dict) -> str:
        ts = d.get("trenes", [])
        m = d.get("modelo", {})
        rows = "\n".join(f"- **{t['product']} {t['train_id']}** ({t['zone']}): {round(100 * t['probability_severe_30min'])}% "
                         f"— ahora {t['current_delay']} min; factores: {', '.join(f[0] for f in t['drivers'][:3])}" for t in ts)
        zf = "\n".join(f"- {z['zone']}: {z['delayed_now']} → {z['forecast_delayed_1h']} retrasados {z['direction']}"
                       for z in d.get("prevision_zonas", [])[:5])
        auc = f", AUC validación {m['auc']}" if m.get("auc") else ""
        return (f"**Riesgo de retraso severo (≥15 min en 30 min)** — modelo {m.get('mode')}{auc}:\n\n{rows or '- Sin trenes en riesgo.'}"
                f"\n\n**Previsión por zona (próxima hora):**\n{zf}")

    @staticmethod
    def _failures(d: dict) -> str:
        rows = "\n".join(f"- **Unidad {u['unit']}** (serie {u['series']}): riesgo {u['risk_level']} "
                         f"({round(100 * u['probability_event_4h'])}% en 4 h de servicio), {u['events']} eventos, "
                         f"{u['rate_per_100h']} ev/100h vs {u['series_rate_per_100h']} de su serie; último tren {u['last_train']}"
                         for u in d.get("unidades", []))
        return f"**Unidades con mayor riesgo de avería** ({d.get('metodo', '')})\n\n{rows or '- Sin histórico suficiente todavía.'}"

    @staticmethod
    def _material(d: dict) -> str:
        rows = "\n".join(f"- **{u['unit']}** (serie {u['series']}): {u['events']} eventos, {u['events_per_100h']} ev/100h, "
                         f"último en {u.get('last_zone')}" for u in d.get("unidades", []))
        ser = "\n".join(f"- Serie {s['series']}: {s['events']} eventos en {s['units_seen']} unidades ({s['events_per_100h']} ev/100h)"
                        for s in d.get("series", [])[:5])
        return f"**Material rodante con más eventos (14 días):**\n\n{rows or '- Sin eventos registrados.'}\n\n**Por serie:**\n{ser}"

    @staticmethod
    def _unit(d: dict) -> str:
        if "error" in d:
            return d["error"]
        cur = d.get("current_train")
        where = (f"circula ahora como {cur['product']} {cur['train_id']} en {cur['zone']} con {cur['delay_min']} min"
                 if cur else f"última vez en tren {d.get('last_train')} ({d.get('last_zone')})")
        r = d.get("risk") or {}
        evs = "\n".join(f"- {e['ts'][:16]} {e['kind']} tren {e['train_id']} {e['detail']}" for e in d.get("events", [])[:6])
        return (f"**Unidad {d['unit']}** (serie {d['series']}): {where}. Observaciones: {d['n_obs']}. "
                f"Riesgo de avería: {r.get('risk_level', 'n/d')} ({round(100 * r.get('probability_event_4h', 0))}%).\n\n"
                f"Eventos recientes:\n{evs or '- Ninguno.'}")

    @staticmethod
    def _zones(d: dict) -> str:
        rows = "\n".join(f"- **{z['zone']}** índice {z['incidence_index']}: {z['delayed']}/{z['trains']} retrasados, "
                         f"media {z['avg_delay']} min, {z['incidents']} incidencias, {z['events_24h']} eventos de material 24h"
                         for z in d.get("zonas", []))
        return f"**Zonas con mayor incidencia ahora:**\n\n{rows}"

    @staticmethod
    def _alerts(d: dict) -> str:
        rows = "\n".join(f"- [sev {a['severity']}] **{a['title']}** — {a.get('explanation') or a.get('detail')}"
                         + (f"\n  Procedimiento: {a['recommended_procedure']}" if a.get("recommended_procedure") else "")
                         for a in d.get("alertas", []))
        return f"**{d.get('total', 0)} alertas abiertas:**\n\n{rows or '- Ninguna.'}"

    @staticmethod
    def _procedures(d: dict) -> str:
        hits = d.get("resultados", [])
        if not hits:
            return "La base documental no contiene un procedimiento aplicable a esa consulta."
        parts = []
        for h in hits[:2]:
            body = re.sub(r"\s+", " ", h["text"])[:600]
            parts.append(f"**{h['doc_title']} › {h['section']}**\n{body} [fuente: {h['id']}]")
        return "Según la documentación de procedimientos:\n\n" + "\n\n".join(parts)
