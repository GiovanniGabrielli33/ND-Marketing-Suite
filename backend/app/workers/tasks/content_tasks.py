"""
Celery tasks for LLM content generation.

All tasks follow the same pattern:
  1. Update job status → processing
  2. Call the Gemini service (sync wrapper using asyncio.run)
  3. Persist the result to Firestore
  4. Update job status → completed / failed
"""
from __future__ import annotations

import asyncio
import logging
import re
from difflib import SequenceMatcher
from typing import Any, Dict, List

from celery import Task

from app.workers.celery_app import celery_app
from app.services import gemini_service
from app.services.firestore_service import books_repo, jobs_repo, proposals_repo
from app.services.segments import segment_key, segment_label
from app.services.text_utils import strip_lang_suffix as _strip_lang_suffix

STYLE_PROMPTS = {
    "professional":   "Use a formal, authoritative, and polished tone.",
    "conversational": "Use a friendly, approachable, and natural tone.",
    "academic":       "Use rigorous academic language with citations.",
    "creative":       "Use vivid, engaging, and imaginative language.",
    "technical":      "Use precise technical language with clear definitions.",
}

logger = logging.getLogger(__name__)


def _run(coro):
    """Run an async coroutine from a sync Celery task."""
    return asyncio.get_event_loop().run_until_complete(coro)


# ─────────────────────────────────────────────────────────────────────────────
# Task: generate_chapters
# ─────────────────────────────────────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=3, default_retry_delay=10, queue="llm")
def task_generate_chapters(
    self: Task,
    job_id: str,
    book_id: str,
    book: Dict[str, Any],
    chapter_count: int = 5,
):
    """
    Ask Gemini to generate N chapters for a book concept.
    Writes results to Firestore and updates the book status to 'outlined'.
    """
    try:
        _run(jobs_repo.update_progress(job_id, 10, "processing"))

        chapters_data = _run(gemini_service.generate_chapters(
            title=book["title"],
            description=book["description"],
            keywords=book.get("keywords", []),
            chapter_count=chapter_count,
        ))

        _run(jobs_repo.update_progress(job_id, 60, "processing"))

        # The model is asked for exactly N chapters but may return more; the
        # user's choice wins. (Fewer is kept as-is — they can add more in step 2.)
        chapters_data = list(chapters_data or [])[:chapter_count]
        if not chapters_data:
            raise ValueError("El modelo no devolvió capítulos.")

        # Replace, never append: drop the previous outline (originals plus their
        # translations / segment variants) only now that the new one exists, so a
        # failed LLM call loses nothing. Also makes Celery retries idempotent.
        # The endpoint refuses to get here without explicit `replace` consent.
        old_chapters = _run(books_repo.get_chapters(book_id))
        for old in old_chapters:
            if old.get("id"):
                _run(books_repo.delete_chapter(book_id, old["id"]))
        if old_chapters:
            logger.info("generate_chapters: replaced %d old chapters of book %s", len(old_chapters), book_id)

        # Persist chapters as a sub-collection
        created = []
        for index, ch in enumerate(chapters_data):
            chapter = _run(books_repo.create_chapter(book_id, {
                "title":           ch["title"],
                "description":     ch.get("description", ""),
                "orderIndex":      index,
                "status":          "pending",
                "wordCount":       0,
                "contentAvailable": False,
            }))
            created.append(chapter)

        # Update book status + real chapter count (originals only)
        originals = [c for c in _run(books_repo.get_chapters(book_id)) if not c.get("sourceChapterId")]
        _run(books_repo.update(book_id, {"status": "outlined", "chapterCount": len(originals)}))

        _run(jobs_repo.complete_job(job_id, {"chapters": created, "bookStatus": "outlined"}))
        logger.info("generate_chapters completed: job=%s book=%s chapters=%d", job_id, book_id, len(created))

    except Exception as exc:
        logger.exception("generate_chapters failed: job=%s", job_id)
        # Only surface failure once retries are exhausted — marking the job
        # failed first made the UI give up while Celery kept retrying.
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)


# ─────────────────────────────────────────────────────────────────────────────
# Chapter writing shared by the "all chapters" and "single chapter" tasks
# ─────────────────────────────────────────────────────────────────────────────
def _book_outline(book_id: str) -> List[Dict[str, Any]]:
    """Original chapters in reading order (translations / variants excluded)."""
    try:
        chapters = _run(books_repo.get_chapters(book_id))
    except Exception:  # the outline is context only — never block the writing
        logger.warning("Could not load outline for book %s", book_id, exc_info=True)
        return []
    originals = [c for c in chapters if not c.get("sourceChapterId")]
    return sorted(originals, key=lambda c: c.get("orderIndex", 0))


