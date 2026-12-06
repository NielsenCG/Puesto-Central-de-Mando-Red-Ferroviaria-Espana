# Arquitectura y metodología

## 1. Flujo de datos

Cada `POLL_INTERVAL_S` (60 s por defecto) el bucle de ingesta de `services/network.py`:

1. **Descarga** (`data/sources/public_apis.py`): Trenalia `/trains`, `/incidents`, `/alerts`, `/risks` y
   RadarDeTrenes `/fleet`. Cada fuente se aísla: si una falla, el ciclo continúa con las demás y la fuente se
   marca en error en las métricas (`cc_ingest_runs_total{status="error"}`, `cc_data_age_seconds`).
2. **Limpieza** (`data/cleaning.py`):
   - Fusión de trenes por código. RadarDeTrenes aporta posición y unidades (`rollingStock`); el retraso
     oficial de Renfe en Trenalia prevalece si existe.
   - Descarte de coordenadas fuera de la Península y Baleares, retrasos acotados a [-15, 720] min y nombres
     de producto normalizados a grupos (`ave`, `cercanias`, `md`…).
   - Asignación de zona operativa: núcleo de Cercanías o región, por cercanía a 25 nodos.
   - Incidencias: se descartan las caducadas y se clasifican por causa con reglas sobre texto sin acentos
     (arrollamiento, robo de cable, meteorología, avería de material, avería de infraestructura, obras,
     operativa, accesibilidad, informativa). Las palabras que casan se guardan como evidencia. La severidad
     (1–3) combina el nivel del aviso, la del servicio y palabras como "interrumpida" o "suspendida".
3. **Persistencia** (`data/store.py`, SQLite WAL): instantáneas agregadas, observación por tren,
   observación por unidad, eventos de unidad, histórico de incidencias y alertas. Se purgan los datos más
   antiguos de `HISTORY_RETENTION_DAYS`.
4. **Analítica**, **alertas** y **caché** de resultados para la API (las peticiones no recalculan nada).

El modo demo usa `data/sources/simulator.py`. Genera datos crudos con el mismo formato que las APIs, que
pasan por la misma limpieza. Simula 22 corredores, incidencias con causas y duraciones realistas,
fragilidad oculta por unidad y degradación progresiva antes de una avería, de modo que los modelos tengan
señal que aprender. Al arrancar genera 8 h de histórico.

## 2. Detección de anomalías (`analytics/anomalies.py`)

| Señal | Regla |
|---|---|
| Retraso atípico | z robusto (mediana/MAD) dentro del grupo de producto ≥ 3,5 y retraso ≥ 15 min. Con menos de 5 trenes en el grupo, retraso ≥ 30 min |
| Salto de retraso | +8 min o más entre dos observaciones separadas ≤ 20 min. Se registra como evento en cada unidad del tren |
| Retraso propagado | componente conexa de ≥ 3 trenes con ≥ 10 min a ≤ 35 km entre sí. Si no, el retraso es **puntual** |
| Incidencia multiservicio | incidencia operativa que afecta a varias líneas o a ≥ 3 trenes en su radio |
| Riesgo meteorológico | aviso AEMET naranja/rojo sobre zonas con circulación |

Las alertas tienen id determinista (p. ej. `cluster:Madrid:2026-03-02T08`) para no duplicarse entre ciclos
y se cierran solas cuando la condición desaparece. El **agente centinela** (`agents/sentinel.py`) las
prioriza, añade la explicación y la estimación de impacto, y adjunta el procedimiento aplicable recuperado
del RAG con su cita.

## 3. Análisis de incidencias (`analytics/impact.py`)

### ¿Por qué ha ocurrido?

`ImpactModel.explain` combina:

- la causa clasificada a partir del texto oficial y sus palabras clave;
- la duración típica de incidencias similares en ese núcleo, cuando la fuente la publica;
- saltos de retraso recientes de unidades de material en la zona (apoyan "avería de material");
- recurrencia: incidencias de la misma causa en la zona durante los últimos 14 días;
- número de trenes con retraso dentro del radio de afección.

La confianza es **alta** cuando el texto oficial nombra la causa, **media** cuando se infiere de otras señales (aviso meteorológico activo, saltos de retraso de material en la zona) y **baja** sin evidencia textual.

### Estimación para el resto de trenes

Para cada tren a menos de 3 radios de la incidencia (radio = 15 + 15·severidad km), o listado por la fuente,
o de la misma línea:

```
retraso_extra = R_causa · f_sev · exp(−d / radio) · f_dir · f_restante
probabilidad  = exp(−d / radio) · (1 si se acerca, 0,45 si se aleja)   (≥ 0,9 si la fuente lo cita; ≥ 0,6 misma línea)
```

- `R_causa`: retraso base por causa. `f_sev` vale 0,6, 1 o 1,6 según la severidad.
- `f_dir` vale 0,35 si el tren se aleja (se compara con su posición en el ciclo anterior).
- `f_restante = sqrt(tiempo restante / duración)`: el efecto se atenúa a medida que la incidencia se
  resuelve.

Se informan los trenes en riesgo (probabilidad ≥ 0,5), los minutos de retraso esperados en total, la
desagregación por producto y la hora de resolución prevista.

