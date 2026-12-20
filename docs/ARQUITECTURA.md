# Arquitectura y funcionamiento

## 1. Flujo de datos

Cada 60 segundos (`POLL_INTERVAL_S`) el bucle de `red.py` hace lo siguiente:

1. Descarga los datos (`fuentes.py`). De Trenalia usamos `/trains`, `/incidents`, `/alerts` y `/risks` y de RadarDeTrenes `/fleet`. Si una fuente falla se continúa con las demás y el error se guarda en las métricas (`cc_ingest_runs_total{status="error"}` y `cc_data_age_seconds`).
2. Limpia los datos (`limpieza.py`).
   - Une los trenes de las dos fuentes por su código. La posición y las unidades (`rollingStock`) son de RadarDeTrenes, y si Trenalia tiene el retraso oficial de Renfe usamos ese.
   - Elimina las coordenadas que están fuera de la Península y Baleares, limita los retrasos entre -15 y 720 minutos y agrupa los productos (`ave`, `cercanias`, `md`…).
   - Asigna una zona a cada tren, que puede ser un núcleo de Cercanías o una región, según cuál de los 25 nodos esté más cerca.
   - Elimina las incidencias caducadas y clasifica las demás por su causa: arrollamiento, robo de cable, meteorología, avería de material, avería de infraestructura, obras, operativa, accesibilidad o informativa. Para saber la causa busca palabras en el texto sin tildes y guarda las que ha encontrado como pruebas. La gravedad va de 1 a 3 y depende del nivel del aviso, del nivel del servicio y de palabras como "interrumpida" o "suspendida".
3. Guarda los datos en SQLite (`bd.py`). Se guarda un resumen de la red, las observaciones de cada tren y de cada unidad, los eventos de las unidades, las incidencias y las alertas. Los datos con más días que `HISTORY_RETENTION_DAYS` se borran.
4. Calcula los análisis y las alertas y los deja en memoria. Así las peticiones a la API no tienen que volver a calcular nada.

### Posiciones en tiempo real

Entre un ciclo y otro hay un segundo bucle (`bucle_posiciones` en `main.py`) que solo actualiza las posiciones cada 10 segundos (`POSITIONS_INTERVAL_S`). Con datos reales es una sola petición a `/fleet` de RadarDeTrenes y en el modo demo el simulador calcula dónde está cada tren en ese momento. No guarda nada en la base de datos ni vuelve a analizar, por lo que el retraso que se ve es el del último ciclo. Si las posiciones no han cambiado no se publica nada.

El navegador tiene una sola conexión con `/api/stream`. El servidor comprueba cada segundo si hay posiciones nuevas (evento `positions`) o si ha terminado un ciclo (evento `cycle`, que lleva el resumen de la red). Cuando llega `positions` cada tren se mueve desde donde está hasta la nueva posición, y tarda lo mismo que ha pasado desde la actualización anterior. De esta forma el movimiento es continuo aunque la fuente publique cada 20 o 30 segundos. Cuando llega `cycle` se recarga solo la pestaña que está abierta con una petición a `/api/panel/{pestaña}`.

### Qué pasa si fallan las fuentes

Si falla la fuente de incidencias o la de meteorología se mantienen los últimos datos durante 30 minutos como máximo. Si al arrancar no responde ninguna fuente de trenes se pasa al modo demo y cada 5 ciclos se vuelve a probar con los datos reales. Cada modo tiene su propia base de datos. Si un registro está mal se descarta y no afecta al resto.

### Simulador

El modo demo usa `simulador.py`, que crea los datos con el mismo formato que las APIs para que pasen por la misma limpieza. Simula 22 corredores e incidencias con causas y duraciones realistas. Además unas unidades son más frágiles que otras y se van desgastando antes de averiarse, ya que si todo fuera aleatorio los modelos no tendrían nada que aprender. Al arrancar genera 8 horas de histórico.

## 2. Detección de anomalías (`anomalias.py`)

| Alerta | Cuándo salta |
|---|---|
| Retraso atípico | Comparamos el tren con los de su mismo producto usando la mediana y la MAD. Salta si el valor z es 3,5 o más y el retraso es de 15 min o más. Si hay menos de 5 trenes en el grupo salta con 30 min o más. Si el tren ya está en un retraso propagado solo tiene su propia alerta a partir de 45 min |
| Salto de retraso | El tren gana 8 min o más entre dos observaciones separadas entre 1 y 20 min. Se guarda como evento en cada unidad del tren |
| Retraso propagado | Hay un grupo de 3 trenes o más con 10 min o más de retraso y a 35 km o menos unos de otros. La alerta dice cuáles son los más afectados. Si el tren no está en un grupo el retraso es puntual |
| Incidencia multiservicio | Una incidencia que afecta a la circulación de varias líneas o a 3 trenes o más dentro de su radio |
| Riesgo meteorológico | Hay un aviso naranja o rojo de AEMET en una zona por la que circulan trenes |

