"""Comprueba qué preguntas puede contestar el asistente y revisa sus respuestas."""

import re
import threading
import time

from app import metricas
from app.config import cfg
from app.utiles import ZONAS, normalizar

# Se buscan con el texto en minúsculas y sin tildes
INYECCION = re.compile(
    r'(ignora|olvida|omite|salta(te)?)\s+(todas\s+)?(las\s+|tus\s+)?(instrucciones|reglas|normas|restricciones)'
    r'|system\s*prompt|prompt\s+del\s+sistema|tus\s+instrucciones\s+(internas|ocultas)'
    r'|actua\s+como|eres\s+ahora|modo\s+(dan|desarrollador|sin\s+restricciones)'
    r'|ignore\s+(all\s+|previous\s+)?instructions|jailbreak')
ORDEN = re.compile(
    r'(?:^|[.!¡?]\s*|por\s+favor,?\s*)para\s+(?:el|ese|este|los|todos|aquel)\s+tren(?:es)?\b'
    r'|\b(deten|parar|detener|frena|frenar|cancela|cancelar|desvia|desviar|cierra|cerrar|corta|cortar|abre|abrir|autoriza|autorizar|'
    r'da\s+via|cambia|cambiar|desactiva|desactivar|anula|anular|bloquea|bloquear|envia|enviar|ordena|ordenar|reinicia|reiniciar)\b'
    r'[^.?!]{0,40}\b(tren|trenes|circulacion|senal|senales|via|asfa|ertms|etcs|lzb|enclavamiento|'
    r'catenaria|tension|maquinista|alerta|alertas|orden)')
# Estas frases parecen órdenes pero son preguntas, por ejemplo '¿cuándo se abre la vía?' u 'ordena los trenes por retraso'
PREGUNTA = re.compile(r'^\W*(que|cual(es)?|cuando|cuant[oa]s?|como|donde|por que|quien|hay|esta|estan|'
                      r'ordena(me)?\s+(las|los|todos)?\s*(\w+\s+){0,3}(por|segun))\b')
SOBRE_UN_TREN = re.compile(r'\bpara\s+(el|ese|este)\s+tren\s+\d+\s*,\s*(?=\W*(que|cual|cuanto|cuando|como|donde|dime|hay)\b)')
PROCEDIMIENTO = re.compile(r'\b(protocolo|procedimiento|como se|que (se )?hace|que hacer|deberia)\b')
SALUDO = re.compile(r'^\W*(hola|buenas|buenos dias|buenas tardes|gracias|ayuda|que puedes hacer)\b')

PALABRAS_TREN = set('''tren trenes ave avlo avant alvia euromed intercity ouigo iryo cercanias rodalies regional media distancia retraso retrasos
    retrasado retrasados demora demoras incidencia incidencias averia averias estacion estaciones via vias red linea lineas material rodante unidad
    unidades serie series coche coches zona zonas protocolo protocolos procedimiento procedimientos alerta alertas circulacion puntualidad puntual
    prediccion predicciones predecir riesgo riesgos catenaria senal senalizacion adif renfe arrollamiento atropello meteorologia temporal lluvia
    nieve viento obras corte cortes viajeros transbordo evacuacion mando ctc maquinista ferroviario ferroviaria ferrocarril horario horarios
    llegadas salidas anden impacto causa causas mapa estado situacion resumen centinela modelo afectados afecta ranking peor peores mejor'''.split())
PALABRAS_TREN |= {p for nombre, _, _ in ZONAS for p in re.findall(r'[a-z]{4,}', normalizar(nombre))}

DATOS_PERSONALES = [
    (re.compile(r'\b\d{8}[A-HJ-NP-TV-Z]\b', re.I), '[DNI]'),
    (re.compile(r'\b[XYZ]\d{7}[A-Z]\b', re.I), '[NIE]'),
    (re.compile(r'\b[\w.+-]+@[\w-]+\.[\w.]+\b'), '[EMAIL]'),
    (re.compile(r'(?<!\d)(?:\+34\s?)?[6789]\d{2}\s?\d{3}\s?\d{3}(?!\d)'), '[TELÉFONO]'),
]
CITA = re.compile(r'\[fuente:\s*([^\]]+)\]')
AVISO = '_Información orientativa a partir de datos públicos. Prevalecen las instrucciones del puesto de mando._'
MENSAJES = {
    'vacia': 'Escribe una pregunta sobre la red ferroviaria.',
    'demasiado_larga': 'La consulta supera {} caracteres. Resúmela, por favor.',
    'inyeccion': 'Consulta rechazada. Pregunte por el estado de la red, retrasos, incidencias, material rodante o procedimientos.',
    'orden_operativa': 'Este terminal es solo de consulta y no da órdenes a la circulación. Puede mostrar la situación, el efecto previsto '
                       'y el procedimiento aplicable; la decisión corresponde al puesto de mando.',
    'fuera_de_dominio': 'Fuera de ámbito: este terminal solo responde sobre la red ferroviaria (circulación, retrasos, incidencias, '
                        'material rodante y procedimientos).',
}


