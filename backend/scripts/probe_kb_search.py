"""Shows how the semantic ranking scores real questions, to pick EMBEDDING_MIN_SIMILARITY.

    docker compose run --rm --no-deps api python scripts/probe_kb_search.py

For each question it prints the cosine of the best chunks (the threshold currently configured marks the line).
Questions that SHOULD find something must have their best chunk above the line; the off-topic ones must stay below it.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.services import embeddings  # noqa: E402

with patch("google.cloud.firestore.AsyncClient", MagicMock()):
    from app.services import rag  # noqa: E402

IN_SCOPE = [
    "cómo segmento mi mercado objetivo",
    "cómo escribo un buen título y meta descripción para mi página",
    "tengo que avisar que un post de influencer es publicidad pagada",
    "cómo pido consentimiento a mis suscriptores en Europa",
    "qué resolución debe tener la miniatura de un video de YouTube",
    "qué es la tasa de rebote en Google Analytics",
    "cómo hago el texto alternativo de una imagen",
    "qué debe tener un buen eslogan para mi marca nueva",
    "cómo fijo el precio de un producto nuevo",
    "how do I write product descriptions that convert",
]
OFF_TOPIC = [
    "receta de tarta de limón",
    "cuál es la capital de Australia",
    "cómo arreglo una fuga en el lavamanos",
    "quién ganó el mundial de 2014",
]


async def main() -> int:
    s = get_settings()
    idx = embeddings.load_index()
    if idx is None:
        print("There is no embedding index: run scripts/build_kb_embeddings.py first.", file=sys.stderr)
        return 1
    corpus, keys = rag.load_kb_corpus(), rag._kb_keys()
    print(f"threshold now: {s.embedding_min_similarity}\n")
    for label, queries in (("IN SCOPE (best chunk should be above the threshold)", IN_SCOPE),
                           ("OFF TOPIC (best chunk should be below it)", OFF_TOPIC)):
        print(f"== {label}")
        for q in queries:
            vec = await embeddings.embed_query(q)
            if vec is None:
                print("  could not embed the question (key / network?)", file=sys.stderr)
                return 2
            scored = sorted(((v, i) for i, v in enumerate(idx.scores(keys, vec)) if v is not None), reverse=True)[:3]
            top = "  ".join(f"{v:.2f} {corpus[i].url.split('/')[-1][:28]}" for v, i in scored)
            print(f"  {q[:52]:<52} | {top}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
