"""Herramientas que usan los agentes. Solo leen datos, no pueden modificar nada ni dar órdenes."""

import json
import re

from pydantic import BaseModel, Field, ValidationError

from app import metricas, rag
from app.red import red
from app.utiles import hora_madrid, normalizar

MAX_CARACTERES = 7000
HERRAMIENTAS = {}


def herramienta(argumentos, descripcion):
    """Añade la función a HERRAMIENTAS con su descripción y sus argumentos, que es lo que recibe Claude."""
    def registrar(funcion):
        HERRAMIENTAS[funcion.__name__] = {'funcion': funcion, 'argumentos': argumentos, 'descripcion': descripcion}
        metricas.iniciar_a_cero(metricas.HERRAMIENTAS, (funcion.__name__, 'ok'), (funcion.__name__, 'error'))
        return funcion
    return registrar


def en_zona(zona, nombre):
    return not zona or normalizar(zona) in normalizar(nombre)


def foto_actual():
    if red.foto is None:
        raise RuntimeError('Aún no hay datos de la red (primer ciclo de ingesta en curso).')
    return red.foto


# Argumentos de cada herramienta

class SinArgumentos(BaseModel):
    pass


class FiltroTrenes(BaseModel):
    min_retraso: int = Field(10, ge=0, le=600)
    grupo: str | None = None
    zona: str | None = None
    limite: int = Field(15, ge=1, le=50)


class NumeroTren(BaseModel):
    tren: str = Field(..., min_length=2, max_length=12)


class FiltroIncidencias(BaseModel):
    zona: str | None = None
    solo_operativas: bool = True
    limite: int = Field(20, ge=1, le=60)


class UnaIncidencia(BaseModel):
    incidencia_id: str | None = Field(None, max_length=120)
    zona: str | None = None


class LimiteZona(BaseModel):
    limite: int = Field(10, ge=1, le=40)
    zona: str | None = None


class LimiteSerie(BaseModel):
    limite: int = Field(10, ge=1, le=40)
    serie: str | None = Field(None, max_length=6)


class UnaUnidad(BaseModel):
    unidad: str = Field(..., min_length=3, max_length=10)


class Consulta(BaseModel):
    consulta: str = Field(..., min_length=2, max_length=300)


# Herramientas

@herramienta(SinArgumentos, 'Resumen actual de la red: trenes en circulación, retrasos, incidencias, alertas, '
             'puntualidad por producto y zonas más afectadas. Úsala primero para preguntas generales.')
def estado_red():
    resumen = red.resumen()
    resumen.pop('sources', None)
    if resumen['ready']:
        resumen['ts'] = hora_madrid(resumen['ts']).isoformat(timespec='minutes')
    return {'resumen': resumen, 'puntualidad_por_producto': red.cache['productos'][:10], 'zonas_mas_afectadas': red.cache['zonas'][:5],
            'causas_incidencias': red.cache['causas']}


@herramienta(FiltroTrenes, 'Trenes con retraso igual o superior a `min_retraso` minutos. Filtros opcionales: '
             'grupo (ave, avlo, avant, alvia, euromed, intercity, md, cercanias, ouigo, iryo) y zona (p. ej. Madrid).')
def listar_trenes_retrasados(min_retraso, grupo, zona, limite):
    foto = foto_actual()
    trenes = [t for t in foto['trenes'] if t.delay_min >= min_retraso and (not grupo or t.group == normalizar(grupo)) and en_zona(zona, t.zone)]
    trenes.sort(key=lambda t: -t.delay_min)
    return {'total': len(trenes), 'datos_a': hora_madrid(foto['ts']).isoformat(timespec='minutes'), 'trenes': [
        {'tren': t.train_id, 'producto': t.product, 'retraso_min': t.delay_min, 'retraso_proyectado': t.projected_delay_min,
         'origen': t.origin, 'destino': t.destination, 'zona': t.zone, 'proxima_parada': t.next_station,
         'tipo_retraso': red.cache['tipos'].get(t.train_id), 'unidades': t.units} for t in trenes[:limite]]}


@herramienta(NumeroTren, 'Detalle de un tren por su número: posición, retraso, unidades de material, histórico de '
             'retraso, tipo de retraso (puntual/propagado), incidencias cercanas y predicción.')
