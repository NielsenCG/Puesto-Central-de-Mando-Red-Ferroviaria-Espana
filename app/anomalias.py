"""Busca retrasos que no son normales y crea las alertas."""

from collections import Counter
from datetime import datetime
from statistics import median

from app.modelos import Alerta
from app.utiles import distancia_km

RADIO_GRUPO_KM = 35


def retrasos_anomalos(trenes):
    """Compara el retraso de cada tren con los de su mismo producto usando la mediana y la MAD. Devuelve una lista de (tren, z)."""
    grupos = {}
    for t in trenes:
        grupos.setdefault(t.group, []).append(t)
    raros = []
    for grupo in grupos.values():
        # Si hay menos de 5 trenes no podemos comparar
        if len(grupo) < 5:
            raros += [(t, 0.0) for t in grupo if t.delay_min >= 30]
            continue
        mediana = median(t.delay_min for t in grupo)
        mad = max(median(abs(t.delay_min - mediana) for t in grupo), 1)
        for t in grupo:
            z = 0.6745 * (t.delay_min - mediana) / mad
            if z >= 3.5 and t.delay_min >= 15:
                raros.append((t, round(z, 2)))
    return sorted(raros, key=lambda x: -x[0].delay_min)


def saltos_de_retraso(previas, trenes, ahora):
    """Busca los trenes que han ganado 8 minutos o más de retraso. Devuelve una lista de (tren, minutos ganados, intervalo)."""
    saltos = []
    for t in trenes:
        previa = previas.get(t.train_id)
        if not previa:
            continue
        intervalo = (ahora - datetime.fromisoformat(previa['ts'])).total_seconds() / 60
        ganado = t.delay_min - (previa['delay'] or 0)
        if 1 <= intervalo <= 20 and ganado >= 8:
            saltos.append((t, ganado, round(intervalo, 1)))
    return saltos


def grupos_de_retraso(trenes):
    """Agrupa los trenes con 10 minutos o más de retraso que están a menos de 35 km. Solo cuentan los grupos de 3 o más."""
    orden = {t.train_id: n for n, t in enumerate(trenes)}
    pendientes = {t.train_id: t for t in trenes if t.delay_min >= 10}
    grupos = []
    while pendientes:
        grupo = [pendientes.pop(next(iter(pendientes)))]
        # La lista crece mientras la recorremos, así se añaden también los vecinos de los vecinos
        for t in grupo:
            for p in list(pendientes.values()):
                if distancia_km(t.lat, t.lon, p.lat, p.lon) <= RADIO_GRUPO_KM:
                    grupo.append(pendientes.pop(p.train_id))
        if len(grupo) >= 3:
            grupos.append(sorted(grupo, key=lambda t: orden[t.train_id]))
    return sorted(grupos, key=len, reverse=True)


def clasificar_retrasos(trenes):
    """Si el tren está en un grupo de trenes retrasados el retraso es 'propagado' y si no 'puntual'."""
    en_grupo = {t.train_id for g in grupos_de_retraso(trenes) for t in g}
    return {t.train_id: 'propagado' if t.train_id in en_grupo else 'puntual' for t in trenes if t.delay_min >= 5}


def trenes_cerca(inc, trenes, radio):
    if inc.lat is None:
        return []
    return [t for t in trenes if distancia_km(inc.lat, inc.lon, t.lat, t.lon) <= radio]


