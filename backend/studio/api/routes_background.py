"""Rotas do vídeo de fundo (gameplay, clipes próprios): os arquivos do projeto e da biblioteca do canal, o modo
(atrás dos cartões ou no vídeo todo) e o escurecimento. Ver `studio.media.background_video`."""

from __future__ import annotations

import os
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, UploadFile

from studio.api.routes_projects import _rebuild
from studio.config import get_settings
from studio.core.project import service
from studio.core.project.characters import channel_bible
from studio.core.project.document import (
    BACKGROUND_KEY,
    BACKGROUND_MAX_FILES,
    BackgroundOverride,
    BackgroundVideo,
    ProjectDoc,
    effective_background,
)
from studio.media import background_video
from studio.media.ffmpeg import FFmpegError

router = APIRouter(prefix="/api", tags=["vídeo de fundo"])

FILES_PER_REQUEST = 6
_CHUNK = 1 << 20


def _doc(project_id: str) -> ProjectDoc:
    try:
        return service.get_doc(project_id)
    except service.ProjectNotFound as exc:
        raise HTTPException(status_code=404, detail="projeto não encontrado") from exc


def _channel_or_404(channel_id: str) -> dict[str, Any]:
    from studio.db import session_scope
    from studio.models import Channel

    with session_scope() as s:
        row = s.get(Channel, channel_id)
        if row is None:
            raise HTTPException(status_code=404, detail="canal não encontrado")
        return dict(row.style_bible or {})


def _save_channel(channel_id: str, bg: BackgroundVideo) -> None:
    from studio.db import session_scope
    from studio.models import Channel

    with session_scope() as s:
        row = s.get(Channel, channel_id)
        if row is None:
            raise HTTPException(status_code=404, detail="canal não encontrado")
        row.style_bible = {**(row.style_bible or {}), BACKGROUND_KEY: bg.model_dump(mode="json")}


def _file_name(raw: str | None, folder: Path) -> str:
    """Nome saneado, com extensão de vídeo aceita e sem pisar num arquivo que já existe."""
    name = Path(unicodedata.normalize("NFKC", raw or "").replace("\\", "/")).name
    stem, suffix = Path(name).stem, Path(name).suffix.lower()
    if suffix not in background_video.VIDEO_EXTS:
        allowed = ", ".join(sorted(background_video.VIDEO_EXTS))
        raise HTTPException(status_code=422, detail=f"Arquivo {name[:80] or '(sem nome)'} não aceito: use {allowed}.")
    stem = re.sub(r"[^\w\-]+", "_", stem).strip(" ._-")[:60] or "video"
    candidate, n = f"{stem}{suffix}", 2
    while (folder / candidate).exists():
        candidate, n = f"{stem}-{n}{suffix}", n + 1
    return candidate


def _store(files: list[UploadFile], folder: Path) -> list[str]:
    """Grava os vídeos enviados em `folder` (até `background_video.MAX_BYTES` cada) e devolve os nomes."""
    if not files:
        raise HTTPException(status_code=422, detail="Nenhum arquivo enviado.")
    if len(files) > FILES_PER_REQUEST:
        raise HTTPException(status_code=422, detail=f"No máximo {FILES_PER_REQUEST} vídeos por envio.")
    folder.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    for upload in files:
        name = _file_name(upload.filename, folder)
        tmp = folder / f".{uuid.uuid4().hex[:10]}.upload"
        size = 0
        try:
            with open(tmp, "wb") as fh:
                while chunk := upload.file.read(_CHUNK):
                    size += len(chunk)
                    if size > background_video.MAX_BYTES:
                        raise HTTPException(status_code=413,
                                            detail=f"{name}: passa de {background_video.MAX_BYTES // 1024**3} GB.")
                    fh.write(chunk)
            if size == 0:
                raise HTTPException(status_code=422, detail=f"{name}: arquivo vazio.")
            os.replace(tmp, folder / name)
        finally:
            tmp.unlink(missing_ok=True)
        try:
            from studio.media import reference_video

            reference_video.probe(folder / name)
        except (reference_video.ReferenceVideoError, FFmpegError) as exc:
            (folder / name).unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail=f"{name}: não é um vídeo que abre ({exc}).") from exc
        saved.append(name)
    return saved


