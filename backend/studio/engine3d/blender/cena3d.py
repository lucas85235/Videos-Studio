"""Monta, anima e renderiza um cenário da encenação 3D no Blender (Eevee). Quem chama é o studio.engine3d, que
antes gera na pasta de trabalho os rostos de cada quadro, a boca e as texturas.

uso: blender -b --factory-startup --python-exit-code 1 -P cena3d.py -- SET --encenacao ARQ.json --trabalho PASTA
         [--qps 30] [--escala 0.5] [--amostras 16] [--leve] [--planos 0,1] [--passo K] [--limite N] [--amostra t1,...]
  SET: um dos cenários da encenação (chave de "cenas")
  --amostra: só quadros soltos (PASTA/amostra_<t>.png); sem ela renderiza os planos do cenário em
             PASTA/quadros/pNNN/q_#####.png (número = quadro da linha do tempo + 1)
  Cada plano pronto imprime "plano N: Q quadros em S s (...)": o motor codifica o clipe e apaga os PNG.

Movimento: tudo é calculado quadro a quadro com curvas.py e gravado como chaves lineares (o Blender só toca).
- câmera: todos os canais com a mesma curva do plano; entra e sai andando (Hermite com velocidade nas pontas);
  tremor de câmera na mão em rotação, com amplitude pela lente; soco = empurrão com mola + tranco que decai.
- corpo: pose com overshoot (out_back), respiração, balanço lento por ruído, susto com antecipação, pulo e
  aterrissagem amassando; cabeça acena junto com a boca (seguidor de mola).
- nuvem: aparece com mola (passa do tamanho e assenta), segue a cabeça atrasada (movimento secundário), some
  crescendo um pouco antes de encolher (antecipação), com fumaça e brilhos.
- desfoque de movimento de 180 graus (obturador 0,5) e profundidade de campo nos closes.
"""
from __future__ import annotations

import json
import math
import random
import sys
import time
from pathlib import Path

import bpy
from mathutils import Euler, Matrix, Vector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import b3d  # noqa: E402
import cenarios  # noqa: E402
import cenarios2  # noqa: E402
import curvas as C  # noqa: E402
import encenacao as PL  # noqa: E402
import objetos  # noqa: E402
import r6  # noqa: E402

FPS = PL.FPS
ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
JUNTAS = ("ombro_d", "ombro_e", "quadril_d", "quadril_e", "joelho_d", "joelho_e")
ALT_NUVEM = 1.95  # centro da nuvem acima do centro da cabeça
CEN = {**cenarios.CENARIOS, **cenarios2.CENARIOS}


def opt(nome, padrao=None):
    return ARGS[ARGS.index(nome) + 1] if nome in ARGS else padrao


# ------------------------------------------------------------------------------------------------ cena
def preparar(escala: float, amostras: int):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_EEVEE_NEXT"
    sc.render.fps = FPS
    sc.render.resolution_x, sc.render.resolution_y = 1080, 1920
    sc.render.resolution_percentage = int(round(escala * 100))
    ee = sc.eevee
    ee.taa_render_samples = amostras
    ee.use_raytracing = True
    ee.ray_tracing_method = "SCREEN"
    ee.use_shadows = True
    ee.shadow_ray_count = 2
    ee.shadow_step_count = 8
    ee.fast_gi_method = "GLOBAL_ILLUMINATION"
    ee.use_gtao = True
    ee.gtao_distance = 1.2
    if "--leve" in ARGS:  # reflexo, GI e sombra em meia resolução; o contorno continua em resolução cheia
        for alvo, attr, val in ((ee.ray_tracing_options, "resolution_scale", "2"), (ee, "fast_gi_resolution", "2"),
                                (ee, "shadow_resolution_scale", 0.5), (ee, "shadow_ray_count", 1)):
            if hasattr(alvo, attr):
                setattr(alvo, attr, val)
            else:
                print(f"leve: {attr} não existe nesta versão")
    sc.render.use_motion_blur = "--sem-blur" not in ARGS
    sc.render.motion_blur_shutter = 0.5
    sc.view_settings.view_transform = "Standard"
    sc.view_settings.look = "None"
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    # sem compressão: o PNG é temporário (vira clipe e é apagado) e comprimir a 15% levava 0,16 s dos ~0,75 s do quadro
    sc.render.image_settings.compression = 0
    sc.render.use_overwrite = True
    # brilho leve nas luzes fortes (lâmpada, moldura do espelho)
    if "--sem-brilho" in ARGS:
        return sc
    if "--comp-gpu" in ARGS:
        sc.render.compositor_device = "GPU"
    sc.use_nodes = True
    nt = sc.node_tree
    rl = nt.nodes.get("Render Layers") or nt.nodes.new("CompositorNodeRLayers")
    comp = nt.nodes.get("Composite") or nt.nodes.new("CompositorNodeComposite")
    gl = nt.nodes.new("CompositorNodeGlare")
    gl.glare_type = "FOG_GLOW"
    gl.quality = "MEDIUM"
    gl.threshold = 1.0
    gl.mix = -0.8
    gl.size = 7
    nt.links.new(rl.outputs["Image"], gl.inputs["Image"])
    nt.links.new(gl.outputs["Image"], comp.inputs["Image"])
    return sc


def trilha_de(chaves):
    """Chaves (tempo-spec, valor[, curva]) -> C.Trilha; a primeira chave vale desde sempre."""
    out = []
    for i, k in enumerate(chaves):
        t = -1.0 if i == 0 else PL.at(k[0])
        out.append((t, k[1], k[2] if len(k) > 2 else "easy_ease"))
    return C.Trilha(out)


# ------------------------------------------------------------------------------------------------ bonecos
def trilhas_pose(cfg):
    poses = cfg.get("poses", [(0.0, "reto")])
    cur = PL.POSES[poses[0][1]]
    ks = {j: [(-1.0, tuple(cur.get(j, (0, 0, 0))), "linear")] for j in JUNTAS}
    for ev in poses[1:]:
        te = PL.at(ev[0])
        nova = PL.POSES[ev[1]]
        ease = ev[2] if len(ev) > 2 else "easy_ease"
        dur = ev[3] if len(ev) > 3 else 0.3
        for j in JUNTAS:
            ks[j].append((te, tuple(cur.get(j, (0, 0, 0))), ease))
            ks[j].append((te + dur, tuple(nova.get(j, (0, 0, 0))), "linear"))
        cur = nova
    return {j: C.Trilha(k) for j, k in ks.items()}


def trilha_cabeca(cfg):
    return trilha_de(cfg.get("cabeca", [(0.0, (0, 0, 0))]))


def _m_rot(r) -> Matrix:
    return Euler(r, "XYZ").to_matrix().to_4x4()


def mundo_cabeca(base, rot_raiz, s, c_loc, c_rot, c_esc, p_rot) -> Vector:
    """Centro da cabeça no mundo, pela mesma cadeia de pais do boneco (raiz > corpo > pescoço > cabeça)."""
    m = Matrix.Translation(base) @ _m_rot(rot_raiz) @ Matrix.Diagonal((s, s, s, 1.0))
    m = m @ Matrix.Translation(c_loc) @ _m_rot(c_rot) @ Matrix.Diagonal((*c_esc, 1.0))
    m = m @ Matrix.Translation((0, 0, r6.PESCOCO_Z)) @ _m_rot(p_rot) @ Matrix.Translation((0, 0, r6.CABECA_DZ))
    return m.to_translation()


