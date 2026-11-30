"""Ritmo da voz da prévia calibrado pelo da voz final (26/11/2026): a prévia dura o que o vídeo final vai durar."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from studio.core.hashing import hash_obj
from studio.workers.pipeline import voice_pace

KOKORO = "kokoro|pf_dora|pt-BR|1.0"
GEMINI = "gemini_tts|Charon|pt-BR|1.0"


def test_plan_uses_the_final_recording_of_each_segment():
    tempos, source = voice_pace.plan({"a": 5.0, "b": 8.0}, {"a": 6.0, "b": 9.6}, None)
    assert tempos == {"a": pytest.approx(5 / 6, abs=1e-3), "b": pytest.approx(8 / 9.6, abs=1e-3)}
    assert source == "final"


def test_plan_fills_the_new_segment_with_the_project_ratio_then_the_learned_one():
    tempos, source = voice_pace.plan({"a": 5.0, "b": 4.0}, {"a": 6.0, "b": None}, (1.5, "voz"))
    assert tempos["b"] == pytest.approx(5 / 6, abs=1e-3) and source == "projeto"  # a razão do próprio projeto vence
    tempos, source = voice_pace.plan({"a": 5.0}, {"a": None}, (1.2, "voz"))
    assert tempos == {"a": pytest.approx(1 / 1.2, abs=1e-3)} and source == "voz"
    assert voice_pace.plan({"a": 5.0}, {"a": None}, None) == ({}, None)  # sem medida: a prévia fica como está
    assert voice_pace.plan({"a": 5.0}, {"a": 5.05}, None) == ({}, None)  # 1%: não estica
    assert voice_pace.plan({"a": 5.0}, {"a": 50.0}, None)[0] == {"a": voice_pace.MIN_TEMPO}  # nunca arrasta demais


def test_learned_ratio_by_voice_pair_and_by_provider(isolated_settings):
    assert voice_pace.learned_ratio(KOKORO, GEMINI) is None
    voice_pace.learn(KOKORO, GEMINI, 50.0, 60.0)
    assert voice_pace.learned_ratio(KOKORO, GEMINI) == (pytest.approx(1.2), "voz")
    voice_pace.learn(KOKORO, GEMINI, 50.0, 55.0)  # média móvel
    assert voice_pace.learned_ratio(KOKORO, GEMINI)[0] == pytest.approx(1.15)
    other = "gemini_tts|Sadaltager|pt-BR|1.0"
    ratio, source = voice_pace.learned_ratio(KOKORO, other)  # voz final sem medida: a média do provedor
    assert source == "provedor" and ratio == pytest.approx(1.15)
    voice_pace.learn(KOKORO, GEMINI, 50.0, 500.0)  # medida absurda não entra
    assert voice_pace.learned_ratio(KOKORO, GEMINI)[0] == pytest.approx(1.15)


def test_the_same_measure_counts_only_once(isolated_settings):
    """30/11: cada prévia de um projeto já gravado repetia a mesma medida; o peso do par crescia, a média do provedor
    andava e a prévia de outro projeto mudava de duração a cada build (363,3 → 362,5 → 361,7 s)."""
    voice_pace.learn(KOKORO, GEMINI, 50.0, 60.0)
    other = "kokoro|pm_alex|pt-BR|1.0"
    voice_pace.learn(other, GEMINI, 40.0, 42.0)
    third = "gemini_tts|Sadaltager|pt-BR|1.0"
    before = voice_pace.learned_ratio(KOKORO, third)
    for _ in range(5):
        voice_pace.learn(KOKORO, GEMINI, 50.0, 60.0)
    assert voice_pace.learned_ratio(KOKORO, third) == before
    assert voice_pace.load()["pairs"][f"{KOKORO} > {GEMINI}"]["n"] == 1
    voice_pace.learn(KOKORO, GEMINI, 50.0, 61.0)  # trecho regravado: medida nova
    assert voice_pace.load()["pairs"][f"{KOKORO} > {GEMINI}"]["n"] == 2


def _wav(path: Path, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(seconds * 48000)) / 48000
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes((0.2 * np.sin(2 * np.pi * 200 * t) * 32767).astype("<i2").tobytes())


def test_preview_segment_is_stretched_to_the_final_duration(isolated_settings, monkeypatch):
    from studio.core.graph.store import ArtifactStore
    from studio.core.project import service
    from studio.core.project.document import Scene, Segment, Visual
    from studio.workers.pipeline.build import Builder

    doc = service.create_project(title="Ritmo", style_id="misterios-short")
    segs = [Segment(id="seg_1", text={"pt-BR": "Primeiro trecho da narração."}),
            Segment(id="seg_2", text={"pt-BR": "Segundo trecho, ainda sem gravação final."})]
    scenes = [Scene(id=f"scn_{i}", segment_id=s.id, part=0, parts=1, visual=Visual(prompt="x", seed=i))
              for i, s in enumerate(segs)]
    service.commit(doc.id, doc.model_copy(update={"segments": segs, "scenes": scenes}), "roteiro")
    monkeypatch.setattr(Builder, "local_preview", lambda self, lang: True)
    builder = Builder(doc.id, mode="preview")
    store = ArtifactStore()
    data = isolated_settings.data_dir
    tts_out = {}
    for sid, seconds in (("seg_1", 4.0), ("seg_2", 3.0)):
        rel = f"cache/tts/{sid}/voice.wav"
        _wav(data / rel, seconds)
        tts_out[(sid, "pt-BR")] = (f"h{sid}", {"path": rel, "duration": seconds, "provider": "kokoro_local"})
    final_inputs = builder.narration_inputs("seg_1", "pt-BR", local=False)
    _wav(data / "cache/tts/final1/voice.wav", 5.0)
    store.save("tts", hash_obj(final_inputs), {"path": "cache/tts/final1/voice.wav", "duration": 5.0,
                                               "provider": "gemini_tts", "commercial": True, "tail_clean": 1,
                                               "files": ["cache/tts/final1/voice.wav"]}, "gemini_tts")
    tempos, pace = builder.preview_pace("pt-BR", tts_out)
    assert tempos["seg_1"] == pytest.approx(0.8, abs=1e-3)  # 4 s na prévia, 5 s no final
    assert tempos["seg_2"] == pytest.approx(0.8, abs=1e-3)  # sem gravação final: a razão do projeto
    assert pace == {"tempo": pytest.approx(0.8, abs=1e-3), "source": "projeto"}
    path, h, duration = builder.paced("hseg_1", tts_out[("seg_1", "pt-BR")][1], tempos["seg_1"])
    assert duration == pytest.approx(5.0, abs=0.05) and (data / path).is_file()
    assert builder.paced("hseg_1", tts_out[("seg_1", "pt-BR")][1], tempos["seg_1"]) == (path, h, duration)  # cache
    assert voice_pace.load()["pairs"]  # o par de vozes aprendeu a razão

    final = Builder(doc.id, mode="final")
    assert final.preview_pace("pt-BR", tts_out) == ({}, None)  # o vídeo final nunca é esticado


def test_final_voice_without_quota_today_still_sets_the_preview_pace(isolated_settings, monkeypatch):
    """A cota do dia da voz final acabou: a prévia continua no ritmo dela (a voz do final não muda por isso)."""
    from studio.core.project import service
    from studio.providers import registry
    from studio.workers.pipeline.build import Builder

    doc = service.create_project(title="Ritmo", style_id="misterios-short")
    builder = Builder(doc.id, mode="preview")
    first = "gemini_tts"
    chain = [first]
    monkeypatch.setattr(Builder, "final_chain", staticmethod(lambda c: list(c)))

    class Ok:
        def availability(self):
            return True, "ok"

    real_get = registry.get
    monkeypatch.setattr(registry, "get", lambda pid: Ok() if pid == first else real_get(pid))
    monkeypatch.setattr(registry, "quota_exhausted_today", lambda pid: True)
    assert builder._final_provider(chain) == first
