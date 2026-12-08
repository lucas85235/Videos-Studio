"""Objetos de mão e de cena do protótipo 3D (guarda-chuva, pipoca, secador, ventilador, mala, bengala, papel,
barquinho de papel).

Objetos de mão vão no pivô do ombro: o braço pendurado aponta para -Z local, então "além da mão" é -Z. Assim o
objeto acompanha a pose (braço levantado = guarda-chuva em cima da cabeça, secador apontando para a nuvem).
Cada função devolve o objeto raiz e, quando há peça que gira, o que gira (para o cena3d animar)."""
from __future__ import annotations

import math
import random

from b3d import caixa, cilindro, esfera, malha, material, vazio
from r6 import material_listras


def guarda_chuva(nome: str, ombro, cor_hex: str):
    """Guarda-chuva aberto, cabo na mão; a cúpula fica além da mão (em cima quando o braço sobe)."""
    raiz = vazio(nome, (0, -0.1, 0), parent=ombro)
    tecido = material(f"guarda_chuva_{cor_hex}", cor_hex, rough=0.45, spec=0.4)
    haste = material("haste_guarda_chuva", "#2A2A2C", rough=0.35, metal=0.6)
    cilindro(f"{nome}_haste", 0.05, 3.0, loc=(0, 0, -2.95), mat=haste, parent=raiz, segs=8)
    cilindro(f"{nome}_cupula", 0.06, 0.85, loc=(0, 0, -4.15), mat=tecido, parent=raiz, segs=8, r2=2.15)
    cilindro(f"{nome}_ponta", 0.05, 0.3, loc=(0, 0, -4.7), mat=haste, parent=raiz, segs=8)
    caixa(f"{nome}_cabo", (0.14, 0.14, 0.45), loc=(0, 0, -1.55), mat=haste, chanfro=0.05, parent=raiz)
    return raiz


def pipoca(nome: str, corpo, loc=(0, -1.05, 2.75), k: float = 1.0):
    """Balde listrado de pipoca no colo."""
    raiz = vazio(nome, loc, parent=corpo)
    balde = material_listras("balde_pipoca", "#E23A3A", "#F6F2EA", escala=3.2, eixo="X")
    cilindro(f"{nome}_balde", 0.42 * k, 0.9 * k, loc=(0, 0, 0), mat=balde, parent=raiz, r2=0.55 * k, segs=24,
             chanfro=0.03)
    pip = material("pipoca", "#FFF0C2", rough=0.85, relevo=0.4, relevo_escala=30)
    rnd = random.Random(5)
    for i in range(26):
        a = rnd.uniform(0, 2 * math.pi)
        r = 0.45 * k * math.sqrt(rnd.random())
        esfera(f"{nome}_p{i}", rnd.uniform(0.1, 0.15) * k, loc=(r * math.cos(a), r * math.sin(a),
                                                                (0.45 + rnd.uniform(0.0, 0.25)) * k),
               mat=pip, parent=raiz, segs=(10, 6))
    return raiz


def secador(nome: str, ombro):
    """Secador vermelho: cabo na mão, bico apontando para onde o braço aponta."""
    raiz = vazio(nome, (0, -0.1, 0), parent=ombro)
    corpo_m = material("secador", "#D8402F", rough=0.3, spec=0.5, coat=0.4)
    escuro = material("secador_bico", "#2B2B2E", rough=0.4)
    # cabo na mão (ao longo do braço); o cano fica de través, saindo para fora do corpo (-X do ombro direito):
    # com o braço levantado de lado, o bico aponta para cima, para a nuvem
    caixa(f"{nome}_cabo", (0.3, 0.34, 0.8), loc=(0, 0, -1.85), mat=corpo_m, chanfro=0.1, parent=raiz)
    cilindro(f"{nome}_corpo", 0.34, 1.25, loc=(-0.25, 0, -2.45), mat=corpo_m, parent=raiz, segs=24, chanfro=0.12,
             rot=(0, 90, 0))
    cilindro(f"{nome}_bico", 0.22, 0.4, loc=(-1.05, 0, -2.45), mat=escuro, parent=raiz, segs=20, r2=0.26,
             rot=(0, -90, 0))
    cilindro(f"{nome}_trazeira", 0.3, 0.06, loc=(0.4, 0, -2.45), mat=escuro, parent=raiz, segs=20, rot=(0, 90, 0))
    return raiz


