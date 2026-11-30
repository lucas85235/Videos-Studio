"""Rotas de "Meus vídeos": a biblioteca do usuário (gameplay, gravações próprias) por canal. Ver
`studio.media.own_videos` (arquivos e manifesto) e `studio.workers.video_library` (análise e onde cada um é usado).

Todas são `def` (rodam no threadpool: gravam arquivos grandes e chamam o ffprobe).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from studio.db import session_scope
from studio.media import own_videos
from studio.models import Channel, Project
from studio.workers import video_library

router = APIRouter(prefix="/api/videos", tags=["meus vídeos"])

FILES_PER_REQUEST = 20
GENERAL_NAME = "Todos os canais"
GONE_CHANNEL = "Canal apagado"
PATH_MAX = 400


class VideoPatch(BaseModel):
    """Só os campos enviados mudam. `collection`: leva o arquivo para outro canal (ou `geral`), e o caminho muda."""

    path: str = Field(max_length=PATH_MAX)
    title: str | None = Field(default=None, max_length=600)
    note: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = Field(default=None, max_length=100)
    use_in_scenes: bool | None = None
    collection: str | None = Field(default=None, max_length=64)


class ImportBody(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    """O projeto apagado que ainda tem vídeos em `uploads/<projeto>/acervo`."""
    channel_id: str = Field(default="", max_length=64)
    """Para onde copiar; vazio: todos os canais (`geral`)."""


@contextmanager
def _errors() -> Iterator[None]:
    """Erros da biblioteca em respostas HTTP, com a mensagem em português."""
    try:
        yield
    except own_videos.VideoTooBig as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except own_videos.VideoBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except own_videos.VideoError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _collection(channel_id: str | None) -> str:
    """A coleção do canal pedido ("" e `geral`: todos os canais). 404 quando o canal não existe."""
    wanted = (channel_id or "").strip()
    if wanted in ("", own_videos.GENERAL):
        return own_videos.GENERAL
    with session_scope() as s:
        if not own_videos.valid_collection(wanted) or s.get(Channel, wanted) is None:
            raise HTTPException(status_code=404, detail="canal não encontrado")
    return wanted


def _existing(path: str) -> own_videos.OwnVideo:
    with _errors():
        own_videos.split_path(path)
    video = own_videos.get(path)
    if video is None:
        raise HTTPException(status_code=404, detail="Este vídeo não está mais na biblioteca.")
    return video


def _channel_names() -> dict[str, str]:
    with session_scope() as s:
        return {r.id: r.name for r in s.query(Channel.id, Channel.name).order_by(Channel.name).all()}


@router.get("")
def list_videos(channel_id: str | None = None) -> dict[str, Any]:
    """Os vídeos e onde cada um é usado. Sem `channel_id`, todas as coleções; com ele, a do canal e a geral."""
    names = _channel_names()
    if channel_id:
        wanted = _collection(channel_id)
        shown = list(dict.fromkeys([own_videos.GENERAL, wanted]))
    else:
        found = own_videos.collections()
        shown = list(dict.fromkeys([own_videos.GENERAL, *names, *found]))
    groups = {collection: own_videos.videos_of(collection) for collection in shown}
    videos = sorted((v for items in groups.values() for v in items), key=lambda v: v.added_at, reverse=True)
    used = video_library.usage(videos)
    return {
        "collections": [{"id": collection,
                         "name": GENERAL_NAME if collection == own_videos.GENERAL
                         else names.get(collection, GONE_CHANNEL),
                         "count": len(items), "bytes": sum(v.size for v in items)}
                        for collection, items in groups.items()],
        "items": [{**asdict(v), "used_in": used.get(v.path, [])} for v in videos],
    }


@router.post("")
def upload_videos(
    files: Annotated[list[UploadFile] | None, File()] = None,
    listed: Annotated[list[UploadFile] | None, File(alias="files[]")] = None,
    channel_id: Annotated[str, Form(max_length=64)] = "",
) -> dict[str, Any]:
    """Envia vídeos (até 2 GB cada) para o canal, ou para todos (`channel_id` vazio), e dispara a análise dos planos. O
    que não é um vídeo que abre é recusado; num envio com vários, os outros entram e o recusado vem em `errors` (sem
    nenhum aceito, a resposta é o erro do primeiro)."""
    uploads = [*(files or []), *(listed or [])]
    if not uploads:
        raise HTTPException(status_code=422, detail="Nenhum vídeo enviado.")
    if len(uploads) > FILES_PER_REQUEST:
        raise HTTPException(status_code=422, detail=f"No máximo {FILES_PER_REQUEST} vídeos por envio.")
    collection = _collection(channel_id)
    saved: list[own_videos.OwnVideo] = []
    errors: list[dict[str, str]] = []
    first: own_videos.VideoError | None = None
    for upload in uploads:
        try:
            saved.append(own_videos.add_stream(upload.file, upload.filename or "", collection, size=upload.size))
        except own_videos.VideoError as exc:
            first = first or exc
            errors.append({"file": os.path.basename(upload.filename or ""), "message": str(exc)})
    if not saved and first is not None:
        with _errors():
            raise first
    result: dict[str, Any] = {"saved": [asdict(v) for v in saved], "job": video_library.submit(collection)}
    if errors:
        result["errors"] = errors
    return result


@router.patch("")
def patch_video(body: VideoPatch) -> dict[str, Any]:
    """Título, o que aparece, etiquetas, se a IA pode usar e o canal. Mudando de canal, o fundo e os acervos que usavam
    o vídeo passam a apontar para o novo lugar."""
    video = _existing(body.path)
    target = _collection(body.collection) if body.collection is not None else None
    with _errors():
        updated = own_videos.update(body.path, title=body.title, note=body.note, tags=body.tags,
                                    use_in_scenes=body.use_in_scenes, collection=target)
    if updated.path != video.path:
        video_library.replace_background(video.path, updated.path, "Vídeo de fundo mudou de canal nos Meus vídeos")
        video_library.follow_in_pools(video.path, updated.path)
    if updated.use_in_scenes and (updated.path != video.path or not video.use_in_scenes):
        video_library.submit(updated.collection)  # o canal novo pode usar outra duração de trecho
    return asdict(updated)


def _in_use(path: str) -> dict[str, Any] | None:
    """O corpo do 409: quem tem o vídeo no fundo (None: ninguém)."""
    lists = video_library.background_lists(path)
    if not lists["projects"] and not lists["channels"]:
        return None
    where = [f"o canal {c['name']}" for c in lists["channels"]] + [f"o projeto “{p['title']}”" for p in lists["projects"]]
    shown = ", ".join(where[:4]) + (f" e mais {len(where) - 4}" if len(where) > 4 else "")
    return {
        "message": f"Este vídeo está no fundo de: {shown}.",
        "used_in": [{"project_id": p["id"], "title": p["title"], "how": "fundo"} for p in lists["projects"]],
        "channels": lists["channels"],
    }


@router.delete("")
def delete_video(path: Annotated[str, Query(max_length=PATH_MAX)], force: bool = False) -> dict[str, Any]:
    """Apaga o vídeo da biblioteca. No fundo de algum projeto ou canal: 409 com a lista, a não ser com `force` (aí ele
    sai dessas listas). As cenas que mostram um trecho têm a cópia delas e não mudam; o plano que o planejador de edição
    tirou dele (`SubShot.source` "pool") volta ao visual da cena na próxima prévia, com aviso."""
    _existing(path)
    used = _in_use(path)
    if used is not None and not force:
        raise HTTPException(status_code=409, detail=used)
    with _errors():
        own_videos.remove(path)
    if used is not None:
        video_library.replace_background(path, None, "Vídeo de fundo removido (apagado dos Meus vídeos)")
    return {"deleted": path, "used_in": used["used_in"] if used else [], "channels": used["channels"] if used else []}


def _project_ids() -> list[str]:
    with session_scope() as s:
        return [r.id for r in s.query(Project.id).all()]


@router.get("/orphans")
def list_orphans() -> list[dict[str, Any]]:
    """Os vídeos próprios de projetos apagados que ainda estão no disco e fora da biblioteca, por projeto."""
    return own_videos.orphans(_project_ids())


@router.post("/import")
def import_orphans(body: ImportBody) -> dict[str, Any]:
    """Copia para a biblioteca os vídeos do projeto apagado (o original fica onde está; o que já veio é pulado) e
    dispara a análise dos planos."""
    collection = _collection(body.channel_id)
    if body.project_id in _project_ids():
        raise HTTPException(status_code=409, detail="Este projeto ainda existe: os vídeos dele estão no acervo dele.")
    with _errors():
        saved, skipped, warnings = own_videos.import_orphans(body.project_id, collection)
    if not saved and warnings and not skipped:
        raise HTTPException(status_code=422, detail=" ".join(warnings[:3]))
    return {"saved": [asdict(v) for v in saved], "skipped": skipped, "warnings": warnings,
            "job": video_library.submit(collection)}
