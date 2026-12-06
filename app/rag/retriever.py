"""RAG sobre la base de conocimiento (protocolos y manuales en Markdown).

Decisión de diseño: recuperación léxica **BM25** implementada localmente, con normalización
para español (minúsculas, sin tildes, stopwords, stemming ligero y sinónimos de dominio).

* No requiere servicio de embeddings ni GPU, es determinista (testeable) y rápida.
* Con un corpus pequeño y vocabulario técnico muy específico (ASFA, catenaria, arrollamiento...)
  BM25 rinde muy bien; la interfaz `Retriever.search` permite sustituirlo por un índice
  vectorial sin tocar a los agentes.

Cada fragmento se identifica como `archivo.md#seccion`, que es lo que los agentes citan.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from app.data.cleaning import strip_accents

STOPWORDS = set(["a", "al", "algo", "algunas", "algunos", "ante", "antes", "como", "con", "contra", "cual", "cuando", "de", "del", "desde", "donde", "durante", "e", "el", "ella", "ellas", "ellos", "en", "entre", "era", "es", "esa", "esas", "ese", "eso", "esos", "esta", "estas", "este", "esto", "estos", "fue", "ha", "hay", "la", "las", "le", "les", "lo", "los", "mas", "me", "mi", "muy", "nada", "ni", "no", "nos", "o", "os", "otra", "otro", "para", "pero", "poco", "por", "que", "quien", "se", "sea", "segun", "ser", "si", "sin", "sobre", "su", "sus", "tambien", "te", "tiene", "tienen", "todo", "todos", "tras", "tu", "un", "una", "uno", "unos", "y", "ya", "qué", "cómo", "cuál", "debe", "deben", "hacer", "hace", "puede", "pueden"])

SYNONYMS = {
    "demora": "retraso", "demoras": "retraso", "retrasado": "retraso", "retrasados": "retraso",
    "fallo": "averia", "fallos": "averia", "averiado": "averia", "averias": "averia", "estropeado": "averia",
    "atropello": "arrollamiento", "atropellos": "arrollamiento", "arrollado": "arrollamiento",
    "lluvia": "meteorologia", "nieve": "meteorologia", "viento": "meteorologia", "temporal": "meteorologia",
    "tormenta": "meteorologia", "inundacion": "meteorologia",
    "pasajeros": "viajeros", "pasajero": "viajeros", "clientes": "viajeros",
    "unidad": "material", "unidades": "material", "coche": "material", "coches": "material",
    "catenaria": "electrificacion", "senal": "senalizacion", "senales": "senalizacion",
    "cable": "robo_cable",
}


def stem(tok: str) -> str:
    for suf in ("aciones", "iciones", "amiento", "imiento", "ciones", "mente", "acion", "icion", "ables", "ibles",
                "ados", "idos", "ando", "iendo", "able", "ible", "ado", "ido", "es", "s"):
        if tok.endswith(suf) and len(tok) - len(suf) >= 4:
            return tok[: -len(suf)]
    return tok


def tokenize(text: str) -> list[str]:
    toks = re.findall(r"[a-z0-9ñ_]+", strip_accents(text.lower()))
    out = []
    for t in toks:
        if t in STOPWORDS or len(t) < 2:
            continue
        t = SYNONYMS.get(t, t)
        out.append(stem(t))
    return out


@dataclass
class Chunk:
    id: str
    doc: str
    doc_title: str
    section: str
    text: str
    tokens: list[str]


def load_chunks(kb_dir: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in sorted(Path(kb_dir).glob("*.md")):
        content = path.read_text(encoding="utf-8")
        title_m = re.search(r"^#\s+(.+)$", content, re.M)
        doc_title = title_m.group(1).strip() if title_m else path.stem
        parts = re.split(r"^##\s+", content, flags=re.M)
        intro = parts[0]
        intro_body = re.sub(r"^#\s+.+$", "", intro, count=1, flags=re.M).strip()
        if intro_body:
            chunks.append(_mk(path.name, doc_title, "Introducción", intro_body))
        for part in parts[1:]:
            heading, _, body = part.partition("\n")
            chunks.append(_mk(path.name, doc_title, heading.strip(), body.strip()))
    return chunks


def _mk(doc: str, doc_title: str, section: str, body: str) -> Chunk:
    slug = re.sub(r"[^a-z0-9]+", "-", strip_accents(section.lower())).strip("-")
    return Chunk(id=f"{doc}#{slug}", doc=doc, doc_title=doc_title, section=section, text=body,
                 tokens=tokenize(f"{doc_title} {section} {section} {body}"))


class Retriever:
    def __init__(self, kb_dir: Path, k1: float = 1.5, b: float = 0.75) -> None:
        self.kb_dir = kb_dir
        self.k1, self.b = k1, b
        self.chunks = load_chunks(kb_dir)
        self.N = len(self.chunks)
        self.avgdl = sum(len(c.tokens) for c in self.chunks) / max(self.N, 1)
        df: Counter[str] = Counter()
        for c in self.chunks:
            df.update(set(c.tokens))
        self.idf = {t: math.log(1 + (self.N - n + 0.5) / (n + 0.5)) for t, n in df.items()}
        self.tf = [Counter(c.tokens) for c in self.chunks]

    def search(self, query: str, k: int = 4, min_score: float = 1.0) -> list[dict]:
        q = tokenize(query)
        if not q or not self.chunks:
            return []
        scores = []
        for idx, c in enumerate(self.chunks):
            tf = self.tf[idx]
            dl = len(c.tokens)
            s = 0.0
            for t in set(q):
                if t not in tf:
                    continue
                f = tf[t]
                s += self.idf.get(t, 0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            if s > 0:
                scores.append((s, idx))
        scores.sort(reverse=True)
        out = []
        for s, idx in scores[:k]:
            if s < min_score:
                continue
            c = self.chunks[idx]
            out.append({"id": c.id, "doc": c.doc, "doc_title": c.doc_title, "section": c.section,
                        "text": c.text, "score": round(s, 3)})
        return out

    def get(self, chunk_id: str) -> dict | None:
        for c in self.chunks:
            if c.id == chunk_id:
                return {"id": c.id, "doc": c.doc, "doc_title": c.doc_title, "section": c.section, "text": c.text}
        return None

    def documents(self) -> list[dict]:
        docs: dict[str, dict] = {}
        for c in self.chunks:
            d = docs.setdefault(c.doc, {"doc": c.doc, "title": c.doc_title, "sections": []})
            d["sections"].append(c.section)
        return list(docs.values())
