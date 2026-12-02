"""Shared text helpers that replaced the regexes flagged by SonarQube
(S8786 super-linear backtracking, S5850, S5855)."""
from __future__ import annotations

import time

import pytest

from app.services.text_utils import is_placeholder_title, strip_code_fences, strip_lang_suffix

PATHOLOGICAL = " " * 50_000          # long whitespace run: the worst case for the old regexes


# ── strip_code_fences ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw, expected", [
    ("```html\n<p>Hola</p>\n```", "<p>Hola</p>"),
    ("```\n<p>Hola</p>```", "<p>Hola</p>"),
    ("  ```json {\"a\": 1} ```  ", '{"a": 1}'),
    ("<p>Sin fences</p>", "<p>Sin fences</p>"),
    ("<p>Solo cierre</p>\n```", "<p>Solo cierre</p>"),
    ("```", ""),
    ("", ""),
    (None, ""),
])
def test_strip_code_fences(raw, expected):
    assert strip_code_fences(raw) == expected


# ── strip_lang_suffix ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw, expected", [
    ("Introducción [English]", "Introducción"),
    ("Introducción [English] [Português]", "Introducción"),
    ("Intro [ES]   ", "Intro"),
    ("Intro [ES] final", "Intro [ES] final"),       # the tag must be at the end
    ("Sin etiqueta", "Sin etiqueta"),
    ("[English]", "[English]"),                     # nothing left → keep the original
    ("", ""),
    (None, ""),
])
def test_strip_lang_suffix(raw, expected):
    assert strip_lang_suffix(raw) == expected


# ── is_placeholder_title ──────────────────────────────────────────────────────
@pytest.mark.parametrize("title", ["", None, "   ", "Capítulo 3", "capitulo", "Chapter 12",
                                   "Cap. 2", "ch 1", "7", " CAPÍTULO  4 "])
def test_placeholder_titles(title):
    assert is_placeholder_title(title)


@pytest.mark.parametrize("title", ["Capítulo 3: IA en ventas", "Introducción", "Chapter one", "3 claves"])
def test_real_titles(title):
    assert not is_placeholder_title(title)


def test_gemini_service_reexports_placeholder_check():
    from app.services import gemini_service
    assert gemini_service.is_placeholder_title is is_placeholder_title


# ── Linear time on pathological input (S8786) ────────────────────────────────
@pytest.mark.parametrize("fn, text", [
    (strip_code_fences, "```" + PATHOLOGICAL + "x"),
    (strip_code_fences, "x" + PATHOLOGICAL + "``"),
    (strip_lang_suffix, "x" + PATHOLOGICAL + "[a]" + PATHOLOGICAL + "x"),
    (is_placeholder_title, "capítulo" + PATHOLOGICAL + "1" + PATHOLOGICAL + "x"),
])
def test_no_catastrophic_backtracking(fn, text):
    start = time.perf_counter()
    fn(text)
    assert time.perf_counter() - start < 0.5


def test_plain_chat_text_drops_markdown_but_keeps_the_content():
    from app.services.text_utils import plain_chat_text as p
    assert p("### Dónde\n\n* **Antes:** *esto* y [guía](https://a.cl/x).\n`code`\n\n\n\nFin") == \
        "Dónde\n\n- Antes: esto y guía (https://a.cl/x).\ncode\n\nFin"
    assert p("```python\nprint(1)\n```") == "print(1)"
    assert p(None) == "" and p("Texto 2 * 3 = 6 sin cambios") == "Texto 2 * 3 = 6 sin cambios"
    assert p("- ya es lista\n- sigue igual") == "- ya es lista\n- sigue igual"
