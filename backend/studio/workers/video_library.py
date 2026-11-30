"""Meus vídeos: onde cada vídeo da biblioteca é usado e o job que analisa os novos.

O job `video_library` corta em planos (`clips.analyze`) os vídeos que entraram na biblioteca, com a duração de trecho do
estilo padrão do canal: a coleta rápida do próximo storyboard só usa o que já está analisado, então sem isto o vídeo novo
ficaria de fora até alguém clicar em "Atualizar acervo". Um job por vez em cada coleção: o que entrar enquanto ele roda é
analisado na mesma rodada. Offline (e nos testes) a descrição dos planos vem do provedor simulado, nunca de um pago.

O uso (`usage`, `background_lists`) sai do documento atual de cada projeto e do fundo dos canais, com cache por versão:
a lista da tela não abre todos os projetos a cada visita.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from dataclasses import dataclass, field
from typing import Any

from studio.config import get_settings
from studio.core.project import service
from studio.core.project.document import (
    BACKGROUND_KEY,
    BackgroundOverride,
    BackgroundVideo,
    effective_background,
)
from studio.core.project.pool import load_pool, pool_path, save_pool
from studio.core.styles.library import DEFAULT_STYLE_ID, StyleNotFound, get_style
from studio.db import session_scope
from studio.media import clips, own_videos
from studio.media.ffmpeg import FFmpegError
from studio.models import Channel, Job, Project, ProjectVersion
from studio.workers.jobs import ACTIVE_STATUSES, JobContext, get_runner, job, job_dict

log = logging.getLogger(__name__)

KIND = "video_library"


# --------------------------------------------------------------------------------------------
# Análise dos vídeos novos
# --------------------------------------------------------------------------------------------

_submit_lock = threading.RLock()
_closed: set[str] = set()
"""Jobs que já conferiram a última vez e estão fechando: o vídeo que chega agora precisa de um job novo."""


def clip_lengths(collection: str) -> list[float]:
    """Durações máximas de trecho (`official_max_clip_s`) dos estilos padrão que vão usar a coleção: o do canal dela ou,
    na geral, o de cada canal. A análise é por duração, e os estilos quase sempre usam a mesma."""
    with session_scope() as s:
        if collection == own_videos.GENERAL:
            styles = [row.default_style_id for row in s.query(Channel).order_by(Channel.id).all()]
        else:
            row = s.get(Channel, collection)
            styles = [row.default_style_id if row is not None else None]
    lengths: set[float] = set()
    for style_id in {sid or DEFAULT_STYLE_ID for sid in styles} or {DEFAULT_STYLE_ID}:
        try:
            style = get_style(style_id)
        except (StyleNotFound, ValueError):
            style = get_style(DEFAULT_STYLE_ID)
        lengths.add(round(float(style.art.sources.official_max_clip_s), 3))
    return sorted(lengths)


def pending(collection: str, done: set[str] | frozenset[str] = frozenset()) -> list[own_videos.OwnVideo]:
    """Os vídeos da coleção que ainda faltam analisar em alguma das durações, fora os de `done` (caminhos já tentados).
    O que a IA não pode usar nas cenas não precisa de planos. Só olha o cache: não roda o ffmpeg nem chama a visão."""
    lengths = clip_lengths(collection)
    videos = [v for v in own_videos.videos_of(collection)
              if v.dur > 0 and v.use_in_scenes and v.path not in done]
    keys = own_videos.keys_of(videos)
    return [v for v in videos if keys[v.path] and not all(clips.has_analysis(keys[v.path], max_clip_s=length)
                                                          for length in lengths)]


def active_job(collection: str) -> dict[str, Any] | None:
    """O job na fila ou rodando para a coleção, se houver (o que já está fechando não conta)."""
    with session_scope() as s:
        rows = (s.query(Job).filter(Job.kind == KIND, Job.status.in_(ACTIVE_STATUSES))
                .order_by(Job.created_at.desc()).all())
        for row in rows:
            if row.id not in _closed and str((row.payload or {}).get("collection")) == collection:
                return job_dict(row)
    return None


def submit(collection: str) -> dict[str, Any] | None:
    """Enfileira a análise da coleção (ou devolve o job que já está nela: ele pega os vídeos novos antes de terminar).
    None: não há nada para analisar."""
    with _submit_lock:
        active = active_job(collection)
        if active is not None:
            return active
        if not pending(collection):
            return None
        return get_runner().submit(KIND, {"collection": collection})


@job(KIND)
def run_video_library(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Corta em planos os vídeos da coleção (`{collection}`) ainda sem análise, um por vez, com progresso. Cancelado,
    para entre os planos e o que já foi analisado fica. O vídeo que não dá para ler vira aviso e não para os outros."""
    collection = str(payload["collection"])
    done: set[str] = set()
    analyzed = 0
    warnings: list[str] = []
    queue = pending(collection)
    while True:
        for video in queue:
            if ctx.cancelled():
                break
            done.add(video.path)
            total = len(done) + len([v for v in queue if v.path not in done])
            ctx.progress((len(done) - 1) / max(1, total), f"{len(done)} de {total}: {video.title}")
            path = own_videos.collection_dir(collection) / video.file
            try:
                for length in clip_lengths(collection):
                    clips.analyze(path, max_clip_s=length, label=own_videos.ANALYSIS_LABEL, cancelled=ctx.cancelled)
                analyzed += 1
            except clips.ClipCancelled:
                break
            except (clips.ClipError, FFmpegError, OSError, ValueError, RuntimeError,
                    subprocess.TimeoutExpired) as exc:
                log.warning("análise do vídeo %s falhou: %s", video.path, exc)
                warnings.append(f"{video.title}: não deu para analisar ({str(exc)[:160]}).")
        with _submit_lock:
            # A última conferência é feita com a trava: o envio que chegou antes dela está na lista, e o que chegar
            # depois vê o job fechado e abre outro.
            queue = [] if ctx.cancelled() else pending(collection, done)
            if not queue:
                _closed.add(ctx.job_id)
                break
    result: dict[str, Any] = {"collection": collection, "analyzed": analyzed}
    if warnings:
        result["warnings"] = warnings
    return result


