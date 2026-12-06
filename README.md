# Centro de Control Ferroviario IA

Centro de control para la red ferroviaria española con un asistente basado en IA agéntica. Ingiere datos
abiertos en tiempo real (posiciones, retrasos, incidencias y avisos), los limpia y guarda histórico, analiza
por qué ocurre cada incidencia y cuánto afectará al resto de trenes, predice retrasos y averías del material
rodante, y permite preguntar en lenguaje natural con respuestas que citan los protocolos de actuación.

La interfaz imita un centro de mando de estación de los años 80: paneles de fósforo ámbar, tableros
*split-flap*, reloj de andén y cinta de "última hora".

> Proyecto académico. Los protocolos de `knowledge_base/` son material didáctico redactado para el proyecto,
> **no** documentos oficiales de ADIF ni Renfe. El sistema es solo de consulta: no ejecuta ni autoriza
> ninguna acción sobre la circulación.

---

## Qué hace

| Pestaña | Contenido |
|---|---|
| **01 · Panel general** | KPIs de la red, mapa con trenes coloreados por retraso e incidencias, tablero de llegadas con retraso (puntual / propagado), alertas del agente centinela, zonas con mayor incidencia, puntualidad por producto y evolución temporal. |
| **02 · Material rodante** | Seguimiento de cada unidad (dónde está, en qué tren, retraso), ficha con historial de eventos, unidades con más averías, predicción de avería en las próximas 4 h de servicio y fiabilidad por serie. |
| **03 · Incidencias y predicción** | Incidencias activas. Para cada una: **por qué ha ocurrido** (causa probable con evidencias y confianza), **estimación de impacto** sobre los trenes cercanos (probabilidad, minutos extra, resolución prevista) y procedimiento aplicable citado. Riesgo de retraso severo por tren a 30 min, previsión por zona y perfiles de impacto por causa. |
| **04 · Consulta** | Terminal en lenguaje natural ("¿qué trenes tienen más riesgo de superar 15 min?", "seguimiento de la unidad 103012", "¿qué protocolo aplica ante un arrollamiento?"). El agente usa herramientas sobre los datos y el RAG, y cita las fuentes. |
| **05 · Monitorización** | Métricas del sistema y de los datos: peticiones, latencias, errores, frescura de cada fuente, llamadas y tokens del LLM, herramientas usadas y guardrails activados. Enlaces a Grafana y Prometheus. |

## Arranque rápido

Requisitos: Python 3.11 o superior.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   ·   Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # opcional

python -m app --demo        # simulador local, sin red ni claves → http://127.0.0.1:8000
python -m app               # datos reales (Trenalia + RadarDeTrenes)
```

Sin conexión a Claude el asistente funciona con un **agente determinista** que usa las mismas herramientas.
Para activar Claude, cualquiera de estas dos opciones:

```bash
ant auth login                 # inicio de sesión en el navegador (cuenta de Claude Console); y LLM_MODE=claude en .env
# o bien
ANTHROPIC_API_KEY=sk-ant-...   # en .env (nunca en el código ni en el repositorio)
```

### Con Docker (aplicación + Prometheus + Grafana)

```bash
docker compose up --build -d
# UI http://localhost:8000 · Prometheus http://localhost:9090 · Grafana http://localhost:3000
```

Grafana se aprovisiona sola con el datasource y el dashboard `monitoring/grafana/dashboards/centro-control.json`.
Para despliegue declarativo con Terraform, ver [`infra/terraform/README.md`](infra/terraform/README.md).

### Tests y calidad

```bash
pytest          # 57 tests: limpieza, analítica, RAG, guardrails, agente y API (sin red ni LLM)
ruff check .
```

## Arquitectura

```
                 ┌──────────────────────── app/ ────────────────────────────┐
 Trenalia API ─┐ │ data/sources ─► data/cleaning ─► data/store (SQLite)      │
 RadarDeTrenes ┼►│        │              │                 │                 │
 (o simulador) ┘ │        ▼              ▼                 ▼                 │
                 │  services/network (ciclo de ingesta cada 60 s)            │
                 │        ├─► analytics/anomalies  (atípicos, saltos, clústeres)
                 │        ├─► analytics/impact     (causa + impacto)        │
                 │        ├─► analytics/prediction (retrasos, averías, zonas)
                 │        ├─► analytics/rankings                             │
                 │        └─► agents/sentinel      (alertas + RAG)          │
                 │                                                           │
                 │  agents/service ─► guardrails ─► Claude (tool use) ───┐   │
                 │                                 └► agente determinista │  │
                 │                    agents/tools (12 herramientas) ◄────┘  │
                 │                    rag/retriever (BM25 + citas)           │
                 │  api/routes (FastAPI) · monitoring/metrics (Prometheus)   │
                 └───────────────────────────────────────────────────────────┘
                              ▲                         │ /metrics
                      frontend/ (HTML+JS retro)     Prometheus ─► Grafana
