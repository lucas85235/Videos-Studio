"""O que a tela Timeline mostra de um projeto: a timeline pronta para o player (o rascunho de `draft.py`) e, por cena, o
que liga cada coisa na tela ao documento: as palavras com o gatilho de cada uma, os planos e os efeitos com a posição no
documento, o material, os textos e até onde cada corte pode andar. Só leitura.

A tela não recalcula nada: o instante de cada gatilho sai da mesma conta que o vídeo usa (`edit_resolve.trigger_frame`).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from studio.config import get_settings
from studio.core import edit_resolve
from studio.core.numbers import merge_number_words
from studio.core.project import service
from studio.core.project.document import ProjectDoc, Scene
from studio.core.project.pool import Pool, PoolItem, load_pool
from studio.core.project.timeline_edit import PICTURE_FX, Cuts, name_words
from studio.core.scene_gaps import gaps
from studio.core.sources import prov_of_media, prov_of_scene
from studio.core.styles.library import StyleNotFound, get_style
from studio.core.styles.schema import grammar_for
from studio.core.timeline import digit_captions, script_words
from studio.media import background_video, own_videos
from studio.media.ffmpeg import decode_mono, read_wav
from studio.providers.base import Word
from studio.workers.pipeline.build import music_key
from studio.workers.pipeline.draft import Draft, DraftSegment

PEAKS_PER_S = 20
"""Pontos da forma de onda por segundo de narração."""


def cuts_of(seg: DraftSegment) -> Cuts:
    return Cuts(seg.id, seg.words, seg.scene_ids, seg.ranges, seg.bounds)


# --- forma de onda --------------------------------------------------------------------------------------------------


@lru_cache(maxsize=4096)
def _peaks(path: str, rev: int, size: int) -> tuple[int, ...]:
    """A forma de onda do áudio, de 0 a 99 (o pico mais alto do arquivo é 99). `rev`/`size`: o arquivo regravado."""
    del rev, size
    src = Path(path)
    try:
        audio, rate = read_wav(src) if src.suffix.lower() == ".wav" else (decode_mono(src, 16000, timeout=60), 16000)
    except Exception:  # noqa: BLE001 - sem a forma de onda a faixa fica lisa
        return ()
    step = max(1, rate // PEAKS_PER_S)
    usable = audio[: len(audio) // step * step]
    if not usable.size:
        return ()
    tops = np.abs(usable.reshape(-1, step)).max(axis=1)
    top = float(tops.max()) or 1.0
    return tuple(int(v) for v in np.round(tops / top * 99))


def peaks(rel: str) -> list[int]:
    if not rel:
        return []
    path = get_settings().data_dir / rel
    try:
        stat = path.stat()
    except OSError:
        return []
    return list(_peaks(str(path), stat.st_mtime_ns, stat.st_size))


# --- cena -----------------------------------------------------------------------------------------------------------


def _pool(project_id: str) -> Pool:
    try:
        return load_pool(project_id)
    except ValueError:
        return Pool()


def _material(doc: ProjectDoc, scene: Scene, pool: Pool, missing: list[str]) -> dict[str, Any]:
    """O que a cena mostra, para o painel de detalhes: mídia real (dela ou da cena que ela reaproveita), imagem de IA,
    imagem fixada ou nada (cartão sobre o fundo do estilo)."""
    media = doc.shown_media(scene)
    visual = scene.visual
    if media is not None:
        item = pool.item(media.pool_id) if media.pool_id else None
        mine = own_videos.source_of(media.candidate_id) or own_videos.source_of(item.source_id if item else "")
        return {"type": "media", "own": visual.media is not None, "kind": media.kind, "prov": prov_of_media(media),
                "title": media.title or (item.desc if item is not None else ""), "credit": media.credit,
                "license": media.license, "page_url": media.page_url, "outlet": media.outlet,
                "published": media.published, "editorial": media.editorial, "video": media.video,
                "asset": media.asset, "start_s": media.start_s, "dur_s": media.dur_s, "hold": media.hold,
                "fit": media.fit or "auto", "focus": media.focus, "pool_id": media.pool_id,
                # o vídeo seu de onde o trecho saiu: dá para escolher outro pedaço dele
                "own_video": {"path": mine[0].path, "start_s": mine[1]} if mine is not None else None,
                "reserve": bool(visual.prompt or visual.reuse_of or visual.asset)}
    root = doc.reuse_root(scene)
    if visual.asset or (root is not None and root.visual.asset):
        return {"type": "fixed", "own": bool(visual.asset), "title": "", "prompt": visual.prompt}
    if root is None or (root.visual.type == "none") or not (root.visual.prompt or root.visual.query):
        return {"type": "none", "own": True, "title": ""}
    return {"type": "ai", "own": root.id == scene.id, "of": root.id if root.id != scene.id else None,
            "prompt": root.visual.prompt or root.visual.query or "", "missing": root.id in missing,
            "reason": root.visual.ai_reason, "title": ""}


def _shot_item(shot_pool: PoolItem | None) -> dict[str, Any]:
    if shot_pool is None:
        return {}
    return {"desc": shot_pool.desc, "prov": shot_pool.tier, "credit": shot_pool.credit}


def _scene_words(seg: DraftSegment, k: int) -> list[int]:
    return [i for i, w in enumerate(seg.words) if seg.bounds[k] <= w.start < seg.bounds[k + 1]]


def _movable(doc: ProjectDoc, seg: DraftSegment, k: int) -> list[int] | None:
    """Entre que palavras (índices no trecho, inclusive) o começo da cena pode andar; None: o corte não se move (a
    primeira do trecho, cena travada ou sem palavra entre as duas)."""
    if k == 0 or doc.scene(seg.scene_ids[k]).locked or doc.scene(seg.scene_ids[k - 1]).locked:
        return None
    low, high = seg.ranges[k - 1][0] + 1, seg.ranges[k][1] - 1
    return [low, high] if low < high else None


def _scene_view(draft: Draft, seg: DraftSegment, k: int, entry: dict[str, Any], order: int, pool: Pool,
                script: list[str] | None) -> dict[str, Any]:
    doc, fps, lang = draft.doc, int(draft.timeline["fps"]), draft.lang
    scene = doc.scene(seg.scene_ids[k])
    f0, length = int(entry["from"]), int(entry["durationInFrames"])
    t0 = f0 / fps
    ids = _scene_words(seg, k)
    spoken = [seg.words[i] for i in ids]

    def frame(seconds: float) -> int:
        return int(np.floor(seconds * fps + 0.5))

    def rel(words: list[Word]) -> list[dict[str, Any]]:
        return [{"text": w.text, "from": frame(w.start) - f0, "to": frame(w.end) - f0} for w in words]

    raw = rel(spoken)
    merged = rel(merge_number_words(spoken, lang)) if digit_captions(doc) else None

    def at_frame(at: str | None) -> int | None:
        return edit_resolve.trigger_frame(at, raw, fps, alt_words=merged, script=script, length=length).frame

    shots = []
    for i, shot in enumerate(scene.shots):
        frm = at_frame(shot.at)
        item = pool.item(shot.pool_id) if shot.source == "pool" and shot.pool_id else None
        media = shot.media
        shots.append({"i": i, "t": round(t0 + max(0, min(frm or 0, length)) / fps, 3), "at": shot.at,
                      "off": frm is not None and frm >= length, "source": shot.source, "pool_id": shot.pool_id,
                      "motion": shot.motion, "speed": shot.speed, "clip_in": shot.clip_in, "hold": shot.hold,
                      "framing": shot.framing.model_dump() if shot.framing is not None else None,
                      "origin": shot.origin, "locked": shot.locked,
                      **({"desc": media.title, "prov": prov_of_media(media), "credit": media.credit}
                         if shot.source == "media" and media is not None else _shot_item(item))})
    fx = []
    for i, event in enumerate(scene.fx):
        if event.off:
            continue
        found = at_frame(event.at)
        frm = max(0, found or 0)
        ms = event.dur_ms if event.dur_ms is not None else edit_resolve.FX_DEFAULT_MS.get(event.type, 800)
        if event.type == "meme" and event.params.get("variant") == "cut":
            need = edit_resolve.frames_of(edit_resolve.CUT_MEME_MIN_MS, fps)
            frm = min(frm, max(0, length - need))
        end = frm
        if event.type == "music_drop":  # o gatilho é o fim da queda
            frm, end = max(0, frm - edit_resolve.frames_of(ms, fps)), frm
        else:
            end = min(length, frm + max(1, edit_resolve.frames_of(ms, fps)))
        fx.append({"i": i, "type": event.type, "at": event.at, "t": round(t0 + frm / fps, 3),
                   "dur": round(max(1, end - frm) / fps, 3), "dur_ms": event.dur_ms, "params": event.params,
                   "origin": event.origin, "locked": event.locked, "lost": found is None,
                   "off_screen": frm >= length, "pinned": event.type in PICTURE_FX})
    card = scene.card.resolved(lang, doc.primary_language) if scene.card is not None else {}
    return {
        "id": scene.id, "n": order, "segment_id": seg.id, "k": k, "t": round(t0, 3), "dur": round(length / fps, 3),
        "kind": scene.kind, "prov": entry.get("prov") or prov_of_scene(scene, doc), "locked": scene.locked,
        "start": _movable(doc, seg, k), "range": list(seg.ranges[k]),
        "words": [{"i": i, "text": w.text, "t": round(w.start, 3), "end": round(w.end, 3),
                   "at": at} for i, w, at in zip(ids, spoken, name_words(spoken, t0), strict=True)],
        "material": _material(doc, scene, pool, draft.missing),
        "src": entry.get("src"), "video": entry.get("video"), "bg": bool(entry.get("bg")),
        "transition": scene.transition_in, "motion": scene.motion, "sfx": scene.sfx,
        "card": card, "overlay": scene.overlay_text.get(lang) or "",
        "shots": shots, "fx": fx,
        "role": scene.mark.role if scene.mark is not None else None,
        "presenter": bool(entry.get("presenter")),
    }


# --- áudio ----------------------------------------------------------------------------------------------------------


def _audio_settings(doc: ProjectDoc) -> Any:
    """O que, no documento, muda o áudio além da narração e dos efeitos: a trilha e a mixagem do estilo."""
    try:
        style = get_style(doc.style_id, doc.style_overrides).audio.model_dump(mode="json")
    except StyleNotFound:
        style = None
    return [c.model_dump(mode="json") for c in doc.music], style


def _audio(draft: Draft) -> dict[str, Any]:
    """O áudio que a tela toca: a mixagem da última prévia, e se ela ainda é a deste documento. `stale`: por que a
    prévia precisa ser refeita para o som ficar certo (a imagem já está certa)."""
    saved = draft.saved
    out: dict[str, Any] = {"mix": (saved or {}).get("mix"), "preview_version": (saved or {}).get("version"),
                           "synced": draft.synced and bool((saved or {}).get("mix")), "voice": draft.voice,
                           "estimated": draft.estimated, "stale": [],
                           # o áudio veio do som de rascunho: a prévia (as imagens) ainda não foi feita para ele
                           "sound_only": bool((saved or {}).get("sound_only"))}
    stale: list[str] = []
    if saved is None:
        stale.append("preview")
    elif not draft.synced:
        stale.append("voice")
    else:
        if (saved.get("sfx") or []) != (draft.timeline.get("sfx") or []):
            stale.append("sfx")
        if (saved.get("music_drops") or []) != (draft.timeline.get("music_drops") or []):
            stale.append("drops")
        version = saved.get("version")
        if version and version != draft.version:
            try:
                before = service.get_doc(draft.doc.id, version)
            except service.ProjectNotFound:
                before = None
            if before is not None and _audio_settings(before) != _audio_settings(draft.doc):
                stale.append("music")
    out["stale"] = stale
    path = out["mix"]
    if path and not (get_settings().data_dir / path).is_file():
        out.update(mix=None, synced=False)
        if "preview" not in stale:
            stale.append("preview")
    return out


def _other_music(draft: Draft, audio: dict[str, Any], last: Any, done: bool) -> bool:
    """O vídeo final escolheria outra trilha, e não a que toca no rascunho: ele saiu com outras faixas, ou de antes de o
    app guardar a escolha (`Builder.heard_music`). O som se refaz, de graça, e a faixa que sair é a do vídeo. Num vídeo
    pronto (`done`) toca a trilha dele, que o próximo mantém."""
    saved = draft.saved or {}
    music = draft.style.audio.music
    if done or not audio["mix"] or music.source == "none" or not any(c.enabled for c in draft.doc.music):
        return False
    if audio["sound_only"]:
        used = saved.get("music_used", {})  # sem a chave: som de antes de a escolha ser guardada
    else:
        used = last.get("music") if isinstance(last, dict) else None
    return used is not None and used.get("key") != music_key(draft.doc, draft.style)


def _pending(draft: Draft) -> dict[str, int]:
    """O que o rascunho ainda não tem: imagens de IA por gerar (gastam cota) e o vídeo de fundo por preparar (grátis)."""
    background = sum(1 for w in draft.warnings if background_video.PREPARING in w)
    return {"images": len(draft.missing), "background": background}


# --- a tela ---------------------------------------------------------------------------------------------------------


def _background(doc: ProjectDoc) -> dict[str, Any] | None:
    from studio.core.project.characters import channel_bible
    from studio.core.project.document import effective_background

    bg = effective_background(doc.background, channel_bible(doc.channel_id))
    return bg.model_dump(mode="json") if bg is not None else None


def editor_view(draft: Draft) -> dict[str, Any]:
    """A tela Timeline inteira deste rascunho."""
    doc, tl = draft.doc, draft.timeline
    entries = {s["id"]: s for s in tl["scenes"]}
    order = {s.id: i for i, s in enumerate(doc.ordered_scenes(), 1)}
    pool = _pool(doc.id)
    row = service.get_project_row(doc.id)
    settings = row["settings"] or {}
    scenes, segments = [], []
    weak = gaps(doc, draft.style)
    for seg in draft.segments:
        segment = doc.segment(seg.id)
        segments.append({"id": seg.id, "role": segment.role, "chapter": segment.chapter, "speaker": segment.speaker,
                         "t": round(seg.start, 3), "dur": round(seg.duration, 3), "begin": round(seg.bounds[0], 3),
                         "end": round(seg.bounds[-1], 3), "text": segment.text_for(draft.lang, doc.primary_language),
                         "locked": segment.locked, "estimated": seg.estimated, "peaks": peaks(seg.path)})
        script = script_words(doc, segment, doc.scenes_of(seg.id), draft.lang)
        for k, scene_id in enumerate(seg.scene_ids):
            if scene_id in entries:
                shown = _scene_view(draft, seg, k, entries[scene_id], order[scene_id], pool,
                                    script[k] if script and k < len(script) else None)
                # por que a cena ainda não mostra o assunto (o "Ajustar tudo" preenche); None: mostra
                scenes.append({**shown, "gap": weak.get(scene_id)})
    done = draft.voice == "final" and bool(settings.get("last_final"))
    last = settings.get("last_final" if done else "last_preview")
    audio = _audio(draft)
    if "music" not in audio["stale"] and _other_music(draft, audio, last, done):
        audio["stale"].append("music")
    used = (draft.saved or {}).get("music_used") if audio["sound_only"] else None
    used = used or (last.get("music") if isinstance(last, dict) else None)
    grammar = grammar_for(draft.style)
    return {
        "project_id": doc.id, "title": doc.title, "channel_id": doc.channel_id, "version": draft.version,
        "lang": draft.lang, "fps": tl["fps"], "width": tl["width"], "height": tl["height"],
        "frames": tl["durationInFrames"], "duration": tl["duration"],
        "timeline": {**tl, "mix": audio["mix"]}, "scenes": scenes, "segments": segments, "audio": audio,
        "pending": _pending(draft),
        "music": {"cues": [c.model_dump(mode="json") for c in doc.music], "used": used},
        "background": _background(doc), "background_own": doc.background.model_dump(mode="json"),
        "warnings": draft.warnings,
        "style": {"id": doc.style_id, "editor": grammar.editor, "intensity": grammar.intensity,
                  "captions": draft.style.edit.captions.style, "max_fx": 120},
        "endscreen": next(({"t": round(s["from"] / tl["fps"], 3), "dur": round(s["durationInFrames"] / tl["fps"], 3)}
                           for s in tl["scenes"] if s.get("kind") == "endscreen"), None),
    }