def detalle_tren(tren):
    # Se queda con el número, así se puede escribir 'AVE 03152' o quitar el cero del principio
    numero = re.search(r'\d{3,5}', tren)
    detalle = red.tren(tren.strip())
    if not detalle and numero:
        detalle = red.tren(numero.group()) or red.tren(numero.group().zfill(5))
    if not detalle:
        return {'error': f'El tren {tren} no está en circulación ahora mismo (o no publica posición).'}
    detalle['history'] = detalle['history'][-20:]
    return detalle


@herramienta(FiltroIncidencias, 'Incidencias y avisos activos (ADIF/Renfe), clasificados por causa y severidad.')
def listar_incidencias(zona, solo_operativas, limite):
    incidencias = [i for i in foto_actual()['incidencias'] if (i.operativa or not solo_operativas) and en_zona(zona, i.zone)]
    incidencias.sort(key=lambda i: (-i.severity, i.zone))
    return {'total': len(incidencias), 'incidencias': [
        {'id': i.id, 'titulo': i.title, 'texto': i.text[:280], 'causa': i.cause, 'severidad': i.severity, 'zona': i.zone,
         'lineas': i.lines, 'fuente': i.source, 'trenes_señalados': i.affected_trains[:8]} for i in incidencias[:limite]]}


@herramienta(UnaIncidencia, 'Análisis de una incidencia: causa probable con evidencias, y estimación del impacto '
             'sobre el resto de trenes (trenes en riesgo, minutos de retraso, resolución prevista). Sin id, analiza la '
             'incidencia operativa más grave (de `zona`, si se indica).')
def analizar_incidencia(incidencia_id, zona):
    incidencias = foto_actual()['incidencias']
    if not incidencia_id:
        operativas = [i for i in incidencias if i.operativa and en_zona(zona, i.zone)]
        if not operativas:
            return {'mensaje': 'No hay incidencias operativas activas' + (f' en la zona {zona}.' if zona else '.')}
        incidencia_id = min(operativas, key=lambda i: (-i.severity, -len(i.affected_trains))).id
    analisis = red.analizar_incidencia(incidencia_id)
    if not analisis:
        parecidas = [i.id for i in incidencias if incidencia_id.lower() in (i.id + i.title).lower()]
        if len(parecidas) != 1:
            return {'error': f"No encuentro la incidencia '{incidencia_id}'."}
        analisis = red.analizar_incidencia(parecidas[0])
    analisis['impact']['affected'] = analisis['impact']['affected'][:10]
    for p in analisis['procedures']:
        p['text'] = p['text'][:700]
    return analisis


@herramienta(LimiteZona, 'Alertas abiertas del agente centinela (retrasos anómalos, saltos de retraso, retrasos '
             'propagados, incidencias multiservicio, riesgo meteorológico) con explicación y procedimiento sugerido.')
def alertas_activas(limite, zona):
    alertas = [a for a in red.cache['alertas'] if en_zona(zona, a.zone)]
    return {'total': len(alertas), 'alertas': [a.model_dump(mode='json', exclude={'lat', 'lon'}) for a in alertas[:limite]]}


@herramienta(LimiteZona, 'Trenes con mayor probabilidad de alcanzar >=15 min de retraso en los próximos 30 min, '
             'con los factores que más pesan, y previsión de trenes retrasados por zona para la próxima hora.')
def predecir_retrasos(limite, zona):
    return {'modelo': red.modelo.estado, 'horizonte_min': 30, 'umbral_min': 15,
            'trenes': [p for p in red.cache['retrasos'] if en_zona(zona, p['zone'])][:limite],
            'prevision_zonas': [z for z in red.cache['prevision'] if en_zona(zona, z['zone'])][:8]}


@herramienta(LimiteSerie, 'Unidades de material rodante con mayor riesgo de avería/incidencia técnica '
             '(modelo bayesiano sobre su historial de saltos de retraso y averías reportadas).')
def predecir_averias(limite, serie):
    return {'metodo': 'Gamma-Poisson: eventos por hora de servicio encogidos hacia la tasa de la serie; '
                      'P = 1 - exp(-λ·4h). Evento = salto de retraso >= 8 min o avería reportada.',
            'unidades': [u for u in red.cache['averias'] if not serie or u['series'] == serie][:limite], 'series': red.cache['series'][:8]}


