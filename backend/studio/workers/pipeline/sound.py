"""Som de rascunho: a narração com a voz local, a trilha e os efeitos, sem gerar imagem nenhuma (nada gasta cota).

A prévia grava a voz e gera as imagens que faltam, e por isso espera a aprovação das cenas. Até lá a Timeline e a
revisão das cenas ficavam mudas: quem abre o vídeo para conferir não ouvia a fala. O som de rascunho grava só o áudio do
documento de agora e guarda a timeline dele em `timeline-som.json`, ao lado da prévia, sem mexer nela nem no estado do
projeto. O rascunho da tela (`draft.saved_timeline`) usa o mais novo dos dois.
"""

from __future__ import annotations

import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from studio.core.hashing import hash_obj
from studio.core.project import service
from studio.media import audio as audio_mod
from studio.workers.pipeline import draft as draft_mod
from studio.workers.pipeline.build import BuildCancelled, Builder, BuildError, ProgressSink

FREE_ONLY = ("A voz local não fala este idioma: a narração sairia da voz paga. Gere a prévia quando quiser gastar a cota.")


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


def build_sound(project_id: str, lang: str | None = None, *, sink: ProgressSink | None = None) -> dict[str, Any]:
    """Grava o som de rascunho do projeto no idioma (padrão: o principal). Só quando a voz que falta é a local."""
    version = service.get_project_row(project_id)["current_version"]
    doc = service.get_doc(project_id, version)
    draft_mod.check(doc)
    lang = lang if lang in doc.languages else doc.primary_language
    b = Builder(project_id, mode="preview", langs=[lang], version=version, sink=sink)
    if b.multi_track:
        lang = doc.primary_language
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
    timeline = draft.timeline
    hashes = {str(n["segment_id"]): hash_obj({"path": n["path"]}) for n in timeline["narration"]}
    # A trilha de rascunho é a que a biblioteca já tem: procurar música nova na internet fica para a prévia.
    b.free_music_checked.update(audio_mod.mood_key(c.mood or b.style.audio.music.mood) for c in doc.music)
    mix = b.mix(lang, timeline, hashes)
    saved = {**timeline, "mix": mix, "version": version, "sound_only": True, "music_used": b.music_used}
    path = b.outputs_dir(lang) / draft_mod.SOUND_FILE
    tmp = path.with_name(f".{path.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    b.sink.progress(1.0, "Som pronto")
    return {"version": version, "lang": lang, "mix": mix, "duration": timeline["duration"],
            "generated": b.stats.generated, "reused": b.stats.reused}
