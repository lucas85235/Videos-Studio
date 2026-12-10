"""Diário do agente (ADR 0006, decisões 3, 5 e 6): cada ação pedida, o que o governador decidiu e o resultado.

`record` é a porta de entrada de toda ação, venha do cérebro ou de uma regra:

1. confere a ação no catálogo (ação desconhecida ou argumento inválido fica `bloqueada`, com o motivo);
2. não duplica: a mesma ação com os mesmos argumentos já esperando você devolve a que já existe;
3. pergunta ao governador: executa na hora, deixa na fila de aprovação (`proposta`) ou bloqueia;
4. grava a previsão numérica, quando veio uma (a fase 2 fecha com o resultado medido).

`approve`, `reject` e `edit` são as suas decisões. Cada uma vira um sinal (`AgentFeedback`) para o agente aprender
com você (ADR 0006, decisão 6). `regovern` pergunta de novo ao governador sobre o que espera você (fase 6: a
conferência terminou e a regra de publicação do canal deixa agendar sozinho).
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func
from sqlalchemy.orm import object_session

from studio.db import session_scope
from studio.ids import new_id
from studio.models import (
    AgentAction,
    AgentFeedback,
    AgentMemory,
    AgentPrediction,
    Channel,
    ChannelProposal,
    Idea,
    Lesson,
    Product,
    Project,
    Series,
    YouTubeComment,
)
from studio.workers.agent import catalog, governor, settings

log = logging.getLogger(__name__)

STATUSES: dict[str, str] = {
    "proposta": "Esperando você",
    "executada": "Feita",
    "falhou": "Falhou",
    "recusada": "Recusada por você",
    "bloqueada": "Bloqueada",
    "desfeita": "Desfeita",
}
ORIGINS = ("cerebro", "regra", "voce")
ERROR_MAX = 1000
TARGETS = (("project_id", "project"), ("idea_id", "idea"), ("product_id", "product"), ("channel_id", "channel"))
HORIZON_SHORT_H = 72
HORIZON_LONG_H = 168
DEFAULT_HORIZON_NOTE = "horizonte padrão (72 h para Short, 168 h para longo)"


class ActionNotFound(LookupError):
    pass


class ActionStateError(ValueError):
    """A ação não está no estado certo para isso (ex.: aprovar o que já foi feito)."""


class PredictionIn(BaseModel):
    """Previsão que o cérebro manda junto com a ação."""

    model_config = ConfigDict(extra="ignore")

    metrica: str = Field(default="views", max_length=30)
    # Sem horizonte: 72 h para Short e 168 h para longo (decidido quando a ação diz qual é o vídeo).
    horizonte_h: int | None = Field(default=None, ge=1, le=24 * 365)
    baixo: float = Field(ge=0)
    meio: float = Field(ge=0)
    alto: float = Field(ge=0)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat().replace("+00:00", "Z")


def _spec(kind: str) -> catalog.ActionSpec | None:
    try:
        return catalog.get(kind)
    except catalog.CatalogError:
        return None


def _subject(s: Any, args: dict[str, Any]) -> str:
    """O nome legível do alvo da ação (título da ideia ou do projeto, nome do canal...), para a tela."""
    if s is None:
        return ""
    lookups = (("project_id", Project, "title", "Projeto"), ("idea_id", Idea, "title", "Ideia"),
               ("series_id", Series, "name", "Série"), ("lesson_id", Lesson, "text", "Lição"),
               ("comment_id", YouTubeComment, "text", "Comentário"), ("channel_id", Channel, "name", "Canal"))
    for key, model, attr, label in lookups:
        value = args.get(key)
        if isinstance(value, str) and value and (row := s.get(model, value)) is not None:
            return f"{label}: {str(getattr(row, attr) or '')[:120]}"
    ids = args.get("idea_ids")
    if isinstance(ids, list) and ids:
        titles = [r.title for r in s.query(Idea).filter(Idea.id.in_([str(i) for i in ids[:10]])).all()]
        return "Ideias: " + "; ".join(t[:60] for t in titles)
    if isinstance(args.get("product_id"), str) and (product := s.get(Product, args["product_id"])) is not None:
        return f"Produto: {(product.name or product.theme or product.id)[:120]}"
    if isinstance(args.get("proposal_id"), str) and (row := s.get(ChannelProposal, args["proposal_id"])) is not None:
        return f"Canal novo: {args.get('nome') or row.chosen_name or row.niche} ({row.niche[:80]})"
    if isinstance(args.get("nicho"), str) and args["nicho"]:
        return f"Nicho: {args['nicho'][:120]}"
    return ""


def _why(s: Any, ids: list[str]) -> list[dict[str, Any]]:
    """As memórias que sustentaram a ação ("Por quê?")."""
    if not ids or s is None:
        return []
    from studio.workers.agent.memory import KINDS

    rows = {m.id: m for m in s.query(AgentMemory).filter(AgentMemory.id.in_(ids)).all()}
    return [{"id": i, "kind": rows[i].kind, "kind_label": KINDS.get(rows[i].kind, rows[i].kind),
             "text": rows[i].text, "status": rows[i].status} for i in ids if i in rows]


def action_dict(row: AgentAction) -> dict[str, Any]:
    spec = _spec(row.kind)
    return {
        "subject": _subject(object_session(row), row.args or {}),
        "id": row.id,
        "run_id": row.run_id,
        "channel_id": row.channel_id,
        "kind": row.kind,
        "label": spec.label if spec else row.kind,
        "category": row.category,
        "category_label": settings.CATEGORIES.get(row.category, row.category),
        "level": row.level,
        "read": bool(spec and spec.read),
        "args": row.args or {},
        "reason": row.reason,
        "status": row.status,
        "status_label": STATUSES.get(row.status, row.status),
        "decision_note": row.decision_note,
        "result": row.result or {},
        "error": row.error,
        "job_id": row.job_id,
        "memory_used": row.memory_used or [],
        "why": _why(object_session(row), row.memory_used or []),
        "origin": row.origin,
        "decided_by": row.decided_by,
        "decided_at": _iso(row.decided_at),
        "created_at": _iso(row.created_at),
    }


def prediction_dict(row: AgentPrediction) -> dict[str, Any]:
    return {
        "id": row.id, "action_id": row.action_id, "channel_id": row.channel_id, "target_kind": row.target_kind,
        "target_id": row.target_id, "metric": row.metric, "horizon_h": row.horizon_h, "low": row.low,
        "mid": row.mid, "high": row.high, "actual": row.actual, "verdict": row.verdict, "note": row.note,
        "created_at": _iso(row.created_at), "evaluated_at": _iso(row.evaluated_at),
    }


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def _open_duplicate(kind: str, args: dict[str, Any]) -> dict[str, Any] | None:
    with session_scope() as s:
        for row in s.query(AgentAction).filter(AgentAction.kind == kind, AgentAction.status == "proposta").all():
            if _same(row.args or {}, args):
                return action_dict(row)
    return None


def _default_submit() -> Any:
    from studio.workers.jobs import get_runner

    return get_runner().submit


def _detail(exc: Exception) -> str:
    text = str(getattr(exc, "detail", "") or getattr(exc, "message", "") or exc) or type(exc).__name__
    return text[:ERROR_MAX]


def _prediction(raw: Any) -> PredictionIn | None:
    if not raw:
        return None
    try:
        pred = PredictionIn.model_validate(raw)
    except ValidationError:
        return None
    if not pred.baixo <= pred.meio <= pred.alto:
        return None
    return pred


def record(kind: str, raw_args: Any, *, reason: str = "", run_id: str | None = None, origin: str = "cerebro",
           prediction: Any = None, memory_used: list[str] | None = None, submit: Any = None,
           now: datetime | None = None, st: dict[str, Any] | None = None) -> dict[str, Any]:
    """Registra a ação pedida e, se o governador deixar, executa. Devolve o dicionário da ação."""
    now = now or datetime.now(UTC)
    reason = (reason or "").strip()[:2000]
    try:
        spec = catalog.get(kind)
        args = spec.parse(raw_args)
    except catalog.CatalogError as exc:
        with session_scope() as s:
            row = AgentAction(id=new_id("act"), run_id=run_id, kind=str(kind)[:60], category="", level=0,
                              args=raw_args if isinstance(raw_args, dict) else {}, reason=reason,
                              status="bloqueada", decision_note=str(exc)[:ERROR_MAX], origin=origin,
                              decided_at=now)
            s.add(row)
            s.flush()
            return action_dict(row)
    data = args.model_dump(mode="json")
    duplicate = _open_duplicate(kind, data)
    if duplicate is not None:
        return {**duplicate, "duplicate": True}
    channel_id = catalog.channel_of(args)
    category, level = spec.category_level(args)
    decision = governor.decide(spec, args, channel_id=channel_id, st=st, now=now)
    status = {governor.BLOCK: "bloqueada", governor.APPROVE: "proposta"}.get(decision.status, "proposta")
    with session_scope() as s:
        row = AgentAction(id=new_id("act"), run_id=run_id, channel_id=channel_id, kind=kind, category=category,
                          level=level, args=data, reason=reason, status=status, decision_note=decision.note,
                          origin=origin, memory_used=list(memory_used or []),
                          decided_at=now if status == "bloqueada" else None)
        s.add(row)
        pred = _prediction(prediction)
        if pred is not None:
            s.add(AgentPrediction(id=new_id("prv"), action_id=row.id, channel_id=channel_id, metric=pred.metrica,
                                  horizon_h=pred.horizonte_h or HORIZON_LONG_H, low=pred.baixo, mid=pred.meio,
                                  high=pred.alto, note="" if pred.horizonte_h else DEFAULT_HORIZON_NOTE))
        s.flush()
        action_id = row.id
        out = action_dict(row)
    if decision.status == governor.EXECUTE:
        out = execute(action_id, decided_by="agente", submit=submit, now=now)
        out["mode"] = decision.mode
    return out


def _is_short(s: Any, project_id: str) -> bool:
    from studio.workers.ops.stock import project_format

    row = s.get(Project, project_id)
    if row is None:
        return False
    try:
        return project_format(row.id, row.style_id, row.settings) == "short"
    except Exception:  # noqa: BLE001 - sem o formato, fica o horizonte do longo
        return False


def _fill_prediction_target(s: Any, action_id: str, result: dict[str, Any]) -> None:
    for pred in s.query(AgentPrediction).filter(AgentPrediction.action_id == action_id,
                                                AgentPrediction.target_id == "").all():
        for key, kind in TARGETS:
            if result.get(key):
                pred.target_kind, pred.target_id = kind, str(result[key])
                break
        if pred.note == DEFAULT_HORIZON_NOTE and pred.target_kind == "project" and _is_short(s, pred.target_id):
            pred.horizon_h = HORIZON_SHORT_H


def execute(action_id: str, *, decided_by: str, submit: Any = None, now: datetime | None = None) -> dict[str, Any]:
    """Executa a ação (já liberada pelo governador ou aprovada por você)."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(AgentAction, action_id)
        if row is None:
            raise ActionNotFound(action_id)
        kind, raw, run_id = row.kind, dict(row.args or {}), row.run_id
    spec = catalog.get(kind)
    ctx = catalog.Ctx(submit=submit or _default_submit(), now=now, run_id=run_id, action_id=action_id)
    result: dict[str, Any] = {}
    error: str | None = None
    try:
        result = spec.fn(spec.parse(raw), ctx) or {}
        status = "executada"
    except Exception as exc:  # noqa: BLE001 - a falha vai para o diário; o ciclo segue
        if not isinstance(exc, catalog.ActionFailed | catalog.CatalogError):
            log.exception("agente: a ação %s (%s) quebrou", kind, action_id)
        status, error = "falhou", _detail(exc)
    with session_scope() as s:
        row = s.get(AgentAction, action_id)
        assert row is not None
        row.status = status
        row.result = json.loads(json.dumps(result, default=str))
        row.error = error
        row.job_id = (result.get("job_id") or None) if isinstance(result.get("job_id"), str) else None
        row.decided_by = decided_by
        row.decided_at = now
        if status == "executada":
            _fill_prediction_target(s, action_id, result)
        return action_dict(row)


