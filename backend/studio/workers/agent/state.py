"""Estado do agente em `AppSetting["agent"]` (ADR 0006, fase 0): batida, janelas paradas e ajustes.

A batida é gravada pelo laço a cada volta (1 min). Quando a batida anterior está mais velha que `GAP_S`, o intervalo
vira uma janela parada:
- `parado`: a batida nova é de outro processo (o app estava fechado, caiu ou o computador foi desligado);
- `suspenso`: o mesmo processo ficou sem bater (o computador suspendeu ou o laço travou).

`uptime` mede a fração do tempo no ar desde a primeira batida (no máximo os últimos 7 dias), contando também a janela
de agora quando o agente está parado. Intervalos menores que `GAP_S` (um reinício rápido) não contam.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from studio.db import session_scope
from studio.models import AppSetting

KEY = "agent"
GAP_S = 10 * 60  # batida atrasada mais que isto: o app ficou parado ou o computador suspendeu
GAPS_KEEP = 100
ERROR_MAX = 500

DEFAULTS: dict[str, Any] = {
    "heartbeat": None,  # última batida (UTC, ISO)
    "first_beat": None,  # primeira batida que este banco viu: começo da conta do tempo no ar
    "pid": None,  # processo que deu a última batida
    "process_started_at": None,  # quando o laço desse processo começou
    "jobs_cursor": None,  # tarefas terminadas até aqui já viraram eventos
    "prune_day": None,  # dia (local) da última limpeza dos eventos velhos
    "gaps": [],  # janelas paradas: {"start", "end", "minutes", "kind": "parado"|"suspenso"}
    "keep_awake": True,  # na tomada, não deixa o Windows suspender por inatividade
    "last_error": None,  # "<parte>: <erro>" da última parte do laço que quebrou
    "last_error_at": None,
}

_lock = threading.Lock()  # o laço e a API gravam o estado ao mesmo tempo


def parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def get_state() -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(AppSetting, KEY)
        value = dict(row.value or {}) if row and isinstance(row.value, dict) else {}
    return {**DEFAULTS, **value}


def _mutate(fn: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Lê, aplica `fn` (que devolve as mudanças) e grava, tudo sob o lock: uma gravação não apaga a outra."""
    with _lock, session_scope() as s:
        row = s.get(AppSetting, KEY)
        current = {**DEFAULTS, **(dict(row.value or {}) if row and isinstance(row.value, dict) else {})}
        merged = {**current, **fn(current)}
        if row is None:
            s.add(AppSetting(key=KEY, value=merged))
        else:
            row.value = merged
    return merged


def update_state(**changes: Any) -> dict[str, Any]:
    return _mutate(lambda _current: changes)


def beat(now: datetime, pid: int, process_started: datetime) -> dict[str, Any] | None:
    """Grava a batida. Devolve a janela parada que ela fechou, se houve uma."""
    gap: dict[str, Any] | None = None
    started = process_started.isoformat()

    def change(current: dict[str, Any]) -> dict[str, Any]:
        nonlocal gap
        previous = parse(current["heartbeat"])
        gaps = list(current["gaps"] or [])
        if previous is not None and (now - previous).total_seconds() > GAP_S:
            same = current["pid"] == pid and current["process_started_at"] == started
            gap = {"start": previous.isoformat(), "end": now.isoformat(),
                   "minutes": round((now - previous).total_seconds() / 60), "kind": "suspenso" if same else "parado"}
            gaps = (gaps + [gap])[-GAPS_KEEP:]
        return {"heartbeat": now.isoformat(), "first_beat": current["first_beat"] or now.isoformat(), "pid": pid,
                "process_started_at": started, "gaps": gaps}

    _mutate(change)
    return gap


def record_error(part: str, exc: BaseException, now: datetime | None = None) -> None:
    text = f"{part}: {type(exc).__name__}: {exc}"[:ERROR_MAX]
    update_state(last_error=text, last_error_at=(now or datetime.now(UTC)).isoformat())


def heartbeat_age_s(now: datetime | None = None, st: dict[str, Any] | None = None) -> float | None:
    hb = parse((st or get_state())["heartbeat"])
    if hb is None:
        return None
    return max(0.0, ((now or datetime.now(UTC)) - hb).total_seconds())


def _overlap(start: datetime, end: datetime, lo: datetime, hi: datetime) -> float:
    return max(0.0, (min(end, hi) - max(start, lo)).total_seconds())


def uptime(now: datetime | None = None, days: int = 7, st: dict[str, Any] | None = None) -> dict[str, Any]:
    """Tempo no ar na janela (desde a primeira batida, no máximo `days` dias)."""
    now = now or datetime.now(UTC)
    st = st or get_state()
    first = parse(st["first_beat"])
    if first is None:
        return {"since": None, "window_h": 0.0, "down_min": 0, "pct": None, "gaps": 0}
    start = max(first, now - timedelta(days=days))
    window = (now - start).total_seconds()
    down = 0.0
    counted = 0
    for gap in st["gaps"] or []:
        g_start, g_end = parse(gap.get("start")), parse(gap.get("end"))
        if g_start is None or g_end is None:
            continue
        seconds = _overlap(g_start, g_end, start, now)
        if seconds > 0:
            down += seconds
            counted += 1
    heartbeat = parse(st["heartbeat"])
    if heartbeat is not None and (now - heartbeat).total_seconds() > GAP_S:  # parado agora
        seconds = _overlap(heartbeat, now, start, now)
        if seconds > 0:
            down += seconds
            counted += 1
    pct = max(0.0, 100.0 * (1 - down / window)) if window > 0 else None
    return {"since": start.isoformat(), "window_h": round(window / 3600, 1), "down_min": round(down / 60),
            "pct": round(pct, 1) if pct is not None else None, "gaps": counted}


def recent_gaps(limit: int = 10, st: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """As janelas paradas mais novas primeiro."""
    gaps = list((st or get_state())["gaps"] or [])
    return list(reversed(gaps))[:limit]