def _listing(folder: Path, prefix: str) -> list[dict[str, Any]]:
    if not folder.is_dir():
        return []
    return [{"name": p.name, "size": p.stat().st_size, "path": f"{prefix}/{p.name}"}
            for p in sorted(folder.iterdir())
            if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in background_video.VIDEO_EXTS]


def _project_prefix(project_id: str) -> str:
    return f"uploads/{project_id}/{background_video.PROJECT_DIR}"


def _channel_prefix(channel_id: str) -> str:
    return f"{background_video.LIBRARY_DIR}/{channel_id}"


def _missing(files: list[str]) -> list[str]:
    root = get_settings().data_dir
    return [Path(f).name for f in files if not (root / f).is_file()]


def _project_view(doc: ProjectDoc) -> dict[str, Any]:
    bible = channel_bible(doc.channel_id)
    channel = BackgroundVideo.from_bible(bible)
    effective = effective_background(doc.background, bible)
    return {
        "override": doc.background.model_dump(mode="json"),
        "channel_id": doc.channel_id,
        "channel": channel.model_dump(mode="json") if doc.channel_id else None,
        "effective": effective.model_dump(mode="json") if effective else None,
        "files": _listing(background_video.project_dir(doc.id), _project_prefix(doc.id)),
        "channel_files": (_listing(background_video.library_dir(doc.channel_id), _channel_prefix(doc.channel_id))
                          if doc.channel_id else []),
    }


def _commit(project_id: str, doc: ProjectDoc, message: str, rebuild: bool) -> dict[str, Any]:
    version = service.commit(project_id, doc, message)
    return {"version": version, **_project_view(doc), **_rebuild(project_id, doc, rebuild)}


@router.get("/projects/{project_id}/background")
def get_project_background(project_id: str) -> dict[str, Any]:
    return _project_view(_doc(project_id))


@router.put("/projects/{project_id}/background")
def put_project_background(project_id: str, body: BackgroundOverride, rebuild: bool = False) -> dict[str, Any]:
    """Modo (None segue o canal), arquivos do projeto (vazio usa os do canal) e escurecimento."""
    missing = _missing(body.files)
    if missing:
        raise HTTPException(status_code=422, detail=f"vídeo de fundo sem arquivo: {', '.join(missing)}")
    new_doc = _doc(project_id).model_copy(deep=True)
    new_doc.background = body
    return _commit(project_id, new_doc, "Vídeo de fundo atualizado", rebuild)


@router.post("/projects/{project_id}/background/files")
def post_project_background_files(project_id: str, files: Annotated[list[UploadFile], File()]) -> dict[str, Any]:
    """Envia vídeos de fundo para o projeto (`uploads/<projeto>/background/`, até 2 GB cada). Entram na lista do
    projeto; com o fundo desligado, ele liga no vídeo todo (quem envia gameplay quer o gameplay na tela)."""
    doc = _doc(project_id)
    saved = _store(files, background_video.project_dir(project_id))
    new_doc = doc.model_copy(deep=True)
    prefix = _project_prefix(project_id)
    new_doc.background = new_doc.background.model_copy(update={
        "files": list(dict.fromkeys([*new_doc.background.files, *(f"{prefix}/{n}" for n in saved)]))[
            :BACKGROUND_MAX_FILES],
    })
    if effective_background(new_doc.background.model_copy(update={"mode": None}),
                            channel_bible(doc.channel_id)) is None and new_doc.background.mode in (None, "off"):
        new_doc.background.mode = "all"
    return {"saved": saved, **_commit(project_id, new_doc, "Vídeo de fundo enviado", False)}