# --------------------------------------------------------------------------------------------
# Onde o vídeo é usado
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _DocUse:
    background: dict[str, Any] = field(default_factory=dict)
    """`ProjectDoc.background` como está no banco."""
    scene_keys: frozenset[str] = frozenset()
    """Chaves dos vídeos da biblioteca que alguma cena mostra (a mídia dela ou um subplano)."""


_uses: dict[tuple[str, str], tuple[tuple[object, ...], _DocUse]] = {}
_uses_lock = threading.Lock()


def _pool_stamp(project_id: str) -> tuple[object, ...]:
    try:
        st = pool_path(project_id).stat()
    except (OSError, ValueError):
        return ()
    return st.st_size, st.st_mtime_ns


def _pool_keys(project_id: str, pool_ids: set[str]) -> set[str]:
    """As chaves da biblioteca nos itens do acervo do projeto que as cenas citam."""
    try:
        raw = json.loads(pool_path(project_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    items = raw.get("items") if isinstance(raw, dict) else None
    return {key for item in items or [] if isinstance(item, dict) and item.get("id") in pool_ids
            and (key := own_videos.source_key(item.get("source_id")))}


def _read_use(project_id: str, doc: dict[str, Any]) -> _DocUse:
    keys: set[str] = set()
    pool_ids: set[str] = set()

    def media(ref: object) -> None:
        if isinstance(ref, dict):
            keys.add(own_videos.source_key(ref.get("candidate_id")))
            pool_ids.add(str(ref.get("pool_id") or ""))

    for scene in doc.get("scenes") or []:
        media((scene.get("visual") or {}).get("media"))
        for shot in scene.get("shots") or []:
            media(shot.get("media"))
            pool_ids.add(str(shot.get("pool_id") or ""))
    pool_ids.discard("")
    if pool_ids:
        keys |= _pool_keys(project_id, pool_ids)
    keys.discard("")
    background = doc.get("background")
    return _DocUse(background=background if isinstance(background, dict) else {}, scene_keys=frozenset(keys))


def _project_uses() -> list[tuple[str, str, str | None, _DocUse]]:
    """(id, título, canal, uso) de cada projeto; só relê o documento que mudou de versão (ou de acervo)."""
    base = str(get_settings().data_dir)
    out: list[tuple[str, str, str | None, _DocUse]] = []
    with session_scope() as s:
        rows = [(r.id, r.title, r.channel_id, r.current_version)
                for r in s.query(Project.id, Project.title, Project.channel_id, Project.current_version)
                .order_by(Project.updated_at.desc()).all()]
        for project_id, title, channel_id, version in rows:
            stamp = (version, *_pool_stamp(project_id))
            with _uses_lock:
                cached = _uses.get((base, project_id))
            if cached is None or cached[0] != stamp:
                doc = (s.query(ProjectVersion.doc).filter_by(project_id=project_id, number=version).scalar()) or {}
                cached = (stamp, _read_use(project_id, doc))
                with _uses_lock:
                    _uses[(base, project_id)] = cached
            out.append((project_id, title, channel_id, cached[1]))
    with _uses_lock:
        alive = {project_id for project_id, *_rest in rows}
        for gone in [k for k in _uses if k[0] != base or k[1] not in alive]:
            _uses.pop(gone, None)
    return out


def _override(background: dict[str, Any]) -> BackgroundOverride:
    try:
        return BackgroundOverride.model_validate(background)
    except ValueError:
        return BackgroundOverride()


def _bibles() -> dict[str, tuple[str, dict[str, Any]]]:
    """Id do canal → (nome, `style_bible`)."""
    with session_scope() as s:
        return {r.id: (r.name, dict(r.style_bible or {})) for r in s.query(Channel).order_by(Channel.name).all()}


def usage(videos: list[own_videos.OwnVideo]) -> dict[str, list[dict[str, str]]]:
    """Onde cada vídeo aparece: caminho → `[{project_id, title, how}]`. `fundo`: o vídeo de fundo que vale no projeto
    (o dele ou o do canal, ligado); `cena`: alguma cena mostra um trecho dele."""
    if not videos:
        return {}
    by_path: dict[str, list[dict[str, str]]] = {v.path: [] for v in videos}
    paths_of: dict[str, list[str]] = {}
    for path, key in own_videos.keys_of(videos).items():
        if key:
            paths_of.setdefault(key, []).append(path)
    bibles = _bibles()
    for project_id, title, channel_id, use in _project_uses():
        bible = bibles.get(channel_id or "", ("", {}))[1]
        background = effective_background(_override(use.background), bible)
        for path in background.files if background is not None else []:
            if path in by_path:
                by_path[path].append({"project_id": project_id, "title": title, "how": "fundo"})
        for key in use.scene_keys:
            for path in paths_of.get(key, []):
                by_path[path].append({"project_id": project_id, "title": title, "how": "cena"})
    return by_path


def background_lists(path: str) -> dict[str, list[dict[str, str]]]:
    """Quem tem o vídeo na lista do vídeo de fundo, ligado ou não: `{projects: [{id, title}], channels: [{id, name}]}`.
    (Desligado também conta: apagar o arquivo deixaria a lista apontando para o nada.)"""
    projects = [{"id": project_id, "title": title} for project_id, title, _channel, use in _project_uses()
                if path in _override(use.background).files]
    channels = [{"id": channel_id, "name": name} for channel_id, (name, bible) in _bibles().items()
                if path in BackgroundVideo.from_bible(bible).files]
    return {"projects": projects, "channels": channels}


def follow_in_pools(path: str, new: str) -> list[str]:
    """O vídeo mudou de canal: os acervos que têm trechos dele passam a apontar para o novo lugar. A mídia da cena é uma
    cópia do trecho, mas o plano que o planejador de edição põe DENTRO da cena (`SubShot.source` "pool") toca o arquivo
    da biblioteca. Devolve os projetos cujo acervo mudou."""
    changed: list[str] = []
    with session_scope() as s:
        project_ids = [r.id for r in s.query(Project.id).all()]
    for project_id in project_ids:
        try:
            if path not in pool_path(project_id).read_text(encoding="utf-8"):
                continue
            pool = load_pool(project_id)
            items = [i.model_copy(update={"path": new}) if i.path == path and own_videos.source_key(i.source_id) else i
                     for i in pool.items]
            if items != pool.items:
                save_pool(project_id, pool.model_copy(update={"items": items}))
                changed.append(project_id)
        except (OSError, ValueError) as exc:  # sem acervo ainda, ou acervo ilegível: a próxima coleta acerta
            log.info("o acervo do projeto %s ficou como estava: %s", project_id, exc)
    return changed


def replace_background(path: str, new: str | None, message: str) -> dict[str, list[dict[str, str]]]:
    """Troca o vídeo nas listas de fundo dos projetos e dos canais (None: tira dele). Devolve quem mudou."""
    changed = background_lists(path)

    def swap(files: list[str]) -> list[str]:
        out = [new if f == path else f for f in files] if new else [f for f in files if f != path]
        return list(dict.fromkeys(out))

    for entry in changed["projects"]:
        try:
            doc = service.get_doc(entry["id"])
        except (service.ProjectNotFound, ValueError) as exc:  # documento que não abre não segura os outros
            log.warning("a lista de fundo do projeto %s ficou como estava: %s", entry["id"], exc)
            continue
        doc.background = doc.background.model_copy(update={"files": swap(doc.background.files)})
        service.commit(entry["id"], doc, message)
    if changed["channels"]:
        ids = {entry["id"] for entry in changed["channels"]}
        with session_scope() as s:
            for row in s.query(Channel).filter(Channel.id.in_(ids)).all():
                bg = BackgroundVideo.from_bible(row.style_bible)
                updated = bg.model_copy(update={"files": swap(bg.files)})
                row.style_bible = {**(row.style_bible or {}), BACKGROUND_KEY: updated.model_dump(mode="json")}
    return changed
