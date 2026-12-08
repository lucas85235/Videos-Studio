"""Boneco de bloco estilo R6: cabeça cilíndrica arredondada, tronco, 2 braços e 2 pernas com pivô na junta.
Frente para -Y. O rosto é um adesivo projetado de frente na cabeça (imagem parada ou sequência por quadro).

Pivôs (vazios) que a animação gira: corpo (pulo, agacha), pescoco, ombro_d/e, quadril_d/e. Lado direito do
boneco = -X (ele olha para a câmera em -Y)."""
from __future__ import annotations

import math
import random

import bpy
from b3d import caixa, cilindro, cor, esfera, material, vazio

CAB_R, CAB_H = 0.62, 1.22  # cabeça
PESCOCO_Z = 4.0
CABECA_DZ = 0.66  # centro da cabeça acima do pescoço


def material_rosto(nome: str, pele: str, imagem: str, quadros: int | None = None, largura: float = 1.22,
                   altura: float = 1.22, dz: float = -0.04) -> bpy.types.Material:
    """Pele + adesivo projetado ao longo de -Y no espaço da cabeça; só a frente recebe (máscara pela normal)."""
    m = bpy.data.materials.new(nome)
    m.use_nodes = True
    nt = m.node_tree
    N, L = nt.nodes, nt.links
    b = N["Principled BSDF"]
    b.inputs["Roughness"].default_value = 0.42
    b.inputs["Specular IOR Level"].default_value = 0.42
    tc = N.new("ShaderNodeTexCoord")
    sep = N.new("ShaderNodeSeparateXYZ")
    L.new(tc.outputs["Object"], sep.inputs[0])
    mu = N.new("ShaderNodeMath")
    mu.operation = "MULTIPLY_ADD"
    mu.inputs[1].default_value = 1.0 / largura
    mu.inputs[2].default_value = 0.5
    L.new(sep.outputs["X"], mu.inputs[0])
    mv = N.new("ShaderNodeMath")
    mv.operation = "MULTIPLY_ADD"
    mv.inputs[1].default_value = 1.0 / altura
    mv.inputs[2].default_value = 0.5 - dz / altura
    L.new(sep.outputs["Z"], mv.inputs[0])
    comb = N.new("ShaderNodeCombineXYZ")
    L.new(mu.outputs[0], comb.inputs[0])
    L.new(mv.outputs[0], comb.inputs[1])
    tex = N.new("ShaderNodeTexImage")
    tex.extension = "CLIP"
    tex.interpolation = "Cubic"
    img = bpy.data.images.load(imagem)
    img.alpha_mode = "STRAIGHT"
    if quadros:
        img.source = "SEQUENCE"
    tex.image = img
    if quadros:
        iu = tex.image_user
        iu.frame_start = 1
        iu.frame_offset = 0
        iu.frame_duration = quadros
        iu.use_auto_refresh = True
        iu.use_cyclic = False
    L.new(comb.outputs[0], tex.inputs["Vector"])
    geo = N.new("ShaderNodeNewGeometry")
    vt = N.new("ShaderNodeVectorTransform")
    vt.vector_type = "NORMAL"
    vt.convert_from = "WORLD"
    vt.convert_to = "OBJECT"
    L.new(geo.outputs["Normal"], vt.inputs[0])
    sep2 = N.new("ShaderNodeSeparateXYZ")
    L.new(vt.outputs[0], sep2.inputs[0])
    mr = N.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = -0.05
    mr.inputs["From Max"].default_value = -0.30
    mr.clamp = True
    L.new(sep2.outputs["Y"], mr.inputs["Value"])
    mul = N.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    L.new(tex.outputs["Alpha"], mul.inputs[0])
    L.new(mr.outputs["Result"], mul.inputs[1])
    mix = N.new("ShaderNodeMixRGB")
    mix.inputs["Color1"].default_value = cor(pele)
    L.new(mul.outputs[0], mix.inputs["Fac"])
    L.new(tex.outputs["Color"], mix.inputs["Color2"])
    L.new(mix.outputs["Color"], b.inputs["Base Color"])
    return m


def _escuro(h: str, k: float = 0.78) -> str:
    h = h.lstrip("#")
    return "".join(f"{int(int(h[i:i + 2], 16) * k):02x}" for i in (0, 2, 4))


