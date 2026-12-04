"""Curvas de movimento: o "graph editor" em código. Só usa `math`, roda no Python do sistema e no do Blender.

Gráfico de valor x gráfico de velocidade: duas curvas quase iguais no gráfico de valor podem dar sensações bem
diferentes; quem decide a sensação é a velocidade (a derivada). Por isso cada curva aqui tem `velocidade(p)`.

- CubicBezier(x1, y1, x2, y2): a mesma conta das alças do After Effects, do Blender e do CSS. A alça de saída
  (x1, y1) diz com que velocidade o movimento sai da chave; a de chegada (x2, y2), com que velocidade chega.
  y fora de [0, 1] passa do ponto e volta (overshoot).
- hermite(p, v0, v1): fixa direto a velocidade no começo e no fim (1 = velocidade média do trecho). Câmera que
  entra andando e sai andando, para o corte cair com a câmera em movimento.
- mola(t, freq, amort): resposta de uma mola amortecida a um degrau. amort < 1 passa do ponto e assenta.
- chute(t, freq, amort): mola que leva um empurrão e volta ao zero (soco de câmera, pulo, recuo).
- ruido / fbm: ruído de Perlin 1D, liso. Câmera na mão: mais giro que deslocamento, frequência baixa.
- Seguidor: segue um alvo com atraso de mola (movimento secundário: nuvem atrás da cabeça, aceno junto da fala).
- Trilha: chaves (tempo, valor, curva do trecho), como as chaves de um F-curve.
"""
from __future__ import annotations

import math


def clamp(x: float, a: float = 0.0, b: float = 1.0) -> float:
    return a if x < a else b if x > b else x


def lerp(a, b, t: float):
    if isinstance(a, (tuple, list)):
        return tuple(x + (y - x) * t for x, y in zip(a, b, strict=False))
    return a + (b - a) * t


# ------------------------------------------------------------------------------------------------ bezier
class CubicBezier:
    """Curva de tempo com P0 = (0, 0) e P3 = (1, 1); (x1, y1) e (x2, y2) são as alças."""

    __slots__ = ("x1", "y1", "x2", "y2")

    def __init__(self, x1: float, y1: float, x2: float, y2: float):
        self.x1, self.y1, self.x2, self.y2 = x1, y1, x2, y2

    @staticmethod
    def _b(t: float, a: float, b: float) -> float:
        u = 1.0 - t
        return 3 * u * u * t * a + 3 * u * t * t * b + t * t * t

    @staticmethod
    def _db(t: float, a: float, b: float) -> float:
        u = 1.0 - t
        return 3 * u * u * a + 6 * u * t * (b - a) + 3 * t * t * (1 - b)

    def _t_de_x(self, p: float) -> float:
        t = p
        for _ in range(8):  # Newton
            x = self._b(t, self.x1, self.x2) - p
            if abs(x) < 1e-7:
                return t
            d = self._db(t, self.x1, self.x2)
            if abs(d) < 1e-6:
                break
            t -= x / d
        lo, hi, t = 0.0, 1.0, p  # bisseção, se Newton não convergiu
        for _ in range(50):
            x = self._b(t, self.x1, self.x2)
            if abs(x - p) < 1e-7:
                break
            if x < p:
                lo = t
            else:
                hi = t
            t = (lo + hi) / 2
        return t

    def __call__(self, p: float) -> float:
        if p <= 0.0:
            return 0.0
        if p >= 1.0:
            return 1.0
        return self._b(self._t_de_x(p), self.y1, self.y2)

    def velocidade(self, p: float) -> float:
        """dy/dp: 1 = velocidade média do trecho."""
        t = self._t_de_x(clamp(p))
        dx = self._db(t, self.x1, self.x2)
        dy = self._db(t, self.y1, self.y2)
        return dy / dx if abs(dx) > 1e-9 else 0.0

    def alcas_blender(self, t0: float, v0: float, t1: float, v1: float):
        """Alças absolutas (direita da chave 0, esquerda da chave 1) para um F-curve do Blender."""
        dt, dv = t1 - t0, v1 - v0
        return (t0 + self.x1 * dt, v0 + self.y1 * dv), (t0 + self.x2 * dt, v0 + self.y2 * dv)


