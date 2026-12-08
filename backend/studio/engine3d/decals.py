"""Rostos-adesivo (como os decalques do estilo estudado) e a nuvem de chuva, desenhados em código.

Rosto: desenhado num quadro 400x400 que representa a frente da cabeça. `face(expr, blink=False)` devolve RGBA.
"""
from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = 600          # tamanho do adesivo (as medidas abaixo estão numa grade de 400)
SS = 2           # superamostragem para anti-serrilhado
K = S / 400
INK = (24, 18, 20, 255)
WHITE = (255, 255, 255, 255)
MOUTH_IN = (92, 22, 30, 255)
TONGUE = (236, 110, 120, 255)
TEAR = (120, 200, 255, 235)
BLUSH = (255, 120, 140, 70)

# olhos, sobrancelhas, boca, extras
EXPR = {
    "neutro": ("dot", "none", "flat", ()),
    "sorriso": ("dot", "none", "smile", ()),
    "sorrisao": ("dot", "up", "open_smile", ()),
    "fala_a": ("dot", "none", "smile", ()),
    "fala_b": ("dot", "none", "open_smile", ()),
    "susto": ("big", "up", "o", ()),
    "triste": ("dot", "sad", "frown", ()),
    "triste_fala": ("dot", "sad", "open_frown", ()),
    "nervoso": ("dot", "sad", "wavy", ("sweat",)),
    "emburrado": ("half", "angry", "flat", ()),
    "riso": ("happy", "up", "open_smile", ()),
    "ganso": ("happy", "up", "o", ("blush",)),
    "grito": ("dot", "angry", "shout", ()),
    "grito_b": ("dot", "angry", "open_smile", ()),
    "deboche": ("half", "none", "smirk", ()),
    "choro_feliz": ("happy", "sad", "open_smile", ("tears",)),
    "choro": ("dot", "sad", "open_frown", ("tears",)),
    "decidido": ("dot", "angry", "tight", ()),
    "apaixonado": ("happy", "none", "smile", ("blush",)),
    "sem_graca": ("dot", "sad", "smile_small", ("sweat", "blush")),
    "orgulho": ("happy", "none", "smile", ()),
}


def _p(v):
    return int(round(v * SS * K))


def _eyes(d: ImageDraw.ImageDraw, kind: str, blink: bool):
    lx, rx, y = 130, 270, 165
    if blink:
        for x in (lx, rx):
            d.line([_p(x - 30), _p(y + 4), _p(x + 30), _p(y + 4)], fill=INK, width=_p(11))
        return
    if kind == "dot":
        for x in (lx, rx):
            d.ellipse([_p(x - 19), _p(y - 27), _p(x + 19), _p(y + 27)], fill=INK)
            d.ellipse([_p(x - 9), _p(y - 19), _p(x + 3), _p(y - 5)], fill=WHITE)
    elif kind == "big":
        for x in (lx, rx):
            d.ellipse([_p(x - 38), _p(y - 42), _p(x + 38), _p(y + 42)], fill=WHITE, outline=INK, width=_p(8))
            d.ellipse([_p(x - 13), _p(y - 13), _p(x + 13), _p(y + 13)], fill=INK)
    elif kind == "half":
        for x in (lx, rx):
            d.ellipse([_p(x - 22), _p(y - 22), _p(x + 22), _p(y + 26)], fill=INK)
            d.rectangle([_p(x - 30), _p(y - 34), _p(x + 30), _p(y - 2)], fill=(0, 0, 0, 0))
            d.line([_p(x - 30), _p(y - 2), _p(x + 30), _p(y - 2)], fill=INK, width=_p(10))
    elif kind == "happy":  # ^ ^
        for x in (lx, rx):
            d.line([_p(x - 30), _p(y + 14), _p(x), _p(y - 16), _p(x + 30), _p(y + 14)], fill=INK, width=_p(12),
                   joint="curve")


def _brows(d, kind: str):
    lx, rx, y = 130, 270, 105
    if kind == "none":
        return
    for x, s in ((lx, -1), (rx, 1)):
        if kind == "up":
            d.arc([_p(x - 34), _p(y - 22), _p(x + 34), _p(y + 18)], 200, 340, fill=INK, width=_p(10))
        elif kind == "sad":  # ponta de dentro levantada
            d.line([_p(x - 30), _p(y + 6 if s < 0 else y - 12), _p(x + 30), _p(y - 12 if s < 0 else y + 6)],
                   fill=INK, width=_p(11))
        elif kind == "angry":  # ponta de dentro abaixada
            d.line([_p(x - 30), _p(y - 12 if s < 0 else y + 10), _p(x + 30), _p(y + 10 if s < 0 else y - 12)],
                   fill=INK, width=_p(12))


