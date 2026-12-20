# Centro de Control Ferroviario

Es un panel de control de la red ferroviaria española que he hecho como proyecto de la asignatura. Cada minuto obtiene los datos abiertos de los trenes, los retrasos y las incidencias, los guarda en una base de datos SQLite y con ese histórico calcula:

- Por qué ha ocurrido cada incidencia y a cuántos trenes más va a afectar.
- Qué trenes pueden llegar a 15 minutos de retraso en la próxima media hora.
- Qué unidades tienen más averías y cuáles tienen más probabilidad de fallar.
- Qué zonas tienen más retrasos e incidencias.

También tiene una pestaña donde podemos preguntar en lenguaje natural. Las preguntas las contesta un agente con herramientas que solo leen los datos. Además busca en una pequeña base de documentos con los protocolos y cita el apartado del que saca cada procedimiento.

La interfaz imita un puesto de control de los años 80, por eso cada dato sale en el aparato que se usaba en esa época. Las llegadas están en un panel de paletas, las alertas en un teletipo, los rankings y las predicciones en papel de impresora, la evolución en un gráfico de papel y las consultas en un terminal verde.

Los protocolos de `knowledge_base/` los he redactado para el proyecto a partir de información pública, no son documentos oficiales de ADIF ni de Renfe. La aplicación solo sirve para consultar, no da órdenes a los trenes y si se lo pedimos al asistente lo rechaza.

## Pestañas

1. General. Tiene los indicadores de la red, el mapa con las incidencias y los trenes moviéndose en tiempo real (el color depende del retraso), las llegadas con retraso, las alertas, las zonas con más incidencias, la puntualidad de cada producto y la evolución de las últimas horas.
2. Material rodante. Podemos ver dónde está cada unidad, en qué tren va, cuánto retraso lleva y su historial. También están las unidades con más averías en 14 días, el riesgo de avería en las próximas 4 horas de servicio y la fiabilidad de cada serie.
3. Incidencias. De cada una vemos la causa probable y en qué se basa, los trenes a los que va a afectar y cuántos minutos, la hora a la que se espera que acabe y el protocolo que hay que seguir. Debajo está el riesgo de retraso de cada tren y la previsión de cada zona para dentro de una hora.
4. Consulta. Podemos preguntar cosas como "trenes con más de 15 min en Madrid", "seguimiento de la unidad 103012" o "qué se hace ante un arrollamiento".
5. Sistema. Muestra las peticiones, lo que tardan, los errores, si los datos de cada fuente están actualizados, el uso del LLM y las veces que han saltado los guardrails. Si Grafana y Prometheus están arrancados también salen sus enlaces.

## Cómo ejecutarlo

Necesitamos tener Python 3.11 o superior.

En Windows basta con hacer doble clic en `iniciar.bat`. Si falta el entorno virtual, las dependencias, la carpeta `data/` o el `.env` los crea, después arranca el servidor y abre el navegador. Si el `.venv` no funciona, por ejemplo porque se ha desinstalado el Python con el que se creó, lo vuelve a crear. Si no hay Python pregunta si queremos instalarlo con `winget`, y si cambia `requirements.txt` vuelve a instalar las dependencias.

Windows no admite rutas de más de 260 caracteres y algunas dependencias tienen nombres muy largos. Por eso, si la carpeta del proyecto tiene una ruta de más de 80 caracteres, como pasa al descargar el ZIP de GitHub, el entorno virtual se crea en `%LOCALAPPDATA%\Trenes_venv` en vez de en `.venv`.

```powershell
.\iniciar.bat            # usa datos reales y si las APIs no responden el simulador
.\iniciar.bat demo       # usa el simulador, no hace falta internet ni clave
.\iniciar.bat preparar   # lo instala todo pero no arranca
.\iniciar.bat instalar   # borra el .venv, lo vuelve a crear y arranca
```

El puerto por defecto es el 8000 y se puede cambiar con la variable `PORT`. Si lo está usando otro programa se coge el siguiente que esté libre, y si la aplicación ya estaba arrancada se abre esa. Para que no se abra el navegador ponemos `ABRIR_NAVEGADOR=0`.

