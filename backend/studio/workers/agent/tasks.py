"""Jobs do agente (ADR 0006): `agent_cycle` (fase 1, um ciclo do cérebro por job, sem projeto) e
`channel_proposal` (fase 4, a proposta de um canal novo).

Payload do `agent_cycle`: `kind` (manha|chat|livre|evento|semana|mes), `channel_id`, `message_id` (a sua mensagem, na conversa) e
`event_id` (o evento que pediu o ciclo). Ciclo que não pode rodar agora (agente desligado, sem orçamento, esperando o
limite do plano) termina sem erro, com o motivo no resultado.
"""

from __future__ import annotations

from typing import Any

from studio.workers.agent import brain
from studio.workers.jobs import JobContext, job


@job("channel_proposal")
def channel_proposal(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Proposta de canal novo (ADR 0006, fase 4): uma chamada ao Claude; pronta, vira `montar_canal` na fila."""
    from studio.workers.agent import channels

    ctx.progress(0.1, "Montando a proposta de canal")
    out = channels.generate(str(payload.get("proposal_id") or ""), job_id=ctx.job_id)
    ctx.progress(1.0, f"Proposta de canal: {out['status_label'].lower()}")
    return {"proposal_id": out["id"], "status": out["status"], "error": out["error"]}


@job("agent_cycle")
def agent_cycle(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        run = brain.run_cycle(
            str(payload.get("kind") or "livre"),
            channel_id=payload.get("channel_id"),
            message_id=payload.get("message_id"),
            event_id=payload.get("event_id"),
            job_id=ctx.job_id,
            progress=ctx.progress,
        )
    except brain.CycleSkipped as exc:
        return {"skipped": str(exc)}
    ctx.progress(1.0, brain.KINDS.get(run["kind"], "Ciclo") + ": " + run["status"])
    return {"run_id": run["id"], "status": run["status"], "actions": len(run["actions"]),
            "waiting": sum(1 for a in run["actions"] if a["status"] == "proposta")}
