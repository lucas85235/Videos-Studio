"""Rascunho da timeline: a timeline do documento de AGORA montada só com o que já está pronto (cache), na hora.

A tela Timeline precisa mostrar cada edição (mover um corte, trocar o material, apagar um efeito) no instante em que ela
acontece. A prévia de verdade é um job: grava o que falta, mixa o áudio e escreve `outputs/`. O rascunho só faz a conta:
pega as narrações, os alinhamentos, as imagens e os clipes que já existem e monta a mesma timeline (o mesmo
`build_timeline`), sem gravar voz, sem gerar imagem, sem mixar e sem escrever em `outputs/`. Nada gasta cota.

A narração de cada trecho vem, nesta ordem:
1. a que está no áudio da última prévia ou do vídeo final (`outputs/.../timeline.json`), enquanto ela ainda é a da fala
   de agora: assim a imagem casa com o áudio que toca, seja a voz local no ritmo do final ou a voz final;
2. a que a próxima prévia usaria, se já está no cache;
3. um tempo estimado pelo texto (`estimated`), até a prévia gravar a fala nova.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Literal

from studio.core import edit_resolve
from studio.core.hashing import hash_obj
from studio.core.project import service
from studio.core.project.document import ProjectDoc
from studio.core.styles.library import StyleNotFound, get_style
from studio.core.styles.schema import StyleSpec
from studio.core.text import estimate_seconds
from studio.core.text import words as text_words
from studio.core.timeline import (
    PARALLAX,
    NarrationClip,
    TimelineError,
    edit_pool,
    normalize_words,
    scene_bounds,
    scene_motion,
    scene_word_ranges,
)
from studio.media import background_video, text_regions
from studio.providers.base import Word
from studio.workers.pipeline import dubbing, video_clips
from studio.workers.pipeline.build import Builder, resolve_reused_images

Voice = Literal["final", "local", "estimada"]
ESTIMATE_WPM = 150
ESTIMATE_MIN_S = 0.6
SAVED_FILE = "timeline.json"
SOUND_FILE = "timeline-som.json"
"""O som de rascunho (`sound.build_sound`): a timeline com a narração local, gravada sem gerar imagem."""
EXTRAS_FILE = "rascunho-extras.json"
"""Marca do complemento do rascunho (`sound.build_extras`): mudou, a tela monta o rascunho de novo."""


class DraftUnavailable(RuntimeError):
    """O rascunho não dá para montar (a mensagem diz o que falta, em português)."""


@dataclass
class DraftSegment:
    """Um trecho da narração no vídeo: as palavras com o instante de cada uma e onde cada cena dele começa."""

    id: str
    start: float
    duration: float
    path: str
    """Áudio da narração (relativo à pasta de dados); vazio no trecho estimado."""
    words: list[Word]
    """Palavras da narração com o tempo no vídeo (s): as mesmas que o corte e os gatilhos usam."""
    scene_ids: list[str]
    ranges: list[tuple[int, int]]
    """Faixa de palavras [início, fim) de cada cena, na ordem de `scene_ids`."""
    bounds: list[float]
    """Onde cada cena começa (s no vídeo), mais o fim da última."""
    estimated: bool = False
    """Tempo estimado pelo texto: a fala ainda não foi gravada."""


@dataclass
class Draft:
    doc: ProjectDoc
    version: int
    style: StyleSpec
    lang: str
    timeline: dict[str, Any]
    segments: list[DraftSegment]
    images: dict[str, str | None]
    synced: bool
    """A narração é a mesma do áudio da última prévia (`saved`): a mixagem dela toca por cima sem sair do tempo."""
    voice: Voice
    """De onde veio a voz: a final, a local (prévia) ou só a estimativa (nada gravado)."""
    saved: dict[str, Any] | None
    missing: list[str] = field(default_factory=list)
    """Cenas cuja imagem de IA ainda não foi gerada (a próxima prévia gera)."""
    warnings: list[str] = field(default_factory=list)

    def segment(self, segment_id: str) -> DraftSegment | None:
        return next((s for s in self.segments if s.id == segment_id), None)

    @property
    def estimated(self) -> list[str]:
        return [s.id for s in self.segments if s.estimated]


@dataclass
class _Take:
    """Uma gravação que serve ao trecho: o hash, a saída do cache e se é a voz final."""

    hash: str
    out: dict[str, Any]
    final: bool
    words: list[Word]
    """As palavras alinhadas (tempo relativo ao áudio da gravação)."""


def saved_timelines(project_id: str, lang: str) -> list[dict[str, Any]]:
    """As timelines gravadas (com o `mix` e a `version`), a mais nova primeiro: a da última prévia ou vídeo final e a do
    som de rascunho (`sound_only`)."""
    from studio.config import get_settings

    folder = get_settings().outputs_dir / project_id / lang
    found: list[tuple[int, dict[str, Any]]] = []
    for name in (SAVED_FILE, SOUND_FILE):
        path = folder / name
        try:
            stamp = path.stat().st_mtime_ns
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("scenes"):
            found.append((stamp, data))
    return [data for _stamp, data in sorted(found, key=lambda pair: -pair[0])]


def saved_timeline(project_id: str, lang: str) -> dict[str, Any] | None:
    """A timeline gravada mais nova; None sem nenhuma."""
    return next(iter(saved_timelines(project_id, lang)), None)


def _takes(b: Builder, seg_id: str, lang: str) -> list[_Take]:
    """As gravações guardadas deste trecho com o texto de agora: a da próxima prévia primeiro, depois a da voz final."""
    local = b.local_preview(lang)
    out: list[_Take] = []
    for use_local in dict.fromkeys((local, False)):
        h = hash_obj(b.narration_inputs(seg_id, lang, local=use_local))
        cached = b.store.lookup("tts", h)
        aligned = b.store.lookup("align", hash_obj(b.align_inputs(seg_id, lang, h, cached))) if cached else None
        if cached is None or aligned is None:
            continue  # sem o alinhamento não há tempo de palavra: o rascunho não roda o whisper
        out.append(_Take(h, cached, not use_local, [Word.from_dict(w) for w in aligned["words"]]))
    return out


def _pinned(b: Builder, seg_id: str, takes: list[_Take], item: dict[str, Any] | None
            ) -> tuple[NarrationClip, _Take] | None:
    """A narração do trecho como está na última prévia, quando ela ainda é a da fala de agora (o mesmo arquivo, ou a
    versão esticada no ritmo do final da mesma gravação)."""
    if not item:
        return None
    path, duration = str(item.get("path") or ""), float(item.get("duration") or 0.0)
    if not path or duration <= 0 or not b.store.abs(path).is_file():
        return None
    parts = PurePosixPath(path).parts
    paced = parts[-2] if len(parts) >= 4 and parts[-4] == "pace" else None
    for take in takes:
        if path == take.out.get("path"):
            return NarrationClip(segment_id=seg_id, path=path, duration=duration, words=list(take.words)), take
        if paced:
            stored = b.store.peek("pace", paced)
            tempo = float((stored or {}).get("tempo") or 0.0)
            if tempo > 0 and hash_obj({"tts": take.hash, "tempo": round(tempo, 4), "v": 1}) == paced:
                words = normalize_words(take.words, float(take.out["duration"]))
                return NarrationClip(segment_id=seg_id, path=path, duration=duration,
                                     words=dubbing.scale_words(words, tempo)), take
    return None


def _estimate(b: Builder, seg_id: str, lang: str) -> NarrationClip:
    """Tempo estimado pelo texto: a velocidade nominal do estilo, com as palavras no tamanho de cada uma."""
    text = b.doc.segment(seg_id).text_for(lang, b.doc.primary_language)
    tokens = text_words(text)
    rates = b.style.script.words_per_minute
    wpm = rates.get(lang) or rates.get(b.doc.primary_language) or ESTIMATE_WPM
    duration = max(ESTIMATE_MIN_S, estimate_seconds(text, wpm, b.style.voice.speed or 1.0))
    sizes = [len(t) + 2 for t in tokens]
    total = sum(sizes) or 1
    out: list[Word] = []
    at = 0.0
    for token, size in zip(tokens, sizes, strict=True):
        step = duration * size / total
        out.append(Word(token, at, at + step * 0.92))
        at += step
    return NarrationClip(segment_id=seg_id, path="", duration=duration, words=out)


def _narration(b: Builder, lang: str, saved: dict[str, Any] | None
               ) -> tuple[dict[str, NarrationClip], dict[str, Any] | None, bool, Voice, set[str]]:
    """A narração de cada trecho, o ritmo da prévia, se tudo casa com o áudio salvo, a voz e os trechos estimados."""
    items = {str(n.get("segment_id")): n for n in (saved or {}).get("narration") or []}
    takes = {seg.id: _takes(b, seg.id, lang) for seg in b.doc.segments}
    clips: dict[str, NarrationClip] = {}
    used: dict[str, _Take] = {}
    for seg in b.doc.segments:
        found = _pinned(b, seg.id, takes[seg.id], items.get(seg.id))
        if found is not None:
            clips[seg.id], used[seg.id] = found
    synced = bool(clips) and len(clips) == len(b.doc.segments) == len(items)
    rest = [seg.id for seg in b.doc.segments if seg.id not in clips]
    pace: dict[str, Any] | None = (saved or {}).get("pace") if synced else None
    # O que não está no áudio salvo: a gravação que a próxima prévia usaria, no ritmo dela.
    ready = {(sid, lang): (t[0].hash, t[0].out) for sid in rest if (t := takes[sid])}
    tempos: dict[str, float] = {}
    if rest and len(ready) == len(b.doc.segments):
        tempos, pace = b.preview_pace(lang, ready, learn=False)
    elif rest and pace is None and isinstance((saved or {}).get("pace"), dict):
        tempo = float(saved["pace"].get("tempo") or 1.0)  # type: ignore[index]
        tempos = {sid: tempo for sid in rest if takes[sid] and not takes[sid][0].final}
    estimated: set[str] = set()
    for sid in rest:
        if not takes[sid]:
            clips[sid] = _estimate(b, sid, lang)
            estimated.add(sid)
            continue
        take = takes[sid][0]
        words, duration, path = list(take.words), float(take.out["duration"]), take.out["path"]
        tempo = tempos.get(sid, 1.0)
        if tempo != 1.0:
            words = dubbing.scale_words(normalize_words(words, duration), tempo)
            path, _h, duration = b.paced(take.hash, take.out, tempo)
        clips[sid] = NarrationClip(segment_id=sid, path=path, duration=duration, words=words)
        used[sid] = take
    voice: Voice = "estimada" if not used else ("final" if all(t.final for t in used.values()) else "local")
    return clips, pace, synced, voice, estimated


def _images(b: Builder) -> tuple[dict[str, str | None], list[str]]:
    """A imagem de cada cena só com o que já existe: mídia real, imagem fixada e imagem de IA no cache. Cena sem imagem
    pronta fica no fundo animado até a próxima prévia. E as cenas cuja imagem a prévia vai gerar: com o vídeo de fundo
    no vídeo todo ela não gera nenhuma (a mesma regra de `Builder.image`)."""
    images: dict[str, str | None] = {}
    missing: list[str] = []
    background = b.background is not None and b.background.mode == "all"
    for scene in b.doc.ordered_scenes():
        if scene.visual.media is not None:
            images[scene.id] = b.media_image(scene)
        elif scene.visual.asset:
            images[scene.id] = scene.visual.asset
        else:
            inputs = b.image_inputs(scene)
            cached = b.cached_image(inputs, scene)[1] if inputs is not None else None
            images[scene.id] = cached.get("path") if cached else None
            if inputs is not None and not images[scene.id] and not background:
                missing.append(scene.id)
    resolve_reused_images(b.doc, images)
    return images, missing


def _layers(b: Builder, images: dict[str, str | None]) -> dict[str, list[str]]:
    """As camadas do parallax que já estão no cache (o rascunho não estima profundidade)."""
    out: dict[str, list[str]] = {}
    for scene in b.doc.ordered_scenes():
        rel = images.get(scene.id)
        if not rel or scene_motion(b.doc, b.style, scene) != PARALLAX:
            continue
        try:
            layers = b.parallax_layers(rel, estimate=False)
        except Exception:  # noqa: BLE001 - sem camadas prontas (ou imagem ruim): a cena fica no Ken Burns
            continue
        if len(layers) > 1:
            out[scene.id] = layers
    return out


def _background(b: Builder, timeline: dict[str, Any], warnings: list[str]) -> None:
    """O vídeo de fundo com os trechos já preparados (o rascunho não espera o ffmpeg de um gameplay longo)."""
    bg = b.background
    if bg is None:
        return
    fmt = b.style.format
    proxies, notes = background_video.prepare(bg, b.doc.id, f"{b.doc.id}:{b.doc.seed}",
                                              float(timeline.get("duration") or 0.0), width=fmt.width,
                                              height=fmt.height, fps=fmt.fps, ready_only=True)
    warnings += notes
    if proxies:
        background_video.assign(timeline["scenes"], proxies, bg.mode, bg.dim, int(timeline["fps"]))


def segments_of(doc: ProjectDoc, timeline: dict[str, Any], clips: dict[str, NarrationClip],
                estimated: set[str] | frozenset[str] = frozenset()) -> list[DraftSegment]:
    """Os trechos da narração com as palavras e os cortes, pela mesma conta de `build_timeline`."""
    fps = int(timeline["fps"])
    placed = timeline["narration"]
    body = [s for s in timeline["scenes"] if s.get("kind") != "endscreen"]
    end = (body[-1]["from"] + body[-1]["durationInFrames"]) / fps if body else float(timeline["duration"])
    out: list[DraftSegment] = []
    for i, item in enumerate(placed):
        clip = clips[item["segment_id"]]
        start = float(item["start"])
        words = [Word(w.text, start + w.start, start + w.end) for w in normalize_words(clip.words, clip.duration)]
        scenes = doc.scenes_of(item["segment_id"])
        ranges = scene_word_ranges(scenes, words)
        ranges += [(len(words), len(words))] * (len(scenes) - len(ranges))
        begin = 0.0 if i == 0 else start
        stop = float(placed[i + 1]["start"]) if i + 1 < len(placed) else end
        out.append(DraftSegment(id=item["segment_id"], start=start, duration=float(item["duration"]), path=clip.path,
                                words=words, scene_ids=[s.id for s in scenes], ranges=ranges,
                                bounds=scene_bounds(ranges, words, begin, stop, fps),
                                estimated=item["segment_id"] in estimated))
    return out


def check(doc: ProjectDoc) -> None:
    """Levanta `DraftUnavailable` quando ainda não há o que montar (sem estilo, roteiro ou cenas)."""
    try:
        get_style(doc.style_id, doc.style_overrides)
    except StyleNotFound as exc:
        raise DraftUnavailable("O estilo deste projeto foi removido: escolha outro na página do projeto.") from exc
    if not doc.segments:
        raise DraftUnavailable("O projeto ainda não tem roteiro.")
    if not doc.scenes or any(not doc.scenes_of(seg.id) for seg in doc.segments):
        raise DraftUnavailable("O projeto ainda não tem cenas: gere as cenas na aba Cenas.")


def build_draft(project_id: str, lang: str | None = None, *, version: int | None = None) -> Draft:
    """O rascunho da timeline do projeto no idioma (padrão: o principal), na versão de agora ou em `version`. Levanta
    `DraftUnavailable` sem roteiro ou sem cenas."""
    version = version or service.get_project_row(project_id)["current_version"]
    doc = service.get_doc(project_id, version)
    check(doc)
    lang = lang or doc.primary_language
    b = Builder(project_id, mode="preview", langs=[lang], version=version)
    if b.multi_track:
        lang = b.doc.primary_language  # várias faixas de idioma no mesmo vídeo: a imagem é a do idioma principal
    # O áudio que toca é o da gravação mais nova que ainda tem a fala de agora: depois de desfazer um texto, a prévia de
    # antes volta a valer, mesmo com um som de rascunho mais novo.
    options = saved_timelines(project_id, lang)
    saved = options[0] if options else None
    found = _narration(b, lang, saved)
    for other in options[1:] if not found[2] else []:
        again = _narration(b, lang, other)
        if again[2]:
            saved, found = other, again
            break
    clips, pace, synced, voice, estimated = found
    images, missing = _images(b)
    news = [m.asset for s in b.doc.ordered_scenes()
            if s.kind == "image" and (m := s.visual.media) is not None and m.kind == "news" and m.asset]
    shown = b.lut_images(images, news)
    layers = _layers(b, shown)
    videos = video_clips.build_clips(b, images)
    videos.update(b.real_clips())
    if edit_resolve.edit_active(b.doc):
        b.edit_pool = edit_pool(b.doc)
        b.shot_files = b.prepare_shot_files(b.edit_pool)
    try:
        timeline = b._timeline(lang, clips, shown, layers, videos)
    except TimelineError as exc:
        raise DraftUnavailable(f"{str(exc)[:1].upper()}{str(exc)[1:]}.") from exc
    if pace:
        timeline["pace"] = pace
    warnings: list[str] = []
    _background(b, timeline, warnings)
    b._lut_news_photos(timeline)
    text_regions.annotate_timeline(timeline, b.store.abs)
    warnings += timeline.pop("warnings", [])
    return Draft(doc=doc, version=version, style=b.style, lang=lang, timeline=timeline,
                 segments=segments_of(b.doc, timeline, clips, estimated), images=images, synced=synced, voice=voice,
                 saved=saved, missing=missing, warnings=list(dict.fromkeys(warnings)))

