"""Agente centinela. Ordena las alertas de cada ciclo y explica las más importantes con su causa, impacto y procedimiento."""

from app import impacto, rag

# Lo que buscamos en los procedimientos según el tipo de alerta
BUSQUEDAS = {
    'retraso_anomalo': 'retraso anómalo de un tren umbrales actuación comunicación viajeros',
    'salto_retraso': 'avería de material rodante tren detenido actuación',
    'retraso_propagado': 'retrasos propagados regulación de la circulación varios trenes',
    'incidencia_multiservicio': 'incidencia infraestructura afecta a varios servicios plan alternativo',
    'riesgo_meteo': 'meteorología adversa aviso naranja rojo limitación de velocidad',
}
BUSQUEDAS_CAUSA = {
    'atropello': 'arrollamiento persona en la vía protocolo',
    'robo_cable': 'robo de cable señalización degradada',
    'averia_infra': 'avería de infraestructura catenaria señalización desvío',
    'averia_tren': 'avería de material rodante evacuación transbordo',
    'meteo': 'meteorología adversa',
    'obras': 'obras programadas servicio alternativo',
}
PRIORIDAD = {'incidencia_multiservicio': 5, 'retraso_propagado': 4, 'riesgo_meteo': 3, 'salto_retraso': 2, 'retraso_anomalo': 1}


def ordenar(alertas):
    return sorted(alertas, key=lambda a: (-a.severity, -PRIORIDAD.get(a.kind, 0), -len(a.trains)))


def explicar_alertas(alertas, foto, bd, perfiles, previas):
    alertas = ordenar(alertas)
    incidencias = {f'inc:{i.id}': i for i in foto['incidencias']}
    for a in alertas[:12]:
        busqueda = BUSQUEDAS.get(a.kind, a.title)
        inc = incidencias.get(a.id)
        if inc:
            busqueda = BUSQUEDAS_CAUSA.get(inc.cause, busqueda)
            causa = impacto.explicar(inc, foto, bd)
            estimacion = impacto.estimar(perfiles, inc, foto['trenes'], foto['ts'], previas)
            total = estimacion['summary']
            a.explanation = (f"Causa probable: {causa['probable_cause_label']} (confianza {causa['confidence']}). "
                             f"Impacto estimado: {total['trains_at_risk']} trenes en riesgo, ~{total['delay_minutes_total']} min de retraso acumulado; "
                             f'{impacto.texto_fin(estimacion)}.')
        for h in rag.buscar(busqueda, k=1):
            a.recommended_procedure = f"{h['doc_title']} › {h['section']} [fuente: {h['id']}]"
    return alertas
