"""Builds (or refreshes) the embedding index of the knowledge base: app/knowledge/_index/kb.{json,bin}.

Run it from backend/ whenever knowledge documents are added or edited, with GEMINI_API_KEY in the environment or .env:

    python scripts/build_kb_embeddings.py

Only chunks without a vector are sent to the API, so a refresh after adding one document is a single small call.
Commit the two generated files. Add --full to recompute everything.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.services import embeddings  # noqa: E402

# rag.py builds its Firestore repos at import time; chunking needs no database, so the client is stubbed (same trick
# as the test suite).
with patch("google.cloud.firestore.AsyncClient", MagicMock()):
    from app.services import rag  # noqa: E402


def save(have: dict, keys: list, s) -> None:
    embeddings.write_index(embeddings.INDEX_DIR, s.embedding_model, s.embedding_dimensions,
                           {k: have[k] for k in dict.fromkeys(keys) if k in have})


def main() -> int:
    s = get_settings()
    if not s.gemini_api_key:
        print("GEMINI_API_KEY is not set (environment or .env).", file=sys.stderr)
        return 1
    corpus = rag.load_kb_corpus()
    keys = [embeddings.chunk_key(c.text) for c in corpus]
    texts = {k: c.text for k, c in zip(keys, corpus)}
    have: dict = {}
    old = None if "--full" in sys.argv else embeddings.load_index()
    if old is not None:
        mv = memoryview(old.vectors)
        for i, k in enumerate(old.keys):
            if k in texts:
                have[k] = [x / 127.0 for x in mv[i * old.dims:(i + 1) * old.dims]]
    todo = [k for k in dict.fromkeys(keys) if k not in have]
    print(f"{len(corpus)} chunks, {len(have)} already embedded, {len(todo)} to embed "
          f"({s.embedding_model}, {s.embedding_dimensions} dims).")
    for i in range(0, len(todo), embeddings.BATCH_SIZE):
        batch = todo[i:i + embeddings.BATCH_SIZE]
        for attempt in range(1, 6):
            try:
                vecs = embeddings.embed_documents([texts[k] for k in batch])
                break
            except Exception as exc:  # noqa: BLE001 - free-tier rate limits: wait and retry
                wait = 15 * attempt
                print(f"  batch {i // embeddings.BATCH_SIZE + 1}: {exc!r}; retrying in {wait}s")
                time.sleep(wait)
        else:
            save(have, keys, s)     # keep what is done: the next run only embeds what is missing
            print("Giving up after 5 attempts; progress saved, run it again to continue.", file=sys.stderr)
            return 2
        have.update(zip(batch, vecs))
        print(f"  embedded {min(i + embeddings.BATCH_SIZE, len(todo))}/{len(todo)}")
    save(have, keys, s)
    print(f"Wrote {embeddings.INDEX_DIR} ({len(have)} vectors).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