**Calibración bayesiana.** `R_causa` y la duración parten de valores a priori por causa y se actualizan con
las incidencias cerradas del histórico: exceso de retraso medio observado en su entorno, frente al retraso
mediano de la red, y duración real. Se usa una media ponderada con el prior, que equivale a 5 observaciones:

```
valor = (prior · 5 + media_observada · n) / (5 + n)
```

## 4. Predicción de retrasos (`analytics/prediction.py`)

Objetivo: probabilidad de que un tren alcance **≥ 15 min de retraso en los próximos 30 min**.

Regresión logística (numpy) con 11 variables: retraso actual, tendencia (Δ desde la observación previa), tipo
de producto (alta velocidad, media distancia, cercanías), incidencia cercana y su severidad, aviso
meteorológico, retraso medio de la zona, eventos recientes de las unidades del tren y hora punta.

- Arranca con **pesos a priori** razonados, para que sea útil desde el primer ciclo.
- Cada 30 ciclos se construye un conjunto de entrenamiento con el histórico (cada observación etiquetada con
  lo que le pasó a ese tren 30 min después). Se reentrena y se valida con **partición temporal** (último 20 %).
  El modelo entrenado solo sustituye al a priori si su AUC no es peor (margen de 0,01). El estado se muestra
  en la UI y en `/api/predictions`.
- Cada predicción incluye las contribuciones de cada variable (peso × valor) como explicación.

**Previsión por zona (1 h):** trenes retrasados ahora + tendencia lineal de los últimos 70 min + efecto de
las incidencias abiertas en la zona.

## 5. Predicción de averías del material rodante

Para cada unidad se estima la tasa de eventos (saltos de retraso bruscos e incidencias de avería que la
afectan) por hora de servicio con un modelo **Gamma-Poisson** que contrae hacia la tasa de su serie:

```
λ_unidad = (eventos_unidad + α · λ_serie) / (horas_servicio + α)       α = 6 h
P(evento en las próximas 4 h de servicio) = 1 − exp(−4 · λ_unidad)
```

Con poco historial la unidad hereda el comportamiento de su serie y, a medida que acumula horas, pesa su
propio registro. Niveles: ALTO ≥ 50 %, MEDIO ≥ 20 %. También se informa la tasa relativa a la serie, los
eventos de las últimas 24 h y el último tren y zona donde se vio.

## 6. Rankings

- **Unidades y series:** eventos en 14 días, tasa por 100 h de servicio, salto medio.
- **Zonas:** índice compuesto 0–100 relativo a la peor zona del momento, con pesos sobre la suma de minutos
  de retraso (35), la severidad de incidencias (25), los eventos de material en 24 h (20) y el % de trenes
  retrasados (20).
- **Productos:** puntualidad (< 5 min), retraso medio y máximo.

## 7. Agentes

### Agente de consulta (`agents/llm_agent.py`)

Bucle manual sobre la Messages API: el modelo pide herramientas, se ejecutan localmente tras pasar los
guardrails y todos los resultados se devuelven en un único mensaje. El bucle termina con texto final,
`refusal`, `max_tokens` o al agotar `AGENT_MAX_ITERATIONS`, y maneja `pause_turn`. El prompt de sistema va con
`cache_control` para abaratar las consultas repetidas. Se registran latencia, tokens (incluida la caché) y
coste estimado.

Herramientas, todas de solo lectura: `estado_red`, `listar_trenes_retrasados`, `detalle_tren`,
`listar_incidencias`, `analizar_incidencia`, `alertas_activas`, `predecir_retrasos`, `predecir_averias`,
`seguimiento_unidad`, `ranking_material`, `ranking_zonas` y `buscar_procedimientos`.

### Agente determinista (`agents/offline_agent.py`)

Enrutador de intenciones por reglas que llama a las mismas herramientas y redacta con plantillas. Se usa
sin credenciales, en tests y como degradación controlada si la API falla.

### Centinela (`agents/sentinel.py`)

Se ejecuta en cada ciclo: prioriza alertas y las enriquece con causa, impacto y procedimiento citado.
Opcionalmente (`SENTINEL_USE_LLM=true`) redacta un resumen con el LLM.

## 8. RAG (`rag/retriever.py`)

- Fragmentación por secciones `##` de cada documento de `knowledge_base/`; el id del fragmento es
  `fichero.md#slug-de-la-seccion`.
- Tokenización en español: minúsculas, sin acentos, sin *stopwords*, *stemming* ligero de sufijos y
  expansión con sinónimos del dominio (atropello → arrollamiento, fallo → avería, nieve → meteorología…).
- Ranking BM25 (k1 = 1,5, b = 0,75) con umbral mínimo de puntuación: una pregunta sin relación devuelve
  vacío en lugar de un fragmento cualquiera.
- El guardrail de salida comprueba cada `[fuente: id]` contra los ids recuperados en esa consulta.

## 9. Pruebas

`tests/` cubre la limpieza (fusión de fuentes, datos corruptos, clasificación), la analítica (atípicos,
saltos, clústeres, decaimiento del impacto, monotonía y aprendizaje del modelo, AUC), el pipeline completo
sobre el simulador, el RAG, los guardrails (inyección, órdenes, fuera de dominio, datos personales, citas,
herramientas no permitidas), el enrutado del agente y la API de extremo a extremo con `TestClient`. No
necesitan red ni LLM.
