"""Rota do "Pedir à IA" nas cenas: `POST /projects/{id}/scene-ai` começa o trabalho (`workers/pipeline/scene_ai`).

`instruction` é o pedido em texto; com `fix`, é o "Ajustar tudo" (as cenas que ainda não mostram o assunto ganham material
real). `scene_ids` limita às cenas escolhidas. O job grava uma versão só e diz em `before` a versão de antes (desfazer).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from studio.core.project import service
from studio.workers.jobs import ACTIVE_STATUSES, get_runner, list_jobs

router = APIRouter(prefix="/api/projects", tags=["pedir à IA"])

DOC_JOBS = frozenset({"script", "storyboard", "translate", "metadata", "autopilot", "package", "scene_ai"})
"""Trabalhos que regravam o documento: com um deles correndo, o pedido espera."""


class AskBody(BaseModel):
    instruction: str = Field(default="", max_length=2000)
    scene_ids: list[str] = Field(default_factory=list, max_length=400)
    fix: bool = False


@router.post("/{project_id}/scene-ai")
def ask(project_id: str, body: AskBody) -> dict[str, Any]:
    try:
        doc = service.get_doc(project_id)
    except service.ProjectNotFound as exc:
        raise HTTPException(status_code=404, detail="projeto não encontrado") from exc
    if not doc.scenes:
        raise HTTPException(status_code=409, detail="O projeto ainda não tem cenas.")
    instruction = " ".join(body.instruction.split())
    if not body.fix and len(instruction) < 3:
        raise HTTPException(status_code=422, detail="Escreva o que você quer mudar.")
    known = {s.id for s in doc.scenes}
    scene_ids = [s for s in body.scene_ids if s in known]
    if body.scene_ids and not scene_ids:
        raise HTTPException(status_code=409, detail="As cenas escolhidas não existem mais: recarregue a tela.")
    if any(j["kind"] in DOC_JOBS and j["status"] in ACTIVE_STATUSES for j in list_jobs(project_id, limit=100)):
        raise HTTPException(status_code=409, detail="Espere o trabalho em andamento terminar.")
    payload = {"instruction": instruction, "scene_ids": scene_ids, "fix": body.fix}
    return get_runner().submit("scene_ai", payload, project_id)