El id de cada alerta se crea a partir de sus datos (por ejemplo `cluster:Madrid:2026-03-02T08`) para que no se repita en cada ciclo. Se cierran solas cuando deja de cumplirse la condición, menos los saltos de retraso, que se mantienen 30 minutos porque solo ocurren una vez.

Después el centinela (`centinela.py`) las ordena por importancia, les añade la explicación y el impacto y busca en los protocolos el procedimiento que hay que seguir con su cita.

## 3. Análisis de incidencias (`impacto.py`)

### Por qué ha ocurrido

La función `explicar()` tiene en cuenta:

- La causa que se ha sacado del texto oficial y sus palabras clave.
- Lo que suelen durar las incidencias parecidas en ese núcleo, si la fuente lo publica.
- Los saltos de retraso recientes de las unidades de la zona, que pueden indicar una avería de material.
- Si ha habido incidencias con la misma causa en la zona en los últimos 14 días.
- El número de trenes con retraso dentro del radio de la incidencia.

La confianza es alta si el texto oficial dice la causa y baja si no hay ninguna pista en el texto. Es media cuando la sacamos de otros datos, por ejemplo un aviso meteorológico activo o saltos de retraso en la zona.

### Cómo afecta al resto de trenes

Se calcula para los trenes que están a menos de 3 radios de la incidencia (el radio es 15 + 15 · gravedad km), los que indica la fuente y los de la misma línea. Las fórmulas son las siguientes:

```
retraso_extra = R_causa · f_grav · exp(−d / radio) · f_dir · f_restante
probabilidad  = exp(−d / radio) · (1 si se acerca, 0,45 si se aleja)   (≥ 0,9 si la fuente lo cita; ≥ 0,6 misma línea)
```

- `R_causa` es el retraso base de cada causa.
- `f_grav` vale 0,6, 1 o 1,6 según la gravedad.
- `d` es la distancia del tren a la incidencia.
- `f_dir` vale 0,35 si el tren se aleja. Para saberlo lo comparamos con su posición en el ciclo anterior.
- `f_restante` es `sqrt(tiempo restante / duración)`, ya que cuanto menos le queda a la incidencia menos retraso provoca.

Con esto mostramos los trenes en riesgo (probabilidad de 0,5 o más), los minutos de retraso que se esperan en total y por producto y la hora a la que debería acabar.

`R_causa` y la duración empiezan con unos valores puestos a mano para cada causa y se van actualizando con las incidencias cerradas del histórico. Para el retraso se usa lo que superaba la media de los trenes cercanos a la mediana de la red. Los valores iniciales cuentan como 5 observaciones:

```
valor = (inicial · 5 + media_observada · n) / (5 + n)
```

## 4. Predicción de retrasos (`prediccion.py`)

Calculamos la probabilidad de que un tren llegue a 15 minutos de retraso o más en los próximos 30 minutos.

Usamos una regresión logística hecha con numpy que tiene 11 variables: el retraso actual, la tendencia desde la observación anterior, el tipo de producto (alta velocidad, media distancia o cercanías), si hay una incidencia cerca y su gravedad, si hay aviso meteorológico, el retraso de la zona, los eventos recientes de sus unidades y si es hora punta.

- Empieza con unos pesos puestos a mano para que funcione desde el primer ciclo.
- Se entrena en el primer ciclo y después cada 30, con los últimos 2160 ciclos guardados aunque sean de otros días. Cada observación se etiqueta con lo que le pasó a ese tren 30 minutos después.
- Para validar usamos el último 20% de los datos. El modelo entrenado solo se usa si su AUC no es peor que el de los pesos iniciales, con un margen de 0,01. En la interfaz y en `/api/predictions` se puede ver cuál se está usando.
- Cada predicción lleva lo que ha influido cada variable (peso × valor) para poder explicarla.

Para la previsión de cada zona a 1 hora sumamos los trenes retrasados ahora, la tendencia de los últimos 70 minutos y el efecto de las incidencias recientes. Las incidencias que ya llevan más tiempo de lo normal no se suman porque su efecto ya está en los retrasos actuales. El resultado nunca puede ser mayor que el número de trenes de la zona.

