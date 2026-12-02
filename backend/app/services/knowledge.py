"""Curated marketing knowledge base: reference material the assistant is grounded on.

Unlike the user's own library (rag.py: templates and brand files, one corpus per account), this base is shared,
read-only and ships with the app as plain files under `app/knowledge/<source>/<document>.md`. Every document
declares where it came from, so nothing is ever served without provenance:

    ---
    title:     human title shown as the citation
    source:    publisher / author (OpenStax, Google Search Central, ...)
    url:       canonical page of the material
    license:   the license it is used under (CC BY 4.0, CC BY-NC-SA 4.0, public domain, ...)
    kind:      verbatim  — the original text, unmodified (only possible when the license allows it)
               paraphrase — a faithful summary of the source, never adding anything it does not say
    lang:      en | es
    retrieved: YYYY-MM-DD, the day the source was read
    topic:     free label
    ---

Only official / primary sources belong here (platform documentation, regulators, standards bodies, open textbooks).
Nothing the app generated with a model is ever added: that would feed the model its own output as "facts".

Documents that fail validation are skipped with a warning instead of being served half-described.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

KB_DIR = Path(__file__).resolve().parent.parent / "knowledge"
REQUIRED_FIELDS = ("title", "source", "url", "license", "kind", "lang", "retrieved")
KINDS = frozenset({"verbatim", "paraphrase"})
LANGS = frozenset({"en", "es"})
_FRONT_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*\n?(.*)\Z", re.S)


@dataclass(frozen=True)
class Doc:
    id: str                 # "<source folder>/<file stem>"
    title: str
    source: str
    url: str
    license: str
    kind: str
    lang: str
    retrieved: str
    topic: str
    text: str

    @property
    def citation(self) -> str:
        return f"{self.source} — {self.title} ({self.license})"


def parse(raw: str, doc_id: str) -> Doc:
    """Parse one document; raises ValueError when provenance is missing or malformed."""
    m = _FRONT_RE.match(raw.replace("\r\n", "\n"))
    if not m:
        raise ValueError("missing front matter")
    meta: Dict[str, str] = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip():
            meta[key.strip().lower()] = value.strip()
    missing = [f for f in REQUIRED_FIELDS if not meta.get(f)]
    if missing:
        raise ValueError(f"missing fields: {', '.join(missing)}")
    if meta["kind"] not in KINDS:
        raise ValueError(f"kind must be one of {sorted(KINDS)}")
    if meta["lang"] not in LANGS:
        raise ValueError(f"lang must be one of {sorted(LANGS)}")
    if not meta["url"].startswith(("http://", "https://")):
        raise ValueError("url must be http(s)")
    try:
        date.fromisoformat(meta["retrieved"])
    except ValueError as exc:
        raise ValueError("retrieved must be YYYY-MM-DD") from exc
    text = m.group(2).strip()
    if not text:
        raise ValueError("empty body")
    return Doc(doc_id, meta["title"], meta["source"], meta["url"], meta["license"], meta["kind"], meta["lang"],
               meta["retrieved"], meta.get("topic", ""), text)


def _read(root: Path) -> Tuple[Doc, ...]:
    docs = []
    for path in sorted(root.glob("*/*.md")):
        doc_id = f"{path.parent.name}/{path.stem}"
        try:
            docs.append(parse(path.read_text(encoding="utf-8"), doc_id))
        except (ValueError, OSError) as exc:
            logger.warning("knowledge: skipping %s (%s)", doc_id, exc)
    return tuple(docs)


@lru_cache(maxsize=1)
def load_documents() -> Tuple[Doc, ...]:
    """Every valid document of the base. Static content: read once per process."""
    return _read(KB_DIR)


def get(doc_id: str) -> Optional[Doc]:
    return next((d for d in load_documents() if d.id == doc_id), None)
