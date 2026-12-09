"""Resumo do agente para a página Hoje (`GET /api/agent/status`, ADR 0006)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from studio.db import session_scope
from studio.models import Job
from studio.workers.agent import events, runtime, state

RECENT_EVENTS = 15


def thinking() -> dict[str, Any] | None:
    """O ciclo do cérebro na fila ou rodando agora, se houver."""
    with session_scope() as s:
        row = (s.query(Job).filter(Job.kind == "agent_cycle", Job.status.in_(("queued", "running")))
               .order_by(Job.created_at).first())
        if row is None:
            return None
        return {"job_id": row.id, "status": row.status, "progress": row.progress, "message": row.message,
                "kind": (row.payload or {}).get("kind")}


def brain_summary(now: datetime) -> dict[str, Any]:
    """Cérebro, fila de aprovação e orçamento do dia (fase 1)."""
    from studio.workers.agent import brain, journal, settings

    st = settings.get()
    runs = brain.list_runs(1)
    return {
        "active": st["active"],
        "thinking": thinking(),
        "pending_approvals": journal.pending_count(),
        "cycles_today": brain.cycles_today(now),
        "cycles_per_day": st["cycles_per_day"],
        "last_run": runs[0] if runs else None,
    }


def summary(now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    st = state.get_state()
    midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return {
        "runtime": runtime.health(now),
        "heartbeat": st["heartbeat"],
        "heartbeat_age_s": state.heartbeat_age_s(now, st),
        "last_error": st["last_error"],
        "last_error_at": st["last_error_at"],
        "events_today": events.counts_since(midnight),
        "recent_events": events.recent(RECENT_EVENTS, exclude=(events.RELOGIO,)),
        "brain": brain_summary(now),
    }