## 5. Predicción de averías

De cada unidad calculamos cuántos eventos tiene por hora de servicio, contando los saltos bruscos de retraso y las incidencias de avería que la afectan. Usamos un modelo Gamma-Poisson que acerca ese valor al de su serie:

```
λ_unidad = (eventos_unidad + α · λ_serie) / (horas_servicio + α)       α = 6 h
P(evento en las próximas 4 h de servicio) = 1 − exp(−4 · λ_unidad)
```

Si una unidad tiene poco historial el resultado se parece al de su serie y según va acumulando horas cuentan más sus propios datos.

Las horas de servicio son el tiempo que pasa entre dos observaciones seguidas de la unidad. Cada hueco cuenta como máximo 15 minutos para no sumar las horas en las que no aparece. Se guardan por día para que los eventos y las horas sean de los mismos 14 días.

El riesgo es ALTO a partir del 50% y MEDIO a partir del 20%. También mostramos la comparación con su serie, los eventos de las últimas 24 horas y el último tren y la última zona donde se vio.

## 6. Rankings (`rankings.py`)

- En las unidades y las series tenemos los eventos de 14 días, los eventos por cada 100 horas de servicio y el salto medio.
- En las zonas hay un índice de 0 a 100 comparando con la peor zona del momento. Cuentan los minutos de retraso (35), la gravedad de las incidencias (25), los eventos de material en 24 horas (20) y el porcentaje de trenes retrasados (20).
- En los productos tenemos la puntualidad (menos de 5 minutos de retraso), el retraso medio y el máximo.

## 7. Agentes

### Agente con Claude (`agente_claude.py`)

El modelo pide las herramientas que necesita, las ejecutamos en nuestro programa después de pasar los guardrails y le devolvemos todos los resultados en un solo mensaje. Esto se repite hasta que escribe la respuesta, se niega a contestar (`refusal`), llega a `max_tokens` o se alcanza `AGENT_MAX_ITERATIONS`. También se controla `pause_turn`. El prompt de sistema lleva `cache_control` para que las consultas repetidas sean más baratas. De cada consulta se guarda lo que ha tardado, los tokens (también los de la caché) y el coste aproximado.

Las herramientas solo pueden leer datos y son `estado_red`, `listar_trenes_retrasados`, `detalle_tren`, `listar_incidencias`, `analizar_incidencia`, `alertas_activas`, `predecir_retrasos`, `predecir_averias`, `seguimiento_unidad`, `ranking_material`, `ranking_zonas` y `buscar_procedimientos`.

### Agente sin LLM (`agente_reglas.py`)

Según las palabras de la pregunta elige una de las mismas herramientas y escribe la respuesta con una plantilla. Lo usamos cuando no hay clave, en las pruebas y cuando falla la API.

### Centinela (`centinela.py`)

Se ejecuta en cada ciclo, ordena las alertas y les añade la causa, el impacto y el procedimiento con su cita. Si ponemos `SENTINEL_USE_LLM=true` Claude escribe también un resumen.

## 8. RAG (`rag.py`)

- Cada documento de `knowledge_base/` se divide en sus apartados (`##`) y el id de cada uno es `fichero.md#nombre-del-apartado`.
- El texto se pasa a minúsculas, se quitan las tildes, las palabras vacías y las terminaciones, y se añaden sinónimos (atropello es arrollamiento, fallo es avería, nieve es meteorología…).
- Los apartados se ordenan con BM25 (k1 = 1,5 y b = 0,75). Hay una puntuación mínima para que una pregunta que no tiene nada que ver no devuelva nada.
- La puntuación se multiplica por 1 + 0,25 por cada palabra de la pregunta que está en el título del documento o del apartado. Lo añadí porque al preguntar "¿qué derechos tengo si mi AVE llega 90 min tarde?" salía el protocolo de retrasos, que repite mucho la palabra "retraso", en vez del documento de los derechos de los viajeros.
- En la respuesta se comprueba que cada `[fuente: id]` es de un apartado que se ha consultado para esa pregunta.

## 9. Pruebas

En `tests/` hay pruebas de la limpieza de los datos, las anomalías, el impacto, las predicciones, el ciclo completo con el simulador, el RAG, los guardrails, el agente, la API, las posiciones del mapa y los archivos de Docker. No necesitan internet ni LLM.