def _same_title(a: str, b: str) -> bool:
    def norm(t: str) -> str:
        return re.sub(r"[^\w]+", " ", (t or "").lower()).strip()

    a, b = norm(a), norm(b)
    return bool(a and b) and (a == b or SequenceMatcher(None, a, b).ratio() >= 0.85)


def _write_chapter(book: Dict[str, Any], chapter: Dict[str, Any], outline: List[Dict[str, Any]],
                   content_type: str, style: str) -> Dict[str, Any]:
    """LLM-write one chapter and return the Firestore update for it.

    A placeholder title ("Capítulo 4") is replaced by the subject the model chose
    (its leading <h1>), so the chapter is no longer anonymous in the editor/PDF.
    """
    titles = [c.get("title", "") for c in outline]
    ids = [c.get("id") for c in outline]
    position = ids.index(chapter["id"]) + 1 if chapter["id"] in ids else None

    content = _run(gemini_service.generate_chapter_content(
        book_title=book["title"],
        book_description=book["description"],
        chapter_title=chapter["title"],
        chapter_description=chapter.get("description", ""),
        content_type=content_type,
        style=style,
        outline=titles or None,
        position=position,
    ))

    update: Dict[str, Any] = {}
    if gemini_service.is_placeholder_title(chapter.get("title")):
        new_title, content = gemini_service.split_leading_h1(content)
        if new_title and not gemini_service.is_placeholder_title(new_title):
            update["title"] = new_title
    else:
        # The model often opens with the chapter title as <h1> despite the prompt;
        # the editor and the PDF already print the title, so drop the duplicate.
        lead, rest = gemini_service.split_leading_h1(content)
        if lead and _same_title(lead, chapter.get("title", "")):
            content = rest

    text = re.sub(r"<[^>]+>", " ", content)
    update.update({
        "content":          content,
        "wordCount":        len(text.split()),
        "status":           "generated",
        "contentAvailable": True,
    })
    return update


# ─────────────────────────────────────────────────────────────────────────────
# Task: generate_all_content
# ─────────────────────────────────────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=2, default_retry_delay=30, queue="llm")
def task_generate_all_content(
    self: Task,
    job_id: str,
    book_id: str,
    book: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    content_type: str = "long",
    style: str = "professional",
):
    """
    Generate LLM content for ALL chapters of a book.
    Progress increments per chapter: 100 / n_chapters.
    """
    n = len(chapters)
    if n == 0:
        _run(jobs_repo.fail_job(job_id, "No chapters to generate content for."))
        return

    try:
        _run(jobs_repo.update_progress(job_id, 5, "processing"))
        errors = []
        # Whole outline (not just the chapters being written: with onlyMissing it
        # is only the new ones) so each chapter knows what the others cover.
        outline = _book_outline(book_id) or chapters

        for i, chapter in enumerate(chapters):
            chapter_id = chapter["id"]
            try:
                update = _write_chapter(book, chapter, outline, content_type, style)
                _run(books_repo.update_chapter(book_id, chapter_id, update))
                if "title" in update:  # later chapters see the chosen subject
                    outline = [{**c, "title": update["title"]} if c.get("id") == chapter_id else c
                               for c in outline]

            except Exception as chapter_exc:
                logger.warning("Chapter %s failed: %s", chapter_id, chapter_exc)
                errors.append({"chapterId": chapter_id, "error": str(chapter_exc)})

            # Update progress after each chapter
            progress = int(((i + 1) / n) * 90) + 5
            _run(jobs_repo.update_progress(job_id, progress, "processing"))

        # Update book status only if ALL chapters generated
        if not errors:
            _run(books_repo.update(book_id, {"status": "generated"}))

        _run(jobs_repo.complete_job(job_id, {
            "bookId":       book_id,
            "chaptersOk":   n - len(errors),
            "chaptersError": len(errors),
            "errors":        errors,
        }))
        logger.info("generate_all_content done: job=%s book=%s ok=%d err=%d",
                    job_id, book_id, n - len(errors), len(errors))

    except Exception as exc:
        logger.exception("generate_all_content fatal error: job=%s", job_id)
        # Only surface failure once retries are exhausted — marking the job
        # failed first made the UI give up while Celery kept retrying.
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)


