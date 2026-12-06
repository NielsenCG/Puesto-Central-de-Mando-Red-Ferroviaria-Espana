"""Métricas del sistema y del dato.

Se exponen dos vistas de las mismas métricas:
* Prometheus (`/metrics`) para Grafana/alerting externo.
* Un resumen JSON (`/api/monitoring/summary`) para el panel retro de la propia UI,
  con percentiles calculados sobre ventanas deslizantes en memoria.
"""

from __future__ import annotations

import threading
import time
from collections import Counter, defaultdict, deque
from statistics import median

from prometheus_client import CollectorRegistry, Gauge, Histogram
from prometheus_client import Counter as PCounter

REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS = PCounter(
    "cc_http_requests_total", "Peticiones HTTP", ["route", "method", "status"], registry=REGISTRY
)
HTTP_LATENCY = Histogram(
    "cc_http_request_seconds", "Latencia HTTP", ["route"], registry=REGISTRY,
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
LLM_REQUESTS = PCounter("cc_llm_requests_total", "Llamadas al LLM", ["model", "outcome"], registry=REGISTRY)
LLM_TOKENS = PCounter("cc_llm_tokens_total", "Tokens consumidos", ["model", "kind"], registry=REGISTRY)
LLM_LATENCY = Histogram(
    "cc_llm_request_seconds", "Latencia de cada llamada al LLM", ["model"], registry=REGISTRY,
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160),
)
AGENT_TOOL_CALLS = PCounter("cc_agent_tool_calls_total", "Herramientas invocadas", ["tool", "status"], registry=REGISTRY)
AGENT_ANSWERS = PCounter("cc_agent_answers_total", "Respuestas del agente", ["engine", "outcome"], registry=REGISTRY)
GUARDRAIL_BLOCKS = PCounter("cc_guardrail_events_total", "Eventos de guardrails", ["stage", "reason"], registry=REGISTRY)
INGEST_RUNS = PCounter("cc_ingest_runs_total", "Ejecuciones de ingesta", ["source", "status"], registry=REGISTRY)
INGEST_LATENCY = Histogram("cc_ingest_seconds", "Latencia de la ingesta por fuente", ["source"], registry=REGISTRY)
NET_TRAINS = Gauge("cc_network_trains", "Trenes en circulación", registry=REGISTRY)
NET_DELAYED = Gauge("cc_network_delayed_trains", "Trenes con retraso >= 5 min", registry=REGISTRY)
NET_MEDIAN_DELAY = Gauge("cc_network_median_delay_minutes", "Retraso mediano", registry=REGISTRY)
NET_INCIDENTS = Gauge("cc_network_active_incidents", "Incidencias activas operativas", registry=REGISTRY)
NET_ALERTS = Gauge("cc_network_open_alerts", "Alertas abiertas del centinela", registry=REGISTRY)
DATA_AGE = Gauge("cc_data_age_seconds", "Antigüedad del último dato válido", ["source"], registry=REGISTRY)
RAG_QUERIES = PCounter("cc_rag_queries_total", "Consultas al RAG", ["hit"], registry=REGISTRY)

# Precio orientativo (USD por millón de tokens) para estimar coste en el panel.
MODEL_PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}


