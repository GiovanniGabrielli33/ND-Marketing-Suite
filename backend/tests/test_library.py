"""Tests for the content library (RF-MKT-04): brand assets, labels and search.

Same approach as test_publications.py: in-memory stand-ins for the Firestore
repos, and a temporary directory as the file store.
"""
from __future__ import annotations

import copy
import io
from datetime import datetime, timedelta, timezone
from itertools import count
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

from app.services import library_service as lib
from app.services import library_storage
from app.services.library_storage import InvalidFile, LocalFileStore, SupabaseFileStore, sniff
from tests.conftest import FAKE_USER_SUB

API = "/api/v1/library"
OTHER = "someone-else"


class FakeRepo:
    def __init__(self, prefix):
        self.docs: dict[str, dict] = {}
        self._ids = count(1)
        self._prefix = prefix

    def seed(self, **doc):
        doc.setdefault("userId", FAKE_USER_SUB)
        doc.setdefault("updatedAt", datetime(2026, 10, 1, tzinfo=timezone.utc))
        self.docs[doc["id"]] = doc
        return doc

    async def create(self, data, doc_id=None):
        doc_id = doc_id or f"{self._prefix}-{next(self._ids)}"
        now = datetime.now(timezone.utc)
        self.docs[doc_id] = {**copy.deepcopy(data), "id": doc_id, "createdAt": now, "updatedAt": now}
        return copy.deepcopy(self.docs[doc_id])

    async def get(self, doc_id):
        doc = self.docs.get(doc_id)
        return copy.deepcopy(doc) if doc else None

    async def list(self, filters=None, order_by=None, order_direction="DESCENDING", limit=20, offset=0):
        out = [copy.deepcopy(d) for d in self.docs.values()
               if all(d.get(f) == v for f, op, v in (filters or []) if op == "==")]
        return out[:limit] if limit else out

    async def update(self, doc_id, data):
        self.docs[doc_id].update(copy.deepcopy(data))
        self.docs[doc_id]["updatedAt"] = datetime.now(timezone.utc)
        return copy.deepcopy(self.docs[doc_id])

    async def delete(self, doc_id):
        self.docs.pop(doc_id, None)


CHAPTERS = {
    "book-1": [{"id": "ch-1", "title": "Introducción", "language": "es",
                "content": "<h2>Contexto</h2><p>La prospección con inteligencia artificial reduce el ciclo de venta.</p>"}],
}


@pytest.fixture
def repos(tmp_path):
    r = {name: FakeRepo(name) for name in ("books", "assets", "templates", "publications", "brand")}
    store = LocalFileStore(str(tmp_path))
    with (
        patch("app.routers.library.books_repo", r["books"]),
        patch("app.routers.library.assets_repo", r["assets"]),
        patch("app.routers.library.templates_repo", r["templates"]),
        patch("app.routers.library.publications_repo", r["publications"]),
        patch("app.routers.library.brand_assets_repo", r["brand"]),
        patch("app.routers.library.library_store", store),
    ):
        r["books"].get_chapters = AsyncMock(side_effect=lambda bid: copy.deepcopy(CHAPTERS.get(bid, [])))
        r["store"] = store
        yield r


def _png(w=4, h=3) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


SVG_OK = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>'
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def _seed_content(r):
    r["books"].seed(id="book-1", title="Guía de Campañas B2B", description="Cómo planificar campañas",
                    keywords=["b2b"], status="generated", category="Ventas", tags=["ia"],
                    updatedAt=datetime(2026, 10, 20, tzinfo=timezone.utc))
    r["assets"].seed(id="asset-1", type="article", title="Artículo sobre retención",
                     content="<p>La retención de clientes en fintech.</p>", status="ready", tags=["fintech"])
    r["templates"].seed(id="tpl-1", name="Correo de seguimiento", type="proposal",
                        description="Plantilla de follow-up", content="Hola {nombre}", isPublic=False)
    r["templates"].seed(id="tpl-pub", userId=OTHER, name="Plantilla pública de campaña", type="one_pager",
                        content="Texto", isPublic=True)
    r["templates"].seed(id="tpl-other", userId=OTHER, name="Privada de otro", type="one_pager",
                        content="campaña secreta", isPublic=False)
    r["publications"].seed(id="pub-1", channel="linkedin", title="Post campaña Q4",
                           content="Lanzamos la campaña", status="draft", source={"bookId": "book-1"})
    r["brand"].seed(id="ba-1", name="Logo principal", kind="logo", fileId="f1", fileName="logo.png",
                    mimeType="image/png", sizeBytes=10, category="Marca", tags=["logo", "azul"])


