"""Memória do agente (ADR 0006, decisão 5): preferências suas, estratégia por canal e fatos.

- **Preferência** (`preferencia`): o que você gosta e não gosta. Ensinada na conversa, vale na hora (origem `voce`);
  tirada das suas decisões pela reflexão diária, começa `candidata` e passa a valer com 3 sinais concordantes.
  Preferência ativa entra no contexto do cérebro e no pedido do roteiro (junto com as lições aplicadas).
- **Estratégia** (`estrategia`): o plano do canal, o que está funcionando e o que foi abandonado (a retro da semana
  escreve aqui).
- **Fato** (`fato`): algo que o agente confirmou e quer lembrar (ex.: "o canal X não tem horários de postagem").

Tudo fica visível na página Agente ("O que aprendi"), com a evidência, e pode ser desfeito.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import or_

from studio.db import session_scope
from studio.ids import new_id
from studio.models import AgentMemory

KINDS: dict[str, str] = {"preferencia": "Preferência sua", "estrategia": "Estratégia", "fato": "Fato"}
STATUSES: dict[str, str] = {"candidata": "Candidata", "ativa": "Valendo", "vencida": "Vencida",
                            "descartada": "Descartada"}
ORIGINS = ("voce", "reflexao", "agente")
ACTIVE_SIGNALS = 3  # sinais concordantes para uma preferência tirada das suas decisões passar a valer
CONTEXT_MAX = 25
TEXT_MAX = 1000
_SCOPE_RE = re.compile(r"^(global|canal:[A-Za-z0-9_]{1,40})$")


class AgentMemoryError(ValueError):
    pass


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat().replace("+00:00", "Z")


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def memory_dict(row: AgentMemory) -> dict[str, Any]:
    return {
        "id": row.id, "scope": row.scope, "kind": row.kind, "kind_label": KINDS.get(row.kind, row.kind),
        "text": row.text, "evidence": row.evidence, "signals": row.signals, "confidence": row.confidence,
        "origin": row.origin, "status": row.status, "status_label": STATUSES.get(row.status, row.status),
        "feedback_ids": row.feedback_ids or [], "uses": row.uses, "last_used_at": _iso(row.last_used_at),
        "review_at": _iso(row.review_at), "reason": row.reason, "created_at": _iso(row.created_at),
        "decided_at": _iso(row.decided_at),
    }


def scope_for(channel_id: str | None) -> str:
    return f"canal:{channel_id}" if channel_id else "global"


def remember(kind: str, text: str, *, scope: str = "global", origin: str = "agente", evidence: str = "",
             signals: int = 1, confidence: float = 0.5, status: str | None = None,
             feedback_ids: list[str] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Grava (ou reforça) uma memória. A mesma memória (mesmo tipo, escopo e texto normalizado) não duplica: ganha
    os sinais novos e, se for preferência e chegar a 3 sinais, passa a valer."""
    if kind not in KINDS:
        raise AgentMemoryError(f"tipo de memória desconhecido: {kind}")
    text = " ".join((text or "").split())[:TEXT_MAX]
    if len(text) < 3:
        raise AgentMemoryError("memória vazia")
    if not _SCOPE_RE.fullmatch(scope or ""):
        raise AgentMemoryError("escopo: global ou canal:<id>")
    now = now or datetime.now(UTC)
    if feedback_ids:
        feedback_ids = list(dict.fromkeys(feedback_ids))
        signals = max(signals, len(feedback_ids))
    if status is None:
        status = "ativa" if kind != "preferencia" or origin == "voce" or signals >= ACTIVE_SIGNALS else "candidata"
    key = norm(text)
    with session_scope() as s:
        for row in s.query(AgentMemory).filter(AgentMemory.kind == kind, AgentMemory.scope == scope,
                                               AgentMemory.status.in_(("candidata", "ativa"))).all():
            if norm(row.text) != key:
                continue
            if feedback_ids:  # sinais = decisões suas diferentes que sustentam a memória
                row.feedback_ids = list(dict.fromkeys([*(row.feedback_ids or []), *feedback_ids]))
                row.signals = max(row.signals, len(row.feedback_ids))
            else:
                row.signals += max(1, signals)
            row.confidence = max(row.confidence, confidence)
            if evidence:
                row.evidence = evidence[:2000]
            if row.status == "candidata" and (status == "ativa" or row.signals >= ACTIVE_SIGNALS):
                row.status = "ativa"
                row.decided_at = now
            return memory_dict(row)
        row = AgentMemory(id=new_id("mem"), scope=scope, kind=kind, text=text, evidence=(evidence or "")[:2000],
                          signals=max(1, signals), confidence=confidence, origin=origin, status=status,
                          feedback_ids=list(feedback_ids or []), created_at=now,
                          decided_at=now if status == "ativa" else None)
        s.add(row)
        s.flush()
        return memory_dict(row)