def anima_pers(nome: str, rig: dict, cfg: dict, fa: int, fb: int, boca: dict) -> list[Vector]:
    """Grava corpo, cabeça e juntas (e a raiz, se a pessoa anda); devolve o centro da cabeça por quadro."""
    s = rig["escala"]
    tp = trilhas_pose(cfg)
    tc = trilha_cabeca(cfg)
    seed = sum(map(ord, nome)) % 997
    evs = cfg.get("eventos", [])
    fala = cfg.get("fala")
    fde = PL.at(cfg["fala_de"]) if fala else 0.0
    fate = PL.at(cfg["fala_ate"]) if fala else 0.0
    aceno = C.Seguidor(0.0, freq=4.5, amort=0.6)
    rot0 = [math.radians(a) for a in cfg.get("rot", (0, 0, 0))]
    traj = trilha_de(cfg["trajeto"]) if cfg.get("trajeto") else None
    yaws = trilha_de(cfg["yaws"]) if cfg.get("yaws") else None
    qs, r_loc, r_rot, c_loc, c_rot, c_esc, p_rot = [], [], [], [], [], [], []
    j_rot = {j: [] for j in JUNTAS}
    cab = []
    for f in range(fa, fb + 1):
        t = f / FPS
        base = Vector(traj(t)) if traj else Vector(cfg["pos"])
        yaw = math.radians(yaws(t) if yaws else cfg.get("yaw", 0))
        dz, sq = 0.0, 1.0
        rx = ry = rz = 0.0
        hy = hp = hr = 0.0
        abre = 0.0
        corta_x = corta_z = 0.0
        off = {j: [0.0, 0.0, 0.0] for j in JUNTAS}
        # sempre vivo: respiração e balanço lento por ruído
        sq *= 1 + 0.006 * math.sin(2 * math.pi * 0.28 * t + seed)
        rz += 1.1 * C.tremor(t, 0.35, seed)
        rx += 0.5 * C.tremor(t, 0.3, seed + 1)
        hy += 1.6 * C.tremor(t, 0.4, seed + 2)
        hp += 1.0 * C.tremor(t, 0.33, seed + 3)
        for ev in evs:
            tipo = ev[0]
            if tipo == "pulo":
                d = t - PL.at(ev[1])
                if -0.08 <= d < 0:  # antecipação: agacha antes de pular
                    c = C.PRESETS["in_out_sine"]((d + 0.08) / 0.08)
                    dz -= 0.10 * c
                    sq *= 1 - 0.07 * c
                elif d >= 0:
                    if d < 0.05:  # solta o agachamento
                        c = 1 - C.PRESETS["out_cubic"](d / 0.05)
                        dz -= 0.10 * c
                        sq *= 1 - 0.07 * c
                    x = C.chute(d, 1.5, 0.5)
                    dz += 0.55 * max(x, 0.0)
                    sq *= 1 + (0.06 * x if x > 0 else 0.4 * x)  # estica no ar, amassa na volta
                    abre += 38 * max(x, 0.0) * (ev[2] if len(ev) > 2 else 1.0)
            elif tipo == "corta":  # tesourada: o braço da tesoura num vai-e-vem curto
                a, b = PL.at(ev[1]), PL.at(ev[2])
                if a <= t <= b:
                    env = max(0.0, min(1.0, (t - a) / 0.15, (b - t) / 0.1))
                    corta_x += 5.0 * env * math.sin(2 * math.pi * 2.6 * t)
                    corta_z += 4.0 * env * math.sin(2 * math.pi * 2.6 * t + 1.2)
            elif tipo == "nervoso":
                a, b = PL.at(ev[1]), PL.at(ev[2])
                if a - 0.1 <= t <= b + 0.1:
                    env = max(0.0, min(1.0, (t - a + 0.1) / 0.1, (b + 0.1 - t) / 0.1))
                    hr += 1.8 * env * C.tremor(t, 11, seed + 7)
                    hy += 1.3 * env * C.tremor(t, 9, seed + 8)
                    rz += 0.9 * env * C.tremor(t, 10, seed + 9)
            elif tipo in ("alivio", "bufa"):
                d = t - PL.at(ev[1])
                if d >= 0:
                    x = C.chute(d, 2.2 if tipo == "alivio" else 2.8, 0.45)
                    dz += (0.16 if tipo == "alivio" else 0.09) * max(x, 0.0)
                    sq *= 1 + 0.05 * x
            elif tipo == "balanco":
                b = PL.at(ev[2])
                if PL.at(ev[1]) <= t < b + 0.3:
                    env = 1.0 if t < b else max(0.0, 1 - (t - b) / 0.3)
                    amp = ev[3] if len(ev) > 3 else 1.0
                    rz += 2.4 * amp * env * math.sin(2 * math.pi * 0.45 * t)
                    hr += 2.2 * amp * env * math.sin(2 * math.pi * 0.45 * t + 0.6)
            elif tipo == "quica":
                a, b = PL.at(ev[1]), PL.at(ev[2])
                if a <= t <= b:
                    ph = abs(math.sin(math.pi * (t - a) * 2.2))
                    dz += 0.07 * ph
                    sq *= 1 - 0.02 * (1 - ph)
            elif tipo == "pisa":
                d = t - PL.at(ev[1])
                if 0 <= d < 0.6:
                    if d < 0.16:
                        pd = -32 * C.PRESETS["out_cubic"](d / 0.16)
                    elif d < 0.23:
                        pd = -32 * (1 - C.PRESETS["in_cubic"]((d - 0.16) / 0.07))
                    else:
                        pd = 3 * C.chute(d - 0.23, 4, 0.4)
                    off["quadril_d"][0] += pd
                    rx -= 2.5 * math.sin(math.pi * min(d / 0.23, 1.0))
            elif tipo == "corre":  # ciclo de corrida: pernas e braços opostos, sobe e desce 2x por ciclo
                a, b = PL.at(ev[1]), PL.at(ev[2])
                fr = ev[3] if len(ev) > 3 else 1.6
                if a <= t <= b:
                    env = max(0.0, min(1.0, (t - a) / 0.12, (b - t) / 0.12))
                    ph = 2 * math.pi * fr * (t - a)
                    sn = math.sin(ph)
                    off["quadril_d"][0] += 44 * sn * env
                    off["quadril_e"][0] -= 44 * sn * env
                    off["ombro_d"][0] -= 40 * sn * env
                    off["ombro_e"][0] += 40 * sn * env
                    off["ombro_d"][2] -= 8 * env
                    off["ombro_e"][2] += 8 * env
                    dz += (0.24 * abs(math.sin(ph)) - 0.06) * env
                    sq *= 1 + 0.03 * (abs(math.cos(ph)) - 0.5) * env
                    rx += 11 * env
                    rz += 4 * sn * env
                    hp -= 6 * env  # cabeça compensa a inclinação para olhar para a frente
            elif tipo == "acena":  # braço levantado acenando
                a, b = PL.at(ev[1]), PL.at(ev[2])
                lado = ev[3] if len(ev) > 3 else "d"
                if a - 0.25 <= t <= b + 0.25:
                    env = C.PRESETS["easy_ease"](max(0.0, min(1.0, (t - a + 0.25) / 0.25, (b + 0.25 - t) / 0.25)))
                    sx = -1 if lado == "d" else 1
                    off[f"ombro_{lado}"][0] -= 150 * env
                    off[f"ombro_{lado}"][1] += sx * (-18 + 22 * math.sin(2 * math.pi * 2.3 * t)) * env
            elif tipo == "ri":  # gargalhada: sacode o corpo, cabeça vai para trás
                a, b = PL.at(ev[1]), PL.at(ev[2])
                if a <= t <= b + 0.2:
                    env = max(0.0, min(1.0, (t - a) / 0.08, (b + 0.2 - t) / 0.2))
                    # 4,5 "rá" por segundo, sem quina embaixo (seno ao quadrado). Era |seno| a 7,2 por segundo:
                    # no close da TV o corpo trocava de lugar a cada 2-4 quadros e parecia piscar
                    ph = math.sin(math.pi * 4.5 * (t - a)) ** 2
                    dz += 0.07 * ph * env
                    sq *= 1 + 0.025 * ph * env
                    hp -= (9 + 5 * ph) * env
                    rx -= 3 * env
                    off["ombro_d"][1] -= 10 * ph * env
                    off["ombro_e"][1] += 10 * ph * env
            elif tipo == "boia":  # na água: sobe e desce e balança
                amp = ev[1] if len(ev) > 1 else 1.0
                dz += 0.1 * amp * math.sin(2 * math.pi * 0.55 * t + seed)
                rx += 3.0 * amp * math.sin(2 * math.pi * 0.42 * t + seed * 0.3)
                ry += 4.0 * amp * math.sin(2 * math.pi * 0.37 * t + seed * 0.7)
            elif tipo == "treme":  # tremendo de frio/molhado
                a, b = PL.at(ev[1]), PL.at(ev[2])
                if a <= t <= b:
                    rz += 1.2 * C.tremor(t, 14, seed + 11)
                    hr += 1.5 * C.tremor(t, 13, seed + 12)
                    sq *= 1 - 0.01 * abs(C.tremor(t, 12, seed + 13))
            elif tipo == "digita":
                a, b = PL.at(ev[1]), PL.at(ev[2])
                if a <= t <= b:
                    off["ombro_d"][0] += 5 * math.sin(2 * math.pi * 5.5 * t)
                    off["ombro_e"][0] += 5 * math.sin(2 * math.pi * 5.5 * t + 2.0)
            elif tipo == "dobra":  # dobrando roupa: braços vão e voltam devagar
                a, b = PL.at(ev[1]), PL.at(ev[2])
                if a <= t <= b:
                    w = math.sin(2 * math.pi * 0.9 * (t - a))
                    off["ombro_d"][2] += 10 * w
                    off["ombro_e"][2] -= 10 * w
                    off["ombro_d"][0] += 6 * w
                    off["ombro_e"][0] += 6 * w
            elif tipo == "soluco":  # choro: soluços curtos no corpo
                a, b = PL.at(ev[1]), PL.at(ev[2])
                if a <= t <= b:
                    ph = max(0.0, math.sin(2 * math.pi * 2.2 * (t - a))) ** 3
                    dz += 0.05 * ph
                    hp += 4 * ph
        alvo_aceno = 3.5 if (fala and fde <= t <= fate and boca[fala][min(f, len(boca[fala]) - 1)]) else 0.0
        hp += aceno.passo(alvo_aceno, 1 / FPS)
        h = tc(t)
        hy, hp, hr = hy + h[0], hp + h[1], hr + h[2]
        qs.append(f + 1)
        rr = (rot0[0], rot0[1], rot0[2] + yaw)
        r_loc.append(tuple(base))
        r_rot.append(rr)
        cl = (0.0, 0.0, dz)
        cr = (math.radians(rx), math.radians(ry), math.radians(rz))
        lado = 1 + (1 - sq) * 0.5
        ce = (lado, lado, sq)
        pr = (math.radians(hp), math.radians(hr), math.radians(hy))
        c_loc.append(cl)
        c_rot.append(cr)
        c_esc.append(ce)
        p_rot.append(pr)
        for j in JUNTAS:
            r = list(tp[j](t))
            if j == "ombro_d":
                r[1] += abre
                r[0] -= 0.3 * abre - corta_x
                r[2] += corta_z
            elif j == "ombro_e":
                r[1] -= abre
                r[0] -= 0.3 * abre
            r = [r[0] + off[j][0], r[1] + off[j][1], r[2] + off[j][2]]
            j_rot[j].append(tuple(math.radians(a) for a in r))
        cab.append(mundo_cabeca(base, rr, s, cl, cr, ce, pr))
    if traj or yaws:
        b3d.assar_vec(rig["raiz"], "location", qs, r_loc)
        b3d.assar_vec(rig["raiz"], "rotation_euler", qs, r_rot)
    else:
        rig["raiz"].location = r_loc[0]
        rig["raiz"].rotation_euler = r_rot[0]
    b3d.assar_vec(rig["corpo"], "location", qs, c_loc)
    b3d.assar_vec(rig["corpo"], "rotation_euler", qs, c_rot)
    b3d.assar_vec(rig["corpo"], "scale", qs, c_esc)
    b3d.assar_vec(rig["pescoco"], "rotation_euler", qs, p_rot)
    for j in JUNTAS:
        b3d.assar_vec(rig[j], "rotation_euler", qs, j_rot[j])
    # chapéu: chaves (tempo, (x, y, z), (rx, ry, rz)[, curva]) no espaço da cabeça (tirar, segurar na frente)
    if rig.get("chapeu") is not None and cfg.get("chapeu"):
        tl = trilha_de([(k[0], tuple(k[1]) + tuple(k[2])) + tuple(k[3:]) for k in cfg["chapeu"]])
        vals = [tl(q / FPS - 1 / FPS) for q in qs]
        b3d.assar_vec(rig["chapeu"], "location", qs, [v[:3] for v in vals])
        b3d.assar_vec(rig["chapeu"], "rotation_euler", qs, [tuple(math.radians(a) for a in v[3:]) for v in vals])
    return cab