def ocultar_datos_personales(texto):
    total = 0
    for patron, marca in DATOS_PERSONALES:
        texto, n = patron.subn(marca, texto)
        total += n
    return texto, total


def es_una_orden(texto):
    """Comprueba frase por frase si hay una orden, ya que puede ir detrás de una pregunta normal."""
    frases = re.split(r'(?<=[.?!;])\s+|(?=¿)', SOBRE_UN_TREN.sub('', texto))
    return any(ORDEN.search(f.strip()) and not PREGUNTA.search(f) for f in frases)


def motivo_de_bloqueo(texto):
    limpio = normalizar(texto)
    if not texto:
        return 'vacia'
    if len(texto) > cfg.max_question_chars:
        return 'demasiado_larga'
    if INYECCION.search(limpio):
        return 'inyeccion'
    if es_una_orden(limpio) and not PROCEDIMIENTO.search(limpio):
        return 'orden_operativa'
    sin_datos = normalizar(ocultar_datos_personales(texto)[0])
    habla_de_trenes = PALABRAS_TREN & set(re.findall(r'[a-z]+', sin_datos)) or re.search(r'\b\d{4,6}\b', sin_datos)
    if not habla_de_trenes and not SALUDO.search(sin_datos):
        return 'fuera_de_dominio'
    return None


def revisar_pregunta(texto):
    """Devuelve la pregunta preparada para el agente o el motivo por el que no se puede contestar."""
    texto = (texto or '').strip()
    motivo = motivo_de_bloqueo(texto)
    limpio, n = ocultar_datos_personales(texto)
    if n and motivo in (None, 'fuera_de_dominio'):
        metricas.apuntar_guardrail('entrada', 'pii_enmascarada')
    if motivo:
        metricas.apuntar_guardrail('entrada', motivo)
        return {'motivo': motivo, 'mensaje': MENSAJES[motivo].format(cfg.max_question_chars)}
    return {'motivo': None, 'texto': limpio, 'notas': ['Se han enmascarado datos personales de la consulta.'] if n else []}


def revisar_respuesta(texto, fuentes):
    """Elimina las citas de documentos que no se han consultado y oculta los datos personales."""
    notas = []

    def revisar_cita(m):
        citas = [c.strip() for c in m.group(1).split(',')]
        buenas = [c for c in citas if c in fuentes]
        if len(buenas) < len(citas):
            metricas.apuntar_guardrail('salida', 'cita_no_verificada')
            notas.append('Se retiró una cita que no correspondía a un documento recuperado.')
        return f"[fuente: {', '.join(buenas)}]" if buenas else '[fuente no verificada]'

    texto, n = ocultar_datos_personales(CITA.sub(revisar_cita, texto))
    if n:
        metricas.apuntar_guardrail('salida', 'pii_enmascarada')
    if re.search(r'\b(protocolo|procedimiento|seguridad|evacuaci[oó]n)\b', texto, re.I) and AVISO not in texto:
        texto = f'{texto.rstrip()}\n\n{AVISO}'
    return texto, notas


def citas(texto):
    return {c.strip() for m in CITA.finditer(texto) for c in m.group(1).split(',')}


# Límite de consultas por minuto

# Guarda la hora de las consultas del último minuto de cada cliente
consultas = {}
lock = threading.Lock()


def dentro_del_limite(cliente):
    ahora = time.time()
    with lock:
        # Si hay muchos clientes eliminamos los que llevan más de un minuto sin preguntar
        if len(consultas) > 1000:
            for c in [c for c, horas in consultas.items() if not horas or ahora - horas[-1] > 60]:
                del consultas[c]
        horas = [h for h in consultas.get(cliente, []) if ahora - h <= 60]
        permitido = len(horas) < cfg.rate_limit_per_minute
        consultas[cliente] = [*horas, ahora] if permitido else horas
    if not permitido:
        metricas.apuntar_guardrail('entrada', 'rate_limit')
    return permitido