# ── File sniffing ─────────────────────────────────────────────────────────────
class TestSniff:
    def test_png_with_size(self):
        info = sniff(_png(7, 5))
        assert (info.mime_type, info.width, info.height) == ("image/png", 7, 5)

    def test_pdf_and_svg(self):
        assert sniff(PDF).mime_type == "application/pdf"
        assert sniff(SVG_OK).mime_type == "image/svg+xml"

    @pytest.mark.parametrize("data", [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>',
        b'<svg><a href="javascript:alert(1)">x</a></svg>',
        b'<svg><foreignObject><iframe/></foreignObject></svg>',
    ])
    def test_rejects_unsafe_svg(self, data):
        with pytest.raises(InvalidFile, match="seguridad"):
            sniff(data)

    @pytest.mark.parametrize("data", [b"", b"MZ\x90\x00 executable", b"<html><body>hola</body></html>"])
    def test_rejects_other_types(self, data):
        with pytest.raises(InvalidFile):
            sniff(data)

    def test_rejects_png_header_with_garbage(self):
        with pytest.raises(InvalidFile, match="dañada"):
            sniff(b"\x89PNG\r\n\x1a\n" + b"garbage" * 10)

    def test_rejects_too_large(self):
        with patch("app.services.library_storage.settings.library_max_upload_mb", 0):
            with pytest.raises(InvalidFile, match="máximo"):
                sniff(PDF)


def test_store_rejects_path_traversal(tmp_path):
    store = LocalFileStore(str(tmp_path))
    with pytest.raises(ValueError):
        store.save("../etc", "abc", b"x")
    with pytest.raises(ValueError):
        store.read(FAKE_USER_SUB, "../../passwd")


class FakeBucket:
    def __init__(self):
        self.files: dict[str, tuple[bytes, dict]] = {}

    def upload(self, path, file, file_options):
        if path in self.files:
            raise RuntimeError("The resource already exists")
        self.files[path] = (file, file_options)

    def download(self, path):
        if path not in self.files:
            raise RuntimeError("{'statusCode': 404, 'error': 'not_found', 'message': 'Object not found'}")
        return self.files[path][0]

    def remove(self, paths):
        for p in paths:
            self.files.pop(p, None)


class TestSupabaseStore:
    def _store(self):
        bucket = FakeBucket()
        client = type("C", (), {})()
        client.storage = type("S", (), {"from_": staticmethod(lambda name: bucket)})()
        return SupabaseFileStore(client=client, bucket="nd-assets"), bucket

    def test_roundtrip_under_private_prefix(self):
        store, bucket = self._store()
        fid = store.new_file_id()
        store.save(FAKE_USER_SUB, fid, PDF, "application/pdf")
        path = f"library/{FAKE_USER_SUB}/{fid}"
        assert bucket.files[path][1]["content-type"] == "application/pdf"
        assert store.read(FAKE_USER_SUB, fid) == PDF
        store.delete(FAKE_USER_SUB, fid)
        with pytest.raises(FileNotFoundError):
            store.read(FAKE_USER_SUB, fid)

    def test_rejects_bad_keys(self):
        store, _ = self._store()
        with pytest.raises(ValueError):
            store.save(FAKE_USER_SUB, "../x", b"x")

    def test_build_store_picks_backend(self):
        s = library_storage.settings
        with patch.object(s, "library_storage", "local"):
            assert isinstance(library_storage.build_store(), LocalFileStore)
        with patch.object(s, "library_storage", "supabase"), patch.object(s, "supabase_url", "https://x.supabase.co"), \
                patch.object(s, "supabase_service_key", "sb_secret_x"):
            assert isinstance(library_storage.build_store(), SupabaseFileStore)
        with patch.object(s, "library_storage", "supabase"), patch.object(s, "supabase_url", ""):
            with pytest.raises(RuntimeError):
                library_storage.build_store()


@pytest.mark.parametrize("raw", [
    "https://abc.supabase.co", "https://abc.supabase.co/", " https://abc.supabase.co/rest/v1/ ",
    "https://abc.supabase.co/storage/v1",
])
def test_supabase_url_is_normalized(raw):
    from app.config import Settings
    assert Settings(supabase_url=raw).supabase_url == "https://abc.supabase.co"


