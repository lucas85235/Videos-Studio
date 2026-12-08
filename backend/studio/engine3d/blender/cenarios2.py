"""Cenários das cenas 4 a 23 da versão 3D: praça alagada, padaria, rua (também reencontro, corrida e chamada),
escritório, cinema, dentista, quarto (do narrador e da Bia), sala da avó, mudança, estúdio de TV e rodoviária.

Mesmo jeito do cenarios.py: peças simples no espírito do Roblox, luz e céu de cada cena. Cada função recebe
(texturas, **opções do cenário) e devolve o que o cena3d.py usa depois:
  chao       altura do chão (anéis de respingo)
  bandeiras  bandeirinhas que tremulam
  clima      paletas do céu para anima_ceu (tempestade -> sol)
  arco       material do arco-íris (nó "Forca" = transparência, animado por "aparece")
  anima      função(cfg, fa, fb) chamada com cfg_set["anima"] (relógio, ônibus saindo, velas)
"""
from __future__ import annotations

import math
import random

import bpy
import curvas as C
import encenacao as PL
from b3d import assar, assar_vec, caixa, cilindro, cor, esfera, malha, material, vazio
from cenarios import (
    _coords,
    arbusto,
    arvore,
    bandeirinhas,
    cerca,
    ceu,
    letreiro,
    luz,
    mat_ruido,
    mat_tabua,
    mat_tijolo,
    nuvem_ceu,
    sol,
    vaso,
)
from r6 import material_listras

FPS = PL.FPS


