"""Lixo no fim da voz da API (Gemini TTS, 26/11/2026): o estouro com DC depois da última palavra sai; fala de verdade
no fim fica."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from studio.media import voice_clean

SR = 48000


def _speech(seconds: float, seed: int = 1) -> np.ndarray:
    """Fala sintética: tom grave modulado com ruído leve (média zero, como a voz)."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    env = 0.5 + 0.5 * np.sin(2 * np.pi * 3 * t) ** 2
    return (0.3 * env * np.sin(2 * np.pi * 180 * t) + 0.02 * rng.standard_normal(t.size)).astype(np.float32)


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * SR), dtype=np.float32)


def _gemini_burst(seed: int = 2) -> np.ndarray:
    """O estouro do Gemini: 50 ms de ruído, 20 ms de zero digital, 100 ms de ruído, com DC ~0,2."""
    rng = np.random.default_rng(seed)
    a = 0.2 + 0.3 * rng.standard_normal(int(0.05 * SR))
    b = 0.2 + 0.3 * rng.standard_normal(int(0.10 * SR))
    return np.clip(np.concatenate([a, _silence(0.02), b]), -1, 1).astype(np.float32)


def _write(path: Path, x: np.ndarray) -> Path:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def _read(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        return np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float32) / 32768


def test_gemini_burst_after_the_last_word_is_cut(tmp_path):
    speech = _speech(1.5)
    x = np.concatenate([speech, _silence(0.25), _gemini_burst()])
    cut = voice_clean.trailing_junk(x, SR)
    assert cut is not None
    assert abs(cut / SR - (1.5 + voice_clean.KEEP_S)) < 0.02  # fica o respiro, sai o estouro
    path = _write(tmp_path / "voice.wav", x)
    removed = voice_clean.clean_tail(path)
    assert 0.25 < removed < 0.35
    y = _read(path)
    assert abs(len(y) / SR - (1.5 + voice_clean.KEEP_S)) < 0.02
    assert np.abs(y[-int(0.1 * SR):]).max() < 0.01  # termina em silêncio, sem o estouro nem estalo
    assert voice_clean.clean_tail(path) == 0.0  # já limpo: nada muda


def test_real_speech_at_the_end_stays(tmp_path):
    # Palavra curta depois de uma pausa ("... Fim."): é fala (sem DC), não sai.
    x = np.concatenate([_speech(1.5), _silence(0.3), _speech(0.25, seed=3)])
    assert voice_clean.trailing_junk(x, SR) is None
    # Fim normal (fala e silêncio) e arquivo curto também ficam.
    assert voice_clean.trailing_junk(np.concatenate([_speech(1.5), _silence(0.3)]), SR) is None
    assert voice_clean.trailing_junk(_speech(1.5), SR) is None
    assert voice_clean.trailing_junk(_gemini_burst(), SR) is None  # sem fala antes: não é o estouro
    path = _write(tmp_path / "voice.wav", x)
    assert voice_clean.clean_tail(path) == 0.0 and len(_read(path)) == len(x)


def test_cached_gemini_narration_is_cleaned_once_without_recording_again(isolated_settings):
    from studio.core.graph.store import ArtifactStore
    from studio.core.project import service
    from studio.workers.pipeline.build import Builder

    doc = service.create_project(title="Voz", style_id="misterios-short")
    store = ArtifactStore()
    rel = "cache/tts/ab/abcdef/voice.wav"
    path = isolated_settings.data_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    x = np.concatenate([_speech(1.5), _silence(0.25), _gemini_burst()])
    _write(path, x)
    cached = {"path": rel, "duration": round(len(x) / SR, 4), "provider": "gemini_tts", "files": [rel]}
    store.save("tts", "abcdef", cached, "gemini_tts", 0.0)
    builder = Builder(doc.id, mode="final")
    out = builder._clean_cached_tail("abcdef", store.lookup("tts", "abcdef"))
    assert out["tail_clean"] == voice_clean.VERSION and out["duration"] < cached["duration"] - 0.25
    assert store.lookup("tts", "abcdef")["duration"] == out["duration"]
    assert builder._clean_cached_tail("abcdef", out) is out  # uma vez só
