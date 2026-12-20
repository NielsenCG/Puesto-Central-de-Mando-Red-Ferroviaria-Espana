"""Guarda el estado de la red. En cada ciclo descarga los datos, los limpia, los guarda, los analiza y crea las alertas."""

import logging
import re
import threading
import time
from datetime import UTC, datetime, timedelta

from app import anomalias, centinela, fuentes, impacto, metricas, prediccion, rag, rankings
from app.bd import BD
from app.config import cfg
from app.limpieza import flota_sin_repetidos, limpiar_todo
from app.simulador import Simulador

log = logging.getLogger(__name__)

CICLOS_REENTRENAR = 30
# Si estamos en demo porque fallaron las APIs, las volvemos a probar cada 5 ciclos
CICLOS_REINTENTO = 5
# Si falla la fuente de incidencias o meteorología usamos los últimos datos durante este tiempo
MINUTOS_MANTENER = 30


def ruta_bd(modo):
    """Devuelve la ruta de la base de datos. El modo demo usa otra distinta, que se borra al arrancar, para no mezclar los datos."""
    ruta = cfg.db_path
    if modo != 'demo' or str(ruta) == ':memory:':
        return ruta
    demo = ruta.with_name(f'{ruta.stem}_demo{ruta.suffix}')
    try:
        for final in ('', '-wal', '-shm'):
            demo.with_name(demo.name + final).unlink(missing_ok=True)
    # Salta este error si la aplicación está abierta dos veces
    except PermissionError:
        log.warning('%s está en uso por otra ejecución; el simulador trabajará en memoria.', demo.name)
        return ':memory:'
    return demo


def hay_trenes(crudo):
    return crudo['radar_fleet'] is not None or crudo['trenalia_trains'] is not None


