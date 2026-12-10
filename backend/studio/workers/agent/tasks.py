"""Job do cérebro do agente (ADR 0006, fase 1): `agent_cycle`, um ciclo por job, sem projeto.

Payload: `kind` (manha|chat|livre|evento|semana|mes), `channel_id`, `message_id` (a sua mensagem, na conversa) e
`event_id` (o evento que pediu o ciclo). Ciclo que não pode rodar agora (agente desligado, sem orçamento, esperando o
limite do plano) termina sem erro, com o motivo no resultado.
"""

from __future__ import annotations

from typing import Any

from studio.workers.agent import brain
from studio.workers.jobs import JobContext, job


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
