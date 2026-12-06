"""Fachada de los agentes conversacionales: guardrails de entrada → agente → guardrails de salida."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque

from app.agents.guardrails import RateLimiter, check_input, check_output
from app.agents.llm_agent import AgentAnswer, ClaudeAgent
from app.agents.offline_agent import OfflineAgent
from app.agents.tools import ToolBox
from app.config import Settings
from app.monitoring.metrics import STATS

log = logging.getLogger(__name__)
HISTORY_TURNS = 4


class AgentService:
    def __init__(self, settings: Settings, network, retriever, claude: ClaudeAgent | None = None) -> None:
        self.s = settings
        self.network = network
        self.retriever = retriever
        self.offline = OfflineAgent()
        self.claude = claude or (ClaudeAgent(settings) if settings.llm_enabled else None)
        self.limiter = RateLimiter(settings.rate_limit_per_minute)
        self.sessions: dict[str, deque] = defaultdict(lambda: deque(maxlen=HISTORY_TURNS * 2))

    @property
    def engine(self) -> str:
        return "claude" if self.claude else "offline"

    def ask(self, question: str, session_id: str = "default", client_key: str = "anon") -> AgentAnswer:
        t0 = time.perf_counter()
        if not self.limiter.allow(client_key):
            return AgentAnswer("Has alcanzado el límite de consultas por minuto. Espera unos segundos.", "guardrail", blocked=True)
        verdict = check_input(question, self.s.max_question_chars)
        if not verdict.allowed:
            STATS.record_answer("guardrail", verdict.reason or "bloqueo")
            return AgentAnswer(verdict.message or "Consulta no permitida.", "guardrail", blocked=True,
                               notes=[f"Bloqueada por guardrail: {verdict.reason}"])
        toolbox = ToolBox(self.network, self.retriever)  # una caja por consulta: fuentes aisladas
        history = list(self.sessions[session_id])
        answer: AgentAnswer
        if self.claude is not None:
            try:
                answer = self.claude.ask(verdict.text, toolbox, history)
            except Exception as exc:
                log.warning("Fallo del agente LLM, se usa el determinista: %s", exc)
                STATS.record_error("agente_llm", str(exc))
                toolbox = ToolBox(self.network, self.retriever)
                answer = self.offline.ask(verdict.text, toolbox, history)
                answer.notes.append("Respuesta generada sin LLM por un error temporal del modelo.")
        else:
            answer = self.offline.ask(verdict.text, toolbox, history)
        text, notes = check_output(answer.answer, toolbox.retrieved_ids)
        answer.answer = text
        answer.notes = verdict.notes + answer.notes + notes
        answer.sources = sorted(toolbox.retrieved_ids & set(_cited(text))) or []
        answer.latency_s = round(time.perf_counter() - t0, 2)
        self.sessions[session_id].append({"role": "user", "content": verdict.text})
        self.sessions[session_id].append({"role": "assistant", "content": text})
        STATS.record_answer(answer.engine, "ok")
        return answer


def _cited(text: str) -> list[str]:
    import re

    out = []
    for m in re.finditer(r"\[fuente:\s*([^\]]+)\]", text):
        out += [x.strip() for x in m.group(1).split(",")]
    return out