def monta_props(nome: str, rig: dict, cfg: dict) -> list:
    """Objetos de mão da pessoa nesta cena; devolve o que gira [(obj, eixo, voltas/s)]."""
    giram = []
    for pr in cfg.get("props", []):
        tipo = pr[0]
        if tipo == "guarda_chuva":
            objetos.guarda_chuva(f"{nome}_gc", rig[f"ombro_{pr[1]}"], pr[2])
        elif tipo == "pipoca":
            objetos.pipoca(f"{nome}_pipoca", rig["corpo"])
        elif tipo == "secador":
            objetos.secador(f"{nome}_secador", rig[f"ombro_{pr[1]}"])
        elif tipo == "ventilador":
            _, hel = objetos.ventilador(f"{nome}_vent", rig[f"ombro_{pr[1]}"])
            giram.append((hel, 2, 7.0))
        elif tipo == "bengala":
            objetos.bengala(f"{nome}_bengala", rig[f"ombro_{pr[1]}"])
        elif tipo == "papel":
            objetos.papel(f"{nome}_papel", rig[f"ombro_{pr[1]}"])
        elif tipo == "barquinho":
            objetos.barquinho(f"{nome}_barco", rig["corpo"])
        elif tipo == "tesoura":
            ferramentas(rig)
        elif tipo == "boia":
            objetos.boia(f"{nome}_boia", rig["corpo"], pr[1])
        elif tipo == "bote":
            objetos.bote(f"{nome}_bote", rig["corpo"], pr[1])
    return giram


def monta_props_cena(lista):
    """Objetos soltos no cenário: mala em pé, mala aberta na cama, bolo no balcão."""
    for i, pr in enumerate(lista):
        if pr[0] == "mala":
            objetos.mala(f"mala_cena{i}", pr[1], pr[2], pr[3] if len(pr) > 3 else "#2F57A8")
        elif pr[0] == "mala_aberta":
            objetos.mala_aberta(f"mala_aberta{i}", pr[1], pr[2], pr[3] if len(pr) > 3 else "#D9443A")
        elif pr[0] == "bolo":
            objetos.bolo(f"bolo{i}", pr[1], pr[2] if len(pr) > 2 else 1.0)


def ferramentas(rig):
    """Tesoura na mão direita e pente na esquerda (apontando na direção do braço)."""
    metal = b3d.material("tesoura_metal", "#C9CED4", rough=0.22, metal=1.0)
    cabo = b3d.material("tesoura_cabo", "#F08A2A", rough=0.4)
    pente = b3d.material("pente", "#202022", rough=0.45)
    md, me = rig["mao_d"], rig["mao_e"]
    for s in (-1, 1):
        b3d.caixa(f"lamina{s}", (0.08, 0.04, 0.85), loc=(0.03 * s, -0.2, -0.55), mat=metal, chanfro=0.02, parent=md,
                  rot=(0, 12 * s, 0))
        b3d.cilindro(f"argola{s}", 0.15, 0.07, loc=(0.16 * s, -0.2, -0.08), mat=cabo, parent=md, rot=(90, 0, 0),
                     segs=16, chanfro=0.02)
    b3d.caixa("pente", (0.14, 0.05, 1.05), loc=(0, -0.2, -0.55), mat=pente, chanfro=0.03, parent=me)


