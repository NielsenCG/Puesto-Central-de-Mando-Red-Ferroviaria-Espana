"""Agente conversacional con Claude (Messages API + bucle de herramientas propio).

Se usa un bucle manual (en lugar de Managed Agents o del Tool Runner) porque:
* todas las herramientas son locales y de solo lectura sobre el estado en memoria del servidor;
* el bucle permite aplicar guardrails entre pasos (lista blanca, límite de iteraciones, validación)
  y registrar métricas por llamada (latencia, tokens, coste estimado, herramientas).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import anthropic

from app.agents.prompts import SENTINEL_PROMPT, SYSTEM_PROMPT
from app.agents.tools import ToolBox
from app.config import Settings
from app.monitoring.metrics import STATS

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class AgentAnswer:
    answer: str
    engine: str
    tools_used: list[dict] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    model: str | None = None
    usage: dict = field(default_factory=dict)
    latency_s: float = 0.0
    blocked: bool = False


class ClaudeAgent:
    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None) -> None:
        self.s = settings
        self.client = client or (
            anthropic.Anthropic(api_key=settings.anthropic_api_key) if settings.anthropic_api_key else anthropic.Anthropic()
        )

    def _create(self, toolbox: ToolBox, messages: list) -> object:
        kwargs = dict(
            model=self.s.llm_model,
            max_tokens=self.s.llm_max_tokens,
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            tools=toolbox.schemas(),
            messages=messages,
            output_config={"effort": self.s.llm_effort},
        )
        if self.s.llm_enable_fallbacks:
            # si el modelo principal declina, la API reintenta en un modelo de respaldo dentro de la misma llamada
            return self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
        return self.client.messages.create(**kwargs)

    def ask(self, question: str, toolbox: ToolBox, history: list[dict] | None = None) -> AgentAnswer:
        t_start = time.perf_counter()
        messages: list = [*list(history or []), {"role": "user", "content": question}]
        used: list[dict] = []
        usage_total = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        final_text = ""
        model_used = self.s.llm_model
        for _ in range(self.s.agent_max_iterations):
            t0 = time.perf_counter()
            try:
                resp = self._create(toolbox, messages)
            except anthropic.APIError as exc:
                STATS.record_llm(self.s.llm_model, "error", time.perf_counter() - t0)
                raise RuntimeError(f"Error de la API de Claude: {exc}") from exc
            u = resp.usage
            usage = {
                "input": getattr(u, "input_tokens", 0) or 0,
                "output": getattr(u, "output_tokens", 0) or 0,
                "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
                "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
            }
            for k, v in usage.items():
                usage_total[k] += v
            model_used = getattr(resp, "model", model_used)
            STATS.record_llm(model_used, resp.stop_reason or "ok", time.perf_counter() - t0, usage)

            if resp.stop_reason == "refusal":
                STATS.record_guardrail("salida", "rechazo_modelo")
                final_text = "No puedo ayudar con esa petición. Puedo consultar el estado de la red, incidencias y procedimientos."
                break
            if resp.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": resp.content})
                continue
            tool_uses = [b for b in resp.content if getattr(b, "type", None) == "tool_use"]
            if resp.stop_reason == "tool_use" and tool_uses:
                messages.append({"role": "assistant", "content": resp.content})
                results = []
                for tu in tool_uses:
                    out, ok = toolbox.run(tu.name, tu.input if isinstance(tu.input, dict) else {})
                    used.append({"name": tu.name, "input": tu.input, "ok": ok})
                    results.append({"type": "tool_result", "tool_use_id": tu.id, "content": out, "is_error": not ok})
                messages.append({"role": "user", "content": results})  # todos los resultados en un solo mensaje
                continue
            final_text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text")
            if resp.stop_reason == "max_tokens":
                final_text += "\n\n(Respuesta truncada por longitud.)"
            break
        else:
            STATS.record_guardrail("agente", "max_iteraciones")
            final_text = (final_text or "He alcanzado el límite de pasos de razonamiento para esta consulta. "
                          "Prueba a concretar más la pregunta (tren, zona o incidencia).")
        return AgentAnswer(
            answer=final_text.strip(), engine="claude", tools_used=used, sources=sorted(toolbox.retrieved_ids),
            model=model_used, usage=usage_total, latency_s=round(time.perf_counter() - t_start, 2),
        )

    def summarize_alerts(self, alerts: list) -> str:
        """Resumen breve para el centinela (opcional, SENTINEL_USE_LLM=true)."""
        lines = "\n".join(f"- [{a.kind} sev{a.severity}] {a.title}. {a.explanation or a.detail}" for a in alerts)
        t0 = time.perf_counter()
        resp = self.client.messages.create(
            model=self.s.llm_model, max_tokens=1024, output_config={"effort": "low"},
            system=SENTINEL_PROMPT, messages=[{"role": "user", "content": lines}],
        )
        u = resp.usage
        STATS.record_llm(resp.model, "centinela", time.perf_counter() - t0,
                         {"input": u.input_tokens, "output": u.output_tokens})
        if resp.stop_reason == "refusal":
            return ""
        return "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text").strip()