def detectar_alertas(trenes, incidencias, meteo, saltos, ahora):
    hora = ahora.strftime('%Y%m%d%H')
    alertas = []
    grupos = grupos_de_retraso(trenes)[:8]
    en_grupo = {t.train_id for g in grupos for t in g}

    for t, z in retrasos_anomalos(trenes)[:25]:
        if t.train_id in en_grupo and t.delay_min < 45:
            # Ya aparece en la alerta de retraso propagado
            continue
        alertas.append(Alerta(
            id=f'outlier:{t.train_id}:{hora}', ts=ahora, kind='retraso_anomalo', severity=3 if t.delay_min >= 45 else 2,
            title=f"{t.product} {t.train_id} acumula {t.delay_min} min ({t.origin or '?'} → {t.destination or '?'})",
            detail=f"z robusto={z} frente a su grupo '{t.group}'. Próxima parada: {t.next_station or '?'}",
            zone=t.zone, trains=[t.train_id], lat=t.lat, lon=t.lon))

    for t, ganado, intervalo in saltos:
        cuando = f'en {intervalo:g} min' if intervalo else 'de golpe (aviso de la fuente)'
        alertas.append(Alerta(
            id=f'jump:{t.train_id}:{hora}', ts=ahora, kind='salto_retraso', severity=3 if ganado >= 20 else 2,
            title=f'{t.product} {t.train_id} gana {ganado} min {cuando}',
            detail=f"Posible incidencia técnica o de circulación. Unidades: {', '.join(t.units) or 'sin unidad publicada'}",
            zone=t.zone, trains=[t.train_id], lat=t.lat, lon=t.lon))

    por_zona = Counter()
    for g in grupos:
        zona = Counter(t.zone for t in g).most_common(1)[0][0]
        lat = sum(t.lat for t in g) / len(g)
        lon = sum(t.lon for t in g) / len(g)
        media = sum(t.delay_min for t in g) / len(g)
        origen = 'Sin incidencia publicada cerca.'
        for i in incidencias:
            if i.operativa and i.lat is not None and distancia_km(lat, lon, i.lat, i.lon) <= RADIO_GRUPO_KM + i.radio_km:
                origen = f'Posible origen: {i.title[:90]}'
                break
        peores = ', '.join(f'{t.train_id} (+{t.delay_min})' for t in sorted(g, key=lambda t: -t.delay_min)[:4])
        por_zona[zona] += 1
        # Si hay más de un grupo en la misma zona se numeran para que no tengan el mismo id
        sufijo = f'-{por_zona[zona]}' if por_zona[zona] > 1 else ''
        alertas.append(Alerta(
            id=f'cluster:{zona}{sufijo}:{hora}', ts=ahora, kind='retraso_propagado', severity=3 if len(g) >= 6 or media >= 30 else 2,
            title=f'Retraso propagado en {zona}: {len(g)} trenes, media {media:.0f} min',
            detail=f'Retrasos concentrados geográficamente. Más afectados: {peores}. {origen}',
            zone=zona, trains=[t.train_id for t in g], lat=lat, lon=lon))

    for i in incidencias:
        if not i.operativa or i.severity < 2:
            continue
        afectados = {t.train_id for t in trenes_cerca(i, trenes, i.radio_km)} | set(i.affected_trains)
        if len(i.lines) >= 2 or len(afectados) >= 3 or i.severity >= 3:
            alertas.append(Alerta(
                id=f'inc:{i.id}', ts=ahora, kind='incidencia_multiservicio', severity=i.severity,
                title=f'{i.title[:90]} · ' + (f'{len(afectados)} trenes en el área' if afectados else 'grave'),
                detail=f"Causa clasificada: {i.cause}. Líneas: {', '.join(i.lines) or 'n/d'}",
                zone=i.zone, trains=sorted(afectados)[:30], lat=i.lat, lon=i.lon))

    trenes_zona = Counter(t.zone for t in trenes)
    for w in meteo:
        if w.level >= 2 and trenes_zona[w.zone]:
            alertas.append(Alerta(
                id=f'meteo:{w.id}', ts=ahora, kind='riesgo_meteo', severity=w.level,
                title=f"Aviso {'rojo' if w.level >= 3 else 'naranja'} por {w.kind} en {w.area}",
                detail=f'{trenes_zona[w.zone]} trenes circulando en la zona {w.zone}. {w.description[:150]}', zone=w.zone))
    return alertas
