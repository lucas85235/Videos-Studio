"""Despachante dos eventos do agente (ADR 0006, decisão 2): uma regra por tipo de evento.

Uma regra recebe o evento (o dicionário de `events.event_dict`) e devolve uma nota curta sobre o que fez. Tipo sem
regra vira `ignorado`; regra que quebra vira `falhou` com o erro na nota, e o despachante segue para o próximo.

Na fase 0 ainda não há regras: os eventos ficam registrados (é o histórico que a página Hoje mostra) e saem da fila
como `ignorado`. A fase 1 registra aqui a triagem por regra e as chamadas ao cérebro.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from studio.workers.agent import events

log = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any]], str | None]
_HANDLERS: dict[str, Handler] = {}

NO_RULE = "sem regra para este tipo de evento ainda"


def handler(kind: str) -> Callable[[Handler], Handler]:
    """Registra a regra de um tipo de evento (`@handler("job_terminou")`)."""

    def decorator(fn: Handler) -> Handler:
        _HANDLERS[kind] = fn
        return fn

    return decorator


def registered() -> list[str]:
    return sorted(_HANDLERS)


def dispatch(limit: int = 100) -> dict[str, int]:
    """Trata os eventos novos, do mais antigo para o mais novo. Devolve quantos ficaram em cada status."""
    done = {"tratado": 0, "ignorado": 0, "falhou": 0}
    for event in events.pending(limit):
        fn = _HANDLERS.get(event["kind"])
        if fn is None:
            events.mark(event["id"], "ignorado", NO_RULE)
            done["ignorado"] += 1
            continue
        try:
            note = fn(event) or ""
        except Exception as exc:  # noqa: BLE001 - uma regra quebrada não para as outras
            log.exception("agente: a regra de %s falhou no evento %s", event["kind"], event["id"])
            events.mark(event["id"], "falhou", f"{type(exc).__name__}: {exc}")
            done["falhou"] += 1
            continue
        events.mark(event["id"], "tratado", note)
        done["tratado"] += 1
    return done
