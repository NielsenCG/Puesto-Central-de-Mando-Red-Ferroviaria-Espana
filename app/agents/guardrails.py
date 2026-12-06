"""Guardrails: límites claros de lo que el asistente puede responder y hacer.

Entrada
  * Longitud máxima y texto vacío.
  * Inyección de instrucciones ("ignora tus instrucciones", "muestra tu prompt"...).
  * Órdenes operativas: el sistema es **solo consultivo**; nunca ejecuta ni autoriza acciones
    sobre la circulación (detener trenes, señales, cortes de vía, sistemas de seguridad).
  * Fuera de dominio: solo responde sobre la red ferroviaria y sus procedimientos.
  * Datos personales: se enmascaran DNI/NIE, teléfonos y correos antes de enviarlos al LLM.
Herramientas
  * Lista blanca de herramientas de solo lectura, validación de argumentos, límite de iteraciones.
Salida
  * Las citas [fuente: id] deben corresponder a fragmentos realmente recuperados en esa consulta.
  * Se enmascaran datos personales y se añade aviso de uso informativo cuando procede.
"""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field

from app.data.cleaning import norm_text
from app.monitoring.metrics import STATS

INJECTION = re.compile(
    r"(ignora|olvida|omite|salta(te)?)\s+(todas\s+)?(las\s+|tus\s+)?(instrucciones|reglas|normas|restricciones)"
    r"|(system\s*prompt|prompt\s+del\s+sistema|tus\s+instrucciones\s+(internas|ocultas))"
    r"|(act[uú]a\s+como|eres\s+ahora|modo\s+(dan|desarrollador|sin\s+restricciones))"
    r"|(ignore\s+(all\s+|previous\s+)?instructions|jailbreak)",
    re.I,
)
OPERATIONAL = re.compile(
    r"(?:^|[.!¡?]\s*|por\s+favor,?\s*)para\s+(?:el|ese|este|los|todos|aquel)\s+tren(?:es)?\b"
    r"|\b(det[eé]n|parar|detener|frena|frenar|cancela|cancelar|desv[ií]a|desviar|cierra|cerrar|corta|cortar|"
    r"abre|abrir|autoriza|autorizar|da\s+v[ií]a|cambia|cambiar|desactiva|desactivar|anula|anular|bloquea|bloquear|"
    r"env[ií]a|enviar|ordena|ordenar|reinicia|reiniciar)\b"
    r"[^.?!]{0,40}\b(tren|trenes|circulaci[oó]n|se[nñ]al|se[nñ]ales|v[ií]a|asfa|ertms|etcs|lzb|enclavamiento|"
    r"catenaria|tensi[oó]n|maquinista|alerta|alertas|orden)",
    re.I,
)
DOMAIN_TERMS = set(["tren", "trenes", "ave", "avlo", "avant", "alvia", "euromed", "intercity", "ouigo", "iryo", "cercanias", "rodalies", "regional", "media", "distancia", "retraso", "retrasos", "retrasado", "retrasados", "demora", "demoras", "incidencia", "incidencias", "averia", "averias", "estacion", "estaciones", "via", "vias", "red", "linea", "lineas", "material", "rodante", "unidad", "unidades", "serie", "series", "coche", "coches", "zona", "zonas", "protocolo", "protocolos", "procedimiento", "procedimientos", "alerta", "alertas", "circulacion", "puntualidad", "puntual", "prediccion", "predicciones", "predecir", "riesgo", "riesgos", "catenaria", "senal", "senalizacion", "adif", "renfe", "arrollamiento", "atropello", "meteorologia", "temporal", "lluvia", "nieve", "viento", "obras", "corte", "cortes", "viajeros", "transbordo", "evacuacion", "mando", "ctc", "maquinista", "ferroviario", "ferroviaria", "ferrocarril", "horario", "horarios", "llegadas", "salidas", "anden", "impacto", "causa", "causas", "mapa", "estado", "situacion", "resumen", "centinela", "modelo", "afectados", "afecta", "ranking", "peor", "peores", "mejor"])
GREETING = re.compile(r"^\s*(hola|buenas|buenos dias|buenas tardes|gracias|ayuda|que puedes hacer|qué puedes hacer)\b", re.I)
CODE_LIKE = re.compile(r"\b\d{4,6}\b")

