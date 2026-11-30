"""Limpeza do lixo que a voz da API deixa no fim do áudio.

O Gemini TTS devolve, depois da última palavra e de 160 a 300 ms de silêncio, um estouro de 140 a 180 ms que não é
fala: ruído quase em escala cheia, com desvio DC forte (média ~0,2; a fala fica em 0) e quadros de zero digital no
meio. Em 26/11/2026 ele estava no fim de TODAS as narrações do Gemini no cache (14 de 333 arquivos; nenhuma da voz
local). Como cada trecho de narração termina num corte de cena, o estouro soava como "som de transição": a estática
alta que os testadores ouviam só no vídeo final (a prévia usa a voz local) e que não saía ao tirar o efeito da
transição — porque não era efeito.

`trailing_junk` acha o estouro pela assinatura (fim alto e curto, silêncio antes, DC forte) e `clean_tail` corta o
arquivo no silêncio, com um respiro e um fade curto. Fala de verdade no fim (uma palavra depois de uma pausa) não tem
DC: fica como está.
"""

from __future__ import annotations

import os
import wave
from pathlib import Path

import numpy as np

FRAME_S = 0.01
LOUD_DB = -45.0
"""Quadro acima disto conta como som (o silêncio do Gemini fica em -65 a -80 dB)."""
MAX_BURST_S = 0.4
"""O estouro mede até 180 ms; acima disto é fala."""
MAX_HOLE_S = 0.04
"""Buraco de silêncio tolerado DENTRO do estouro (ele tem 20 ms de zero digital no meio)."""
MIN_GAP_S = 0.12
"""Silêncio mínimo antes do estouro (o do Gemini tem 160 a 300 ms)."""
MIN_DC = 0.05
"""Desvio DC mínimo do estouro (o do Gemini fica em 0,19 a 0,21; a fala, perto de 0)."""
KEEP_S = 0.12
"""Quanto do silêncio fica depois da última palavra (o respiro natural)."""
FADE_S = 0.015
VERSION = 1
"""Vai no registro da narração (`tail_clean`): a gravação já limpa não é conferida de novo."""


def _frame_db(x: np.ndarray, sr: int) -> np.ndarray:
    frame = max(1, int(FRAME_S * sr))
    n = len(x) // frame
    if n == 0:
        return np.zeros(0)
    rms = np.sqrt(np.mean(x[: n * frame].reshape(n, frame).astype(np.float64) ** 2, axis=1) + 1e-12)
    return 20 * np.log10(rms)


def trailing_junk(x: np.ndarray, sr: int) -> int | None:
    """Índice da amostra onde cortar o lixo do fim (no silêncio antes dele, guardando `KEEP_S`), ou None quando o
    fim é fala ou silêncio."""
    db = _frame_db(x, sr)
    n = len(db)
    frame = max(1, int(FRAME_S * sr))
    if n < 10:
        return None
    loud = db > LOUD_DB
    if not loud[-3:].any():
        return None
    hole_max = max(1, int(round(MAX_HOLE_S / FRAME_S)))
    k, hole = n - 1, 0
    while k > 0:
        if loud[k]:
            hole = 0
        else:
            hole += 1
            if hole > hole_max:
                break
        k -= 1
    start = k + hole  # primeiro quadro do estouro (os `hole` quadros antes dele são silêncio)
    if (n - start) * FRAME_S > MAX_BURST_S:
        return None
    gap_end = start
    g = start - 1
    while g >= 0 and not loud[g]:
        g -= 1
    gap = gap_end - (g + 1)
    if gap * FRAME_S < MIN_GAP_S or g < 0:
        return None  # sem silêncio antes (ou só silêncio antes): não é o estouro
    burst = x[start * frame:]
    if burst.size == 0 or abs(float(np.mean(burst))) < MIN_DC:
        return None
    return min(start * frame, (g + 1) * frame + int(KEEP_S * sr))


def clean_tail(path: Path) -> float:
    """Corta o lixo do fim do WAV (PCM 16 bits) no lugar, com fade curto. Devolve os segundos tirados (0: nada)."""
    with wave.open(str(path), "rb") as wf:
        params = wf.getparams()
        raw = wf.readframes(wf.getnframes())
    if params.sampwidth != 2:
        return 0.0
    ch = params.nchannels
    data = np.frombuffer(raw, dtype="<i2").reshape(-1, ch)
    mono = data.mean(axis=1).astype(np.float32) / 32768.0
    cut = trailing_junk(mono, params.framerate)
    if cut is None:
        return 0.0
    out = data[:cut].astype(np.float32)
    fade = min(len(out), int(FADE_S * params.framerate))
    if fade:
        out[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]
    tmp = path.with_name(f".{path.stem}.{os.getpid()}.clean.wav")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(params.framerate)
        wf.writeframes(np.clip(np.round(out), -32768, 32767).astype("<i2").tobytes())
    os.replace(tmp, path)
    return round((len(data) - cut) / params.framerate, 4)