# ------------------------------------------------------------------------------------------------ nuvem e chuva
def nuvem_obj(nome: str, tipo: str, k: float):
    mb = bpy.data.metaballs.new(nome)
    mb.resolution = 0.05
    mb.render_resolution = 0.05
    mb.threshold = 0.6
    bolas = [(0, 0, 0.05, 0.95), (-0.9, 0.05, -0.1, 0.72), (0.95, -0.02, -0.08, 0.76), (-0.4, 0.08, 0.45, 0.72),
             (0.42, -0.04, 0.5, 0.76), (-1.45, 0.02, -0.22, 0.5), (1.5, 0.0, -0.2, 0.52), (0.0, 0.45, 0.1, 0.7),
             (0.05, -0.4, -0.05, 0.66)]
    for x, y, z, r in bolas:
        e = mb.elements.new()
        e.co = (x * k, y * k, z * k)
        e.radius = r * k * 1.12
        e.stiffness = 2.0
    # metaball vira malha fixa: com malha que muda de topologia a cada quadro o desfoque de movimento sai riscado
    obm = bpy.data.objects.new(f"{nome}_mb", mb)
    b3d.colecao().objects.link(obm)
    bpy.context.view_layer.update()
    me = bpy.data.meshes.new_from_object(obm.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    bpy.data.objects.remove(obm)
    me.shade_smooth()
    ob = bpy.data.objects.new(nome, me)
    b3d.colecao().objects.link(ob)
    m = bpy.data.materials.new(f"{nome}_mat")
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Roughness"].default_value = 0.95
    b.inputs["Specular IOR Level"].default_value = 0.15
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sp = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Normal"], sp.inputs[0])
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = -1.0
    mr.inputs["From Max"].default_value = 1.0
    nt.links.new(sp.outputs["Z"], mr.inputs["Value"])
    cr = nt.nodes.new("ShaderNodeValToRGB")
    e = cr.color_ramp.elements
    pal = PALETAS_NUVEM.get(tipo, PALETAS_NUVEM["branca"])
    pos = (0.15, 0.9) if tipo == "branca" else (0.2, 0.92)
    e[0].position, e[0].color = pos[0], b3d.cor(pal[0])
    e[1].position, e[1].color = pos[1], b3d.cor(pal[1])
    nt.links.new(mr.outputs["Result"], cr.inputs[0])
    nt.links.new(cr.outputs[0], b.inputs["Base Color"])
    nt.links.new(cr.outputs[0], b.inputs["Emission Color"])
    b.inputs["Emission Strength"].default_value = 0.16
    me.materials.append(m)
    return ob


def mat_chuva(nome: str, zmax: float, alpha: float = 0.6, brilho: float = 1.4):
    """Riscos de chuva: emissão clara e transparente, cortados acima de zmax (base da nuvem) e abaixo do chão.
    O nó 'Forca' multiplica a transparência (é animado quando a chuva para)."""
    m = bpy.data.materials.new(nome)
    m.use_nodes = True
    m.surface_render_method = "BLENDED"
    nt = m.node_tree
    N, L = nt.nodes, nt.links
    b = N["Principled BSDF"]
    b.inputs["Base Color"].default_value = b3d.cor("#E4EEF8")
    b.inputs["Emission Color"].default_value = b3d.cor("#E4EEF8")
    b.inputs["Emission Strength"].default_value = brilho
    geo = N.new("ShaderNodeNewGeometry")
    sp = N.new("ShaderNodeSeparateXYZ")
    L.new(geo.outputs["Position"], sp.inputs[0])
    lt = N.new("ShaderNodeMath")
    lt.operation = "LESS_THAN"
    lt.inputs[1].default_value = zmax
    L.new(sp.outputs["Z"], lt.inputs[0])
    gt = N.new("ShaderNodeMath")
    gt.operation = "GREATER_THAN"
    gt.inputs[1].default_value = 0.03
    L.new(sp.outputs["Z"], gt.inputs[0])
    m1 = N.new("ShaderNodeMath")
    m1.operation = "MULTIPLY"
    L.new(lt.outputs[0], m1.inputs[0])
    L.new(gt.outputs[0], m1.inputs[1])
    forca = N.new("ShaderNodeValue")
    forca.name = "Forca"
    forca.outputs[0].default_value = alpha
    m2 = N.new("ShaderNodeMath")
    m2.operation = "MULTIPLY"
    L.new(m1.outputs[0], m2.inputs[0])
    L.new(forca.outputs[0], m2.inputs[1])
    # risco colado na lente vira uma barra branca grossa por 1-2 quadros (o "flick" dos closes na chuva):
    # some até 1,2 m da câmera e volta inteiro a 3 m
    cam = N.new("ShaderNodeCameraData")
    perto = N.new("ShaderNodeMapRange")
    perto.inputs["From Min"].default_value = 1.2
    perto.inputs["From Max"].default_value = 3.0
    L.new(cam.outputs["View Distance"], perto.inputs["Value"])
    m3 = N.new("ShaderNodeMath")
    m3.operation = "MULTIPLY"
    L.new(m2.outputs[0], m3.inputs[0])
    L.new(perto.outputs["Result"], m3.inputs[1])
    L.new(m3.outputs[0], b.inputs["Alpha"])
    return m


def riscos(nome: str, n: int, area, altura: float, mat, comp: float = 0.55, larg: float = 0.03, semente: int = 0,
           cilindrico: bool = False):
    """n riscos verticais (quads de frente para -Y) espalhados num cilindro (raio=area) ou caixa
    (area=(x0, x1, y0, y1)), de z=0 até z=altura."""
    rnd = random.Random(semente)
    verts, faces = [], []
    for _i in range(n):
        if cilindrico:
            a = rnd.uniform(0, 2 * math.pi)
            r = area * math.sqrt(rnd.random())
            x, y = r * math.cos(a), r * math.sin(a)
        else:
            x, y = rnd.uniform(area[0], area[1]), rnd.uniform(area[2], area[3])
        z = rnd.uniform(0, altura)
        c = comp * rnd.uniform(0.7, 1.3)
        k = len(verts)
        verts += [(x - larg, y, z), (x + larg, y, z), (x + larg, y, z + c), (x - larg, y, z + c)]
        faces.append((k, k + 1, k + 2, k + 3))
    ob = b3d.malha(nome, verts, faces, mat=mat)
    ob.visible_shadow = False
    return ob


def estrela_obj(nome, mat, r=0.22):
    pts = []
    for i in range(8):
        a = math.pi / 2 + i * math.pi / 4
        rr = r if i % 2 == 0 else r * 0.38
        pts.append((rr * math.cos(a), 0.0, rr * math.sin(a)))
    ob = b3d.malha(nome, [(0, 0, 0)] + pts, [(0, 1 + i, 1 + (i + 1) % 8) for i in range(8)], mat=mat)
    ob.visible_shadow = False
    return ob


PALETAS_NUVEM = {"chuva": ("#3C4452", "#8E98A8"), "tempestade": ("#20242D", "#4E5666"),
                 "branca": ("#C6D2E2", "#FFFFFF")}


def _entrada(nt, no, nome_entrada):
    return list(no.inputs).index(no.inputs[nome_entrada])


def anima_nuvem(spec: dict, i: int, cabecas: dict, fa: int, fb: int, nome_set: str):
    """Nuvem de uma pessoa (ou parada, com spec["pos"]): aparece com mola, segue a cabeça atrasada, cresce em
    degraus (cresce=[(t, fator)]), vira tempestade (tempestade=t), leva vento (vento=[(de, até, (dx, dy, dz))]),
    some com antecipação e brilhos. Chove embaixo (chuva=False desliga; chuva_de=t liga a chuva depois)."""
    pessoa = spec.get("pessoa")
    k = spec.get("k", 1.0)
    s = PL.PERS[pessoa].get("escala", 1.0) if pessoa else 1.0
    alt = spec.get("alt", ALT_NUVEM)
    ta = PL.at(spec["aparece"]) if spec.get("aparece") is not None else -10.0
    tv = PL.at(spec["some"]) if spec.get("some") is not None else 1e9
    tt = PL.at(spec["tempestade"]) if spec.get("tempestade") is not None else None
    tipo0 = spec.get("tipo", "chuva")
    if tipo0 == "tempestade" and tt is None:  # já nasce tempestade: só os relâmpagos por dentro
        tt = fa / FPS - 0.35
    ob = nuvem_obj(f"NuvemChuva{i}", "branca" if tipo0 == "olhos" else tipo0, k)
    cresce = [(PL.at(c[0]), c[1]) for c in spec.get("cresce", [])]
    ventos = [(PL.at(v[0]), PL.at(v[1]), Vector(v[2])) for v in spec.get("vento", [])]
    nq = fb - fa + 1
    if pessoa:
        cab = cabecas[pessoa]
    else:
        cab = [Vector(spec["pos"]) - Vector((0, 0, alt))] * nq
    seg = C.Seguidor(tuple(cab[0] + Vector((0, 0, alt * s))), freq=2.0, amort=0.42)
    qs, locs, escs, rots, centros, fatores = [], [], [], [], [], []
    seed = 300 + i
    for f in range(fa, fb + 1):
        t = f / FPS
        m = 1.0
        for tg, fac in cresce:
            if t >= tg:
                m *= 1 + (fac - 1) * C.mola(t - tg, 2.4, 0.4)
        empurra = Vector((0, 0, 0))
        for v0, v1, dv in ventos:
            if v0 <= t <= v1 + 0.6:
                env = min(1.0, (t - v0) / 0.25) if t <= v1 else max(0.0, 1 - (t - v1) / 0.6)
                empurra += dv * env * (1 + 0.12 * math.sin(2 * math.pi * 7 * t))
        alvo = cab[f - fa] + Vector((0.06 * math.sin(2 * math.pi * 0.5 * t), 0.0,
                                     (alt + 0.45 * k * (m - 1)) * s + 0.08 * math.sin(2 * math.pi * 0.7 * t + 1)))
        alvo += empurra
        pos = Vector(seg.passo(tuple(alvo), 1 / FPS))
        if t < ta:
            sc = 0.0
        else:
            sc = C.mola(t - ta, 2.4, 0.42)  # passa do tamanho e assenta
        if t >= tv:
            d = t - tv
            if d < 0.08:
                sc *= 1 + 0.14 * C.PRESETS["out_cubic"](d / 0.08)  # antecipação: incha antes de sumir
            elif d < 0.24:
                sc *= 1.14 * max(0.0, 1 - C.PRESETS["in_back"]((d - 0.08) / 0.16))
            else:
                sc = 0.0
        sc *= m * (1 + 0.025 * math.sin(2 * math.pi * 0.9 * t))
        jig = 0.12 * C.chute(t - ta, 3.2, 0.35) if t >= ta else 0.0
        for tg, _fac in cresce:
            if t >= tg:
                jig += 0.1 * C.chute(t - tg, 3.0, 0.35)
        vento_k = min(1.0, empurra.length / 1.2)
        sx = max(sc * (1 + jig + 0.25 * vento_k), 1e-3)
        sz = max(sc * (1 - jig - 0.18 * vento_k), 1e-3)
        qs.append(f + 1)
        locs.append(tuple(pos))
        escs.append((sx, sx, sz))
        rots.append((0.0, math.radians(-10 * (pos.x - alvo.x)), math.radians(4 * C.tremor(t, 0.3, seed))))
        centros.append(pos)
        fatores.append(m)
    b3d.assar_vec(ob, "location", qs, locs)
    b3d.assar_vec(ob, "scale", qs, escs)
    b3d.assar_vec(ob, "rotation_euler", qs, rots)

    # vira tempestade: escurece e pisca por dentro (relâmpago dentro da nuvem)
    if tt is not None:
        mt = ob.data.materials[0]
        nt = mt.node_tree
        cr = next(n for n in nt.nodes if n.type == "VALTORGB")
        bsdf = nt.nodes["Principled BSDF"]
        ie = _entrada(nt, bsdf, "Emission Strength")
        pa, pb = PALETAS_NUVEM[tipo0], PALETAS_NUVEM["tempestade"]
        for e in range(2):
            ca, cb = b3d.cor(pa[e]), b3d.cor(pb[e])
            vals = []
            for q in qs:
                u = C.PRESETS["easy_ease"](C.clamp(((q - 1) / FPS - tt) / 0.3))
                vals.append(tuple(x + (y - x) * u for x, y in zip(ca, cb, strict=False)))
            for ch in range(4):
                b3d.assar(nt, f'nodes["{cr.name}"].color_ramp.elements[{e}].color', ch, qs, [v[ch] for v in vals])
        piscas = PL.piscas_nuvem(tt, i, fb / FPS)  # a conferência lê os mesmos instantes (piscas_de_proposito)
        ems = []
        dur = PL.PISCA_NUVEM_S
        for q in qs:
            t = (q - 1) / FPS
            v = 0.16
            for tp in piscas:
                d = t - tp
                if 0 <= d < dur:
                    v += 3.0 * (1 - d / dur) * (1.0 if quadro60(d) != 2 else 0.3)
            ems.append(v)
        b3d.assar(nt, f'nodes["Principled BSDF"].inputs[{ie}].default_value', 0, qs, ems)

    if tipo0 == "olhos":  # nuvem branca que olha para a câmera (o fim): adesivo de olhos na frente
        img = PL.SAIDA / "texturas" / "olhos_nuvem.png"
        mo = cenarios.mat_imagem("olhos_nuvem", str(img), rough=0.6, relevo=0.0)
        mo.surface_render_method = "BLENDED"
        w = 1.25 * k
        pl = b3d.malha(f"olhos{i}", [(-w, 0, -w), (w, 0, -w), (w, 0, w), (-w, 0, w)], [(0, 1, 2, 3)],
                       loc=(0, -1.12 * k, 0.05 * k), mat=mo, parent=ob, uv=[(0, 0), (1, 0), (1, 1), (0, 1)])
        pl.visible_shadow = False
    if spec.get("chuva", True) and tipo0 != "olhos":
        chuva_nuvem(spec, i, qs, centros, fatores, cab[0].z + alt * s, k, ta, tv, fa, fb)
    if tv < 1e8:
        brilhos(i, qs, centros, tv, k)


def chuva_nuvem(spec, i, qs, centros, fatores, z_centro, k, ta, tv, fa, fb):
    # a coluna desce sem parar; o material corta acima da base da nuvem
    base_nuvem = z_centro - 0.55 * k
    v = 14.0
    tc0 = PL.at(spec["chuva_de"]) if spec.get("chuva_de") is not None else None
    t_ini = ta + 0.15 if ta > -5 else fa / FPS - 3.0
    if tc0 is not None:
        t_ini = max(t_ini, tc0)
    dur = (fb + 1) / FPS - t_ini
    alt = base_nuvem + v * dur + 2.0
    forte = spec.get("forte", 1.0)
    mch = mat_chuva(f"chuva_nuvem{i}", base_nuvem + 0.3 * k * (max(fatores) - 1), 0.5, 1.5)
    col = riscos(f"chuva_nuvem{i}", int(28 * alt * k * forte), 1.05 * k, alt, mch, comp=0.38, larg=0.0045,
                 semente=i, cilindrico=True)
    tt = PL.at(spec["tempestade"]) if spec.get("tempestade") is not None else None
    zc, forca, esc = [], [], []
    for f, c, m in zip(qs, centros, fatores, strict=False):
        t = (f - 1) / FPS
        z = base_nuvem - v * max(0.0, t - t_ini)
        zc.append((c.x, c.y, z))
        a = 0.5 * (1.0 if t < tv else max(0.0, 1 - (t - tv) / 0.25))
        if tc0 is not None:
            a *= C.clamp((t - tc0) / 0.2)
        if tt is not None and t >= tt:
            a *= 1 + 0.5 * C.clamp((t - tt) / 0.3)
        forca.append(a)
        esc.append((m, m, 1.0))
    b3d.assar_vec(col, "location", qs, zc)
    b3d.assar_vec(col, "scale", qs, esc)
    b3d.assar(mch.node_tree, 'nodes["Forca"].outputs[0].default_value', 0, qs, forca)
    if not spec.get("aneis", True):
        return
    # respingos no chão embaixo da nuvem (anéis que abrem e somem)
    anel_m = bpy.data.materials.new(f"anel{i}")
    anel_m.use_nodes = True
    anel_m.surface_render_method = "BLENDED"
    nt = anel_m.node_tree
    bb = nt.nodes["Principled BSDF"]
    bb.inputs["Base Color"].default_value = b3d.cor("#DDE8F4")
    bb.inputs["Emission Color"].default_value = b3d.cor("#DDE8F4")
    bb.inputs["Emission Strength"].default_value = 0.8
    oi = nt.nodes.new("ShaderNodeObjectInfo")
    nt.links.new(oi.outputs["Alpha"], bb.inputs["Alpha"])
    t_chao = t_ini + base_nuvem / v
    chao = spec.get("chao", 0.0)
    rnd = random.Random(40 + i)
    seg_n = 24
    for j in range(9):
        vs, fs = [], []
        for a in range(seg_n):
            ang = 2 * math.pi * a / seg_n
            vs += [(math.cos(ang), math.sin(ang), 0), (0.82 * math.cos(ang), 0.82 * math.sin(ang), 0)]
        for a in range(seg_n):
            p, q = 2 * a, 2 * ((a + 1) % seg_n)
            fs.append((p, q, q + 1, p + 1))
        anel = b3d.malha(f"anel{i}_{j}", vs, fs, mat=anel_m)
        anel.visible_shadow = False
        per = 0.42
        fase = rnd.uniform(0, per)
        a_loc, a_esc, a_cor = [], [], []
        alvo = (0.0, 0.0)
        ciclo_ant = -1
        for f, c, m in zip(qs, centros, fatores, strict=False):
            t = (f - 1) / FPS
            if t < t_chao + fase or t > tv + 0.3:
                a_loc.append((c.x, c.y, chao + 0.02))
                a_esc.append((1e-3, 1e-3, 1.0))
                a_cor.append(0.0)
                continue
            ciclo = int((t - t_chao - fase) / per)
            u = ((t - t_chao - fase) % per) / per
            if ciclo != ciclo_ant:
                r = 0.95 * k * math.sqrt(rnd.random())
                a = rnd.uniform(0, 2 * math.pi)
                alvo = (r * math.cos(a), r * math.sin(a))
                ciclo_ant = ciclo
            raio = 0.06 + 0.32 * C.PRESETS["out_cubic"](u)
            a_loc.append((c.x + alvo[0] * m, c.y + alvo[1] * m, chao + 0.025))
            a_esc.append((raio, raio, 1.0))
            a_cor.append(0.75 * (1 - u))
        b3d.assar_vec(anel, "location", qs, a_loc)
        b3d.assar_vec(anel, "scale", qs, a_esc)
        b3d.assar(anel, "color", 3, qs, a_cor)


def brilhos(i, qs, centros, tv, k):
    """Estrelinhas quando a nuvem some (a fumacinha ao aparecer saiu: parecia bola de neve)."""
    brilho = b3d.material("brilho_estrela", "#FFE45A", emit="#FFD83A", emit_k=6.0, rough=0.5)
    rnd2 = random.Random(77 + i)
    for j in range(12):
        a = 2 * math.pi * j / 12 + rnd2.uniform(-0.2, 0.2)
        dirv = Vector((math.cos(a), rnd2.uniform(-0.3, 0.3), math.sin(a)))
        est = estrela_obj(f"estrela{i}_{j}", brilho, 0.24 * rnd2.uniform(0.8, 1.3))
        ls, es, rs = [], [], []
        for f, c in zip(qs, centros, strict=False):
            d = (f - 1) / FPS - tv - 0.05
            if 0 <= d <= 0.55:
                u = d / 0.55
                ls.append(tuple(c + dirv * (0.3 + 2.3 * C.PRESETS["out_cubic"](u)) * k))
                r = k * (C.PRESETS["out_back"](min(1.0, u * 4)) if u < 0.25 else 1 - C.PRESETS["in_cubic"]((u - 0.25) / 0.75))
            else:
                ls.append(tuple(c))
                r = 1e-3
            es.append((max(r, 1e-3),) * 3)
            rs.append((0.0, math.radians(360 * d * (1 if j % 2 else -1)), 0.0))
        b3d.assar_vec(est, "location", qs, ls)
        b3d.assar_vec(est, "scale", qs, es)
        b3d.assar_vec(est, "rotation_euler", qs, rs)


def chuva_global(fa: int, fb: int, dens: float, area=(-16, 22, -4, 26), de=None, ate=None):
    """Chuva no cenário inteiro; de/até ligam e desligam (some em 0,3 s)."""
    v = 18.0
    dur = (fb - fa + 2) / FPS
    alt = 26.0 + v * dur + 2.0
    m = mat_chuva("chuva_global", 60.0, 0.55 * dens, 1.0)
    w = (area[1] - area[0]) * (area[3] - area[2]) / (38 * 30)
    ob = riscos("chuva_global", int(0.16 * 38 * 30 * alt * dens * w), area, alt, m, comp=0.6, larg=0.008,
                semente=9)
    qs = list(range(fa + 1, fb + 2))
    b3d.assar_vec(ob, "location", qs, [(0.0, 0.0, -v * (f - 1 - fa) / FPS) for f in qs])
    if de is not None or ate is not None:
        t0 = PL.at(de) if de is not None else -1e9
        t1 = PL.at(ate) if ate is not None else 1e9
        vals = []
        for q in qs:
            t = (q - 1) / FPS
            vals.append(0.55 * dens * C.clamp((t - t0) / 0.3) * (1 - C.clamp((t - t1) / 0.3)))
        b3d.assar(m.node_tree, 'nodes["Forca"].outputs[0].default_value', 0, qs, vals)


# ------------------------------------------------------------------------------------------------ raio, céu, efeitos
CLARAO = [0.9, 0.6, 0.6, 0.32, 0.32, 0.15, 0.15, 0.05, 0.0, 0.0, 0.75, 0.48, 0.48, 0.22, 0.22, 0.08, 0.08, 0.0]


def quadro60(dt: float) -> int:
    """Quadro do instante dt contado a 60 qps (as tabelas do estudo são a 60 qps); a 30 qps pula de 2 em 2."""
    return int(math.floor(dt * FPS + 1e-6) * 60 // FPS)


def clarao(dt: float) -> float:
    """Clarão do raio (estudo: sobe em 1 quadro, 2º pulso ~10 quadros depois, cai em degraus)."""
    f = quadro60(dt)
    return CLARAO[f] if 0 <= f < len(CLARAO) else 0.0


def segmento(nome, p0, p1, r, mat):
    p0, p1 = Vector(p0), Vector(p1)
    d = p1 - p0
    ob = b3d.cilindro(nome, r, d.length, loc=(p0 + p1) / 2, mat=mat, segs=6)
    ob.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
    ob.visible_shadow = False
    return ob


def raios(lista, fa: int, fb: int):
    """Raios: zigue-zague de cilindros brilhando + luz de clarão. Devolve a função clarão(t) da cena."""
    tempos = []
    qs = list(range(fa + 1, fb + 2))
    for j, r in enumerate(lista):
        t0 = PL.at(r[0])
        x, y = r[1]
        forca = r[2] if len(r) > 2 else 1.0
        tempos.append((t0, forca))
        rnd = random.Random(500 + j)
        m = bpy.data.materials.new(f"raio{j}")
        m.use_nodes = True
        m.surface_render_method = "BLENDED"
        nt = m.node_tree
        bb = nt.nodes["Principled BSDF"]
        bb.inputs["Base Color"].default_value = b3d.cor("#FFFFFF")
        bb.inputs["Emission Color"].default_value = b3d.cor("#E6EEFF")
        bb.inputs["Emission Strength"].default_value = 60.0
        val = nt.nodes.new("ShaderNodeValue")
        val.name = "Forca"
        nt.links.new(val.outputs[0], bb.inputs["Alpha"])
        topo = Vector((x + rnd.uniform(-4, 4), y + rnd.uniform(2, 6), 48.0))
        pts = [topo, Vector((x, y, 0.0))]
        disp = 7.0
        for _ in range(5):
            novo = [pts[0]]
            for a, b in zip(pts, pts[1:], strict=False):
                mm = (a + b) / 2
                mm += Vector((rnd.uniform(-disp, disp), rnd.uniform(-disp * 0.4, disp * 0.4), 0))
                novo += [mm, b]
            pts = novo
            disp *= 0.55
        for kk, (a, b) in enumerate(zip(pts, pts[1:], strict=False)):
            segmento(f"raio{j}_{kk}", a, b, 0.16, m)
        k0 = len(pts) // 3
        p = pts[k0]
        for kk in range(6):  # galho
            q = p + Vector((rnd.uniform(-2.5, 2.5), rnd.uniform(-0.5, 0.5), -rnd.uniform(2.5, 4.5)))
            segmento(f"raio{j}_g{kk}", p, q, 0.08, m)
            p = q
        b3d.assar(m.node_tree, 'nodes["Forca"].outputs[0].default_value', 0, qs,
                  [min(1.0, 1.6 * clarao((q - 1) / FPS - t0)) for q in qs])
    if not tempos:
        return lambda t: 0.0
    d = bpy.data.lights.new("clarao", "SUN")
    d.color = b3d.cor("#DCE6FF")[:3]
    d.angle = math.radians(8)
    o = bpy.data.objects.new("clarao", d)
    b3d.colecao().objects.link(o)
    o.rotation_euler = (math.radians(35), 0, math.radians(20))

    def fl(t):
        return sum(fz * clarao(t - t0) for t0, fz in tempos)
    b3d.assar(d, "energy", 0, qs, [9.0 * fl((q - 1) / FPS) for q in qs])
    return fl


def anima_ceu(info: dict, chaves, flash, fa: int, fb: int):
    """Clima animado (tempestade -> sol...): cores do céu, força do fundo, sol e lâmpadas, com o clarão dos raios
    somado. info["clima"] = {ramp, bg, sol, luzes, paletas{nome: {ceu: [hex..], forca, sol, sol_cor, luzes}}}."""
    cl = info.get("clima")
    if not cl:
        return
    pal = {n: dict(ceu=[b3d.cor(c) for c in p["ceu"]], forca=p["forca"], sol=p["sol"], sol_cor=b3d.cor(p["sol_cor"]),
                   luzes=p.get("luzes", 1.0)) for n, p in cl["paletas"].items()}
    seq = [(PL.at(c[0]) if i else -1e9, c[1], c[2] if len(c) > 2 else 0.5) for i, c in enumerate(chaves)]
    qs = list(range(fa + 1, fb + 2))

    def mistura(a, b, u):
        return dict(ceu=[tuple(x + (y - x) * u for x, y in zip(ca, cb, strict=False)) for ca, cb in zip(a["ceu"], b["ceu"], strict=False)],
                    forca=a["forca"] + (b["forca"] - a["forca"]) * u, sol=a["sol"] + (b["sol"] - a["sol"]) * u,
                    sol_cor=tuple(x + (y - x) * u for x, y in zip(a["sol_cor"], b["sol_cor"], strict=False)),
                    luzes=a["luzes"] + (b["luzes"] - a["luzes"]) * u)

    def estado(t):
        out = pal[seq[0][1]]
        for t0, nome, dur in seq[1:]:
            if t >= t0:
                out = mistura(out, pal[nome], C.PRESETS["easy_ease"](C.clamp((t - t0) / max(dur, 1e-3))))
        return out
    ests = [estado((q - 1) / FPS) for q in qs]
    fls = [flash((q - 1) / FPS) for q in qs]
    w = bpy.context.scene.world
    nt = w.node_tree
    ramp = cl["ramp"]
    for e in range(len(ramp.color_ramp.elements)):
        for ch in range(4):
            b3d.assar(nt, f'nodes["{ramp.name}"].color_ramp.elements[{e}].color', ch, qs,
                      [es["ceu"][e][ch] for es in ests])
    b3d.assar(nt, f'nodes["{cl["bg"].name}"].inputs[1].default_value', 0, qs,
              [es["forca"] * (1 + 2.2 * fv) for es, fv in zip(ests, fls, strict=False)])
    sol = cl["sol"].data
    b3d.assar(sol, "energy", 0, qs, [es["sol"] for es in ests])
    for ch in range(3):
        b3d.assar(sol, "color", ch, qs, [es["sol_cor"][ch] for es in ests])
    for lz, e0 in cl.get("luzes", []):
        b3d.assar(lz.data, "energy", 0, qs, [e0 * es["luzes"] for es in ests])


def ceu_clarao(flash, fa: int, fb: int):
    """Sem clima animado: só o clarão dos raios no fundo."""
    w = bpy.context.scene.world
    bg = w.node_tree.nodes.get("Background")
    if bg is None:
        return
    base = bg.inputs[1].default_value
    qs = list(range(fa + 1, fb + 2))
    b3d.assar(w.node_tree, 'nodes["Background"].inputs[1].default_value', 0, qs,
              [base * (1 + 2.2 * flash((q - 1) / FPS)) for q in qs])


def gira(objs, fa: int, fb: int):
    qs = list(range(fa + 1, fb + 2))
    for ob, eixo, vps in objs:
        r0 = tuple(ob.rotation_euler)
        vals = []
        for q in qs:
            r = list(r0)
            r[eixo] += 2 * math.pi * vps * (q - 1) / FPS
            vals.append(tuple(r))
        b3d.assar_vec(ob, "rotation_euler", qs, vals)


def fade_alpha(mat, t_ini: float, dur: float, fa: int, fb: int, alvo: float = 1.0):
    qs = list(range(fa + 1, fb + 2))
    b3d.assar(mat.node_tree, 'nodes["Forca"].outputs[0].default_value', 0, qs,
              [alvo * C.PRESETS["easy_ease"](C.clamp(((q - 1) / FPS - t_ini) / dur)) for q in qs])


def pingos(cab: list, s: float, fa: int, fb: int, raio: float = 1.45, n: int = 14, altura: float = 0.72):
    """Gotas pingando da aba do chapéu (a nuvem escondida embaixo dele)."""
    m = b3d.material("gota", "#DCEBFA", emit="#E8F3FF", emit_k=0.8, rough=0.05, spec=0.9, alpha=0.75)
    rnd = random.Random(61)
    qs = list(range(fa + 1, fb + 2))
    for j in range(n):
        ob = b3d.esfera(f"gota{j}", 0.07, mat=m, escala=(1, 1, 1.6), segs=(10, 6))
        ob.visible_shadow = False
        locs, escs = [], []
        t_queda = rnd.uniform(0, 1.2)
        ang = rnd.uniform(0, 2 * math.pi)
        z_ini = None
        for q in qs:
            t = (q - 1) / FPS
            c = cab[q - 1 - fa]
            if t >= t_queda + 1.3:  # recomeça em outro ponto da aba
                t_queda = t + rnd.uniform(0.05, 0.5)
                ang = rnd.uniform(0, 2 * math.pi)
                z_ini = None
            d = t - t_queda
            px, py = c.x + raio * s * math.cos(ang), c.y + raio * s * math.sin(ang)
            if d < 0:  # gota inchando na borda
                g = C.clamp(1 + d / 0.35)
                locs.append((px, py, c.z + altura * s - 0.05))
                escs.append((0.4 + 0.6 * g,) * 3)
            else:
                if z_ini is None:
                    z_ini = c.z + altura * s - 0.05
                z = z_ini - 0.5 * 30.0 * d * d
                if z < 0.02:
                    locs.append((px, py, 0.02))
                    escs.append((1e-3,) * 3)
                else:
                    locs.append((px, py, z))
                    escs.append((0.8, 0.8, 1.0 + min(2.2, 6 * d)))
        b3d.assar_vec(ob, "location", qs, locs)
        b3d.assar_vec(ob, "scale", qs, escs)


def tremula(bandeiras, fa, fb):
    qs = list(range(fa + 1, fb + 2))
    for i, b in enumerate(bandeiras):
        yaw = b.rotation_euler.z
        vals = [(math.radians(16 * C.fbm((f - 1) / FPS * 1.6 + i * 0.37, 500 + i, 2) + 6), 0.0, yaw) for f in qs]
        b3d.assar_vec(b, "rotation_euler", qs, vals)


# ------------------------------------------------------------------------------------------------ câmera
def alvo_em(spec, nome_set: str, cabecas: dict, trajs: dict, f_ref: int, fa: int, t: float) -> Vector:
    """Ponto (x, y, z) ou (pessoa, dz[, (dx, dy, dz)]): cabeça da pessoa no começo do plano; se ela anda, o
    caminho dela (sem o sobe-e-desce dos passos)."""
    if not isinstance(spec[0], str):
        return Vector(spec)
    nome, dz = spec[0], spec[1]
    off = Vector(spec[2]) if len(spec) > 2 else Vector((0, 0, 0))
    if nome in trajs:
        s = PL.PERS[nome].get("escala", 1.0)
        b = Vector(trajs[nome](t))
        return b + Vector((0, 0, r6.altura_cabeca(s) + dz)) + off
    cab = cabecas[nome]
    return cab[min(max(0, f_ref - fa), len(cab) - 1)] + Vector((0, 0, dz)) + off


def anima_camera(p: dict, nome_set: str, cabecas: dict, trajs: dict, fa: int):
    c = p["cam"]
    cd = bpy.data.cameras.new(f"cam{p['i']}")
    cd.sensor_width = 36.0
    cd.clip_start = 0.1
    cd.clip_end = 600.0
    ob = bpy.data.objects.new(f"cam{p['i']}", cd)
    b3d.colecao().objects.link(ob)
    ob.rotation_mode = "QUATERNION"
    socos = [(PL.at(ts), kk) for ts, kk in c.get("socos", [])]
    tremores = [(PL.at(ts), kk) for ts, kk in c.get("tremores", [])]
    mao = c.get("mao", 1.0)
    seed = 100 + 13 * p["i"]
    dur = p["t1"] - p["t0"]
    qs, locs, quats, lentes, focos = [], [], [], [], []
    prev = None
    # "segue": o operador acompanha o pulo/agachamento da pessoa com um pouco de atraso (mola amortecida)
    segue = c.get("segue")
    if segue:
        cab = cabecas[segue[0]]
        ref = cab[min(max(0, p["f0"] - fa), len(cab) - 1)].z
        seg = C.Seguidor(0.0, freq=2.2, amort=0.75)
    rol = c.get("rol", (0.0, 0.0))
    for f in range(p["f0"], p["f1"] + 1):
        t = f / FPS
        e = C.curva(c["perfil"], (t - p["t0"]) / dur, dur)
        yaw = math.radians(C.lerp(c["yaw"][0], c["yaw"][1], e))
        pitch = math.radians(C.lerp(c["pitch"][0], c["pitch"][1], e))
        dist = C.lerp(c["dist"][0], c["dist"][1], e)
        lente = C.lerp(c["lente"][0], c["lente"][1], e)
        a0 = alvo_em(c["alvo"], nome_set, cabecas, trajs, p["f0"], fa, t)
        a1 = alvo_em(c.get("alvo1", c["alvo"]), nome_set, cabecas, trajs, p["f0"], fa, t)
        alvo = a0.lerp(a1, e)
        if segue:
            zc = cab[min(max(0, f - fa), len(cab) - 1)].z
            alvo = alvo + Vector((0.0, 0.0, seg.passo((zc - ref) * segue[1], 1 / FPS)))
        pan = tilt = 0.0
        rl = C.lerp(rol[0], rol[1], e)
        for ts, kk in socos:
            dist *= 1 - kk * C.chute(t - ts, 3.2, 0.45)
            d = t - ts
            if d >= 0:
                env = math.exp(-d / 0.12) * kk * 18
                pan += env * C.ruido(t * 22, seed + 5)
                tilt += env * C.ruido(t * 19, seed + 6)
        for ts, kk in tremores:  # chacoalhão forte (raio caindo perto)
            d = t - ts
            if d >= 0:
                env = math.exp(-d / 0.3) * kk
                pan += 2.6 * env * C.ruido(t * 17, seed + 8)
                tilt += 2.2 * env * C.ruido(t * 15, seed + 9)
                rl += 1.6 * env * C.ruido(t * 13, seed + 10)
        amp = 0.45 * mao * (35.0 / lente)  # câmera na mão: lente longa amplia o tremor, então tremor menor
        pan += amp * C.fbm(t * 0.9 * (1.5 if mao > 1.2 else 1.0), seed, 2)
        tilt += 0.8 * amp * C.fbm(t * 0.75 * (1.5 if mao > 1.2 else 1.0), seed + 1, 2)
        rl += 0.5 * amp * C.fbm(t * 0.6, seed + 2, 2)
        pos = alvo + dist * Vector((math.sin(yaw) * math.cos(pitch), -math.cos(yaw) * math.cos(pitch), math.sin(pitch)))
        q = b3d.mira(pos, alvo, rl, (pan, tilt))
        if prev is not None and q.dot(prev) < 0:
            q.negate()
        prev = q
        qs.append(f + 1)
        locs.append(tuple(pos))
        quats.append(tuple(q))
        lentes.append(lente)
        focos.append((pos - alvo).length)
    b3d.assar_vec(ob, "location", qs, locs)
    b3d.assar_vec(ob, "rotation_quaternion", qs, quats, n=4)
    b3d.assar(cd, "lens", 0, qs, lentes)
    if c.get("dof"):
        cd.dof.use_dof = True
        cd.dof.aperture_fstop = c["dof"]
        b3d.assar(cd, "dof.focus_distance", 0, qs, focos)
    return ob


# ------------------------------------------------------------------------------------------------ principal
# o que não tampa rosto: chuva, nuvem, anéis dos pingos, raio, poça, sol
TRANSPARENTES = ("chuva", "pingo", "nuvem", "anel", "raio", "gota", "respingo", "poca", "sol")


def obstaculo(sc, dg, cam: Vector, alvo: Vector, nome: str) -> str | None:
    """O que o raio da câmera até `alvo` (a cabeça de `nome`) acerta antes dela; None se chega nela."""
    d = alvo - cam
    resta = d.length
    d.normalize()
    origem = cam.copy()
    for _ in range(16):
        ok, loc, normal, _, ob, _ = sc.ray_cast(dg, origem, d, distance=max(0.0, resta - 0.05))
        if not ok:
            return None
        if ob.name.startswith(f"{nome}_"):  # a própria pessoa (cabelo, chapéu, objeto na mão)
            return None
        if any(t in ob.name.lower() for t in TRANSPARENTES):
            andou = (loc - origem).length + 0.01
            origem, resta = loc + d * 0.01, resta - andou
            continue
        if normal.dot(d) > 0:  # bateu por dentro: a câmera está dentro do objeto
            return f"câmera dentro de {ob.name}"
        return ob.name
    return None


def mira(planos: list[dict], cams: dict, cabecas: dict, fa: int, saida: str) -> None:
    """Conferência da câmera com raios: do começo e do fim de cada plano, o caminho até o rosto de quem está em foco
    tem de estar livre (sem parede, balcão ou outro boneco) e a câmera não pode estar dentro de nada."""
    sc = bpy.context.scene
    out = {}
    for p in planos:
        probs = []
        for f in sorted({p["f0"], max(p["f0"], p["f1"] - 1)}):
            sc.frame_set(f + 1)
            dg = bpy.context.evaluated_depsgraph_get()
            cam = cams[p["i"]].matrix_world.translation.copy()
            quando = "começo" if f == p["f0"] else "fim"
            for nome in p.get("foco") or list(p.get("faces", {})):
                if nome not in cabecas:
                    continue
                cab = cabecas[nome]
                obst = obstaculo(sc, dg, cam, cab[min(max(0, f - fa), len(cab) - 1)], nome)
                if obst:
                    probs.append(f"{obst} na frente do rosto de {nome} ({quando})" if not obst.startswith("câmera")
                                 else f"{obst} ({quando})")
        out[str(p["i"])] = list(dict.fromkeys(probs))
        print(f"mira plano {p['i']}: {'; '.join(out[str(p['i'])]) or 'ok'}", flush=True)
    Path(saida).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


def main():
    nome_set = ARGS[0]
    escala = float(opt("--escala", "1.0"))
    amostras = int(opt("--amostras", "24"))
    sc = preparar(escala, amostras)
    fa, fb = PL.faixa(nome_set)
    nq = PL.n_quadros()
    cfg_set = PL.SETS[nome_set]
    boca = json.loads((PL.SAIDA / "boca.json").read_text(encoding="utf-8"))
    texturas = {"sueter": str(PL.SAIDA / "texturas" / "sueter.png"), "pasta": str(PL.SAIDA / "texturas")}
    t0 = time.time()
    info = CEN[cfg_set.get("cenario", nome_set)](texturas, **cfg_set.get("opcoes", {}))
    rigs, cabecas, trajs, giram = {}, {}, {}, list(info.get("giram", []))
    for nome, cfg in cfg_set["pers"].items():
        img = PL.SAIDA / "rostos" / nome / f"r_{fa + 1:05d}.png"
        rig = r6.boneco(nome, PL.spec_pers(nome, cfg), str(img), quadros=nq + 2)
        rigs[nome] = rig
        if cfg.get("trajeto"):
            trajs[nome] = trilha_de(cfg["trajeto"])
        cabecas[nome] = anima_pers(nome, rig, cfg, fa, fb, boca)
        giram += monta_props(nome, rig, cfg)
        if cfg.get("pingos"):
            pingos(cabecas[nome], rig["escala"], fa, fb)
    if nome_set == "casa":
        cenarios.sueter("sueter", texturas["sueter"], rigs["homem"]["corpo"], (0.0, -1.62, 3.6))
    if nome_set == "salao":
        ferramentas(rigs["cabeleireiro"])
    monta_props_cena(cfg_set.get("props_cena", []))
    for i, ns in enumerate(cfg_set.get("nuvens", [])):
        anima_nuvem(ns, i, cabecas, fa, fb, nome_set)
    cg = cfg_set.get("chuva_global")
    if cg:
        if isinstance(cg, dict):
            chuva_global(fa, fb, cg.get("dens", 0.5), cg.get("area", (-16, 22, -4, 26)), cg.get("de"), cg.get("ate"))
        else:
            chuva_global(fa, fb, cg)
    flash = raios(cfg_set.get("raios", []), fa, fb)
    if cfg_set.get("clima"):
        anima_ceu(info, cfg_set["clima"], flash, fa, fb)
    elif cfg_set.get("raios"):
        ceu_clarao(flash, fa, fb)
    if info.get("bandeiras"):
        tremula(info["bandeiras"], fa, fb)
    if giram:
        gira(giram, fa, fb)
    for chave, (t_ini, dur) in cfg_set.get("aparece", {}).items():  # objetos do cenário que surgem (arco-íris)
        if info.get(chave) is not None:
            fade_alpha(info[chave], PL.at(t_ini), dur, fa, fb)
    if cfg_set.get("anima") and info.get("anima"):
        info["anima"](cfg_set["anima"], fa, fb)
    planos = [p for p in PL.planos() if p["set"] == nome_set]
    so = opt("--planos")
    if so:
        planos = [p for p in planos if str(p["i"]) in so.split(",")]
    cams = {p["i"]: anima_camera(p, nome_set, cabecas, trajs, fa) for p in planos}
    print(f"montado em {time.time() - t0:.1f}s; {len(bpy.data.objects)} objetos", flush=True)
    if opt("--mira"):
        mira(planos, cams, cabecas, fa, opt("--mira"))
        return
    if opt("--salvar"):
        bpy.ops.wm.save_as_mainfile(filepath=opt("--salvar"))
    amostra = opt("--amostra")
    if amostra:
        for ts in amostra.split(","):
            t = float(ts)
            f = round(t * FPS)
            p = next((p for p in planos if p["f0"] <= f < p["f1"]), None)
            if p is None:
                print(f"amostra {t:.2f}s fora dos planos de {nome_set}")
                continue
            sc.camera = cams[p["i"]]
            sc.frame_set(f + 1)
            sc.render.filepath = str(PL.SAIDA / f"amostra_{t:05.2f}.png")
            t1 = time.time()
            bpy.ops.render.render(write_still=True)
            print(f"amostra {t:.2f}s (plano {p['i']}) em {time.time() - t1:.1f}s")
        return
    # --saida PASTA (outra pasta de quadros), --limite N (só os N primeiros quadros de cada plano),
    # --passo K (um quadro a cada K): para medir tempo e para prévia rápida sem mexer nos quadros do vídeo
    pasta = Path(opt("--saida")) if opt("--saida") else PL.SAIDA / "quadros"
    pasta.mkdir(parents=True, exist_ok=True)
    limite, passo = int(opt("--limite", "0")), int(opt("--passo", "1"))
    marcas: list[float] = []
    bpy.app.handlers.render_write.append(lambda *_: marcas.append(time.time()))
    for p in planos:
        sc.camera = cams[p["i"]]
        sc.frame_start = p["f0"] + 1
        sc.frame_end = min(p["f1"], p["f0"] + limite) if limite else p["f1"]
        sc.frame_step = passo
        sc.render.filepath = str(pasta / f"p{p['i']:03d}" / "q_#####")
        marcas.clear()
        t1 = time.time()
        bpy.ops.render.render(animation=True)
        n = max(1, len(marcas))
        dts = sorted(b - a for a, b in zip(marcas, marcas[1:], strict=False))
        med = f", 1º {marcas[0] - t1:.1f}s, mediana {dts[len(dts) // 2]:.2f}s" if dts else ""
        print(f"plano {p['i']}: {n} quadros em {time.time() - t1:.0f}s ({(time.time() - t1) / n:.2f}s/quadro{med})",
              flush=True)


main()