# ------------------------------------------------------------------------------------------------ materiais
def mat_xadrez(nome, c1, c2, escala=1.0, rough=0.85, plano="XY"):
    m = material(nome, c1, rough=rough, spec=0.25)
    nt = m.node_tree
    ck = nt.nodes.new("ShaderNodeTexChecker")
    ck.inputs["Color1"].default_value = cor(c1)
    ck.inputs["Color2"].default_value = cor(c2)
    ck.inputs["Scale"].default_value = escala
    nt.links.new(_coords(nt, plano), ck.inputs["Vector"])
    nt.links.new(ck.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    return m


def mat_florido(nome, base, flor, folha, escala=2.4):
    """Papel de parede de florzinhas: bolinhas de flor e de folha por Voronoi (sem textura de imagem)."""
    m = material(nome, base, rough=0.85, spec=0.2)
    nt = m.node_tree
    N, L = nt.nodes, nt.links
    co = _coords(nt, "XZ")
    mascaras = []
    for esc, lim, peso in ((escala, 0.26, 1.0), (escala * 1.7, 0.16, 0.5)):
        v = N.new("ShaderNodeTexVoronoi")
        v.inputs["Scale"].default_value = esc
        L.new(co, v.inputs["Vector"])
        lt = N.new("ShaderNodeMath")
        lt.operation = "LESS_THAN"
        lt.inputs[1].default_value = lim
        L.new(v.outputs["Distance"], lt.inputs[0])
        mu = N.new("ShaderNodeMath")
        mu.operation = "MULTIPLY"
        mu.inputs[1].default_value = peso
        L.new(lt.outputs[0], mu.inputs[0])
        mascaras.append(mu)
    mx = N.new("ShaderNodeMath")
    mx.operation = "MAXIMUM"
    L.new(mascaras[0].outputs[0], mx.inputs[0])
    L.new(mascaras[1].outputs[0], mx.inputs[1])
    cr = N.new("ShaderNodeValToRGB")
    cr.color_ramp.interpolation = "CONSTANT"
    e = cr.color_ramp.elements
    e[0].position, e[0].color = 0.0, cor(base)
    e[1].position, e[1].color = 0.9, cor(flor)
    e.new(0.4).color = cor(folha)
    L.new(mx.outputs[0], cr.inputs[0])
    L.new(cr.outputs[0], N["Principled BSDF"].inputs["Base Color"])
    return m


def mat_tela(nome, hexcor, k=1.2):
    """Superfície que brilha (tela, luz de fora da janela)."""
    return material(nome, hexcor, rough=0.4, emit=hexcor, emit_k=k)


def sem_sombra(ob):
    ob.visible_shadow = False
    return ob


# ------------------------------------------------------------------------------------------------ peças
def poste_luz(nome, loc, h=7.0, acesa=False, energia=260.0):
    metal = material("poste_escuro", "#2E3238", rough=0.4, metal=0.6)
    vidro = material("lampiao_aceso" if acesa else "lampiao", "#FFF4D6", emit="#FFD98A",
                     emit_k=7.0 if acesa else 0.5, rough=0.3)
    x, y, z = loc
    cilindro(f"{nome}_base", 0.3, 0.7, loc=(x, y, z + 0.35), mat=metal, segs=16, chanfro=0.05)
    cilindro(f"{nome}_haste", 0.12, h, loc=(x, y, z + h / 2), mat=metal, segs=12)
    caixa(f"{nome}_lamp", (0.62, 0.62, 0.85), loc=(x, y, z + h + 0.42), mat=vidro, chanfro=0.1)
    cilindro(f"{nome}_chapeu", 0.6, 0.32, loc=(x, y, z + h + 1.0), mat=metal, r2=0.12, segs=16)
    if acesa:
        return luz(f"{nome}_luz", "POINT", (x, y, z + h + 0.2), energia, "#FFD38A", raio=0.3)
    return None


def janela(nome, loc, larg=2.4, alt=2.4, rot=(0, 0, 0), brilho=0.25, cor_vidro="#BFDDF5", parent=None):
    br = material("moldura_branca", "#F4F1EA", rough=0.55)
    vd = material(f"vidro_{cor_vidro}_{brilho}", cor_vidro, rough=0.08, spec=0.7, emit=cor_vidro, emit_k=brilho)
    r = vazio(nome, loc, parent=parent, rot=rot)
    caixa(f"{nome}_mold", (larg + 0.4, 0.3, alt + 0.4), mat=br, chanfro=0.05, parent=r)
    caixa(f"{nome}_vidro", (larg, 0.34, alt), loc=(0, -0.02, 0), mat=vd, chanfro=0.02, parent=r)
    caixa(f"{nome}_cruzv", (0.12, 0.38, alt), loc=(0, -0.04, 0), mat=br, chanfro=0.01, parent=r)
    caixa(f"{nome}_cruzh", (larg, 0.38, 0.12), loc=(0, -0.04, 0), mat=br, chanfro=0.01, parent=r)
    return r


def casa_simples(nome, loc, rot_z, parede, telhado, w=10.0, d=7.0, h=6.5, porta="#8B4A2B", luz_janela=0.25):
    """Casinha de tábua com telhado de duas águas (cumeeira em X), porta e janelas na frente (-Y local)."""
    raiz = vazio(nome, loc, rot=(0, 0, rot_z))
    mp = mat_tabua(f"tabua_{parede}", parede, escala=1.4)
    mt = material(f"telhado_{telhado}", telhado, rough=0.7, relevo=0.2)
    br = material("branco_casa2", "#F4F1EA", rough=0.55)
    caixa(f"{nome}_parede", (w, d, h), loc=(0, 0, h / 2), mat=mp, chanfro=0.06, parent=raiz)
    ang = math.radians(30)
    hr = d / 2 * math.tan(ang)
    for sx in (-1, 1):
        x = sx * w / 2 * 0.999
        malha(f"{nome}_oitao{sx}", [(x, -d / 2, h), (x, d / 2, h), (x, 0, h + hr)], [(0, 1, 2)], mat=mp, parent=raiz)
    comp = d / 2 / math.cos(ang) + 0.7
    for sy in (-1, 1):
        caixa(f"{nome}_telhado{sy}", (w + 0.9, comp, 0.3),
              loc=(0, sy * (d / 4 + 0.12), h + hr / 2 + 0.14), mat=mt, chanfro=0.05, parent=raiz,
              rot=(-sy * math.degrees(ang), 0, 0))
    mp_porta = material(f"porta_{porta}", porta, rough=0.5, relevo=0.1)
    caixa(f"{nome}_porta_mold", (2.3, 0.3, 3.8), loc=(0, -d / 2 - 0.05, 1.9), mat=br, chanfro=0.05, parent=raiz)
    caixa(f"{nome}_porta", (1.8, 0.3, 3.4), loc=(0, -d / 2 - 0.12, 1.75), mat=mp_porta, chanfro=0.05, parent=raiz)
    for sx in (-1, 1):
        janela(f"{nome}_jan{sx}", (sx * w * 0.3, -d / 2 - 0.1, 3.6), 2.2, 2.0, brilho=luz_janela, parent=raiz)
    caixa(f"{nome}_degrau", (2.8, 1.0, 0.3), loc=(0, -d / 2 - 0.5, 0.15), mat=br, chanfro=0.04, parent=raiz)
    return raiz


def banco(nome, loc, rot_z=0.0, largura=7.2, raso=False):
    """Banco de praça: assento em 1,45 (quem senta tem a raiz em z - 0,05), encosto atrás (+Y local).
    raso: assento mais curto na frente (a canela de quem senta com joelho dobrado não entra nas ripas)."""
    raiz = vazio(nome, loc, rot=(0, 0, rot_z))
    madeira = material("banco_madeira", "#A2683E", rough=0.5, relevo=0.1)
    ferro = material("banco_ferro", "#2B2D31", rough=0.4, metal=0.6)
    ripas = [(-0.24 + k * 0.48, 0.44) for k in range(3)] if raso else [(-0.95 + k * 0.58, 0.52) for k in range(4)]
    for k, (yy, prof) in enumerate(ripas):
        caixa(f"{nome}_ripa{k}", (largura, prof, 0.14), loc=(0, yy, 1.38), mat=madeira, chanfro=0.04, parent=raiz)
    for k in range(3):
        caixa(f"{nome}_encosto{k}", (largura, 0.14, 0.5), loc=(0, 0.82 + 0.08 * k, 2.05 + k * 0.62), mat=madeira,
              chanfro=0.04, parent=raiz, rot=(-10, 0, 0))
    for sx in (-1, 1):
        caixa(f"{nome}_pe{sx}", (0.18, 2.3, 1.3), loc=(sx * (largura / 2 - 0.45), -0.1, 0.65), mat=ferro, chanfro=0.05,
              parent=raiz)
        caixa(f"{nome}_braco{sx}", (0.18, 1.9, 0.16), loc=(sx * (largura / 2 - 0.2), -0.3, 2.3), mat=ferro,
              chanfro=0.04, parent=raiz)
        caixa(f"{nome}_costas{sx}", (0.18, 0.18, 2.3), loc=(sx * (largura / 2 - 0.45), 0.95, 2.4), mat=ferro,
              chanfro=0.04, parent=raiz, rot=(-10, 0, 0))
    return raiz


def onibus(nome, loc, rot_z=0.0, cor_hex="#2F6FD0"):
    """Ônibus azul de 14 de comprimento, frente em -X local, porta aberta do lado -Y (com degrau)."""
    raiz = vazio(nome, loc, rot=(0, 0, rot_z))
    corpo = material(f"onibus_{cor_hex}", cor_hex, rough=0.25, spec=0.55, coat=0.6)
    branco = material("onibus_branco", "#F2F2EE", rough=0.3, coat=0.4)
    vidro = material("onibus_vidro", "#1E2A38", rough=0.05, spec=0.9, emit="#FFE3A8", emit_k=0.35)
    pneu = material("pneu", "#1C1C1E", rough=0.75)
    calota = material("calota", "#C4C8CD", rough=0.3, metal=0.8)
    amarelo = material("onibus_porta", "#F2C230", rough=0.35)
    dentro = material("onibus_dentro", "#FFE7B8", emit="#FFE2A0", emit_k=1.4, rough=0.6)
    L, W = 14.0, 3.0
    caixa(f"{nome}_corpo", (L, W, 3.9), loc=(0, 0, 2.55), mat=corpo, chanfro=0.4, parent=raiz)
    caixa(f"{nome}_faixa", (L + 0.04, W + 0.04, 0.45), loc=(0, 0, 1.75), mat=branco, chanfro=0.1, parent=raiz)
    caixa(f"{nome}_janelas", (L - 3.2, W + 0.06, 1.5), loc=(1.1, 0, 3.35), mat=vidro, chanfro=0.15, parent=raiz)
    caixa(f"{nome}_parabrisa", (0.12, W - 0.4, 2.1), loc=(-L / 2 - 0.02, 0, 3.05), mat=vidro, chanfro=0.08,
          parent=raiz)
    caixa(f"{nome}_porta", (1.7, 0.2, 3.3), loc=(-2.8, -W / 2 - 0.02, 2.25), mat=dentro, chanfro=0.05, parent=raiz)
    for sx in (-1, 1):
        caixa(f"{nome}_folha{sx}", (0.16, 0.26, 3.3), loc=(-2.8 + sx * 0.95, -W / 2 - 0.05, 2.25), mat=amarelo,
              chanfro=0.04, parent=raiz)
    caixa(f"{nome}_degrau", (1.7, 1.1, 0.45), loc=(-2.8, -W / 2 - 0.55, 0.225),
          mat=material("degrau_onibus", "#6A6E75", rough=0.6), chanfro=0.05, parent=raiz)
    caixa(f"{nome}_letreiro", (0.14, 2.2, 0.45), loc=(-L / 2 - 0.08, 0, 4.15),
          mat=material("letreiro_onibus", "#FFB020", emit="#FFB020", emit_k=3.0), chanfro=0.02, parent=raiz)
    farol = material("farol", "#FFF6D0", emit="#FFF1C0", emit_k=0.5, rough=0.2)
    for sy in (-1, 1):
        caixa(f"{nome}_farol{sy}", (0.14, 0.5, 0.36), loc=(-L / 2 - 0.05, sy * 1.0, 1.1), mat=farol, chanfro=0.06,
              parent=raiz)
    rodas = []
    for i, (wx, wy) in enumerate(((-5.2, -1.45), (-5.2, 1.45), (4.6, -1.45), (4.6, 1.45))):
        r = cilindro(f"{nome}_roda{i}", 0.78, 0.55, loc=(wx, wy, 0.78), mat=pneu, chanfro=0.12, rot=(90, 0, 0),
                     parent=raiz)
        cilindro(f"{nome}_calota{i}", 0.4, 0.6, mat=calota, parent=r, segs=20, chanfro=0.04)
        rodas.append(r)
    return raiz, rodas


def pato(nome, loc, k=1.0):
    am = material("pato", "#F7D23A", rough=0.3, spec=0.5, coat=0.3)
    lar = material("bico_pato", "#F08A2A", rough=0.4)
    preto = material("olho_pato", "#151515", rough=0.3)
    x, y, z = loc
    esfera(f"{nome}_corpo", 0.7 * k, loc=(x, y, z + 0.15 * k), mat=am, escala=(1.25, 0.95, 0.7))
    esfera(f"{nome}_cabeca", 0.42 * k, loc=(x - 0.55 * k, y, z + 0.82 * k), mat=am)
    caixa(f"{nome}_bico", (0.45 * k, 0.32 * k, 0.14 * k), loc=(x - 0.98 * k, y, z + 0.76 * k), mat=lar,
          chanfro=0.06 * k)
    for sy in (-1, 1):
        esfera(f"{nome}_olho{sy}", 0.07 * k, loc=(x - 0.85 * k, y + sy * 0.22 * k, z + 0.95 * k), mat=preto,
               segs=(10, 6))


def caixa_papelao(nome, loc, dims, rot_z=0.0):
    pap = material("papelao", "#C99A62", rough=0.8, relevo=0.1)
    fita = material("fita_papelao", "#E6CFA0", rough=0.5)
    r = vazio(nome, loc, rot=(0, 0, rot_z))
    caixa(f"{nome}_c", dims, loc=(0, 0, dims[2] / 2), mat=pap, chanfro=0.04, parent=r)
    caixa(f"{nome}_fita", (0.3, dims[1] + 0.02, 0.03), loc=(0, 0, dims[2] + 0.005), mat=fita, chanfro=0, parent=r)
    return r


def arco_iris(nome, centro, raio, largura):
    """Arco-íris: meia coroa plana virada para -Y; cor pelo raio (UV v); 'Forca' controla a transparência."""
    n = 72
    vs, fs, uv = [], [], []
    for i in range(n + 1):
        a = math.pi * i / n
        for j, r in enumerate((raio - largura / 2, raio + largura / 2)):
            vs.append((centro[0] + r * math.cos(a), centro[1], centro[2] + r * math.sin(a)))
            uv.append((i / n, j))
    for i in range(n):
        a, b = 2 * i, 2 * (i + 1)
        fs.append((a, b, b + 1, a + 1))
    m = bpy.data.materials.new(nome)
    m.use_nodes = True
    m.surface_render_method = "BLENDED"
    nt = m.node_tree
    N, L = nt.nodes, nt.links
    bsdf = N["Principled BSDF"]
    tc = N.new("ShaderNodeTexCoord")
    sp = N.new("ShaderNodeSeparateXYZ")
    L.new(tc.outputs["UV"], sp.inputs[0])
    cr = N.new("ShaderNodeValToRGB")
    cores = ["#8A4FD8", "#4B5BE0", "#3AA8E8", "#4CC46A", "#F2D33A", "#F59A2E", "#E84040"]
    els = cr.color_ramp.elements
    els[0].position, els[0].color = 0.0, cor(cores[0])
    els[1].position, els[1].color = 1.0, cor(cores[-1])
    for k, c in enumerate(cores[1:-1], 1):
        els.new(k / 6).color = cor(c)
    L.new(sp.outputs["Y"], cr.inputs[0])
    L.new(cr.outputs[0], bsdf.inputs["Base Color"])
    L.new(cr.outputs[0], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 1.3
    bd = N.new("ShaderNodeValToRGB")
    e = bd.color_ramp.elements
    e[0].position, e[0].color = 0.0, (0, 0, 0, 1)
    e[1].position, e[1].color = 1.0, (0, 0, 0, 1)
    e.new(0.22).color = (1, 1, 1, 1)
    e.new(0.78).color = (1, 1, 1, 1)
    L.new(sp.outputs["Y"], bd.inputs[0])
    forca = N.new("ShaderNodeValue")
    forca.name = "Forca"
    forca.outputs[0].default_value = 0.0
    mu = N.new("ShaderNodeMath")
    mu.operation = "MULTIPLY"
    L.new(bd.outputs[0], mu.inputs[0])
    L.new(forca.outputs[0], mu.inputs[1])
    mu2 = N.new("ShaderNodeMath")
    mu2.operation = "MULTIPLY"
    mu2.inputs[1].default_value = 0.72
    L.new(mu.outputs[0], mu2.inputs[0])
    L.new(mu2.outputs[0], bsdf.inputs["Alpha"])
    sem_sombra(malha(nome, vs, fs, mat=m, uv=uv))
    return m


def morros(semente=0, y=110.0, cor1="#6FB45A", cor2="#5A9E4C"):
    rnd = random.Random(semente)
    for i in range(7):
        x = -120 + i * 40 + rnd.uniform(-10, 10)
        r = rnd.uniform(28, 40)
        esfera(f"morro{i}", r, loc=(x, y + rnd.uniform(-10, 10), -r * 0.55),
               mat=material(f"morro{i % 2}", (cor1, cor2)[i % 2], rough=0.95, relevo=0.15, relevo_escala=3),
               escala=(1.5, 1.0, 0.8), segs=(32, 16))


def chao_interno(nome, mat, x0=-20, x1=20, y0=-20, y1=12):
    caixa(nome, (x1 - x0, y1 - y0, 0.4), loc=((x0 + x1) / 2, (y0 + y1) / 2, -0.2), mat=mat, chanfro=0)


def sala(nome, parede, x0, x1, y_fundo, altura=12.0, y_frente=-24.0, teto=None, abertura=None):
    """Caixa de sala: fundo, laterais e teto. abertura = (lado, y0, y1, z0, z1) = vão de janela numa lateral."""
    caixa(f"{nome}_fundo", (x1 - x0 + 1, 0.5, altura), loc=((x0 + x1) / 2, y_fundo + 0.25, altura / 2), mat=parede,
          chanfro=0.02)
    for lado, x in (("e", x0), ("d", x1)):
        if abertura and abertura[0] == lado:
            _, a0, a1, z0, z1 = abertura
            pecas = (((y_fundo - y_frente, z0), ((y_fundo + y_frente) / 2, z0 / 2)),
                     ((y_fundo - y_frente, altura - z1), ((y_fundo + y_frente) / 2, (altura + z1) / 2)),
                     ((a0 - y_frente, z1 - z0), ((a0 + y_frente) / 2, (z0 + z1) / 2)),
                     ((y_fundo - a1, z1 - z0), ((y_fundo + a1) / 2, (z0 + z1) / 2)))
            for i, ((dy, dz), (cy, cz)) in enumerate(pecas):
                caixa(f"{nome}_lat{lado}{i}", (0.5, dy, dz), loc=(x, cy, cz), mat=parede, chanfro=0.02)
        else:
            caixa(f"{nome}_lat{lado}", (0.5, y_fundo - y_frente, altura), loc=(x, (y_fundo + y_frente) / 2, altura / 2),
                  mat=parede, chanfro=0.02)
    if teto is not None:
        caixa(f"{nome}_teto", (x1 - x0 + 1, y_fundo - y_frente, 0.4), loc=((x0 + x1) / 2, (y_fundo + y_frente) / 2,
                                                                         altura + 0.2), mat=teto, chanfro=0)


def luz_de_fora(nome, x, y0, y1, z0, z1, cor_hex="#EAF4FF", k=2.2, verde=True):
    """Claridade do lado de fora de um vão de janela (placa que brilha + arbustos claros)."""
    caixa(f"{nome}_fundo", (0.2, (y1 - y0) + 8, (z1 - z0) + 8), loc=(x, (y0 + y1) / 2, (z0 + z1) / 2),
          mat=mat_tela(f"{nome}_luz", cor_hex, k), chanfro=0)
    if verde:
        mv = material("verde_fora2", "#5DAF55", emit="#6FC060", emit_k=0.6, rough=0.8)
        for i in range(3):
            esfera(f"{nome}_arb{i}", 1.6, loc=(x + (2.5 if x < 0 else -2.5), y0 + (i + 0.5) * (y1 - y0) / 3, z0 - 0.4),
                   mat=mv, segs=(16, 10))


# ------------------------------------------------------------------------------------------------ praça alagada
def praca(texturas: dict, agua: float = 1.0, **kw) -> dict:
    ceu([(0.0, "#626B7A"), (0.35, "#434A58"), (0.85, "#272C36")], 0.85)
    sol(1.1, (58, 0, -24), "#C9D4E6", 14.0)
    luz("luz_chave", "AREA", (-7.0, -16.0, 15.0), 3200, "#DCE4F2", tamanho=12.0, mira=(0, 6, 4))
    ma = material("agua_praca", "#3D6A73", rough=0.05, spec=0.85, relevo=0.35, relevo_escala=2.5)
    caixa("agua", (300, 300, 0.2), loc=(0, 0, agua - 0.1), mat=ma, chanfro=0)
    # palanque com saia listrada, bandeirinhas e púlpito
    tab = mat_tijolo("tablado", "#9A6A43", "#8A5C38", "#5E3B24", escala=0.25, largura=3.0, altura=0.4, rough=0.6,
                     junta=0.015, relevo=0.15)
    caixa("palanque", (17, 6, 4.0), loc=(0, 10.8, 0.6), mat=tab, chanfro=0.05)
    saia = material_listras("saia_palanque", "#D23A3A", "#F4F1EA", escala=0.8, eixo="X", rough=0.7)
    caixa("palanque_saia", (17.2, 0.2, 1.6), loc=(0, 7.72, 1.75), mat=saia, chanfro=0.03)
    flags = bandeirinhas("band_palanque", (-8.4, 7.55, 2.55), (8.4, 7.55, 2.55), curva=0.15, passo=0.8, semente=2)
    azul = material("pulpito", "#2C4A8C", rough=0.45, spec=0.4)
    caixa("pulpito", (2.2, 1.0, 2.7), loc=(0, 8.75, 3.95), mat=azul, chanfro=0.08)
    caixa("pulpito_tampo", (2.5, 1.3, 0.16), loc=(0, 8.75, 5.32), mat=material("pulpito_tampo", "#1E2F55", rough=0.4),
          chanfro=0.04)
    caixa("pulpito_estrela", (0.9, 0.05, 0.9), loc=(0, 8.22, 4.3), mat=material("selo", "#F2C230", rough=0.4),
          chanfro=0.3)
    preto = material("microfone", "#1E1E20", rough=0.4)
    cilindro("mic_haste", 0.03, 0.9, loc=(0, 8.5, 5.75), mat=preto, segs=8, rot=(-20, 0, 0))
    esfera("mic", 0.13, loc=(0, 8.36, 6.18), mat=preto, segs=(12, 8))
    # painel atrás dos políticos
    poste = material("poste_painel", "#3A3D44", rough=0.4, metal=0.5)
    for sx in (-1, 1):
        cilindro(f"painel_poste{sx}", 0.18, 12.0, loc=(sx * 6.8, 13.3, 6.6), mat=poste, segs=12)
    caixa("painel", (13.6, 0.3, 3.2), loc=(0, 13.3, 12.0), mat=material("painel", "#2C4A8C", rough=0.5), chanfro=0.12)
    caixa("painel_borda", (14.0, 0.25, 0.3), loc=(0, 13.2, 10.3), mat=material("painel_borda", "#D23A3A"), chanfro=0.05)
    letreiro("painel_texto", "ELEIÇÕES", (0, 13.1, 12.0), 1.9,
             material("letra_painel", "#FFFFFF", emit="#FFFFFF", emit_k=0.6, rough=0.5))
    # palácio com cúpula ao fundo
    creme = material("palacio", "#E6D9BE", rough=0.75)
    cupula = material("cupula", "#B8483A", rough=0.45, spec=0.45)
    caixa("palacio", (36, 12, 14), loc=(0, 44, 7), mat=creme, chanfro=0.1)
    for i in range(8):
        cilindro(f"coluna_palacio{i}", 0.7, 11.0, loc=(-14 + 4 * i, 37.4, 5.5), mat=creme, segs=20)
    malha("frontao", [(-17, 37.0, 11.5), (17, 37.0, 11.5), (0, 37.0, 16.0), (-17, 38.5, 11.5), (17, 38.5, 11.5),
                      (0, 38.5, 16.0)], [(0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (1, 4, 5, 2), (2, 5, 3, 0)], mat=creme)
    cilindro("tambor", 5.4, 4.0, loc=(0, 44, 16.0), mat=creme, segs=40)
    esfera("cupula", 5.6, loc=(0, 44, 18.0), mat=cupula, escala=(1, 1, 0.95), corta=lambda co: co.z < -0.2,
           segs=(40, 20))
    esfera("cupula_topo", 0.7, loc=(0, 44, 23.6), mat=material("ouro_cupula", "#D9A93A", rough=0.3, metal=0.9))
    # casas, árvores e postes saindo da água
    cores = [("#F2C94C", "#B5473A"), ("#6FA3D8", "#59616E"), ("#E99AB0", "#8E4A3A"), ("#7FD1B0", "#B5473A")]
    for i, x in enumerate((-36, -23, 23, 36)):
        casa_simples(f"casa_praca{i}", (x, 30 + (i % 2) * 3, 0), 0, cores[i][0], cores[i][1], luz_janela=0.9)
    for i, (x, y) in enumerate(((-15, 21), (15, 23), (-26, 9), (27, 11), (-33, 18), (33, 20))):
        arvore(f"arvore_praca{i}", (x, y, 0), 1.4, i)
    for i, (x, y) in enumerate(((-10.5, 2.0), (10.5, 4.0), (-14.0, -9.0), (13.5, -7.0))):
        poste_luz(f"poste_praca{i}", (x, y, 0), 7.5, acesa=True, energia=180)
    pato("pato", (3.4, -9.5, agua), 1.0)
    esfera("bola_praia", 0.6, loc=(-3.6, -11.0, agua + 0.25),
           mat=material_listras("bola_praia", "#E84040", "#F7F3EC", escala=1.6, eixo="Z", rough=0.3))
    return dict(chao=agua, bandeiras=flags)


# ------------------------------------------------------------------------------------------------ padaria
def padaria(texturas: dict, **kw) -> dict:
    """Padaria como a imagem 2D: balcão-vitrine de frente (ao longo de X) com o bolo na ponta esquerda, padeiro
    atrás dele, prateleiras de pão no fundo e janelão com sol entrando pela esquerda do fundo."""
    ceu([(0.0, "#F6E7D2"), (1.0, "#DCC6A8")], 0.55)
    sol(3.6, (48, 0, 200), "#FFE3BC", 3.0)
    luz("luz_chave", "AREA", (-3.0, -12.0, 9.0), 2400, "#FFF1E0", tamanho=8.0, mira=(1.0, 0.5, 4.0))
    luz("luz_recorte", "AREA", (8.0, 4.0, 9.0), 600, "#FFE0C0", tamanho=4.0, mira=(2.0, 0.5, 4.0))
    piso = mat_tijolo("piso_padaria", "#EBDCC8", "#DFCDB6", "#C3B29C", escala=0.3, largura=0.5, altura=0.5, rough=0.5,
                      junta=0.02, relevo=0.1)
    chao_interno("chao", piso, -20, 20, -24, 10)
    parede = material("parede_padaria", "#F3E3CC", rough=0.85, relevo=0.06)
    forro = material("forro_padaria", "#E9D2B4", rough=0.8)
    yf, alt = 5.2, 12.0
    # fundo com janelão à esquerda (x -6,5..-1,5; z 2,6..9,6)
    jx0, jx1, jz0, jz1 = -6.5, -1.5, 2.6, 9.6
    for nome, (x0, x1, z0, z1) in {"fundo_e": (-9.0, jx0, 0, alt), "fundo_d": (jx1, 11.0, 0, alt),
                                   "fundo_baixo": (jx0, jx1, 0, jz0), "fundo_alto": (jx0, jx1, jz1, alt)}.items():
        caixa(nome, (x1 - x0, 0.5, z1 - z0), loc=((x0 + x1) / 2, yf + 0.25, (z0 + z1) / 2), mat=parede, chanfro=0.02)
    caixa("lat_e", (0.5, yf + 24, alt), loc=(-9.0, (yf - 24) / 2, alt / 2), mat=parede, chanfro=0.02)
    caixa("lat_d", (0.5, yf + 24, alt), loc=(11.0, (yf - 24) / 2, alt / 2), mat=parede, chanfro=0.02)
    caixa("teto", (21, yf + 24, 0.4), loc=(1.0, (yf - 24) / 2, alt + 0.2), mat=forro, chanfro=0)
    br = material("branco_padaria", "#F6F1EA", rough=0.5)
    jc = (jx0 + jx1) / 2
    caixa("janela_peitoril", (jx1 - jx0 + 0.6, 0.9, 0.25), loc=(jc, yf - 0.1, jz0), mat=br, chanfro=0.04)
    for k in (-1, 0, 1):
        caixa(f"janela_v{k}", (0.18, 0.3, jz1 - jz0), loc=(jc + k * (jx1 - jx0) / 2, yf + 0.1, (jz0 + jz1) / 2), mat=br,
              chanfro=0.02)
    caixa("janela_h", (jx1 - jx0, 0.3, 0.18), loc=(jc, yf + 0.1, 6.6), mat=br, chanfro=0.02)
    caixa("fora_luz", (16, 0.2, 14), loc=(jc, yf + 7.0, 6.0), mat=mat_tela("fora_padaria", "#F6E6C4", 1.15), chanfro=0)
    mv = material("verde_fora_pad", "#6FBF5A", emit="#7FCC66", emit_k=0.7, rough=0.8)
    for i, (dx, dz, r) in enumerate(((-2.0, 2.2, 1.8), (0.4, 1.6, 2.0), (2.4, 2.6, 1.6))):
        esfera(f"arvore_fora{i}", r, loc=(jc + dx, yf + 4.5, dz + 2.0), mat=mv, segs=(16, 10))
    vaso("vaso_janela", (jc - 1.2, yf - 0.2, jz0 + 0.12), 0.9, "#F26D8F", 3)
    vaso("vaso_janela2", (jc + 1.4, yf - 0.2, jz0 + 0.12), 0.7, "#F7D23A", 5)
    verde = material("folha_trepadeira", "#4FA04A", rough=0.7, relevo=0.2)
    for i in range(14):
        esfera(f"trep{i}", 0.4, loc=(jx0 - 0.4 + i * 0.45, yf - 0.35, jz1 + 0.3 - 0.7 * abs(math.sin(i * 0.9))),
               mat=verde, escala=(1.1, 0.7, 1.2), segs=(10, 6))
    # prateleiras de pão na parte direita do fundo
    madeira = material("madeira_padaria", "#A8734A", rough=0.55)
    pao = [material("pao1", "#C98B45", rough=0.6, relevo=0.3, relevo_escala=25),
           material("pao2", "#B87437", rough=0.6, relevo=0.3, relevo_escala=25),
           material("pao3", "#E0B070", rough=0.6, relevo=0.3, relevo_escala=25)]
    rnd = random.Random(4)
    for zi, z in enumerate((3.6, 5.6, 7.6, 9.6)):
        caixa(f"prat{zi}", (9.6, 1.3, 0.2), loc=(5.4, yf - 0.65, z), mat=madeira, chanfro=0.04)
        x = 1.1
        while x < 9.9:
            if rnd.random() < 0.3:
                cilindro(f"baguete{zi}_{x:.1f}", 0.22, 1.6, loc=(x, yf - 0.8, z + 0.32), mat=pao[2], rot=(0, 90, 14),
                         segs=12, chanfro=0.15)
                x += 1.0
            else:
                esfera(f"pao{zi}_{x:.1f}", 0.42, loc=(x, yf - 0.8, z + 0.38), mat=pao[rnd.randrange(2)],
                       escala=(1.35, 0.9, 0.72), segs=(16, 10))
                x += 1.05
    caixa("cesto", (2.2, 1.2, 0.9), loc=(9.4, yf - 0.8, 1.6),
          mat=material("vime", "#C8955A", rough=0.8, relevo=0.4, relevo_escala=30), chanfro=0.2)
    # balcão-vitrine ao longo de X (tampo em 3,0), frente de vidro com doces dentro
    bx0, bx1, by0, by1 = 0.9, 7.1, -1.3, 0.3
    bxc, byc, bw = (bx0 + bx1) / 2, (by0 + by1) / 2, bx1 - bx0
    frente = material("balcao_frente", "#F2C9C0", rough=0.6)
    marmore = material("marmore", "#F4EFE8", rough=0.2, spec=0.6)
    caixa("balcao_base", (bw, by1 - by0, 0.8), loc=(bxc, byc, 0.4), mat=madeira, chanfro=0.05)
    caixa("balcao_fundo", (bw, 0.2, 2.1), loc=(bxc, by1 - 0.1, 1.85), mat=frente, chanfro=0.02)
    for sx, x in ((-1, bx0), (1, bx1)):
        caixa(f"balcao_lado{sx}", (0.2, by1 - by0, 2.1), loc=(x - sx * 0.1, byc, 1.85), mat=frente, chanfro=0.03)
    caixa("balcao_tampo", (bw + 0.3, by1 - by0 + 0.3, 0.16), loc=(bxc, byc, 2.92), mat=marmore, chanfro=0.04)
    dentro = material("vitrine_luz", "#FFF2DC", emit="#FFEBC8", emit_k=1.2, rough=0.5)
    caixa("vitrine_piso", (bw - 0.4, by1 - by0 - 0.25, 0.08), loc=(bxc, byc + 0.05, 0.84), mat=dentro, chanfro=0)
    vidro = material("vidro_vitrine", "#DDEEF8", rough=0.04, spec=0.9, alpha=0.18)
    sem_sombra(caixa("vitrine_vidro", (bw - 0.3, 0.06, 2.0), loc=(bxc, by0 + 0.03, 1.86), mat=vidro, chanfro=0.0))
    caixa("vitrine_prat", (bw - 0.4, by1 - by0 - 0.3, 0.06), loc=(bxc, byc + 0.05, 1.86), mat=vidro, chanfro=0)
    doces = ["#F29BB6", "#8E5A3A", "#F7E1A8", "#E84D6A", "#C8E6A0", "#F2C230"]
    for zi, z in enumerate((0.9, 1.92)):
        for k in range(8):
            x = bx0 + 0.6 + k * (bw - 1.2) / 7
            c = doces[(k + zi * 3) % len(doces)]
            if (k + zi) % 3 == 0:
                esfera(f"croissant{zi}_{k}", 0.3, loc=(x, byc - 0.1, z + 0.2), mat=pao[2], escala=(1.6, 0.9, 0.7),
                       segs=(14, 8), rot=(0, 0, 20))
            else:
                cilindro(f"doce{zi}_{k}", 0.24, 0.26, loc=(x, byc - 0.1, z + 0.13),
                         mat=material(f"forminha{k % 2}", ("#F4F1EA", "#E8C77A")[k % 2], rough=0.6), segs=14)
                esfera(f"cobertura{zi}_{k}", 0.24, loc=(x, byc - 0.1, z + 0.32),
                       mat=material(f"cobertura_{c}", c, rough=0.4), segs=(14, 8))
    luz("luz_vitrine", "AREA", (bxc, byc, 2.7), 60, "#FFE7C0", tamanho=3.0, mira=(bxc, byc, 0.0))
    # luminárias rosas sobre o balcão
    rosa = material("cupula_rosa", "#F08FA8", rough=0.45)
    lamp = material("lampada_padaria", "#FFF1D0", emit="#FFE7B8", emit_k=12)
    for i, x in enumerate((2.4, 5.6)):
        cilindro(f"cupula{i}", 0.95, 0.8, loc=(x, byc, 9.6), mat=rosa, r2=0.25, chanfro=0.04)
        cilindro(f"fio{i}", 0.03, 2.2, loc=(x, byc, 11.1), mat=material("fio", "#2A2A2A"), segs=6)
        esfera(f"lampada{i}", 0.28, loc=(x, byc, 9.15), mat=lamp)
        luz(f"luz_pend{i}", "POINT", (x, byc, 8.9), 320, "#FFD9A6", raio=0.3)
    # quadro-negro do cardápio e vaso no canto
    caixa("cardapio", (2.0, 0.15, 2.4), loc=(-7.75, yf - 0.1, 6.0),
          mat=material("lousa", "#2E3A33", rough=0.7), chanfro=0.08)
    vaso("vaso_canto_pad", (-7.6, 3.2, 0.0), 1.5, "#F08BB4", 12)
    return dict(chao=0.0)


# ------------------------------------------------------------------------------------------------ rua
CORES_CASAS = [("#F2C94C", "#B5473A"), ("#6FA3D8", "#59616E"), ("#E99AB0", "#8E4A3A"), ("#7FD1B0", "#B5473A"),
               ("#F0A060", "#59616E"), ("#B39DDB", "#8E4A3A")]


def fachada_padaria(nome, x, y_frente, largura=13.0):
    """Fachada de padaria com toldo listrado, vitrine iluminada e letreiro (frente em y_frente, virada para -Y)."""
    creme = material("loja_creme", "#F1E4CF", rough=0.7)
    tijolo = mat_tijolo("loja_tijolo", "#C9714E", "#B9603F", "#E8DCCB", escala=0.5, largura=0.5, altura=0.25,
                        rough=0.8, plano="XZ")
    caixa(f"{nome}_corpo", (largura, 8, 10), loc=(x, y_frente + 4, 5), mat=creme, chanfro=0.08)
    caixa(f"{nome}_base", (largura + 0.1, 0.4, 1.3), loc=(x, y_frente - 0.1, 0.65), mat=tijolo, chanfro=0.03)
    dentro = material("vitrine_dentro", "#FFE2B0", emit="#FFD999", emit_k=0.9, rough=0.6)
    caixa(f"{nome}_vitrine_fundo", (largura - 4.6, 0.3, 3.4), loc=(x - 1.2, y_frente + 0.3, 3.0), mat=dentro, chanfro=0)
    vidro = material("vidro_loja2", "#DDEEF8", rough=0.04, spec=0.9, alpha=0.18)
    madeira = material("loja_madeira", "#7A4A2A", rough=0.5)
    caixa(f"{nome}_vitrine_mold", (largura - 4.2, 0.35, 3.8), loc=(x - 1.2, y_frente - 0.02, 3.0), mat=madeira,
          chanfro=0.06)
    sem_sombra(caixa(f"{nome}_vitrine", (largura - 4.6, 0.4, 3.4), loc=(x - 1.2, y_frente - 0.05, 3.0), mat=vidro,
                     chanfro=0.02))
    pao = material("pao1", "#C98B45", rough=0.6, relevo=0.3, relevo_escala=25)
    bolo_m = material("cobertura_rosa_loja", "#F29BB6", rough=0.4)
    for zi, z in enumerate((2.0, 3.4)):
        caixa(f"{nome}_prat{zi}", (largura - 4.8, 0.9, 0.12), loc=(x - 1.2, y_frente + 0.15, z), mat=madeira,
              chanfro=0.02)
        for k in range(6):
            xx = x - 1.2 - (largura - 6) / 2 + k * (largura - 6) / 5
            if (k + zi) % 2:
                esfera(f"{nome}_pao{zi}{k}", 0.36, loc=(xx, y_frente + 0.15, z + 0.3), mat=pao, escala=(1.3, 0.9, 0.7),
                       segs=(14, 8))
            else:
                cilindro(f"{nome}_bolo{zi}{k}", 0.4, 0.45, loc=(xx, y_frente + 0.15, z + 0.28), mat=bolo_m, segs=16,
                         chanfro=0.08)
    caixa(f"{nome}_porta", (2.2, 0.3, 4.2), loc=(x + largura / 2 - 2.0, y_frente - 0.05, 2.1), mat=madeira, chanfro=0.06)
    caixa(f"{nome}_porta_vidro", (1.5, 0.34, 2.2), loc=(x + largura / 2 - 2.0, y_frente - 0.07, 2.7),
          mat=material("vidro_porta_loja", "#BFDDF5", rough=0.08, emit="#FFE2B0", emit_k=0.5), chanfro=0.03)
    toldo = material_listras("toldo", "#D9363E", "#F7F3EC", escala=0.85, eixo="X", rough=0.6)
    caixa(f"{nome}_toldo", (largura + 0.4, 2.6, 0.12), loc=(x, y_frente - 1.1, 5.95), mat=toldo, chanfro=0.03,
          rot=(28, 0, 0))
    verm = material("toldo_v", "#D9363E", rough=0.6)
    bran = material("toldo_b", "#F7F3EC", rough=0.6)
    n = int(largura / 0.85) + 1
    for k in range(n):
        xx = x - (largura + 0.4) / 2 + (k + 0.5) * (largura + 0.4) / n
        esfera(f"{nome}_bico{k}", 0.42, loc=(xx, y_frente - 2.25, 5.25), mat=(verm, bran)[k % 2],
               escala=(1.0, 0.25, 0.7), segs=(12, 8), corta=lambda co: co.z > 0.05)
    caixa(f"{nome}_placa", (7.0, 0.3, 1.5), loc=(x, y_frente - 0.1, 8.0), mat=madeira, chanfro=0.12)
    letreiro(f"{nome}_placa_txt", "PADARIA", (x, y_frente - 0.3, 8.0), 1.05,
             material("letra_loja", "#F7E7C4", emit="#FFE7B0", emit_k=0.3, rough=0.5))
    for i, xx in enumerate((x - largura / 2 + 1.2, x + largura / 2 - 4.2)):
        vaso(f"{nome}_vaso{i}", (xx, y_frente - 0.8, 0.0), 1.1, ("#F26D8F", "#F7D23A")[i], 10 + i)


def rua(texturas: dict, clima: str = "dia", poca=None, longa: bool = False, loja: bool = False, **kw) -> dict:
    molhado = clima == "tempestade"
    if molhado:
        ceu([(0.0, "#5B6475"), (0.35, "#3C4352"), (0.85, "#232833")], 0.8)
        sol(0.9, (55, 0, -40), "#B9C6DA", 15.0)
        sol(1.3, (60, 0, 90), "#C8D4EA", 8.0)  # luz de frente para quem corre para +X
    else:
        ceu([(0.0, "#D7ECFB"), (0.18, "#8FC2F0"), (0.5, "#3D83D6")], 1.15)
        sol(4.2, (50, 0, -38), "#FFEFD6", 3.5)
    x0, x1 = (-100.0, 50.0) if longa else (-60.0, 60.0)
    xm = (x0 + x1) / 2
    grama = mat_ruido("grama_rua", "#4F9A3C" if molhado else "#5FAE45", "#6FB650" if molhado else "#84C85E",
                      escala=0.35, rough=0.9, relevo=0.2)
    # grama 3 cm abaixo do asfalto: no mesmo plano os dois brigavam (z-fighting) e a faixa depois do meio-fio
    # piscava verde/cinza quadro a quadro
    caixa("chao", (500, 500, 0.4), loc=(0, 0, -0.48), mat=grama, chanfro=0)
    calcada = mat_tijolo("calcada", "#D2CEC7" if molhado else "#DAD6CF", "#C8C3BB" if molhado else "#CFCAC2",
                         "#A8A299", escala=0.35, largura=0.5, altura=0.5, rough=0.14 if molhado else 0.7,
                         junta=0.025, relevo=0.12)
    caixa("calcada", (x1 - x0, 7.5, 0.5), loc=(xm, -0.25, -0.25), mat=calcada, chanfro=0)
    asfalto = mat_ruido("asfalto_rua", "#3A3D42", "#50535A", escala=0.6, rough=0.08 if molhado else 0.55, spec=0.5,
                        faixa=(0.3, 0.7), relevo=0.12)
    caixa("asfalto", (x1 - x0, 15, 0.4), loc=(xm, -11.5, -0.45), mat=asfalto, chanfro=0)
    caixa("meio_fio", (x1 - x0, 0.35, 0.4), loc=(xm, -4.0, -0.08), mat=material("meio_fio", "#C9C5BE", rough=0.7),
          chanfro=0.05)
    faixa = material("faixa_amarela", "#F2C230", rough=0.6)
    for x in range(int(x0), int(x1), 7):
        caixa(f"faixa{x}", (3.5, 0.25, 0.02), loc=(x + 1.75, -11.5, -0.24), mat=faixa, chanfro=0)
    # casas atrás da cerca
    if loja:
        fachada_padaria("loja", 0.0, 6.5)
        xs_casa = [-17.5, -30.5, 17.5, 30.5, -43.5, 43.5]
    elif longa:
        xs_casa = [x for x in range(-95, 45, 13)]
    else:
        xs_casa = [-30.0, -17.0, -4.0, 9.0, 22.0, 35.0]
    for i, x in enumerate(xs_casa):
        p, t = CORES_CASAS[i % len(CORES_CASAS)]
        casa_simples(f"casa{i}", (x, 14.0 + (i % 2) * 1.5, -0.25), 0, p, t, luz_janela=1.2 if molhado else 0.25)
        if i % 2 == 0:
            arvore(f"arvore{i}", (x + 6.5, 9.5, -0.25), 1.25, i)
    if longa:  # do outro lado da rua (aparece quando a câmera olha para -X)
        for i, x in enumerate(range(-92, 45, 15)):
            p, t = CORES_CASAS[(i + 3) % len(CORES_CASAS)]
            casa_simples(f"casa_o{i}", (x, -27.0, -0.25), 180, p, t, luz_janela=1.2 if molhado else 0.25)
    # cerca branca com flores
    cx0, cx1 = (x0 + 2, x1 - 2)
    if loja:
        cerca("cerca_e", cx0, -7.5, 4.3, 1.8)
        cerca("cerca_d", 7.5, cx1, 4.3, 1.8)
    else:
        cerca("cerca", cx0, cx1, 4.3, 1.8)
    rnd = random.Random(11)
    for i in range(10 if not longa else 16):
        x = rnd.uniform(x0 + 6, x1 - 6)
        if loja and abs(x) < 8:
            continue
        arbusto(f"arbusto_rua{i}", (x, 5.6, -0.25), 0.9, rnd.choice(("#F08BB4", "#F26D8F", "#F7D23A", "#B48BE0")), i)
    # postes
    postes = [x for x in range(-35, 40, 14)] + ([x for x in range(-91, -35, 14)] if longa else [])
    for i, x in enumerate(postes):
        poste_luz(f"poste_rua{i}", (x, -3.3, 0.0), 7.0, acesa=molhado, energia=220)
    # poças
    mp = material("poca_rua", "#56657A" if molhado else "#5E86A8", rough=0.02, spec=0.9)
    pocas = [poca] if poca else []
    if molhado:
        pocas += [(-6.0, 1.2), (-14.0, -1.5), (-21.0, 1.0), (4.5, -2.0), (9.0, 1.5)]
    for i, (px, py) in enumerate(pocas):
        cilindro(f"poca{i}", 1.0, 0.02, loc=(px, py, 0.012), mat=mp, escala=(1.9, 1.3, 1.0), segs=40)
    if not molhado:
        for i, (x, y, z, k) in enumerate(((-40, 90, 32, 2.6), (26, 100, 40, 3.0), (70, 110, 30, 2.4))):
            nuvem_ceu(f"nuvem_ceu{i}", (x, y, z), k, i)
    morros(3, 120.0, "#5E9E52" if molhado else "#74B860", "#548F49" if molhado else "#65A955")
    return dict(chao=0.0)


# ------------------------------------------------------------------------------------------------ escritório
def escritorio(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#E9EEF3"), (1.0, "#C9D3DE")], 0.8)
    sol(2.4, (55, 0, 180), "#FFF6EA", 6.0)
    luz("luz_chave", "AREA", (-3.0, -12.0, 10.0), 2600, "#F4F7FB", tamanho=9.0, mira=(0.0, 0.0, 4.0))
    carpete = mat_tijolo("carpete", "#8C939C", "#80878F", "#6E747C", escala=0.25, largura=0.5, altura=0.5, rough=0.95,
                         junta=0.01, relevo=0.1)
    chao_interno("chao", carpete, -20, 20, -24, 14)
    parede = material("parede_escritorio", "#EEF1F4", rough=0.8)
    caixa("lat_e", (0.5, 34, 12), loc=(-11.0, -6.0, 6.0), mat=parede, chanfro=0.02)
    caixa("lat_d", (0.5, 34, 12), loc=(11.0, -6.0, 6.0), mat=parede, chanfro=0.02)
    caixa("teto", (23, 34, 0.4), loc=(0, -6.0, 12.2), mat=material("teto_escritorio", "#F2F3F5", rough=0.8), chanfro=0)
    painel = mat_tela("painel_luz", "#FFFFFF", 2.0)
    for i, (x, y) in enumerate(((-5, -4), (5, -4), (-5, 4), (5, 4))):
        sem_sombra(caixa(f"painel_luz{i}", (3.4, 3.4, 0.1), loc=(x, y, 11.95), mat=painel, chanfro=0))
    # janelão no fundo, cidade lá fora
    caixa("parede_baixa", (23, 0.5, 1.6), loc=(0, 10.25, 0.8), mat=parede, chanfro=0.02)
    caixa("parede_alta", (23, 0.5, 1.4), loc=(0, 10.25, 11.3), mat=parede, chanfro=0.02)
    caixilho = material("caixilho", "#3A3F46", rough=0.4, metal=0.5)
    for i in range(7):
        caixa(f"caixilho_v{i}", (0.22, 0.4, 9.0), loc=(-10.5 + i * 3.5, 10.1, 6.1), mat=caixilho, chanfro=0.02)
    caixa("caixilho_h", (23, 0.4, 0.22), loc=(0, 10.1, 6.6), mat=caixilho, chanfro=0.02)
    caixa("ceu_fora", (60, 0.2, 30), loc=(0, 40, 10), mat=mat_tela("ceu_fora", "#CFE6F7", 1.4), chanfro=0)
    rnd = random.Random(8)
    for i in range(12):
        x = -27 + i * 5 + rnd.uniform(-1, 1)
        h = rnd.uniform(10, 26)
        caixa(f"predio_fora{i}", (4.2, 4.0, h), loc=(x, 32 + rnd.uniform(-3, 3), h / 2 - 2),
              mat=material(f"predio_fora{i % 3}", ("#9EB3C8", "#B4C4D4", "#8CA2BA")[i % 3], rough=0.7,
                           emit=("#9EB3C8", "#B4C4D4", "#8CA2BA")[i % 3], emit_k=0.65), chanfro=0.05)
    # mesa do narrador (tampo em 3,45), teclado e monitor virado para ele
    tampo = material("tampo_mesa", "#D9B98C", rough=0.45)
    cinza = material("mesa_cinza", "#B8BEC6", rough=0.5)
    preto = material("preto_escritorio", "#232528", rough=0.45)
    caixa("mesa_tampo", (7.0, 2.3, 0.16), loc=(0, -1.75, 3.37), mat=tampo, chanfro=0.05)
    caixa("mesa_frente", (6.6, 0.12, 1.2), loc=(0, -2.75, 2.7), mat=cinza, chanfro=0.03)
    for sx in (-1, 1):
        caixa(f"mesa_pe{sx}", (0.14, 2.1, 3.3), loc=(sx * 3.3, -1.75, 1.65), mat=cinza, chanfro=0.03)
    caixa("teclado", (1.9, 0.62, 0.1), loc=(0.0, -1.75, 3.5), mat=preto, chanfro=0.03)
    caixa("mouse", (0.28, 0.42, 0.12), loc=(1.35, -1.7, 3.5), mat=preto, chanfro=0.06)
    mon = vazio("monitor", (2.9, -1.45, 3.45), rot=(0, 0, -118))
    caixa("monitor_pe", (0.8, 0.6, 0.08), loc=(0, 0.1, 0.04), mat=preto, chanfro=0.03, parent=mon)
    caixa("monitor_haste", (0.16, 0.16, 1.0), loc=(0, 0.15, 0.55), mat=preto, chanfro=0.03, parent=mon)
    caixa("monitor_tela", (2.7, 0.16, 1.7), loc=(0, 0.0, 1.75), mat=preto, chanfro=0.06, parent=mon)
    caixa("monitor_luz", (2.5, 0.02, 1.5), loc=(0, -0.09, 1.75), mat=mat_tela("tela_monitor", "#9FD0FF", 1.6),
          chanfro=0, parent=mon)
    vaso("vaso_mesa", (-2.6, -1.7, 3.45), 0.55, "#7FCB6A", 5)
    for i, c in enumerate(("#3B6FB5", "#E9C46A", "#D8453A")):
        caixa(f"livro{i}", (1.1, 0.8, 0.22), loc=(-1.6, -1.75, 3.56 + 0.22 * i),
              mat=material(f"livro_{c}", c, rough=0.6), chanfro=0.04, rot=(0, 0, 8 * i - 6))
    cilindro("caneca", 0.2, 0.42, loc=(-0.95, -2.2, 3.66), mat=material("caneca", "#F2F0EC", rough=0.3), segs=16)
    # cadeira (assento em 1,92) e poça embaixo dela
    cilindro("cadeira_base", 1.0, 0.14, loc=(0, 0.2, 0.25), mat=preto, segs=5)
    cilindro("cadeira_coluna", 0.16, 1.4, loc=(0, 0.2, 0.95), mat=material("cromo2", "#C9CED4", rough=0.2, metal=1.0))
    caixa("cadeira_assento", (2.3, 2.2, 0.36), loc=(0, -0.2, 1.74), mat=preto, chanfro=0.14)
    caixa("cadeira_encosto", (2.2, 0.4, 2.9), loc=(0, 1.0, 3.4), mat=preto, chanfro=0.16, rot=(-6, 0, 0))
    cilindro("poca_escritorio", 1.0, 0.02, loc=(0.3, -0.4, 0.012), mat=material("poca_int", "#7D93A8", rough=0.02,
                                                                                   spec=0.9), escala=(2.2, 1.5, 1.0),
             segs=40)
    # mesas do fundo, bebedouro e plantas
    for i, x in enumerate((-6.5, 6.5)):
        caixa(f"mesa2_tampo{i}", (5.0, 2.0, 0.14), loc=(x, 7.0, 3.37), mat=tampo, chanfro=0.04)
        caixa(f"mesa2_frente{i}", (4.8, 0.12, 2.0), loc=(x, 6.1, 2.2), mat=cinza, chanfro=0.03)
        caixa(f"mesa2_monitor{i}", (2.2, 0.14, 1.4), loc=(x, 7.4, 4.5), mat=preto, chanfro=0.05)
    cilindro("bebedouro", 0.6, 3.0, loc=(9.2, 8.0, 1.5), mat=material("bebedouro", "#F2F2F0", rough=0.4), segs=20)
    cilindro("galao", 0.5, 1.4, loc=(9.2, 8.0, 3.7), mat=material("galao", "#8CC8F0", rough=0.05, spec=0.8,
                                                                 alpha=0.6), segs=20)
    vaso("vaso_canto1", (-9.4, 8.6, 0.0), 1.8, "#F7D23A", 6)
    vaso("vaso_canto2", (9.6, -2.0, 0.0), 1.6, "#F26D8F", 7)
    return dict(chao=0.0)


# ------------------------------------------------------------------------------------------------ cinema
def cinema(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#0E1118"), (1.0, "#05070A")], 0.25)
    luz("luz_tela", "AREA", (0.0, -24.0, 9.0), 3800, "#BFD4FF", tamanho=20.0, mira=(0.0, 2.0, 3.0))
    luz("luz_teto", "AREA", (0.0, 4.0, 14.0), 500, "#FFD9B0", tamanho=10.0, mira=(0.0, 2.0, 0.0))
    luz("luz_recorte", "AREA", (6.0, 10.0, 9.0), 800, "#9FB8FF", tamanho=5.0, mira=(0.0, 1.0, 4.0))
    carpete = mat_ruido("carpete_cinema", "#2A1E24", "#35252C", escala=2.0, rough=0.95)
    chao_interno("chao", carpete, -24, 24, -30, 20)
    for k in range(1, 4):  # degraus das fileiras de trás
        caixa(f"degrau_cinema{k}", (40, 20, 1.0 * k), loc=(0, 1.9 + 3.6 * (k - 1) + 10, 0.5 * k), mat=carpete,
              chanfro=0)
    caixa("parede_fundo", (40, 0.5, 20), loc=(0, 16.5, 10), mat=material("parede_cinema", "#1A1418", rough=0.9),
          chanfro=0)
    sem_sombra(caixa("janela_projetor", (1.6, 0.3, 0.9), loc=(0, 16.2, 13.0), mat=mat_tela("projetor", "#DDE8FF", 8.0),
                     chanfro=0.05))
    feixe = material("feixe", "#BFD4FF", emit="#BFD4FF", emit_k=0.5, alpha=0.05, rough=1.0)
    ob = cilindro("feixe_projetor", 0.5, 34.0, loc=(0, -0.8, 12.0), mat=feixe, r2=7.0, segs=24, rot=(93, 0, 0))
    sem_sombra(ob)
    veludo = material("veludo", "#B3262E", rough=0.85, relevo=0.25, relevo_escala=60)
    escuro = material("cadeira_cinema_pe", "#2A2226", rough=0.6)
    for fila, (y, zb) in enumerate(((0.0, 0.0), (3.6, 1.0), (7.2, 2.0), (10.8, 3.0))):
        for i in range(-4, 5):
            x = i * 2.7 + (1.35 if fila % 2 else 0.0)
            h = zb + 1.8  # topo do assento
            caixa(f"assento{fila}_{i}", (2.3, 1.15, 0.5), loc=(x, y + 0.125, h - 0.25), mat=veludo, chanfro=0.18)
            caixa(f"encosto{fila}_{i}", (2.3, 0.55, 2.9), loc=(x, y + 0.95, h + 1.2), mat=veludo, chanfro=0.22,
                  rot=(-8, 0, 0))
            caixa(f"base{fila}_{i}", (1.8, 1.6, h - 0.5 - zb), loc=(x, y - 0.2, zb + (h - 0.5 - zb) / 2), mat=escuro,
                  chanfro=0.06)
            caixa(f"braco{fila}_{i}", (0.34, 2.0, 0.24), loc=(x + 1.35, y - 0.2, h + 0.75), mat=escuro, chanfro=0.08)
    luzinha = mat_tela("luz_degrau", "#FFB060", 3.0)
    for k in range(4):
        sem_sombra(caixa(f"luz_degrau{k}", (0.6, 0.1, 0.08), loc=(12.6, -1.2 + 3.6 * k, 0.05 + k), mat=luzinha,
                         chanfro=0))
    return dict(chao=0.0)


# ------------------------------------------------------------------------------------------------ dentista
def dentista(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#EEF4F8"), (1.0, "#DCE8F0")], 0.9)
    sol(2.4, (55, 0, -72), "#FFF8EE", 5.0)
    luz("luz_chave", "AREA", (-2.0, -12.0, 10.0), 2400, "#F6FAFF", tamanho=9.0, mira=(0.5, 1.0, 3.5))
    luz("luz_dentista", "SPOT", (-0.8, 0.2, 8.2), 900, "#FFFFFF", mira=(0.0, 2.4, 3.9), raio=0.4)
    piso = mat_tijolo("piso_clinica", "#E3E7EA", "#D8DDE1", "#BFC6CC", escala=0.3, largura=0.5, altura=0.5, rough=0.35,
                      junta=0.02, relevo=0.08)
    chao_interno("chao", piso, -20, 20, -24, 10)
    parede = material("parede_clinica", "#EAF2F8", rough=0.8)
    sala("sala", parede, -8.0, 9.0, 7.0, 12.0, teto=material("teto_clinica", "#F4F6F8", rough=0.8),
         abertura=("e", -2.0, 4.0, 3.0, 8.5))
    luz_de_fora("fora", -14.5, -2.0, 4.0, 3.0, 8.5, "#EAF6FF", 2.2)
    branco = material("armario", "#F7F8F9", rough=0.35)
    puxador = material("puxador", "#9AA3AC", rough=0.3, metal=0.8)
    caixa("armario_baixo", (8.0, 1.4, 3.0), loc=(3.5, 6.0, 1.5), mat=branco, chanfro=0.06)
    caixa("bancada", (8.3, 1.6, 0.16), loc=(3.5, 5.9, 3.08), mat=material("bancada_clinica", "#DCE3E8", rough=0.3),
          chanfro=0.04)
    caixa("armario_alto", (8.0, 1.0, 2.6), loc=(3.5, 6.3, 7.4), mat=branco, chanfro=0.06)
    for i in range(4):
        caixa(f"puxador{i}", (0.6, 0.1, 0.08), loc=(0.5 + i * 2.0, 5.25, 2.6), mat=puxador, chanfro=0.02)
        caixa(f"puxador_alto{i}", (0.6, 0.1, 0.08), loc=(0.5 + i * 2.0, 5.75, 6.4), mat=puxador, chanfro=0.02)
    # placa do dente
    caixa("placa_dente", (1.8, 0.15, 1.8), loc=(-3.5, 6.7, 7.6), mat=material("placa_azul", "#3D8FE0", rough=0.4),
          chanfro=0.35)
    dente = material("dente", "#FFFFFF", rough=0.3, emit="#FFFFFF", emit_k=0.2)
    esfera("dente_a", 0.42, loc=(-3.75, 6.55, 7.85), mat=dente, escala=(1, 0.4, 0.9))
    esfera("dente_b", 0.42, loc=(-3.25, 6.55, 7.85), mat=dente, escala=(1, 0.4, 0.9))
    for sx in (-1, 1):
        caixa(f"dente_raiz{sx}", (0.26, 0.15, 0.7), loc=(-3.5 + sx * 0.28, 6.55, 7.35), mat=dente, chanfro=0.12,
              rot=(0, sx * 10, 0))
    # cadeira reclinada (encosto a 40 graus, casando com o corpo deitado)
    estofado = material("estofado_dentista", "#3E8ED8", rough=0.35, spec=0.5, coat=0.3)
    base_b = material("base_cadeira", "#EEF0F2", rough=0.35)
    caixa("assento_dentista", (2.6, 2.8, 0.5), loc=(0, -0.5, 1.45), mat=estofado, chanfro=0.2)
    caixa("encosto_dentista", (2.5, 0.5, 3.0), loc=(0, 1.76, 2.3), mat=estofado, chanfro=0.2, rot=(-50, 0, 0))
    caixa("cabeceira_dentista", (1.5, 0.45, 1.2), loc=(0, 3.1, 3.27), mat=estofado, chanfro=0.18, rot=(-50, 0, 0))
    caixa("pe_dentista", (2.4, 1.6, 0.4), loc=(0, -2.3, 1.35), mat=estofado, chanfro=0.18, rot=(8, 0, 0))
    cilindro("coluna_dentista", 0.5, 1.2, loc=(0, -0.2, 0.6), mat=base_b, segs=24)
    caixa("base_dentista", (2.2, 3.6, 0.25), loc=(0, -0.2, 0.12), mat=base_b, chanfro=0.1)
    for sx in (-1, 1):
        caixa(f"braco_dentista{sx}", (0.4, 2.2, 0.3), loc=(sx * 1.5, -0.1, 2.25), mat=base_b, chanfro=0.12)
    # luminária de braço sobre o rosto
    braco = material("braco_luz", "#E6E9EC", rough=0.35)
    cilindro("luz_poste", 0.15, 8.0, loc=(-2.6, 3.0, 4.0), mat=braco, segs=12)
    caixa("luz_braco", (2.4, 0.25, 0.25), loc=(-1.5, 2.0, 8.0), mat=braco, chanfro=0.08, rot=(0, 0, -40))
    cab = vazio("luz_cabeca", (-0.6, 1.0, 7.9), rot=(-35, 0, 0))
    caixa("luz_carcaca", (1.6, 0.9, 0.35), mat=braco, chanfro=0.15, parent=cab)
    for i in range(4):
        cilindro(f"luz_led{i}", 0.2, 0.1, loc=(-0.45 + (i % 2) * 0.9, -0.2 + (i // 2) * 0.4 - 0.0, -0.17),
                 mat=mat_tela("led_dentista", "#FFFFFF", 6.0), segs=16, parent=cab)
    # bandeja de instrumentos na frente
    caixa("bandeja", (2.2, 1.4, 0.1), loc=(2.6, -2.6, 3.0), mat=material("bandeja", "#7FB8E6", rough=0.3), chanfro=0.04)
    cilindro("bandeja_haste", 0.1, 3.0, loc=(2.6, -2.2, 1.5), mat=puxador, segs=10)
    for i in range(4):
        caixa(f"instrumento{i}", (0.07, 1.0, 0.05), loc=(2.0 + i * 0.35, -2.6, 3.08), mat=puxador, chanfro=0.02)
    vaso("vaso_clinica", (7.6, 3.5, 0.0), 1.4, "#B48BE0", 8)
    return dict(chao=0.0)


# ------------------------------------------------------------------------------------------------ quarto
def quarto(texturas: dict, variante: str = "narrador", **kw) -> dict:
    madeira_piso = mat_tijolo("piso_quarto", "#B07D52", "#A06F47", "#7C5233", escala=0.22, largura=3.0, altura=0.4,
                              rough=0.55, junta=0.012, relevo=0.15)
    chao_interno("chao", madeira_piso, -20, 20, -24, 10)
    madeira = material("madeira_cama", "#8E5C3A", rough=0.5)
    branco = material("branco_quarto", "#F4F1EC", rough=0.6)
    if variante == "narrador":
        ceu([(0.0, "#E6E0F0"), (1.0, "#C8C0DE")], 0.7)
        sol(2.6, (55, 0, -70), "#FFF4E6", 5.0)
        luz("luz_chave", "AREA", (-2.0, -12.0, 10.0), 2400, "#F8F2FF", tamanho=9.0, mira=(0.0, 0.5, 5.0))
        cima = material("parede_lilas", "#D9C6E8", rough=0.85)
        baixo = material("parede_azul", "#6F86D6", rough=0.85)
        sala("sala", cima, -8.0, 9.0, 6.5, 12.0, teto=material("teto_quarto", "#EFE8F5", rough=0.8),
             abertura=("e", -3.0, 3.0, 3.0, 8.0))
        caixa("barrado", (17.5, 0.3, 4.0), loc=(0.5, 6.3, 2.0), mat=baixo, chanfro=0.02)
        luz_de_fora("fora", -14.5, -3.0, 3.0, 3.0, 8.0, "#EAF4FF", 2.0)
        # cama (colchão em 1,55), cabeceira no fundo
        caixa("cama_estrado", (5.2, 7.2, 0.9), loc=(0, 0.8, 0.45), mat=madeira, chanfro=0.08)
        caixa("cama_colchao", (4.9, 6.9, 0.7), loc=(0, 0.8, 1.2), mat=branco, chanfro=0.2)
        edredom = material("edredom", "#3D4C9E", rough=0.85, relevo=0.35, relevo_escala=8)
        caixa("cama_edredom", (5.1, 5.0, 0.22), loc=(0, -0.2, 1.5), mat=edredom, chanfro=0.12)
        caixa("cama_cabeceira", (5.4, 0.4, 3.0), loc=(0, 4.55, 1.5), mat=madeira, chanfro=0.12)
        caixa("travesseiro", (3.6, 1.2, 0.55), loc=(0, 3.6, 1.75), mat=branco, chanfro=0.25)
        # pôsteres
        for i, (x, c1, c2) in enumerate(((-5.0, "#F2665A", "#F2C230"), (4.2, "#6FD3E0", "#8A55C8"),
                                          (6.8, "#F59A2E", "#3DAA4F"))):
            caixa(f"poster{i}_mold", (2.4, 0.12, 3.0), loc=(x, 6.2, 7.0), mat=material("moldura_poster", "#2A2A2E"),
                  chanfro=0.03)
            caixa(f"poster{i}", (2.1, 0.14, 2.7), loc=(x, 6.15, 7.0),
                  mat=material_listras(f"poster{i}", c1, c2, escala=1.3 + i * 0.4, eixo=("Z", "X", "Z")[i]),
                  chanfro=0.0)
        # estante, abajur e tapete
        caixa("estante", (3.0, 1.2, 6.0), loc=(7.0, 4.0, 3.0), mat=madeira, chanfro=0.06)
        for i, c in enumerate(("#D8453A", "#3B6FB5", "#F2C230", "#3DAA4F", "#8A55C8")):
            caixa(f"livro_q{i}", (0.42, 0.9, 1.3), loc=(6.0 + i * 0.5, 3.4, 4.6), mat=material(f"livro_{c}", c),
                  chanfro=0.04)
        caixa("tapete_q", (7.0, 4.0, 0.06), loc=(0, -4.0, 0.03), mat=mat_xadrez("tapete_q", "#E9C46A", "#F2D88A", 1.2),
              chanfro=0.02)
        return dict(chao=1.55)
    # quarto da Bia, fim de tarde (janela com a cidade ao entardecer)
    ceu([(0.0, "#F3C6A6"), (1.0, "#8E6C9C")], 0.55)
    luz("luz_chave", "AREA", (-3.0, -12.0, 9.0), 1900, "#FFE6CC", tamanho=9.0, mira=(0.5, 0.5, 3.5))
    luz("luz_janela", "AREA", (7.0, 8.0, 7.0), 900, "#B9A2E0", tamanho=5.0, mira=(0.0, 0.0, 3.0))
    pessego = material("parede_pessego", "#E9B79A", rough=0.85)
    sala("sala", pessego, -9.0, 10.0, 7.0, 12.0, teto=material("teto_bia", "#F0D5C2", rough=0.8))
    # janela no fundo à direita, cidade roxa e laranja
    caixa("janela_bia_vao", (5.0, 0.6, 5.0), loc=(5.8, 7.0, 6.0), mat=mat_tela("entardecer", "#F2A47A", 1.6), chanfro=0)
    caixa("janela_bia_mold", (5.4, 0.5, 0.3), loc=(5.8, 6.8, 3.4), mat=branco, chanfro=0.04)
    caixa("janela_bia_mold2", (5.4, 0.5, 0.3), loc=(5.8, 6.8, 8.6), mat=branco, chanfro=0.04)
    for sx in (-1, 1):
        caixa(f"janela_bia_lat{sx}", (0.3, 0.5, 5.5), loc=(5.8 + sx * 2.6, 6.8, 6.0), mat=branco, chanfro=0.04)
    caixa("janela_bia_cruz", (0.2, 0.5, 5.0), loc=(5.8, 6.8, 6.0), mat=branco, chanfro=0.02)
    for i, (x, h) in enumerate(((4.0, 2.4), (5.2, 3.4), (6.4, 2.0), (7.4, 2.9))):
        caixa(f"predio_jan{i}", (1.0, 0.2, h), loc=(x, 6.75, 3.5 + h / 2), mat=material("silhueta", "#4A3A68", rough=0.8),
              chanfro=0)
    # cama de lado: Bia senta na beira (colchão em 1,45), mala aberta em cima
    caixa("cama_estrado", (7.8, 6.6, 0.85), loc=(0.6, 2.7, 0.42), mat=madeira, chanfro=0.08)
    caixa("cama_colchao", (7.6, 6.4, 0.6), loc=(0.6, 2.7, 1.15), mat=branco, chanfro=0.2)
    manta = mat_xadrez("manta_xadrez", "#F2B33D", "#F7D888", 1.4)
    caixa("cama_manta", (7.9, 5.6, 0.16), loc=(0.6, 2.2, 1.44), mat=manta, chanfro=0.08)
    caixa("cama_cabeceira", (0.4, 6.6, 3.2), loc=(-3.5, 2.7, 1.6), mat=madeira, chanfro=0.1)
    for i, c in enumerate(("#B48BE0", "#F4F1EC")):
        caixa(f"almofada{i}", (1.0, 2.2, 1.4), loc=(-2.8 + i * 0.6, 3.0 + i * 1.6, 2.1), mat=material(f"almofada_{c}", c,
                                                                                                    rough=0.85),
              chanfro=0.4, rot=(0, -18, 0))
    caixa("criado", (1.8, 1.8, 2.4), loc=(-5.2, 3.0, 1.2), mat=madeira, chanfro=0.06)
    cilindro("abajur_pe", 0.12, 1.4, loc=(-5.2, 3.0, 3.1), mat=material("abajur_pe", "#D9A93A", metal=0.7, rough=0.3))
    cilindro("abajur_cupula", 0.8, 1.0, loc=(-5.2, 3.0, 4.2), mat=material("abajur", "#FFE6B8", emit="#FFD999",
                                                                          emit_k=2.0, rough=0.6), r2=0.5)
    luz("luz_abajur", "POINT", (-5.2, 3.0, 4.0), 450, "#FFC98A", raio=0.4)
    caixa("prateleira_bia", (3.2, 1.0, 0.16), loc=(-4.0, 6.4, 7.6), mat=madeira, chanfro=0.03)
    for i, c in enumerate(("#3DAA4F", "#F2665A", "#6FA3D8")):
        caixa(f"livro_b{i}", (0.4, 0.8, 1.1), loc=(-5.0 + i * 0.45, 6.3, 8.25), mat=material(f"livro_{c}", c),
              chanfro=0.04)
    vaso("vaso_bia", (-2.8, 6.3, 7.68), 0.6, "#F08BB4", 9)
    caixa("tapete_bia", (6.0, 3.6, 0.06), loc=(0.5, -2.6, 0.03), mat=material("tapete_bia", "#C9A6D8", rough=0.95,
                                                                            relevo=0.3, relevo_escala=30), chanfro=0.02)
    return dict(chao=0.0)


# ------------------------------------------------------------------------------------------------ sala da avó
def sala_avo(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#5A3A2A"), (1.0, "#2E1E16")], 0.35)
    luz("luz_chave", "AREA", (-2.0, -12.0, 9.0), 1700, "#FFE2C0", tamanho=9.0, mira=(0.0, 0.5, 3.5))
    luz("luz_recorte", "AREA", (6.0, 6.0, 9.0), 500, "#FFC890", tamanho=4.0, mira=(0.0, 0.5, 4.0))
    piso = mat_tijolo("taco_avo", "#8A5A38", "#7A4E30", "#4E3220", escala=0.22, largura=3.0, altura=0.35, rough=0.5,
                      junta=0.012, relevo=0.15)
    chao_interno("chao", piso, -20, 20, -24, 10)
    papel = mat_florido("papel_avo", "#F1DDC8", "#D9708A", "#7FA866", 1.5)
    sala("sala", papel, -8.5, 9.0, 5.5, 12.0, teto=material("teto_avo", "#E8D6BE", rough=0.8))
    madeira = material("madeira_avo", "#6E4228", rough=0.45)
    caixa("rodape_avo", (17.5, 0.25, 0.6), loc=(0.25, 5.4, 0.3), mat=madeira, chanfro=0.03)
    caixa("sanca_avo", (17.5, 0.4, 0.4), loc=(0.25, 5.3, 11.4), mat=madeira, chanfro=0.03)
    tapete = mat_ruido("tapete_avo", "#8E2A2A", "#B8453A", escala=1.6, rough=0.95, relevo=0.2, c3="#D9A04A")
    caixa("tapete_avo", (9.0, 7.0, 0.07), loc=(0.0, -0.5, 0.035), mat=tapete, chanfro=0.03)
    # banquinho do narrador (assento em 0,9)
    cilindro("banquinho", 0.95, 0.2, loc=(0, -0.2, 0.8), mat=madeira, segs=24, chanfro=0.06)
    for a in (90, 210, 330):
        cilindro(f"banquinho_pe{a}", 0.1, 0.75, loc=(0.6 * math.cos(math.radians(a)), -0.2 + 0.6 * math.sin(math.radians(a)),
                                                     0.37), mat=madeira, segs=8)
    # poltrona vermelha, estante, abajur, plantas
    verm = material("poltrona", "#A8323A", rough=0.75, relevo=0.2, relevo_escala=30)
    caixa("poltrona_assento", (3.2, 3.0, 1.2), loc=(-5.6, 1.8, 1.3), mat=verm, chanfro=0.35)
    caixa("poltrona_encosto", (3.2, 0.9, 3.2), loc=(-5.6, 3.2, 3.0), mat=verm, chanfro=0.4)
    for sx in (-1, 1):
        caixa(f"poltrona_braco{sx}", (0.7, 3.0, 1.6), loc=(-5.6 + sx * 1.6, 1.8, 2.1), mat=verm, chanfro=0.3)
    caixa("estante_avo", (3.6, 1.2, 7.0), loc=(6.6, 4.6, 3.5), mat=madeira, chanfro=0.06)
    rnd = random.Random(12)
    for zi, z in enumerate((1.4, 3.6, 5.8)):
        for k in range(6):
            c = rnd.choice(("#7A2E2E", "#2E4A6A", "#5A6E3A", "#8E6A3A", "#4A3A5E"))
            h = rnd.uniform(1.1, 1.6)
            caixa(f"livro_avo{zi}{k}", (0.42, 0.9, h), loc=(5.2 + k * 0.52, 4.0, z + h / 2), mat=material(f"livro_{c}", c),
                  chanfro=0.04)
    caixa("mesinha_avo", (2.4, 2.0, 2.6), loc=(6.2, 0.6, 1.3), mat=madeira, chanfro=0.06)
    caixa("toalhinha", (2.6, 2.2, 0.05), loc=(6.2, 0.6, 2.62), mat=material("renda", "#F6EFE4", rough=0.9), chanfro=0.02)
    cilindro("abajur_avo_pe", 0.3, 1.6, loc=(6.2, 0.9, 3.4), mat=material("bronze_avo", "#8E6A3A", metal=0.6, rough=0.35),
             segs=16)
    cilindro("abajur_avo", 1.0, 1.0, loc=(6.2, 0.9, 4.6), mat=material("abajur_avo", "#F2B05A", emit="#FFB050",
                                                                       emit_k=2.4, rough=0.6), r2=0.55)
    luz("luz_abajur_avo", "POINT", (6.2, 0.9, 4.3), 380, "#FFB870", raio=0.4)
    verde = material("folha_avo", "#4F8E45", rough=0.7, relevo=0.2)
    for i in range(16):
        esfera(f"trep_avo{i}", 0.4, loc=(-8.1 + 0.25 * (i % 2), -2.0 + i * 0.45, 10.5 - 0.5 * abs(math.sin(i * 0.8)) - (i % 3) * 0.4),
               mat=verde, escala=(0.7, 1.1, 1.2), segs=(10, 6))
    vaso("vaso_avo", (-7.0, 4.4, 0.0), 1.5, "#F26D8F", 4)
    # velas (chama treme: animada em anima)
    cera = material("cera", "#F6EBD2", rough=0.5)
    chama_m = mat_tela("chama", "#FFB347", 9.0)
    velas = []
    for i, (x, y, z, h) in enumerate(((-2.6, -3.0, 0.0, 1.2), (-3.4, -2.2, 0.0, 0.8), (2.8, -3.2, 0.0, 1.0),
                                      (5.6, 0.2, 2.65, 0.9), (6.8, 1.0, 2.65, 0.6), (3.6, -2.4, 0.0, 0.6))):
        cilindro(f"vela{i}", 0.22, h, loc=(x, y, z + h / 2), mat=cera, segs=16, chanfro=0.04)
        ch = sem_sombra(esfera(f"chama{i}", 0.12, loc=(x, y, z + h + 0.16), mat=chama_m, escala=(1, 1, 1.8),
                               segs=(10, 6)))
        lz = luz(f"luz_vela{i}", "POINT", (x, y, z + h + 0.3), 90.0, "#FFA040", raio=0.1, sombra=(i < 3))
        velas.append((lz, 90.0, ch))

    def anima(cfg, fa, fb):
        qs = list(range(fa + 1, fb + 2))
        for i, (lz, e0, ch) in enumerate(velas):
            assar(lz.data, "energy", 0, qs, [e0 * (1 + 0.3 * C.fbm((q - 1) / FPS * 6.0, 700 + i, 2)) for q in qs])
            assar_vec(ch, "scale", qs, [(1.0, 1.0, 1.8 * (1 + 0.22 * C.fbm((q - 1) / FPS * 7.5, 720 + i, 2)))
                                        for q in qs])
    return dict(chao=0.0, anima=anima)


# ------------------------------------------------------------------------------------------------ mudança (lembrança)
def caminhao(nome, loc, rot_z=0.0):
    """Caminhão de mudança com o baú aberto para -Y local (caixas dentro e rampa)."""
    raiz = vazio(nome, loc, rot=(0, 0, rot_z))
    bau = material("bau", "#F2F0EA", rough=0.5)
    faixa = material("bau_faixa", "#3F6FB0", rough=0.4)
    cabine = material("cabine", "#D8443A", rough=0.3, coat=0.5)
    vidro = material("vidro_carro", "#1F2B38", rough=0.06, spec=0.9)
    pneu = material("pneu", "#1C1C1E", rough=0.75)
    calota = material("calota", "#C4C8CD", rough=0.3, metal=0.8)
    W, L, H, z0 = 4.6, 9.0, 5.2, 1.3
    caixa(f"{nome}_piso", (W, L, 0.3), loc=(0, L / 2, z0), mat=bau, chanfro=0.05, parent=raiz)
    caixa(f"{nome}_teto", (W, L, 0.3), loc=(0, L / 2, z0 + H), mat=bau, chanfro=0.08, parent=raiz)
    for sx in (-1, 1):
        caixa(f"{nome}_lado{sx}", (0.3, L, H), loc=(sx * (W / 2 - 0.15), L / 2, z0 + H / 2), mat=bau, chanfro=0.06,
              parent=raiz)
        caixa(f"{nome}_faixa{sx}", (0.34, L - 0.4, 0.6), loc=(sx * (W / 2 - 0.15), L / 2, z0 + 1.2), mat=faixa,
              chanfro=0.04, parent=raiz)
    caixa(f"{nome}_fundo", (W, 0.3, H), loc=(0, L - 0.15, z0 + H / 2), mat=bau, chanfro=0.06, parent=raiz)
    caixa(f"{nome}_dentro", (W - 0.7, 0.1, H - 0.6), loc=(0, L - 0.35, z0 + H / 2),
          mat=material("bau_dentro", "#BDB6A8", rough=0.8), chanfro=0, parent=raiz)
    caixa(f"{nome}_cabine", (W - 0.2, 3.6, 3.8), loc=(0, L + 1.9, 2.9), mat=cabine, chanfro=0.4, parent=raiz)
    caixa(f"{nome}_parabrisa", (W - 0.8, 0.2, 1.5), loc=(0, L + 3.72, 3.6), mat=vidro, chanfro=0.05, parent=raiz)
    for i, (wy, sx) in enumerate(((1.5, -1), (1.5, 1), (L + 2.2, -1), (L + 2.2, 1))):
        r = cilindro(f"{nome}_roda{i}", 0.75, 0.6, loc=(sx * (W / 2 - 0.1), wy, 0.75), mat=pneu, chanfro=0.12,
                     rot=(0, 90, 0), parent=raiz)
        cilindro(f"{nome}_calota{i}", 0.38, 0.65, mat=calota, parent=r, segs=20, chanfro=0.04)
    caixa(f"{nome}_rampa", (2.4, 3.6, 0.12), loc=(0, -1.6, z0 / 2 + 0.05), mat=material("rampa", "#8E9399", rough=0.4,
                                                                                         metal=0.5),
          chanfro=0.03, parent=raiz, rot=(-20, 0, 0))
    for i, (x, y, z, s) in enumerate(((-1.0, 2.0, 0, 1.4), (0.9, 2.4, 0, 1.6), (-0.9, 3.5, 1.4, 1.2),
                                      (0.8, 4.2, 1.6, 1.3), (0.0, 6.0, 0, 2.0), (-1.1, 7.0, 0, 1.5))):
        r = caixa_papelao(f"{nome}_cx{i}", (x, y, z0 + 0.15 + z), (s, s * 0.9, s * 0.85), 6 * i)
        r.parent = raiz
    return raiz


def mudanca(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#FFE0B0"), (0.3, "#F6C890"), (0.85, "#7FAEE0")], 1.15)
    sol(4.4, (60, 0, -42), "#FFD49A", 4.0)
    luz("luz_recorte", "AREA", (10.0, 14.0, 10.0), 1200, "#FFC070", tamanho=8.0, mira=(0.0, 0.0, 3.0))
    grama = mat_ruido("grama_mud", "#6CB04A", "#8CCB60", escala=0.35, rough=0.9, relevo=0.2)
    caixa("chao", (400, 400, 0.4), loc=(0, 0, -0.45), mat=grama, chanfro=0)
    calcada = mat_tijolo("calcada_mud", "#DED6C8", "#D2C9B9", "#B5AB9A", escala=0.35, largura=0.5, altura=0.5,
                         rough=0.7, junta=0.025, relevo=0.12)
    caixa("calcada", (120, 7.0, 0.5), loc=(0, -0.5, -0.25), mat=calcada, chanfro=0)
    caixa("caminho_casa", (3.0, 6.0, 0.5), loc=(-3.0, 6.0, -0.25), mat=calcada, chanfro=0)
    casa_simples("casa_bia", (-3.0, 13.0, -0.25), 0, "#EDE3C8", "#B5473A", w=12.0, d=8.0, h=7.0, porta="#3F6FB0",
                 luz_janela=0.4)
    for i, (x, c) in enumerate(((-16.0, ("#6FA3D8", "#59616E")), (20.0, ("#E99AB0", "#8E4A3A")))):
        casa_simples(f"casa_viz{i}", (x, 15.0, -0.25), 0, c[0], c[1])
    caminhao("caminhao", (8.6, 5.2, -0.25), 0)
    for i, (x, y, s, r) in enumerate(((4.6, 2.2, 1.3, 8), (5.4, 3.4, 1.1, -12), (4.9, 2.4 + 0.0, 0.9, 20))):
        caixa_papelao(f"caixa_chao{i}", (x, y, 0.0 if i < 2 else 1.1), (s, s * 0.9, s * 0.85), r)
    cerca("cerca_mud_e", -30.0, -6.0, 3.6, 1.8)
    cerca("cerca_mud_d", 0.0, 4.0, 3.6, 1.8)
    arvore("arvore_mud", (-11.0, 7.0, -0.25), 1.6, 3)
    arvore("arvore_mud2", (16.0, 10.0, -0.25), 1.3, 5)
    for i, (x, y) in enumerate(((-7.5, 4.8), (1.6, 4.8), (-13.0, 4.6))):
        arbusto(f"hortensia{i}", (x, y, -0.25), 1.0, "#F2A1C8", 20 + i)
    vaso("vaso_mud", (-5.0, -3.2, 0.0), 1.0, "#F2A1C8", 6)
    morros(5, 110.0)
    for i, (x, y, z, k) in enumerate(((-30, 90, 30, 2.4), (34, 100, 36, 2.8))):
        nuvem_ceu(f"nuvem_ceu_mud{i}", (x, y, z), k, i + 4)
    return dict(chao=0.0)


# ------------------------------------------------------------------------------------------------ estúdio de TV
def tv(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#16233F"), (1.0, "#0B1222")], 0.35)
    luz("luz_chave", "AREA", (-6.0, -10.0, 9.0), 2600, "#FFF2E4", tamanho=7.0, mira=(-1.5, 0.0, 4.5))
    luz("luz_preench", "AREA", (6.0, -10.0, 7.0), 900, "#DCE8FF", tamanho=7.0, mira=(0.0, 1.0, 4.0))
    luz("luz_recorte", "AREA", (-3.0, 8.0, 10.0), 1200, "#7FB0FF", tamanho=5.0, mira=(-1.6, 0.0, 4.5))
    piso = material("piso_tv", "#22314F", rough=0.12, spec=0.7)
    chao_interno("chao", piso, -24, 24, -24, 16)
    cilindro("piso_circulo", 5.5, 0.04, loc=(-0.5, 0.5, 0.02), mat=material("piso_tv2", "#2F4570", rough=0.15), segs=64)
    # fundo: cidade azul brilhando
    caixa("painel_cidade", (44, 0.3, 20), loc=(0, 14.0, 9.0), mat=mat_tela("painel_cidade", "#2C67C0", 1.3), chanfro=0)
    rnd = random.Random(21)
    for i in range(14):
        x = -21 + i * 3.2 + rnd.uniform(-0.6, 0.6)
        h = rnd.uniform(5, 14)
        caixa(f"predio_tv{i}", (2.6, 0.4, h), loc=(x, 13.6, h / 2), mat=material("predio_tv", "#13244A", rough=0.7),
              chanfro=0.04)
        for k in range(int(h / 1.6)):
            sem_sombra(caixa(f"janela_tv{i}_{k}", (0.5, 0.1, 0.4), loc=(x + rnd.choice((-0.6, 0.0, 0.6)), 13.35,
                                                                         1.0 + k * 1.6),
                             mat=mat_tela("janela_tv", "#FFD47A", 2.0), chanfro=0))
    # mapa do tempo
    caixa("mapa_moldura", (8.8, 0.4, 5.8), loc=(2.6, 4.8, 4.6), mat=material("moldura_tv", "#1A2236", rough=0.4),
          chanfro=0.12)
    caixa("mapa_mar", (8.3, 0.1, 5.3), loc=(2.6, 4.56, 4.6), mat=mat_tela("mar_mapa", "#2F7FDB", 1.3), chanfro=0.02)
    terra = mat_tela("terra_mapa", "#5BC85C", 1.1)
    terra2 = mat_tela("terra_mapa2", "#7ED36A", 1.0)
    for i, (x, z, sx, sz, m) in enumerate(((1.0, 4.4, 1.7, 1.5, terra), (2.8, 5.5, 2.0, 1.4, terra),
                                           (4.3, 3.7, 1.4, 1.2, terra), (3.7, 4.6, 1.2, 1.0, terra2),
                                           (0.4, 3.4, 1.0, 0.8, terra2), (5.4, 5.6, 0.9, 0.8, terra))):
        esfera(f"terra{i}", 1.0, loc=(x, 4.47, z), mat=m, escala=(sx, 0.05, sz), segs=(24, 12))
    amarelo = mat_tela("sol_mapa", "#FFD23F", 2.6)
    for j, (x, z) in enumerate(((1.0, 5.7), (4.6, 3.6))):
        cilindro(f"sol_mapa{j}", 0.42, 0.06, loc=(x, 4.36, z), mat=amarelo, rot=(90, 0, 0), segs=24)
        for k in range(8):
            a = math.radians(45 * k)
            caixa(f"raio_mapa{j}_{k}", (0.1, 0.05, 0.3), loc=(x + 0.68 * math.sin(a), 4.36, z + 0.68 * math.cos(a)),
                  mat=amarelo, chanfro=0, rot=(0, math.degrees(a), 0))
    branco = mat_tela("nuvem_mapa", "#FFFFFF", 1.6)
    gota = mat_tela("gota_mapa", "#9FD8FF", 1.6)
    for j, (x, z) in enumerate(((3.2, 6.0), (0.6, 3.6), (5.8, 4.6))):
        for k, (dx, dz, r) in enumerate(((-0.3, 0, 0.34), (0.1, 0.18, 0.42), (0.45, 0.0, 0.3))):
            esfera(f"nuvem_mapa{j}_{k}", r, loc=(x + dx, 4.34, z + dz), mat=branco, escala=(1, 0.2, 0.85), segs=(16, 8))
        if j < 2:
            for k in range(3):
                caixa(f"gota_mapa{j}_{k}", (0.07, 0.05, 0.24), loc=(x - 0.3 + 0.3 * k, 4.34, z - 0.5), mat=gota,
                      chanfro=0, rot=(0, 15, 0))
    letreiro("titulo_tempo", "TEMPO", (2.6, 4.35, 6.85), 0.5, mat_tela("letra_tempo", "#FFFFFF", 1.2))
    # refletores de estúdio
    metal = material("trelica", "#2A2E36", rough=0.4, metal=0.7)
    cilindro("trelica", 0.15, 20.0, loc=(0, 2.0, 11.5), mat=metal, rot=(0, 90, 0), segs=10)
    for i, x in enumerate((-6.0, 3.5)):
        r = vazio(f"refletor{i}", (x, 2.0, 10.6), rot=(-25, 0, 0))
        caixa(f"refletor{i}_corpo", (2.4, 0.9, 1.6), mat=metal, chanfro=0.12, parent=r)
        caixa(f"refletor{i}_luz", (2.1, 0.1, 1.3), loc=(0, -0.46, 0), mat=mat_tela("refletor", "#FFFFFF", 8.0),
              chanfro=0.02, parent=r)
    return dict(chao=0.0)


# ------------------------------------------------------------------------------------------------ rodoviária
PALETAS_RODO = {
    "tempestade": dict(ceu=["#4D586A", "#333B4A", "#1D222C"], forca=0.75, sol=0.7, sol_cor="#B8C6DC", luzes=1.0),
    "tarde_chuva": dict(ceu=["#9A8E9E", "#6A6378", "#3E3C50"], forca=0.85, sol=1.2, sol_cor="#E0C4B0", luzes=1.0),
    "sol": dict(ceu=["#E6F3FB", "#A3D0F3", "#4C90DC"], forca=1.2, sol=4.4, sol_cor="#FFF0D8", luzes=0.15),
    "tarde": dict(ceu=["#FFD39A", "#F59F72", "#7E6CB4"], forca=1.05, sol=3.4, sol_cor="#FFB27A", luzes=0.9),
}


def relogio_poste(nome, loc):
    """Relógio redondo num poste (mostrador virado para -Y em z+7,6). Devolve o pivô do ponteiro dos minutos."""
    x, y, z = loc
    bronze = material("bronze", "#5E412A", rough=0.35, metal=0.7)
    ouro = material("ouro_relogio", "#C9A03A", rough=0.3, metal=0.9)
    face = material("mostrador", "#F4EBD8", rough=0.6, emit="#FFF6E0", emit_k=0.3)
    preto = material("ponteiro", "#1A1A1C", rough=0.4)
    cilindro(f"{nome}_base", 0.95, 0.8, loc=(x, y, z + 0.4), mat=bronze, segs=24, chanfro=0.1)
    cilindro(f"{nome}_anel", 0.55, 0.35, loc=(x, y, z + 1.0), mat=ouro, segs=24, chanfro=0.08)
    cilindro(f"{nome}_coluna", 0.34, 5.0, loc=(x, y, z + 3.4), mat=bronze, segs=20)
    cilindro(f"{nome}_anel2", 0.5, 0.3, loc=(x, y, z + 5.0), mat=ouro, segs=24, chanfro=0.08)
    zc = z + 7.6
    cilindro(f"{nome}_aro", 2.35, 0.62, loc=(x, y, zc), mat=bronze, rot=(90, 0, 0), segs=56, chanfro=0.14)
    cilindro(f"{nome}_mostrador", 2.02, 0.64, loc=(x, y, zc), mat=face, rot=(90, 0, 0), segs=56)
    for h in range(12):
        a = math.radians(h * 30)
        forte = h % 3 == 0
        caixa(f"{nome}_marca{h}", (0.15 if forte else 0.08, 0.05, 0.45 if forte else 0.3),
              loc=(x + 1.68 * math.sin(a), y - 0.34, zc + 1.68 * math.cos(a)), mat=preto, chanfro=0,
              rot=(0, math.degrees(a), 0))
    pm = vazio(f"{nome}_min", (x, y - 0.38, zc))
    caixa(f"{nome}_min_barra", (0.11, 0.04, 1.75), loc=(0, 0, 0.72), mat=preto, chanfro=0.02, parent=pm)
    ph = vazio(f"{nome}_hora", (x, y - 0.36, zc), rot=(0, 180, 0))
    caixa(f"{nome}_hora_barra", (0.17, 0.04, 1.15), loc=(0, 0, 0.48), mat=preto, chanfro=0.02, parent=ph)
    esfera(f"{nome}_eixo", 0.13, loc=(x, y - 0.42, zc), mat=ouro)
    esfera(f"{nome}_topo", 0.4, loc=(x, y, zc + 2.65), mat=ouro)
    cilindro(f"{nome}_ponta", 0.12, 0.6, loc=(x, y, zc + 3.1), mat=ouro, segs=12)
    return pm


def rodoviaria(texturas: dict, clima: str = "tempestade", arco: bool = False, relogio: bool = False,
               banco_frente: bool = False, **kw) -> dict:
    p = PALETAS_RODO[clima]
    w = ceu(list(zip((0.0, 0.3, 0.8), p["ceu"], strict=False)), p["forca"])
    nt = w.node_tree
    ramp = next(n for n in nt.nodes if n.type == "VALTORGB")
    bg = nt.nodes["Background"]
    s = sol(p["sol"], (74, 0, 160) if clima == "tarde" else (52, 0, -34), p["sol_cor"],
            8.0 if clima in ("tempestade", "tarde_chuva") else 3.0)
    luz("luz_chave", "AREA", (-5.0, -15.0, 10.0), 1500 if clima == "sol" else 2400, "#F2E8DC", tamanho=10.0,
        mira=(0.5, 1.0, 3.5))
    oy = 10.0 if relogio else 0.0
    molhado = clima != "tarde"
    piso = mat_tijolo(f"piso_rodo_{molhado}", "#B9B4AC", "#ACA79F", "#8E8981", escala=0.3, largura=0.5, altura=0.5,
                      rough=0.1 if molhado else 0.5, junta=0.02, relevo=0.1)
    caixa("plataforma", (140, 34 + oy, 0.5), loc=(0, -13 + oy / 2 + 0.0, -0.25), mat=piso, chanfro=0)
    asfalto = mat_ruido("asfalto_rodo", "#3A3D42", "#50535A", escala=0.6, rough=0.08 if molhado else 0.5, spec=0.5,
                        faixa=(0.3, 0.7), relevo=0.12)
    caixa("pista", (140, 13, 0.5), loc=(0, 10.5 + oy, -0.25), mat=asfalto, chanfro=0)
    caixa("faixa_tatil", (140, 0.5, 0.03), loc=(0, 3.7 + oy, 0.0), mat=material("tatil", "#F2C230", rough=0.6),
          chanfro=0)
    grama = mat_ruido("grama_rodo", "#5FAE45", "#7DC058", escala=0.35, rough=0.9, relevo=0.2)
    caixa("grama_fundo", (400, 300, 0.4), loc=(0, 167 + oy, -0.45), mat=grama, chanfro=0)
    # cobertura: à esquerda (ou em cima do banco, no fim de tarde)
    cx0, cx1 = (-8.0, 8.0) if banco_frente else (-30.0, -6.0)
    madeira = material("madeira_rodo", "#7A4E2E", rough=0.5)
    metal = material("metal_rodo", "#3A3F46", rough=0.4, metal=0.6)
    xs = [cx0, cx1] if banco_frente else [cx0 + k * 8.0 for k in range(int((cx1 - cx0) / 8) + 1)]
    luzes = []
    for x in xs:
        for yy in (-3.5 + oy, 2.8 + oy):
            cilindro(f"pilar{x}_{yy}", 0.22, 8.8, loc=(x, yy, 4.4), mat=metal, segs=14)
    caixa("telhado_rodo", (cx1 - cx0 + 3.0, 8.6, 0.35), loc=((cx0 + cx1) / 2, -0.35 + oy, 9.15), mat=madeira,
          chanfro=0.06, rot=(-4, 0, 0))
    for x in xs:
        caixa(f"viga{x}", (0.3, 8.2, 0.5), loc=(x, -0.35 + oy, 8.7), mat=madeira, chanfro=0.05)
        lamp = material("lanterna_rodo", "#FFF1D0", emit="#FFCF80", emit_k=5.0, rough=0.3)
        caixa(f"lanterna{x}", (0.6, 0.6, 0.8), loc=(x, -0.4 + oy, 7.6), mat=lamp, chanfro=0.1)
        cilindro(f"lanterna_fio{x}", 0.03, 0.7, loc=(x, -0.4 + oy, 8.3), mat=metal, segs=6)
        lz = luz(f"luz_lanterna{x}", "POINT", (x, -0.4 + oy, 7.3), 160.0, "#FFC878", raio=0.3)
        luzes.append((lz, 160.0))
        lz.data.energy = 160.0 * p["luzes"]
    if banco_frente:
        banco("banco_frente", (0.0, 0.0, 0.0), 0, raso=True)
    if relogio:  # o senhor espera no banco atrás do relógio
        for i, x in enumerate((-6.4, -16.0, -25.0)):
            banco(f"banco_rodo{i}", (x, -1.0 + oy, 0.0), 0, raso=True)
    elif not banco_frente:
        for i, x in enumerate(xs[:-1]):
            banco(f"banco_rodo{i}", (x + 4.0, -1.0 + oy, 0.0), 0)
    for i, (x, y) in enumerate(((-4.5, -5.0), (9.0, -5.5), (-32.0, -5.0))):
        vaso(f"vaso_rodo{i}", (x, y + oy, 0.0), 1.3, ("#F26D8F", "#F08BB4", "#F7D23A")[i], 30 + i)
    cilindro("lixeira", 0.5, 1.6, loc=(-7.4, -4.0 + oy, 0.8), mat=material("lixeira", "#3DAA4F", rough=0.4), segs=16)
    # ônibus: parado na plataforma, ou indo embora lá atrás (fim de tarde)
    if banco_frente:
        bus, rodas = onibus("onibus", (-6.0, 9.5, 0.0), 0)
    else:
        bus, rodas = onibus("onibus", (6.0, 6.5 + oy, 0.0), 0)
    for i, (x, y) in enumerate(((-34.0, 13.0), (24.0, 12.0))):
        lzp = poste_luz(f"poste_rodo{i}", (x, y + oy, 0.0), 7.0, acesa=clima != "sol", energia=200)
        if lzp is not None:
            luzes.append((lzp, 200.0))
    # fundo: casas, árvores, morros
    for i, x in enumerate((-44.0, -30.0, -16.0, -2.0, 12.0, 26.0, 40.0)):
        p2, t2 = CORES_CASAS[i % len(CORES_CASAS)]
        casa_simples(f"casa_rodo{i}", (x, 30.0 + oy + (i % 2) * 2.0, -0.25), 0, p2, t2,
                     luz_janela=1.0 if clima != "sol" else 0.25)
    for i, x in enumerate((-37.0, -9.0, 19.0, 33.0)):
        arvore(f"arvore_rodo{i}", (x, 22.0 + oy, -0.25), 1.4, i + 2)
    morros(7, 120.0 + oy)
    if clima == "sol":
        for i, (x, y, z, k) in enumerate(((-30, 90, 32, 2.4), (30, 100, 40, 3.0))):
            nuvem_ceu(f"nuvem_ceu_rodo{i}", (x, y, z), k, i + 7)
    m_arco = arco_iris("arco_iris", (40.0, 140.0, -15.0), 75.0, 9.0) if arco else None
    ponteiro = relogio_poste("relogio", (0.0, 0.0, 0.0)) if relogio else None

    def anima(cfg, fa, fb):
        qs = list(range(fa + 1, fb + 2))
        if cfg.get("relogio") and ponteiro is not None:
            t0, a0 = PL.at(cfg["relogio"][0]), cfg["relogio"][1]
            vals = []
            for q in qs:
                t = (q - 1) / FPS
                a = a0 if t < t0 else a0 * (1 - C.mola(t - t0, 3.2, 0.32))
                vals.append(math.radians(a))
            assar(ponteiro, "rotation_euler", 1, qs, vals)
        if cfg.get("onibus_sai"):
            t0, dur, dist = cfg["onibus_sai"]
            xb = bus.location.x
            xs_b, giros = [], []
            for q in qs:
                t = (q - 1) / FPS
                d = dist * C.PRESETS["in_cubic"](C.clamp((t - t0) / dur))
                xs_b.append(xb + d)
                giros.append(-d / 0.78)
            assar(bus, "location", 0, qs, xs_b)
            for r in rodas:
                assar(r, "rotation_euler", 1, qs, giros)

    clima_info = dict(ramp=ramp, bg=bg, sol=s, luzes=luzes, paletas=PALETAS_RODO)
    return dict(chao=0.0, clima=clima_info, arco=m_arco, onibus=bus, anima=anima)


CENARIOS = {"praca": praca, "padaria": padaria, "rua": rua, "escritorio": escritorio, "cinema": cinema,
            "dentista": dentista, "quarto": quarto, "sala_avo": sala_avo, "mudanca": mudanca, "tv": tv,
            "rodoviaria": rodoviaria}
