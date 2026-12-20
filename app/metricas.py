"""Métricas de la aplicación. Las usan Prometheus (/metrics) y la pestaña Sistema."""

import threading
import time
from collections import Counter, deque
from statistics import median

from prometheus_client import CollectorRegistry, Gauge, Histogram
from prometheus_client import Counter as Contador

REGISTRO = CollectorRegistry(auto_describe=True)

HTTP = Contador('cc_http_requests_total', 'Peticiones HTTP', ['route', 'method', 'status'], registry=REGISTRO)
HTTP_SEG = Histogram('cc_http_request_seconds', 'Latencia HTTP', ['route'], registry=REGISTRO,
                     buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30))
LLM = Contador('cc_llm_requests_total', 'Llamadas al LLM', ['model', 'outcome'], registry=REGISTRO)
LLM_TOKENS = Contador('cc_llm_tokens_total', 'Tokens consumidos', ['model', 'kind'], registry=REGISTRO)
LLM_SEG = Histogram('cc_llm_request_seconds', 'Latencia de cada llamada al LLM', ['model'], registry=REGISTRO,
                    buckets=(0.5, 1, 2, 5, 10, 20, 40, 80, 160))
HERRAMIENTAS = Contador('cc_agent_tool_calls_total', 'Herramientas invocadas', ['tool', 'status'], registry=REGISTRO)
RESPUESTAS = Contador('cc_agent_answers_total', 'Respuestas del agente', ['engine', 'outcome'], registry=REGISTRO)
GUARDRAILS = Contador('cc_guardrail_events_total', 'Eventos de guardrails', ['stage', 'reason'], registry=REGISTRO)
INGESTA = Contador('cc_ingest_runs_total', 'Ejecuciones de ingesta', ['source', 'status'], registry=REGISTRO)
INGESTA_SEG = Histogram('cc_ingest_seconds', 'Latencia de la ingesta por fuente', ['source'], registry=REGISTRO)
RAG = Contador('cc_rag_queries_total', 'Consultas al RAG', ['hit'], registry=REGISTRO)
ANTIGUEDAD = Gauge('cc_data_age_seconds', 'Antigüedad del último dato válido', ['source'], registry=REGISTRO)
RED = {
    'trains': Gauge('cc_network_trains', 'Trenes en circulación', registry=REGISTRO),
    'delayed': Gauge('cc_network_delayed_trains', 'Trenes con retraso >= 5 min', registry=REGISTRO),
    'median_delay': Gauge('cc_network_median_delay_minutes', 'Retraso mediano', registry=REGISTRO),
    'incidents': Gauge('cc_network_active_incidents', 'Incidencias activas operativas', registry=REGISTRO),
    'alerts': Gauge('cc_network_open_alerts', 'Alertas abiertas del centinela', registry=REGISTRO),
}
# Precio en dólares por millón de tokens de entrada y de salida, para calcular el coste
PRECIOS = {
    'claude-opus-5-5': (4.0, 20.0),
    'claude-sonnet-5-5': (2.0, 10.0),
    'claude-haiku-5-5': (0.10, 0.50),
}

lock = threading.Lock()
inicio = time.time()
# Guarda la hora y los segundos que tardan las últimas peticiones
http_tiempos = deque(maxlen=500)
http_estados, http_rutas = Counter(), Counter()
llm_tiempos = deque(maxlen=500)
llm_llamadas, llm_tokens, llm_coste = Counter(), Counter(), Counter()
herramientas, guardrails, respuestas = Counter(), Counter(), Counter()
errores = deque(maxlen=50)
ingesta = {}
serie_red = deque(maxlen=240)


def iniciar_a_cero(contador, *etiquetas):
    """Crea los contadores a 0. Si aparecen por primera vez con un 1 Prometheus no cuenta ese primer evento."""
    for e in etiquetas:
        contador.labels(*e)


iniciar_a_cero(RAG, ('si',), ('no',))
iniciar_a_cero(RESPUESTAS, ('claude', 'ok'), ('offline', 'ok'))
iniciar_a_cero(GUARDRAILS, *[('entrada', m) for m in ('vacia', 'demasiado_larga', 'inyeccion', 'orden_operativa', 'fuera_de_dominio',
                                                     'pii_enmascarada', 'rate_limit')],
               ('salida', 'cita_no_verificada'), ('salida', 'pii_enmascarada'), ('salida', 'rechazo_modelo'),
               ('tool', 'herramienta_no_permitida'), ('agente', 'max_iteraciones'))


# Funciones para guardar las métricas

