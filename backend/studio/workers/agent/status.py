"""Resumo do agente para a página Hoje (`GET /api/agent/status`, ADR 0006)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from studio.workers.agent import events, runtime, state

RECENT_EVENTS = 15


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
    }
