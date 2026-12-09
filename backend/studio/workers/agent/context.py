"""Contexto do cérebro do agente (ADR 0006, decisão 3, passo 1): o retrato do app num teto de caracteres.

`build` junta os dados (estado de cada canal, estoque, ideias, séries, vídeos prontos, Shorts a cortar, agenda,
métricas, o que espera você, aprovações pendentes, ações recentes, conversa, lições e autonomia). `fit` corta as
listas maiores até caber em `CONTEXT_MAX` caracteres.

Fase 2: a memória que vale (preferências, estratégia, fatos), o placar das previsões, a conta de exploração e, nas
retros (`semana`, `mes`), o que aconteceu no período: ações, as suas decisões (com o id, para virar preferência),
previsões fechadas e lições com a revisão vencida.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from studio.db import session_scope
from studio.models import AgentAction, AgentFeedback, AgentMessage, AgentRun, Channel, Lesson, Project

log = logging.getLogger(__name__)

CONTEXT_MAX = 24_000
WEEKDAYS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
REVIEW_STATUSES = {"package_review": "título e thumb", "script_review": "roteiro", "storyboard_review": "cenas",
                   "preview_ready": "prévia"}


def _safe(label: str, fn: Callable[[], Any], default: Any) -> Any:
    """Uma parte que quebra não derruba o contexto: vira o valor padrão e um aviso no log."""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        log.exception("agente: contexto sem a parte '%s'", label)
        return default


def local_now_text(now: datetime) -> str:
    local = now.astimezone()
    return f"{WEEKDAYS[local.weekday()]}, {local:%d/%m/%Y %H:%M}"


def _day_start(now: datetime) -> datetime:
    local = now.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def _channels() -> list[Channel]:
    with session_scope() as s:
        rows = s.query(Channel).order_by(Channel.name).all()
        s.expunge_all()
        return rows


def _projects_by_channel() -> dict[str | None, list[dict[str, Any]]]:
    from studio.workers.ops.stock import project_format

    out: dict[str | None, list[dict[str, Any]]] = {}
    with session_scope() as s:
        rows = [(p.id, p.title, p.channel_id, p.style_id, p.status, dict(p.settings or {}), p.parent_id, p.updated_at)
                for p in s.query(Project).order_by(Project.updated_at.desc()).limit(400).all()]
    for pid, title, cid, style_id, status, settings, parent_id, updated in rows:
        fmt = _safe("formato", lambda pid=pid, style_id=style_id, settings=settings:
                    project_format(pid, style_id, settings), None)
        out.setdefault(cid, []).append({"id": pid, "title": title, "status": status, "format": fmt,
                                        "settings": settings, "parent_id": parent_id, "updated_at": updated})
    return out


def _shorts_work(projects: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Longos com vídeo final: sem sugestão de Shorts ainda, ou com sugestões ainda não cortadas."""
    children: dict[str, int] = {}
    for p in projects:
        if p["parent_id"]:
            children[p["parent_id"]] = children.get(p["parent_id"], 0) + 1
    suggest, cut = [], []
    for p in projects:
        if p["parent_id"] or p["format"] != "long" or p["status"] != "rendered":
            continue
        items = (p["settings"].get("shorts_suggestions") or {}).get("items") or []
        if not items:
            suggest.append({"project_id": p["id"], "titulo": p["title"]})
        elif children.get(p["id"], 0) < min(len(items), 3):
            cut.append({"project_id": p["id"], "titulo": p["title"], "sugeridos": len(items),
                        "cortados": children.get(p["id"], 0),
                        "sugestoes": [{"indice": n, "titulo": it.get("title")} for n, it in enumerate(items[:6])]})
    return {"sem_sugestao": suggest[:5], "para_cortar": cut[:5]}