También podemos hacerlo a mano en cualquier sistema:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # opcional

python -m app --demo        # simulador en http://127.0.0.1:8000
python -m app --open        # datos reales y abre el navegador
```

La pestaña de consulta funciona aunque no tengamos clave de Claude. En ese caso el agente elige la herramienta mediante reglas y en el terminal aparece "reglas, sin clave de API". Para usar Claude tenemos dos opciones:

```bash
ant auth login                 # se inicia sesión en el navegador (Claude Console) y ponemos LLM_MODE=claude en .env
# o ponemos la clave en .env:
ANTHROPIC_API_KEY=sk-ant-...
```

La clave tiene que ir siempre en `.env`, que no se sube a GitHub porque está en `.gitignore`.

### Docker

```bash
docker compose up --build -d
# aplicación en el puerto 8000, Prometheus en el 9390 y Grafana en el 3300
```

Grafana ya arranca con el dashboard de `monitoring/grafana/dashboards/`. No he usado los puertos 3000 y 9090, que son los normales, porque los suelen tener ocupados otros proyectos. Se pueden cambiar con `GRAFANA_PORT` y `PROMETHEUS_PORT`. La pestaña Sistema comprueba que en esa dirección está el dashboard de este proyecto antes de poner el enlace, y si es otra aplicación lo avisa.

Si hemos arrancado la aplicación con `iniciar.bat` podemos usar Docker solo para Prometheus y Grafana:

```bash
monitorizacion.bat            # o: docker compose -f docker-compose.monitoring.yml up -d
monitorizacion.bat parar      # o: docker compose -f docker-compose.monitoring.yml down
```

En este caso Prometheus obtiene las métricas en `host.docker.internal:8000`. Si la aplicación está en otro puerto hay que cambiarlo en `monitoring/prometheus.local.yml`. Si en `http://localhost:9390/targets` aparece caída, tenemos que ejecutar `set HOST=0.0.0.0` antes de `iniciar.bat`, teniendo en cuenta que así también se puede entrar desde otros equipos de nuestra red. Grafana abre el dashboard directamente y se puede ver sin contraseña. Para editarlo hay que entrar con el usuario `admin` y la contraseña de `GRAFANA_ADMIN_PASSWORD`.

En [`infra/terraform/`](infra/terraform/README.md) está el despliegue con Terraform.

### Pruebas

```bash
pytest
ruff check .
```

No hace falta internet ni clave, ya que usan el simulador y el agente sin LLM.

## Cómo está hecho

```
 Trenalia ──────┐
 RadarDeTrenes ─┼─► limpieza.py ─► bd.py (SQLite)
 simulador.py ──┘        │
 (fuentes.py)            ▼
                    red.py   ciclo completo cada 60 s, posiciones cada 10 s
                      ├─ anomalias.py    retrasos que no son normales y saltos
                      ├─ impacto.py      causa e impacto de cada incidencia
                      ├─ prediccion.py   retrasos, averías y zonas
                      ├─ rankings.py
                      └─ centinela.py    ordena las alertas y añade el protocolo
                         │
   agente.py ─► guardrails.py ─► agente_claude.py ──┐
                            └──► agente_reglas.py ──┤
                herramientas.py (12, solo lectura) ◄┘
                rag.py (BM25 con citas)
                         │
                main.py (FastAPI) ─── /api/stream (SSE) ──► frontend/ (HTML y JS)
                metricas.py ───────── /metrics ──► Prometheus ─► Grafana
```

