"""Regras do agente por evento (ADR 0006, decisão 2): o que não precisa do cérebro anda por regra.

- `manha` (a rotina da manhã terminou): fecha as previsões maduras, marca a revisão das lições aplicadas, tira
  preferências das suas decisões (fase 2), mede as metas dos canais e propõe revisar o canal sem tração (fase 4),
  fecha as validações de produto que venceram (fase 5), pede mais autonomia quando os seus dados justificam, reavalia
  os pedidos de agendar que esperam você num canal com a regra de publicação ligada (fase 6) e põe na fila o ciclo do
  dia: `mes` no dia 1, `semana` na segunda-feira e `manha` nos outros dias (as retros
  também planejam o dia).
- `job_terminou`:
  - coleta de métricas pronta → fecha as previsões que ficaram maduras;
  - vídeo final de um **longo** pronto → sugerir Shorts e pedir para agendar;
  - sugestões de Shorts prontas → cortar as melhores (até `CUT_PER_VIDEO`) e gerar o vídeo final de cada uma;
  - vídeo final de um **Short cortado** pronto → pedir para agendar;
  - com a regra de publicação do canal ligada (fase 6), o vídeo final pronto pede antes a conferência
    (`conferir_video`); conferência pronta → agendar, que sai sozinho se o vídeo passar na regra;
  - envio ao YouTube de um agendamento automático que falhou → pausa a regra do canal e avisa.

As ações passam pelo mesmo diário e pelo mesmo governador do cérebro: o que é nível 2 (agendar) só fica na fila de
aprovação, a não ser que a regra de publicação do canal deixe. Com o agente desligado nos ajustes, as regras não
criam nada (a pausa da regra depois de um envio que falhou vale sempre).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from studio.workers.agent import chat, events, journal, settings
from studio.workers.agent.handlers import handler

log = logging.getLogger(__name__)

CUT_PER_VIDEO = 2


def _submit() -> Any:
    from studio.workers.jobs import get_runner

    return get_runner().submit


def _project(project_id: str) -> dict[str, Any] | None:
    from studio.core.project import service

    try:
        return service.get_project_row(project_id)
    except service.ProjectNotFound:
        return None


def _format(row: dict[str, Any]) -> str | None:
    from studio.workers.ops.stock import project_format

    return project_format(row["id"], row["style_id"], row.get("settings"))


def _notify(done: list[dict[str, Any]], title: str) -> None:
    """Um aviso na conversa com o que a regra fez sozinha no modo "avisar" (e o que ficou esperando você)."""
    told = [a for a in done if a.get("mode") == "avisar" and a["status"] == "executada"]
    waiting = [a for a in done if a["status"] == "proposta" and not a.get("duplicate")]
    failed = [a for a in done if a["status"] == "falhou"]
    lines = [f"- {(a['result'] or {}).get('texto') or a['label']}" for a in told]
    lines += [f"- esperando você: {a['label']} ({a['reason']})" for a in waiting]
    lines += [f"- não deu: {a['label']}: {a['error']}" for a in failed]
    if lines:
        chat.post_agent(f"{title}\n" + "\n".join(lines), refs={"actions": [a["id"] for a in done]})


def morning_kind(now: datetime) -> str:
    """O ciclo da manhã: retro do mês no dia 1, retro da semana na segunda-feira, plano do dia nos outros dias."""
    local = now.astimezone()
    if local.day == 1:
        return "mes"
    if local.weekday() == 0:
        return "semana"
    return "manha"


def _learn(now: datetime) -> str:
    """O aprendizado que não precisa do cérebro (barato, sem LLM). Uma parte que quebra não para as outras."""
    from studio.workers.agent import learning, memory

    notes: list[str] = []
    try:
        closed = learning.close_predictions(now)
        if sum(closed.values()):
            notes.append("previsões fechadas: " + ", ".join(f"{k} {v}" for k, v in closed.items() if v))
    except Exception:  # noqa: BLE001
        log.exception("agente: fechar as previsões falhou")
    try:
        if n := learning.schedule_reviews(now):
            notes.append(f"{n} lição(ões) com data de revisão")
    except Exception:  # noqa: BLE001
        log.exception("agente: marcar a revisão das lições falhou")
    try:
        found = memory.reflect_feedback(now)
        if any(found.values()):
            notes.append("preferências: " + ", ".join(f"{k} {v}" for k, v in found.items() if v))
    except Exception:  # noqa: BLE001
        log.exception("agente: a reflexão sobre as suas decisões falhou")
    try:
        from studio.workers.agent import channels

        goals = channels.check_goals(now)
        notes.extend(goals)
        if goals:
            chat.post_agent("Metas dos canais:\n" + "\n".join(f"- {g}" for g in goals))
    except Exception:  # noqa: BLE001
        log.exception("agente: a conferência das metas falhou")
    try:
        from studio.workers.agent import products

        notes.extend(products.check_validations(now))
    except Exception:  # noqa: BLE001
        log.exception("agente: a conferência das validações de produto falhou")
    try:
        from studio.workers.agent import autonomy

        notes.extend(autonomy.suggest(now))
    except Exception:  # noqa: BLE001
        log.exception("agente: o pedido de mais autonomia falhou")
    try:
        from studio.workers.agent import autonomy

        retried = autonomy.retry_waiting(now)  # o envio pega o executor só se algum sair
        if retried:
            _notify(retried, "Pela regra de publicação do canal:")
            notes.append(f"{len(retried)} agendamento(s) reavaliado(s) pela regra")
    except Exception:  # noqa: BLE001
        log.exception("agente: reavaliar os agendamentos pela regra falhou")
    return "; ".join(notes)


@handler(events.MANHA)
def on_morning(event: dict[str, Any]) -> str:
    from studio.workers.agent import brain

    now = datetime.now(UTC)
    learned = _learn(now) if settings.get()["active"] else ""
    kind = morning_kind(now)
    ok, why = brain.can_think(kind, now)
    tail = f" ({learned})" if learned else ""
    if not ok:
        return f"{brain.KINDS[kind].lower()} não pedido: {why}{tail}"
    job = _submit()("agent_cycle", {"kind": kind, "event_id": event["id"]})
    return f"{brain.KINDS[kind].lower()} na fila (job {job.get('id')}){tail}"


def _ready_to_publish(project_id: str) -> bool:
    from studio.workers.publish.schedule import ready_for_youtube

    return any(r["project_id"] == project_id for r in ready_for_youtube())


def _after_render(row: dict[str, Any]) -> list[dict[str, Any]]:
    done: list[dict[str, Any]] = []
    title = row["title"]
    what = "do Short" if row.get("parent_id") else "de"
    suggested = ((row.get("settings") or {}).get("shorts_suggestions") or {}).get("items")
    if not row.get("parent_id") and _format(row) == "long" and not suggested:
        done.append(journal.record("sugerir_shorts", {"project_id": row["id"]}, origin="regra",
                                   reason=f"o vídeo final do longo '{title}' ficou pronto"))
    if _ready_to_publish(row["id"]):  # já enviado ou na fila: não pede de novo
        from studio.workers.agent import autonomy

        check = None
        if autonomy.check_first(row["id"], row.get("channel_id")):
            check = journal.record("conferir_video", {"project_id": row["id"]}, origin="regra",
                                   reason=f"o vídeo final {what} '{title}' ficou pronto; a publicação automática do "
                                          "canal só agenda depois da conferência")
            done.append(check)
        if check is None or check["status"] in ("bloqueada", "falhou"):  # sem conferência, o pedido vai para você
            done.append(journal.record("agendar_publicacao", {"project_id": row["id"]}, origin="regra",
                                       reason=f"o vídeo final {what} '{title}' ficou pronto"))
    return done


def _after_suggestions(row: dict[str, Any]) -> list[dict[str, Any]]:
    from studio.workers.shorts.derive import children_of

    items = ((row.get("settings") or {}).get("shorts_suggestions") or {}).get("items") or []
    if not items or children_of(row["id"]):
        return []
    done: list[dict[str, Any]] = []
    for index in range(min(CUT_PER_VIDEO, len(items))):
        cut = journal.record("cortar_short", {"project_id": row["id"], "indice": index}, origin="regra",
                             reason=f"sugestão {index + 1} de Short do longo '{row['title']}'")
        done.append(cut)
        child = (cut.get("result") or {}).get("project_id")
        if cut["status"] == "executada" and child:
            done.append(journal.record("renderizar_short", {"project_id": child}, origin="regra",
                                       reason="Short cortado: gerar o vídeo final"))
    return done


@handler(events.JOB_TERMINOU)
def on_job_finished(event: dict[str, Any]) -> str:
    payload = event.get("payload") or {}
    kind, status, project_id = payload.get("kind"), payload.get("status"), payload.get("project_id")
    if status == "done" and kind == "metrics_collect":
        if not settings.get()["active"]:
            return "agente desligado nos ajustes"
        from studio.workers.agent import learning

        closed = learning.close_predictions()
        return "previsões fechadas: " + (", ".join(f"{k} {v}" for k, v in closed.items() if v) or "nenhuma")
    if kind == "publish_youtube" and status == "failed":
        from studio.workers.agent import autonomy

        paused = autonomy.after_publish_failed(payload.get("job_id"), project_id, str(payload.get("error") or ""))
        return f"publicação automática pausada: {paused}" if paused else "nada a fazer"
    if status != "done" or not project_id or kind not in ("render", "shorts_suggest", "final_check"):
        return "nada a fazer"
    if not settings.get()["active"]:
        return "agente desligado nos ajustes"
    row = _project(project_id)
    if row is None:
        return "projeto apagado"
    if kind == "final_check":
        from studio.workers.agent import autonomy

        done = autonomy.after_check(project_id, submit=_submit())
    else:
        done = _after_render(row) if kind == "render" else _after_suggestions(row)
    if not done:
        return "nada a fazer"
    _notify(done, f"{row['title']}:")
    return "; ".join(f"{a['kind']}: {a['status']}" for a in done)