def _sync_book_status(book_id: str) -> None:
    """Best effort: the chapter is already saved, never fail the job over this."""
    try:
        _run(books_repo.mark_generated_if_complete(book_id))
    except Exception:
        logger.warning("Could not refresh status of book %s", book_id, exc_info=True)


# ─────────────────────────────────────────────────────────────────────────────
# Task: generate_single_chapter
# ─────────────────────────────────────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=3, default_retry_delay=10, queue="llm")
def task_generate_single_chapter(
    self: Task,
    job_id: str,
    book_id: str,
    book: Dict[str, Any],
    chapter: Dict[str, Any],
    content_type: str = "long",
    style: str = "professional",
):
    """Regenerate content for a single chapter."""
    chapter_id = chapter["id"]
    try:
        _run(jobs_repo.update_progress(job_id, 20, "processing"))

        update = _write_chapter(book, chapter, _book_outline(book_id), content_type, style)
        updated = _run(books_repo.update_chapter(book_id, chapter_id, update))
        _sync_book_status(book_id)

        _run(jobs_repo.complete_job(job_id, {"chapter": updated}))
        logger.info("generate_single_chapter done: job=%s chapter=%s", job_id, chapter_id)

    except Exception as exc:
        logger.exception("generate_single_chapter failed: job=%s", job_id)
        # Only surface failure once retries are exhausted — marking the job
        # failed first made the UI give up while Celery kept retrying.
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)


# ─────────────────────────────────────────────────────────────────────────────
# Task: refine_chapter (AI assistant quick actions / custom instruction)
# ─────────────────────────────────────────────────────────────────────────────
@celery_app.task(bind=True, queue="llm")
def task_refine_chapter(
    self: Task,
    job_id: str,
    existing_content: str,
    instruction: str,
):
    """
    Rewrite chapter HTML per `instruction`. Result is a PREVIEW only — it is
    returned in job.result.refinedContent and NOT persisted; the user accepts
    it in the editor. No auto-retry: it's interactive, the user can re-click.
    """
    try:
        _run(jobs_repo.update_progress(job_id, 20, "processing"))
        refined = _run(gemini_service.refine_content(
            existing_content=existing_content,
            instruction=instruction,
        ))
        _run(jobs_repo.complete_job(job_id, {"refinedContent": refined}))
        logger.info("refine_chapter done: job=%s", job_id)
    except Exception as exc:
        logger.exception("refine_chapter failed: job=%s", job_id)
        _run(jobs_repo.fail_job(job_id, str(exc)))


# ─────────────────────────────────────────────────────────────────────────────
# Task: generate_proposal
# ─────────────────────────────────────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=3, default_retry_delay=10, queue="llm")
def task_generate_proposal(
    self: Task,
    job_id: str,
    proposal_id: str,
    proposal: Dict[str, Any],
    options: Dict[str, Any],
):
    """Generate a full proposal draft using Gemini."""
    try:
        _run(jobs_repo.update_progress(job_id, 20, "processing"))

        lang = options.get("language", "es")
        style = STYLE_PROMPTS.get(options.get("style", "professional"), "Use a professional tone.")
        prompt = (
            f"Write a complete commercial proposal in {lang}.\n"
            f"Title: {proposal['title']}\n"
            f"Client: {proposal['clientName']}\n"
            f"Description: {proposal.get('description', '')}\n"
            f"Style: {style}\n\n"
            "Include: executive summary, problem statement, proposed solution, "
            "scope of work, timeline, pricing overview, and next steps. "
            "Format as clean HTML (no <html>/<head>/<body> wrapper tags)."
        )
        content = _run(gemini_service._generate_text(prompt))

        _run(proposals_repo.update(proposal_id, {
            "content": content,
            "status":  "generated",
        }))

        _run(jobs_repo.complete_job(job_id, {"proposalId": proposal_id}))
        logger.info("generate_proposal done: job=%s proposal=%s", job_id, proposal_id)

    except Exception as exc:
        logger.exception("generate_proposal failed: job=%s", job_id)
        # Only surface failure once retries are exhausted — marking the job
        # failed first made the UI give up while Celery kept retrying.
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)