# ── Brand assets ──────────────────────────────────────────────────────────────
class TestBrandAssets:
    async def test_upload_png_then_download(self, client, repos):
        png = _png(8, 6)
        resp = await client.post(f"{API}/brand-assets",
                                 files={"file": ("Logo Azul.png", png, "image/png")},
                                 data={"kind": "logo", "tags": "Logo, #Azul, logo", "category": " Marca "})
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["name"] == "Logo Azul"
        assert body["kind"] == "logo"
        assert body["tags"] == ["logo", "azul"]
        assert body["category"] == "Marca"
        assert (body["mimeType"], body["width"], body["height"], body["sizeBytes"]) == ("image/png", 8, 6, len(png))

        file_resp = await client.get(f"{API}/brand-assets/{body['id']}/file")
        assert file_resp.status_code == 200
        assert file_resp.content == png
        assert file_resp.headers["content-type"] == "image/png"
        assert file_resp.headers["x-content-type-options"] == "nosniff"
        assert file_resp.headers["content-disposition"].startswith("inline")

        dl = await client.get(f"{API}/brand-assets/{body['id']}/file", params={"download": "true"})
        assert dl.headers["content-disposition"].startswith("attachment")

    async def test_type_comes_from_content_not_name(self, client, repos):
        resp = await client.post(f"{API}/brand-assets", files={"file": ("manual", PDF, "image/png")})
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["mimeType"] == "application/pdf"
        assert body["kind"] == "document"
        assert body["fileName"] == "manual.pdf"

    async def test_rejects_disguised_file(self, client, repos):
        resp = await client.post(f"{API}/brand-assets",
                                 files={"file": ("foto.png", b"<html>no soy una imagen</html>", "image/png")})
        assert resp.status_code == 422
        assert repos["brand"].docs == {}

    async def test_rejects_too_many_tags(self, client, repos):
        tags = ",".join(f"t{i}" for i in range(20))
        resp = await client.post(f"{API}/brand-assets", files={"file": ("a.pdf", PDF, "application/pdf")},
                                 data={"tags": tags})
        assert resp.status_code == 422

    async def test_filename_is_sanitized(self, client, repos):
        resp = await client.post(f"{API}/brand-assets",
                                 files={"file": ("..\\..\\evil name.pdf", PDF, "application/pdf")})
        assert resp.status_code == 201
        assert resp.json()["fileName"] == "evil name.pdf"

    def test_clean_filename_drops_control_chars(self):
        from app.routers.library import _clean_filename
        assert _clean_filename("a\x00b\nc.png") == "abc.png"
        assert _clean_filename("../../") == "archivo"

    async def test_update_and_delete(self, client, repos):
        created = (await client.post(f"{API}/brand-assets", files={"file": ("x.svg", SVG_OK, "image/svg+xml")})).json()
        resp = await client.put(f"{API}/brand-assets/{created['id']}",
                                json={"name": "  Ícono  ", "tags": ["Ícono"], "category": ""})
        assert resp.status_code == 200, resp.text
        assert resp.json()["name"] == "Ícono"
        assert resp.json()["tags"] == ["ícono"]
        assert resp.json()["category"] is None

        file_id = repos["brand"].docs[created["id"]]["fileId"]
        assert (await client.delete(f"{API}/brand-assets/{created['id']}")).status_code == 204
        assert created["id"] not in repos["brand"].docs
        with pytest.raises(FileNotFoundError):
            repos["store"].read(FAKE_USER_SUB, file_id)

    async def test_update_rejects_blank_name(self, client, repos):
        created = (await client.post(f"{API}/brand-assets", files={"file": ("x.pdf", PDF, "application/pdf")})).json()
        resp = await client.put(f"{API}/brand-assets/{created['id']}", json={"name": "   "})
        assert resp.status_code == 422

    async def test_other_users_asset_is_forbidden(self, client, repos):
        repos["brand"].seed(id="ba-x", userId=OTHER, name="Ajeno", kind="logo", fileId="fx",
                            fileName="a.png", mimeType="image/png", sizeBytes=1)
        assert (await client.get(f"{API}/brand-assets/ba-x")).status_code == 403
        assert (await client.get(f"{API}/brand-assets/ba-x/file")).status_code == 403
        assert (await client.delete(f"{API}/brand-assets/ba-x")).status_code == 403
        assert (await client.get(f"{API}/brand-assets/nope")).status_code == 404

    async def test_missing_file_is_404(self, client, repos):
        repos["brand"].seed(id="ba-gone", name="Sin archivo", kind="logo", fileId="missing",
                            fileName="a.png", mimeType="image/png", sizeBytes=1)
        assert (await client.get(f"{API}/brand-assets/ba-gone/file")).status_code == 404

    async def test_list_filters_by_kind(self, client, repos):
        await client.post(f"{API}/brand-assets", files={"file": ("a.png", _png(), "image/png")}, data={"kind": "logo"})
        await client.post(f"{API}/brand-assets", files={"file": ("b.pdf", PDF, "application/pdf")})
        resp = await client.get(f"{API}/brand-assets", params={"kind": "logo"})
        assert [d["kind"] for d in resp.json()] == ["logo"]


