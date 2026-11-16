"""Celery task that runs the multi-agent pipeline (RF-MKT-03).

One task chains the four agents of app/services/orchestrator.py. After each
stage the run document is updated (status, timing, hand-off summary and output),
so the UI shows the pipeline advancing and what every agent passed on.

  * pauseAfterResearch → the run stops in "waiting_review" after the dossier;
    POST /orchestration/runs/{id}/continue starts it again from "writing".
  * a failed stage leaves the earlier outputs in place; .../retry starts again
    from the failed stage (no Celery auto-retry: it would redo every stage).

The article is saved as an AI asset (type "article", review pending: RF-05/10
still decide) and the infographic as a second asset.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from celery import Task

from app.services import orchestrator as orch
from app.services import web_fetch
from app.services.firestore_service import agent_runs_repo, assets_repo, jobs_repo, now_utc
from app.workers.celery_app import celery_app
from app.workers.runner import run_sync

logger = logging.getLogger(__name__)

PROGRESS = {"research": 25, "writing": 50, "seo": 75, "design": 95}


# One shared event loop per worker process (see app/workers/runner.py).
_run = run_sync


def _stage(run: Dict[str, Any], key: str) -> Dict[str, Any]:
    return next(s for s in run["stages"] if s["key"] == key)


def _allowed(run: Dict[str, Any]) -> str:
    dossier = _stage(run, "research").get("output") or {}
    extra = orch.dossier_text(dossier) if dossier else ""
    return orch.sources_text(run.get("sources") or []) + "\n\n" + extra


# ── Stages ────────────────────────────────────────────────────────────────────
async def _research(run: Dict[str, Any]) -> tuple:
    brief = run["brief"]
    pages = await web_fetch.fetch_all([str(u) for u in brief.get("urls") or []][:orch.MAX_URLS])
    sources = orch.build_sources(brief, run.get("bookSource"), pages)
    run["sources"] = sources
    dossier = await orch.research(brief, sources, brief.get("language") or "Español")
    failed = [p for p in pages if p.get("error")]
    return dossier, orch.research_summary(dossier, failed), {"sources": sources}


async def _writing(run: Dict[str, Any]) -> tuple:
    brief = run["brief"]
    dossier = _stage(run, "research")["output"]
    out = await orch.write(brief, dossier, brief.get("language") or "Español", brief.get("tone") or "professional")
    fields = {"title": out["title"], "content": out["html"], "mimeType": "text/html", "status": "ready", "error": None}
    if run.get("assetId"):
        await assets_repo.update(run["assetId"], fields)
        asset_id = run["assetId"]
    else:
        asset = await assets_repo.create({
            **fields, "type": "article", "userId": run["userId"], "language": brief.get("language"),
            "source": "orchestration", "runId": run["id"], "brief": {"topic": brief["topic"]},
        })
        asset_id = asset["id"]
    output = {k: out[k] for k in ("title", "words", "unsupportedFigures")}
    return output, orch.writing_summary(out), {"assetId": asset_id}


async def _seo(run: Dict[str, Any]) -> tuple:
    asset = await assets_repo.get(run["assetId"])
    if not asset:
        raise orch.AgentError("El artículo ya no existe.")
    dossier = _stage(run, "research")["output"]
    keyword = dossier.get("focusKeyword") or run["brief"].get("focusKeyword") or ""
    out = await orch.seo_review(asset["content"], asset.get("title") or "", keyword,
                                run["brief"].get("language") or "Español", _allowed(run))
    update: Dict[str, Any] = {"seo": {**out["seo"], "updatedAt": now_utc()}}
    if out["rewritten"]:
        update["content"] = out["html"]
    await assets_repo.update(run["assetId"], update)
    output = {k: out.get(k) for k in ("scoreBefore", "scoreText", "scoreAfter", "grade", "rounds", "rewritten",
                                      "discarded", "pending", "metaError")}
    output["seo"] = {k: v for k, v in out["seo"].items() if k != "lastScore"}
    return output, orch.seo_summary(out), {}


async def _design(run: Dict[str, Any]) -> tuple:
    asset = await assets_repo.get(run["assetId"])
    if not asset:
        raise orch.AgentError("El artículo ya no existe.")
    brief = run["brief"]
    out = await orch.design(asset.get("title") or "", asset["content"], brief.get("language") or "Español", _allowed(run))
    fields = {"title": f"Infografía — {asset.get('title') or brief['topic']}"[:200],
              "content": orch.infographic_json(out), "mimeType": "application/json", "status": "ready", "error": None}
    if run.get("infographicAssetId"):
        await assets_repo.update(run["infographicAssetId"], fields)
        info_id = run["infographicAssetId"]
    else:
        info = await assets_repo.create({**fields, "type": "infographic", "userId": run["userId"],
                                         "language": brief.get("language"), "source": "orchestration",
                                         "runId": run["id"]})
        info_id = info["id"]
    await assets_repo.update(run["assetId"], {"designBrief": {"featuredImage": out["featuredImage"],
                                                              "imageSuggestions": out["imageSuggestions"]}})
    output = {"featuredImage": out["featuredImage"], "imageSuggestions": out["imageSuggestions"],
              "infographicSections": len(out["infographic"]["sections"])}
    return output, orch.design_summary(out), {"infographicAssetId": info_id}


STAGE_FN = {"research": _research, "writing": _writing, "seo": _seo, "design": _design}


# ── Pipeline ──────────────────────────────────────────────────────────────────
async def _save(run: Dict[str, Any], **fields) -> None:
    run.update(fields)
    await agent_runs_repo.update(run["id"], {"stages": run["stages"], **fields})


async def run_pipeline(job_id: str, run_id: str, start: str = "research") -> Optional[str]:
    """Run the stages from `start`. Returns the final run status."""
    run = await agent_runs_repo.get(run_id)
    if not run:
        await jobs_repo.fail_job(job_id, "La corrida no existe.")
        return None
    keys = orch.STAGE_KEYS[orch.STAGE_KEYS.index(start):]
    for key in keys:                                   # stages to (re)do start from scratch
        _stage(run, key).update(status="pending", startedAt=None, finishedAt=None, summary=None, error=None)
    await _save(run, status="running", error=None)

    for key in keys:
        stage = _stage(run, key)
        stage.update(status="running", startedAt=now_utc())
        await _save(run)
        try:
            output, summary, run_fields = await STAGE_FN[key](run)
        except Exception as exc:                       # noqa: BLE001 — every failure is shown on the stage
            logger.exception("orchestration run=%s stage=%s failed", run_id, key)
            message = str(exc) if isinstance(exc, orch.AgentError | ValueError) else "Error inesperado del agente."
            stage.update(status="failed", finishedAt=now_utc(), error=message[:300])
            await _save(run, status="failed", error=f"{stage['agent']}: {message}"[:300])
            await jobs_repo.fail_job(job_id, message)
            return "failed"
        stage.update(status="done", finishedAt=now_utc(), summary=summary, output=output)
        await _save(run, **run_fields)
        await jobs_repo.update_progress(job_id, PROGRESS[key], "processing")
        if key == "research" and run.get("pauseAfterResearch") and start == "research":
            await _save(run, status="waiting_review")
            await jobs_repo.complete_job(job_id, {"runId": run_id, "status": "waiting_review"})
            return "waiting_review"

    await _save(run, status="done")
    await jobs_repo.complete_job(job_id, {"runId": run_id, "assetId": run.get("assetId"),
                                          "infographicAssetId": run.get("infographicAssetId")})
    return "done"


@celery_app.task(bind=True, max_retries=0, queue="llm")
def task_run_orchestration(self: Task, job_id: str, run_id: str, start: str = "research"):
    _run(run_pipeline(job_id, run_id, start))
