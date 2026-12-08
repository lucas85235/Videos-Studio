"""O que o Blender lê da pasta de trabalho, gerado antes do render (Python do app, não do Blender):

- rostos/<boneco>/r_#####.png: o adesivo de rosto de cada quadro (número = quadro do Blender = f + 1). Emoção,
  piscada, boca pela voz e fusão curta entre emoções. Rostos repetidos são links para o mesmo arquivo.
- boca.json: boca aberta/fechada por quadro de cada voz (o Blender usa para o aceno de cabeça).
- texturas/: as texturas citadas em "arquivos.texturas" e os olhos da nuvem do fim.

Tempos em segundos, para valer em qualquer qps. A fusão de emoção (3º item do evento) conta quadros de 60 qps,
como no estudo.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import time
import wave
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PIL import Image

from studio.engine3d import VERSAO_MOTOR, decals
from studio.engine3d.blender.encenacao import Encenacao

PISCADA_S = 0.1  # 6 quadros a 60 qps
BOCA_MIN_S = 0.05  # a boca fica pelo menos isso no mesmo estado
BOCA_MAX_S = 0.15  # vogal longa: fecha um instante, como o adesivo alternando
NEUTRO = {"e": "neutro", "talk": None, "ev": [], "blink": []}


def _quadros(s: float, fps: int) -> int:
    return max(1, int(s * fps + 0.5))


def _rms_da_voz(audio: Path, fps: int) -> np.ndarray:
    with wave.open(str(audio), "rb") as wv:
        sr, nch, larg = wv.getframerate(), wv.getnchannels(), wv.getsampwidth()
        raw = wv.readframes(wv.getnframes())
    if larg != 2:
        raise ValueError(f"{audio.name}: a voz precisa ser WAV de 16 bits")
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    if nch > 1:
        x = x[: len(x) // nch * nch].reshape(-1, nch).mean(1)
    hop = sr // fps
    n = len(x) // hop
    rms = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-9)
    return np.convolve(rms, [0.25, 0.5, 0.25], mode="same")


def boca_por_quadro(enc: Encenacao, audio: Path | None) -> dict[str, np.ndarray]:
    """Por quadro: boca aberta ou fechada de cada voz, pelo volume da própria voz dentro das palavras dela.
    Sem áudio, a boca abre e fecha no ritmo das palavras. "auto" = qualquer voz falando."""
    fps = enc.fps
    nq = int(math.ceil(enc.fim * fps))
    rms = _rms_da_voz(audio, fps) if audio is not None and audio.exists() else np.ones(nq, np.float32)
    min_run, max_run = _quadros(BOCA_MIN_S, fps), _quadros(BOCA_MAX_S, fps)
    out: dict[str, np.ndarray] = {}
    for who in sorted({w.get("who", "narrador") for w in enc.palavras}):
        inside = np.zeros(nq, bool)
        for w in enc.palavras:
            if w.get("who", "narrador") == who:
                inside[int(w["start"] * fps): int(w["end"] * fps) + 1] = True
        vals = rms[:nq][inside[: len(rms)]] if inside.any() else np.array([1.0])
        thr_on, thr_off = 0.55 * np.median(vals), 0.38 * np.median(vals)
        st = np.zeros(nq, bool)
        cur, run = False, 0
        for f in range(nq):
            v = rms[f] if f < len(rms) else 0.0
            want = inside[f] and (v > (thr_off if cur else thr_on))
            run += 1
            if want != cur and run >= min_run:
                cur, run = want, 0
            elif cur and run >= max_run and inside[f]:
                cur, run = False, 0
            elif not cur and run >= max_run and want:
                cur, run = True, 0
            st[f] = cur
        out[who] = st
    auto = np.zeros(nq, bool)
    for st in out.values():
        auto |= st
    out["auto"] = auto
    return out


def estado_rosto(enc: Encenacao, fspec: dict, t: float, f: int, boca: dict[str, np.ndarray]):
    """(expressão, piscando, boca_aberta, mistura) do rosto neste quadro."""
    expr = fspec["e"]
    prev, change_t, blend = None, 0.0, 0
    for ev in fspec.get("ev", []):
        te = enc.at(ev[0])
        if t >= te:
            prev, expr, change_t = expr, ev[1], te
            blend = ev[2] if len(ev) > 2 else 0
    blink = False
    for b in fspec.get("blink", []):
        tb = enc.at(b)
        if tb <= t < tb + PISCADA_S:
            blink = True
    talk = fspec.get("talk")
    is_open = False
    if talk:
        st = boca[talk]
        is_open = bool(st[min(f, len(st) - 1)])
    mix = None
    if prev is not None and blend and t - change_t < blend / 60:
        mix = (prev, 1 - (t - change_t) * 60 / blend)
    return expr, blink, is_open, mix


def gera_rostos(enc: Encenacao, boca: dict[str, np.ndarray], cenas: list[str] | None = None,
                log: Callable[[str], None] = print) -> int:
    """Rostos por quadro, só nos quadros que cada cenário renderiza (+1 de folga nas pontas, para o desfoque de
    movimento). Um boneco em vários cenários tem um arquivo por quadro; um cenário não apaga o rosto dos outros."""
    shots = enc.planos()
    out = enc.trabalho / "rostos"
    total = 0
    for nome_set, cfg in enc.cenas.items():
        if cenas and nome_set not in cenas:
            continue
        meus = [s for s in shots if s["set"] == nome_set]
        proprios: set[int] = set()
        for s in meus:
            proprios.update(range(s["f0"], s["f1"]))
        for nome in cfg["pers"]:
            quadros = set(proprios)
            for s in meus:
                for f in (s["f0"] - 1, s["f1"]):
                    if f < 0 or f in proprios:
                        continue
                    viz = next((v for v in shots if v["f0"] <= f < v["f1"]), None)
                    if viz is None or nome not in enc.cenas[viz["set"]]["pers"]:
                        quadros.add(f)
            d = out / nome
            d.mkdir(parents=True, exist_ok=True)
            for p in d.glob(f"u_{nome_set}_*.png"):
                p.unlink()
            uniq: dict = {}
            last = NEUTRO
            for f in sorted(quadros):
                t = f / enc.fps
                shot = next((s for s in shots if s["f0"] <= f < s["f1"]), shots[-1])
                fs = shot.get("faces", {}).get(nome) if shot["set"] == nome_set else None
                if fs is None:
                    fs = last
                else:
                    last = fs
                expr, blink, is_open, mix = estado_rosto(enc, fs, t, f, boca)
                key = (expr, blink, is_open, None if mix is None else (mix[0], round(mix[1], 2)))
                if key not in uniq:
                    im = decals.face(expr, blink, is_open)
                    if mix is not None:
                        im = Image.blend(im, decals.face(mix[0], blink, is_open), max(0.0, min(1.0, mix[1])))
                    pu = d / f"u_{nome_set}_{len(uniq):03d}.png"
                    im.save(pu)
                    uniq[key] = pu
                dst = d / f"r_{f + 1:05d}.png"
                if dst.exists():
                    dst.unlink()
                try:
                    os.link(uniq[key], dst)
                except OSError:
                    shutil.copyfile(uniq[key], dst)
            total += len(quadros)
            log(f"rostos {nome_set}/{nome}: {len(quadros)} quadros, {len(uniq)} diferentes")
    return total


def prepara_texturas(enc: Encenacao) -> None:
    d = enc.trabalho / "texturas"
    d.mkdir(parents=True, exist_ok=True)
    for nome, rel in enc.dados.get("arquivos", {}).get("texturas", {}).items():
        src, dst = enc.caminho(rel), d / f"{nome}.png"
        if not src.exists():
            raise FileNotFoundError(f"textura {nome!r} não achada: {src}")
        if src.resolve() == dst.resolve():
            continue
        if src.suffix.lower() == ".png":
            shutil.copyfile(src, dst)
        else:
            Image.open(src).convert("RGBA").save(dst)
    decals.face_parts("half", "none", "smirk", ()).save(d / "olhos_nuvem.png")


def _chave(enc: Encenacao, audio: Path | None) -> str:
    h = hashlib.sha1(json.dumps(enc.dados, sort_keys=True).encode())
    h.update(f"{enc.fps}|{VERSAO_MOTOR}".encode())
    if audio is not None and audio.exists():
        st = audio.stat()
        h.update(f"{st.st_size}|{st.st_mtime_ns}".encode())
    return h.hexdigest()


def prepara(enc: Encenacao, cenas: list[str] | None = None, forcar: bool = False,
            log: Callable[[str], None] = print) -> float:
    """Rostos, boca e texturas na pasta de trabalho. Pula os rostos se nada mudou. Devolve o tempo gasto (s)."""
    t0 = time.time()
    enc.trabalho.mkdir(parents=True, exist_ok=True)
    rel = enc.dados["voz"].get("audio")
    audio = enc.caminho(rel) if rel else None
    chave = _chave(enc, audio)
    marca = enc.trabalho / "rostos" / ".chave"
    boca = boca_por_quadro(enc, audio)
    n = enc.n_quadros() + 2
    (enc.trabalho / "boca.json").write_text(
        json.dumps({k: [int(v) for v in st[:n]] for k, st in boca.items()}), encoding="utf-8")
    prepara_texturas(enc)
    if forcar or cenas or not marca.exists() or marca.read_text(encoding="utf-8") != chave:
        marca.unlink(missing_ok=True)
        gera_rostos(enc, boca, cenas, log)
        if not cenas:
            marca.write_text(chave, encoding="utf-8")
    else:
        log("rostos: nada mudou")
    return time.time() - t0
