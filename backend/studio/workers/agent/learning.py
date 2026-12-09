"""Aprendizado do agente com os próprios resultados (ADR 0006, decisão 6).

1. **Previsão antes, conferência depois:** `close_predictions` fecha as previsões cuja métrica ficou madura (a
   primeira leitura do vídeo com idade ≥ o horizonte da previsão): abaixo, dentro ou acima da faixa. Previsão sem
   métrica 30 dias depois do horizonte fecha como `sem_dado` (vídeo não publicado ou sem coleta).
2. **Calibração:** `calibration` dá a fração dentro da faixa e o viés (mediana do erro em escala log: 1,4 = o real
   ficou 40% acima do meio previsto), no geral, por canal e por tipo de ação; e o Spearman entre nota da ideia e
   resultado, que a análise já calcula.
3. **Lições com revisão:** lição aplicada ganha `review_at` (60 dias depois). `lessons_due` lista as vencidas para a
   retro da semana decidir: manter (mais 60 dias) ou retirar dos próximos roteiros (fica descartada, com o motivo).
4. **Sinais seus:** `feedback_stats` conta aprovações, edições e recusas por categoria e canal (a base para pedir mais
   autonomia, fase 6).
5. **Explorar × aproveitar:** `explore_stats` mostra quanto da produção da semana testou coisas novas.
"""

from __future__ import annotations

import math
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

from studio.db import session_scope
from studio.models import AgentAction, AgentFeedback, AgentPrediction, Idea, Lesson, Project, VideoMetric

REVIEW_DAYS = 60
STALE_DAYS = 30  # depois do horizonte, sem métrica: fecha como sem_dado
VERDICTS = {"abaixo": "Abaixo da faixa", "dentro": "Dentro da faixa", "acima": "Acima da faixa",
            "sem_dado": "Sem dado"}
METRIC_FIELDS = {"views": "views", "likes": "likes", "comentarios": "comments", "comments": "comments",
                 "ctr": "ctr", "retencao": "pct_watched", "inscritos": "subscribers_gained",
                 "receita": "revenue_usd", "avd_s": "avg_view_s"}


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _project_of(s: Any, kind: str, target_id: str) -> str | None:
    if kind == "project":
        return target_id
    if kind == "idea":
        idea = s.get(Idea, target_id)
        return idea.project_id if idea is not None else None
    return None


def _matured(s: Any, project_id: str, horizon_h: int, field: str) -> float | None:
    """O valor da métrica na primeira leitura com idade ≥ horizonte (None se ainda não chegou lá)."""
    rows = (s.query(VideoMetric).filter(VideoMetric.project_id == project_id, VideoMetric.age_hours.is_not(None))
            .order_by(VideoMetric.age_hours).all())
    for row in rows:
        if (row.age_hours or 0) >= horizon_h and getattr(row, field, None) is not None:
            return float(getattr(row, field))
    return None


def verdict_of(actual: float, low: float, high: float) -> str:
    if actual < low:
        return "abaixo"
    if actual > high:
        return "acima"
    return "dentro"


def close_predictions(now: datetime | None = None) -> dict[str, int]:
    """Fecha as previsões maduras. Devolve quantas fecharam em cada veredito."""
    now = now or datetime.now(UTC)
    done = {k: 0 for k in VERDICTS}
    with session_scope() as s:
        for pred in s.query(AgentPrediction).filter(AgentPrediction.evaluated_at.is_(None),
                                                    AgentPrediction.target_id != "").all():
            field = METRIC_FIELDS.get(pred.metric, "views")
            project_id = _project_of(s, pred.target_kind, pred.target_id)
            actual = _matured(s, project_id, pred.horizon_h, field) if project_id else None
            if actual is not None:
                pred.actual = actual
                pred.verdict = verdict_of(actual, pred.low, pred.high)
                pred.evaluated_at = now
                done[pred.verdict] += 1
                continue
            created = _aware(pred.created_at) or now
            if now - created > timedelta(hours=pred.horizon_h) + timedelta(days=STALE_DAYS):
                pred.verdict = "sem_dado"
                pred.note = "sem métrica madura (o vídeo não foi publicado ou a coleta não rodou)"
                pred.evaluated_at = now
                done["sem_dado"] += 1
    return done