def _mouth(d, kind: str):
    cx, y = 200, 290
    if kind == "flat":
        d.line([_p(cx - 40), _p(y), _p(cx + 40), _p(y)], fill=INK, width=_p(10))
    elif kind == "smile":
        d.arc([_p(cx - 62), _p(y - 50), _p(cx + 62), _p(y + 28)], 20, 160, fill=INK, width=_p(11))
    elif kind == "smile_small":
        d.arc([_p(cx - 36), _p(y - 30), _p(cx + 36), _p(y + 16)], 25, 155, fill=INK, width=_p(10))
    elif kind == "tight":
        d.arc([_p(cx - 46), _p(y - 24), _p(cx + 46), _p(y + 14)], 30, 150, fill=INK, width=_p(10))
    elif kind == "open_smile":
        box = [_p(cx - 70), _p(y - 46), _p(cx + 70), _p(y + 52)]
        d.chord(box, 0, 180, fill=MOUTH_IN, outline=INK, width=_p(9))
        d.chord([_p(cx - 56), _p(y - 4), _p(cx + 56), _p(y + 40)], 200, 340, fill=WHITE)  # dentes de cima
        d.rectangle([_p(cx - 58), _p(y + 2), _p(cx + 58), _p(y + 12)], fill=WHITE)
        d.ellipse([_p(cx - 30), _p(y + 24), _p(cx + 30), _p(y + 48)], fill=TONGUE)
        d.chord(box, 0, 180, outline=INK, width=_p(9))
    elif kind == "o":
        d.ellipse([_p(cx - 26), _p(y - 30), _p(cx + 26), _p(y + 32)], fill=MOUTH_IN, outline=INK, width=_p(9))
    elif kind == "o_small":
        d.ellipse([_p(cx - 17), _p(y - 16), _p(cx + 17), _p(y + 20)], fill=MOUTH_IN, outline=INK, width=_p(8))
    elif kind == "frown":
        d.arc([_p(cx - 52), _p(y - 6), _p(cx + 52), _p(y + 60)], 200, 340, fill=INK, width=_p(11))
    elif kind == "open_frown":
        box = [_p(cx - 52), _p(y - 10), _p(cx + 52), _p(y + 60)]
        d.chord(box, 180, 360, fill=MOUTH_IN, outline=INK, width=_p(9))
    elif kind == "wavy":
        pts = []
        for i in range(41):
            t = i / 40
            pts += [_p(cx - 52 + 104 * t), _p(y + 9 * math.sin(t * math.pi * 3))]
        d.line(pts, fill=INK, width=_p(10), joint="curve")
    elif kind == "shout":
        box = [_p(cx - 58), _p(y - 46), _p(cx + 58), _p(y + 64)]
        d.ellipse(box, fill=MOUTH_IN, outline=INK, width=_p(9))
        d.chord([_p(cx - 44), _p(y - 40), _p(cx + 44), _p(y - 4)], 180, 360, fill=WHITE)
        d.ellipse([_p(cx - 30), _p(y + 26), _p(cx + 30), _p(y + 56)], fill=TONGUE)
        d.ellipse(box, outline=INK, width=_p(9))
    elif kind == "smirk":
        d.arc([_p(cx - 20), _p(y - 40), _p(cx + 76), _p(y + 18)], 10, 120, fill=INK, width=_p(11))
        d.line([_p(cx - 40), _p(y + 4), _p(cx + 10), _p(y + 16)], fill=INK, width=_p(10))


def _extras(d, extras):
    if "sweat" in extras:
        d.ellipse([_p(318), _p(84), _p(346), _p(124)], fill=TEAR)
        d.polygon([_p(318), _p(98), _p(332), _p(64), _p(346), _p(98)], fill=TEAR)
    if "tears" in extras:
        for x in (118, 282):
            d.rounded_rectangle([_p(x - 9), _p(190), _p(x + 9), _p(262)], radius=_p(9), fill=TEAR)
    if "blush" in extras:
        for x in (96, 304):
            d.ellipse([_p(x - 30), _p(214), _p(x + 30), _p(240)], fill=BLUSH)


# boca da fala: a boca de base alterna com esta (troca do adesivo inteiro, como no estudo)
TALK_OPEN = {"smile": "open_smile", "smile_small": "o_small", "flat": "o_small", "frown": "open_frown",
             "wavy": "o_small", "tight": "open_smile", "smirk": "open_smile", "open_smile": "smile",
             "shout": "o", "o": "open_smile", "open_frown": "frown", "o_small": "smile_small"}


