"""Proposals router — CRUD + AI generation + export."""
from __future__ import annotations

import html
import io
from html.parser import HTMLParser
from typing import List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from app.workers.enqueue import enqueue
from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.proposal import (
    ProposalCreate, ProposalUpdate, ProposalOut, ProposalListResponse,
    GenerateProposalRequest, ExportProposalRequest,
)
from app.schemas.job import JobAccepted
from app.services.firestore_service import books_repo, proposals_repo, jobs_repo
from app.services.domain_guard import require_in_scope, subject
from app.workers.tasks.content_tasks import task_generate_proposal

router = APIRouter(prefix="/proposals", tags=["Proposals"])


def _assert_owner(proposal: dict, user: CurrentUser) -> None:
    if proposal.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")


async def _get_proposal_for_user(proposal_id: str, user: CurrentUser) -> dict:
    proposal = await proposals_repo.get(proposal_id)
    if not proposal:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    _assert_owner(proposal, user)
    return proposal


# ── List ──────────────────────────────────────────────────────────────────────
@router.get("", response_model=ProposalListResponse)
async def list_proposals(
    search: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit:  int           = Query(20, ge=1, le=100),
    offset: int           = Query(0, ge=0),
    user:   CurrentUser   = Depends(get_current_user),
):
    filters = [("userId", "==", user.sub)]
    if status:
        filters.append(("status", "==", status))
    proposals = await proposals_repo.list(
        filters=filters, order_by="updatedAt",
        order_direction="DESCENDING", limit=limit, offset=offset,
    )
    if search:
        s = search.lower()
        proposals = [p for p in proposals if s in p.get("title", "").lower() or s in p.get("clientName", "").lower()]
    total = await proposals_repo.count(filters=[("userId", "==", user.sub)])
    return ProposalListResponse(items=proposals, total=total)


# ── Create ────────────────────────────────────────────────────────────────────
@router.post("", response_model=ProposalOut, status_code=201)
async def create_proposal(
    body: ProposalCreate,
    user: CurrentUser = Depends(get_current_user),
):
    if body.bookId:
        book = await books_repo.get(body.bookId)
        if not book or book.get("userId") != user.sub:
            raise HTTPException(status_code=404, detail="Book not found.")
    data = body.model_dump()
    data["userId"] = user.sub
    data["status"] = "draft"
    data["content"] = None
    data["downloadUrl"] = None
    proposal = await proposals_repo.create(data)
    return proposal


# ── Get one ───────────────────────────────────────────────────────────────────
@router.get("/{proposal_id}", response_model=ProposalOut)
async def get_proposal(
    proposal_id: str,
    user: CurrentUser = Depends(get_current_user),
):
    return await _get_proposal_for_user(proposal_id, user)


# ── Update ────────────────────────────────────────────────────────────────────
@router.put("/{proposal_id}", response_model=ProposalOut)
async def update_proposal(
    proposal_id: str,
    body: ProposalUpdate,
    user: CurrentUser = Depends(get_current_user),
):
    await _get_proposal_for_user(proposal_id, user)
    updated = await proposals_repo.update(proposal_id, body.model_dump(exclude_none=True))
    return updated


# ── Delete ────────────────────────────────────────────────────────────────────
@router.delete("/{proposal_id}", status_code=204)
async def delete_proposal(
    proposal_id: str,
    user: CurrentUser = Depends(get_current_user),
):
    await _get_proposal_for_user(proposal_id, user)
    await proposals_repo.delete(proposal_id)


# ── Generate draft with AI ────────────────────────────────────────────────────
@router.post("/{proposal_id}/generate", response_model=JobAccepted, status_code=202)
async def generate_proposal_draft(
    proposal_id: str,
    body: GenerateProposalRequest,
    user: CurrentUser = Depends(get_current_user),
):
    proposal = await _get_proposal_for_user(proposal_id, user)
    await require_in_scope(subject(proposal, "title", "clientName", "description"))
    job = await jobs_repo.create_job(
        "proposal_generation", user.sub,
        {"proposalId": proposal_id, "title": proposal.get("title"), "clientName": proposal.get("clientName")},
    )
    await enqueue(task_generate_proposal, job, job["id"], proposal_id, proposal, body.model_dump())
    return JobAccepted(job_id=job["id"])


# ── Export (PDF / DOCX) ───────────────────────────────────────────────────────
_BLOCK_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 3, "p": 0, "li": 0, "blockquote": 0}


class _Blocks(HTMLParser):
    """HTML -> ordered [(heading level or 0, text)] for the DOCX export."""

    def __init__(self) -> None:
        super().__init__()
        self.out: List[Tuple[int, str]] = []
        self._level: Optional[int] = None
        self._buf: List[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCK_TAGS:
            self._flush()
            self._level = _BLOCK_TAGS[tag]
        elif tag == "br":
            self._buf.append("\n")

    def handle_endtag(self, tag):
        if tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        self._buf.append(data)

    def _flush(self) -> None:
        lines = (" ".join(line.split()) for line in "".join(self._buf).split("\n"))
        text = "\n".join(line for line in lines if line)
        if text:
            self.out.append((self._level or 0, text))
        self._buf, self._level = [], None

    def close(self) -> None:
        super().close()
        self._flush()


def html_blocks(content: str) -> List[Tuple[int, str]]:
    parser = _Blocks()
    parser.feed(content)
    parser.close()
    return parser.out


def build_docx(title: str, content_html: str) -> bytes:
    from docx import Document
    doc = Document()
    doc.add_heading(title, 0)
    for level, text in html_blocks(content_html):
        if level:
            doc.add_heading(text, level)
        else:
            doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@router.post("/{proposal_id}/export")
async def export_proposal(
    proposal_id: str,
    body: ExportProposalRequest,
    user: CurrentUser = Depends(get_current_user),
):
    proposal = await _get_proposal_for_user(proposal_id, user)
    title = proposal.get("title") or "Propuesta"
    content_html = proposal.get("content") or (
        f"<h1>{html.escape(title)}</h1><p>Sin contenido generado.</p>"
    )

    if body.format == "pdf":
        # Same renderer as books/assets: the content is user-editable, so the
        # PDF engine must never fetch file:// or network URLs (it would embed
        # server files such as /proc/self/environ into the PDF).
        from app.routers.book_export import render_pdf
        page = f'<!doctype html><html><head><meta charset="utf-8"></head><body>{content_html}</body></html>'
        pdf_bytes = await run_in_threadpool(render_pdf, page)
        return StreamingResponse(
            io.BytesIO(pdf_bytes),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="propuesta-{proposal_id}.pdf"'},
        )
    docx_bytes = await run_in_threadpool(build_docx, title, content_html)
    return StreamingResponse(
        io.BytesIO(docx_bytes),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="propuesta-{proposal_id}.docx"'},
    )