def ventilador(nome: str, ombro):
    """Ventiladorzinho de mão: hélice gira (devolve (raiz, hélice))."""
    raiz = vazio(nome, (0, -0.1, 0), parent=ombro)
    branco = material("ventilador", "#F1F2F4", rough=0.35, spec=0.5)
    azul = material("ventilador_helice", "#7FB8E6", rough=0.3, spec=0.5)
    caixa(f"{nome}_cabo", (0.26, 0.26, 0.75), loc=(0, 0, -1.75), mat=branco, chanfro=0.1, parent=raiz)
    cilindro(f"{nome}_motor", 0.2, 0.35, loc=(0, 0, -2.2), mat=branco, parent=raiz, segs=20, chanfro=0.06)
    # grade: dois anéis finos
    for i, z in enumerate((-2.45, -2.7)):
        vs, fs = [], []
        n = 32
        for a in range(n):
            t = 2 * math.pi * a / n
            vs += [(0.62 * math.cos(t), 0.62 * math.sin(t), 0), (0.56 * math.cos(t), 0.56 * math.sin(t), 0)]
        for a in range(n):
            p, q = 2 * a, 2 * ((a + 1) % n)
            fs.append((p, q, q + 1, p + 1))
        malha(f"{nome}_anel{i}", vs, fs, loc=(0, 0, z), mat=branco, parent=raiz)
    helice = vazio(f"{nome}_helice", (0, 0, -2.55), parent=raiz)
    for j in range(4):
        caixa(f"{nome}_pa{j}", (0.22, 0.04, 0.52), loc=(0.27 * math.cos(j * math.pi / 2), 0.27 * math.sin(j * math.pi / 2), 0),
              mat=azul, chanfro=0.03, parent=helice, rot=(90, 20, j * 90 + 90))
    esfera(f"{nome}_cubo", 0.1, loc=(0, 0, 0), mat=branco, parent=helice)
    return raiz, helice


def bengala(nome: str, ombro, comprimento: float = 2.15):
    raiz = vazio(nome, (0, -0.15, 0), parent=ombro)
    m = material("bengala", "#6B4226", rough=0.45, spec=0.4)
    cilindro(f"{nome}_haste", 0.06, comprimento, loc=(0, 0, -1.6 - comprimento / 2), mat=m, parent=raiz, segs=10)
    caixa(f"{nome}_cabo", (0.1, 0.42, 0.1), loc=(0, 0.16, -1.62), mat=m, chanfro=0.04, parent=raiz)
    return raiz


def papel(nome: str, ombro):
    raiz = vazio(nome, (0, -0.35, -1.75), parent=ombro)
    m = material("papel", "#FBFAF5", rough=0.9)
    caixa(f"{nome}_folha", (0.5, 0.04, 0.38), loc=(0, 0, 0), mat=m, chanfro=0.01, parent=raiz, rot=(20, 0, 8))
    caixa(f"{nome}_dobra", (0.5, 0.04, 0.2), loc=(0, -0.05, 0.12), mat=m, chanfro=0.01, parent=raiz, rot=(-35, 0, 8))
    return raiz