def apuntar_http(ruta, metodo, estado, segundos):
    HTTP.labels(ruta, metodo, str(estado)).inc()
    HTTP_SEG.labels(ruta).observe(segundos)
    with lock:
        http_tiempos.append((time.time(), segundos))
        http_estados[f'{estado // 100}xx'] += 1
        http_rutas[ruta] += 1
    if estado >= 500:
        apuntar_error(ruta, f'HTTP {estado}')


def apuntar_llm(modelo, resultado, segundos, uso=None):
    LLM.labels(modelo, resultado).inc()
    LLM_SEG.labels(modelo).observe(segundos)
    uso = uso or {}
    entrada, salida = PRECIOS.get(modelo, (4.0, 20.0))
    precio = {'input': entrada, 'output': salida, 'cache_read': entrada * 0.05, 'cache_write': entrada * 1.25}
    with lock:
        llm_tiempos.append(segundos)
        llm_llamadas[resultado] += 1
        for tipo, n in uso.items():
            if n:
                LLM_TOKENS.labels(modelo, tipo).inc(n)
                llm_tokens[tipo] += n
                llm_coste['usd'] += n * precio[tipo] / 1_000_000


def apuntar_herramienta(nombre, ok):
    HERRAMIENTAS.labels(nombre, 'ok' if ok else 'error').inc()
    with lock:
        herramientas[nombre] += 1


def apuntar_guardrail(fase, motivo):
    GUARDRAILS.labels(fase, motivo).inc()
    with lock:
        guardrails[f'{fase}:{motivo}'] += 1


def apuntar_respuesta(motor, resultado):
    RESPUESTAS.labels(motor, resultado).inc()
    with lock:
        respuestas[f'{motor}:{resultado}'] += 1


def apuntar_error(donde, error):
    with lock:
        errores.append({'ts': time.time(), 'where': donde, 'error': error[:300]})


def apuntar_ingesta(fuente, ok, segundos, n=0, error=''):
    INGESTA.labels(fuente, 'ok' if ok else 'error').inc()
    INGESTA_SEG.labels(fuente).observe(segundos)
    with lock:
        f = ingesta.setdefault(fuente, {'runs': 0, 'errors': 0})
        f['runs'] += 1
        f['errors'] += not ok
        f['last_latency_s'] = round(segundos, 3)
        f['last_items'] = n
        f['last_status'] = 'ok' if ok else 'error'
        if ok:
            f['last_ok'] = time.time()
        else:
            f['last_error'] = error[:200]
    if not ok:
        apuntar_error(f'ingesta:{fuente}', error[:200])


def apuntar_red(ts, **valores):
    for nombre, valor in valores.items():
        RED[nombre].set(valor)
    with lock:
        serie_red.append({'ts': ts, **valores})


# Funciones para leer las métricas

def percentil(valores, p):
    if not valores:
        return 0.0
    if p == 50:
        return round(median(valores), 4)
    return round(sorted(valores)[round(p / 100 * (len(valores) - 1))], 4)


def resumen():
    ahora = time.time()
    with lock:
        tiempos = [s for _, s in http_tiempos]
        total = sum(http_estados.values())
        fuentes = {}
        for fuente, f in ingesta.items():
            fuentes[fuente] = dict(f)
            if 'last_ok' in f:
                fuentes[fuente]['age_s'] = round(ahora - f['last_ok'], 1)
                ANTIGUEDAD.labels(fuente).set(fuentes[fuente]['age_s'])
        return {
            'uptime_s': round(ahora - inicio),
            'http': {
                'total': total,
                'last_minute': sum(ahora - t <= 60 for t, _ in http_tiempos),
                'by_status': dict(http_estados),
                'error_rate': round(http_estados['5xx'] / total, 4) if total else 0.0,
                'p50_ms': percentil(tiempos, 50) * 1000,
                'p95_ms': percentil(tiempos, 95) * 1000,
                'top_routes': http_rutas.most_common(8),
            },
            'llm': {
                'calls': dict(llm_llamadas),
                'tokens': dict(llm_tokens),
                'cost_usd_est': round(float(llm_coste['usd']), 4),
                'p50_s': percentil(llm_tiempos, 50),
                'p95_s': percentil(llm_tiempos, 95),
            },
            'agent': {'answers': dict(respuestas), 'tool_calls': dict(herramientas), 'guardrails': dict(guardrails)},
            'ingest': fuentes,
            'network_series': list(serie_red)[-120:],
            'recent_errors': list(errores)[-15:],
        }