def material_listras(nome: str, c1: str, c2: str, escala: float = 1.5, eixo: str = "Z", rough: float = 0.62):
    """Listras pela coordenada do objeto (camiseta listrada, balde de pipoca, toldo)."""
    m = material(nome, c1, rough=rough, spec=0.3, relevo=0.1, relevo_escala=60)
    nt = m.node_tree
    if any(n.type == "SEPXYZ" for n in nt.nodes):
        return m
    N, L = nt.nodes, nt.links
    tc = N.new("ShaderNodeTexCoord")
    sp = N.new("ShaderNodeSeparateXYZ")
    L.new(tc.outputs["Object"], sp.inputs[0])
    mu = N.new("ShaderNodeMath")
    mu.operation = "MULTIPLY"
    mu.inputs[1].default_value = escala
    L.new(sp.outputs[eixo], mu.inputs[0])
    fr = N.new("ShaderNodeMath")
    fr.operation = "FRACT"
    L.new(mu.outputs[0], fr.inputs[0])
    gt = N.new("ShaderNodeMath")
    gt.operation = "GREATER_THAN"
    gt.inputs[1].default_value = 0.5
    L.new(fr.outputs[0], gt.inputs[0])
    mix = N.new("ShaderNodeMixRGB")
    mix.inputs["Color1"].default_value = cor(c1)
    mix.inputs["Color2"].default_value = cor(c2)
    L.new(gt.outputs[0], mix.inputs["Fac"])
    L.new(mix.outputs[0], N["Principled BSDF"].inputs["Base Color"])
    return m


def _casca(nome, r, loc, m, cabeca, escala, corta, espessura=0.12):
    ob = esfera(nome, r, loc=loc, mat=m, parent=cabeca, escala=escala, segs=(48, 24), corta=corta)
    sol = ob.modifiers.new("espessura", "SOLIDIFY")  # casca com volume, senão parece capacete
    sol.thickness = espessura
    sol.offset = -1.0
    return ob


