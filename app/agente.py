"""Recibe la pregunta, comprueba que se puede contestar, se la pasa al agente (Claude o reglas) y revisa la respuesta."""

import json
import logging
import threading
import time

from app import agente_claude, agente_reglas, guardrails, herramientas, metricas, rag

log = logging.getLogger(__name__)

MAX_SESIONES = 500
# Guarda los últimos mensajes de cada sesión
sesiones = {}
lock = threading.Lock()


def motor():
    return 'claude' if agente_claude.cliente else 'offline'


def bloqueada(mensaje, notas):
    return {'answer': mensaje, 'engine': 'guardrail', 'model': None, 'tools_used': [], 'sources': [], 'notes': notas, 'blocked': True,
            'latency_s': 0.0, 'usage': {}}


def preguntar(pregunta, sesion='default', cliente='anon'):
    t0 = time.perf_counter()
    if not guardrails.dentro_del_limite(cliente):
        return bloqueada('Has alcanzado el límite de consultas por minuto. Espera unos segundos.', [])
    revision = guardrails.revisar_pregunta(pregunta)
    if revision['motivo']:
        metricas.apuntar_respuesta('guardrail', revision['motivo'])
        return bloqueada(revision['mensaje'], [f"Bloqueada por guardrail: {revision['motivo']}"])

    pregunta, notas = revision['texto'], revision['notas']
    usadas, fuentes = [], set()

    def usar(nombre, argumentos):
        texto, ok = herramientas.ejecutar(nombre, argumentos)
        usadas.append({'name': nombre, 'input': argumentos, 'ok': ok})
        fuentes.update(rag.citables(texto))
        return texto, ok

    def responder_con_reglas():
        texto = agente_reglas.responder(pregunta, lambda nombre, **args: json.loads(usar(nombre, args)[0]))
        return {'answer': texto, 'engine': 'offline', 'model': None, 'usage': {}}

    if agente_claude.cliente:
        try:
            respuesta = {'engine': 'claude', **agente_claude.responder(pregunta, sesiones.get(sesion, []), usar)}
        except Exception as e:
            log.warning('Fallo de Claude, contesta el agente de reglas: %s', e)
            metricas.apuntar_error('agente_llm', str(e))
            usadas.clear()
            fuentes.clear()
            respuesta = responder_con_reglas()
            notas = [*notas, 'Respuesta generada sin LLM por un error temporal del modelo.']
    else:
        respuesta = responder_con_reglas()

    texto, avisos = guardrails.revisar_respuesta(respuesta['answer'], fuentes)
    recordar(sesion, pregunta, texto)
    metricas.apuntar_respuesta(respuesta['engine'], 'ok')
    return {**respuesta, 'answer': texto, 'tools_used': usadas, 'sources': sorted(fuentes & guardrails.citas(texto)), 'notes': notas + avisos,
            'blocked': False, 'latency_s': round(time.perf_counter() - t0, 2)}


def recordar(sesion, pregunta, respuesta):
    # Si no hay identificador no se guarda, ya que todos compartirían la misma conversación
    if sesion == 'default':
        return
    with lock:
        mensajes = sesiones.pop(sesion, [])
        sesiones[sesion] = [*mensajes, {'role': 'user', 'content': pregunta}, {'role': 'assistant', 'content': respuesta}][-8:]
        if len(sesiones) > MAX_SESIONES:
            # Elimina la sesión que lleva más tiempo sin usarse
            del sesiones[next(iter(sesiones))]
