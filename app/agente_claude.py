"""Agente con Claude. El modelo pide herramientas, las ejecutamos y le devolvemos el resultado hasta que tiene la respuesta."""

import time

import anthropic

from app import metricas
from app.config import cfg, usa_claude
from app.herramientas import esquemas
from app.prompts import PROMPT_AGENTE, PROMPT_CENTINELA

RECHAZO = 'No puedo ayudar con esa petición. Puedo consultar el estado de la red, incidencias y procedimientos.'
SIN_PASOS = ('He alcanzado el límite de pasos de razonamiento para esta consulta. '
             'Prueba a concretar más la pregunta (tren, zona o incidencia).')
SIN_TEXTO = 'No he podido redactar una respuesta. Prueba a reformular la pregunta.'

cliente = None
if usa_claude():
    cliente = anthropic.Anthropic(api_key=cfg.anthropic_api_key) if cfg.anthropic_api_key else anthropic.Anthropic()
    metricas.iniciar_a_cero(metricas.LLM, *[(cfg.llm_model, r) for r in ('end_turn', 'tool_use', 'max_tokens', 'error')])
    metricas.iniciar_a_cero(metricas.LLM_TOKENS, *[(cfg.llm_model, t) for t in ('input', 'output', 'cache_read', 'cache_write')])


def texto_de(respuesta):
    return ''.join(b.text for b in respuesta.content if b.type == 'text')


def llamar(mensajes):
    opciones = {
        'model': cfg.llm_model,
        'max_tokens': cfg.llm_max_tokens,
        'system': [{'type': 'text', 'text': PROMPT_AGENTE, 'cache_control': {'type': 'ephemeral'}}],
        'tools': esquemas(),
        'messages': mensajes,
        'output_config': {'effort': cfg.llm_effort},
    }
    t0 = time.perf_counter()
    try:
        # Si el modelo se niega a contestar, la API lo intenta con otro modelo
        if cfg.llm_enable_fallbacks:
            r = cliente.beta.messages.create(betas=['server-side-fallback-2026-07-01'], fallbacks='default', **opciones)
        else:
            r = cliente.messages.create(**opciones)
    except anthropic.APIError as e:
        metricas.apuntar_llm(cfg.llm_model, 'error', time.perf_counter() - t0)
        raise RuntimeError(f'Error de la API de Claude: {e}') from e
    uso = {'input': r.usage.input_tokens or 0, 'output': r.usage.output_tokens or 0,
           'cache_read': r.usage.cache_read_input_tokens or 0, 'cache_write': r.usage.cache_creation_input_tokens or 0}
    metricas.apuntar_llm(r.model, r.stop_reason or 'ok', time.perf_counter() - t0, uso)
    return r, uso


def responder(pregunta, historial, usar):
    """Contesta a la pregunta. La función usar(nombre, argumentos) ejecuta una herramienta y devuelve el texto y si ha ido bien."""
    mensajes = [*historial, {'role': 'user', 'content': pregunta}]
    total = {'input': 0, 'output': 0, 'cache_read': 0, 'cache_write': 0}
    modelo, texto = cfg.llm_model, SIN_PASOS
    for _ in range(cfg.agent_max_iterations):
        r, uso = llamar(mensajes)
        modelo = r.model
        total = {tipo: total[tipo] + uso[tipo] for tipo in total}
        if r.stop_reason == 'refusal':
            metricas.apuntar_guardrail('salida', 'rechazo_modelo')
            texto = RECHAZO
            break
        pedidas = [b for b in r.content if b.type == 'tool_use']
        if r.stop_reason == 'pause_turn':
            mensajes.append({'role': 'assistant', 'content': r.content})
        elif r.stop_reason == 'tool_use' and pedidas:
            resultados = []
            for p in pedidas:
                salida, ok = usar(p.name, p.input)
                resultados.append({'type': 'tool_result', 'tool_use_id': p.id, 'content': salida, 'is_error': not ok})
            mensajes += [{'role': 'assistant', 'content': r.content}, {'role': 'user', 'content': resultados}]
        else:
            texto = texto_de(r)
            if r.stop_reason == 'max_tokens':
                texto += '\n\n(Respuesta truncada por longitud.)'
            break
    else:
        metricas.apuntar_guardrail('agente', 'max_iteraciones')
    return {'answer': texto.strip() or SIN_TEXTO, 'model': modelo, 'usage': total}


def resumir_alertas(alertas):
    """Resume las alertas para el centinela, solo se usa si SENTINEL_USE_LLM=true."""
    lineas = '\n'.join(f'- [{a.kind} sev{a.severity}] {a.title}. {a.explanation or a.detail}' for a in alertas)
    t0 = time.perf_counter()
    r = cliente.messages.create(model=cfg.llm_model, max_tokens=1024, output_config={'effort': 'low'}, system=PROMPT_CENTINELA,
                                messages=[{'role': 'user', 'content': lineas}])
    metricas.apuntar_llm(r.model, 'centinela', time.perf_counter() - t0, {'input': r.usage.input_tokens, 'output': r.usage.output_tokens})
    return '' if r.stop_reason == 'refusal' else texto_de(r).strip()
