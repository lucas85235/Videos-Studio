"""Vozes de API (ElevenLabs, Chirp): gravam na pasta pedida mesmo quando ela ainda não existe.

A 2ª tentativa do controle de qualidade da narração grava em `<pasta>/tentativa2`, que ninguém cria antes. O Gemini
passava porque o `pcm16_to_wav` cria a pasta; a ElevenLabs e o Chirp gravavam o áudio cru direto e o build falhava com
"No such file or directory" (05/12/2026, os 3 vídeos de blocos 3D na voz da ElevenLabs).
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from studio.providers import tts


class _Resp:
    def __init__(self, payload: dict) -> None:
        self.status_code = 200
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


@pytest.fixture
def sem_ffmpeg(monkeypatch):
    def final_wav(raw: Path, out_dir: Path, tempo: float = 1.0) -> Path:
        final = out_dir / "voice.wav"
        final.write_bytes(raw.read_bytes())
        return final

    monkeypatch.setattr(tts, "_final_wav", final_wav)
    monkeypatch.setattr(tts, "wav_duration", lambda _path: 1.0)
    monkeypatch.setattr(tts.credentials, "resolve", lambda *_a, **_k: "chave-de-teste")


def test_elevenlabs_grava_em_pasta_que_nao_existe(tmp_path, monkeypatch, sem_ffmpeg):
    audio = base64.b64encode(b"mp3").decode()
    monkeypatch.setattr(tts.httpx, "post", lambda *_a, **_k: _Resp({"audio_base64": audio, "alignment": {}}))
    out = tmp_path / "tentativa2"
    result = tts.ElevenLabsTTS().synthesize(text="Oi.", lang="pt-BR", voice="2CECaLAGTS5NRGxgbcxr",
                                            style_prompt=None, speed=1.0, out_dir=out)
    assert result.path == out / "voice.wav"
    assert result.path.read_bytes() == b"mp3"


def test_chirp_grava_em_pasta_que_nao_existe(tmp_path, monkeypatch, sem_ffmpeg):
    audio = base64.b64encode(b"wav").decode()
    monkeypatch.setattr(tts.httpx, "post", lambda *_a, **_k: _Resp({"audioContent": audio}))
    out = tmp_path / "tentativa2"
    result = tts.GoogleChirp3HD().synthesize(text="Oi.", lang="pt-BR", voice="Charon", style_prompt=None,
                                             speed=1.0, out_dir=out)
    assert result.path.read_bytes() == b"wav"


def test_elevenlabs_nao_e_refeita_no_controle_de_qualidade():
    # Seed fixa: a mesma fala sai igual, então refazer só gastaria crédito (o build só refaz voz não determinística).
    assert tts.ElevenLabsTTS.info.deterministic