# Valores de referência (easings.net; "easy_ease" = Easy Ease do After Effects, influência de 33%)
PRESETS: dict[str, CubicBezier] = {
    "linear": CubicBezier(0.0, 0.0, 1.0, 1.0),
    "easy_ease": CubicBezier(0.33, 0.0, 0.67, 1.0),
    "easy_ease_in": CubicBezier(0.0, 0.0, 0.67, 1.0),  # só chega suave
    "easy_ease_out": CubicBezier(0.33, 0.0, 1.0, 1.0),  # só sai suave
    "in_sine": CubicBezier(0.12, 0.0, 0.39, 0.0),
    "out_sine": CubicBezier(0.61, 1.0, 0.88, 1.0),
    "in_out_sine": CubicBezier(0.37, 0.0, 0.63, 1.0),
    "in_cubic": CubicBezier(0.32, 0.0, 0.67, 0.0),
    "out_cubic": CubicBezier(0.33, 1.0, 0.68, 1.0),
    "in_out_cubic": CubicBezier(0.65, 0.0, 0.35, 1.0),
    "out_quart": CubicBezier(0.25, 1.0, 0.5, 1.0),
    "in_out_quart": CubicBezier(0.76, 0.0, 0.24, 1.0),
    "in_expo": CubicBezier(0.7, 0.0, 0.84, 0.0),
    "out_expo": CubicBezier(0.16, 1.0, 0.3, 1.0),
    "in_out_expo": CubicBezier(0.87, 0.0, 0.13, 1.0),
    "in_back": CubicBezier(0.36, 0.0, 0.66, -0.56),
    "out_back": CubicBezier(0.34, 1.56, 0.64, 1.0),
    "in_out_back": CubicBezier(0.68, -0.6, 0.32, 1.6),
}


def hermite(p: float, v0: float = 0.0, v1: float = 0.0) -> float:
    """Cúbica de 0 a 1 com velocidade inicial v0 e final v1 (1 = linear). v0=v1=0 é o ease in-out clássico."""
    p = clamp(p)
    p2, p3 = p * p, p * p * p
    return (p3 - 2 * p2 + p) * v0 + (-2 * p3 + 3 * p2) + (p3 - p2) * v1


def hermite_vel(p: float, v0: float = 0.0, v1: float = 0.0) -> float:
    p = clamp(p)
    p2 = p * p
    return (3 * p2 - 4 * p + 1) * v0 + (-6 * p2 + 6 * p) + (3 * p2 - 2 * p) * v1


# ------------------------------------------------------------------------------------------------ molas
def mola(t: float, freq: float = 2.0, amort: float = 0.5) -> float:
    """Degrau de 0 a 1 por uma mola (freq natural em Hz, amortecimento < 1 passa do ponto)."""
    if t <= 0:
        return 0.0
    w = 2 * math.pi * freq
    z = amort
    if z < 1.0:
        wd = w * math.sqrt(1 - z * z)
        return 1 - math.exp(-z * w * t) * (math.cos(wd * t) + (z * w / wd) * math.sin(wd * t))
    if z == 1.0:
        return 1 - math.exp(-w * t) * (1 + w * t)
    s = math.sqrt(z * z - 1)
    r1, r2 = -w * (z - s), -w * (z + s)
    return 1 + (r2 * math.exp(r1 * t) - r1 * math.exp(r2 * t)) / (r1 - r2)


def chute(t: float, freq: float = 3.0, amort: float = 0.4) -> float:
    """Mola empurrada que volta ao zero: sobe até 1 no pico e assenta oscilando. 0 antes de t=0."""
    if t <= 0:
        return 0.0
    w = 2 * math.pi * freq
    z = min(amort, 0.999)
    wd = w * math.sqrt(1 - z * z)
    tp = math.atan2(wd, z * w) / wd  # tempo do pico
    pico = math.exp(-z * w * tp) * math.sin(wd * tp)
    return math.exp(-z * w * t) * math.sin(wd * t) / pico