class Red:
    def __init__(self):
        self.lock = threading.RLock()
        self.foto = None  # últimos datos limpios
        self.previas = {}  # trenes del ciclo anterior
        self.ciclos = 0
        self.listo = False
        self.segundos_ciclo = 0.0
        self.sim = None
        self.demo_por_fallo = False
        self.bases_viejas = []
        self.cache = {'tipos': {}, 'alertas': [], 'retrasos': [], 'averias': [], 'prevision': [], 'unidades': [], 'series': [], 'zonas': [],
                      'productos': [], 'causas': []}
        self.posiciones = {'seq': 0, 'ts': None, 'interval_s': cfg.positions_interval_s, 'trains': []}
        # Función que resume las alertas con Claude, solo si SENTINEL_USE_LLM=true
        self.resumir = None
        self.resumen_alertas = None
        self.alertas_resumidas = ()
        self.empezar_en_modo(cfg.data_mode)

    def empezar_en_modo(self, modo):
        self.modo = modo
        self.bd = BD(ruta_bd(modo))
        self.averias_apuntadas = self.bd.averias_ya_apuntadas()
        self.modelo = prediccion.ModeloRetrasos()
        self.perfiles = impacto.perfiles_base()
        self.ultimo_bueno = {}
        self.toca_entrenar = True

    def cambiar_modo(self, modo):
        # No la cerramos todavía porque puede haber una petición usándola
        self.bases_viejas.append(self.bd)
        self.empezar_en_modo(modo)

    @property
    def intervalo(self):
        return cfg.poll_interval_s if self.modo == 'live' else 300

    # Funciones para obtener los datos

    def generar_historico(self):
        """Simula las horas anteriores para que los rankings y los modelos tengan datos al empezar."""
        ahora = datetime.now(UTC)
        self.sim = Simulador(cfg.demo_seed, ahora - timedelta(hours=cfg.demo_history_hours))
        n = 0
        while self.sim.ahora < ahora - timedelta(minutes=5):
            self.sim.avanzar(5)
            self.ciclo(self.sim.datos(), self.sim.ahora, entrenar=False)
            n += 1
        self.entrenar()
        self.listo = True
        return n

    def obtener_datos(self):
        if self.modo == 'demo' and not (self.demo_por_fallo and self.ciclos % CICLOS_REINTENTO == 0):
            return self.datos_simulados()
        crudo = fuentes.descargar_todo()
        if hay_trenes(crudo):
            if self.modo == 'demo':
                log.info('Las APIs públicas vuelven a responder; se pasa a datos reales.')
                self.demo_por_fallo = False
                self.cambiar_modo('live')
            return crudo, datetime.now(UTC)
        if self.modo == 'demo':
            return self.datos_simulados()
        if self.foto is None and cfg.fallback_to_demo:
            log.warning('APIs públicas no disponibles; se activa el simulador (modo demo).')
            self.demo_por_fallo = True
            self.cambiar_modo('demo')
            self.generar_historico()
            return self.sim.datos(), self.sim.ahora
        raise RuntimeError(f"Sin datos de trenes: {crudo['errors']}")

    def datos_simulados(self):
        minutos = (datetime.now(UTC) - self.sim.ahora).total_seconds() / 60
        self.sim.avanzar(max(0.05, minutos))
        return self.sim.datos(), self.sim.ahora

    def mantener_si_falla(self, foto):
        """Si una fuente no responde usamos sus últimos datos, ya que las incidencias pueden seguir abiertas."""
        for campo, fuente in (('incidencias', 'trenalia_incidents'), ('meteo', 'trenalia_risks')):
            if foto['fuentes'][fuente]['ok']:
                self.ultimo_bueno[campo] = (foto['ts'], foto[campo])
            elif campo in self.ultimo_bueno:
                ts, datos = self.ultimo_bueno[campo]
                if foto['ts'] - ts <= timedelta(minutes=MINUTOS_MANTENER):
                    foto[campo] = datos

    # Ciclo completo

    def ciclo(self, crudo=None, ahora=None, entrenar=True):
        t0 = time.perf_counter()
        if crudo is None:
            crudo, ahora = self.obtener_datos()
        foto = limpiar_todo(crudo, ahora, self.modo)
        ahora = foto['ts']
        self.mantener_si_falla(foto)

        with self.lock:
            previas = self.bd.ultimas_posiciones(ahora)
            saltos = self.buscar_saltos(foto, previas)
            self.bd.guardar_eventos(ahora, self.eventos_de_unidades(foto, saltos))
            self.bd.guardar_ciclo(ahora, self.modo, foto['trenes'], foto['incidencias'])
            alertas = anomalias.detectar_alertas(foto['trenes'], foto['incidencias'], foto['meteo'], saltos, ahora)
            alertas = centinela.explicar_alertas(alertas, foto, self.bd, self.perfiles, previas)
            self.resumir_con_claude(alertas)
            self.bd.guardar_alertas(alertas)
            self.bd.cerrar_alertas({a.id for a in alertas}, ahora - timedelta(minutes=30))

            self.previas = previas
            self.foto = foto
            self.publicar_posiciones(ahora, {})
            self.ciclos += 1
            self.analizar()
            if self.modo == 'live':
                self.listo = True
            if self.ciclos % 120 == 1:
                self.bd.purgar(cfg.history_retention_days, ahora)

        r = self.resumen()
        metricas.apuntar_red(ahora.timestamp(), trains=r['trains'], delayed=r['delayed_5'], median_delay=float(r['median_delay']),
                             incidents=r['incidents_active'], alerts=r['alerts_open'])
        self.segundos_ciclo = round(time.perf_counter() - t0, 3)
        metricas.apuntar_ingesta('ciclo_completo', True, self.segundos_ciclo, r['trains'])
        # Entrenamos al final porque con mucho histórico puede tardar varios segundos
        if entrenar and (self.toca_entrenar or self.ciclos % CICLOS_REENTRENAR == 0):
            self.entrenar()
        while self.bases_viejas and self.ciclos % 2 == 0:
            self.bases_viejas.pop().cerrar()

    def buscar_saltos(self, foto, previas):
        """Busca los saltos comparando con el ciclo anterior y añade los de Trenalia, que repite el mismo aviso varios ciclos."""
        saltos = anomalias.saltos_de_retraso(previas, foto['trenes'], foto['ts'])
        vistos = {s[0].train_id for s in saltos} | self.bd.trenes_con_salto(foto['ts'] - timedelta(minutes=60))
        trenes = {t.train_id: t for t in foto['trenes']}
        for a in foto['alertas_externas']:
            for codigo in a.trains if a.kind == 'salto_retraso' else []:
                if codigo in trenes and codigo not in vistos:
                    # El detalle es como '+12 min en 5 min'
                    ganado = re.match(r'\+(\d+)', a.detail)
                    saltos.append((trenes[codigo], int(ganado.group(1)) if ganado else 10, 0))
                    vistos.add(codigo)
        return saltos

    def eventos_de_unidades(self, foto, saltos):
        eventos = [(u, t, 'salto_retraso', ganado, f'+{ganado} min') for t, ganado, _ in saltos for u in t.units]
        trenes = {t.train_id: t for t in foto['trenes']}
        for i in foto['incidencias']:
            if i.cause != 'averia_tren' or i.id in self.averias_apuntadas:
                continue
            self.averias_apuntadas.add(i.id)
            # Busca el tren que aparece en el texto y si no hay ninguno usa los del aviso, siempre que sean uno o dos
            averiados = [c for c in trenes if len(c) >= 4 and c in i.text] or (i.affected_trains if len(i.affected_trains) <= 2 else [])
            for t in [trenes[c] for c in averiados if c in trenes]:
                eventos += [(u, t, 'averia_reportada', 0, i.id) for u in t.units]
        return eventos

    def resumir_con_claude(self, alertas):
        principales = tuple(a.id for a in alertas[:5])
        if not self.resumir or not alertas or principales == self.alertas_resumidas:
            return
        self.alertas_resumidas = principales
        try:
            self.resumen_alertas = self.resumir(alertas[:5])
        # Si falla Claude el ciclo continúa
        except Exception as e:
            log.warning('Resumen de alertas no disponible: %s', e)

    def analizar(self):
        foto, ahora = self.foto, self.foto['ts']
        trenes, incidencias = foto['trenes'], foto['incidencias']
        self.cache = {
            'tipos': anomalias.clasificar_retrasos(trenes),
            'alertas': self.bd.alertas(),
            'retrasos': prediccion.predecir_retrasos(self.modelo, foto, self.previas, self.bd.eventos_por_unidad(ahora), ahora),
            'averias': prediccion.riesgo_averias(self.bd, self.intervalo, ahora),
            'prevision': prediccion.prevision_zonas(self.bd, trenes, incidencias, ahora),
            'unidades': rankings.ranking_unidades(self.bd, self.intervalo, ahora),
            'series': rankings.ranking_series(self.bd, self.intervalo, ahora),
            'zonas': rankings.ranking_zonas(trenes, incidencias, self.bd, ahora),
            'productos': rankings.puntualidad(trenes),
            'causas': rankings.causas(incidencias),
        }

    def entrenar(self):
        self.toca_entrenar = False
        ahora = self.foto['ts'] if self.foto else datetime.now(UTC)
        try:
            self.modelo.entrenar(*prediccion.ejemplos(self.bd, ahora))
            impacto.calibrar(self.perfiles, self.bd, ahora)
        except Exception as e:
            log.exception('Fallo al reentrenar: %s', e)
            metricas.apuntar_error('reentrenamiento', str(e))

    # Posiciones para el mapa

    def refrescar_posiciones(self):
        """Mueve los trenes del mapa entre un ciclo y otro, sin analizar ni guardar nada. Devuelve True si ha cambiado algo."""
        if self.foto is None or not self.listo:
            return False
        ahora = datetime.now(UTC)
        if self.modo == 'demo':
            nuevas = self.sim.posiciones(ahora)
        else:
            t0 = time.perf_counter()
            try:
                flota = fuentes.descargar_flota()
            except RuntimeError as e:
                metricas.apuntar_ingesta('posiciones', False, time.perf_counter() - t0, error=str(e))
                return False
            nuevas = {c: (float(t['latitude']), float(t['longitude'])) for c, t in flota_sin_repetidos(flota).items()}
            metricas.apuntar_ingesta('posiciones', True, time.perf_counter() - t0, len(nuevas))
        with self.lock:
            return self.publicar_posiciones(ahora, nuevas)

    def publicar_posiciones(self, ts, nuevas):
        """Publica las posiciones, cada tren es [id, lat, lon, retraso, grupo]. Si no se ha movido ninguno no hace nada."""
        trenes = []
        for t in self.foto['trenes']:
            lat, lon = nuevas.get(t.train_id, (t.lat, t.lon))
            trenes.append([t.train_id, round(lat, 5), round(lon, 5), t.delay_min, t.group])
        if trenes == self.posiciones['trains']:
            return False
        self.posiciones = {'seq': self.posiciones['seq'] + 1, 'ts': ts.isoformat(timespec='seconds'),
                           'interval_s': cfg.positions_interval_s, 'trains': trenes}
        return True

    # Consultas

    def resumen(self):
        foto = self.foto
        if foto is None:
            return {'ready': False}
        retrasos = sorted(t.delay_min for t in foto['trenes'])
        n = len(retrasos)
        operativas = [i for i in foto['incidencias'] if i.operativa]
        tipos = list(self.cache['tipos'].values())
        return {
            'ready': True,
            'ts': foto['ts'].isoformat(timespec='seconds'),
            'mode': self.modo,
            'trains': n,
            'delayed_5': sum(r >= 5 for r in retrasos),
            'delayed_15': sum(r >= 15 for r in retrasos),
            'median_delay': retrasos[n // 2] if n else 0,
            'p90_delay': retrasos[int(0.9 * (n - 1))] if n else 0,
            'on_time_pct': round(100 * sum(r < 5 for r in retrasos) / n, 1) if n else 0,
            'incidents_active': len(operativas),
            'incidents_total': len(foto['incidencias']),
            'incidents_severe': sum(i.severity >= 3 for i in operativas),
            'alerts_open': len(self.cache['alertas']),
            'delays_propagated': tipos.count('propagado'),
            'delays_isolated': tipos.count('puntual'),
            'weather_warnings': sum(w.level >= 2 for w in foto['meteo']),
            'sources': foto['fuentes'],
            'attribution': foto['atribucion'],
            'cycle_seconds': self.segundos_ciclo,
            'model': self.modelo.estado,
        }

    def tren(self, codigo):
        foto = self.foto
        t = next((t for t in foto['trenes'] if t.train_id == codigo), None) if foto else None
        if not t:
            return None
        cerca = [i for i in foto['incidencias'] if i.operativa and anomalias.trenes_cerca(i, [t], i.radio_km * 1.5)]
        return {
            **t.model_dump(mode='json'),
            'delay_type': self.cache['tipos'].get(codigo),
            'history': self.bd.historial_tren(codigo, foto['ts'] - timedelta(hours=12)),
            'nearby_incidents': [{'id': i.id, 'title': i.title, 'cause': i.cause, 'severity': i.severity} for i in cerca],
            'prediction': next((p for p in self.cache['retrasos'] if p['train_id'] == codigo), None),
        }

    def analizar_incidencia(self, id_incidencia):
        foto = self.foto
        inc = next((i for i in foto['incidencias'] if i.id == id_incidencia), None) if foto else None
        if not inc:
            return None
        causa = impacto.explicar(inc, foto, self.bd)
        return {
            'incident': inc.model_dump(mode='json'),
            'explanation': causa,
            'impact': impacto.estimar(self.perfiles, inc, foto['trenes'], foto['ts'], self.previas),
            'procedures': rag.buscar(centinela.BUSQUEDAS_CAUSA.get(causa['probable_cause'], inc.title), k=2),
        }

    def unidad(self, unidad):
        filas = self.bd.consulta('SELECT * FROM unit_obs WHERE unit = ?', unidad)
        if not filas:
            return None
        tren = next((t for t in self.foto['trenes'] if unidad in t.units), None) if self.foto else None
        return {
            **filas[0],
            'events': self.bd.eventos(unidad, limite=100),
            'risk': next((r for r in prediccion.riesgo_averias(self.bd, self.intervalo) if r['unit'] == unidad), None),
            'current_train': tren.model_dump(mode='json') if tren else None,
        }

    def cerrar(self):
        for bd in [*self.bases_viejas, self.bd]:
            bd.cerrar()


red = Red()
