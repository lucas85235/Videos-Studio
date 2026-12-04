"""Cenários do protótipo 3D feitos de peças simples, no espírito do Roblox: casa com varanda, salão de
cabeleireiro e pátio de carros usados. Cada função monta o cenário, a luz e o céu, e devolve dados úteis."""
from __future__ import annotations

import math
import random

import bpy
from b3d import caixa, cilindro, colecao, cor, esfera, malha, material, vazio
from mathutils import Vector

FONTE = "C:/Windows/Fonts/BRLNSDB.TTF"


# ------------------------------------------------------------------------------------------------ luz e céu
def ceu(paradas, forca: float = 1.0):
    """Gradiente do horizonte (0) ao zênite (1). paradas = [(posição, '#hex'), ...]."""
    w = bpy.data.worlds.new("ceu")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sp = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Generated"], sp.inputs[0])
    cr = nt.nodes.new("ShaderNodeValToRGB")
    els = cr.color_ramp.elements
    els[0].position, els[0].color = paradas[0][0], cor(paradas[0][1])
    els[1].position, els[1].color = paradas[-1][0], cor(paradas[-1][1])
    for pos, h in paradas[1:-1]:
        els.new(pos).color = cor(h)
    nt.links.new(sp.outputs["Z"], cr.inputs[0])
    bg = nt.nodes["Background"]
    nt.links.new(cr.outputs[0], bg.inputs[0])
    bg.inputs[1].default_value = forca
    return w


def sol(energia: float, rot, cor_hex: str = "#FFF1DC", angulo: float = 3.0):
    d = bpy.data.lights.new("sol", "SUN")
    d.energy = energia
    d.angle = math.radians(angulo)
    d.color = cor(cor_hex)[:3]
    o = bpy.data.objects.new("sol", d)
    colecao().objects.link(o)
    o.rotation_euler = [math.radians(a) for a in rot]
    return o


