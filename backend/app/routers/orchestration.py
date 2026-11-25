"""Multi-agent orchestration router (RF-MKT-03).

  POST   /orchestration/runs                 start a run (research → writing → SEO → design)
  GET    /orchestration/runs                 my runs, newest first
  GET    /orchestration/runs/{id}            one run: stages, hand-offs, resulting assets (polled by the UI)
  PUT    /orchestration/runs/{id}/dossier    edit the research dossier while the run waits for review
  POST   /orchestration/runs/{id}/continue   resume after the dossier review (from "writing")
  POST   /orchestration/runs/{id}/retry      start again from the failed stage
  DELETE /orchestration/runs/{id}            delete the run record (the generated assets stay)
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Response

from app.workers.enqueue import enqueue
from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.orchestration import DossierEdit, RunCreate, RunList, RunOut
from app.services import content_agents
from app.services.domain_guard import require_in_scope, subject
from app.services import orchestrator as orch
from app.services.firestore_service import AIQuotaExceeded, agent_runs_repo, books_repo, jobs_repo
from app.workers.tasks.orchestration_tasks import task_run_orchestration

router = APIRouter(prefix="/orchestration", tags=["Orchestration"])

ACTIVE = ("queued", "running")


def _owned(run: Optional[Dict[str, Any]], user: CurrentUser) -> Dict[str, Any]:
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    if run.get("userId") != user.sub:
        raise HTTPException(status_code=403, detail="Access denied.")
    return run


def _new_stages():
    return [{"key": k, "label": label, "agent": agent, "status": "pending"} for k, label, agent in orch.STAGES]


async def _start(run: Dict[str, Any], user: CurrentUser, start: str) -> Dict[str, Any]:
    job = await jobs_repo.create_job("orchestration", user.sub, {"runId": run["id"], "start": start})
    run = await agent_runs_repo.update(run["id"], {"status": "queued", "jobId": job["id"], "error": None})
    await enqueue(task_run_orchestration, job, job["id"], run["id"], start,
                  cleanup=lambda: agent_runs_repo.update(run["id"], {"status": "failed", "error": "No se pudo iniciar."}))
    return run


@router.post("/runs", response_model=RunOut, status_code=202)
async def create_run(body: RunCreate, user: CurrentUser = Depends(get_current_user)):
    brief = body.model_dump()
    brief["urls"] = [str(u) for u in body.urls]
    brief["language"] = content_agents.language_name(body.language)
    book_source = None
    if body.bookId:
        book = await books_repo.get(body.bookId)
        if not book or book.get("userId") != user.sub:
            raise HTTPException(status_code=404, detail="Book not found.")
        chapters = await books_repo.get_chapters(body.bookId)
        book_source = {"title": book.get("title") or "Libro", "text": content_agents.book_context(book, chapters)}
        brief["bookTitle"] = book.get("title")
    await require_in_scope(subject(brief, "topic", "audience", "focusKeyword", "keywords", "instructions", "bookTitle"))
    run = await agent_runs_repo.create({
        "userId": user.sub, "status": "queued", "brief": brief, "bookSource": book_source,
        "pauseAfterResearch": body.pauseAfterResearch, "stages": _new_stages(),
        "assetId": None, "infographicAssetId": None, "error": None,
    })
    try:
        return await _start(run, user, "research")
    except AIQuotaExceeded:
        await agent_runs_repo.delete(run["id"])          # no run stuck "queued" without a job
        raise


@router.get("/runs", response_model=RunList)
async def list_runs(user: CurrentUser = Depends(get_current_user)):
    runs = await agent_runs_repo.list(filters=[("userId", "==", user.sub)], limit=100)
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    runs.sort(key=lambda r: r.get("createdAt") or oldest, reverse=True)
    return RunList(items=runs[:50], total=len(runs))


@router.get("/runs/{run_id}", response_model=RunOut)
async def get_run(run_id: str, user: CurrentUser = Depends(get_current_user)):
    return _owned(await agent_runs_repo.get(run_id), user)


@router.put("/runs/{run_id}/dossier", response_model=RunOut)
async def edit_dossier(run_id: str, body: DossierEdit, user: CurrentUser = Depends(get_current_user)):
    run = _owned(await agent_runs_repo.get(run_id), user)
    if run["status"] != "waiting_review":
        raise HTTPException(status_code=409, detail="El dossier solo se edita mientras la corrida espera tu revisión.")
    stage = next(s for s in run["stages"] if s["key"] == "research")
    dossier = dict(stage.get("output") or {})
    known = {s["id"] for s in dossier.get("sources") or []}
    for field, value in body.model_dump(exclude_none=True).items():
        if field == "facts":
            bad = [f["source"] for f in value if f["source"] not in known]
            if bad:
                raise HTTPException(status_code=422, detail=f"Fuente desconocida: {', '.join(bad)}")
            dossier["facts"] = [{"fact": " ".join(f["fact"].split()), "source": f["source"]} for f in value]
        elif isinstance(value, list):
            dossier[field] = [" ".join(v.split()) for v in value if v.strip()]
        else:
            dossier[field] = " ".join(value.split())
    stage["output"] = dossier
    stage["summary"] = (stage.get("summary") or "") + ("" if "(editado)" in (stage.get("summary") or "")
                                                       else " (editado por el usuario)")
    return await agent_runs_repo.update(run_id, {"stages": run["stages"]})


@router.post("/runs/{run_id}/continue", response_model=RunOut, status_code=202)
async def continue_run(run_id: str, user: CurrentUser = Depends(get_current_user)):
    run = _owned(await agent_runs_repo.get(run_id), user)
    if run["status"] != "waiting_review":
        raise HTTPException(status_code=409, detail="La corrida no está esperando revisión.")
    return await _start(run, user, "writing")


@router.post("/runs/{run_id}/retry", response_model=RunOut, status_code=202)
async def retry_run(run_id: str, user: CurrentUser = Depends(get_current_user)):
    run = _owned(await agent_runs_repo.get(run_id), user)
    if run["status"] != "failed":
        raise HTTPException(status_code=409, detail="Solo se puede reintentar una corrida que falló.")
    failed = next((s["key"] for s in run["stages"] if s["status"] == "failed"), "research")
    return await _start(run, user, failed)


@router.delete("/runs/{run_id}", status_code=204)
async def delete_run(run_id: str, user: CurrentUser = Depends(get_current_user)):
    run = _owned(await agent_runs_repo.get(run_id), user)
    if run["status"] in ACTIVE:
        raise HTTPException(status_code=409, detail="La corrida está en curso.")
    await agent_runs_repo.delete(run_id)
    return Response(status_code=204)