# ── Labels ────────────────────────────────────────────────────────────────────
class TestLabels:
    async def test_set_and_clear_labels(self, client, repos):
        _seed_content(repos)
        resp = await client.patch(f"{API}/items/asset/asset-1", json={"category": "Blog", "tags": ["SEO", "seo", " IA "]})
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"type": "asset", "id": "asset-1", "category": "Blog", "tags": ["seo", "ia"]}

        resp = await client.patch(f"{API}/items/asset/asset-1", json={"tags": None})
        assert resp.json()["tags"] == []
        assert resp.json()["category"] == "Blog"   # left out → unchanged

    async def test_cannot_label_chapter_or_foreign_items(self, client, repos):
        _seed_content(repos)
        assert (await client.patch(f"{API}/items/chapter/ch-1", json={"tags": ["x"]})).status_code == 422
        assert (await client.patch(f"{API}/items/template/tpl-pub", json={"tags": ["x"]})).status_code == 403
        assert (await client.patch(f"{API}/items/book/nope", json={"tags": ["x"]})).status_code == 404
        assert (await client.patch(f"{API}/items/book/book-1", json={})).status_code == 422
        assert (await client.patch(f"{API}/items/book/book-1", json={"category": "x" * 51})).status_code == 422


# ── Search ────────────────────────────────────────────────────────────────────
class TestSearch:
    async def test_lists_everything_without_query(self, client, repos):
        _seed_content(repos)
        body = (await client.get(API)).json()
        ids = {(i["type"], i["id"]) for i in body["items"]}
        assert ids == {("book", "book-1"), ("asset", "asset-1"), ("template", "tpl-1"),
                       ("template", "tpl-pub"), ("publication", "pub-1"), ("brand_asset", "ba-1")}
        assert body["total"] == 6
        shared = next(i for i in body["items"] if i["id"] == "tpl-pub")
        assert shared["editable"] is False
        repos["books"].get_chapters.assert_not_awaited()   # chapters only on a text search

    async def test_query_matches_without_accents_and_ranks_title_first(self, client, repos):
        _seed_content(repos)
        body = (await client.get(API, params={"q": "campana"})).json()
        ids = [i["id"] for i in body["items"]]
        # titles first (book, publication, public template); never another user's private template
        assert set(ids) == {"book-1", "pub-1", "tpl-pub"}
        assert "tpl-other" not in ids

    async def test_query_searches_chapter_text_with_excerpt(self, client, repos):
        _seed_content(repos)
        body = (await client.get(API, params={"q": "inteligencia artificial"})).json()
        assert [(i["type"], i["id"]) for i in body["items"]] == [("chapter", "ch-1")]
        item = body["items"][0]
        assert "inteligencia artificial" in item["excerpt"]
        assert item["bookId"] == "book-1"
        assert item["tags"] == ["ia"]          # inherited from the book
        assert item["extra"]["bookTitle"] == "Guía de Campañas B2B"

    async def test_all_tokens_must_match(self, client, repos):
        _seed_content(repos)
        assert (await client.get(API, params={"q": "fintech retención"})).json()["total"] == 1
        assert (await client.get(API, params={"q": "fintech campaña"})).json()["total"] == 0

    async def test_filters_and_facets(self, client, repos):
        _seed_content(repos)
        body = (await client.get(API, params={"type": "brand_asset"})).json()
        assert [i["id"] for i in body["items"]] == ["ba-1"]
        facet_types = {f["value"]: f["count"] for f in body["facets"]["types"]}
        assert facet_types["template"] == 2          # facets ignore the type filter

        assert [i["id"] for i in (await client.get(API, params={"tag": "#Azul"})).json()["items"]] == ["ba-1"]
        assert [i["id"] for i in (await client.get(API, params={"category": "ventas"})).json()["items"]] == ["book-1"]
        tags = {f["value"] for f in body["facets"]["tags"]}
        assert {"ia", "fintech", "logo", "azul"} <= tags

    async def test_multiple_types_and_pagination(self, client, repos):
        _seed_content(repos)
        body = (await client.get(API, params=[("type", "book"), ("type", "asset"), ("limit", "1")])).json()
        assert body["total"] == 2 and len(body["items"]) == 1

    async def test_broken_book_does_not_break_search(self, client, repos):
        _seed_content(repos)
        repos["books"].get_chapters = AsyncMock(side_effect=RuntimeError("boom"))
        resp = await client.get(API, params={"q": "campaña"})
        assert resp.status_code == 200


# ── Service helpers ───────────────────────────────────────────────────────────
def test_normalize_and_excerpt():
    assert lib.normalize("Campaña ÉXITO") == "campana exito"
    body = "x" * 300 + " la campaña clave " + "y" * 300
    ex = lib._excerpt(body, ["campana"])
    assert ex.startswith("…") and ex.endswith("…") and "campaña" in ex


def test_recent_first_when_scores_tie():
    old = lib.from_asset({"id": "a", "title": "Uno", "updatedAt": datetime(2025, 1, 1, tzinfo=timezone.utc)})
    new = lib.from_asset({"id": "b", "title": "Dos", "updatedAt": datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=1)})
    assert [e.item.id for e in lib.search([old, new], None)] == ["b", "a"]
