"""Export a publication for manual publishing (RF-MKT-08: "...o exportarlo para
publicación manual").

Formats:
  txt  — plain text, ready to paste (posts as they are; blog/email without markup)
  md   — Markdown (blog platforms, Notion, GitHub…)
  html — standalone HTML page
  eml  — email draft (email channel only): opens in Outlook / Thunderbird / Apple
         Mail with the subject filled in; X-Unsent makes Outlook open it as a draft.

Markup is converted with the standard-library HTMLParser (linear, no regex on
untrusted HTML).
"""
from __future__ import annotations

import html
import re
import unicodedata
from email.message import EmailMessage
from html.parser import HTMLParser
from typing import Any, Dict, List

FORMATS = ("txt", "md", "html", "eml")
MEDIA_TYPES = {
    "txt":  "text/plain; charset=utf-8",
    "md":   "text/markdown; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "eml":  "message/rfc822",
}
DOCUMENT_CHANNELS = ("blog", "email")


# ── HTML → Markdown / text ────────────────────────────────────────────────────
class _ToMarkdown(HTMLParser):
    """Small converter for the tags our agents emit: h1-h3, p, ul/ol/li, strong/b,
    em/i, a, blockquote, br. Unknown tags are dropped, their text kept."""

    def __init__(self, markdown: bool = True):
        super().__init__(convert_charrefs=True)
        self.md = markdown
        self.out: List[str] = []
        self.lists: List[List[Any]] = []        # stack of [kind, counter]
        self.href: List[str] = []
        self.quote = 0

    def _block(self, prefix: str = "") -> None:
        self.out.append("\n\n" + prefix)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("h1", "h2", "h3", "h4"):
            self._block("#" * int(tag[1]) + " " if self.md else "")
        elif tag == "p":
            self._block("> " * self.quote if self.md else "")
        elif tag in ("ul", "ol"):
            self.lists.append([tag, 0])
            if len(self.lists) == 1:
                self.out.append("\n")
        elif tag == "li":
            indent = "  " * (len(self.lists) - 1)
            kind = self.lists[-1] if self.lists else ["ul", 0]
            kind[1] += 1
            bullet = f"{kind[1]}." if kind[0] == "ol" else ("-" if self.md else "•")
            self.out.append(f"\n{indent}{bullet} ")
        elif tag in ("strong", "b") and self.md:
            self.out.append("**")
        elif tag in ("em", "i") and self.md:
            self.out.append("*")
        elif tag == "a":
            self.href.append(a.get("href") or "")
            if self.md:
                self.out.append("[")
        elif tag == "blockquote":
            self.quote += 1
        elif tag == "br":
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("ul", "ol") and self.lists:
            self.lists.pop()
            if not self.lists:
                self.out.append("\n")
        elif tag in ("strong", "b") and self.md:
            self.out.append("**")
        elif tag in ("em", "i") and self.md:
            self.out.append("*")
        elif tag == "a":
            href = self.href.pop() if self.href else ""
            if self.md:
                self.out.append(f"]({href})" if href else "]")
            elif href:
                self.out.append(f" ({href})")
        elif tag == "blockquote":
            self.quote = max(0, self.quote - 1)

    def handle_data(self, data):
        self.out.append(re.sub(r"\s+", " ", data))

    def result(self) -> str:
        text = "".join(self.out)
        text = "\n".join(line.rstrip() for line in text.splitlines())
        return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def html_to_markdown(fragment: str) -> str:
    p = _ToMarkdown(markdown=True)
    p.feed(fragment or "")
    p.close()
    return p.result()


def html_to_text(fragment: str) -> str:
    p = _ToMarkdown(markdown=False)
    p.feed(fragment or "")
    p.close()
    return p.result()


def _post_to_html(text: str) -> str:
    """Plain-text post → paragraphs (blank lines) with <br> for single line breaks."""
    paragraphs: List[List[str]] = [[]]
    for line in (text or "").strip().splitlines():
        if line.strip():
            paragraphs[-1].append(html.escape(line.strip()))
        elif paragraphs[-1]:
            paragraphs.append([])
    return "\n".join("<p>" + "<br>".join(p) + "</p>" for p in paragraphs if p)