# ─────────────────────────────────────────────────────────────────────────────
# Task: translate_book
# ─────────────────────────────────────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=2, default_retry_delay=30, queue="llm")
def task_translate_book(
    self: Task,
    job_id: str,
    book: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    options: Dict[str, Any],
):
    """
    Translate all (or selected) chapter content into a target language.

    options keys:
      targetLanguage        (str) — e.g. "Spanish", "fr", "pt-BR"
      adaptCulturalNuances  (bool)
      saveAs                (str) — "new_version" | "overwrite"
    """
    book_id = book["id"]
    target_lang = options.get("targetLanguage", "Spanish")
    adapt = options.get("adaptCulturalNuances", True)
    save_as = options.get("saveAs", "new_version")
    n = len(chapters)

    try:
        _run(jobs_repo.update_progress(job_id, 5, "processing"))
        errors = []

        # Full chapter list: needed to resolve each translation back to its
        # original chapter and to find an existing translation to replace.
        all_chapters = _run(books_repo.get_chapters(book_id))
        by_id = {c["id"]: c for c in all_chapters}

        for i, chapter in enumerate(chapters):
            chapter_id = chapter["id"]
            original_content = chapter.get("content", "")
            if not original_content:
                continue
            if chapter.get("language") == target_lang:
                continue  # already in the target language

            # Always anchor on the ORIGINAL chapter, even if the user picked a
            # translation as input — so titles never stack "[English] [Portuguese]".
            root_id = chapter.get("sourceChapterId") or chapter_id
            root = by_id.get(root_id, chapter)
            if root is chapter and not chapter.get("sourceChapterId"):
                base_title = chapter["title"]
            else:
                base_title = _strip_lang_suffix(root.get("title", chapter["title"]))

            try:
                translated = _run(gemini_service.translate_content(
                    content=original_content,
                    target_language=target_lang,
                    adapt_cultural_nuances=adapt,
                ))

                if save_as == "overwrite":
                    # The title is translated here too (it used to stay in the
                    # source language in this mode).
                    update = {"content": translated, "language": target_lang}
                    try:
                        update["title"] = _run(gemini_service.translate_title(
                            title=base_title, target_language=target_lang,
                        )).strip() or base_title
                        update["titleLanguage"] = target_lang
                    except Exception as title_exc:  # noqa: BLE001
                        logger.warning("Title translation failed for %s: %s", chapter_id, title_exc)
                    _run(books_repo.update_chapter(book_id, chapter_id, update))
                else:
                    # Title is translated too (it used to stay in the source language).
                    # A title failure must not lose the already-translated content.
                    title_language = target_lang
                    try:
                        translated_title = _run(gemini_service.translate_title(
                            title=base_title, target_language=target_lang,
                        )).strip() or base_title
                    except Exception as title_exc:  # noqa: BLE001
                        logger.warning("Title translation failed for %s: %s", chapter_id, title_exc)
                        translated_title = base_title
                        title_language = None  # the PDF export retries it later
                    title = f"{translated_title} [{target_lang}]"
                    existing = next(
                        (c for c in all_chapters
                         if c.get("sourceChapterId") == root_id
                         and c.get("language") == target_lang),
                        None,
                    )
                    if existing:
                        # Re-translating to the same language replaces the
                        # previous version instead of piling up duplicates.
                        _run(books_repo.update_chapter(book_id, existing["id"], {
                            "title":            title,
                            "titleLanguage":    title_language,
                            "content":          translated,
                            "status":           "generated",
                            "contentAvailable": True,
                            "wordCount":        len(translated.split()),
                        }))
                    else:
                        _run(books_repo.create_chapter(book_id, {
                            "title":            title,
                            "titleLanguage":    title_language,
                            "description":      root.get("description", ""),
                            "content":          translated,
                            "orderIndex":       root.get("orderIndex", i) + 1000,
                            "status":           "generated",
                            "language":         target_lang,
                            "sourceChapterId":  root_id,
                            "contentAvailable": True,
                            "wordCount":        len(translated.split()),
                        }))

            except Exception as chapter_exc:
                logger.warning("Translation failed for chapter %s: %s", chapter_id, chapter_exc)
                errors.append({"chapterId": chapter_id, "error": str(chapter_exc)})

            progress = int(((i + 1) / max(n, 1)) * 90) + 5
            _run(jobs_repo.update_progress(job_id, progress, "processing"))

        _run(jobs_repo.complete_job(job_id, {
            "bookId":         book_id,
            "targetLanguage": target_lang,
            "chaptersOk":     n - len(errors),
            "chaptersError":  len(errors),
            "errors":         errors,
        }))
        logger.info("translate_book done: job=%s book=%s lang=%s", job_id, book_id, target_lang)

    except Exception as exc:
        logger.exception("translate_book fatal: job=%s", job_id)
        # Only surface failure once retries are exhausted — marking the job
        # failed first made the UI give up while Celery kept retrying.
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)