```

```
app/
  config.py            configuración 12-factor (variables de entorno / .env)
  models.py            modelos de dominio ya limpios (pydantic)
  data/                fuentes, limpieza, geografía y almacenamiento
  analytics/           anomalías, impacto, predicción, rankings
  rag/                 recuperación documental con citas
  agents/              herramientas, guardrails, agente Claude, agente determinista, centinela
  services/network.py  orquestación del ciclo de ingesta y caché de resultados
  api/routes.py        API REST
  monitoring/          métricas Prometheus y resumen para la UI
frontend/              interfaz estática (sin build)
knowledge_base/        protocolos (Markdown) para el RAG
monitoring/            Prometheus, alertas y Grafana como código
infra/terraform/       IaC
tests/
```

El detalle de los modelos y decisiones está en [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md).

### Decisiones principales

- **Datos.** Se fusionan dos fuentes abiertas: RadarDeTrenes aporta la composición (unidades de material
  rodante, imprescindible para el seguimiento de coches) y Trenalia aporta retrasos oficiales de Renfe,
  incidencias de ADIF/Renfe con su clasificación y avisos de AEMET. Cada fuente falla de forma aislada; si
  ambas fallan en el arranque se cae al simulador para no dejar la UI vacía, en una base de datos separada
  para no mezclar datos simulados con reales. Todo lo simulado se marca `[SIMULADO]`.
- **Agente con la Messages API y bucle de herramientas propio** (en lugar de Managed Agents). Las
  herramientas leen el estado en memoria del proceso y la base local, son de solo lectura y necesitan
  validación entre pasos (lista blanca, validación pydantic de argumentos, límite de iteraciones, recorte de
  resultados y verificación de citas). Un agente alojado tendría que exponer esos datos hacia fuera y no
  aporta nada que haga falta aquí (no hay ejecución de código ni ficheros).
  Modelo `claude-opus-5-5`, esfuerzo configurable, prompt de sistema con caché y modelo de respaldo
  automático si el principal declina.
- **Respaldo determinista.** Si no hay credenciales o la API falla, un enrutador de intenciones usa las
  mismas herramientas y plantillas. La aplicación sigue siendo útil y los tests no dependen del LLM.
- **RAG local (BM25).** La base documental es pequeña y en español: BM25 con normalización de acentos,
  *stemming* ligero y sinónimos del dominio da buenos resultados sin servicio de *embeddings* ni coste. Cada
  fragmento tiene un id `fichero.md#seccion` y el guardrail de salida elimina cualquier cita que no
  corresponda a un fragmento realmente recuperado en esa consulta.
- **Modelos interpretables.** Regresión logística con pesos a priori razonados que solo se sustituye por la
  reentrenada si mejora el AUC en validación temporal; modelo bayesiano Gamma-Poisson para averías por
  unidad. Cada predicción expone los factores que más pesan.

### Guardrails