# ── Builders ──────────────────────────────────────────────────────────────────
def _is_document(pub: Dict[str, Any]) -> bool:
    return pub.get("channel") in DOCUMENT_CHANNELS


def _body_html(pub: Dict[str, Any]) -> str:
    content = pub.get("content") or ""
    return content if _is_document(pub) else _post_to_html(content)


def to_txt(pub: Dict[str, Any]) -> str:
    body = html_to_text(pub.get("content") or "") if _is_document(pub) else (pub.get("content") or "").strip() + "\n"
    if pub.get("channel") == "email":
        head = [f"Asunto: {pub.get('subject') or ''}"]
        if pub.get("preheader"):
            head.append(f"Preheader: {pub['preheader']}")
        return "\n".join(head) + "\n\n" + body
    return body


def to_markdown(pub: Dict[str, Any]) -> str:
    if not _is_document(pub):
        return (pub.get("content") or "").strip() + "\n"
    body = html_to_markdown(pub.get("content") or "")
    meta = _seo_meta(pub)
    if meta:                                           # RF-MKT-06: front matter for blog platforms
        lines = ["---"] + [f'{k}: "{v.replace(chr(34), chr(39))}"' for k, v in meta.items()] + ["---", ""]
        body = "\n".join(lines) + body
    if pub.get("channel") == "email":
        head = f"**Asunto:** {pub.get('subject') or ''}\n\n"
        if pub.get("preheader"):
            head += f"*{pub['preheader']}*\n\n"
        return head + body
    return body


def _seo_meta(pub: Dict[str, Any]) -> Dict[str, str]:
    """SEO metadata saved on the publication (RF-MKT-06)."""
    seo = pub.get("seo") or {}
    pairs = {"title": seo.get("metaTitle"), "description": seo.get("metaDescription"),
             "slug": seo.get("slug"), "keyword": seo.get("focusKeyword")}
    return {k: " ".join(str(v).split()) for k, v in pairs.items() if v}


def to_html(pub: Dict[str, Any]) -> str:
    meta = _seo_meta(pub)
    title = html.escape(meta.get("title") or pub.get("subject") or pub.get("title") or "Publicación")
    description = (f'\n<meta name="description" content="{html.escape(meta["description"], quote=True)}">'
                   if meta.get("description") else "")
    return f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>{description}
<style>body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;max-width:720px;margin:2rem auto;padding:0 1rem;line-height:1.6;color:#1f2937}}h1,h2,h3{{line-height:1.25}}</style>
</head>
<body>
{_body_html(pub)}
</body>
</html>
"""


def to_eml(pub: Dict[str, Any]) -> bytes:
    """Email draft with a text and an HTML part. The preheader goes as hidden text
    at the top of the HTML (how mail clients show it in the inbox preview)."""
    msg = EmailMessage()
    msg["Subject"] = pub.get("subject") or pub.get("title") or ""
    msg["X-Unsent"] = "1"                      # Outlook: open as an editable draft
    msg.set_content(html_to_text(pub.get("content") or ""))
    pre = pub.get("preheader")
    hidden = (f'<span style="display:none;max-height:0;overflow:hidden">{html.escape(pre)}</span>\n'
              if pre else "")
    msg.add_alternative(
        f"<!doctype html><html><body>\n{hidden}{pub.get('content') or ''}\n</body></html>",
        subtype="html",
    )
    return msg.as_bytes()


def filename(pub: Dict[str, Any], fmt: str) -> str:
    """ASCII file name, e.g. guia-de-ventas-b2b_linkedin.txt"""
    base = pub.get("title") or pub.get("subject") or "publicacion"
    ascii_base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_base.lower()).strip("-")[:60] or "publicacion"
    return f"{slug}_{pub.get('channel', 'canal')}.{fmt}"


def export(pub: Dict[str, Any], fmt: str) -> bytes:
    if fmt == "eml":
        if pub.get("channel") != "email":
            raise ValueError("El formato .eml solo está disponible para publicaciones de email.")
        return to_eml(pub)
    builders = {"txt": to_txt, "md": to_markdown, "html": to_html}
    if fmt not in builders:
        raise ValueError(f"Formato no soportado: {fmt}")
    return builders[fmt](pub).encode("utf-8")