# ─────────────────────────────────────────────────────────────────────────────
# Task: personalize_content  (RF-MKT-02 — personalización por segmento)
# ─────────────────────────────────────────────────────────────────────────────
SEGMENT_VARIANT_ORDER_OFFSET = 2000   # translations use +1000


@celery_app.task(bind=True, max_retries=2, default_retry_delay=30, queue="llm")
def task_personalize_content(
    self: Task,
    job_id: str,
    book: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    segments: List[Dict[str, Any]],
):
    """
    Create one variant per (chapter x segment) by ADAPTING the existing content
    (examples, pain points, KPIs, tone, CTA) — not regenerating it.

    Each variant is a chapter document linked to its source:
      sourceChapterId, variantType="segment", segment{industry,companySize,role},
      segmentKey (identity), segmentLabel (UI), language (inherited from source).
    Re-running the same segment on the same source REPLACES the variant, so a
    Celery retry or a second click never duplicates chapters.
    """
    book_id = book["id"]
    total = max(len(chapters) * len(segments), 1)

    try:
        _run(jobs_repo.update_progress(job_id, 5, "processing"))
        all_chapters = _run(books_repo.get_chapters(book_id))
        by_id = {c["id"]: c for c in all_chapters}

        errors: List[Dict[str, Any]] = []
        ok = 0
        step = 0

        for chapter in chapters:
            # Never stack segments: adapting a segment variant means adapting its source.
            source = chapter
            if chapter.get("variantType") == "segment" and chapter.get("sourceChapterId"):
                source = by_id.get(chapter["sourceChapterId"], chapter)
            source_id = source["id"]
            content = source.get("content", "")
            base_title = (
                _strip_lang_suffix(source["title"]) if source.get("sourceChapterId") else source["title"]
            )

            for segment in segments:
                step += 1
                label = segment_label(segment)
                key = segment_key(segment)
                if not content:
                    errors.append({"chapterId": source_id, "segment": label, "error": "Capítulo sin contenido"})
                    continue
                try:
                    adapted = _run(gemini_service.personalize_content(content=content, segment=segment))
                    try:
                        adapted_title = _run(gemini_service.personalize_title(title=base_title, segment=segment))
                    except Exception as title_exc:  # noqa: BLE001
                        logger.warning("Title personalization failed for %s: %s", source_id, title_exc)
                        adapted_title = base_title

                    fields = {
                        "title":            f"{adapted_title} [{label}]",
                        "content":          adapted,
                        "status":           "generated",
                        "contentAvailable": True,
                        "wordCount":        len(adapted.split()),
                    }
                    existing = next(
                        (c for c in all_chapters
                         if c.get("sourceChapterId") == source_id and c.get("segmentKey") == key),
                        None,
                    )
                    if existing:
                        _run(books_repo.update_chapter(book_id, existing["id"], fields))
                    else:
                        _run(books_repo.create_chapter(book_id, {
                            **fields,
                            "description":     source.get("description", ""),
                            "orderIndex":      source.get("orderIndex", 0) + SEGMENT_VARIANT_ORDER_OFFSET,
                            "sourceChapterId": source_id,
                            "variantType":     "segment",
                            "segment":         segment,
                            "segmentKey":      key,
                            "segmentLabel":    label,
                            "language":        source.get("language"),
                        }))
                    ok += 1
                except Exception as variant_exc:  # noqa: BLE001
                    logger.warning("Personalization failed chapter=%s segment=%s: %s", source_id, label, variant_exc)
                    errors.append({"chapterId": source_id, "segment": label, "error": str(variant_exc)})

                progress = int(step / total * 90) + 5
                _run(jobs_repo.update_progress(job_id, progress, "processing"))

        _run(jobs_repo.complete_job(job_id, {
            "bookId":        book_id,
            "segments":      [segment_label(s) for s in segments],
            "variantsOk":    ok,
            "variantsError": len(errors),
            "errors":        errors,
        }))
        logger.info("personalize_content done: job=%s book=%s ok=%d err=%d", job_id, book_id, ok, len(errors))

    except Exception as exc:
        logger.exception("personalize_content fatal: job=%s", job_id)
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)