def _log_error(actual: float, mid: float) -> float | None:
    if actual <= 0 or mid <= 0:
        return None
    return math.log(actual / mid)


def _score(rows: list[tuple[float, float, float, float]]) -> dict[str, Any]:
    """Placar de uma lista de (baixo, meio, alto, real)."""
    if not rows:
        return {"n": 0, "within": 0, "share": None, "bias": None}
    within = sum(1 for low, _mid, high, actual in rows if low <= actual <= high)
    errors = [e for _low, mid, _high, actual in rows if (e := _log_error(actual, mid)) is not None]
    bias = round(math.exp(statistics.median(errors)), 2) if errors else None
    return {"n": len(rows), "within": within, "share": round(within / len(rows), 2), "bias": bias}


def calibration(channel_id: str | None = None, days: int = 180, now: datetime | None = None) -> dict[str, Any]:
    """Placar de acerto das previsões fechadas (no geral, por canal e por tipo de ação)."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    with session_scope() as s:
        q = (s.query(AgentPrediction, AgentAction.kind)
             .outerjoin(AgentAction, AgentAction.id == AgentPrediction.action_id)
             .filter(AgentPrediction.actual.is_not(None), AgentPrediction.evaluated_at >= since))
        if channel_id:
            q = q.filter(AgentPrediction.channel_id == channel_id)
        rows = [(p.low, p.mid, p.high, p.actual, p.channel_id, kind or "") for p, kind in q.all()]
    by_channel: dict[str, list[tuple[float, float, float, float]]] = {}
    by_kind: dict[str, list[tuple[float, float, float, float]]] = {}
    for low, mid, high, actual, cid, kind in rows:
        by_channel.setdefault(cid or "sem canal", []).append((low, mid, high, actual))
        by_kind.setdefault(kind or "sem ação", []).append((low, mid, high, actual))
    out = _score([(low, mid, high, actual) for low, mid, high, actual, _, _ in rows])
    out["by_channel"] = {k: _score(v) for k, v in by_channel.items()}
    out["by_kind"] = {k: _score(v) for k, v in by_kind.items()}
    out["idea_rho"] = _idea_rho(channel_id)
    return out


def _idea_rho(channel_id: str | None) -> float | None:
    try:
        from studio.workers.analytics.experiments import results

        rho = (results(channel_id).get("calibration") or {}).get("rho")
        return None if rho is None else round(float(rho), 2)
    except Exception:  # noqa: BLE001 - sem dado suficiente (ou sem métricas): sem Spearman
        return None


def bias_hint(cal: dict[str, Any]) -> str:
    """Frase para o cérebro corrigir as próximas previsões."""
    if not cal.get("n"):
        return "nenhuma previsão fechada ainda"
    share = round(100 * (cal["share"] or 0))
    bias = cal.get("bias")
    if bias is None:
        return f"{share}% das previsões caíram dentro da faixa ({cal['n']} fechadas)"
    if bias > 1.15:
        way = f"o real ficou em média {round((bias - 1) * 100)}% acima do meio previsto: suba as próximas previsões"
    elif bias < 0.87:
        way = f"o real ficou em média {round((1 - bias) * 100)}% abaixo do meio previsto: baixe as próximas previsões"
    else:
        way = "sem viés grande"
    return f"{share}% dentro da faixa em {cal['n']} previsões fechadas; {way}"


def recent_predictions(limit: int = 30) -> list[dict[str, Any]]:
    """Previsões (abertas e fechadas) com o título do alvo, para a tela e para o contexto."""
    with session_scope() as s:
        rows = s.query(AgentPrediction).order_by(AgentPrediction.created_at.desc()).limit(limit).all()
        out = []
        for p in rows:
            title = ""
            pid = _project_of(s, p.target_kind, p.target_id) if p.target_id else None
            if pid and (proj := s.get(Project, pid)) is not None:
                title = proj.title
            out.append({
                "id": p.id, "action_id": p.action_id, "channel_id": p.channel_id, "target_kind": p.target_kind,
                "target_id": p.target_id, "title": title, "metric": p.metric, "horizon_h": p.horizon_h,
                "low": p.low, "mid": p.mid, "high": p.high, "actual": p.actual, "verdict": p.verdict,
                "verdict_label": VERDICTS.get(p.verdict or "", "Aberta"), "note": p.note,
                "created_at": (_aware(p.created_at) or datetime.now(UTC)).isoformat().replace("+00:00", "Z"),
                "evaluated_at": _aware(p.evaluated_at).isoformat().replace("+00:00", "Z")
                if p.evaluated_at else None,
            })
        return out


def schedule_reviews(now: datetime | None = None) -> int:
    """Lição aplicada sem data de revisão ganha uma (60 dias depois da decisão). Devolve quantas ganharam."""
    now = now or datetime.now(UTC)
    n = 0
    with session_scope() as s:
        for row in s.query(Lesson).filter(Lesson.status == "aplicada", Lesson.review_at.is_(None)).all():
            row.review_at = (_aware(row.decided_at) or now) + timedelta(days=REVIEW_DAYS)
            n += 1
    return n


def lessons_due(now: datetime | None = None, limit: int = 10) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    with session_scope() as s:
        rows = (s.query(Lesson).filter(Lesson.status == "aplicada", Lesson.review_at.is_not(None),
                                       Lesson.review_at <= now)
                .order_by(Lesson.review_at).limit(limit).all())
        return [{"id": r.id, "escopo": r.scope, "texto": r.text[:300], "evidencia": (r.evidence or "")[:300],
                 "origem": r.origin} for r in rows]


def review_lesson(lesson_id: str, keep: bool, reason: str = "", now: datetime | None = None) -> dict[str, Any]:
    """Manter (revisão daqui a 60 dias) ou retirar (fica descartada e sai do pedido do roteiro)."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(Lesson, lesson_id)
        if row is None:
            raise LookupError(lesson_id)
        if row.status != "aplicada":
            raise ValueError("só lição aplicada passa por revisão")
        if keep:
            row.review_at = now + timedelta(days=REVIEW_DAYS)
            row.n_evidence = (row.n_evidence or 0) + 1
        else:
            row.status = "descartada"
            row.review_at = None
            row.decided_at = now
        if reason:
            row.reason = (reason.strip() if keep else f"Revisão: {reason.strip()}")[:2000]
        return {"id": row.id, "status": row.status, "text": row.text,
                "review_at": row.review_at.isoformat() if row.review_at else None}