@router.delete("/projects/{project_id}/background/files/{name}")
def delete_project_background_file(project_id: str, name: str) -> dict[str, Any]:
    """Tira um vídeo de fundo do projeto (o arquivo e a entrada na lista)."""
    doc = _doc(project_id)
    path = background_video.project_dir(project_id) / Path(name).name
    if Path(name).name != name or name.startswith(".") or not path.is_file():
        raise HTTPException(status_code=404, detail="vídeo de fundo não encontrado")
    path.unlink()
    rel = f"{_project_prefix(project_id)}/{name}"
    new_doc = doc.model_copy(deep=True)
    new_doc.background = new_doc.background.model_copy(
        update={"files": [f for f in new_doc.background.files if f != rel]})
    return _commit(project_id, new_doc, "Vídeo de fundo removido", False)


def _channel_view(channel_id: str, bible: dict[str, Any] | None = None) -> dict[str, Any]:
    bg = BackgroundVideo.from_bible(bible if bible is not None else _channel_or_404(channel_id))
    return {"background": bg.model_dump(mode="json"),
            "files": _listing(background_video.library_dir(channel_id), _channel_prefix(channel_id))}


@router.get("/channels/{channel_id}/background")
def get_channel_background(channel_id: str) -> dict[str, Any]:
    return _channel_view(channel_id)


@router.put("/channels/{channel_id}/background")
def put_channel_background(channel_id: str, body: BackgroundVideo) -> dict[str, Any]:
    """O fundo de todos os vídeos do canal (o projeto pode trocar ou desligar)."""
    _channel_or_404(channel_id)
    missing = _missing(body.files)
    if missing:
        raise HTTPException(status_code=422, detail=f"vídeo de fundo sem arquivo: {', '.join(missing)}")
    _save_channel(channel_id, body)
    return _channel_view(channel_id, {BACKGROUND_KEY: body.model_dump(mode="json")})


@router.post("/channels/{channel_id}/background/files")
def post_channel_background_files(channel_id: str, files: Annotated[list[UploadFile], File()]) -> dict[str, Any]:
    """Envia vídeos para a biblioteca de fundo do canal (`library/background/<canal>/`). Entram na lista do canal;
    com o fundo do canal desligado, ele liga no vídeo todo."""
    bible = _channel_or_404(channel_id)
    saved = _store(files, background_video.library_dir(channel_id))
    current = BackgroundVideo.from_bible(bible)
    prefix = _channel_prefix(channel_id)
    files_now = list(dict.fromkeys([*current.files, *(f"{prefix}/{n}" for n in saved)]))[:BACKGROUND_MAX_FILES]
    updated = current.model_copy(update={"files": files_now, "mode": "all" if current.mode == "off" else current.mode})
    _save_channel(channel_id, updated)
    return {"saved": saved, **_channel_view(channel_id, {BACKGROUND_KEY: updated.model_dump(mode="json")})}


@router.delete("/channels/{channel_id}/background/files/{name}")
def delete_channel_background_file(channel_id: str, name: str) -> dict[str, Any]:
    """Tira um vídeo da biblioteca de fundo do canal (o arquivo e a entrada na lista)."""
    bible = _channel_or_404(channel_id)
    path = background_video.library_dir(channel_id) / Path(name).name
    if Path(name).name != name or name.startswith(".") or not path.is_file():
        raise HTTPException(status_code=404, detail="vídeo de fundo não encontrado")
    path.unlink()
    rel = f"{_channel_prefix(channel_id)}/{name}"
    current = BackgroundVideo.from_bible(bible)
    updated = current.model_copy(update={"files": [f for f in current.files if f != rel]})
    _save_channel(channel_id, updated)
    return _channel_view(channel_id, {BACKGROUND_KEY: updated.model_dump(mode="json")})