def cabelo(nome: str, tipo: str, hexcor: str, cabeca, semente: int = 1):
    if tipo == "capuz":  # capuz de capa de chuva: plástico brilhante
        m = material(f"{nome}_cabelo", hexcor, rough=0.22, spec=0.6, coat=0.7)
    else:
        m = material(f"{nome}_cabelo", hexcor, rough=0.55, spec=0.3, relevo=0.25, relevo_escala=18)
    rnd = random.Random(semente)
    if tipo in ("trancas", "trancas_curtas", "curto", "topete"):
        esfera(f"{nome}_cap", 0.70, loc=(0, 0.06, 0.39), mat=m, parent=cabeca, escala=(1.0, 1.0, 0.58))
        esfera(f"{nome}_nuca", 0.69, loc=(0, 0.21, 0.02), mat=m, parent=cabeca, escala=(1.0, 0.72, 0.9))
    if tipo in ("trancas", "trancas_curtas"):
        # repartido no meio, preso para trás, duas tranças caindo na frente dos ombros (laço amarelo na ponta)
        comp = 2.05 if tipo == "trancas" else 1.25
        laco = material("laco_amarelo", "#F5C518", rough=0.4)
        risca = material(f"{nome}_risca", _escuro(hexcor, 0.6), rough=0.6)
        caixa(f"{nome}_risca", (0.05, 0.5, 0.05), loc=(0, -0.28, 0.79), mat=risca, chanfro=0.0, parent=cabeca,
              rot=(-30, 0, 0))
        for sx in (-1, 1):
            n = 8
            for i in range(n):
                u = i / (n - 1)
                z = -0.05 - u * comp
                x = sx * (0.66 + 0.06 * u)
                y = -0.05 - 0.5 * min(1.0, u * 2.2)
                r = 0.2 * (1 - 0.25 * u)
                esfera(f"{nome}_tranca{sx}_{i}", r, loc=(x, y, z), mat=m, parent=cabeca, escala=(1.0, 0.9, 1.3),
                       segs=(14, 8), rot=(0, 0, 25 * (1 if i % 2 else -1)))
            cilindro(f"{nome}_laco{sx}", 0.12, 0.13, loc=(x, y, z - 0.22), mat=laco, parent=cabeca, segs=12,
                     chanfro=0.03)
            esfera(f"{nome}_ponta{sx}", 0.11, loc=(x, y, z - 0.38), mat=m, parent=cabeca, escala=(1, 1, 1.5),
                   segs=(10, 6))
    elif tipo == "curto":
        caixa(f"{nome}_franja", (1.15, 0.36, 0.3), loc=(0.08, -0.44, 0.64), mat=m, chanfro=0.13, parent=cabeca,
              rot=(12, 0, -6))
    elif tipo == "topete":
        caixa(f"{nome}_topete", (1.05, 0.62, 0.5), loc=(0.0, -0.3, 0.78), mat=m, chanfro=0.22, parent=cabeca,
              rot=(-14, 0, 0))
    elif tipo == "longo":  # cabelo comprido solto até os ombros
        _casca(f"{nome}_longo", 0.80, (0, 0.08, -0.05), m, cabeca, (1.05, 1.0, 1.42),
               lambda co: (co.y < -0.22 and co.z < 0.36) or co.z < -1.02)
    elif tipo == "capuz":
        _casca(f"{nome}_capuz", 0.86, (0, 0.05, 0.1), m, cabeca, (1.06, 1.05, 1.02),
               lambda co: (co.y < -0.32 and -0.72 < co.z < 0.42) or co.z < -0.76, 0.1)
    if tipo in ("baguncado", "coque"):
        esfera(f"{nome}_cap", 0.73, loc=(0, 0.05, 0.42), mat=m, parent=cabeca, escala=(1.0, 0.99, 0.56))
        esfera(f"{nome}_nuca", 0.70, loc=(0, 0.22, 0.02), mat=m, parent=cabeca, escala=(1.0, 0.74, 0.92))
    if tipo == "baguncado":
        # mechas grossas, todas varridas para o mesmo lado (bagunça com direção, como nas fichas do Codex)
        lado = 1 if semente % 2 else -1
        tufos = [  # (base, rotação, comprimento): franja em topete, topo varrido, nuca para trás
            ((-0.36, -0.40, 0.68), (38, 8 * lado, -14 * lado), 0.52),
            ((0.00, -0.44, 0.70), (42, 10 * lado, -12 * lado), 0.56),
            ((0.36, -0.40, 0.68), (36, 12 * lado, -10 * lado), 0.50),
            ((-0.30, -0.04, 0.80), (14, 16 * lado, -16 * lado), 0.46),
            ((0.06, -0.06, 0.82), (18, 20 * lado, -14 * lado), 0.50),
            ((0.40, 0.02, 0.76), (10, 30 * lado, -10 * lado), 0.42),
            ((-0.24, 0.40, 0.68), (-42, 10 * lado, 0), 0.42),
            ((0.24, 0.40, 0.68), (-44, 16 * lado, 0), 0.40),
            ((-0.62 * lado, 0.0, 0.45), (6, -58 * lado, 0), 0.34),
        ]
        for i, (loc, rot, comp) in enumerate(tufos):
            rot = (rot[0] + rnd.uniform(-5, 5), rot[1] + rnd.uniform(-5, 5), rot[2] + rnd.uniform(-6, 6))
            caixa(f"{nome}_tufo{i}", (0.46, 0.34, comp * 1.1), loc=loc, mat=m, chanfro=0.12, parent=cabeca, rot=rot,
                  origem=(0, 0, comp * 0.55 - 0.14), afina=(1.38, 1.32))
    elif tipo == "chanel":
        ob = esfera(f"{nome}_chanel", 0.80, loc=(0, 0.05, 0.10), mat=m, parent=cabeca, escala=(1.04, 1.0, 0.95),
                    segs=(48, 24), corta=lambda co: (co.y < -0.20 and co.z < 0.27) or co.z < -0.58)
        sol = ob.modifiers.new("espessura", "SOLIDIFY")  # casca com volume, senão parece capacete
        sol.thickness = 0.12
        sol.offset = -1.0
    elif tipo == "coque":
        esfera(f"{nome}_coque", 0.36, loc=(0, 0.16, 1.02), mat=m, parent=cabeca, escala=(1.0, 1.0, 0.88))