| Etapa | Control |
|---|---|
| Entrada | longitud máxima, detección de *prompt injection*, bloqueo de órdenes operativas ("para el tren…", "desvía…"), fuera de dominio, enmascarado de datos personales (DNI/NIE, email, teléfono), límite de consultas por minuto |
| Herramientas | lista blanca, argumentos validados con pydantic, solo lectura, resultados truncados, máximo de iteraciones |
| Salida | citas verificadas contra lo recuperado, enmascarado de datos personales, aviso de uso informativo en respuestas sobre procedimientos, gestión de `refusal`/`max_tokens` |

### Monitorización

`/metrics` expone métricas Prometheus (`cc_*`): HTTP, ingesta por fuente (latencia, errores, antigüedad del
dato), estado de la red, LLM (llamadas, latencia, tokens), herramientas, guardrails y RAG.
`monitoring/alerts.yml` define alertas de datos desactualizados, errores 5xx, fallos de ingesta y latencia
del LLM. El dashboard de Grafana se genera desde `monitoring/build_dashboard.py`.

### CI/CD

- `ci.yml`: ruff y pytest en Python 3.12 y 3.13, construcción de la imagen Docker, *smoke test* del contenedor
  en modo demo y validación de `docker compose`.
- `cd.yml`: al etiquetar `vX.Y.Z` publica la imagen en GitHub Container Registry.
- Dependabot para pip, Actions y Docker.

## API

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/health` | estado del servicio |
| GET | `/api/network/summary` | KPIs de la red |
| GET | `/api/trains` · `/api/trains/{id}` | trenes (filtros `min_delay`, `group`, `zone`) y detalle |
| GET | `/api/incidents` · `/api/incidents/{id}/analysis` | incidencias y análisis causa/impacto |
| GET | `/api/alerts` | alertas del centinela y avisos meteorológicos |
| GET | `/api/units` · `/api/units/{unit}` | seguimiento de material rodante |
| GET | `/api/rankings` · `/api/predictions` · `/api/history` | rankings, predicciones e histórico |
| GET | `/api/rag/search` · `/api/rag/documents` | búsqueda documental |
| POST | `/api/agent/ask` | consulta en lenguaje natural `{"question": "...", "session_id": "..."}` |
| GET | `/api/monitoring/summary` · `/metrics` | monitorización |

Documentación interactiva en `/docs`.

## Configuración

Toda la configuración se lee de variables de entorno o de `.env` (ver [`.env.example`](.env.example)).
Las más relevantes: `DATA_MODE` (`live`/`demo`), `POLL_INTERVAL_S`, `LLM_MODE` (`auto`/`claude`/`offline`),
`ANTHROPIC_API_KEY`, `LLM_MODEL`, `LLM_EFFORT`, `RATE_LIMIT_PER_MINUTE`.

## Fuentes de datos y atribución

- [Trenalia](https://trenalia.org) — trenes, incidencias de ADIF/Renfe, avisos y riesgos meteorológicos
  (AEMET). Límite de 120 peticiones/min; el sistema consulta cada 60 s y muestra la atribución que exige la API.
- [RadarDeTrenes](https://radardetrenes.com) — posiciones y composición del material rodante.
- Mapa © colaboradores de [OpenStreetMap](https://www.openstreetmap.org/copyright).
- Referencias consultadas: Renfe Data (datos abiertos), Trenes.pro.

## Limitaciones

- Los retrasos y posiciones son los que publican las fuentes abiertas: pueden llegar tarde o incompletos.
- "Avería" de una unidad se infiere de saltos bruscos de retraso y de incidencias de material rodante que
  la mencionan; no hay acceso a los sistemas de mantenimiento reales.
- Los modelos se calibran con el histórico acumulado (14 días por defecto). Al arrancar en limpio usan
  los parámetros a priori hasta tener datos suficientes.
- Los protocolos son didácticos. Ante cualquier discrepancia prevalece la normativa vigente.

## Licencia

MIT para el código (ver [`LICENSE`](LICENSE)). Los datos pertenecen a sus fuentes.
