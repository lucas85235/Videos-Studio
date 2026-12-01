"""Rotas da tela Timeline.

- `GET /projects/{id}/editor?lang=`: a tela inteira (`editor_view`): a timeline do documento de agora, montada na hora só
  com o que já está pronto (nenhum job, nenhuma cota), com o que liga cada coisa na tela ao documento.
- `POST /projects/{id}/editor/...`: as edições da Timeline. Cada uma vira uma versão do projeto (o desfazer é o
  `checkout` da versão anterior) e devolve `{version, scene_id, dropped, view}`, com a tela já atualizada. `version` no
  pedido é a versão que a tela mostrava: se o projeto mudou por fora (outra aba, um job), responde 409 e nada é feito.
- `GET /thumb?path=&h=&t=`: miniatura de uma imagem ou de um quadro de vídeo da pasta de dados, em cache.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel, Field

from studio.api.routes_media import AttachBody, resolve_media
from studio.config import get_settings
from studio.core.project import service
from studio.core.project.document import FxEvent, FxType, ProjectDoc
from studio.core.project.media_edit import scene_label
from studio.core.project.ops import OpError
from studio.core.project.pool import Pool, load_pool
from studio.core.project.timeline_edit import (
    Cuts,
    EditLocked,
    EditResult,
    add_fx,
    change_fx,
    move_cut,
    move_fx,
    remove_cut,
    remove_fx,
    set_material,
    set_texts,
    split_at,
    word_at,
)
from studio.media import meme_library
from studio.media.ffmpeg import FFmpegError, run_ffmpeg
from studio.workers.pipeline import draft as draft_mod
from studio.workers.pipeline import edit_plan, editor_view

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["timeline"])

STALE = "O projeto mudou por fora desta tela: recarregue antes de editar de novo."
CLIP_SLACK = 1.25
CLIP_EXTRA_S = 4.0
"""O trecho do vídeo do usuário que vai para a cena passa do tamanho dela: alongar a cena (ou a voz final, mais lenta que
a da prévia) continua mostrando vídeo em vez de parar no último quadro."""


# --- rascunho em memória --------------------------------------------------------------------------------------------

_LOCK = threading.Lock()
_EDITING: dict[str, threading.Lock] = {}
_DRAFTS: OrderedDict[tuple[str, str], tuple[tuple[Any, ...], draft_mod.Draft]] = OrderedDict()
_MAX_DRAFTS = 4


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _signature(project_id: str, lang: str, version: int) -> tuple[Any, ...]:
    """O que faz o rascunho guardado não valer mais: versão nova, build, som ou complemento novos, ou acervo novo."""
    settings = get_settings()
    out = settings.outputs_dir / project_id / lang
    return (version, _stamp(out / draft_mod.SAVED_FILE), _stamp(out / draft_mod.SOUND_FILE),
            _stamp(out / draft_mod.EXTRAS_FILE),
            _stamp(settings.data_dir / "uploads" / project_id / "pool.json"))


def _draft(project_id: str, lang: str | None, *, fresh: bool = False) -> draft_mod.Draft:
    """O rascunho do projeto. Para as edições vale o guardado (a divisão das palavras só muda com a versão); a leitura
    da tela monta de novo (uma imagem que acabou de ficar pronta aparece)."""
    try:
        version = service.get_project_row(project_id)["current_version"]
        lang = lang or service.get_doc(project_id, version).primary_language
    except service.ProjectNotFound as exc:
        raise HTTPException(status_code=404, detail="projeto não encontrado") from exc
    key, signature = (project_id, lang), _signature(project_id, lang, version)
    with _LOCK:
        kept = _DRAFTS.get(key)
    if kept is not None and kept[0] == signature and not fresh:
        return kept[1]
    if lang not in service.get_doc(project_id, version).languages:
        raise HTTPException(status_code=422, detail="Este projeto não tem esse idioma.")
    try:
        found = draft_mod.build_draft(project_id, lang)
    except draft_mod.DraftUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    with _LOCK:
        _DRAFTS[key] = (signature, found)
        _DRAFTS.move_to_end(key)
        while len(_DRAFTS) > _MAX_DRAFTS:
            _DRAFTS.popitem(last=False)
    return found


@router.get("/projects/{project_id}/editor")
def get_editor(project_id: str, lang: str | None = None) -> dict[str, Any]:
    """A tela Timeline do projeto. 409 quando ainda não há o que mostrar (sem roteiro ou sem cenas), com o motivo."""
    return editor_view.editor_view(_draft(project_id, lang, fresh=True))


# --- edições --------------------------------------------------------------------------------------------------------


class EditBody(BaseModel):
    version: int | None = None
    """A versão que a tela mostrava (None: não confere)."""
    lang: str | None = None
    scene_id: str


class CutBody(EditBody):
    word: int = Field(ge=0)
    """Índice da palavra no trecho da narração."""


class RemoveBody(EditBody):
    keep: str | None = None
    """A vizinha que cobre a fala (None: a anterior; sem ela, a seguinte)."""


class Expect(BaseModel):
    """O que a tela mostrava naquela posição. Duas edições seguidas podem mudar as posições: sem conferir, a segunda
    mexeria em outro efeito (ou plano)."""

    type: str | None = None
    at: str | None = None


class FxMoveBody(EditBody):
    index: int = Field(ge=0)
    expect: Expect | None = None
    to_scene_id: str
    at: str


class FxPatchBody(EditBody):
    index: int = Field(ge=0)
    expect: Expect | None = None
    at: str | None = None
    dur_ms: int | None = Field(default=None, ge=40, le=8000)
    params: dict[str, Any] | None = None
    """Parâmetros que mudam; None apaga o parâmetro."""
    locked: bool | None = None
    off: bool | None = None
    """True apaga o efeito (fica no documento só para o "Reeditar" não pôr outro igual no lugar)."""


class FxAddBody(EditBody):
    type: FxType
    at: str
    dur_ms: int | None = Field(default=None, ge=40, le=8000)
    params: dict[str, Any] = {}


class MemeBody(EditBody):
    at: str
    lib_id: str


class TextsBody(EditBody):
    texts: dict[str, str | None]


class ShotBody(EditBody):
    index: int = Field(ge=0)
    expect: Expect | None = None
    remove: bool = False
    at: str | None = None
    pool_id: str | None = None
    locked: bool | None = None


class MaterialPick(BaseModel):
    via: Literal["pool", "video", "none"]
    """`pool`: um item do acervo do projeto; `video`: um vídeo dos Meus vídeos; `none`: tira a mídia."""
    pool_id: str | None = Field(default=None, max_length=40)
    video: str | None = Field(default=None, max_length=400)
    start_s: float = Field(default=0.0, ge=0, allow_inf_nan=False)


class MaterialBody(EditBody):
    pick: MaterialPick
    place: Literal["replace", "background"] = "replace"
    """No cartão: `replace` troca o cartão pela mídia, `background` põe a mídia atrás dele."""
    shot: int | None = Field(default=None, ge=0)
    """Só este plano da cena (posição em `scene.shots`)."""
    expect: Expect | None = None
    """O plano que a tela mostrava nessa posição."""


def _draft_for(project_id: str, body: EditBody) -> draft_mod.Draft:
    found = _draft(project_id, body.lang)
    if body.version is not None and body.version != found.version:
        raise HTTPException(status_code=409, detail=STALE)
    if found.lang != found.doc.primary_language:
        # cortes (`Scene.span`) e gatilhos são das palavras do idioma principal: a tradução só acompanha
        raise HTTPException(status_code=409, detail="A edição é feita no idioma principal do projeto.")
    return found


def _pool(project_id: str) -> Pool:
    try:
        return load_pool(project_id)
    except ValueError:
        return Pool()


def _cuts(found: draft_mod.Draft, scene_id: str) -> Cuts:
    seg = next((s for s in found.segments if scene_id in s.scene_ids), None)
    if seg is None:
        raise HTTPException(status_code=404, detail="cena não encontrada")
    return editor_view.cuts_of(seg)


def _editing(project_id: str) -> threading.Lock:
    """Uma edição por vez em cada projeto: duas ao mesmo tempo partiriam da mesma versão, e a segunda apagaria a
    primeira."""
    with _LOCK:
        return _EDITING.setdefault(project_id, threading.Lock())


def _apply(project_id: str, body: EditBody, message: Callable[[ProjectDoc], str],
           edit: Callable[[ProjectDoc, draft_mod.Draft], EditResult]) -> dict[str, Any]:
    with _editing(project_id):
        found = _draft_for(project_id, body)
        if body.scene_id not in {s.id for s in found.doc.scenes}:
            raise HTTPException(status_code=404, detail="cena não encontrada")
        try:
            result = edit(found.doc, found)
        except EditLocked as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OpError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Edição inválida: confira os valores.") from exc
        out = {"scene_id": result.scene_id, "fx": result.fx, "dropped": result.dropped}
        if result.doc == found.doc:
            return {**out, "version": None, "view": editor_view.editor_view(found)}
        if service.get_project_row(project_id)["current_version"] != found.version:
            raise HTTPException(status_code=409, detail=STALE)  # outra aba ou um job gravou enquanto esta edição corria
        version = service.commit(project_id, result.doc, message(found.doc))
        return {**out, "version": version, "view": editor_view.editor_view(_draft(project_id, body.lang))}


def _label(body: EditBody) -> Callable[[str], Callable[[ProjectDoc], str]]:
    return lambda what: lambda doc: f"{scene_label(doc, body.scene_id)}: {what}"


@router.post("/projects/{project_id}/editor/cut")
def post_cut(project_id: str, body: CutBody) -> dict[str, Any]:
    """O começo da cena vai para a palavra `word` do trecho."""
    return _apply(project_id, body, _label(body)("corte movido"),
                  lambda doc, d: move_cut(doc, _cuts(d, body.scene_id), body.scene_id, body.word,
                                          int(d.timeline["fps"]), _pool(project_id)))


@router.post("/projects/{project_id}/editor/split")
def post_split(project_id: str, body: CutBody) -> dict[str, Any]:
    """Divide a cena na palavra `word` do trecho."""
    return _apply(project_id, body, _label(body)("dividida"),
                  lambda doc, d: split_at(doc, _cuts(d, body.scene_id), body.scene_id, body.word,
                                          int(d.timeline["fps"]), _pool(project_id)))


@router.post("/projects/{project_id}/editor/remove")
def post_remove(project_id: str, body: RemoveBody) -> dict[str, Any]:
    """Apaga a cena: a vizinha cobre a fala dela."""
    return _apply(project_id, body, _label(body)("apagada (a vizinha cobre a fala)"),
                  lambda doc, d: remove_cut(doc, _cuts(d, body.scene_id), body.scene_id, int(d.timeline["fps"]),
                                            _pool(project_id), keep=body.keep))


def _check_at(found: draft_mod.Draft, scene_id: str, at: str) -> None:
    """Gatilho em palavra tem de achar uma palavra que a cena diz; "@ms" vale sempre."""
    if at.startswith("@"):
        return
    cuts = _cuts(found, scene_id)
    k = cuts.index(scene_id)
    spoken = [w for w in cuts.words if cuts.bounds[k] <= w.start < cuts.bounds[k + 1]]
    if word_at(spoken, at, found.lang) is None:
        raise HTTPException(status_code=422, detail=f"A palavra “{at}” não é dita nesta cena.")


def _expected(items: list[Any], index: int, expect: Expect | None) -> None:
    """409 quando o item da posição não é mais o que a tela mostrava."""
    if expect is None or index >= len(items):
        return  # fora da lista: a própria edição recusa
    item = items[index]
    if (expect.type is not None and getattr(item, "type", None) != expect.type) or item.at != expect.at:
        raise HTTPException(status_code=409, detail=STALE)


def _copy(doc: ProjectDoc, scene_id: str) -> tuple[ProjectDoc, Any]:
    new = doc.model_copy(deep=True)
    scene = new.scene(scene_id)
    if scene.locked:
        raise EditLocked("A cena está travada: destrave para mexer nela.")
    return new, scene


def _finish(doc: ProjectDoc, scene_id: str) -> EditResult:
    return EditResult(ProjectDoc.model_validate(doc.model_dump()), scene_id)


@router.post("/projects/{project_id}/editor/fx-move")
def post_fx_move(project_id: str, body: FxMoveBody) -> dict[str, Any]:
    """Leva um efeito para outra palavra, na mesma cena ou em outra."""

    def edit(doc: ProjectDoc, found: draft_mod.Draft) -> EditResult:
        _expected(doc.scene(body.scene_id).fx, body.index, body.expect)
        _check_at(found, body.to_scene_id, body.at)
        return move_fx(doc, body.scene_id, body.index, body.to_scene_id, body.at)

    return _apply(project_id, body, _label(body)("efeito movido"), edit)


@router.post("/projects/{project_id}/editor/fx")
def post_fx(project_id: str, body: FxPatchBody) -> dict[str, Any]:
    """Muda um efeito: duração, parâmetros, gatilho, trava; ou apaga."""

    def edit(doc: ProjectDoc, found: draft_mod.Draft) -> EditResult:
        _expected(doc.scene(body.scene_id).fx, body.index, body.expect)
        if body.off:
            return remove_fx(doc, body.scene_id, body.index)
        if body.at is not None:
            _check_at(found, body.scene_id, body.at)
        return change_fx(doc, body.scene_id, body.index, at=body.at, dur_ms=body.dur_ms, params=body.params,
                         locked=body.locked)

    what = "efeito apagado" if body.off else "efeito ajustado"
    return _apply(project_id, body, _label(body)(what), edit)


@router.post("/projects/{project_id}/editor/fx-add")
def post_fx_add(project_id: str, body: FxAddBody) -> dict[str, Any]:
    """Põe um efeito novo numa palavra da cena."""

    def edit(doc: ProjectDoc, found: draft_mod.Draft) -> EditResult:
        _check_at(found, body.scene_id, body.at)
        event = FxEvent.model_validate({"type": body.type, "at": body.at, "dur_ms": body.dur_ms,
                                        "params": body.params, "origin": "user"})
        return add_fx(doc, body.scene_id, [event], edit_plan.MAX_SCENE_FX)

    return _apply(project_id, body, _label(body)("efeito novo"), edit)


@router.post("/projects/{project_id}/editor/meme")
def post_meme(project_id: str, body: MemeBody) -> dict[str, Any]:
    """Põe um meme da biblioteca numa palavra, do jeito que o estilo mostra (em corte ou no canto), com o som dele."""

    def edit(doc: ProjectDoc, found: draft_mod.Draft) -> EditResult:
        _check_at(found, body.scene_id, body.at)
        item = meme_library.get(body.lib_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Esse meme não está mais na biblioteca.")
        events = edit_plan.meme_events(item, body.at, found.style, seed=doc.seed)
        if not events:
            raise OpError("O arquivo desse meme não abre.")
        return add_fx(doc, body.scene_id, events, edit_plan.MAX_SCENE_FX)

    return _apply(project_id, body, _label(body)("meme novo"), edit)


@router.post("/projects/{project_id}/editor/texts")
def post_texts(project_id: str, body: TextsBody) -> dict[str, Any]:
    """Muda os textos da tela da cena (faixa, carimbo, número, rótulo, fonte, texto grande). Vazio tira."""
    return _apply(project_id, body, _label(body)("textos da tela"),
                  lambda doc, d: set_texts(doc, body.scene_id, body.texts, d.lang))


@router.post("/projects/{project_id}/editor/shot")
def post_shot(project_id: str, body: ShotBody) -> dict[str, Any]:
    """Muda um plano da cena: troca o material por um item do acervo, move o corte dele, trava ou apaga."""

    def edit(doc: ProjectDoc, found: draft_mod.Draft) -> EditResult:
        _expected(doc.scene(body.scene_id).shots, body.index, body.expect)
        new, scene = _copy(doc, body.scene_id)
        if body.index >= len(scene.shots):
            raise OpError("plano não encontrado")
        shot = scene.shots[body.index]
        if body.remove:
            scene.shots = [s for i, s in enumerate(scene.shots) if i != body.index]
            if shot.at is None and scene.shots and all(s.at is not None for s in scene.shots):
                # era a abertura: o plano seguinte passa a abrir a cena
                scene.shots[0] = scene.shots[0].model_copy(update={"at": None})
        else:
            update: dict[str, Any] = {"origin": "user"}
            if body.at is not None:
                if shot.at is None:
                    raise OpError("O plano de abertura entra com a cena: mova o corte da cena.")
                _check_at(found, body.scene_id, body.at)
                update["at"] = body.at
            if body.pool_id is not None:
                item = _pool(project_id).item(body.pool_id)
                if item is None or not (item.path or item.poster):
                    raise OpError("Esse item do acervo não está mais disponível.")
                update.update(source="pool", pool_id=item.id, media=None, reuse_of=None, clip_in=None, framing=None,
                              motion=None)
            if body.locked is not None:
                update["locked"] = body.locked
            scene.shots[body.index] = shot.model_copy(update=update)
        return _finish(new, body.scene_id)

    return _apply(project_id, body, _label(body)("plano apagado" if body.remove else "plano ajustado"), edit)


def _clip_seconds(found: draft_mod.Draft, body: MaterialBody) -> float:
    """Quanto do vídeo do usuário cortar: o tamanho da cena (ou do plano) e a folga."""
    entry = next((s for s in found.timeline["scenes"] if s["id"] == body.scene_id), None)
    frames = int(entry["durationInFrames"]) if entry else 0
    return min(60.0, frames / int(found.timeline["fps"]) * CLIP_SLACK + CLIP_EXTRA_S)


@router.post("/projects/{project_id}/editor/material")
def post_material(project_id: str, body: MaterialBody) -> dict[str, Any]:
    """Troca o que a cena (ou um plano dela) mostra por um item do acervo ou por um trecho de um vídeo seu. Baixa ou
    corta o que falta e grava numa versão só."""
    found = _draft_for(project_id, body)
    doc, media = found.doc, None
    if body.scene_id not in {s.id for s in doc.scenes}:
        raise HTTPException(status_code=404, detail="cena não encontrada")
    pick = body.pick
    if pick.via != "none":
        seconds = _clip_seconds(found, body) if pick.via == "video" else None
        attach = AttachBody(via=pick.via, pool_id=pick.pool_id, video=pick.video, start_s=pick.start_s, dur_s=seconds)
        media, _warnings = resolve_media(project_id, doc, body.scene_id, attach)
        # Baixar e cortar demora: se o projeto mudou nesse meio tempo, `_apply` responde 409 e nada é gravado.
        body = body.model_copy(update={"version": found.version})
    def edit(doc: ProjectDoc, _found: draft_mod.Draft) -> EditResult:
        if body.shot is not None:
            _expected(doc.scene(body.scene_id).shots, body.shot, body.expect)
        return set_material(doc, body.scene_id, media, background=body.place == "background", shot=body.shot)

    what = "material tirado" if media is None else f"material trocado ({media.title[:60] or media.kind})"
    return _apply(project_id, body, _label(body)(what), edit)


# --- miniaturas -----------------------------------------------------------------------------------------------------

THUMB_HEIGHTS = (48, 64, 96, 128, 180, 240, 360, 480)
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"})
VIDEO_EXTS = frozenset({".mp4", ".webm", ".mov", ".m4v", ".mkv"})
_THUMB_LOCK = threading.Semaphore(6)


def _thumb_file(src: Path, h: int, t: float) -> Path:
    stat = src.stat()
    key = hashlib.sha256(f"{src}|{stat.st_mtime_ns}|{stat.st_size}|{h}|{t:.2f}|1".encode()).hexdigest()[:24]
    return get_settings().tmp_dir / "thumbs" / key[:2] / f"{key}.webp"


@router.get("/thumb")
def get_thumb(path: str, h: int = 96, t: float = 0.0) -> FileResponse:
    """Miniatura (webp, altura `h`) de uma imagem ou do quadro `t` (s) de um vídeo da pasta de dados."""
    root = get_settings().data_dir.resolve()
    src = (root / path).resolve()
    ext = src.suffix.lower()
    if not src.is_relative_to(root) or any(part.startswith(".") for part in src.relative_to(root).parts):
        raise HTTPException(status_code=404, detail="arquivo não encontrado")
    if ext not in IMAGE_EXTS | VIDEO_EXTS or not src.is_file():
        raise HTTPException(status_code=404, detail="arquivo não encontrado")
    h = min(THUMB_HEIGHTS, key=lambda size: abs(size - h))
    t = 0.0 if ext in IMAGE_EXTS else round(max(0.0, min(t, 24 * 3600.0)), 2)
    out = _thumb_file(src, h, t)
    if not out.is_file():
        with _THUMB_LOCK:
            if not out.is_file():
                try:
                    _make_thumb(src, out, h, t)
                except (OSError, ValueError, FFmpegError, Image.DecompressionBombError) as exc:
                    log.info("miniatura de %s: %s", path, exc)
                    raise HTTPException(status_code=404, detail="não deu para ler este arquivo") from exc
    return FileResponse(out, media_type="image/webp", headers={"Cache-Control": "public, max-age=600"})


def _make_thumb(src: Path, out: Path, h: int, t: float) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}-{threading.get_ident()}.webp")
    frame = out.with_name(f".{out.stem}-{threading.get_ident()}.jpg")
    try:
        if src.suffix.lower() in VIDEO_EXTS:
            run_ffmpeg(["-ss", f"{t:.3f}", "-i", str(src), "-frames:v", "1", "-vf", f"scale=-2:{h}", "-q:v", "3", str(frame)],
                       timeout=60)
            if not frame.is_file():
                raise OSError("sem quadro neste ponto do vídeo")
            source = frame
        else:
            source = src
        with Image.open(source) as im:
            image = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
        width = max(1, round(image.width * h / max(1, image.height)))
        if image.height > h:
            image = image.resize((width, h), Image.Resampling.LANCZOS)
        image.save(tmp, "WEBP", quality=78, method=2)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
        frame.unlink(missing_ok=True)
