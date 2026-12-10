"""Conversa com o agente (ADR 0006, decisão 7). Por enquanto só pela página Agente, no app.

A sua mensagem fica gravada e dispara um ciclo do cérebro (job `agent_cycle`, tipo `chat`). A resposta dele, os
avisos e as perguntas que ele faz sozinho entram na mesma conversa.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from studio.db import session_scope
from studio.ids import new_id
from studio.models import AgentMessage, Channel

TEXT_MAX = 4000
ROLES = ("voce", "agente")


class ChatError(ValueError):
    pass


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat().replace("+00:00", "Z")


def message_dict(row: AgentMessage) -> dict[str, Any]:
    return {"id": row.id, "role": row.role, "text": row.text, "channel_id": row.channel_id, "run_id": row.run_id,
            "refs": row.refs or {}, "created_at": _iso(row.created_at)}


def _save(role: str, text: str, *, channel_id: str | None = None, run_id: str | None = None,
          refs: dict[str, Any] | None = None) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ChatError("mensagem vazia")
    with session_scope() as s:
        if channel_id and s.get(Channel, channel_id) is None:
            raise ChatError(f"canal não encontrado: {channel_id}")
        row = AgentMessage(id=new_id("msg"), role=role, text=text[:TEXT_MAX], channel_id=channel_id, run_id=run_id,
                           refs=refs or {})
        s.add(row)
        s.flush()
        return message_dict(row)


def post_agent(text: str, *, run_id: str | None = None, refs: dict[str, Any] | None = None,
               channel_id: str | None = None) -> dict[str, Any]:
    """Mensagem do agente na conversa."""
    return _save("agente", text, run_id=run_id, refs=refs, channel_id=channel_id)


def post_user(text: str, *, channel_id: str | None = None, submit: Any = None) -> dict[str, Any]:
    """A sua mensagem: grava e põe um ciclo do cérebro na fila para responder."""
    msg = _save("voce", text, channel_id=channel_id)
    if submit is None:
        from studio.workers.jobs import get_runner

        submit = get_runner().submit
    job = submit("agent_cycle", {"kind": "chat", "message_id": msg["id"], "channel_id": channel_id})
    with session_scope() as s:
        row = s.get(AgentMessage, msg["id"])
        if row is not None:
            row.refs = {**(row.refs or {}), "job_id": job.get("id")}
            msg = message_dict(row)
    return {"message": msg, "job": job}


def get_message(message_id: str) -> dict[str, Any] | None:
    with session_scope() as s:
        row = s.get(AgentMessage, message_id)
        return message_dict(row) if row is not None else None


def list_messages(limit: int = 60, before: str | None = None) -> list[dict[str, Any]]:
    """As mensagens mais recentes (antes de `before`, um id), da mais velha para a mais nova."""
    limit = max(1, min(int(limit), 300))
    with session_scope() as s:
        q = s.query(AgentMessage)
        if before:
            pivot = s.get(AgentMessage, before)
            if pivot is not None:
                q = q.filter(AgentMessage.created_at < pivot.created_at)
        rows = q.order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc()).limit(limit).all()
        return [message_dict(r) for r in reversed(rows)]
