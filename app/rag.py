"""Busca en los procedimientos de knowledge_base/. Usamos BM25, que puntúa las palabras que coinciden entre la pregunta y el apartado.

No hace falta usar embeddings ni tener internet. El id de cada apartado es archivo.md#apartado y es lo que citan los agentes.
"""

import math
import re
from collections import Counter

from app.config import cfg
from app.utiles import normalizar

VACIAS = set('''a al algo algunas algunos ante antes como con contra cual cuando de del desde donde durante e el ella ellas ellos en entre era es
    esa esas ese eso esos esta estas este esto estos fue ha hay la las le les lo los mas me mi muy nada ni no nos o os otra otro para pero poco
    por que quien se sea segun ser si sin sobre su sus tambien te tiene tienen todo todos tras tu un una uno unos y ya debe deben hacer hace
    puede pueden'''.split())
SINONIMOS = {
    'demora': 'retraso', 'demoras': 'retraso', 'retrasado': 'retraso', 'retrasados': 'retraso', 'fallo': 'averia', 'fallos': 'averia',
    'averiado': 'averia', 'averias': 'averia', 'estropeado': 'averia', 'atropello': 'arrollamiento', 'atropellos': 'arrollamiento',
    'arrollado': 'arrollamiento', 'lluvia': 'meteorologia', 'nieve': 'meteorologia', 'viento': 'meteorologia', 'temporal': 'meteorologia',
    'tormenta': 'meteorologia', 'inundacion': 'meteorologia', 'pasajeros': 'viajeros', 'pasajero': 'viajeros', 'clientes': 'viajeros',
    'unidad': 'material', 'unidades': 'material', 'coche': 'material', 'coches': 'material', 'catenaria': 'electrificacion',
    'senal': 'senalizacion', 'senales': 'senalizacion', 'cable': 'robo_cable',
}
TERMINACIONES = ('aciones', 'iciones', 'amiento', 'imiento', 'ciones', 'mente', 'acion', 'icion', 'ables', 'ibles', 'ados', 'idos', 'ando',
                 'iendo', 'able', 'ible', 'ado', 'ido', 'es', 's')


def raiz(palabra):
    for t in TERMINACIONES:
        if palabra.endswith(t) and len(palabra) - len(t) >= 4:
            return palabra[:-len(t)]
    return palabra


def palabras(texto):
    sueltas = re.findall(r'[a-z0-9_]{2,}', normalizar(texto))
    return [raiz(SINONIMOS.get(p, p)) for p in sueltas if p not in VACIAS]


def cargar(carpeta):
    """Divide cada documento en sus apartados (##)."""
    apartados = []
    for archivo in sorted(carpeta.glob('*.md')):
        texto = archivo.read_text(encoding='utf-8')
        titulo = re.search(r'^#\s+(.+)$', texto, re.M)
        nombre = titulo.group(1).strip() if titulo else archivo.stem
        introduccion, *resto = re.split(r'^##\s+', texto, flags=re.M)
        introduccion = re.sub(r'^#\s+.+$', '', introduccion, count=1, flags=re.M).strip()
        partes = [('Introducción', introduccion)] if introduccion else []
        partes += [(p.partition('\n')[0].strip(), p.partition('\n')[2].strip()) for p in resto]
        for apartado, cuerpo in partes:
            slug = re.sub(r'[^a-z0-9]+', '-', normalizar(apartado)).strip('-')
            apartados.append({
                'id': f'{archivo.name}#{slug}', 'doc': archivo.name, 'doc_title': nombre, 'section': apartado, 'text': cuerpo,
                'palabras': Counter(palabras(f'{nombre} {apartado} {apartado} {cuerpo}')), 'titulo': set(palabras(f'{nombre} {apartado}'))})
    return apartados


apartados = cargar(cfg.knowledge_base_dir)
# Cuenta en cuántos apartados aparece cada palabra
aparece_en = Counter(p for a in apartados for p in a['palabras'])
largo_medio = sum(a['palabras'].total() for a in apartados) / max(len(apartados), 1)


def buscar(consulta, k=4, minimo=1.0):
    consulta = set(palabras(consulta))
    resultados = []
    for n, a in enumerate(apartados):
        puntos = 0.0
        for p in consulta & a['palabras'].keys():
            veces = a['palabras'][p]
            rareza = math.log(1 + (len(apartados) - aparece_en[p] + 0.5) / (aparece_en[p] + 0.5))
            puntos += rareza * veces * 2.5 / (veces + 1.5 * (0.25 + 0.75 * a['palabras'].total() / largo_medio))
        # Si la pregunta tiene palabras del título se añade una bonificación
        puntos *= 1 + 0.25 * len(consulta & a['titulo'])
        if puntos >= minimo:
            resultados.append((puntos, n))
    resultados.sort(reverse=True)
    return [{**{c: apartados[n][c] for c in ('id', 'doc', 'doc_title', 'section', 'text')}, 'score': round(puntos, 3)}
            for puntos, n in resultados[:k]]


def documentos():
    docs = {}
    for a in apartados:
        docs.setdefault(a['doc'], {'doc': a['doc'], 'title': a['doc_title'], 'sections': []})['sections'].append(a['section'])
    return list(docs.values())


def citables(texto):
    """Obtiene los id de los apartados que ha devuelto una herramienta, el agente solo puede citar esos."""
    return {a['id'] for a in apartados if f'"{a["id"]}"' in texto or f'[fuente: {a["id"]}]' in texto}