@herramienta(UnaUnidad, 'Seguimiento de una unidad de material rodante (p. ej. 103012): dónde está, en qué '
             'tren, eventos registrados y riesgo de avería.')
def seguimiento_unidad(unidad):
    detalle = red.unidad(unidad.strip().upper())
    if not detalle:
        return {'error': f'La unidad {unidad} no se ha observado todavía.'}
    detalle['events'] = detalle['events'][:15]
    return detalle


@herramienta(LimiteZona, 'Ranking de unidades y series de material rodante con más eventos (saltos de retraso '
             'y averías reportadas) en los últimos 14 días.')
def ranking_material(limite, zona):
    return {'unidades': [u for u in red.cache['unidades'] if en_zona(zona, u['last_zone'])][:limite], 'series': red.cache['series'][:10]}


@herramienta(LimiteZona, 'Zonas operativas con mayor incidencia ahora (índice compuesto de retraso, incidencias, '
             'eventos de material y % de trenes retrasados).')
def ranking_zonas(limite, zona):
    return {'zonas': [z for z in red.cache['zonas'] if en_zona(zona, z['zone'])][:limite]}


@herramienta(Consulta, 'Busca en la base documental (protocolos y manuales de actuación). Devuelve '
             'fragmentos con un `id` que DEBES citar como [fuente: id] al usar su contenido.')
def buscar_procedimientos(consulta):
    resultados = rag.buscar(consulta)
    metricas.RAG.labels('si' if resultados else 'no').inc()
    if not resultados:
        return {'resultados': [], 'nota': 'No hay documentación aplicable en la base de conocimiento.'}
    return {'resultados': resultados}


# Funciones para ejecutar las herramientas

def esquemas():
    """Devuelve las herramientas en el formato que pide la API de Claude."""
    lista = []
    for nombre, h in HERRAMIENTAS.items():
        esquema = h['argumentos'].model_json_schema()
        esquema.pop('title')
        for propiedad in esquema['properties'].values():
            propiedad.pop('title')
        lista.append({'name': nombre, 'description': h['descripcion'], 'input_schema': {**esquema, 'additionalProperties': False}})
    return lista


def ejecutar(nombre, argumentos):
    """Ejecuta la herramienta. Devuelve el resultado en JSON y si ha ido bien."""
    h = HERRAMIENTAS.get(nombre)
    if not h:
        metricas.apuntar_guardrail('tool', 'herramienta_no_permitida')
        return a_json({'error': f"Herramienta '{nombre}' no permitida."}), False
    try:
        resultado, ok = h['funcion'](**h['argumentos'].model_validate(argumentos).model_dump()), True
    except ValidationError as e:
        resultado, ok = {'error': 'argumentos inválidos', 'detalle': e.errors()[:3]}, False
    except Exception as e:
        resultado, ok = {'error': f'{type(e).__name__}: {e}'}, False
        metricas.apuntar_error(f'tool:{nombre}', str(e))
    metricas.apuntar_herramienta(nombre, ok)
    return a_json(resultado), ok


def a_json(resultado):
    """Convierte los datos a JSON. Si ocupa más de MAX_CARACTERES va recortando las listas más largas hasta que cabe."""
    texto = json.dumps(resultado, ensure_ascii=False, default=str)
    if len(texto) <= MAX_CARACTERES:
        return texto
    datos = {**json.loads(texto), 'truncado': True}
    while len(texto := json.dumps(datos, ensure_ascii=False)) > MAX_CARACTERES:
        largas = [x for x in listas(datos) if len(x) > 1]
        if not largas:
            break
        larga = max(largas, key=lambda x: len(json.dumps(x, ensure_ascii=False)))
        del larga[len(larga) * 3 // 4:]
    return texto


def listas(dato):
    """Busca todas las listas que hay dentro de un diccionario, es recursiva."""
    if isinstance(dato, dict):
        return [x for valor in dato.values() for x in listas(valor)]
    if isinstance(dato, list):
        return [dato] + [x for valor in dato for x in listas(valor)]
    return []
