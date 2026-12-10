"""Regras do agente por evento (ADR 0006, decisão 2): o que não precisa do cérebro anda por regra.

- `manha` (a rotina da manhã terminou): põe na fila o ciclo do plano do dia (`agent_cycle`, tipo `manha`).
- `job_terminou`:
  - vídeo final de um **longo** pronto → sugerir Shorts e pedir para agendar;
  - sugestões de Shorts prontas → cortar as melhores (até `CUT_PER_VIDEO`) e gerar o vídeo final de cada uma;
  - vídeo final de um **Short cortado** pronto → pedir para agendar.

As ações passam pelo mesmo diário e pelo mesmo governador do cérebro: o que é nível 2 (agendar) só fica na fila de
aprovação. Com o agente desligado nos ajustes, as regras não criam nada.
"""

from __future__ import annotations

import logging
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


@handler(events.MANHA)
def on_morning(event: dict[str, Any]) -> str:
    from studio.workers.agent import brain

    ok, why = brain.can_think("manha")
    if not ok:
        return f"plano do dia não pedido: {why}"
    job = _submit()("agent_cycle", {"kind": "manha", "event_id": event["id"]})
    return f"plano do dia na fila (job {job.get('id')})"


def _ready_to_publish(project_id: str) -> bool:
    from studio.workers.publish.schedule import ready_for_youtube

    return any(r["project_id"] == project_id for r in ready_for_youtube())


def _after_render(row: dict[str, Any]) -> list[dict[str, Any]]:
    done: list[dict[str, Any]] = []
    title = row["title"]
    what = "do Short" if row.get("parent_id") else "de"
    if not row.get("parent_id") and _format(row) == "long"             and not ((row.get("settings") or {}).get("shorts_suggestions") or {}).get("items"):
        done.append(journal.record("sugerir_shorts", {"project_id": row["id"]}, origin="regra",
                                   reason=f"o vídeo final do longo '{title}' ficou pronto"))
    if _ready_to_publish(row["id"]):  # já enviado ou na fila: não pede de novo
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
    if status != "done" or not project_id or kind not in ("render", "shorts_suggest"):
        return "nada a fazer"
    if not settings.get()["active"]:
        return "agente desligado nos ajustes"
    row = _project(project_id)
    if row is None:
        return "projeto apagado"
    done = _after_render(row) if kind == "render" else _after_suggestions(row)
    if not done:
        return "nada a fazer"
    _notify(done, f"{row['title']}:")
    return "; ".join(f"{a['kind']}: {a['status']}" for a in done)