def _feedback(s: Any, row: AgentAction, kind: str, *, before: dict[str, Any] | None = None,
              after: dict[str, Any] | None = None, reason: str = "") -> None:
    s.add(AgentFeedback(id=new_id("fbk"), action_id=row.id, kind=kind, category=row.category, action_kind=row.kind,
                        channel_id=row.channel_id, before=before or {}, after=after or {},
                        reason=(reason or "").strip()[:2000]))


def _proposal(s: Any, action_id: str) -> AgentAction:
    row = s.get(AgentAction, action_id)
    if row is None:
        raise ActionNotFound(action_id)
    if row.status != "proposta":
        raise ActionStateError(f"esta ação já está '{STATUSES.get(row.status, row.status)}'")
    return row


def approve(action_id: str, *, args: dict[str, Any] | None = None, reason: str = "", submit: Any = None,
            now: datetime | None = None) -> dict[str, Any]:
    """Você aprovou (com os argumentos editados, se mandou). A ação é executada na hora."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = _proposal(s, action_id)
        before = dict(row.args or {})
        if args is not None and not _same(before, args):
            spec = catalog.get(row.kind)
            try:
                after = spec.parse({**before, **args}).model_dump(mode="json")
            except catalog.CatalogError as exc:
                raise ActionStateError(str(exc)) from exc
            row.args = after
            _feedback(s, row, "editou", before=before, after=after, reason=reason)
        else:
            _feedback(s, row, "aprovou", before=before, reason=reason)
    return execute(action_id, decided_by="voce", submit=submit, now=now)


def regovern(action_id: str, *, submit: Any = None, now: datetime | None = None) -> dict[str, Any]:
    """Pergunta de novo ao governador sobre uma proposta que espera você (ex.: a conferência do vídeo terminou e a
    regra de publicação do canal está ligada). Se agora ela sai sozinha, é executada; senão continua esperando você,
    com o motivo novo. Não vira sinal seu: quem decidiu foi a regra."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = _proposal(s, action_id)
        kind, raw = row.kind, dict(row.args or {})
    spec = catalog.get(kind)
    args = spec.parse(raw)
    decision = governor.decide(spec, args, channel_id=catalog.channel_of(args), now=now)
    with session_scope() as s:
        row = s.get(AgentAction, action_id)
        assert row is not None
        row.decision_note = decision.note
        out = action_dict(row)
    if decision.status == governor.EXECUTE:
        out = execute(action_id, decided_by="agente", submit=submit, now=now)
        out["mode"] = decision.mode
    return out


