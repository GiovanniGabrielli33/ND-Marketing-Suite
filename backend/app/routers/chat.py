"""Chat router — stateless AI conversation endpoint backed by Gemini."""
from __future__ import annotations

from typing import List, Literal, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.dependencies.auth import CurrentUser, get_current_user
from app.schemas.limits import PROMPT, SHORT
from app.services import rag
from app.services.domain_guard import classify_scope
from app.services.gemini_service import chat_response
from app.services.brand_service import brand_context, load_brand

router = APIRouter(prefix="/chat", tags=["Chat"])


class ChatMessage(BaseModel):
    role:    Literal["user", "assistant"]
    content: str = Field(..., max_length=20_000)   # AI answers can be long


class ChatRequest(BaseModel):
    session_id: str = Field(..., max_length=SHORT)
    message:    str = Field(..., min_length=1, max_length=PROMPT)
    history:    Optional[List[ChatMessage]] = Field(default_factory=list, max_length=20)


class ChatResponse(BaseModel):
    response:   str
    session_id: str


@router.post("", response_model=ChatResponse)
async def send_chat_message(
    body: ChatRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """
    Send a message to the AI assistant and return the reply.
    History is passed by the client (last N messages) — no server-side state.
    """
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    history = [{"role": m.role, "content": m.content} for m in (body.history or [])]
    # Scope guard: anything that is not marketing is redirected before it reaches the answering model.
    verdict = await classify_scope(body.message, history)
    if not verdict.in_scope:
        return ChatResponse(response=verdict.reply, session_id=body.session_id)
    # RAG (never gates the answer): fragments of the curated knowledge base (official sources) and of the user's
    # own library that are relevant to this question.
    knowledge_excerpts = await rag.retrieve_knowledge(body.message, history)
    excerpts = await rag.retrieve_for_chat(user.sub, body.message, history)
    context = {k: v for k, v in (("knowledge_base", knowledge_excerpts), ("user_library", excerpts)) if v}
    # RF-MKT-07: the assistant follows the account's brand guidelines too.
    with brand_context(await load_brand(user.sub)):
        reply = await chat_response(body.message, history, context or None)

    return ChatResponse(response=reply, session_id=body.session_id)
