"""Eventos do agente (ADR 0006, decisão 2): o que acorda o agente, guardado no banco.

Na fase 0 o laço grava quatro tipos (`KINDS`) e o despachante (`handlers.py`) marca cada um: `tratado` quando uma
regra cuidou dele, `ignorado` quando ainda não há regra para o tipo, `falhou` quando a regra quebrou. A partir da
fase 1 o cérebro passa a tratar alguns tipos.

`dedupe_key` é única: o mesmo acontecimento (a mesma tarefa, a mesma hora, a mesma manhã) entra uma vez só, mesmo
que o laço passe por ele de novo depois de um reinício.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError

from studio.db import session_scope
from studio.ids import new_id
from studio.models import AgentEvent

log = logging.getLogger(__name__)

APP_SUBIU = "app_subiu"
RELOGIO = "relogio"
MANHA = "manha"
JOB_TERMINOU = "job_terminou"

KINDS: dict[str, str] = {
    APP_SUBIU: "O app abriu",
    RELOGIO: "Relógio",
    MANHA: "Rotina da manhã",
    JOB_TERMINOU: "Tarefa terminou",
}
STATUSES = ("novo", "tratado", "ignorado", "falhou")
KEEP_DAYS = 30  # o laço apaga eventos mais velhos que isto, uma vez por dia
NOTE_MAX = 500


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def event_dict(row: AgentEvent) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "label": KINDS.get(row.kind, row.kind),
        "channel_id": row.channel_id,
        "payload": row.payload or {},
        "status": row.status,
        "note": row.note or "",
        "created_at": _iso(row.created_at),
        "handled_at": _iso(row.handled_at),
    }


def emit(kind: str, payload: dict[str, Any] | None = None, *, channel_id: str | None = None,
         dedupe_key: str | None = None, now: datetime | None = None) -> str | None:
    """Grava um evento novo. Devolve o id, ou None se o mesmo acontecimento (`dedupe_key`) já foi gravado."""
    with session_scope() as s:
        if dedupe_key and s.query(AgentEvent.id).filter(AgentEvent.dedupe_key == dedupe_key).first():
            return None
    event_id = new_id("evt")
    try:
        with session_scope() as s:
            s.add(AgentEvent(id=event_id, kind=kind, channel_id=channel_id, payload=payload or {},
                             dedupe_key=dedupe_key, status="novo", created_at=now or datetime.now(UTC)))
    except IntegrityError:
        return None  # outra thread gravou a mesma chave entre a consulta e a gravação
    return event_id


def pending(limit: int = 100) -> list[dict[str, Any]]:
    """Eventos ainda não tratados, do mais antigo para o mais novo."""
    with session_scope() as s:
        rows = (s.query(AgentEvent).filter(AgentEvent.status == "novo")
                .order_by(AgentEvent.created_at, AgentEvent.id).limit(limit).all())
        return [event_dict(r) for r in rows]


def mark(event_id: str, status: str, note: str = "", now: datetime | None = None) -> None:
    if status not in STATUSES:
        raise ValueError(f"status de evento desconhecido: {status}")
    with session_scope() as s:
        row = s.get(AgentEvent, event_id)
        if row is None:
            return
        row.status = status
        row.note = (note or "")[:NOTE_MAX]
        row.handled_at = now or datetime.now(UTC)


def recent(limit: int = 50, kind: str | None = None, exclude: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Os eventos mais novos primeiro (`exclude`: tipos que ficam de fora, como o relógio de hora em hora)."""
    with session_scope() as s:
        query = s.query(AgentEvent)
        if kind:
            query = query.filter(AgentEvent.kind == kind)
        if exclude:
            query = query.filter(AgentEvent.kind.notin_(exclude))
        rows = query.order_by(AgentEvent.created_at.desc(), AgentEvent.id.desc()).limit(limit).all()
        return [event_dict(r) for r in rows]


def counts_since(since: datetime) -> dict[str, int]:
    """Quantos eventos de cada tipo desde `since`."""
    with session_scope() as s:
        rows = s.query(AgentEvent.kind).filter(AgentEvent.created_at >= since).all()
    counts: dict[str, int] = {}
    for (kind,) in rows:
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def prune(now: datetime | None = None, keep_days: int = KEEP_DAYS) -> int:
    """Apaga os eventos com mais de `keep_days` dias. Devolve quantos saíram."""
    limit = (now or datetime.now(UTC)) - timedelta(days=keep_days)
    with session_scope() as s:
        return s.query(AgentEvent).filter(AgentEvent.created_at < limit).delete(synchronize_session=False)
