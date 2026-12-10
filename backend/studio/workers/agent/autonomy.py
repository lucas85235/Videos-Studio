"""Mais autonomia (ADR 0006, fase 6): o agente pede mais liberdade com dados e publica sozinho dentro da regra de
cada canal.

- **Pedir com dados** (`suggest`, na rotina da manhã, sem LLM): o que justifica pedir é a sequência atual de
  aprovações suas sem mudança, por canal (ADR 0006, decisão 4). Com `PUBLISH_STREAK` agendamentos seguidos aprovados
  sem mudança, ele pede para ligar a publicação automática do canal; numa categoria que você deixou em "Pede
  aprovação", pede para passar a "Faz e avisa" depois de `CATEGORY_STREAK`. O pedido é a ação `liberar_autonomia`,
  que sempre espera você. Recusou (ou desfez o que liberou): ele não pede o mesmo de novo por `COOLDOWN_DAYS` dias.
- **Regra de publicação do canal** (`settings["publish_rules"]`): desligada por padrão. Ligada, o governador agenda
  sozinho (no próximo horário livre do canal, pelo mesmo caminho do botão Agendar) o vídeo que passa em tudo:
  1. o formato está liberado na regra (Shorts, longos);
  2. a conferência do vídeo final foi feita neste vídeo e não achou erro, nem vídeo parecido com um recente do canal,
     nem aviso (a não ser que a regra aceite avisos);
  3. o rótulo de IA: estilo que pede para nunca declarar, com imagem realista ou vídeo de IA, não sai sozinho;
  4. no máximo `por_dia` agendamentos sozinho por dia no canal;
  5. o canal não está pausado;
  6. você nunca recusou agendar este vídeo.
  O que não passa espera a sua aprovação, com o motivo, e volta ao governador toda manhã (`retry_waiting`: o que
  passou do limite do dia sai no dia seguinte). Com a regra ligada, o agente roda a conferência sozinho depois do
  vídeo final (`conferir_video`) e só então pede para agendar.
- **Pausa sozinha:** o envio ao YouTube de um agendamento automático que falhou pausa a regra do canal e avisa na
  conversa. Você liga de novo em Agente → Ajustes.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from studio.db import session_scope
from studio.models import AgentAction, AgentFeedback, Channel, Project
from studio.workers.agent import settings

log = logging.getLogger(__name__)

PUBLISH_KIND = "agendar_publicacao"
CHECK_KIND = "conferir_video"
ASK_KIND = "liberar_autonomia"
PUBLISH_STREAK = 10  # agendamentos seguidos aprovados sem mudança para pedir a publicação automática do canal
CATEGORY_STREAK = 20  # ações seguidas aprovadas sem mudança para pedir "Faz e avisa" numa categoria
COOLDOWN_DAYS = 30  # depois de uma recusa (ou de você desfazer), o mesmo pedido espera
WINDOW_DAYS = 120  # as decisões que contam na sequência
RULE_NOTE = "liberada pela regra de publicação do canal, com aviso"


def _iso(value: datetime) -> str:
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat().replace("+00:00", "Z")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _day_start(now: datetime) -> datetime:
    local = now.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def _date(value: datetime) -> str:
    return value.astimezone().strftime("%d/%m/%Y")


# ------------------------------------------------------------------------------------------------------------------
# A regra de publicação de cada canal
# ------------------------------------------------------------------------------------------------------------------


def rule(channel_id: str | None, st: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """A regra gravada do canal (ligada, desligada ou pausada), ou None se nunca foi mexida."""
    if not channel_id:
        return None
    st = st or settings.get()
    raw = (st.get("publish_rules") or {}).get(channel_id)
    return {**settings.RULE_DEFAULT, **raw} if isinstance(raw, dict) else None


def active_rule(channel_id: str | None, st: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """A regra do canal, se ela está ligada e não está pausada."""
    r = rule(channel_id, st)
    return r if r and r["ligada"] and not r["pausada"] else None


def _save(channel_id: str, new: dict[str, Any]) -> dict[str, Any]:
    st = settings.get()
    rules = {cid: dict(r) for cid, r in (st.get("publish_rules") or {}).items()}
    rules[channel_id] = new
    settings.update({"publish_rules": rules})
    return rule(channel_id) or new


def set_publish_rule(channel_id: str, *, ligada: bool | None = None, formatos: list[str] | None = None,
                     por_dia: int | None = None, aceitar_avisos: bool | None = None, origem: str = "",
                     now: datetime | None = None) -> dict[str, Any]:
    """Liga, desliga ou ajusta a regra do canal. Ligar (ou religar depois de uma pausa) marca a data e tira a pausa."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        if s.get(Channel, channel_id) is None:
            raise LookupError(f"canal não encontrado: {channel_id}")
    current = rule(channel_id) or dict(settings.RULE_DEFAULT)
    new = dict(current)
    if formatos is not None:
        new["formatos"] = list(formatos)
    if por_dia is not None:
        new["por_dia"] = por_dia
    if aceitar_avisos is not None:
        new["aceitar_avisos"] = bool(aceitar_avisos)
    if ligada is not None:
        if ligada and (not current["ligada"] or current["pausada"]):
            new["desde"] = _iso(now)
            new["origem"] = origem or "ligada por você em Ajustes"
        new["ligada"] = bool(ligada)
        new["pausada"] = ""
    return _save(channel_id, settings.clean_rule(new))