class Seguidor:
    """Segue um alvo com uma mola (amort 1 = sem passar do ponto; < 1 balança e assenta)."""

    def __init__(self, x0, freq: float = 3.0, amort: float = 1.0):
        self.x = list(x0) if isinstance(x0, (tuple, list)) else [x0]
        self.v = [0.0] * len(self.x)
        self.w = 2 * math.pi * freq
        self.z = amort
        self.vetor = isinstance(x0, (tuple, list))

    def passo(self, alvo, dt: float, sub: int = 4):
        alvo = list(alvo) if self.vetor else [alvo]
        h = dt / sub
        k, c = self.w * self.w, 2 * self.z * self.w
        for _ in range(sub):  # Euler semi-implícito: estável com passo pequeno
            for i, a in enumerate(alvo):
                acc = -k * (self.x[i] - a) - c * self.v[i]
                self.v[i] += acc * h
                self.x[i] += self.v[i] * h
        return tuple(self.x) if self.vetor else self.x[0]


# ------------------------------------------------------------------------------------------------ ruído
def _hash(i: int, seed: int) -> float:
    """Inteiro -> [-1, 1], determinístico."""
    h = (i * 374761393 + seed * 668265263) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h ^= h >> 16
    return (h / 0xFFFFFFFF) * 2.0 - 1.0


def ruido(x: float, seed: int = 0) -> float:
    """Ruído de gradiente (Perlin) 1D em cerca de [-1, 1]; liso, sem degrau."""
    i = math.floor(x)
    f = x - i
    g0, g1 = _hash(i, seed), _hash(i + 1, seed)
    u = f * f * f * (f * (f * 6 - 15) + 10)  # smootherstep
    return 2.0 * ((g0 * f) * (1 - u) + (g1 * (f - 1)) * u)


def fbm(x: float, seed: int = 0, oitavas: int = 3, ganho: float = 0.5) -> float:
    """Soma de oitavas de ruído (mais detalhe fino, menor amplitude)."""
    s, a, f, n = 0.0, 1.0, 1.0, 0.0
    for o in range(oitavas):
        s += a * ruido(x * f, seed + 17 * o)
        n += a
        a *= ganho
        f *= 2.0
    return s / n


def tremor(t: float, freq: float, seed: int = 0) -> float:
    """Tremor liso de câmera ou de corpo, ~[-1, 1], na frequência dada (Hz)."""
    return fbm(t * freq, seed, 2)


# ------------------------------------------------------------------------------------------------ trilha
def curva(espec, p: float, dur: float = 1.0) -> float:
    """Avalia a curva de um trecho. espec: nome de preset, CubicBezier, ("hermite", v0, v1) ou ("mola", f, amort)."""
    if callable(espec):
        return espec(p)
    if isinstance(espec, str):
        return PRESETS[espec](p)
    kind = espec[0]
    if kind == "hermite":
        return hermite(p, espec[1], espec[2])
    if kind == "mola":
        return mola(p * dur, espec[1], espec[2])
    if kind == "degrau":
        return 1.0 if p >= 1.0 else 0.0
    raise ValueError(espec)


class Trilha:
    """Chaves (t, valor, curva_do_trecho_seguinte). Valor pode ser número ou tupla."""

    def __init__(self, chaves):
        self.k = sorted(chaves, key=lambda c: c[0])

    def __call__(self, t: float):
        k = self.k
        if t <= k[0][0]:
            return k[0][1]
        for a, b in zip(k, k[1:], strict=False):
            if t < b[0]:
                dur = b[0] - a[0]
                e = curva(a[2] if len(a) > 2 else "easy_ease", (t - a[0]) / dur, dur)
                return lerp(a[1], b[1], e)
        return k[-1][1]


if __name__ == "__main__":
    # conferência rápida
    for nome in ("easy_ease", "out_cubic", "out_back", "in_out_expo"):
        c = PRESETS[nome]
        print(nome, [round(c(p / 10), 3) for p in range(11)], "v0", round(c.velocidade(0.0), 2),
              "v1", round(c.velocidade(1.0), 2))
    print("hermite 1.6/0.4", [round(hermite(p / 10, 1.6, 0.4), 3) for p in range(11)])
    print("mola 3Hz .35", [round(mola(t / 20, 3, 0.35), 3) for t in range(0, 21, 2)])
    print("chute 3Hz .4", [round(chute(t / 20, 3, 0.4), 3) for t in range(0, 21, 2)])
    print("ruido", [round(ruido(t / 4), 3) for t in range(12)])
    s = Seguidor(0.0, 2.5, 0.45)
    print("seguidor", [round(s.passo(1.0, 1 / 60), 3) for _ in range(40)][::4])