```
app/
  main.py              API, interfaz y los bucles que actualizan los datos
  __main__.py          arranque con python -m app
  config.py            configuración, se lee de las variables de entorno o del .env
  red.py               estado de la red y ciclo completo
  fuentes.py           descarga los datos de las APIs
  simulador.py         crea los datos del modo demo
  limpieza.py          limpia los datos
  modelos.py           clases Tren, Incidencia, AvisoMeteo y Alerta
  bd.py                base de datos SQLite
  utiles.py            zonas, distancias y fechas
  anomalias.py         busca retrasos que no son normales y crea las alertas
  impacto.py           causa de las incidencias y trenes afectados
  prediccion.py        predicción de retrasos y averías
  rankings.py          rankings de unidades, zonas y productos
  agente.py            recibe la pregunta y devuelve la respuesta
  agente_claude.py     agente con Claude
  agente_reglas.py     agente sin LLM
  prompts.py           instrucciones para Claude
  herramientas.py      herramientas que usan los dos agentes
  guardrails.py        comprueba las preguntas y las respuestas
  rag.py               busca en los protocolos
  centinela.py         explica las alertas
  metricas.py          métricas para Prometheus
  enlaces.py           comprueba Grafana y Prometheus
frontend/              interfaz
knowledge_base/        protocolos en Markdown
monitoring/            configuración de Prometheus, las alertas y Grafana
infra/terraform/       despliegue
tests/                 pruebas
```

En [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md) explico los modelos y las fórmulas. Aquí dejo las decisiones más importantes.

### Fuentes de datos

Usamos dos fuentes porque cada una nos da datos distintos. De RadarDeTrenes obtenemos la posición de cada tren y las unidades que lleva, que es lo que necesitamos para seguir el material rodante. De Trenalia obtenemos el retraso oficial de Renfe, las incidencias de ADIF y Renfe y los avisos de AEMET.

Si falla una de las dos se continúa con la otra. Si al arrancar fallan las dos se usa el simulador y en la cabecera aparece `SIMULACIÓN`. El simulador tiene su propia base de datos para no mezclar los datos inventados con los reales.

### Tiempo real

El servidor hace el ciclo completo (descargar, limpiar y analizar) cada 60 segundos y entre un ciclo y otro solo actualiza las posiciones cada 10 segundos.

Para no estar haciendo peticiones todo el rato, el navegador abre una sola conexión a `/api/stream` con Server-Sent Events y recibe dos eventos. Con `positions` llegan las posiciones y los trenes se van moviendo en el mapa hasta la nueva. Con `cycle` sabe que ha terminado un ciclo y recarga solo la pestaña que está abierta, con una petición a `/api/panel/{pestaña}`. Si no hay posiciones nuevas no se envía nada. También he desactivado el log de accesos de uvicorn para que no se llene la consola, aunque las peticiones se siguen contando en `/metrics`.

### Agente

El bucle del agente está hecho directamente con la Messages API, ya que las herramientas leen datos que el programa ya tiene en memoria y en la base de datos local. Solo puede usar las herramientas de la lista, los argumentos se validan con pydantic, hay un máximo de iteraciones y los resultados muy largos se recortan. Al final se comprueba que las citas son de documentos que ha consultado de verdad. El modelo por defecto es `claude-opus-5-5` y el prompt de sistema se guarda en caché.

### RAG

Como solo son diez documentos cortos en español usamos BM25, que funciona bien y no necesita un servicio de embeddings. Quitamos las tildes y las terminaciones de las palabras, añadimos sinónimos y damos más puntuación si la pregunta tiene palabras del título. El id de cada fragmento es `fichero.md#seccion`.

### Predicciones

Para el riesgo de retraso usamos una regresión logística. Empieza con unos pesos puestos a mano y cuando se entrena solo se cambian si el resultado no es peor al validarlo con los datos más recientes. Para las averías usamos un modelo Gamma-Poisson que, si la unidad tiene poco historial, se basa en la media de su serie. He elegido estos modelos porque son sencillos de explicar, y en el riesgo de retraso se muestra qué factores han influido más.

### Guardrails

- En la pregunta se comprueba la longitud, los intentos de inyección, las órdenes como "para el tren" o "desvía…" y que sea sobre trenes. También se ocultan los DNI/NIE, correos y teléfonos y hay un límite de consultas por minuto.
- En las herramientas solo se permiten las de la lista, se validan los argumentos, solo pueden leer, se recortan los resultados y hay un número máximo de pasos.
- En la respuesta se comprueban las citas, se ocultan los datos personales y se añade un aviso si habla de procedimientos. También se controla si el modelo se niega a contestar (`refusal`) o se queda sin espacio (`max_tokens`).