def barquinho(nome: str, corpo, loc=(0, -1.5, 3.15), k: float = 1.0):
    """Barquinho de papel apoiado nas duas mãos (pose segura_papel), de lado para a frente: casco em trapézio,
    quilha entre as mãos, e a vela triangular no meio, como o de dobradura."""
    raiz = vazio(nome, loc, parent=corpo)
    m = material("papel_barco", "#FBFAF5", rough=0.85)
    L1, L0, w, h, a, hv, t = (v * k for v in (0.62, 0.3, 0.26, 0.32, 0.4, 0.5, 0.05))
    casco = [(-L1, -w, h), (L1, -w, h), (L1, w, h), (-L1, w, h), (-L0, 0, 0), (L0, 0, 0)]
    malha(f"{nome}_casco", casco, [(0, 4, 5, 1), (3, 2, 5, 4), (0, 3, 4), (1, 5, 2), (0, 1, 2, 3)], mat=m,
          parent=raiz)
    vela = [(-a, -t, h), (a, -t, h), (0, -t, h + hv), (-a, t, h), (a, t, h), (0, t, h + hv)]
    malha(f"{nome}_vela", vela, [(0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (1, 4, 5, 2), (0, 2, 5, 3)], mat=m,
          parent=raiz)
    return raiz


def mala(nome: str, loc, rot_z: float = 0.0, cor_hex: str = "#2F57A8", alca: float = 1.9):
    """Mala de rodinha em pé, alça puxada até `alca` de altura."""
    raiz = vazio(nome, loc, rot=(0, 0, rot_z))
    m = material(f"mala_{cor_hex}", cor_hex, rough=0.3, spec=0.5, coat=0.4)
    preto = material("mala_preto", "#222225", rough=0.5)
    caixa(f"{nome}_corpo", (1.25, 0.6, 1.75), loc=(0, 0, 1.05), mat=m, chanfro=0.16, parent=raiz)
    for x in (-0.3, 0.0, 0.3):
        caixa(f"{nome}_friso{x}", (0.06, 0.64, 1.6), loc=(x, 0, 1.05), mat=m, chanfro=0.02, parent=raiz)
    for sx in (-1, 1):
        for sy in (-1, 1):
            cilindro(f"{nome}_roda{sx}{sy}", 0.09, 0.08, loc=(0.48 * sx, 0.2 * sy, 0.1), mat=preto, parent=raiz,
                     rot=(0, 90, 0), segs=12)
        cilindro(f"{nome}_tubo{sx}", 0.04, alca - 1.9 + 0.6, loc=(0.32 * sx, 0.18, 1.93 + (alca - 1.9 + 0.6) / 2),
                 mat=preto, parent=raiz, segs=8)
    caixa(f"{nome}_puxador", (0.78, 0.12, 0.1), loc=(0, 0.18, alca + 0.62), mat=preto, chanfro=0.04, parent=raiz)
    return raiz


def mala_aberta(nome: str, loc, rot_z: float = 0.0, cor_hex: str = "#D9443A"):
    """Mala aberta em cima da cama, com roupa dobrada dentro."""
    raiz = vazio(nome, loc, rot=(0, 0, rot_z))
    m = material(f"mala_{cor_hex}", cor_hex, rough=0.3, spec=0.5, coat=0.4)
    forro = material("mala_forro", "#7A2A26", rough=0.8)
    caixa(f"{nome}_fundo", (2.4, 1.7, 0.55), loc=(0, 0, 0.275), mat=m, chanfro=0.12, parent=raiz)
    caixa(f"{nome}_forro", (2.2, 1.5, 0.1), loc=(0, 0, 0.5), mat=forro, chanfro=0.03, parent=raiz)
    tampa = vazio(f"{nome}_dobradica", (0, 0.85, 0.55), parent=raiz, rot=(-105, 0, 0))
    caixa(f"{nome}_tampa", (2.4, 1.7, 0.3), loc=(0, -0.85, 0.15), mat=m, chanfro=0.1, parent=tampa)
    cores = ["#8E6CC8", "#F2D25A", "#5EA8E0", "#F08FB0", "#7CC47C"]
    for i, c in enumerate(cores[:4]):
        caixa(f"{nome}_roupa{i}", (0.95, 0.65, 0.13), loc=(-0.5 + (i % 2) * 1.0, -0.3 + (i // 2) * 0.7, 0.6 + 0.05 * i),
              mat=material(f"roupa_dobrada_{c}", c, rough=0.9, relevo=0.2), chanfro=0.05, parent=raiz)
    return raiz


def tubo_fechado(nome: str, caminho, r: float, mat, parent=None, loc=(0, 0, 0), segs: int = 12):
    """Tubo redondo de raio r ao longo de um caminho fechado no plano XY (boia, borda do bote)."""
    n = len(caminho)
    vs, fs = [], []
    for i, (x, y) in enumerate(caminho):
        xa, ya = caminho[i - 1]
        xb, yb = caminho[(i + 1) % n]
        tx, ty = xb - xa, yb - ya
        ln = math.hypot(tx, ty) or 1.0
        nx, ny = ty / ln, -tx / ln  # normal para fora (caminho anti-horário)
        for j in range(segs):
            a = 2 * math.pi * j / segs
            vs.append((x + nx * r * math.cos(a), y + ny * r * math.cos(a), r * math.sin(a)))
    for i in range(n):
        for j in range(segs):
            a, b = i * segs + j, i * segs + (j + 1) % segs
            c, d = ((i + 1) % n) * segs + (j + 1) % segs, ((i + 1) % n) * segs + j
            fs.append((a, b, c, d))
    return malha(nome, vs, fs, loc=loc, mat=mat, parent=parent, suave=True)


def boia(nome: str, corpo, cor_hex: str):
    """Boia de piscina listrada na cintura (no nível da água)."""
    m = material_listras(f"boia_{cor_hex}", cor_hex, "#FFFFFF", escala=0.9, eixo="X", rough=0.25)
    caminho = [(1.75 * math.cos(2 * math.pi * i / 40), 1.75 * math.sin(2 * math.pi * i / 40)) for i in range(40)]
    return tubo_fechado(nome, caminho, 0.5, m, parent=corpo, loc=(0, 0, 2.9), segs=14)


def bote(nome: str, corpo, cor_hex: str):
    """Bote inflável em volta de quem está sentado (pernas para a frente, -Y)."""
    m = material(f"bote_{cor_hex}", cor_hex, rough=0.3, spec=0.5, coat=0.3)
    fundo = material("bote_fundo", "#3A3D44", rough=0.6)
    # retângulo de cantos redondos: x ±1.95, y de -3.1 a 1.4, canto 1.0
    cx, cy0, cy1, rc = 1.95, -3.1, 1.4, 1.0
    caminho = []
    for (ox, oy, a0) in ((cx - rc, cy1 - rc, 0), (-cx + rc, cy1 - rc, 90), (-cx + rc, cy0 + rc, 180),
                         (cx - rc, cy0 + rc, 270)):
        for k in range(9):
            a = math.radians(a0 + 90 * k / 8)
            caminho.append((ox + rc * math.cos(a), oy + rc * math.sin(a)))
    raiz = vazio(nome, (0, 0, 0), parent=corpo)
    tubo_fechado(f"{nome}_tubo", caminho, 0.46, m, parent=raiz, loc=(0, 0, 1.85), segs=14)
    caixa(f"{nome}_fundo", (2 * cx, cy1 - cy0, 0.14), loc=(0, (cy0 + cy1) / 2, 1.49), mat=fundo, chanfro=0.06,
          parent=raiz)
    corda = material("bote_corda", "#2A2A2E", rough=0.7)
    for sx in (-1, 1):
        for k in range(4):
            y = cy0 + 0.9 + k * 0.85
            cilindro(f"{nome}_alca{sx}{k}", 0.05, 0.5, loc=(sx * (cx + 0.38), y, 2.12), mat=corda, parent=raiz,
                     rot=(90, 0, 0), segs=6)
    return raiz


def bolo(nome: str, loc, k: float = 1.0):
    """Bolo de morango de dois andares, meio torto, num prato de pé."""
    raiz = vazio(nome, loc, rot=(0, 0, 0))
    prato = material("prato_bolo", "#F2F0EC", rough=0.25, spec=0.6)
    massa = material("bolo_creme", "#FBEFE2", rough=0.7, relevo=0.2, relevo_escala=12)
    morango = material("morango", "#E0303A", rough=0.3, spec=0.6, coat=0.4)
    cilindro(f"{nome}_pe", 0.25 * k, 0.5 * k, loc=(0, 0, 0.25 * k), mat=prato, parent=raiz, segs=20, r2=0.15 * k)
    cilindro(f"{nome}_prato", 1.0 * k, 0.08 * k, loc=(0, 0, 0.52 * k), mat=prato, parent=raiz, segs=32, chanfro=0.02)
    cilindro(f"{nome}_andar1", 0.85 * k, 0.6 * k, loc=(0, 0, 0.86 * k), mat=massa, parent=raiz, segs=32, chanfro=0.1)
    cilindro(f"{nome}_andar2", 0.58 * k, 0.5 * k, loc=(0.1 * k, 0, 1.4 * k), mat=massa, parent=raiz, segs=32,
             chanfro=0.1, rot=(0, 9, 0))
    for i in range(7):
        a = 2 * math.pi * i / 7
        esfera(f"{nome}_mor{i}", 0.13 * k, loc=(0.12 * k + 0.42 * k * math.cos(a), 0.42 * k * math.sin(a), 1.7 * k),
               mat=morango, parent=raiz, escala=(1, 1, 1.2), segs=(10, 6))
    return raiz