def set_status(memory_id: str, status: str, reason: str = "", now: datetime | None = None) -> dict[str, Any]:
    if status not in STATUSES:
        raise AgentMemoryError(f"status desconhecido: {status}")
    with session_scope() as s:
        row = s.get(AgentMemory, memory_id)
        if row is None:
            raise LookupError(memory_id)
        row.status = status
        row.reason = (reason or "").strip()[:1000]
        row.decided_at = now or datetime.now(UTC)
        return memory_dict(row)


def list_memories(*, status: str | None = None, kind: str | None = None, scope: str | None = None,
                  limit: int = 200) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = s.query(AgentMemory)
        if status:
            q = q.filter(AgentMemory.status == status)
        if kind:
            q = q.filter(AgentMemory.kind == kind)
        if scope:
            q = q.filter(AgentMemory.scope == scope)
        rows = q.order_by(AgentMemory.created_at.desc()).limit(max(1, min(limit, 500))).all()
        return [memory_dict(r) for r in rows]


def for_context(channel_ids: list[str], now: datetime | None = None,
                limit: int = CONTEXT_MAX) -> tuple[list[dict[str, Any]], list[str]]:
    """Memórias ativas que valem para estes canais (e as globais), para o contexto do cérebro. Conta o uso."""
    now = now or datetime.now(UTC)
    scopes = ["global", *(f"canal:{c}" for c in channel_ids)]
    with session_scope() as s:
        rows = (s.query(AgentMemory).filter(AgentMemory.status == "ativa", AgentMemory.scope.in_(scopes))
                .order_by(AgentMemory.kind, AgentMemory.confidence.desc(), AgentMemory.created_at.desc())
                .limit(limit).all())
        for row in rows:
            row.uses = (row.uses or 0) + 1
            row.last_used_at = now
        items = [{"id": r.id, "tipo": r.kind, "escopo": r.scope, "texto": r.text, "sinais": r.signals}
                 for r in rows]
    return items, [i["id"] for i in items]


def preferences_for(channel_id: str | None, *, origin: str | None = None, limit: int = 8) -> list[dict[str, Any]]:
    """Preferências ativas que valem para o canal, no formato das lições (`id`, `scope`, `text`).

    O pedido do roteiro usa só as que você ensinou (`origin="voce"`): são instruções suas. As tiradas das suas
    decisões guiam o cérebro do agente, não o texto do vídeo."""
    with session_scope() as s:
        q = (s.query(AgentMemory)
             .filter(AgentMemory.kind == "preferencia", AgentMemory.status == "ativa",
                     or_(AgentMemory.scope == "global", AgentMemory.scope == scope_for(channel_id))))
        if origin:
            q = q.filter(AgentMemory.origin == origin)
        rows = q.order_by(AgentMemory.created_at.desc()).limit(limit).all()
        return [{"id": r.id, "scope": r.scope, "text": f"Preferência do dono do canal: {r.text}"} for r in rows]


def texts(ids: list[str]) -> list[dict[str, Any]]:
    """Texto das memórias usadas por uma ação ("Por quê?")."""
    if not ids:
        return []
    with session_scope() as s:
        rows = s.query(AgentMemory).filter(AgentMemory.id.in_(ids)).all()
        return [{"id": r.id, "kind": r.kind, "kind_label": KINDS.get(r.kind, r.kind), "text": r.text,
                 "status": r.status} for r in rows]


# ------------------------------------------------------------------------------------------------------------------
# Reflexão: preferências tiradas das suas decisões (roda na rotina da manhã, sem LLM)
# ------------------------------------------------------------------------------------------------------------------

REFLECT_DAYS = 60


def _label(kind: str) -> str:
    from studio.workers.agent import catalog

    try:
        return catalog.get(kind).label
    except catalog.CatalogError:
        return kind


def _channel_names() -> dict[str, str]:
    from studio.models import Channel

    with session_scope() as s:
        return {c.id: c.name for c in s.query(Channel).all()}


