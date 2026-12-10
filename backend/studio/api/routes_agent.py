"""Rotas do agente (ADR 0006): o resumo para a página Hoje e os eventos que acordaram o agente."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from studio.workers.agent import events, status

router = APIRouter(prefix="/api/agent", tags=["agente"])


@router.get("/status")
def get_status() -> dict[str, Any]:
    return status.summary()


@router.get("/events")
def list_events(limit: int = Query(default=50, ge=1, le=500), kind: str | None = None) -> list[dict[str, Any]]:
    return events.recent(limit, kind)