def reject(action_id: str, *, reason: str = "", now: datetime | None = None) -> dict[str, Any]:
    """Você recusou (com o motivo, quando deu)."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = _proposal(s, action_id)
        row.status = "recusada"
        row.decided_by = "voce"
        row.decided_at = now
        if reason.strip():
            row.decision_note = f"recusada: {reason.strip()[:500]}"
        _feedback(s, row, "recusou", before=dict(row.args or {}), reason=reason)
        out = action_dict(row)
        kind, raw = row.kind, dict(row.args or {})
    spec = _spec(kind)
    if spec is not None and spec.on_reject is not None:
        try:
            spec.on_reject(spec.parse(raw), reason)
        except Exception:  # noqa: BLE001 - a recusa já valeu; o efeito colateral só fica no log
            log.exception("agente: o efeito da recusa de %s (%s) falhou", kind, action_id)
    return out


def get_action(action_id: str) -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(AgentAction, action_id)
        if row is None:
            raise ActionNotFound(action_id)
        out = action_dict(row)
        out["predictions"] = [prediction_dict(p) for p in
                              s.query(AgentPrediction).filter(AgentPrediction.action_id == action_id).all()]
        return out


def list_actions(*, status: str | None = None, run_id: str | None = None, channel_id: str | None = None,
                 include_reads: bool = False, limit: int = 50) -> list[dict[str, Any]]:
    read_kinds = [s.name for s in catalog.all_specs() if s.read]
    with session_scope() as s:
        q = s.query(AgentAction)
        if status:
            q = q.filter(AgentAction.status == status)
        if run_id:
            q = q.filter(AgentAction.run_id == run_id)
        if channel_id:
            q = q.filter(AgentAction.channel_id == channel_id)
        if not include_reads and read_kinds:
            q = q.filter(AgentAction.kind.notin_(read_kinds))
        rows = q.order_by(AgentAction.created_at.desc()).limit(max(1, min(limit, 500))).all()
        return [action_dict(r) for r in rows]


def pending_count() -> int:
    with session_scope() as s:
        return int(s.query(func.count(AgentAction.id)).filter(AgentAction.status == "proposta").scalar() or 0)


def list_predictions(limit: int = 50) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.query(AgentPrediction).order_by(AgentPrediction.created_at.desc()).limit(limit).all()
        return [prediction_dict(r) for r in rows]