### Monitorización y CI

En `/metrics` están las métricas `cc_*` de las peticiones HTTP, las descargas de cada fuente, el estado de la red, el LLM, las herramientas, los guardrails y el RAG. En `monitoring/alerts.yml` están las alertas por datos sin actualizar, errores 5xx, fallos al descargar y cuando el LLM tarda demasiado.

En `.github/workflows/` tenemos dos archivos. `ci.yml` ejecuta ruff y pytest en Python 3.12 y 3.13, crea la imagen de Docker, la arranca en modo demo y comprueba los `docker compose`. `cd.yml` publica la imagen en GitHub Container Registry cuando se crea una etiqueta `vX.Y.Z`.

## API

| Método | Ruta | Qué devuelve |
|---|---|---|
| GET | `/api/health` | estado del servicio |
| GET | `/api/stream` | eventos `positions` y `cycle` |
| GET | `/api/live` | posiciones actuales `[id, lat, lon, retraso, grupo]` |
| GET | `/api/panel/general` · `/material` · `/incidents` | todo lo que necesita cada pestaña en una petición |
| GET | `/api/network/summary` | indicadores de la red |
| GET | `/api/trains` · `/api/trains/{id}` | trenes (con filtros `min_delay`, `group` y `zone`) y detalle de un tren |
| GET | `/api/incidents` · `/api/incidents/{id}/analysis` | incidencias y su análisis |
| GET | `/api/alerts` | alertas y avisos meteorológicos |
| GET | `/api/units` · `/api/units/{unit}` | unidades y su historial |
| GET | `/api/rankings` · `/api/predictions` · `/api/history` | rankings, predicciones e histórico |
| GET | `/api/rag/search` · `/api/rag/documents` | búsqueda en los protocolos |
| POST | `/api/agent/ask` | respuesta del agente, se envía `{"question": "...", "session_id": "..."}` |
| GET | `/api/monitoring/summary` · `/metrics` | monitorización |

En `/docs` está la documentación que genera FastAPI.

## Configuración

Toda la configuración se lee de las variables de entorno o del `.env`. En [`.env.example`](.env.example) están las principales con comentarios. Las que más se suelen cambiar son `DATA_MODE` (`live` o `demo`), `POLL_INTERVAL_S`, `POSITIONS_INTERVAL_S`, `LLM_MODE` (`auto`, `claude` u `offline`), `ANTHROPIC_API_KEY`, `LLM_MODEL` y `RATE_LIMIT_PER_MINUTE`.

## Limitaciones

- Dependemos de lo que publican las fuentes, que a veces llega tarde o incompleto. RadarDeTrenes actualiza las posiciones cada 20 o 30 segundos, por lo que con datos reales cada tren avanza cuando llega su siguiente posición.
- No tenemos acceso a los sistemas de mantenimiento. Contamos como avería de una unidad los saltos bruscos de retraso y las incidencias de material que mencionan ese tren.
- Los modelos aprenden del histórico que se va guardando, 14 días por defecto. Si acabamos de instalar la aplicación usan los valores iniciales hasta tener datos.
- Los protocolos son solo para el proyecto, en la realidad hay que seguir la normativa vigente.

## Fuentes

- [Trenalia](https://trenalia.org): trenes, incidencias de ADIF y Renfe, avisos y riesgos meteorológicos de AEMET. Permite 120 peticiones por minuto, nosotros la consultamos una vez por minuto y mostramos la atribución que piden.
- [RadarDeTrenes](https://radardetrenes.com): posiciones de los trenes y unidades que llevan.
- El mapa es de los colaboradores de [OpenStreetMap](https://www.openstreetmap.org/copyright).
- También he consultado Renfe Data y Trenes.pro.

## Licencia

El código tiene licencia MIT ([`LICENSE`](LICENSE)). Los datos son de sus fuentes.
