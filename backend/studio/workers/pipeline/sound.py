"""Som de rascunho: a narração com a voz local, a trilha e os efeitos, sem gerar imagem nenhuma (nada gasta cota).

As imagens de IA gastam cota e por isso esperam o usuário. Até lá a Timeline e a revisão das cenas ficavam mudas: quem
abre o vídeo para conferir não ouvia a fala. O som de rascunho grava só o áudio do documento de agora e guarda a timeline
dele em `timeline-som.json`, sem mexer no estado do projeto. O rascunho da tela (`draft.saved_timeline`) usa o mais novo
entre ele e o último build com imagens.

O vídeo final sai do que o usuário viu e ouviu nas cenas. O que ainda faltaria ao rascunho e não gasta cota vem num
segundo job (`build_extras`), para o som não esperar: a música livre da internet quando a biblioteca não tem faixa nova
do clima, o vídeo de fundo e as camadas do parallax. A faixa que tocou fica guardada (`settings.last_sound`): é a do
vídeo final.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from studio.core.hashing import hash_obj
from studio.core.project import service
from studio.core.timeline import PARALLAX, scene_motion
from studio.media import background_video
from studio.media import depth as depth_mod
from studio.models import utcnow
from studio.workers.pipeline import draft as draft_mod
from studio.workers.pipeline.build import (
    NO_VISUAL_LAYER_KINDS,
    BuildCancelled,
    Builder,
    BuildError,
    ProgressSink,
)

log = logging.getLogger(__name__)

FREE_ONLY = "A voz local não fala este idioma: a narração de rascunho sairia da voz paga. Crie o vídeo para ouvir."


class SoundUnavailable(BuildError):
    """O som não sai de graça (a mensagem diz por quê, em português)."""


def free_voice(b: Builder, lang: str) -> bool:
    """A narração que ainda falta gravar sai da voz local (grátis)? Sem nada a gravar, também."""
    return b.settings.offline or b.local_preview(lang) or not b.narrations_to_record()


def _narrate(b: Builder, lang: str) -> None:
    """Grava (ou acha no cache) a narração de cada trecho e o tempo das palavras dela."""
    errors: dict[str, int] = {}
    segments = list(b.doc.segments)
    done = 0
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="som") as pool:
        futures = {pool.submit(b.narration, seg.id, lang): seg.id for seg in segments}
        for future in as_completed(futures):
            if b.sink.cancelled():
                for f in futures:
                    f.cancel()
                raise BuildCancelled("cancelado pelo usuário")
            try:
                h, out = future.result()
                b.alignment(futures[future], lang, h, out)
            except BuildCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - junta os erros e falha no fim
                text = str(exc) or type(exc).__name__
                errors[text] = errors.get(text, 0) + 1
                continue
            done += 1
            b.sink.progress(0.05 + 0.75 * done / max(1, len(segments)), f"Narração {done} de {len(segments)}")
    if errors:
        raise BuildError("a narração de rascunho falhou:\n- " + "\n- ".join(list(errors)[:5]))


def build_sound(project_id: str, lang: str | None = None, *, sink: ProgressSink | None = None,
                keep_voice: bool = False) -> dict[str, Any]:
    """Grava o som de rascunho do projeto no idioma (padrão: o principal). Só quando a voz que falta é a local.
    `keep_voice`: num vídeo já pronto, o som fica com a voz final já gravada (sem gravar nada de novo)."""
    version = service.get_project_row(project_id)["current_version"]
    doc = service.get_doc(project_id, version)
    draft_mod.check(doc)
    b, lang = _builder(project_id, lang, version, sink, keep_voice)
    missing = [s.id for s in doc.segments if not s.text_for(lang).strip()]
    if missing:
        raise SoundUnavailable(f"faltam textos em {lang} para {len(missing)} trecho(s); traduza antes")
    if not free_voice(b, lang):
        raise SoundUnavailable(FREE_ONLY)
    b.sink.progress(0.02, "Gravando a narração de rascunho")
    _narrate(b, lang)
    if b.sink.cancelled():
        raise BuildCancelled("cancelado pelo usuário")
    b.sink.progress(0.82, "Montando a trilha e os efeitos")
    # O rascunho acha no cache as narrações que acabaram de sair, no ritmo da prévia, e monta a timeline delas.
    draft = draft_mod.build_draft(project_id, lang, version=version)
    b.free_music_checked.update(b.stale_moods())  # a busca de música na internet fica para o complemento
    mix = _mix(b, lang, draft.timeline, version)
    b.sink.progress(1.0, "Som pronto")
    return {"version": version, "lang": lang, "mix": mix, "duration": draft.timeline["duration"],
            "generated": b.stats.generated, "reused": b.stats.reused, "extras": _extras_wanted(b, draft)}


def _builder(project_id: str, lang: str | None, version: int, sink: ProgressSink | None,
             keep_voice: bool = False) -> tuple[Builder, str]:
    """O construtor do rascunho e o idioma dele (o principal, se o pedido não é do projeto ou o vídeo tem várias faixas)."""
    doc = service.get_doc(project_id, version)
    lang = lang if lang in doc.languages else doc.primary_language
    b = Builder(project_id, mode="preview", langs=[lang], version=version, sink=sink, keep_voice=keep_voice)
    return b, doc.primary_language if b.multi_track else lang


def _write(path: Any, data: dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _mix(b: Builder, lang: str, timeline: dict[str, Any], version: int) -> str:
    """A mixagem do rascunho, guardada com a timeline dela e com a faixa que tocou (a do vídeo final)."""
    hashes = {str(n["segment_id"]): hash_obj({"path": n["path"]}) for n in timeline["narration"]}
    mix = b.mix(lang, timeline, hashes)
    _write(b.outputs_dir(lang) / draft_mod.SOUND_FILE,
           {**timeline, "mix": mix, "version": version, "sound_only": True, "music_used": b.music_used})
    if lang == b.doc.primary_language:
        searched = _last(b).get("searched")
        service.update_settings(b.project_id, {"last_sound": {"music": b.music_used, "version": version,
                                                              "built_at": utcnow().isoformat(), "searched": searched}})
    return mix


def _last(b: Builder) -> dict[str, Any]:
    return dict(service.get_project_row(b.project_id)["settings"].get("last_sound") or {})


def _wants_music(b: Builder) -> bool:
    """Há clima sem faixa nova na biblioteca, e o app ainda não procurou música para estas trilhas."""
    return bool(b.stale_moods()) and _last(b).get("searched") != b.music_key


def _wants_parallax(b: Builder, draft: draft_mod.Draft) -> bool:
    """Há cena com parallax sem as camadas prontas, e o modelo de profundidade já está no computador (baixar modelo
    fica para o vídeo final)."""
    flat = [s.id for s in b.doc.ordered_scenes() if draft.images.get(s.id) and s.kind not in NO_VISUAL_LAYER_KINDS
            and scene_motion(b.doc, b.style, s) == PARALLAX]
    if not flat or not depth_mod.availability()[0] or (depth_mod.uses_model() and not depth_mod.model_ready()):
        return False
    shown = b.lut_images(draft.images)
    for scene_id in flat:
        try:
            b.parallax_layers(str(shown[scene_id]), estimate=False)
        except depth_mod.DepthUnavailable:
            return True
        except Exception:  # noqa: BLE001 - imagem ruim: a cena fica no Ken Burns, não há o que preparar
            continue
    return False


def _wants_background(draft: draft_mod.Draft) -> bool:
    return any(background_video.PREPARING in w for w in draft.warnings)


def _extras_wanted(b: Builder, draft: draft_mod.Draft) -> bool:
    try:
        return _wants_music(b) or _wants_background(draft) or _wants_parallax(b, draft)
    except Exception:  # noqa: BLE001 - o som já está gravado: o complemento não pode derrubar o job dele
        log.warning("não deu para saber o que falta no rascunho %s", b.project_id, exc_info=True)
        return False


def build_extras(project_id: str, lang: str | None = None, *, sink: ProgressSink | None = None) -> dict[str, Any]:
    """O complemento do rascunho (ver o topo do módulo). Cada parte falha sozinha: o som e as cenas já estão na tela."""
    version = service.get_project_row(project_id)["current_version"]
    draft_mod.check(service.get_doc(project_id, version))
    b, lang = _builder(project_id, lang, version, sink)
    draft = draft_mod.build_draft(project_id, lang, version=version)
    out: dict[str, Any] = {"version": version, "lang": lang, "music": 0, "background": 0, "parallax": 0}
    if _wants_music(b):
        b.sink.progress(0.05, "Procurando música livre")
        out["music"] = b.fetch_free_music()
        service.update_settings(project_id, {"last_sound": {**_last(b), "searched": b.music_key}})
        if out["music"] and draft.synced and (draft.saved or {}).get("sound_only"):
            b.sink.progress(0.4, "Montando a trilha nova")
            _mix(b, lang, draft.timeline, version)
    if b.sink.cancelled():
        raise BuildCancelled("cancelado pelo usuário")
    if _wants_background(draft):
        b.sink.progress(0.5, "Preparando o vídeo de fundo")
        b.apply_background(draft.timeline)
        out["background"] = len(b.bg_proxies)
    if b.sink.cancelled():
        raise BuildCancelled("cancelado pelo usuário")
    if _wants_parallax(b, draft):
        b.sink.progress(0.75, "Preparando a profundidade das imagens")
        out["parallax"] = len(b.parallax(b.lut_images(draft.images)))
    # A tela guarda o rascunho montado: sem este aviso ela não veria o que acabou de ficar pronto.
    _write(b.outputs_dir(lang) / draft_mod.EXTRAS_FILE, {"version": version, "at": utcnow().isoformat()})
    b.sink.progress(1.0, "Rascunho completo")
    return out