class LiveStats:
    """Agregados en memoria para el panel de monitorización de la UI."""

    def __init__(self, window: int = 500) -> None:
        self._lock = threading.Lock()
        self.started = time.time()
        self.http_latency: deque[tuple[float, float]] = deque(maxlen=window)  # (ts, seg)
        self.http_status: Counter[str] = Counter()
        self.http_routes: Counter[str] = Counter()
        self.llm_latency: deque[float] = deque(maxlen=window)
        self.llm_calls: Counter[str] = Counter()
        self.llm_tokens: Counter[str] = Counter()
        self.llm_cost_usd = 0.0
        self.tool_calls: Counter[str] = Counter()
        self.guardrails: Counter[str] = Counter()
        self.agent_answers: Counter[str] = Counter()
        self.errors: deque[dict] = deque(maxlen=50)
        self.ingest: dict[str, dict] = defaultdict(dict)
        self.network_series: deque[dict] = deque(maxlen=240)

    # --- registro ---
    def record_http(self, route: str, method: str, status: int, seconds: float) -> None:
        HTTP_REQUESTS.labels(route, method, str(status)).inc()
        HTTP_LATENCY.labels(route).observe(seconds)
        with self._lock:
            self.http_latency.append((time.time(), seconds))
            self.http_status[f"{status // 100}xx"] += 1
            self.http_routes[route] += 1
            if status >= 500:
                self.errors.append({"ts": time.time(), "where": route, "error": f"HTTP {status}"})

    def record_llm(self, model: str, outcome: str, seconds: float, usage: dict | None = None) -> None:
        LLM_REQUESTS.labels(model, outcome).inc()
        LLM_LATENCY.labels(model).observe(seconds)
        with self._lock:
            self.llm_latency.append(seconds)
            self.llm_calls[outcome] += 1
            if usage:
                for kind, n in usage.items():
                    if n:
                        LLM_TOKENS.labels(model, kind).inc(n)
                        self.llm_tokens[kind] += n
                pin, pout = MODEL_PRICES.get(model, (4.0, 20.0))
                self.llm_cost_usd += (
                    usage.get("input", 0) * pin
                    + usage.get("output", 0) * pout
                    + usage.get("cache_read", 0) * pin * 0.05
                ) / 1_000_000

    def record_tool(self, tool: str, ok: bool) -> None:
        AGENT_TOOL_CALLS.labels(tool, "ok" if ok else "error").inc()
        with self._lock:
            self.tool_calls[tool] += 1

    def record_guardrail(self, stage: str, reason: str) -> None:
        GUARDRAIL_BLOCKS.labels(stage, reason).inc()
        with self._lock:
            self.guardrails[f"{stage}:{reason}"] += 1

    def record_answer(self, engine: str, outcome: str) -> None:
        AGENT_ANSWERS.labels(engine, outcome).inc()
        with self._lock:
            self.agent_answers[f"{engine}:{outcome}"] += 1

    def record_error(self, where: str, error: str) -> None:
        with self._lock:
            self.errors.append({"ts": time.time(), "where": where, "error": error[:300]})

    def record_ingest(self, source: str, ok: bool, seconds: float, items: int = 0, error: str | None = None) -> None:
        INGEST_RUNS.labels(source, "ok" if ok else "error").inc()
        INGEST_LATENCY.labels(source).observe(seconds)
        with self._lock:
            st = self.ingest[source]
            st["runs"] = st.get("runs", 0) + 1
            st["errors"] = st.get("errors", 0) + (0 if ok else 1)
            st["last_latency_s"] = round(seconds, 3)
            st["last_items"] = items
            st["last_status"] = "ok" if ok else "error"
            if ok:
                st["last_ok"] = time.time()
            else:
                st["last_error"] = (error or "")[:200]
                self.errors.append({"ts": time.time(), "where": f"ingesta:{source}", "error": (error or "")[:200]})

    def record_network(self, ts: float, trains: int, delayed: int, median_delay: float, incidents: int, alerts: int) -> None:
        NET_TRAINS.set(trains)
        NET_DELAYED.set(delayed)
        NET_MEDIAN_DELAY.set(median_delay)
        NET_INCIDENTS.set(incidents)
        NET_ALERTS.set(alerts)
        with self._lock:
            self.network_series.append(
                {"ts": ts, "trains": trains, "delayed": delayed, "median_delay": median_delay,
                 "incidents": incidents, "alerts": alerts}
            )

    # --- lectura ---
    def summary(self) -> dict:
        now = time.time()
        with self._lock:
            lat = sorted(s for _, s in self.http_latency)
            llm = sorted(self.llm_latency)
            last_min = sum(1 for t, _ in self.http_latency if now - t <= 60)
            total = sum(self.http_status.values())
            ingest = {}
            for src, st in self.ingest.items():
                d = dict(st)
                if "last_ok" in d:
                    d["age_s"] = round(now - d["last_ok"], 1)
                    DATA_AGE.labels(src).set(d["age_s"])
                ingest[src] = d
            return {
                "uptime_s": round(now - self.started),
                "http": {
                    "total": total,
                    "last_minute": last_min,
                    "by_status": dict(self.http_status),
                    "error_rate": round(self.http_status.get("5xx", 0) / total, 4) if total else 0.0,
                    "p50_ms": _pct(lat, 50) * 1000,
                    "p95_ms": _pct(lat, 95) * 1000,
                    "top_routes": self.http_routes.most_common(8),
                },
                "llm": {
                    "calls": dict(self.llm_calls),
                    "tokens": dict(self.llm_tokens),
                    "cost_usd_est": round(self.llm_cost_usd, 4),
                    "p50_s": _pct(llm, 50),
                    "p95_s": _pct(llm, 95),
                },
                "agent": {
                    "answers": dict(self.agent_answers),
                    "tool_calls": dict(self.tool_calls),
                    "guardrails": dict(self.guardrails),
                },
                "ingest": ingest,
                "network_series": list(self.network_series)[-120:],
                "recent_errors": list(self.errors)[-15:],
            }


def _pct(values: list[float], p: int) -> float:
    if not values:
        return 0.0
    if p == 50:
        return round(median(values), 4)
    k = max(0, min(len(values) - 1, round(p / 100 * (len(values) - 1))))
    return round(values[k], 4)


STATS = LiveStats()