def feedback_stats(days: int = 60, now: datetime | None = None) -> list[dict[str, Any]]:
    """Suas decisões por categoria e canal: aprovou sem mudar, editou, recusou."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        rows = (s.query(AgentFeedback.category, AgentFeedback.channel_id, AgentFeedback.kind)
                .filter(AgentFeedback.created_at >= now - timedelta(days=days),
                        AgentFeedback.kind.in_(("aprovou", "editou", "recusou"))).all())
    groups: dict[tuple[str, str | None], dict[str, int]] = {}
    for category, channel_id, kind in rows:
        g = groups.setdefault((category or "", channel_id), {"aprovou": 0, "editou": 0, "recusou": 0})
        g[kind] += 1
    out = []
    for (category, channel_id), g in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        total = sum(g.values())
        out.append({"category": category, "channel_id": channel_id, **g, "total": total,
                    "clean_rate": round(g["aprovou"] / total, 2) if total else None})
    return out


def explore_stats(now: datetime | None = None, days: int = 7) -> dict[str, Any]:
    """Projetos que o agente começou na semana e quantos eram para testar algo novo."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        rows = (s.query(AgentAction.args, AgentAction.result)
                .filter(AgentAction.kind.in_(("ideia_para_projeto", "rodar_serie")),
                        AgentAction.status == "executada", AgentAction.decided_at >= now - timedelta(days=days))
                .all())
    total = sum(len((result or {}).get("project_ids") or []) for _args, result in rows)
    explore = sum(len((result or {}).get("project_ids") or []) for args, result in rows if (args or {}).get("explorar"))
    return {"projetos": total, "exploracao": explore, "share": round(explore / total, 2) if total else None}
