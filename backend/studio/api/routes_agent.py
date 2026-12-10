"""Rotas do agente (ADR 0006): resumo, eventos, conversa, aprovações, diário, ciclos, ajustes e catálogo."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from studio.workers.agent import brain, catalog, chat, events, journal, settings, status

router = APIRouter(prefix="/api/agent", tags=["agente"])


@router.get("/status")
def get_status() -> dict[str, Any]:
    return status.summary()


@router.get("/events")
def list_events(limit: int = Query(default=50, ge=1, le=500), kind: str | None = None) -> list[dict[str, Any]]:
    return events.recent(limit, kind)


# Conversa ------------------------------------------------------------------------------------------------------


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=chat.TEXT_MAX)
    channel_id: str | None = Field(default=None, max_length=32)


@router.get("/messages")
def list_messages(limit: int = Query(default=60, ge=1, le=300), before: str | None = None) -> list[dict[str, Any]]:
    return chat.list_messages(limit, before)


@router.post("/messages")
def post_message(body: MessageBody) -> dict[str, Any]:
    try:
        return chat.post_user(body.text, channel_id=body.channel_id or None)
    except chat.ChatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# Ações: fila de aprovação e diário ------------------------------------------------------------------------------


class ApproveBody(BaseModel):
    args: dict[str, Any] | None = None  # argumentos editados por você (vira o sinal "editou")
    reason: str = Field(default="", max_length=2000)


class RejectBody(BaseModel):
    reason: str = Field(default="", max_length=2000)


@router.get("/actions")
def list_actions(status: str | None = Query(default=None, max_length=20), run_id: str | None = None,
                 channel_id: str | None = None, include_reads: bool = False,
                 limit: int = Query(default=50, ge=1, le=500)) -> list[dict[str, Any]]:
    return journal.list_actions(status=status, run_id=run_id, channel_id=channel_id, include_reads=include_reads,
                                limit=limit)


def _action_error(exc: Exception) -> HTTPException:
    if isinstance(exc, journal.ActionNotFound):
        return HTTPException(status_code=404, detail="ação não encontrada")
    return HTTPException(status_code=409, detail=str(exc))


@router.get("/actions/{action_id}")
def get_action(action_id: str) -> dict[str, Any]:
    try:
        return journal.get_action(action_id)
    except journal.ActionNotFound as exc:
        raise _action_error(exc) from exc


@router.post("/actions/{action_id}/approve")
def approve_action(action_id: str, body: ApproveBody | None = None) -> dict[str, Any]:
    body = body or ApproveBody()
    try:
        return journal.approve(action_id, args=body.args, reason=body.reason)
    except (journal.ActionNotFound, journal.ActionStateError) as exc:
        raise _action_error(exc) from exc


@router.post("/actions/{action_id}/reject")
def reject_action(action_id: str, body: RejectBody | None = None) -> dict[str, Any]:
    body = body or RejectBody()
    try:
        return journal.reject(action_id, reason=body.reason)
    except (journal.ActionNotFound, journal.ActionStateError) as exc:
        raise _action_error(exc) from exc


@router.get("/predictions")
def list_predictions(limit: int = Query(default=50, ge=1, le=500)) -> list[dict[str, Any]]:
    return journal.list_predictions(limit)


# Ciclos do cérebro -----------------------------------------------------------------------------------------------


class ThinkBody(BaseModel):
    kind: Literal["livre", "manha", "semana", "mes"] = "livre"
    channel_id: str | None = Field(default=None, max_length=32)


@router.get("/runs")
def list_runs(limit: int = Query(default=30, ge=1, le=200)) -> list[dict[str, Any]]:
    return brain.list_runs(limit)


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    run = brain.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="ciclo não encontrado")
    run["actions"] = journal.list_actions(run_id=run_id, include_reads=True, limit=100)
    return run


@router.post("/think")
def think(body: ThinkBody | None = None) -> dict[str, Any]:
    """Pede um ciclo agora (o botão "Pensar agora" da página Agente)."""
    from studio.workers.jobs import get_runner

    body = body or ThinkBody()
    ok, why = brain.can_think(body.kind)
    if not ok:
        raise HTTPException(status_code=409, detail=why)
    running = status.thinking()
    if running is not None:
        raise HTTPException(status_code=409, detail="o agente já está pensando")
    return get_runner().submit("agent_cycle", {"kind": body.kind, "channel_id": body.channel_id})


# Ajustes e catálogo ----------------------------------------------------------------------------------------------


class ModeBody(BaseModel):
    category: str = Field(min_length=1, max_length=30)
    mode: str | None = Field(default=None, max_length=20)  # vazio: volta ao padrão do nível
    channel_id: str | None = Field(default=None, max_length=32)


@router.get("/settings")
def get_agent_settings() -> dict[str, Any]:
    return settings.describe()


@router.put("/settings")
def put_agent_settings(body: dict[str, Any]) -> dict[str, Any]:
    try:
        settings.update(body)
    except settings.SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return settings.describe()


@router.put("/settings/mode")
def put_category_mode(body: ModeBody) -> dict[str, Any]:
    if body.category not in settings.CATEGORIES:
        raise HTTPException(status_code=422, detail=f"categoria desconhecida: {body.category}")
    try:
        settings.set_category_mode(body.category, body.mode or None, body.channel_id or None)
    except settings.SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return settings.describe()


@router.get("/catalog")
def get_catalog() -> list[dict[str, Any]]:
    return catalog.describe()