def _ready_items(channel_id: str, ready: list[dict[str, Any]], auto: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Vídeos finais prontos para agendar. Com a publicação automática do canal ligada, diz se a conferência do vídeo
    final já foi feita (sem ela, a regra não agenda sozinho)."""
    items = [{"project_id": r["project_id"], "titulo": r["title"], "idioma": r["lang"]}
             for r in ready if r["channel_id"] == channel_id][:6]
    if auto and auto.get("ligada"):
        from studio.workers.finalcheck.report import preflight

        for item in items:
            item["conferido"] = bool(_safe("conferencia", lambda item=item: preflight(
                item["project_id"], item["idioma"]).get("fresh"), False))
    return items


def _channel_summary(row: Channel, projects: list[dict[str, Any]], ready: list[dict[str, Any]],
                     upcoming: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    from studio.workers.agent import autonomy
    from studio.workers.agent.catalog import _metrics_rows
    from studio.workers.business import ideas
    from studio.workers.ops.stock import channel_stock
    from studio.workers.series.core import list_series

    all_ideas = _safe("ideias", lambda: ideas.list_ideas(channel_id=row.id, limit=500), [])
    counts: dict[str, int] = {}
    for i in all_ideas:
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    approved = [{"id": i["id"], "titulo": i["title"], "nota": i["score"], "formato": i["format"]}
                for i in all_ideas if i["status"] == "aprovada" and not i["project_id"]][:5]
    fresh = [{"id": i["id"], "titulo": i["title"], "nota": i["score"], "formato": i["format"]}
             for i in all_ideas if i["status"] == "nova"][:5]
    series = [{"id": x["id"], "nome": x["name"], "piloto": x["autopilot"], "ativa": x["active"], "fonte": x["source"],
               "temas_na_fila": len(x.get("topics") or []), "abertos": x["counts"]["open"], "meta": x["stock_target"]}
              for x in _safe("series", lambda: list_series(row.id), [])]
    in_review = [{"project_id": p["id"], "titulo": p["title"], "esperando": REVIEW_STATUSES[p["status"]]}
                 for p in projects if p["status"] in REVIEW_STATUSES][:8]
    by_status: dict[str, int] = {}
    for p in projects:
        by_status[p["status"]] = by_status.get(p["status"], 0) + 1
    auto = _safe("regra", lambda: autonomy.brief(row.id, now), None)
    return {
        "id": row.id,
        "nome": row.name,
        "nicho": row.niche,
        "cadencia": row.cadence,
        "posts_por_dia": row.posts_per_day,
        "estoque": _safe("estoque", lambda: {k: v for k, v in channel_stock(row, now).items()
                                             if k in ("format", "ready", "scheduled", "total", "min_stock", "below")},
                         {}),
        "youtube_vinculado": bool(((row.settings or {}).get("youtube") or {}).get("channel_id")),
        "horarios_de_postagem": bool(((row.settings or {}).get("posting") or {}).get("slots")),
        "ideias_por_status": counts,
        "ideias_aprovadas_sem_projeto": approved,
        "ideias_novas": fresh,
        "series": series,
        "projetos_por_status": by_status,
        "esperando_sua_revisao": in_review,
        "prontos_para_agendar": _ready_items(row.id, ready, auto),
        "agendados": [u for u in upcoming if u.get("channel_id") == row.id][:6],
        "shorts": _shorts_work(projects),
        "videos_top": _safe("metricas", lambda: _metrics_rows(row.id, 5), []),
        "pausado": bool(((row.settings or {}).get("agent") or {}).get("paused")),
        "publicacao_automatica": auto,
        "meta": _safe("meta", lambda: _goal(row.id), None),
        "demanda": _safe("demanda", lambda: _demand(row.id, now), []),
    }


def _demand(channel_id: str, now: datetime) -> list[dict[str, Any]]:
    """As perguntas que mais se repetem nos comentários do canal (sinal para info produto)."""
    from studio.workers.agent.products import signals

    return [{"tema": t["tema"], "vezes": t["vezes"], "exemplo": t["exemplos"][0] if t["exemplos"] else ""}
            for t in signals(channel_id, now=now)["perguntas"][:3]]


def _products() -> list[dict[str, Any]]:
    from studio.workers.agent.products import brain_rows

    return brain_rows()


def _goal(channel_id: str) -> dict[str, Any] | None:
    from studio.workers.agent.channels import active_goal

    g = active_goal(channel_id)
    if g is None:
        return None
    return {"tipo": g["kind"], "alvo": g["target"], "piso": g["floor"], "atual": g["current"],
            "progresso": g["progress"], "videos": g["videos"], "checagem": g["checkpoint_at"],
            "prazo": g["deadline"], "descricao": g["description"]}


def _proposals() -> list[dict[str, Any]]:
    from studio.workers.agent.channels import list_proposals

    return [{"id": p["id"], "nicho": p["niche"], "status": p["status"], "nome": p["chosen_name"] or
             ((p["data"].get("nomes") or [""])[0] if p["data"] else "")}
            for p in list_proposals(10) if p["status"] in ("gerando", "pronta", "montada")][:6]


def _upcoming(now: datetime) -> list[dict[str, Any]]:
    from studio.workers.publish.schedule import agenda

    data = agenda(days_back=0, now=now)
    return [{"channel_id": u.get("channel_id"), "titulo": u.get("project_title"), "quando": u.get("scheduled_at"),
             "plataforma": u.get("platform")} for u in (data.get("upcoming") or [])[:30]]


def _agent_state(now: datetime) -> dict[str, Any]:
    from studio.workers.agent import journal

    with session_scope() as s:
        msgs = s.query(AgentMessage).order_by(AgentMessage.created_at.desc()).limit(10).all()
        conversa = [{"quem": m.role, "texto": m.text[:600]} for m in reversed(msgs)]
        last_runs = s.query(AgentRun).order_by(AgentRun.started_at.desc()).limit(3).all()
        runs = [{"tipo": r.kind, "status": r.status, "resumo": (r.summary or "")[:400],
                 "proxima_revisao": r.next_review} for r in last_runs]
        week = now - timedelta(days=7)
        recent = (s.query(AgentAction).filter(AgentAction.created_at >= week, AgentAction.status != "proposta")
                  .order_by(AgentAction.created_at.desc()).limit(40).all())
        read_kinds = {x["name"] for x in _safe("catalogo", _read_kinds, [])}
        recentes = [{"tipo": a.kind, "status": a.status, "args": a.args,
                     "resultado": (a.result or {}).get("texto") or a.error or a.decision_note}
                    for a in recent if a.kind not in read_kinds][:20]
    pending = journal.list_actions(status="proposta", limit=20)
    return {
        "conversa": conversa,
        "ultimos_ciclos": runs,
        "esperando_sua_aprovacao": [{"id": a["id"], "tipo": a["kind"], "args": a["args"], "motivo": a["reason"][:200]}
                                    for a in pending],
        "acoes_da_semana": recentes,
    }


def _read_kinds() -> list[dict[str, Any]]:
    from studio.workers.agent.catalog import all_specs

    return [{"name": s.name} for s in all_specs() if s.read]


def _lessons() -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = (s.query(Lesson).filter(Lesson.status == "aplicada").order_by(Lesson.decided_at.desc()).limit(10).all())
        return [{"escopo": r.scope, "texto": r.text[:240]} for r in rows]


def _memory(channel_ids: list[str], now: datetime) -> list[dict[str, Any]]:
    from studio.workers.agent import memory

    items, _ = memory.for_context(channel_ids, now)
    return items


def _closed(p: dict[str, Any]) -> dict[str, Any]:
    return {"titulo": p["title"] or p["target_id"], "metrica": p["metric"], "horizonte_h": p["horizon_h"],
            "faixa": [p["low"], p["mid"], p["high"]], "real": p["actual"], "veredito": p["verdict"]}


def _scoreboard(now: datetime) -> dict[str, Any]:
    from studio.workers.agent import learning

    cal = learning.calibration(now=now)
    recent = [p for p in learning.recent_predictions(40) if p["actual"] is not None][:5]
    return {"fechadas": cal["n"], "dentro_da_faixa": cal["share"], "vies": cal["bias"],
            "dica": learning.bias_hint(cal), "nota_da_ideia_vs_views": cal["idea_rho"],
            "ultimas": [_closed(p) for p in recent]}


def _explore(now: datetime, st: dict[str, Any]) -> dict[str, Any]:
    from studio.workers.agent import learning

    return {"meta": st["explore_share"], "ultimos_7_dias": learning.explore_stats(now)}


def _retro(kind: str, now: datetime) -> dict[str, Any]:
    """O período da retro: o que o agente fez, o que você decidiu, previsões fechadas e lições a revisar."""
    from studio.workers.agent import learning

    days = 30 if kind == "mes" else 7
    since = now - timedelta(days=days)
    read_kinds = {x["name"] for x in _safe("catalogo", _read_kinds, [])}
    with session_scope() as s:
        acts = (s.query(AgentAction.kind, AgentAction.status).filter(AgentAction.created_at >= since).all())
        feedback = (s.query(AgentFeedback).filter(AgentFeedback.created_at >= since)
                    .order_by(AgentFeedback.created_at.desc()).limit(30).all())
        decisions = [{"feedback_id": f.id, "decisao": f.kind, "acao": f.action_kind, "canal": f.channel_id,
                      "motivo": (f.reason or "")[:200], "antes": f.before or {}, "depois": f.after or {}}
                     for f in feedback]
    counts: dict[str, dict[str, int]] = {}
    for action_kind, status in acts:
        if action_kind in read_kinds:
            continue
        bucket = counts.setdefault(action_kind, {})
        bucket[status] = bucket.get(status, 0) + 1
    closed = [_closed(p) for p in learning.recent_predictions(100)
              if p["evaluated_at"] and p["evaluated_at"] >= since.isoformat().replace("+00:00", "Z")]
    return {
        "periodo_dias": days,
        "acoes": counts,
        "suas_decisoes": decisions,
        "sinais_por_categoria": learning.feedback_stats(days=max(days, 30), now=now),
        "previsoes_fechadas": closed[:20],
        "licoes_para_revisar": learning.lessons_due(now),
        "experimentos_abertos": _safe("experimentos", _experiments, []),
        "vendas_de_produtos": _safe("vendas", lambda: _sales(since), []),
    }


def _sales(since: datetime) -> list[dict[str, Any]]:
    from studio.workers.agent.products import sales_since

    return sales_since(since)


def _experiments() -> list[dict[str, Any]]:
    from studio.workers.agent.catalog import open_experiments

    return open_experiments()


def _budget(now: datetime, st: dict[str, Any]) -> dict[str, Any]:
    from studio.workers.agent import governor

    with session_scope() as s:
        cycles = s.query(AgentRun).filter(AgentRun.started_at >= _day_start(now)).count()
    return {
        "ciclos_hoje": cycles, "ciclos_por_dia": st["cycles_per_day"],
        "projetos_novos_hoje": _safe("projetos", lambda: governor.projects_started_today(now), 0),
        "projetos_novos_por_dia": st["projects_per_day"],
        "gasto_pago_hoje_usd": round(_safe("gasto", lambda: governor.paid_spend_today(now), 0.0), 2),
        "teto_pago_usd": st["paid_usd_per_day"],
        "cota_youtube_restante": round(_safe("cota", lambda: governor.youtube_quota_left_share(now), 1.0), 2),
    }


def build(kind: str, *, channel_id: str | None = None, message: str | None = None, now: datetime | None = None,
          st: dict[str, Any] | None = None) -> dict[str, Any]:
    """Os dados do ciclo (um dicionário só com tipos de JSON)."""
    from studio.workers.agent import settings
    from studio.workers.ops.pending import list_pending
    from studio.workers.ops.today import waiting
    from studio.workers.publish.schedule import ready_for_youtube

    now = now or datetime.now(UTC)
    st = st or settings.get()
    channels = _channels()
    if channel_id:
        channels = [c for c in channels if c.id == channel_id] or channels
    projects = _safe("projetos", _projects_by_channel, {})
    ready = _safe("prontos", ready_for_youtube, [])
    upcoming = _safe("agenda", lambda: _upcoming(now), [])
    autonomy = {c: settings.mode_for(c, 1, None, st) for c in settings.CATEGORIES}
    data: dict[str, Any] = {
        "agora": local_now_text(now),
        "ciclo": kind,
        "mensagem_sua": (message or "")[:3000],
        "autonomia": autonomy,
        "orcamento": _budget(now, st),
        "canais": [_channel_summary(c, projects.get(c.id, []), ready, upcoming, now) for c in channels],
        "esperando_voce_no_app": [w["text"] for w in _safe("esperando", lambda: waiting(now), [])][:15],
        "pendencias_abertas": [{"id": p["id"], "texto": p["text"], "canal": p["channel_id"]}
                               for p in _safe("pendencias", list_pending, [])][:15],
        "licoes_aplicadas": _safe("licoes", _lessons, []),
        "memoria": _safe("memoria", lambda: _memory([c.id for c in channels], now), []),
        "placar": _safe("placar", lambda: _scoreboard(now), {}),
        "exploracao": _safe("exploracao", lambda: _explore(now, st), {}),
        "propostas_de_canal": _safe("propostas", _proposals, []),
        "produtos": _safe("produtos", _products, []),
        **_safe("agente", lambda: _agent_state(now), {}),
    }
    if kind in ("semana", "mes"):
        data["retro"] = _safe("retro", lambda: _retro(kind, now), {})
    if not channels:
        data["aviso"] = "nenhum canal cadastrado ainda"
    return json.loads(json.dumps(data, ensure_ascii=False, default=str))


def _longest_list(node: Any, path: tuple[Any, ...] = ()) -> tuple[int, tuple[Any, ...]]:
    best = (len(node), path) if isinstance(node, list) and len(node) > 1 else (0, ())
    children = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else []
    for key, value in children:
        size, where = _longest_list(value, (*path, key))
        if size > best[0]:
            best = (size, where)
    return best


def fit(data: dict[str, Any], limit: int = CONTEXT_MAX) -> str:
    """JSON do contexto; corta pela metade a maior lista até caber (e, no fim, corta o texto)."""
    data = json.loads(json.dumps(data, ensure_ascii=False))
    text = json.dumps(data, ensure_ascii=False)
    for _ in range(60):
        if len(text) <= limit:
            return text
        size, path = _longest_list(data)
        if size <= 1:
            break
        node: Any = data
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = node[path[-1]][: size // 2]
        text = json.dumps(data, ensure_ascii=False)
    return text[:limit]
