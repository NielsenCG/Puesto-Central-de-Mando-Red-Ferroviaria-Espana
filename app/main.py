"""Servidor con la API, la interfaz web, las métricas y los bucles que actualizan los datos."""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from app import agente, agente_claude, metricas, rag
from app.config import cfg
from app.enlaces import enlaces
from app.red import red

logging.basicConfig(level=cfg.log_level, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
log = logging.getLogger('app')

if cfg.sentinel_use_llm and agente_claude.cliente:
    red.resumir = agente_claude.resumir_alertas


# Bucles que actualizan los datos

async def bucle_datos():
    if red.modo == 'demo' and red.foto is None:
        n = await asyncio.to_thread(red.generar_historico)
        log.info('Histórico simulado generado: %s ciclos', n)
    while True:
        try:
            await asyncio.to_thread(red.ciclo)
        except Exception as e:
            log.exception('Ciclo de ingesta fallido: %s', e)
            metricas.apuntar_ingesta('ciclo_completo', False, 0.0, error=str(e))
        await asyncio.sleep(cfg.poll_interval_s)


async def bucle_posiciones():
    while True:
        await asyncio.sleep(cfg.positions_interval_s)
        try:
            await asyncio.to_thread(red.refrescar_posiciones)
        except Exception as e:
            log.warning('Refresco de posiciones fallido: %s', e)


@asynccontextmanager
async def arranque(app):
    tareas = [asyncio.create_task(bucle_datos()), asyncio.create_task(bucle_posiciones())]
    yield
    for t in tareas:
        t.cancel()
    await asyncio.gather(*tareas, return_exceptions=True)
    red.cerrar()


app = FastAPI(title=cfg.app_name, version='1.0.0', lifespan=arranque,
              description='Centro de control ferroviario asistido por IA agéntica (datos abiertos de la red española).')


@app.middleware('http')
async def medir(request: Request, siguiente):
    t0 = time.perf_counter()
    url, estado = request.url.path, 500
    try:
        respuesta = await siguiente(request)
        estado = respuesta.status_code
        if url == '/' or url.startswith('/static'):
            # Sin caché para que el navegador no use el CSS o JS de otra versión
            respuesta.headers['Cache-Control'] = 'no-cache'
        return respuesta
    finally:
        ruta = getattr(request.scope.get('route'), 'path', None) or ('/static' if url.startswith('/static') else 'otros')
        if ruta != '/metrics':
            metricas.apuntar_http(ruta, request.method, estado, time.perf_counter() - t0)


def comprobar_listo():
    if red.foto is None or not red.listo:
        raise HTTPException(503, 'Primer ciclo de ingesta en curso; reintenta en unos segundos.')


def o_404(datos, mensaje):
    if datos is None:
        raise HTTPException(404, mensaje)
    return datos


# Rutas de la red

@app.get('/api/health')
def salud():
    return {'status': 'ok' if red.foto and red.listo else 'starting', 'mode': red.modo, 'cycles': red.ciclos, 'engine': agente.motor(),
            'store': red.bd.recuento()}


@app.get('/api/network/summary')
def resumen():
    comprobar_listo()
    return {**red.resumen(), 'products': red.cache['productos'], 'causes': red.cache['causas'], 'sentinel_summary': red.resumen_alertas}


def lista_trenes(retraso, grupo=None, zona=None):
    trenes = [t for t in red.foto['trenes'] if t.delay_min >= retraso and (not grupo or t.group == grupo) and (not zona or t.zone == zona)]
    trenes.sort(key=lambda t: -t.delay_min)
    return [{**t.model_dump(mode='json', exclude={'sources'}), 'delay_type': red.cache['tipos'].get(t.train_id)} for t in trenes]


@app.get('/api/trains')
def trenes(min_delay: int = Query(-60, ge=-60, le=720), group: str | None = None, zone: str | None = None,
           limit: int = Query(2000, ge=1, le=5000)):
    comprobar_listo()
    filas = lista_trenes(min_delay, group, zone)
    return {'ts': red.foto['ts'], 'count': len(filas), 'trains': filas[:limit]}


@app.get('/api/trains/{train_id}')
def tren(train_id: str):
    comprobar_listo()
    return o_404(red.tren(train_id), 'Tren no encontrado en circulación')


def lista_incidencias(solo_operativas):
    incidencias = [i for i in red.foto['incidencias'] if i.operativa or not solo_operativas]
    incidencias.sort(key=lambda i: (not i.operativa, -i.severity))
    return [i.model_dump(mode='json') for i in incidencias]


@app.get('/api/incidents')
def incidencias(operational_only: bool = False):
    comprobar_listo()
    filas = lista_incidencias(operational_only)
    return {'count': len(filas), 'incidents': filas}


# Se usa path porque algunos id llevan una barra
@app.get('/api/incidents/{incident_id:path}/analysis')
def analisis_incidencia(incident_id: str):
    comprobar_listo()
    return o_404(red.analizar_incidencia(incident_id), 'Incidencia no encontrada')


@app.get('/api/alerts')
def alertas():
    comprobar_listo()
    return {'alerts': [a.model_dump(mode='json') for a in red.cache['alertas']], 'weather': [w.model_dump() for w in red.foto['meteo']]}


def lista_unidades(q, limite):
    """Devuelve las unidades, primero las que están circulando con más retraso."""
    circulando = {u: t for t in red.foto['trenes'] for u in t.units}
    filas = red.bd.unidades(q)
    for f in filas:
        t = circulando.get(f['unit'])
        f['in_service'] = t is not None
        f['current_train'] = t.train_id if t else None
        f['current_delay'] = t.delay_min if t else None
        f['product'] = t.product if t else None
        f['avg_delay'] = round(f['sum_delay'] / f['n_obs'], 1) if f['n_obs'] else 0
    filas.sort(key=lambda f: (not f['in_service'], -(f['current_delay'] or 0)))
    return {'count': len(filas), 'units': filas[:limite]}


@app.get('/api/units')
def unidades(q: str | None = Query(None, max_length=10), limit: int = Query(100, ge=1, le=500)):
    comprobar_listo()
    return lista_unidades(q, limit)


@app.get('/api/units/{unit}')
def unidad(unit: str):
    comprobar_listo()
    return o_404(red.unidad(unit), 'Unidad no observada')


@app.get('/api/rankings')
def rankings():
    comprobar_listo()
    return {'units': red.cache['unidades'][:25], 'series': red.cache['series'], 'zones': red.cache['zonas'],
            'products': red.cache['productos'], 'causes': red.cache['causas']}


@app.get('/api/predictions')
def predicciones():
    comprobar_listo()
    return {'model': red.modelo.estado, 'delays': red.cache['retrasos'][:40], 'failures': red.cache['averias'][:40],
            'zones': red.cache['prevision'], 'impact_profiles': red.perfiles}


@app.get('/api/history')
def historico(hours: int = Query(6, ge=1, le=72)):
    comprobar_listo()
    return {'snapshots': red.bd.ciclos(red.foto['ts'] - timedelta(hours=hours))}


# Rutas del tiempo real

@app.get('/api/live')
def posiciones():
    """Devuelve las posiciones para el mapa, cada tren es [id, lat, lon, retraso, grupo]."""
    comprobar_listo()
    return {**red.posiciones, 'cycle': red.ciclos}


async def novedades(request):
    """Avisa a la interfaz cuando hay un ciclo nuevo o se han movido los trenes, usamos Server-Sent Events."""
    ciclo, seq, ultimo_ping = -1, -1, time.monotonic()
    yield 'retry: 3000\n\n'
    while not await request.is_disconnected():
        if red.listo and red.foto is not None:
            if red.ciclos != ciclo:
                ciclo = red.ciclos
                datos = {'cycle': ciclo, 'engine': agente.motor(), 'summary': red.resumen()}
                yield f'event: cycle\ndata: {json.dumps(datos, ensure_ascii=False, default=str)}\n\n'
            actuales = red.posiciones
            if actuales['seq'] != seq:
                seq = actuales['seq']
                yield f"event: positions\ndata: {json.dumps(actuales, separators=(',', ':'))}\n\n"
                ultimo_ping = time.monotonic()
        # Si no se envía nada en 15 segundos mandamos un ping para que no se corte la conexión
        if time.monotonic() - ultimo_ping > 15:
            yield ': ping\n\n'
            ultimo_ping = time.monotonic()
        await asyncio.sleep(1)


@app.get('/api/stream', include_in_schema=False)
async def stream(request: Request):
    return StreamingResponse(novedades(request), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


# Rutas de las pestañas, cada una obtiene todo con una sola petición

@app.get('/api/panel/general')
def panel_general():
    return {
        'summary': resumen(),
        'delayed': lista_trenes(5)[:14],
        'alerts': alertas()['alerts'][:30],
        'zones': red.cache['zonas'][:9],
        'products': red.cache['productos'],
        'history': historico(8)['snapshots'],
        'incidents': lista_incidencias(True),
    }


@app.get('/api/panel/material')
def panel_material(q: str | None = Query(None, max_length=10)):
    comprobar_listo()
    return {'units': lista_unidades(q, 60)['units'], 'ranking': red.cache['unidades'][:15], 'series': red.cache['series'][:16],
            'failures': red.cache['averias'][:15]}


@app.get('/api/panel/incidents')
def panel_incidencias(all: bool = False):
    comprobar_listo()
    return {'incidents': lista_incidencias(not all), 'predictions': predicciones()}


# Rutas de los procedimientos y el agente

@app.get('/api/rag/search')
def buscar_en_documentos(q: str = Query(..., min_length=2, max_length=300), k: int = Query(4, ge=1, le=10)):
    return {'results': rag.buscar(q, k)}


@app.get('/api/rag/documents')
def documentos():
    return {'documents': rag.documentos()}


class Pregunta(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    session_id: str = Field('default', max_length=64)


@app.post('/api/agent/ask')
def preguntar(request: Request, datos: Pregunta):
    return agente.preguntar(datos.question, datos.session_id, request.client.host if request.client else 'anon')


# Rutas de la monitorización

@app.get('/api/monitoring/summary')
def monitorizacion():
    return {**metricas.resumen(), 'store': red.bd.recuento(), 'mode': red.modo, 'engine': agente.motor(),
            'llm_model': cfg.llm_model if agente_claude.cliente else None, 'model': red.modelo.estado, 'cycles': red.ciclos,
            'last_cycle_s': red.segundos_ciclo, 'poll_interval_s': cfg.poll_interval_s, 'grafana_url': cfg.grafana_url,
            'prometheus_url': cfg.prometheus_url, 'links': enlaces()}


@app.get('/metrics', include_in_schema=False)
def metricas_prometheus():
    # Actualiza la antigüedad de los datos
    metricas.resumen()
    return Response(generate_latest(metricas.REGISTRO), media_type=CONTENT_TYPE_LATEST)


# Interfaz

app.mount('/static', StaticFiles(directory=cfg.frontend_dir), name='static')


@app.get('/', include_in_schema=False)
def inicio():
    return FileResponse(cfg.frontend_dir / 'index.html')