def spec(expr: str, talk_open: bool = False) -> tuple:
    eyes, brows, mouth, extras = EXPR[expr]
    if talk_open:
        mouth = TALK_OPEN.get(mouth, "o_small")
    return eyes, brows, mouth, tuple(extras)


def face(expr: str, blink: bool = False, talk_open: bool = False) -> Image.Image:
    return face_parts(*spec(expr, talk_open), blink)


@lru_cache(maxsize=512)
def face_parts(eyes: str, brows: str, mouth: str, extras: tuple, blink: bool = False) -> Image.Image:
    im = Image.new("RGBA", (_p(400), _p(400)), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    _extras(d, tuple(e for e in extras if e == "blush"))
    _eyes(d, eyes, blink)
    _brows(d, brows)
    _mouth(d, mouth)
    _extras(d, tuple(e for e in extras if e != "blush"))
    im = im.resize((S, S), Image.Resampling.LANCZOS)
    return im.filter(ImageFilter.GaussianBlur(0.5 * K))


# ---------------------------------------------------------------------------------------------- nuvem
def cloud(kind: str = "chuva", w: int = 420) -> Image.Image:
    """Nuvem cartoon com volume (topo claro, base escura) e contorno suave. kind: chuva | tempestade | branca."""
    h = int(w * 0.62)
    W, H = w * SS, h * SS
    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    blobs = [(0.22, 0.62, 0.20), (0.40, 0.42, 0.26), (0.62, 0.40, 0.24), (0.80, 0.60, 0.18), (0.52, 0.66, 0.24),
             (0.32, 0.70, 0.18), (0.70, 0.70, 0.18)]
    for bx, by, br in blobs:
        r = br * W
        md.ellipse([bx * W - r, by * H - r * 1.0, bx * W + r, by * H + r * 1.0], fill=255)
    md.rectangle([0.18 * W, 0.66 * H, 0.84 * W, 0.86 * H], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(SS * 2))
    top, bot = {"chuva": ((214, 220, 230), (120, 128, 142)), "tempestade": ((120, 124, 136), (44, 46, 56)),
                "branca": ((255, 255, 255), (206, 214, 228))}[kind]
    yy = np.linspace(0, 1, H)[:, None]
    col = np.zeros((H, W, 3), np.float32)
    for c in range(3):
        col[..., c] = top[c] + (bot[c] - top[c]) * np.clip((yy - 0.15) / 0.75, 0, 1)
    # luz de cima: realce nas bordas de cima de cada bolha
    hl = Image.new("L", (W, H), 0)
    hd = ImageDraw.Draw(hl)
    for bx, by, br in blobs[:4]:
        r = br * W * 0.8
        hd.ellipse([bx * W - r, by * H - r * 1.05, bx * W + r * 0.6, by * H + r * 0.2], fill=60)
    hl = np.asarray(hl.filter(ImageFilter.GaussianBlur(SS * 10)), np.float32)[..., None] / 255
    col = np.clip(col + hl * 60, 0, 255)
    rgba = np.dstack([col, np.asarray(mask, np.float32)]).astype(np.uint8)
    im = Image.fromarray(rgba)
    # contorno escuro fino para casar com o render
    edge = mask.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(SS))
    out = Image.new("RGBA", (W, H), (30, 34, 44, 0))
    out.putalpha(edge.point(lambda v: int(v * 0.55)))
    out.alpha_composite(im)
    return out.resize((w, h), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    import sys
    names = list(EXPR)
    sheet = Image.new("RGBA", (6 * 220, ((len(names) + 1) // 6 + 1) * 240 + 300), (205, 150, 110, 255))
    d = ImageDraw.Draw(sheet)
    for i, n in enumerate(names):
        x, y = (i % 6) * 220, (i // 6) * 240
        sheet.alpha_composite(face(n).resize((200, 200)), (x + 10, y + 10))
        d.text((x + 10, y + 212), n, fill=(0, 0, 0, 255))
    i = len(names)
    x, y = (i % 6) * 220, (i // 6) * 240
    sheet.alpha_composite(face("sorriso", True).resize((200, 200)), (x + 10, y + 10))
    d.text((x + 10, y + 212), "piscada", fill=(0, 0, 0, 255))
    yb = ((len(names) + 1) // 6 + 1) * 240
    for j, k in enumerate(("chuva", "tempestade", "branca")):
        sheet.alpha_composite(cloud(k, 380), (20 + j * 400, yb + 20))
    sheet.convert("RGB").save(sys.argv[1], quality=90)
    print("ok")