def luz(nome: str, tipo: str, loc, energia: float, cor_hex: str = "#FFFFFF", tamanho: float = 1.0, mira=None,
        raio: float = 0.1, sombra: bool = True):
    d = bpy.data.lights.new(nome, tipo)
    d.energy = energia
    d.color = cor(cor_hex)[:3]
    d.use_shadow = sombra
    if tipo == "AREA":
        d.size = tamanho
    else:
        d.shadow_soft_size = raio
    o = bpy.data.objects.new(nome, d)
    colecao().objects.link(o)
    o.location = loc
    if mira is not None:
        o.rotation_euler = (Vector(mira) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    return o


# ------------------------------------------------------------------------------------------------ materiais com textura
def _coords(nt, plano: str = "XY", escala=(1.0, 1.0, 1.0)):
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    if plano == "XZ":
        mp.inputs["Rotation"].default_value = (math.radians(90), 0, 0)
    mp.inputs["Scale"].default_value = escala
    return mp.outputs["Vector"]


def mat_ruido(nome, c1, c2, escala=0.5, rough=0.8, spec=0.3, faixa=(0.35, 0.65), relevo=0.0, c3=None,
              metal=0.0):
    """Cor que varia entre c1 e c2 (e c3) por ruído em coordenadas do objeto (grama, asfalto, ferrugem)."""
    if nome in bpy.data.materials:
        return bpy.data.materials[nome]
    m = material(nome, c1, rough=rough, spec=spec, metal=metal)
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    tex = nt.nodes.new("ShaderNodeTexNoise")
    tex.inputs["Scale"].default_value = escala
    tex.inputs["Detail"].default_value = 6.0
    nt.links.new(_coords(nt), tex.inputs["Vector"])
    cr = nt.nodes.new("ShaderNodeValToRGB")
    e = cr.color_ramp.elements
    e[0].position, e[0].color = faixa[0], cor(c1)
    e[1].position, e[1].color = faixa[1], cor(c2)
    if c3:
        e.new(faixa[1] + 0.12).color = cor(c3)
    nt.links.new(tex.outputs["Fac"], cr.inputs[0])
    nt.links.new(cr.outputs[0], b.inputs["Base Color"])
    if relevo:
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = relevo
        nt.links.new(tex.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    return m


def mat_tijolo(nome, c1, c2, argamassa, escala=1.0, largura=0.5, altura=0.25, rough=0.7, plano="XY",
               junta=0.02, relevo=0.25):
    """Ladrilho, taco de madeira: textura de tijolo do Blender em coordenadas do objeto."""
    m = material(nome, c1, rough=rough, spec=0.3)
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    br = nt.nodes.new("ShaderNodeTexBrick")
    br.inputs["Color1"].default_value = cor(c1)
    br.inputs["Color2"].default_value = cor(c2)
    br.inputs["Mortar"].default_value = cor(argamassa)
    br.inputs["Scale"].default_value = escala
    br.inputs["Mortar Size"].default_value = junta
    br.inputs["Brick Width"].default_value = largura
    br.inputs["Row Height"].default_value = altura
    nt.links.new(_coords(nt, plano), br.inputs["Vector"])
    nt.links.new(br.outputs["Color"], b.inputs["Base Color"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = relevo
    bump.invert = True
    nt.links.new(br.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    return m


def mat_tabua(nome, base, escala=1.6, rough=0.6):
    """Tábuas horizontais (fachada de madeira pintada): faixas em Z com sulco."""
    m = material(nome, base, rough=rough, spec=0.3)
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    wv = nt.nodes.new("ShaderNodeTexWave")
    wv.wave_type = "BANDS"
    wv.bands_direction = "Z"
    wv.wave_profile = "SAW"
    wv.inputs["Scale"].default_value = escala
    nt.links.new(_coords(nt), wv.inputs["Vector"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.35
    nt.links.new(wv.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    return m


def mat_imagem(nome, caminho, rough=0.8, relevo=0.3, recorte=True):
    m = bpy.data.materials.new(nome)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = rough
    b.inputs["Specular IOR Level"].default_value = 0.2
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(caminho)
    tex.image.alpha_mode = "STRAIGHT"
    nt.links.new(tex.outputs["Color"], b.inputs["Base Color"])
    if recorte:
        nt.links.new(tex.outputs["Alpha"], b.inputs["Alpha"])
    if relevo:
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = relevo
        bump.inputs["Distance"].default_value = 0.03
        nt.links.new(tex.outputs["Color"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    return m


# ------------------------------------------------------------------------------------------------ peças
def arvore(nome, loc, k=1.0, semente=0):
    rnd = random.Random(semente)
    tronco = material("tronco", "#7A5030", rough=0.8, relevo=0.3)
    folhas = [material(f"folha{i}", h, rough=0.75, relevo=0.2, relevo_escala=8)
              for i, h in enumerate(("#3E9B45", "#4FB054", "#2F8A3E"))]
    x, y, z = loc
    caixa(f"{nome}_tronco", (0.9 * k, 0.9 * k, 4.4 * k), loc=(x, y, z + 2.2 * k), mat=tronco, chanfro=0.12)
    copas = [(0, 0, 5.2, 3.8), (-1.3, 0.4, 4.5, 2.7), (1.35, -0.3, 4.7, 2.9), (0.2, 0.6, 6.8, 2.7),
             (-0.4, -0.9, 5.9, 2.2)]
    for i, (dx, dy, dz, s) in enumerate(copas):
        caixa(f"{nome}_copa{i}", (s * k, s * k, s * k * 0.92), loc=(x + dx * k, y + dy * k, z + dz * k),
              mat=folhas[i % 3], chanfro=0.42 * k, rot=(rnd.uniform(-6, 6), rnd.uniform(-6, 6), rnd.uniform(-25, 25)))


def arbusto(nome, loc, k=1.0, flores="#F08BB4", semente=0):
    rnd = random.Random(semente)
    verde = material("arbusto", "#3F9F48", rough=0.8, relevo=0.3, relevo_escala=10)
    flor = material(f"flor_{flores}", flores, rough=0.6)
    x, y, z = loc
    for i in range(5):
        r = rnd.uniform(0.65, 0.95) * k
        esfera(f"{nome}_b{i}", r, loc=(x + rnd.uniform(-0.9, 0.9) * k, y + rnd.uniform(-0.5, 0.5) * k, z + r * 0.75),
               mat=verde, escala=(1, 1, 0.85), segs=(20, 12))
    if flores:
        for i in range(12):
            a = rnd.uniform(0, 2 * math.pi)
            rr = rnd.uniform(0.2, 1.0) * k
            esfera(f"{nome}_f{i}", 0.16 * k, loc=(x + math.cos(a) * rr, y + math.sin(a) * rr * 0.6 - 0.3 * k,
                                                 z + rnd.uniform(1.0, 1.5) * k), mat=flor, segs=(12, 8))


def vaso(nome, loc, k=1.0, flores="#F08BB4", semente=0):
    terra = material("terracota", "#C2653A", rough=0.7)
    x, y, z = loc
    cilindro(f"{nome}_vaso", 0.34 * k, 0.62 * k, loc=(x, y, z + 0.31 * k), mat=terra, r2=0.46 * k, chanfro=0.05,
             segs=24)
    arbusto(f"{nome}_planta", (x, y, z + 0.45 * k), 0.55 * k, flores, semente)


def nuvem_ceu(nome, loc, k=1.0, semente=0):
    rnd = random.Random(semente)
    branco = material("nuvem_ceu", "#FFFFFF", rough=1.0, emit="#FFFFFF", emit_k=0.35)
    x, y, z = loc
    for i in range(6):
        r = rnd.uniform(1.0, 1.8) * k
        esfera(f"{nome}_{i}", r, loc=(x + (i - 2.5) * 1.3 * k, y + rnd.uniform(-0.5, 0.5) * k, z + rnd.uniform(0, 0.8) * k),
               mat=branco, segs=(16, 10), escala=(1.1, 1, 0.8))


def cerca(nome, x0, x1, y, h=2.0, cor_hex="#F4F2EE"):
    m = material(f"cerca_{cor_hex}", cor_hex, rough=0.6)
    n = int(abs(x1 - x0) / 0.6)
    for i in range(n + 1):
        x = x0 + (x1 - x0) * i / n
        caixa(f"{nome}_{i}", (0.34, 0.12, h), loc=(x, y, h / 2), mat=m, chanfro=0.05)
    for z in (0.6, 1.5):
        caixa(f"{nome}_trilho{z}", (abs(x1 - x0), 0.1, 0.18), loc=((x0 + x1) / 2, y + 0.1, z), mat=m, chanfro=0.03)


def carro(nome, loc, rot_z, pintura, enferrujado=False, semente=0):
    raiz = vazio(nome, loc, rot=(0, 0, rot_z))
    if enferrujado:
        pint = mat_ruido("ferrugem", "#C9B58C", "#8E4A25", escala=0.9, rough=0.85, faixa=(0.42, 0.56), c3="#5C2E16",
                         relevo=0.25)
    else:
        pint = material(f"pintura_{pintura}", pintura, rough=0.22, spec=0.55, coat=0.8)
    vidro = material("vidro_carro", "#1F2B38", rough=0.06, spec=0.9)
    pneu = material("pneu", "#1C1C1E", rough=0.75)
    calota = material("calota", "#C4C8CD", rough=0.3, metal=0.8)
    farol = material("farol", "#FFF6D0", emit="#FFF1C0", emit_k=0.5, rough=0.2)
    cinza = material("parachoque", "#8E9399", rough=0.5)
    escuro = material("grade", "#2A2C30", rough=0.6)
    caixa(f"{nome}_base", (6.0, 3.0, 1.25), loc=(0, 0, 1.2), mat=pint, chanfro=0.38, parent=raiz)
    caixa(f"{nome}_cabine", (3.3, 2.7, 1.15), loc=(0.35, 0, 2.3), mat=vidro, chanfro=0.25, parent=raiz)
    caixa(f"{nome}_teto", (3.2, 2.78, 0.24), loc=(0.4, 0, 2.9), mat=pint, chanfro=0.1, parent=raiz)
    for sx in (-1, 1):
        for sy in (-1, 1):
            caixa(f"{nome}_coluna{sx}{sy}", (0.22, 0.2, 1.15), loc=(0.35 + 1.55 * sx, 1.3 * sy, 2.3), mat=pint,
                  chanfro=0.06, parent=raiz)
    rodas = []
    for i, (wx, wy) in enumerate(((-1.9, -1.45), (-1.9, 1.45), (2.0, -1.45), (2.0, 1.45))):
        r = cilindro(f"{nome}_roda{i}", 0.64, 0.52, loc=(wx, wy, 0.64), mat=pneu, chanfro=0.12, rot=(90, 0, 0),
                     parent=raiz)
        cilindro(f"{nome}_calota{i}", 0.32, 0.56, loc=(0, 0, 0), mat=calota, parent=r, segs=20, chanfro=0.04)
        rodas.append(r)
    for sy in (-1, 1):
        caixa(f"{nome}_farol{sy}", (0.14, 0.62, 0.34), loc=(-3.0, 0.95 * sy, 1.38), mat=farol, chanfro=0.06,
              parent=raiz)
    for sx in (-1, 1):
        caixa(f"{nome}_parachoque{sx}", (0.32, 3.05, 0.32), loc=(3.05 * sx, 0, 0.72), mat=cinza, chanfro=0.1,
              parent=raiz)
    caixa(f"{nome}_grade", (0.1, 1.05, 0.38), loc=(-3.02, 0, 1.32), mat=escuro, chanfro=0.03, parent=raiz)
    if enferrujado:
        rodas[0].scale = (1.0, 0.78, 1.0)  # pneu murcho (eixo do cilindro está em Y depois do giro)
        rodas[0].location.z = 0.52
        # vidro trincado em teia: galhos tortos (3 pedaços cada, afinando) + anel ligando os galhos
        rach = material("rachadura", "#D5DDE6", emit="#FFFFFF", emit_k=0.12, rough=0.3)
        rnd = random.Random(semente)
        cy0, cz0 = 0.35, 2.32

        def risco(nm, y0, z0, y1, z1, w):
            ln = math.hypot(y1 - y0, z1 - z0)
            a = math.atan2(z1 - z0, y1 - y0)
            caixa(nm, (0.015, w, ln), loc=(-1.32, (y0 + y1) / 2, (z0 + z1) / 2), mat=rach, chanfro=0.0,
                  parent=raiz, rot=(math.degrees(a) - 90, 0, 0))

        n = 0
        pontas = []
        for i in range(6):
            a = 2 * math.pi * i / 6 + rnd.uniform(-0.4, 0.4)
            y, z = cy0, cz0
            for kk in range(3):
                a += rnd.uniform(-0.5, 0.5)
                ln = rnd.uniform(0.12, 0.26)
                y1 = max(-1.2, min(1.2, y + math.cos(a) * ln))
                z1 = max(1.8, min(2.8, z + math.sin(a) * ln))
                risco(f"{nome}_racha{n}", y, z, y1, z1, 0.03 - 0.007 * kk)
                n += 1
                if kk == 0:
                    pontas.append((y1, z1))
                if kk == 1 and rnd.random() < 0.6:
                    b = a + rnd.choice((-1, 1)) * rnd.uniform(0.6, 1.0)
                    risco(f"{nome}_racha{n}", y1, z1, y1 + math.cos(b) * ln * 0.6, z1 + math.sin(b) * ln * 0.6, 0.014)
                    n += 1
                y, z = y1, z1
        for (ya, za), (yb, zb) in zip(pontas, pontas[1:] + pontas[:1], strict=False):
            risco(f"{nome}_racha{n}", ya, za, yb, zb, 0.014)
            n += 1
    return raiz


def bandeirinhas(nome, p0, p1, curva=1.2, passo=0.9, semente=0):
    """Varal de bandeirinhas entre dois pontos; devolve os objetos das bandeiras (para tremular)."""
    cores = ["#E03A3A", "#F2C230", "#3DAA4F", "#3A6FD8", "#F08A2A", "#8A55C8"]
    mats = [material(f"bandeira_{c}", c, rough=0.6) for c in cores]
    corda = material("corda", "#3A3A3A", rough=0.7)
    p0, p1 = Vector(p0), Vector(p1)
    d = p1 - p0
    n = max(2, int(d.length / passo))
    yaw = math.degrees(math.atan2(d.y, d.x))

    def ponto(t):
        return p0 + d * t - Vector((0, 0, curva * 4 * t * (1 - t)))

    pts = [ponto(i / 24) for i in range(25)]
    for i in range(24):
        a, b = pts[i], pts[i + 1]
        seg = b - a
        mid = (a + b) / 2
        ob = cilindro(f"{nome}_corda{i}", 0.03, seg.length, loc=mid, mat=corda, segs=6)
        ob.rotation_euler = seg.to_track_quat("Z", "Y").to_euler()
    bandeiras = []
    for i in range(n):
        t = (i + 0.5) / n
        c = ponto(t)
        ob = malha(f"{nome}_b{i}", [(-0.34, 0, 0), (0.34, 0, 0), (0, 0, -0.8)], [(0, 1, 2)], loc=c,
                   mat=mats[(i + semente) % len(mats)], rot=(0, 0, yaw))
        bandeiras.append(ob)
    return bandeiras


def letreiro(nome, texto, loc, tamanho, mat, rot=(90, 0, 0)):
    cu = bpy.data.curves.new(nome, "FONT")
    cu.body = texto
    cu.size = tamanho
    cu.extrude = 0.05
    cu.align_x = "CENTER"
    cu.align_y = "CENTER"
    try:
        cu.font = bpy.data.fonts.load(FONTE)
    except Exception:
        pass
    ob = bpy.data.objects.new(nome, cu)
    colecao().objects.link(ob)
    ob.location = loc
    ob.rotation_euler = [math.radians(a) for a in rot]
    cu.materials.append(mat)
    return ob


def sueter(nome, textura, parent, loc):
    """Suéter seguro pelas mãos: placa curvada com a foto do suéter da imagem do Codex (recortada)."""
    m = mat_imagem("sueter", textura, rough=0.9, relevo=0.6)
    w, h, nx, ny = 3.1, 2.5, 12, 10
    verts, uv = [], []
    for j in range(ny + 1):
        for i in range(nx + 1):
            u, v = i / nx, j / ny
            x = (u - 0.5) * w
            verts.append((x, 0.10 * (x / (w / 2)) ** 2 + 0.05 * math.sin(v * math.pi), (v - 1.0) * h))
            uv.append((u, v))
    faces = [(j * (nx + 1) + i, j * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i)
             for j in range(ny) for i in range(nx)]
    return malha(nome, verts, faces, loc=loc, mat=m, parent=parent, suave=True, uv=uv)


# ------------------------------------------------------------------------------------------------ cenários
def casa(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#D7ECFB"), (0.18, "#8FC2F0"), (0.5, "#3D83D6")], 1.15)
    sol(4.2, (50, 0, -38), "#FFEFD6", 3.5)
    grama = mat_ruido("grama", "#5FAE45", "#84C85E", escala=0.35, rough=0.9, relevo=0.2)
    caixa("chao", (160, 160, 0.4), loc=(0, 0, -0.2), mat=grama, chanfro=0)
    piso = mat_tijolo("piso_pedra", "#D8D0C6", "#C9C0B4", "#AFA597", escala=0.42, largura=0.5, altura=0.5,
                      rough=0.75, junta=0.03)
    caixa("piso", (13, 9.6, 0.12), loc=(0.8, 1.4, -0.05), mat=piso, chanfro=0.04)
    # casa
    fachada = mat_tabua("fachada", "#6F95CB", escala=1.5)
    branco = material("branco_casa", "#F3F0EA", rough=0.55)
    caixa("parede", (19, 0.6, 9.0), loc=(1.5, 9.6, 4.5), mat=fachada, chanfro=0.05)
    malha("oitao", [(-8.0, 9.3, 9.0), (11.0, 9.3, 9.0), (1.5, 9.3, 13.0), (-8.0, 9.9, 9.0), (11.0, 9.9, 9.0),
                    (1.5, 9.9, 13.0)], [(0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (1, 4, 5, 2), (2, 5, 3, 0)],
          mat=fachada)
    telhado = material("telhado", "#59616E", rough=0.7, relevo=0.2)
    for s in (-1, 1):
        caixa(f"telhado{s}", (11.2, 6.0, 0.35), loc=(1.5 + s * 4.75, 11.8, 11.05), mat=telhado, chanfro=0.06,
              rot=(0, s * 22.8, 0))
    caixa("varanda", (15, 3.4, 0.9), loc=(1.5, 7.7, 0.45), mat=branco, chanfro=0.06)
    caixa("degrau1", (4.0, 0.8, 0.3), loc=(3.6, 5.6, 0.15), mat=branco, chanfro=0.04)
    caixa("degrau2", (4.0, 0.45, 0.6), loc=(3.6, 5.78, 0.3), mat=branco, chanfro=0.04)
    for x in (-5.6, 1.4, 5.8, 8.6):
        caixa(f"coluna{x}", (0.48, 0.48, 5.2), loc=(x, 6.3, 3.5), mat=branco, chanfro=0.06)
    caixa("forro", (15.6, 3.9, 0.36), loc=(1.5, 7.75, 6.2), mat=branco, chanfro=0.05)
    caixa("telhado_varanda", (15.9, 2.6, 0.26), loc=(1.5, 6.95, 6.75), mat=telhado, chanfro=0.05, rot=(16, 0, 0))
    for x0, x1 in ((-5.6, 1.4), (5.8, 8.6)):
        caixa(f"corrimao{x0}", (x1 - x0, 0.18, 0.2), loc=((x0 + x1) / 2, 6.3, 2.6), mat=branco, chanfro=0.04)
        n = int((x1 - x0) / 0.45)
        for i in range(1, n):
            caixa(f"balaustre{x0}_{i}", (0.12, 0.12, 1.6), loc=(x0 + (x1 - x0) * i / n, 6.3, 1.75), mat=branco,
                  chanfro=0.02)
    madeira = material("porta", "#8B4A2B", rough=0.5, relevo=0.15)
    caixa("porta_moldura", (2.5, 0.3, 4.0), loc=(3.6, 9.28, 2.9), mat=branco, chanfro=0.05)
    caixa("porta", (2.0, 0.3, 3.6), loc=(3.6, 9.18, 2.75), mat=madeira, chanfro=0.05)
    esfera("macaneta", 0.1, loc=(4.2, 9.0, 2.7), mat=material("ouro", "#D9A93A", rough=0.3, metal=0.9))
    vidro = material("vidro_janela", "#BFDDF5", rough=0.08, spec=0.7, emit="#CFE7FA", emit_k=0.25)
    for x in (-2.6, 7.6):
        caixa(f"janela_moldura{x}", (3.0, 0.3, 2.8), loc=(x, 9.28, 3.7), mat=branco, chanfro=0.05)
        caixa(f"janela_vidro{x}", (2.6, 0.3, 2.4), loc=(x, 9.2, 3.7), mat=vidro, chanfro=0.02)
        caixa(f"janela_cruz_v{x}", (0.12, 0.34, 2.4), loc=(x, 9.15, 3.7), mat=branco, chanfro=0.01)
        caixa(f"janela_cruz_h{x}", (2.6, 0.34, 0.12), loc=(x, 9.15, 3.7), mat=branco, chanfro=0.01)
    # plantas, árvores, cerca, nuvens
    vaso("vaso1", (-4.6, 6.6, 0.9), 1.0, "#F08BB4", 1)
    vaso("vaso2", (6.4, 5.4, 0.0), 1.1, "#F26D8F", 2)
    vaso("vaso3", (1.0, 5.3, 0.0), 0.9, "#F7A8C8", 3)
    arbusto("arbusto_fd", (6.2, -4.2, 0), 1.4, "#F08BB4", 4)
    arbusto("arbusto_fe", (-6.8, -2.8, 0), 1.2, "#F7A8C8", 5)
    arbusto("arbusto_v1", (-7.2, 5.6, 0), 1.1, "#F26D8F", 6)
    arbusto("arbusto_v2", (10.2, 5.4, 0), 1.2, "#F08BB4", 7)
    arvore("arvore1", (-12.5, 8.5, 0), 1.35, 1)
    arvore("arvore2", (15.0, 11.0, 0), 1.6, 2)
    arvore("arvore3", (-17.0, 18.0, 0), 1.5, 3)
    arvore("arvore4", (21.0, 3.0, 0), 1.4, 4)
    arvore("arvore5", (-22.0, 2.0, 0), 1.3, 5)
    cerca("cerca_e", -19.0, -8.5, 10.4)
    cerca("cerca_d", 11.5, 22.0, 10.4)
    nuvem_ceu("nuvem_ceu1", (-26, 75, 30), 2.4, 1)
    nuvem_ceu("nuvem_ceu2", (30, 85, 38), 3.0, 2)
    nuvem_ceu("nuvem_ceu3", (4, 95, 46), 2.2, 3)
    return dict(chao=0.0)


def salao(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#C9B9A6"), (1.0, "#8C7D6E")], 0.55)
    sol(2.6, (62, 0, -92), "#FFF0DA", 6.0)  # luz da janela (vem de -X)
    taco = mat_tijolo("taco", "#9A6A43", "#88593A", "#5E3B24", escala=0.22, largura=3.0, altura=0.35, rough=0.55,
                      junta=0.012, relevo=0.15)
    caixa("chao", (34, 30, 0.4), loc=(0, 0, -0.2), mat=taco, chanfro=0)
    parede = material("parede_salao", "#EBD7C1", rough=0.85, relevo=0.08)
    caixa("parede_fundo", (26, 0.5, 11.5), loc=(0, 6.25, 5.75), mat=parede, chanfro=0.02)
    # parede esquerda em 4 pedaços, com o vão da janela (y -2..3, z 2.5..7.9) para o sol entrar
    for i, (dims, loc) in enumerate((((0.5, 22, 2.5), (-8.25, -3.0, 1.25)), ((0.5, 22, 3.6), (-8.25, -3.0, 9.7)),
                                     ((0.5, 12, 5.4), (-8.25, -8.0, 5.2)), ((0.5, 5, 5.4), (-8.25, 5.5, 5.2)))):
        caixa(f"parede_esq{i}", dims, loc=loc, mat=parede, chanfro=0.02)
    caixa("parede_dir", (0.5, 22, 11.5), loc=(10.0, -3.0, 5.75), mat=parede, chanfro=0.02)
    forro = material("forro", "#B88A60", rough=0.6, relevo=0.1)
    caixa("teto", (26, 22, 0.4), loc=(0, -3.0, 11.3), mat=forro, chanfro=0)
    viga = material("viga", "#8E6440", rough=0.6)
    for y in (-6.0, -1.0, 4.0):
        caixa(f"viga{y}", (26, 0.6, 0.6), loc=(0, y, 10.85), mat=viga, chanfro=0.06)
    caixa("rodape", (26, 0.2, 0.5), loc=(0, 5.95, 0.25), mat=viga, chanfro=0.03)
    # janela (luz do dia) na parede esquerda
    janela = material("janela_luz", "#EAF4FF", emit="#EAF4FF", emit_k=2.2, rough=0.3)
    caixa("fundo_janela", (0.2, 14.0, 12.0), loc=(-15.0, 0.5, 5.0), mat=janela, chanfro=0.0)
    for i, (y, z, k) in enumerate(((-1.5, 2.2, 1.6), (1.2, 1.6, 2.0), (3.5, 2.4, 1.4))):
        esfera(f"arbusto_fora{i}", k, loc=(-12.0, y, z), mat=material("verde_fora", "#5DAF55", emit="#6FC060",
                                                                    emit_k=0.6, rough=0.8), segs=(16, 10))
    branco = material("branco_salao", "#F4F1EC", rough=0.5)
    caixa("janela_moldura", (0.2, 5.4, 0.3), loc=(-7.85, 0.5, 7.95), mat=branco, chanfro=0.03)
    caixa("janela_peitoril", (0.4, 5.4, 0.25), loc=(-7.8, 0.5, 2.45), mat=branco, chanfro=0.03)
    # espelhos com moldura que brilha
    brilho = material("moldura_luz", "#FFE2B8", emit="#FFD9A0", emit_k=4.0, rough=0.4)
    espelho = material("espelho", "#4A5563", rough=0.06, spec=0.9, metal=0.5)
    for x in (-1.2, 4.8):
        caixa(f"espelho_moldura{x}", (3.4, 0.25, 5.0), loc=(x, 5.95, 5.6), mat=brilho, chanfro=1.1)
        caixa(f"espelho{x}", (3.0, 0.25, 4.6), loc=(x, 5.85, 5.6), mat=espelho, chanfro=0.95)
    # prateleira com frascos e toalhas
    madeira = material("prateleira", "#A9784C", rough=0.55)
    for z in (3.4, 5.2):
        caixa(f"prateleira{z}", (2.8, 1.0, 0.16), loc=(-5.4, 5.5, z), mat=madeira, chanfro=0.03)
    rnd = random.Random(3)
    for i, (c, x) in enumerate((("#E06FA0", -6.4), ("#B65FC9", -5.9), ("#F2EEF5", -5.4), ("#E06FA0", -4.9),
                                ("#B65FC9", -4.4))):
        h = rnd.uniform(0.6, 0.9)
        cilindro(f"frasco{i}", 0.18, h, loc=(x, 5.45, 5.28 + h / 2), mat=material(f"frasco_{c}", c, rough=0.25,
                                                                                  coat=0.5), chanfro=0.05, segs=16)
    for i, (c, z) in enumerate((("#F7F4EF", 3.62), ("#F4A9C0", 3.95), ("#F7F4EF", 4.28))):
        caixa(f"toalha{i}", (1.6, 0.8, 0.32), loc=(-5.4, 5.45, z), mat=material(f"toalha_{c}", c, rough=0.9,
                                                                                 relevo=0.2), chanfro=0.12)
    # vaso pendurado e luminária
    terra = material("terracota", "#C2653A", rough=0.7)
    cilindro("vaso_pend", 0.55, 0.6, loc=(-3.6, 3.4, 7.4), mat=terra, r2=0.42, chanfro=0.05, segs=24)
    corda = material("corda_vaso", "#C9B28C", rough=0.8)
    for a in (0, 120, 240):
        x = -3.6 + 0.45 * math.cos(math.radians(a))
        y = 3.4 + 0.45 * math.sin(math.radians(a))
        cilindro(f"corda_vaso{a}", 0.025, 3.6, loc=(x, y, 9.3), mat=corda, segs=6)
    verde = material("folhas_salao", "#3E9B45", rough=0.7, relevo=0.2)
    for i in range(9):
        a = i * 40
        esfera(f"folha_pend{i}", 0.42, loc=(-3.6 + 0.55 * math.cos(math.radians(a)), 3.4 + 0.5 * math.sin(math.radians(a)),
                                           7.6 - (i % 3) * 0.55), mat=verde, escala=(1, 1, 1.35), segs=(12, 8))
    preto = material("luminaria", "#1E1E20", rough=0.4)
    cilindro("cupula", 0.95, 0.8, loc=(1.2, 0.2, 9.0), mat=preto, r2=0.28, chanfro=0.04)
    cilindro("fio", 0.03, 1.8, loc=(1.2, 0.2, 10.3), mat=preto, segs=6)
    esfera("lampada", 0.3, loc=(1.2, 0.2, 8.55), mat=material("lampada", "#FFF1D0", emit="#FFE7B8", emit_k=14))
    luz("luz_lampada", "POINT", (1.2, 0.2, 8.35), 650, "#FFD9A6", raio=0.3)
    luz("luz_chave", "AREA", (-4.0, -9.0, 9.0), 2600, "#FFF3E2", tamanho=7.0, mira=(0.8, 1.0, 3.5))
    luz("luz_recorte", "AREA", (6.0, 5.0, 8.0), 900, "#FFE0C0", tamanho=4.0, mira=(1.0, 0.5, 4.0))
    # cadeira de cabeleireiro
    couro = material("couro", "#1E1C1D", rough=0.35, spec=0.5, coat=0.3)
    cromo = material("cromo", "#D7DBE0", rough=0.18, metal=1.0)
    cilindro("cadeira_base", 1.0, 0.16, loc=(0, 0.2, 0.08), mat=cromo, chanfro=0.05)
    cilindro("cadeira_coluna", 0.26, 1.3, loc=(0, 0.2, 0.8), mat=cromo, segs=20)
    caixa("cadeira_assento", (2.55, 2.4, 0.55), loc=(0, 0.15, 1.67), mat=couro, chanfro=0.2)
    caixa("cadeira_encosto", (2.55, 0.55, 2.9), loc=(0, 1.3, 3.2), mat=couro, chanfro=0.22, rot=(-8, 0, 0))
    for sx in (-1, 1):
        caixa(f"cadeira_braco{sx}", (0.5, 2.1, 0.38), loc=(1.45 * sx, 0.05, 2.75), mat=couro, chanfro=0.14)
        caixa(f"cadeira_apoio{sx}", (0.28, 0.28, 0.85), loc=(1.45 * sx, -0.6, 2.2), mat=cromo, chanfro=0.06)
    caixa("descanso_pe", (2.1, 0.7, 0.14), loc=(0, -2.25, 0.62), mat=cromo, chanfro=0.04)
    caixa("descanso_haste", (0.2, 1.4, 0.14), loc=(0, -1.6, 0.62), mat=cromo, chanfro=0.04)
    tapete = material("tapete", "#E58FA5", rough=0.95, relevo=0.3, relevo_escala=30)
    caixa("tapete", (7.5, 6.5, 0.07), loc=(0.2, -0.5, 0.035), mat=tapete, chanfro=0.03)
    # planta na frente (dá profundidade quando a câmera anda)
    branco_vaso = material("vaso_branco", "#EEE9E1", rough=0.4)
    cilindro("vaso_frente", 0.7, 1.4, loc=(-4.9, -4.2, 0.7), mat=branco_vaso, r2=0.85, chanfro=0.08)
    for i in range(7):
        a = i * 51
        esfera(f"folha_frente{i}", 0.75, loc=(-4.9 + 0.7 * math.cos(math.radians(a)), -4.2 + 0.5 * math.sin(math.radians(a)),
                                            2.2 + (i % 3) * 0.6), mat=verde, escala=(0.55, 1.2, 1.6), segs=(12, 8),
               rot=(0, 25 * math.cos(math.radians(a)), a))
    return dict(chao=0.0)


def patio(texturas: dict, **kw) -> dict:
    ceu([(0.0, "#C9CDD3"), (0.25, "#A8AEB8"), (0.7, "#7F8794")], 1.5)
    sol(1.3, (55, 0, -30), "#E9EEF5", 18.0)
    asfalto = mat_ruido("asfalto", "#3E4146", "#55585E", escala=0.6, rough=0.32, spec=0.5, faixa=(0.3, 0.7),
                        relevo=0.15)
    caixa("chao", (200, 200, 0.4), loc=(0, 0, -0.2), mat=asfalto, chanfro=0)
    poca = material("poca", "#272A30", rough=0.03, spec=0.8)
    for i, (x, y, rx, ry) in enumerate(((-1.2, -0.2, 2.6, 1.7), (3.5, -3.6, 1.6, 1.0), (-6.0, 2.5, 2.2, 1.3),
                                        (8.0, -1.5, 1.8, 1.1), (-3.5, 7.0, 2.5, 1.4))):
        cilindro(f"poca{i}", 1.0, 0.02, loc=(x, y, 0.012), mat=poca, escala=(rx, ry, 1.0), segs=40)
    faixa = material("faixa", "#E9E9E4", rough=0.6)
    for x in range(-12, 22, 6):
        caixa(f"vaga{x}", (0.22, 6.5, 0.03), loc=(x + 0.5, 12.5, 0.015), mat=faixa, chanfro=0)
    # carros
    carro("lata_velha", (4.6, 1.6, 0), 22, "#C9B58C", enferrujado=True, semente=3)
    for i, (x, y, c, r) in enumerate(((-8.5, 12.5, "#D23A3A", 180), (-2.5, 12.5, "#3A6FD8", 180),
                                      (3.5, 12.5, "#F2F2EE", 180), (9.5, 12.5, "#3DAA4F", 180),
                                      (15.5, 12.5, "#F2C230", 180), (-5.0, 20.5, "#8A55C8", 0),
                                      (7.0, 20.5, "#E07A2A", 0))):
        carro(f"carro{i}", (x, y, 0), r, c, semente=i)
    # varais de bandeirinhas
    metal = material("poste", "#9AA0A8", rough=0.4, metal=0.6)
    postes = [(-9.0, 6.0), (1.5, 9.0), (13.0, 6.5), (-3.0, 17.0), (12.0, 18.0)]
    for i, (x, y) in enumerate(postes):
        cilindro(f"poste{i}", 0.16, 9.5, loc=(x, y, 4.75), mat=metal, segs=12)
        esfera(f"poste_topo{i}", 0.22, loc=(x, y, 9.55), mat=metal)
    bandeiras = []
    for i, (a, b) in enumerate(((0, 1), (1, 2), (3, 4), (0, 3))):
        pa = (*postes[a], 9.2)
        pb = (*postes[b], 9.2)
        bandeiras += bandeirinhas(f"varal{i}", pa, pb, curva=1.3, semente=i)
    # loja e letreiro
    branco = material("loja", "#F1EFEA", rough=0.6)
    vermelho = material("faixa_loja", "#D3333B", rough=0.5)
    vidro = material("vidro_loja", "#2D4258", rough=0.08, spec=0.8, emit="#9FC3E8", emit_k=0.15)
    caixa("loja", (20, 9, 8), loc=(14, 30, 4), mat=branco, chanfro=0.1)
    caixa("loja_faixa", (20.2, 9.2, 1.0), loc=(14, 30, 6.8), mat=vermelho, chanfro=0.08)
    caixa("loja_vidro", (14, 0.3, 4.2), loc=(14, 25.45, 2.6), mat=vidro, chanfro=0.05)
    caixa("placa", (11, 0.5, 2.2), loc=(14, 25.2, 9.6), mat=branco, chanfro=0.15)
    letreiro("placa_texto", "SEMINOVOS", (14, 24.9, 9.6), 1.5, vermelho)
    for i, x in enumerate((-30, -20, -10, 0, 34, 44)):
        arvore(f"arvore{i}", (x, 34 + (i % 2) * 4, 0), 1.6, i)
    cinza = material("predio", "#9BA3AE", rough=0.8)
    for i, (x, h) in enumerate(((-24, 14), (-6, 10), (36, 12))):
        caixa(f"predio{i}", (12, 10, h), loc=(x, 46, h / 2), mat=cinza, chanfro=0.1)
    return dict(chao=0.0, bandeiras=bandeiras)


CENARIOS = {"casa": casa, "salao": salao, "patio": patio}