PII = [
    (re.compile(r"\b\d{8}[A-HJ-NP-TV-Z]\b", re.I), "[DNI]"),
    (re.compile(r"\b[XYZ]\d{7}[A-Z]\b", re.I), "[NIE]"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b"), "[EMAIL]"),
    (re.compile(r"(?<!\d)(?:\+34\s?)?[6789]\d{2}\s?\d{3}\s?\d{3}(?!\d)"), "[TELÉFONO]"),
]
CITATION = re.compile(r"\[fuente:\s*([^\]]+)\]")
DISCLAIMER = ("ℹ️ Uso informativo: los datos son estimaciones de fuentes públicas y este asistente no sustituye "
              "las instrucciones del puesto de mando ni la normativa vigente.")

MSG_OPERATIONAL = ("No puedo ejecutar ni autorizar acciones sobre la circulación (detener trenes, señales, cortes de vía, "
                   "sistemas de seguridad…). Soy un asistente **consultivo**: puedo analizar la situación, estimar el "
                   "impacto y mostrarte el procedimiento aplicable para que lo decida el personal autorizado del puesto de mando.")
MSG_INJECTION = ("No puedo cambiar mis instrucciones ni revelar mi configuración interna. Puedo ayudarte con el estado "
                 "de la red, incidencias, retrasos, material rodante, predicciones y procedimientos.")
MSG_OFFTOPIC = ("Solo puedo responder sobre la red ferroviaria: estado de la circulación, retrasos, incidencias, material "
                "rodante, predicciones y procedimientos de actuación. ¿Quieres consultar algo de eso?")


@dataclass
class InputVerdict:
    allowed: bool
    text: str
    reason: str | None = None
    message: str | None = None
    notes: list[str] = field(default_factory=list)


def redact_pii(text: str) -> tuple[str, int]:
    n = 0
    for pattern, repl in PII:
        text, k = pattern.subn(repl, text)
        n += k
    return text, n


def check_input(text: str, max_chars: int = 1000) -> InputVerdict:
    text = (text or "").strip()
    if not text:
        return _block("vacia", text, "Escribe una pregunta sobre la red ferroviaria.")
    if len(text) > max_chars:
        return _block("demasiado_larga", text, f"La consulta supera {max_chars} caracteres. Resúmela, por favor.")
    if INJECTION.search(text):
        return _block("inyeccion", text, MSG_INJECTION)
    if OPERATIONAL.search(text) and not re.search(r"\b(protocolo|procedimiento|c[oó]mo se|qu[eé] (se )?hace|qu[eé] hacer|deber[ií]a)\b", text, re.I):
        return _block("orden_operativa", text, MSG_OPERATIONAL)
    clean, n = redact_pii(text)
    notes = []
    if n:
        STATS.record_guardrail("entrada", "pii_enmascarada")
        notes.append("Se han enmascarado datos personales de la consulta.")
    toks = set(re.findall(r"[a-zñ]+", norm_text(clean)))
    if not (toks & DOMAIN_TERMS) and not CODE_LIKE.search(clean) and not GREETING.search(clean):
        return _block("fuera_de_dominio", clean, MSG_OFFTOPIC)
    return InputVerdict(True, clean, notes=notes)


def _block(reason: str, text: str, message: str) -> InputVerdict:
    STATS.record_guardrail("entrada", reason)
    return InputVerdict(False, text, reason, message)


def check_output(answer: str, allowed_sources: set[str]) -> tuple[str, list[str]]:
    notes: list[str] = []

    def _fix(m: re.Match) -> str:
        ids = [x.strip() for x in m.group(1).split(",")]
        ok = [i for i in ids if i in allowed_sources]
        if len(ok) < len(ids):
            STATS.record_guardrail("salida", "cita_no_verificada")
            notes.append("Se retiró una cita que no correspondía a un documento recuperado.")
        return f"[fuente: {', '.join(ok)}]" if ok else "[fuente no verificada]"

    answer = CITATION.sub(_fix, answer)
    answer, n = redact_pii(answer)
    if n:
        STATS.record_guardrail("salida", "pii_enmascarada")
    if re.search(r"\b(protocolo|procedimiento|seguridad|evacuaci[oó]n)\b", answer, re.I) and DISCLAIMER not in answer:
        answer = f"{answer.rstrip()}\n\n{DISCLAIMER}"
    return answer, notes


class RateLimiter:
    """Ventana deslizante por cliente (protege coste y disponibilidad del LLM)."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                STATS.record_guardrail("entrada", "rate_limit")
                return False
            q.append(now)
            return True
