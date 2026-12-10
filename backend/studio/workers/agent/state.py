"""Estado do agente em `AppSetting["agent"]` (ADR 0006): batida, cursor das tarefas, limpeza e último erro.

O agente roda dentro do app, enquanto ele está aberto. A batida é gravada a cada volta do laço (1 min). Quando a
anterior está mais velha que `AWAY_S`, o agente ficou sem rodar nesse meio tempo (o app estava fechado ou o computador
dormiu), e `beat` devolve quantos minutos foram: o laço põe isso no evento `app_subiu`, para o agente saber, ao
abrir, quanto tempo ficou para trás.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from studio.db import session_scope
from studio.models import AppSetting

KEY = "agent"
AWAY_S = 10 * 60  # batida atrasada mais que isto: o agente ficou sem rodar
ERROR_MAX = 500

DEFAULTS: dict[str, Any] = {
    "heartbeat": None,  # última batida (UTC, ISO)
    "jobs_cursor": None,  # tarefas terminadas até aqui já viraram eventos
    "prune_day": None,  # dia (local) da última limpeza dos eventos velhos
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


def _known(row: AppSetting | None) -> dict[str, Any]:
    """O que está gravado, só com as chaves de agora (as de versões antigas, como as janelas paradas, saem)."""
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    return {**DEFAULTS, **{k: v for k, v in value.items() if k in DEFAULTS}}


def get_state() -> dict[str, Any]:
    with session_scope() as s:
        return _known(s.get(AppSetting, KEY))


def _mutate(fn: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Lê, aplica `fn` (que devolve as mudanças) e grava, tudo sob o lock: uma gravação não apaga a outra."""
    with _lock, session_scope() as s:
        row = s.get(AppSetting, KEY)
        current = _known(row)
        merged = {**current, **fn(current)}
        if row is None:
            s.add(AppSetting(key=KEY, value=merged))
        else:
            row.value = merged
    return merged


def update_state(**changes: Any) -> dict[str, Any]:
    return _mutate(lambda _current: changes)


def beat(now: datetime) -> int | None:
    """Grava a batida. Devolve quantos minutos o agente ficou sem rodar antes dela, se passou de `AWAY_S`."""
    away: int | None = None

    def change(current: dict[str, Any]) -> dict[str, Any]:
        nonlocal away
        previous = parse(current["heartbeat"])
        if previous is not None and (now - previous).total_seconds() > AWAY_S:
            away = round((now - previous).total_seconds() / 60)
        return {"heartbeat": now.isoformat()}

    _mutate(change)
    return away


def record_error(part: str, exc: BaseException, now: datetime | None = None) -> None:
    text = f"{part}: {type(exc).__name__}: {exc}"[:ERROR_MAX]
    update_state(last_error=text, last_error_at=(now or datetime.now(UTC)).isoformat())


def heartbeat_age_s(now: datetime | None = None, st: dict[str, Any] | None = None) -> float | None:
    hb = parse((st or get_state())["heartbeat"])
    if hb is None:
        return None
    return max(0.0, ((now or datetime.now(UTC)) - hb).total_seconds())
