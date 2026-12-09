"""Rotas do agente (ADR 0006, fase 0): saúde do laço, resumo para a página Hoje, eventos, ajustes e desligar."""

from __future__ import annotations

import logging
import secrets
import signal
import threading
import time
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel

from studio.workers.agent import events, files, runtime, state, status

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/agent", tags=["agente"])

EXIT_DELAY_S = 0.5  # a resposta sai antes de o servidor começar a fechar


@router.get("/health")
def health() -> dict[str, Any]:
    """O laço está vivo? Só a memória do processo, sem banco (o vigia chama de 5 em 5 min)."""
    return runtime.health()


@router.get("/status")
def get_status(refresh: bool = False) -> dict[str, Any]:
    return status.summary(refresh=refresh)


@router.get("/events")
def list_events(limit: int = Query(default=50, ge=1, le=500), kind: str | None = None) -> list[dict[str, Any]]:
    return events.recent(limit, kind)


class AgentSettingsBody(BaseModel):
    keep_awake: bool | None = None


@router.put("/settings")
def put_settings(body: AgentSettingsBody) -> dict[str, Any]:
    changes = {k: v for k, v in body.model_dump().items() if k in body.model_fields_set and v is not None}
    if changes:
        state.update_state(**changes)
        runtime.wake()  # a energia muda já, na próxima volta
    return status.summary()


def _request_exit() -> None:
    """Fecha o servidor como o Ctrl+C faria: o uvicorn termina as conexões e o `lifespan` para o laço."""

    def later() -> None:
        time.sleep(EXIT_DELAY_S)
        log.info("agente: desligando a pedido do supervisor")
        signal.raise_signal(signal.SIGINT)

    threading.Thread(target=later, name="desligar", daemon=True).start()


@router.post("/shutdown")
def shutdown(x_offscreen_token: str | None = Header(default=None)) -> dict[str, Any]:
    """Desliga o servidor. Exige o segredo de `<dados>/agente/.token` no cabeçalho `X-Offscreen-Token`: uma página
    aberta no navegador não consegue mandar esse cabeçalho para cá (o CORS só libera o Vite local)."""
    token = files.read_token()
    if not token or not x_offscreen_token or not secrets.compare_digest(token, x_offscreen_token):
        raise HTTPException(status_code=403, detail="pedido sem o segredo do agente")
    _request_exit()
    return {"ok": True}