def boneco(nome: str, spec: dict, rosto: str, quadros: int | None = None) -> dict:
    """Monta o boneco e devolve os pivôs. spec: pele, cabelo=(tipo, cor), tronco, calca, sapato, manga
    ('curta'|'longa'), manga_cor, extras (lista), escala, brilho (roupa de plástico), listras=(c1, c2), sola."""
    pele_hex = spec["pele"]
    pele = material(f"{nome}_pele", pele_hex, rough=0.42, spec=0.42)
    if spec.get("listras"):
        roupa = material_listras(f"{nome}_roupa", *spec["listras"], escala=1.5)
        manga_m = material_listras(f"{nome}_manga", *spec["listras"], escala=1.5)
    elif spec.get("brilho"):
        roupa = material(f"{nome}_roupa", spec["tronco"], rough=0.22, spec=0.6, coat=0.7)
        manga_m = roupa
    else:
        roupa = material(f"{nome}_roupa", spec["tronco"], rough=0.62, spec=0.3, relevo=0.12, relevo_escala=60)
        manga_m = material(f"{nome}_manga", spec.get("manga_cor", spec["tronco"]), rough=0.62, spec=0.3,
                           relevo=0.12, relevo_escala=60)
    extras = spec.get("extras", [])
    perna_hex = spec["calca"]
    calca = material(f"{nome}_calca", perna_hex, rough=0.62, spec=0.3, relevo=0.1, relevo_escala=60)
    sapato = material(f"{nome}_sapato", spec["sapato"], rough=0.4, spec=0.5)

    raiz = vazio(nome)
    s = spec.get("escala", 1.0)
    raiz.scale = (s, s, s)
    corpo = vazio(f"{nome}_corpo", parent=raiz)
    caixa(f"{nome}_tronco", (2.0, 1.0, 2.0), loc=(0, 0, 3.0), mat=roupa, chanfro=0.14, parent=corpo)
    pescoco = vazio(f"{nome}_pescoco", (0, 0, PESCOCO_Z), parent=corpo)
    face = material_rosto(f"{nome}_rosto", pele_hex, rosto, quadros)
    cabeca = cilindro(f"{nome}_cabeca", CAB_R, CAB_H, loc=(0, 0, CABECA_DZ), mat=face, chanfro=0.27, segs=48,
                      parent=pescoco)
    cabelo(nome, spec["cabelo"][0], spec["cabelo"][1], cabeca, semente=sum(map(ord, nome)))

    piv = {}
    bermuda = "bermuda" in extras
    for lado, sx in (("d", -1), ("e", 1)):
        o = vazio(f"{nome}_ombro_{lado}", (1.5 * sx, 0, 3.8), parent=corpo)
        if spec.get("manga", "curta") == "curta":
            caixa(f"{nome}_manga_{lado}", (1.0, 1.0, 0.85), loc=(0, 0, -0.225), mat=manga_m, chanfro=0.12, parent=o)
            caixa(f"{nome}_mao_{lado}", (0.97, 0.97, 1.15), loc=(0, 0, -1.225), mat=pele, chanfro=0.14, parent=o)
        else:
            caixa(f"{nome}_manga_{lado}", (1.0, 1.0, 1.55), loc=(0, 0, -0.575), mat=manga_m, chanfro=0.12, parent=o)
            caixa(f"{nome}_mao_{lado}", (0.97, 0.97, 0.47), loc=(0, 0, -1.565), mat=pele, chanfro=0.14, parent=o)
        mao = vazio(f"{nome}_mao_{lado}_ponto", (0, -0.1, -1.72), parent=o)
        q = vazio(f"{nome}_quadril_{lado}", (0.5 * sx, 0, 2.0), parent=corpo)
        jo = vazio(f"{nome}_joelho_{lado}", (0, 0, -1.0), parent=q)
        if bermuda:  # bermuda até o joelho, canela de fora
            caixa(f"{nome}_perna_{lado}", (1.0, 1.02, 1.05), loc=(0, 0, -0.5), mat=calca, chanfro=0.12, parent=q)
            caixa(f"{nome}_canela_{lado}", (0.9, 0.9, 1.05), loc=(0, 0, -1.45), mat=pele, chanfro=0.12, parent=q)
        elif spec.get("joelho"):  # coxa e canela separadas: sentado, a canela desce e o pé fica para baixo
            caixa(f"{nome}_perna_{lado}", (0.99, 1.0, 1.0), loc=(0, 0, -0.5), mat=calca, chanfro=0.12, parent=q)
            caixa(f"{nome}_canela_{lado}", (0.97, 0.98, 1.5), loc=(0, 0, -0.25), mat=calca, chanfro=0.12, parent=jo)
        else:
            caixa(f"{nome}_perna_{lado}", (0.99, 1.0, 2.0), loc=(0, 0, -1.0), mat=calca, chanfro=0.12, parent=q)
        piv[f"joelho_{lado}"] = jo
        piv[f"ombro_{lado}"] = o
        piv[f"quadril_{lado}"] = q
        piv[f"mao_{lado}"] = mao

    escuro = material(f"{nome}_roupa_escura", _escuro(spec["tronco"]), rough=0.6, spec=0.3)
    branco = material("branco_camisa", "#F3F1EC", rough=0.55, spec=0.3)
    chapeu = None
    for ex in extras:
        tipo, _, arg = ex.partition(":")
        if tipo == "gola_polo":
            for sx in (-1, 1):
                caixa(f"{nome}_gola{sx}", (0.62, 0.16, 0.30), loc=(0.34 * sx, -0.47, 3.93), mat=escuro, chanfro=0.06,
                      parent=corpo, rot=(25, 0, -18 * sx))
            caixa(f"{nome}_vista", (0.24, 0.06, 0.62), loc=(0, -0.51, 3.62), mat=escuro, chanfro=0.03, parent=corpo)
            for i, z in enumerate((3.78, 3.52)):
                cilindro(f"{nome}_botao{i}", 0.07, 0.05, loc=(0, -0.545, z), mat=branco, parent=corpo, rot=(90, 0, 0),
                         segs=16)
        elif tipo == "camisa_v":
            caixa(f"{nome}_camisa", (0.72, 0.05, 0.95), loc=(0, -0.51, 3.5), mat=branco, chanfro=0.02, parent=corpo,
                  afina=(0.25, 1.0))
        elif tipo == "gravata":
            gm = material(f"{nome}_gravata", arg or "#D42330", rough=0.45, spec=0.4)
            caixa(f"{nome}_no", (0.26, 0.12, 0.22), loc=(0, -0.56, 3.86), mat=gm, chanfro=0.05, parent=corpo)
            caixa(f"{nome}_gravata", (0.30, 0.07, 1.25), loc=(0, -0.56, 3.12), mat=gm, chanfro=0.03, parent=corpo,
                  afina=(1.35, 1.0))
        elif tipo == "lapela":
            for sx in (-1, 1):
                caixa(f"{nome}_lapela{sx}", (0.36, 0.06, 1.25), loc=(0.42 * sx, -0.52, 3.4), mat=escuro, chanfro=0.03,
                      parent=corpo, rot=(0, 14 * sx, 0))
        elif tipo == "avental":
            am = material(f"{nome}_avental", arg or "#1D1D20", rough=0.55, spec=0.3, relevo=0.1)
            caixa(f"{nome}_avental", (1.78, 0.08, 2.75), loc=(0, -0.55, 2.72), mat=am, chanfro=0.04, parent=corpo)
            caixa(f"{nome}_bolso", (1.0, 0.05, 0.42), loc=(0, -0.6, 2.05), mat=am, chanfro=0.03, parent=corpo)
        elif tipo == "blusa_aberta":
            caixa(f"{nome}_blusa", (0.56, 0.05, 1.95), loc=(0, -0.51, 3.0), mat=branco, chanfro=0.02, parent=corpo)
        elif tipo == "jaqueta":  # jaqueta aberta sobre camiseta branca, gola virada
            caixa(f"{nome}_camiseta", (0.74, 0.05, 1.95), loc=(0, -0.51, 3.0), mat=branco, chanfro=0.02, parent=corpo)
            for sx in (-1, 1):
                caixa(f"{nome}_gola_jaq{sx}", (0.4, 0.1, 0.95), loc=(0.45 * sx, -0.53, 3.55), mat=escuro, chanfro=0.04,
                      parent=corpo, rot=(0, 16 * sx, 0))
                caixa(f"{nome}_bolso_jaq{sx}", (0.5, 0.06, 0.4), loc=(0.6 * sx, -0.52, 2.45), mat=escuro, chanfro=0.03,
                      parent=corpo)
        elif tipo == "saia":  # sem cor ("saia", como o diretor pede): a da calça
            sm = material(f"{nome}_saia", arg or spec["calca"], rough=0.6, spec=0.3, relevo=0.1)
            caixa(f"{nome}_saia", (2.1, 1.12, 1.35), loc=(0, 0, 1.55), mat=sm, chanfro=0.12, parent=corpo,
                  afina=(1.14, 1.16))
        elif tipo == "vestido":  # saia comprida, até a canela
            sm = material(f"{nome}_vestido", arg or spec["tronco"], rough=0.6, spec=0.3, relevo=0.1)
            caixa(f"{nome}_vestido", (2.1, 1.12, 1.8), loc=(0, 0, 1.25), mat=sm, chanfro=0.12, parent=corpo,
                  afina=(1.2, 1.22))
        elif tipo == "moletom":  # capuz caído nas costas, bolso canguru, barra e cordões
            cm = material(f"{nome}_moletom_det", _escuro(spec["tronco"], 0.9), rough=0.7, spec=0.25, relevo=0.12,
                          relevo_escala=60)
            caixa(f"{nome}_capuz", (1.6, 0.62, 0.66), loc=(0, 0.6, 3.92), mat=cm, chanfro=0.27, parent=corpo,
                  rot=(-14, 0, 0))
            caixa(f"{nome}_gola_mol", (1.25, 0.24, 0.2), loc=(0, -0.36, 4.03), mat=cm, chanfro=0.09, parent=corpo)
            caixa(f"{nome}_bolso", (1.3, 0.07, 0.62), loc=(0, -0.52, 2.55), mat=cm, chanfro=0.05, parent=corpo,
                  afina=(1.12, 1.0))
            caixa(f"{nome}_barra", (2.04, 1.04, 0.2), loc=(0, 0, 2.1), mat=cm, chanfro=0.08, parent=corpo)
            for lado in ("d", "e"):
                if spec.get("manga", "curta") == "longa":
                    caixa(f"{nome}_punho_{lado}", (1.03, 1.03, 0.16), loc=(0, 0, -1.28), mat=cm, chanfro=0.06,
                          parent=piv[f"ombro_{lado}"])
            cord = material("cordao_branco", "#F4F2EE", rough=0.6)
            for sx in (-1, 1):
                cilindro(f"{nome}_cordao{sx}", 0.035, 0.72, loc=(0.2 * sx, -0.535, 3.62), mat=cord, parent=corpo,
                         segs=8)
                cilindro(f"{nome}_ponteira{sx}", 0.05, 0.12, loc=(0.2 * sx, -0.54, 3.22), mat=cord, parent=corpo,
                         segs=8)
        elif tipo == "toalha":  # toalha branca de listra azul no pescoço
            tm = material("toalha_branca", "#F6F6F2", rough=0.95, relevo=0.35, relevo_escala=45)
            az = material("toalha_listra", "#4F86C6", rough=0.9)
            caixa(f"{nome}_toalha_nuca", (1.95, 0.6, 0.42), loc=(0, 0.1, 4.12), mat=tm, chanfro=0.18, parent=corpo)
            for sx in (-1, 1):
                caixa(f"{nome}_toalha{sx}", (0.56, 0.2, 1.5), loc=(0.55 * sx, -0.6, 3.42), mat=tm, chanfro=0.08,
                      parent=corpo, rot=(0, 4 * sx, 0))
                for k, z in enumerate((2.93, 3.07)):
                    caixa(f"{nome}_toalha_l{sx}{k}", (0.58, 0.22, 0.05), loc=(0.55 * sx - 0.004 * sx * (z - 3.4), -0.6, z),
                          mat=az, chanfro=0.0, parent=corpo, rot=(0, 4 * sx, 0))
        elif tipo == "chapeu_palha":  # chapelão de palha com fita e laço; vazio próprio para poder tirar
            palha = material("palha", "#E2C07F", rough=0.85, relevo=0.55, relevo_escala=120)
            fita = material(f"fita_{arg or 'amarela'}", arg or "#F5C518", rough=0.45)
            chapeu = vazio(f"{nome}_chapeu", (0, 0, 0), parent=cabeca)
            cilindro(f"{nome}_aba", 1.5, 0.07, loc=(0, 0, 0.74), mat=palha, parent=chapeu, segs=56, chanfro=0.03)
            cilindro(f"{nome}_aba_borda", 1.5, 0.05, loc=(0, 0, 0.7), mat=palha, parent=chapeu, segs=56, r2=1.42)
            cilindro(f"{nome}_copa", 0.74, 0.62, loc=(0, 0, 1.08), mat=palha, parent=chapeu, segs=40, chanfro=0.2,
                     r2=0.66)
            cilindro(f"{nome}_fita", 0.765, 0.2, loc=(0, 0, 0.88), mat=fita, parent=chapeu, segs=40)
            for s2 in (-1, 1):
                caixa(f"{nome}_lacinho{s2}", (0.4, 0.12, 0.26), loc=(0.8, -0.1 + 0.24 * s2, 0.95), mat=fita,
                      chanfro=0.08, parent=chapeu, rot=(0, 0, 90 + 28 * s2))
            esfera(f"{nome}_no_laco", 0.12, loc=(0.8, -0.1, 0.93), mat=fita, parent=chapeu, segs=(12, 8))
        elif tipo == "chapeu_chef":
            bm_ = material("chef_branco", "#FAFAF7", rough=0.8, relevo=0.2, relevo_escala=20)
            cilindro(f"{nome}_chef_faixa", 0.7, 0.46, loc=(0, 0, 0.8), mat=bm_, parent=cabeca, segs=32, chanfro=0.05)
            esfera(f"{nome}_chef_topo", 0.84, loc=(0, 0, 1.28), mat=bm_, parent=cabeca, escala=(1.0, 1.0, 0.7),
                   segs=(32, 16))
        elif tipo == "mascara":
            mm = material("mascara", "#9FD3E6", rough=0.7)
            caixa(f"{nome}_mascara", (1.0, 0.14, 0.52), loc=(0, -0.6, -0.28), mat=mm, chanfro=0.08, parent=cabeca)
        elif tipo == "galochas":
            gm = material(f"{nome}_galocha", arg or "#F5C518", rough=0.25, spec=0.6, coat=0.6)
            sola = material("sola_escura", "#3A3533", rough=0.6)
            for lado in ("d", "e"):
                pe, dz = (piv[f"joelho_{lado}"], 1.0) if spec.get("joelho") else (piv[f"quadril_{lado}"], 0.0)
                caixa(f"{nome}_galocha_{lado}", (1.12, 1.2, 1.25), loc=(0, -0.06, -1.38 + dz), mat=gm, chanfro=0.12,
                      parent=pe, afina=(1.0, 1.04))
                caixa(f"{nome}_sola_{lado}", (1.14, 1.24, 0.12), loc=(0, -0.06, -1.95 + dz), mat=sola, chanfro=0.04,
                      parent=pe)
    if not any(e.startswith("galochas") for e in extras):
        sola_hex = spec.get("sola")
        sola_m = material(f"sola_{sola_hex}", sola_hex, rough=0.5) if sola_hex else None
        for lado in ("d", "e"):
            pe, dz = (piv[f"joelho_{lado}"], 1.0) if spec.get("joelho") else (piv[f"quadril_{lado}"], 0.0)
            caixa(f"{nome}_sapato_{lado}", (1.03, 1.32, 0.42), loc=(0, -0.14, (-1.78 if sola_m else -1.8) + dz),
                  mat=sapato, chanfro=0.12, parent=pe)
            if sola_m:  # tênis: sola grossa clara
                caixa(f"{nome}_sola_{lado}", (1.07, 1.38, 0.16), loc=(0, -0.15, -1.95 + dz), mat=sola_m, chanfro=0.06,
                      parent=pe)
    return dict(raiz=raiz, corpo=corpo, pescoco=pescoco, cabeca=cabeca, escala=s, chapeu=chapeu, **piv)


def altura_cabeca(escala: float = 1.0) -> float:
    """Centro da cabeça acima dos pés."""
    return (PESCOCO_Z + CABECA_DZ) * escala


def topo_cabelo(escala: float = 1.0) -> float:
    return (PESCOCO_Z + CABECA_DZ + 1.05) * escala


def rad(v) -> tuple:
    return tuple(math.radians(a) for a in v)
