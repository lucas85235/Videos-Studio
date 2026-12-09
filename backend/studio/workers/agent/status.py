"""Resumo do agente para a página Hoje (`GET /api/agent/status`, ADR 0006, fase 0)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from studio.workers.agent import events, install, power, runtime, state

RECENT_EVENTS = 15


def summary(refresh: bool = False, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    st = state.get_state()
    midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    keep_awake = bool(st["keep_awake"])
    return {
        "runtime": runtime.health(now),
        "heartbeat": st["heartbeat"],
        "heartbeat_age_s": state.heartbeat_age_s(now, st),
        "first_beat": st["first_beat"],
        "uptime": state.uptime(now, 7, st),
        "gaps": state.recent_gaps(10, st),
        "last_error": st["last_error"],
        "last_error_at": st["last_error_at"],
        "keep_awake": keep_awake,
        "events_today": events.counts_since(midnight),
        "recent_events": events.recent(RECENT_EVENTS, exclude=(events.RELOGIO,)),
        "power": power.check(keep_awake, refresh),
        "install": install.status(refresh),
    }