def pause_rule(channel_id: str, reason: str) -> dict[str, Any] | None:
    current = rule(channel_id)
    if current is None:
        return None
    return _save(channel_id, settings.clean_rule({**current, "pausada": reason}))


def scheduled_today(channel_id: str, now: datetime | None = None) -> int:
    """Agendamentos que o agente fez sozinho hoje no canal (os que você aprovou não contam)."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        return int(s.query(AgentAction).filter(
            AgentAction.kind == PUBLISH_KIND, AgentAction.channel_id == channel_id,
            AgentAction.status == "executada", AgentAction.decided_by == "agente",
            AgentAction.decided_at >= _day_start(now)).count())


def _format_of(project_id: str) -> str | None:
    from studio.workers.ops.stock import project_format

    with session_scope() as s:
        row = s.get(Project, project_id)
        if row is None:
            return None
        pid, style_id, data = row.id, row.style_id, dict(row.settings or {})
    return project_format(pid, style_id, data)


def _label_problem(project_id: str) -> str | None:
    """O rótulo de IA: estilo que pede para nunca declarar, num vídeo com imagem realista ou vídeo de IA, não sai
    sozinho (YouTube exige o rótulo nesse caso)."""
    from studio.core.project import service
    from studio.core.styles.library import get_style
    from studio.core.styles.schema import Family

    try:
        doc = service.get_doc(project_id)
        style = get_style(doc.style_id, doc.style_overrides)
    except Exception as exc:  # noqa: BLE001 - sem o estilo, o rótulo não foi conferido: pede você
        log.debug("estilo do projeto %s não lido: %s", project_id, exc)
        return "não deu para ler o estilo do projeto (o rótulo de IA não foi conferido)"
    if style.publish.ai_label == "never" and (style.art.photoreal or Family.ai_video in style.all_families()):
        return "o estilo pede para nunca declarar o rótulo de IA, e o vídeo tem imagem realista ou vídeo de IA"
    return None


def _check_problem(project_id: str, lang: str, accept_warnings: bool) -> str | None:
    """O que a conferência do vídeo final diz deste vídeo (None = limpa)."""
    from studio.workers.finalcheck.report import preflight

    try:
        pf = preflight(project_id, lang)
    except Exception as exc:  # noqa: BLE001 - conferência ilegível é motivo para pedir você
        return f"a conferência do vídeo final não pôde ser lida ({exc})"
    if not pf.get("fresh"):
        return "a conferência do vídeo final ainda não rodou neste vídeo"
    items = pf.get("items") or []
    errors = [str(i.get("title") or i.get("code")) for i in items if i.get("level") == "erro"]
    if errors:
        return "a conferência achou problema: " + "; ".join(errors[:3])
    similar = [str(i.get("detail") or i.get("title")) for i in items if i.get("code") == "novelty"]
    if similar:
        return "parecido com vídeo recente do canal: " + "; ".join(similar[:2])
    warnings = [str(i.get("title") or i.get("code")) for i in items if i.get("level") == "aviso"]
    if warnings and not accept_warnings:
        return "a conferência tem avisos: " + "; ".join(warnings[:3])
    return None


def _refused(project_id: str) -> str | None:
    """Você já recusou agendar este vídeo: a regra não o agenda sozinho (o pedido novo espera você)."""
    with session_scope() as s:
        when = [_aware(a.decided_at) or _aware(a.created_at)
                for a in s.query(AgentAction).filter(AgentAction.kind == PUBLISH_KIND,
                                                     AgentAction.status == "recusada").all()
                if (a.args or {}).get("project_id") == project_id]
    if not when:
        return None
    dates = [w for w in when if w is not None]
    return "você recusou agendar este vídeo" + (f" em {_date(max(dates))}" if dates else "")


def _ready(project_id: str, lang: str | None) -> dict[str, Any] | None:
    from studio.workers.publish.schedule import ready_for_youtube

    return next((r for r in ready_for_youtube() if r["project_id"] == project_id and (not lang or r["lang"] == lang)),
                None)


def publish_check(project_id: str, lang: str | None, channel_id: str | None, *, st: dict[str, Any] | None = None,
                  now: datetime | None = None) -> tuple[bool | None, str]:
    """A regra do canal deixa o agente agendar este vídeo sozinho?

    None: o canal não tem regra ligada (o agendamento espera você, como sempre). False: tem, mas este vídeo não passa
    (com o motivo). True: passa.
    """
    now = now or datetime.now(UTC)
    r = rule(channel_id, st)
    if not channel_id or r is None or not r["ligada"]:
        return None, ""
    if r["pausada"]:
        return False, f"a publicação automática do canal está pausada ({r['pausada']})"
    from studio.workers.agent.channels import paused

    if paused(channel_id):
        return False, "o canal está pausado"
    refused = _refused(project_id)
    if refused:
        return False, refused
    fmt = _format_of(project_id)
    if fmt not in r["formatos"]:
        what = settings.PUBLISH_FORMATS.get(fmt or "", "este formato").lower()
        return False, f"a regra do canal não libera {what}"
    done = scheduled_today(channel_id, now)
    if done >= int(r["por_dia"]):
        return False, f"o canal já teve {done} agendamento(s) automático(s) hoje (a regra deixa {r['por_dia']})"
    item = _ready(project_id, lang)
    if item is None:
        return False, "sem vídeo final novo para enviar"
    if item.get("preview_only"):
        return False, "o vídeo usou provedores só de prévia"
    problem = _check_problem(project_id, item["lang"], bool(r["aceitar_avisos"])) or _label_problem(project_id)
    if problem:
        return False, problem
    return True, RULE_NOTE


def _channel_of(project_id: str) -> tuple[str | None, str]:
    with session_scope() as s:
        row = s.get(Project, project_id)
        return (row.channel_id, row.title) if row is not None else (None, project_id)


def check_first(project_id: str, channel_id: str | None, st: dict[str, Any] | None = None) -> bool:
    """Com a regra do canal ligada para este formato, o agente roda a conferência antes de pedir para agendar (sem
    ela, a regra não deixa agendar sozinho)."""
    r = active_rule(channel_id, st)
    if r is None or _format_of(project_id) not in r["formatos"]:
        return False
    item = _ready(project_id, None)
    if item is None:
        return False
    from studio.workers.finalcheck.report import preflight

    try:
        return not preflight(project_id, item["lang"]).get("fresh")
    except Exception:  # noqa: BLE001 - sem leitura, deixa o agendamento pedir você (com o motivo)
        return False


def after_check(project_id: str, *, submit: Any = None, now: datetime | None = None) -> list[dict[str, Any]]:
    """A conferência do vídeo final terminou. Com a regra do canal ligada, o agendamento vai ao governador: sai
    sozinho se passar. Um pedido de agendar que já esperava você é reavaliado."""
    from studio.workers.agent import journal

    now = now or datetime.now(UTC)
    channel_id, title = _channel_of(project_id)
    if active_rule(channel_id) is None or _ready(project_id, None) is None:
        return []
    with session_scope() as s:
        waiting = [a.id for a in s.query(AgentAction).filter(AgentAction.kind == PUBLISH_KIND,
                                                             AgentAction.status == "proposta").all()
                   if (a.args or {}).get("project_id") == project_id]
    if waiting:
        return [journal.regovern(waiting[0], submit=submit, now=now)]
    return [journal.record(PUBLISH_KIND, {"project_id": project_id}, origin="regra", submit=submit, now=now,
                           reason=f"a conferência do vídeo final de '{title}' terminou")]


def retry_waiting(now: datetime | None = None, *, submit: Any = None) -> list[dict[str, Any]]:
    """Na rotina da manhã: cada pedido de agendar que espera você, num canal com a regra ligada, vai de novo ao
    governador, do mais velho para o mais novo (o limite do dia virou; a conferência pode ter rodado). Sai sozinho se
    passar; senão continua esperando, com o motivo de hoje. Devolve só os que saíram (ou falharam ao sair)."""
    from studio.workers.agent import journal

    now = now or datetime.now(UTC)
    with session_scope() as s:
        waiting = [(a.id, a.channel_id) for a in s.query(AgentAction).filter(
            AgentAction.kind == PUBLISH_KIND, AgentAction.status == "proposta").order_by(AgentAction.created_at)]
    st = settings.get()
    out: list[dict[str, Any]] = []
    for action_id, channel_id in waiting:
        if active_rule(channel_id, st) is None:
            continue
        try:
            done = journal.regovern(action_id, submit=submit, now=now)
        except Exception:  # noqa: BLE001 - um pedido que quebra não para os outros
            log.exception("agente: reavaliar o agendamento %s falhou", action_id)
            continue
        if done["status"] != "proposta":
            out.append(done)
    return out


def after_publish_failed(job_id: str | None, project_id: str | None, error: str,
                         now: datetime | None = None) -> str | None:
    """O envio de um agendamento automático falhou: pausa a regra do canal e avisa. Devolve o motivo (ou None)."""
    from studio.workers.agent import chat

    now = now or datetime.now(UTC)
    if not job_id:
        return None
    with session_scope() as s:
        act = (s.query(AgentAction).filter(AgentAction.kind == PUBLISH_KIND, AgentAction.job_id == job_id,
                                           AgentAction.decided_by == "agente").first())
        if act is None or not act.channel_id:
            return None
        channel_id = act.channel_id
        channel = s.get(Channel, channel_id)
        name = channel.name if channel is not None else channel_id
        project = s.get(Project, project_id) if project_id else None
        title = project.title if project is not None else (project_id or "vídeo")
    if active_rule(channel_id) is None:
        return None
    reason = f"o envio de '{title}' ao YouTube falhou em {_date(now)}: {(error or 'sem detalhe')[:200]}"
    pause_rule(channel_id, reason)
    chat.post_agent(f"Pausei a publicação automática de {name}: {reason}. Confira em Agenda e, quando estiver tudo "
                    "certo, ligue de novo em Agente → Ajustes.", refs={"aviso": True, "channel_id": channel_id})
    return reason


def brief(channel_id: str, now: datetime | None = None) -> dict[str, Any] | None:
    """A regra do canal para o contexto do cérebro (None quando nunca foi ligada)."""
    r = rule(channel_id)
    if r is None or not (r["ligada"] or r["pausada"]):
        return None
    return {"ligada": bool(r["ligada"] and not r["pausada"]), "formatos": r["formatos"], "por_dia": r["por_dia"],
            "hoje": scheduled_today(channel_id, now), "aceitar_avisos": r["aceitar_avisos"],
            "pausada": r["pausada"] or None}


# ------------------------------------------------------------------------------------------------------------------
# Pedir mais autonomia com dados
# ------------------------------------------------------------------------------------------------------------------


def streaks(now: datetime | None = None, days: int = WINDOW_DAYS) -> list[dict[str, Any]]:
    """Por canal, a sequência atual de aprovações suas sem mudança, por tipo de ação e por categoria.

    `seguidas` conta da decisão mais recente para trás até a primeira edição ou recusa.
    """
    now = now or datetime.now(UTC)
    with session_scope() as s:
        rows = (s.query(AgentFeedback.channel_id, AgentFeedback.category, AgentFeedback.action_kind,
                        AgentFeedback.kind, AgentFeedback.action_id)
                .filter(AgentFeedback.created_at >= now - timedelta(days=days), AgentFeedback.channel_id.isnot(None),
                        AgentFeedback.kind.in_(("aprovou", "editou", "recusou")))
                .order_by(AgentFeedback.created_at.desc()).all())
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for channel_id, category, action_kind, kind, action_id in rows:
        for key in ((channel_id, "acao", action_kind or ""), (channel_id, "categoria", category or "")):
            g = groups.setdefault(key, {"seguidas": 0, "parou": False, "aprovou": 0, "editou": 0, "recusou": 0,
                                        "action_ids": []})
            g[kind] += 1
            if g["parou"]:
                continue
            if kind == "aprovou":
                g["seguidas"] += 1
                if action_id:
                    g["action_ids"].append(action_id)
            else:
                g["parou"] = True
    out = []
    for (channel_id, by, key), g in sorted(groups.items()):
        out.append({"channel_id": channel_id, "por": by, "chave": key, "seguidas": g["seguidas"],
                    "aprovou": g["aprovou"], "editou": g["editou"], "recusou": g["recusou"],
                    "total": g["aprovou"] + g["editou"] + g["recusou"], "action_ids": g["action_ids"]})
    return out


def _formats(action_ids: list[str]) -> list[str]:
    """Os formatos dos vídeos que você aprovou agendar na sequência (Shorts quando não dá para saber)."""
    with session_scope() as s:
        pids = {str((a.args or {}).get("project_id")) for a in
                s.query(AgentAction).filter(AgentAction.id.in_(action_ids[:50])).all()
                if (a.args or {}).get("project_id")}
    found = {_format_of(pid) for pid in pids}
    return [f for f in settings.PUBLISH_FORMATS if f in found] or ["short"]


def _asked_recently(channel_id: str, category: str, now: datetime) -> bool:
    """Já pediu (esperando você) ou pediu há pouco (você recusou, ou aprovou e depois desfez)."""
    since = now - timedelta(days=COOLDOWN_DAYS)
    with session_scope() as s:
        rows = s.query(AgentAction).filter(AgentAction.kind == ASK_KIND, AgentAction.channel_id == channel_id).all()
        for a in rows:
            if (a.args or {}).get("categoria") != category:
                continue
            if a.status == "proposta":
                return True
            when = _aware(a.decided_at) or _aware(a.created_at)
            if a.status in ("recusada", "executada") and when is not None and when >= since:
                return True
    return False


def _requests(now: datetime, st: dict[str, Any]) -> list[tuple[dict[str, Any], str]]:
    with session_scope() as s:
        channels = {c.id: (c.name, bool(((c.settings or {}).get("agent") or {}).get("paused")))
                    for c in s.query(Channel).all()}
    asks: list[tuple[dict[str, Any], str]] = []
    for row in streaks(now):
        cid = row["channel_id"]
        if cid not in channels or channels[cid][1]:
            continue
        if settings.mode_for("autonomia", 2, cid, st) == "desligado":
            continue
        name, n = channels[cid][0], row["seguidas"]
        if row["por"] == "acao" and row["chave"] == PUBLISH_KIND and n >= PUBLISH_STREAK:
            current = rule(cid, st)
            if current is not None and current["ligada"]:
                continue  # já ligada (pausada, você liga de novo em Ajustes)
            args = {"channel_id": cid, "categoria": "publicacao", "formatos": _formats(row["action_ids"]),
                    "por_dia": 1}
            reason = (f"você aprovou {n} agendamentos seguidos de {name} sem mudar nada: quer que eu agende "
                      "sozinho o que passar na conferência?")
        elif (row["por"] == "categoria" and row["chave"] in settings.CATEGORIES and row["chave"] not in settings.FLOOR
              and n >= CATEGORY_STREAK and settings.mode_for(row["chave"], 1, cid, st) == "aprovar"):
            label = settings.CATEGORIES[row["chave"]]
            args = {"channel_id": cid, "categoria": row["chave"], "modo": "avisar"}
            reason = (f"você aprovou {n} ações seguidas de '{label}' em {name} sem mudar nada: quer que eu faça e "
                      "avise, em vez de esperar você?")
        else:
            continue
        if not _asked_recently(cid, args["categoria"], now):
            asks.append((args, reason))
    return asks


def suggest(now: datetime | None = None, *, submit: Any = None) -> list[str]:
    """Os pedidos de mais autonomia que os seus dados justificam (cada um vira `liberar_autonomia`, esperando
    você). Devolve uma linha por pedido novo."""
    from studio.workers.agent import chat, journal

    now = now or datetime.now(UTC)
    asks = _requests(now, settings.get())
    notes: list[str] = []
    ids: list[str] = []
    for args, reason in asks:  # gravadas depois da leitura, fora de sessão aberta (SQLite)
        out = journal.record(ASK_KIND, args, reason=reason, origin="regra", submit=submit, now=now)
        if out["status"] == "proposta" and not out.get("duplicate"):
            notes.append(reason)
            ids.append(out["id"])
    if notes:
        chat.post_agent("Quer me dar mais autonomia? Está em Aprovações; você desfaz em Ajustes quando quiser.\n"
                        + "\n".join(f"- {n}" for n in notes), refs={"actions": ids})
    return notes


def overview(now: datetime | None = None) -> dict[str, Any]:
    """Para a tela: a regra de cada canal, o que ele agendou sozinho hoje, as sequências e o que foi liberado."""
    now = now or datetime.now(UTC)
    st = settings.get()
    with session_scope() as s:
        channels = [(c.id, c.name, bool(((c.settings or {}).get("agent") or {}).get("paused")))
                    for c in s.query(Channel).order_by(Channel.name).all()]
    by_channel: dict[str, list[dict[str, Any]]] = {}
    for row in streaks(now):
        by_channel.setdefault(row["channel_id"], []).append(row)
    out = []
    for cid, name, paused in channels:
        rows = by_channel.get(cid, [])
        publish = next((r for r in rows if r["por"] == "acao" and r["chave"] == PUBLISH_KIND), None)
        categories = [{"categoria": r["chave"], "label": settings.CATEGORIES.get(r["chave"], r["chave"]),
                       "seguidas": r["seguidas"], "total": r["total"]}
                      for r in rows if r["por"] == "categoria" and r["chave"] in settings.CATEGORIES]
        released = (st.get("channel_autonomy") or {}).get(cid) or {}
        out.append({
            "channel_id": cid,
            "channel_name": name,
            "canal_pausado": paused,
            "regra": rule(cid, st) or dict(settings.RULE_DEFAULT),
            "hoje": scheduled_today(cid, now),
            "agendar_seguidas": publish["seguidas"] if publish else 0,
            "categorias": sorted(categories, key=lambda c: -c["seguidas"]),
            "liberado": [{"categoria": c, "label": settings.CATEGORIES.get(c, c), "modo": m,
                          "modo_label": settings.MODES.get(m, m)} for c, m in released.items()],
        })
    return {"canais": out, "formatos": settings.PUBLISH_FORMATS, "por_dia_max": settings.PER_DAY_MAX,
            "limiares": {"agendar": PUBLISH_STREAK, "categoria": CATEGORY_STREAK, "espera_dias": COOLDOWN_DAYS}}