def _where(channel_id: str | None, names: dict[str, str]) -> str:
    return f" no canal {names.get(channel_id, channel_id)}" if channel_id else ""


def _show(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 60 else text[:59] + "…"


def reflect_feedback(now: datetime | None = None) -> dict[str, int]:
    """Lê as suas decisões dos últimos 60 dias e grava as preferências que elas mostram.

    - Recusas do mesmo tipo de ação no mesmo canal, mais numerosas que as aprovações: "você costuma recusar X".
    - Edições do mesmo campo do mesmo tipo de ação: "em X, você costuma trocar o campo Y (para Z)".

    Cada decisão é um sinal (o id dela fica na memória); com 3 sinais concordantes a preferência passa a valer.
    Preferência de recusa que você voltou a aprovar mais vezes do que recusou fica vencida.
    """
    from studio.models import AgentFeedback

    now = now or datetime.now(UTC)
    since = now - timedelta(days=REFLECT_DAYS)
    with session_scope() as s:
        rows = [(f.id, f.kind, f.action_kind, f.channel_id, dict(f.before or {}), dict(f.after or {}), f.reason or "")
                for f in s.query(AgentFeedback).filter(AgentFeedback.created_at >= since,
                                                       AgentFeedback.kind.in_(("aprovou", "editou", "recusou")))
                .order_by(AgentFeedback.created_at).all()]
    names = _channel_names()
    out = {"candidatas": 0, "ativas": 0, "vencidas": 0}
    by_group: dict[tuple[str, str | None], dict[str, list[tuple[str, str]]]] = {}
    edits: dict[tuple[str, str, str | None], list[tuple[str, Any]]] = {}
    for fid, kind, action_kind, channel_id, before, after, reason in rows:
        group = by_group.setdefault((action_kind or "", channel_id), {"aprovou": [], "editou": [], "recusou": []})
        group[kind].append((fid, reason))
        if kind == "editou":
            for field_name in sorted(set(before) | set(after)):
                if before.get(field_name) != after.get(field_name):
                    edits.setdefault((action_kind or "", field_name, channel_id), []).append((fid, after.get(field_name)))
    for (action_kind, channel_id), group in by_group.items():
        refused = group["recusou"]
        accepted = len(group["aprovou"]) + len(group["editou"])
        text = f"Você costuma recusar '{_label(action_kind)}'{_where(channel_id, names)}."
        if refused and len(refused) > accepted:
            reasons = [r for _, r in refused if r.strip()][-3:]
            evidence = f"{len(refused)} recusa(s) e {accepted} aprovação(ões) em {REFLECT_DAYS} dias"
            if reasons:
                evidence += "; motivos: " + " | ".join(reasons)
            mem = remember("preferencia", text, scope=scope_for(channel_id), origin="reflexao", evidence=evidence,
                           feedback_ids=[fid for fid, _ in refused], now=now)
            out["ativas" if mem["status"] == "ativa" else "candidatas"] += 1
        elif accepted >= len(refused):
            out["vencidas"] += _expire(text, scope_for(channel_id), "você voltou a aprovar mais do que recusou", now)
    for (action_kind, field_name, channel_id), items in edits.items():
        values = [v for _, v in items]
        same = all(v == values[0] for v in values)
        to = f" para {_show(values[0])}" if same else ""
        text = f"Em '{_label(action_kind)}'{_where(channel_id, names)}, você costuma trocar o campo {field_name}{to}."
        mem = remember("preferencia", text, scope=scope_for(channel_id), origin="reflexao",
                       evidence=f"{len(items)} edição(ões) suas em {REFLECT_DAYS} dias",
                       feedback_ids=[fid for fid, _ in items], now=now)
        out["ativas" if mem["status"] == "ativa" else "candidatas"] += 1
    return out


def _expire(text: str, scope: str, reason: str, now: datetime) -> int:
    key = norm(text)
    n = 0
    with session_scope() as s:
        for row in s.query(AgentMemory).filter(AgentMemory.kind == "preferencia", AgentMemory.scope == scope,
                                               AgentMemory.origin == "reflexao",
                                               AgentMemory.status.in_(("candidata", "ativa"))).all():
            if norm(row.text) == key:
                row.status = "vencida"
                row.reason = reason
                row.decided_at = now
                n += 1
    return n