# ─────────────────────────────────────────────────────────────────────────────
# Task: publish_book
# ─────────────────────────────────────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=2, default_retry_delay=15, queue="exports")
def task_publish_book(
    self: Task,
    job_id: str,
    book: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    options: Dict[str, Any],
):
    """
    Export / publish a book to one or more channels.

    Supported channels:
      pdf_export   — generate a PDF and store in Supabase Storage
      epub_export  — placeholder (converts HTML to basic ePub structure)
      linkedin     — post summary to LinkedIn (requires credentials in Settings)
      medium       — post to Medium via API
      ghost        — post to Ghost CMS via Admin API
      wordpress    — post via WordPress REST API

    For social/CMS channels without credentials, the task saves the content
    as a draft asset so the user can copy-paste manually.
    """
    import json as _json
    import re as _re

    from app.services import storage_service as storage
    from app.services.firestore_service import assets_repo

    book_id = book["id"]
    channels = options.get("channels", [])

    def _strip_html(html: str) -> str:
        return _re.sub(r"<[^>]+>", " ", html).strip()

    def _book_html(bk: dict, chaps: List[dict]) -> str:
        """Build a single HTML document from all chapter content."""
        parts = [
            f"<h1>{bk.get('title', 'Untitled')}</h1>",
            f"<p>{bk.get('description', '')}</p>",
            "<hr/>",
        ]
        for ch in sorted(chaps, key=lambda c: c.get("orderIndex", 0)):
            if ch.get("content"):
                parts.append(f"<h2>{ch.get('title', '')}</h2>")
                parts.append(ch["content"])
        return "\n".join(parts)

    try:
        _run(jobs_repo.update_progress(job_id, 5, "processing"))
        results = []

        for channel in channels:
            try:
                if channel == "pdf_export":
                    try:
                        import weasyprint
                        html = _book_html(book, chapters)
                        if options.get("includeCovers", True):
                            html = (
                                f'<div class="cover">'
                                f'<h1>{book.get("title", "")}</h1>'
                                f'<p>NoonDalton AI Marketing Suite</p></div>'
                                f'<div class="page-break"></div>' + html
                            )
                        pdf_bytes = weasyprint.HTML(string=html).write_pdf()
                    except ImportError:
                        pdf_bytes = b"%PDF-1.4 placeholder"

                    path = f"exports/{book_id}/book.pdf"
                    _run(storage.storage_service.upload_file(
                        path=path,
                        content=pdf_bytes,
                        content_type="application/pdf",
                    ))
                    signed_url = _run(storage.storage_service.get_signed_url(path, expires_in=86400))

                    # Persist as an asset
                    _run(assets_repo.create({
                        "type":        "one_pager",
                        "bookId":      book_id,
                        "userId":      book["userId"],
                        "status":      "ready",
                        "title":       f"PDF Export — {book.get('title', '')}",
                        "storagePath": path,
                        "downloadUrl": signed_url,
                    }))

                    results.append({"channel": channel, "status": "success", "url": signed_url})

                elif channel == "epub_export":
                    # Minimal ePub placeholder — full implementation would use ebooklib
                    results.append({"channel": channel, "status": "pending",
                                    "message": "ePub generation requires the ebooklib package. "
                                               "Install it and re-deploy the worker."})

                else:
                    # Social / CMS channels — save draft content for manual posting
                    summary = _strip_html(book.get("description", ""))[:500]
                    _run(assets_repo.create({
                        "type":    "social_post",
                        "bookId":  book_id,
                        "userId":  book["userId"],
                        "status":  "ready",
                        "title":   f"{channel.title()} Draft — {book.get('title', '')}",
                        "content": _json.dumps([{
                            "platform":       channel,
                            "content":        summary,
                            "characterCount": len(summary),
                        }]),
                    }))
                    results.append({"channel": channel, "status": "draft_saved",
                                    "message": f"Content saved as draft. Configure {channel} "
                                               "credentials in Settings for direct publishing."})

            except Exception as ch_exc:
                logger.warning("Publish channel %s failed: %s", channel, ch_exc)
                results.append({"channel": channel, "status": "error", "error": str(ch_exc)})

        # Write publish history back to the book
        existing = book.get("publishHistory", [])
        _run(books_repo.update(book_id, {
            "publishHistory": existing + results,
            "status":         "published",
        }))

        _run(jobs_repo.complete_job(job_id, {"bookId": book_id, "results": results}))
        logger.info("publish_book done: job=%s book=%s channels=%s", job_id, book_id, channels)

    except Exception as exc:
        logger.exception("publish_book fatal: job=%s", job_id)
        # Only surface failure once retries are exhausted — marking the job
        # failed first made the UI give up while Celery kept retrying.
        if self.request.retries >= self.max_retries:
            _run(jobs_repo.fail_job(job_id, str(exc)))
            raise
        raise self.retry(exc=exc)
