"""Encenação automática (fase 1 da ADR 0005): catálogo, câmera automática e compilador da decupagem."""
from __future__ import annotations

import ast
import json
import math
from pathlib import Path

import numpy as np
import pytest

from studio.engine3d import camera as C
from studio.engine3d import catalogo as K
from studio.engine3d import compila as CP
from studio.engine3d import decals, formato

R6 = Path(__file__).resolve().parents[1] / "studio" / "engine3d" / "blender" / "r6.py"

FALA = [
    ("narrador", "Na padaria do seu Jorge, ninguém paga com dinheiro."),
    ("ana", "Bom dia! Um pão, por favor."),
    ("jorge", "Custa três elogios."),
    ("ana", "Seu bigode é lindo, seu bolo é perfeito e seu avental é muito limpo!"),
    ("jorge", "Leva dois!"),
    ("narrador", "Desde então, a cidade inteira ficou mais educada."),
    ("narrador", "Menos o Beto. Ele passa fome até hoje."),
]


def _palavras():
    out, t = [], 0.2
    for who, frase in FALA:
        for w in frase.split():
            out.append({"text": w, "start": round(t, 3), "end": round(t + 0.36, 3), "who": who})
            t += 0.42
        t += 0.3
    return out, round(t + 0.4, 3)


def _figura(nome, **kw):
    base = {"nome": nome, "pele": "#E9A774", "cabelo": "curto", "cor_cabelo": "#3A2412", "tronco": "#3A5DB5",
            "calca": "#2F3E66", "sapato": "#F2F2F2", "manga": "curta", "extras": [], "porte": "adulto"}
    return {**base, **kw}


def _plano(palavra, cena, tipo, foco, **kw):
    base = {"palavra": palavra, "cena": cena, "tipo": tipo, "foco": foco, "de": "", "lado": "frente",
            "movimento": "aproxima", "rostos": [], "acoes": [], "poses": []}
    return {**base, **kw}


def _rosto(quem, expressao, palavra=-1):
    return {"quem": quem, "expressao": expressao, "palavra": palavra}


def _dados():
    return {
        "titulo": "A padaria do elogio",
        "elenco": [
            _figura("ana", cabelo="longo", tronco="#D94F6B"),
            _figura("jorge", pele="#C68642", cabelo="careca", tronco="#FFFFFF", extras=["avental", "chapeu_chef"]),
            _figura("beto", cabelo="baguncado", manga="longa", extras=["moletom"], porte="adolescente"),
        ],
        "cenas": [
            {"id": "rua_ana", "cenario": "rua_loja", "clima": "", "nuvens": [],
             "lugares": [{"quem": "ana", "marca": "calcada_esq", "olha": "camera", "objeto": ""}]},
            {"id": "padaria", "cenario": "padaria", "clima": "", "nuvens": [],
             "lugares": [{"quem": "ana", "marca": "frente_do_balcao", "olha": "jorge", "objeto": ""},
                         {"quem": "jorge", "marca": "atras_do_balcao", "olha": "ana", "objeto": ""}]},
            {"id": "rua_beto", "cenario": "rua", "clima": "tempestade",
             "nuvens": [{"quem": "beto", "tipo": "chuva"}],
             "lugares": [{"quem": "beto", "marca": "calcada", "olha": "", "objeto": "guarda_chuva"}]},
        ],
        "planos": [
            _plano(0, "rua_ana", "aberto", [], rostos=[_rosto("ana", "sorriso")]),
            _plano(5, "padaria", "geral", ["ana", "jorge"], rostos=[_rosto("jorge", "orgulho")]),
            _plano(9, "padaria", "close", ["ana"], rostos=[_rosto("ana", "sorrisao")],
                   acoes=[{"quem": "ana", "acao": "acena", "de": 9, "ate": 10}]),
            _plano(15, "padaria", "ombro", ["jorge"], de="ana", rostos=[_rosto("jorge", "deboche")],
                   poses=[{"quem": "jorge", "pose": "bracos_cruzados"}]),
            _plano(18, "padaria", "close", ["ana"], lado="esquerda",
                   rostos=[_rosto("ana", "nervoso"), _rosto("ana", "sorrisao", 27)],
                   acoes=[{"quem": "ana", "acao": "nervoso", "de": 18, "ate": 26}]),
            _plano(32, "padaria", "close", ["jorge"], rostos=[_rosto("jorge", "choro_feliz")],
                   acoes=[{"quem": "jorge", "acao": "pulo", "de": 32, "ate": 32}],
                   poses=[{"quem": "jorge", "pose": "bracos_abertos"}]),
            _plano(34, "rua_ana", "medio", ["ana"], movimento="afasta", rostos=[_rosto("ana", "sorrisao")],
                   acoes=[{"quem": "ana", "acao": "balanco", "de": 34, "ate": 41}]),
            _plano(42, "rua_beto", "medio", ["beto"], rostos=[_rosto("beto", "emburrado")],
                   acoes=[{"quem": "beto", "acao": "bufa", "de": 44, "ate": 44}]),
            _plano(45, "rua_beto", "close", ["beto"], movimento="parado", rostos=[_rosto("beto", "triste")],
                   acoes=[{"quem": "beto", "acao": "treme", "de": 45, "ate": 49}]),
        ],
    }


def _dec(dados=None):
    return CP.Decupagem.model_validate(dados or _dados())


# ---------------------------------------------------------------------------------------------------- catálogo
def _constantes_r6() -> dict[str, float]:
    arvore = ast.parse(R6.read_text(encoding="utf-8"))
    out = {}
    for no in arvore.body:
        if isinstance(no, ast.Assign):
            alvos = no.targets[0]
            nomes = [alvos.id] if isinstance(alvos, ast.Name) else [getattr(t, "id", "") for t in alvos.elts] \
                if isinstance(alvos, ast.Tuple) else []
            try:
                valores = ast.literal_eval(no.value)
            except ValueError:
                continue
            valores = valores if isinstance(valores, tuple) else (valores,)
            out.update({n: v for n, v in zip(nomes, valores, strict=False) if isinstance(v, (int, float))})
    return out


def test_medidas_da_camera_batem_com_o_boneco():
    r6 = _constantes_r6()
    assert C.ALTURA_CABECA == pytest.approx(r6["PESCOCO_Z"] + r6["CABECA_DZ"])
    assert C.ALTURA_OMBRO == pytest.approx(r6["PESCOCO_Z"])
    assert (C.CAB_R, C.CAB_H) == (r6["CAB_R"], r6["CAB_H"])


def test_catalogo_so_cita_o_que_existe():
    for nome, cen in K.CENARIOS.items():
        assert cen.marcas, nome
        assert cen.cam[0] < cen.cam[1] and cen.cam[2] > 5, nome
        for m in cen.marcas.values():
            assert m.pose in K.POSES, (nome, m.pose)
            for ev in m.eventos:
                assert ev[0] in formato.EVENTOS
    for pose in (*K.POSES_EM_PE, *K.POSES_SENTADO):
        assert pose in K.POSES
    for juntas in K.POSES.values():
        assert set(juntas) <= formato.JUNTAS
    for _, juntas, _ in K.OBJETOS.values():
        assert set(juntas) <= formato.JUNTAS
    assert set(K.EXPRESSOES) <= set(decals.EXPR)
    assert {a for a in K.ACOES} <= formato.EVENTOS


# ---------------------------------------------------------------------------------------------------- câmera
def _conversa():
    m1, m2 = K.CENARIOS["rua"].marcas["calcada_esq"], K.CENARIOS["rua"].marcas["calcada_dir"]
    return C.Pessoa("ana", m1.pos, m1.yaw), C.Pessoa("beto", m2.pos, m2.yaw)


def test_projecao_bate_com_a_convencao_do_blender():
    alvo = np.array([0.0, 0.0, 4.0])
    cam = C.posicao(alvo, 0, 0, 10)
    assert cam == pytest.approx([0, -10, 4])  # yaw 0: câmera em -Y
    lente = 36.0  # 36 mm no sensor de 36: a 10 de distância cabem 10 de altura
    assert C.projeta(alvo, cam, alvo, lente)[:2] == pytest.approx((0.0, 0.5))
    assert C.projeta(alvo + [0, 0, 5], cam, alvo, lente)[1] == pytest.approx(0.0)  # topo da tela
    x, _, _ = C.projeta(alvo + [5 * C.ASPECTO, 0, 0], cam, alvo, lente)
    assert x == pytest.approx(1.0)  # +X fica à direita
    assert C.posicao(alvo, 90, 0, 10)[0] == pytest.approx(10)  # yaw positivo vai para +X


def test_rosto_e_cabeca_da_pessoa():
    p = C.Pessoa("a", (1.0, 2.0, 0.5), yaw=90, escala=0.5)
    assert p.cabeca() == pytest.approx([1.0, 2.0, 0.5 + C.ALTURA_CABECA * 0.5])
    assert p.rosto() == pytest.approx([1.0, 0.0, 0.0])  # yaw 90 olha para +X
    deitado = C.Pessoa("d", (0.0, 0.0, 0.0), rot=(-50.0, 0.0, 0.0))
    assert deitado.cabeca()[1] > 3 and deitado.cabeca()[2] < C.ALTURA_CABECA  # inclina para trás (+Y)
    assert deitado.rosto()[2] == pytest.approx(math.sin(math.radians(50)))  # e olha para cima
    # a cabeça virada gira em volta do eixo do corpo: em pé, como o yaw; deitado, continua olhando para cima
    assert C.Pessoa("a", (0.0, 0.0, 0.0), giro=90).rosto() == pytest.approx([1.0, 0.0, 0.0])
    virado = C.Pessoa("d", (0.0, 0.0, 0.0), rot=(-50.0, 0.0, 0.0), giro=90)
    assert virado.rosto() == pytest.approx([1.0, 0.0, 0.0])
    assert C.Pessoa("d", (0.0, 0.0, 0.0), rot=(-50.0, 0.0, 0.0), giro=25).rosto()[2] > 0.6


def test_close_poe_o_rosto_acima_da_legenda_e_no_meio():
    ana, beto = _conversa()
    t = C.enquadra("close", [ana], [ana, beto], limites=K.CENARIOS["rua"].cam)
    assert not t.problemas
    for cam in t.posicoes():
        x, y, _ = C.projeta(ana.cabeca(), cam, t.alvo_pt, t.lente)
        assert abs(x) < 0.05 and 0.3 < y < 0.5
    assert t.yaw[0] == pytest.approx(ana.yaw)  # de frente para quem está em foco
    assert t.dist[1] < t.dist[0]  # aproxima
    assert t.cam()["alvo"][0] == "ana"


def test_lado_vira_a_camera_e_o_plano_de_dois_cabe_os_dois():
    ana, beto = _conversa()
    lim = K.CENARIOS["rua"].cam
    esq = C.enquadra("close", [beto], [ana, beto], lado="esquerda", limites=lim)
    dir_ = C.enquadra("close", [beto], [ana, beto], lado="direita", limites=lim)
    assert esq.yaw[0] < beto.yaw < dir_.yaw[0]
    t = C.enquadra("medio", [ana, beto], [ana, beto], limites=lim)
    assert not t.problemas
    xs = [C.projeta(p.cabeca(), t.posicoes()[0], t.alvo_pt, t.lente)[0] for p in (ana, beto)]
    assert xs[0] < 0 < xs[1] and max(map(abs, xs)) < 0.8


def test_ombro_deixa_a_cabeca_de_quem_esta_de_costas_na_borda_sem_tampar():
    ana, beto = _conversa()
    t = C.enquadra("ombro", [beto], [ana, beto], de=ana, limites=K.CENARIOS["rua"].cam)
    assert t.tipo == "ombro" and not t.problemas
    cam = t.posicoes()[0]
    xa, _, za = C.projeta(ana.cabeca(), cam, t.alvo_pt, t.lente)
    xb, _, zb = C.projeta(beto.cabeca(), cam, t.alvo_pt, t.lente)
    assert za < zb  # ana na frente
    assert 0.5 < abs(xa) < 1.6 and abs(xb) < 0.45 and xa * xb < 0  # cada um de um lado
    assert not C.tampa(cam, beto.cabeca(), ana)


def test_close_de_quem_esta_deitado_vem_de_cima_e_ve_o_rosto():
    """Dentista do teste da fase 2: o paciente virava o corpo 50 graus para olhar o dentista (saía atravessado na
    cadeira) e a câmera, na altura da cabeça, via a nuca e o ombro dele na frente do rosto."""
    cen = K.CENARIOS["dentista"]
    mc, md = cen.marcas["cadeira"], cen.marcas["ao_lado_da_cadeira"]
    marcas = {"jair": mc, "valter": md}
    yaw, giro = CP._olhar(CP.Lugar(quem="jair", marca="cadeira", olha="valter", objeto=""), mc, marcas)
    assert yaw == mc.yaw and 0 < giro <= 25  # o corpo fica na cadeira; só a cabeça vira para o dentista
    jair = C.Pessoa("jair", mc.pos, yaw, K.PORTES["idoso"], mc.rot, giro)
    valter = C.Pessoa("valter", md.pos, md.yaw)
    for tipo in ("close", "medio"):
        t = C.enquadra(tipo, [jair], [jair, valter], limites=cen.cam)
        assert not t.problemas
        for cam in t.posicoes():
            assert C.posicao(t.alvo_pt, t.yaw[0], t.pitch[0], t.dist[0])[2] > jair.cabeca()[2] + 1.5  # de cima
            para_cam = (cam - jair.cabeca()) / np.linalg.norm(cam - jair.cabeca())
            assert math.degrees(math.acos(float(jair.rosto() @ para_cam))) < 40  # quase de frente para o rosto
    # em pé, nada muda: a câmera continua na altura da cabeça
    assert C.enquadra("close", [valter], [jair, valter], limites=cen.cam).pitch[0] == C.TAMANHOS["close"].pitch + 1.2


def test_conferencia_acha_rosto_tampado_camera_dentro_e_costas():
    ana, beto = _conversa()
    frente = C.Pessoa("muro", (ana.pos[0], -4.5, 0.0), 0.0)  # na linha entre a câmera e a ana
    t = C._monta("close", [ana], ana.yaw, "parado", 1, 25.0)
    t.alvo_pt = ana.cabeca()
    t.yaw, t.pitch = (0.0, 0.0), (0.0, 0.0)
    t.dist = (9.0, 9.0)
    probs = C.confere(t, [ana], [ana, beto, frente])
    assert any("muro tampa o rosto de ana" in p for p in probs)
    t.dist = (4.6, 4.6)  # a câmera cai dentro do "muro"
    assert any("câmera dentro de muro" in p for p in C.confere(t, [ana], [ana, beto, frente]))
    de_costas = C.Pessoa("ana", ana.pos, 180.0)
    t.dist = (9.0, 9.0)
    assert any("de costas" in p for p in C.confere(t, [de_costas], [de_costas]))


def test_close_de_quem_esta_atras_nao_poe_a_nuca_da_frente_no_quadro():
    """Cinema do teste da fase 1: Lia na poltrona do meio, Lauro na fileira de trás à direita olhando para ela. O close
    dele saía com a cabeça dela tampando um terço do quadro (o raio até o rosto dele passava livre)."""
    cin = K.CENARIOS["cinema"]
    m_lia, m_lauro = cin.marcas["poltrona_meio"], cin.marcas["fileira_de_tras_dir"]
    lia = C.Pessoa("lia", m_lia.pos, m_lia.yaw)
    lauro = C.Pessoa("lauro", m_lauro.pos, -9.3, K.PORTES["idoso"])
    ruim = C._monta("close", [lauro], -8.0, "aproxima", 1, cin.cam[2])  # a câmera da primeira versão
    assert C.ocupa(ruim.posicoes()[0], ruim.alvo_pt, ruim.lente, lia, 99.0) > 0.25
    assert any("lia na frente da câmera" in p for p in C.confere(ruim, [lauro], [lia, lauro]))
    t = C.enquadra("close", [lauro], [lia, lauro], vez=4, limites=cin.cam)
    assert not t.problemas
    for cam in t.posicoes():
        assert C.ocupa(cam, t.alvo_pt, t.lente, lia, 99.0) <= C.INVASAO_MAX
    # no plano por cima do ombro, o ombro na beira do quadro é de propósito
    ana, beto = _conversa()
    o = C.enquadra("ombro", [beto], [ana, beto], de=ana, limites=K.CENARIOS["rua"].cam)
    assert o.tipo == "ombro" and C.ocupa(o.posicoes()[0], o.alvo_pt, o.lente, ana, 99.0) > C.INVASAO_MAX
    assert not o.problemas


def test_parede_atras_fecha_a_lente():
    ana, beto = _conversa()
    t = C.enquadra("geral", [ana, beto], [ana, beto], limites=(-30.0, 30.0, 8.0))
    assert max(t.dist) <= 8.0 + 1e-6 and t.lente < C.TAMANHOS["geral"].lente


def test_nova_tentativa_sobe_a_camera():
    """Câmera recusada no Blender (alguém sentado no caminho, que a conta daqui não vê): a cada tentativa ela sobe e
    olha por cima, em vez de só chegar mais perto pela frente (o que a punha dentro da manga de quem estava na mesa)."""
    ana, beto = _conversa()
    lim = K.CENARIOS["rua"].cam
    primeira = C.enquadra("medio", [beto], [ana, beto], limites=lim)
    for n in (1, 2, 3):
        t = C.enquadra("medio", [beto], [ana, beto], limites=lim, tentativa=n)
        assert t.pitch[0] == pytest.approx(primeira.pitch[0] + n * C.SOBE_TENTATIVA)
        assert t.pitch[1] == pytest.approx(primeira.pitch[1] + n * C.SOBE_TENTATIVA)
        cam = t.posicoes()[0]
        assert cam[2] > beto.cabeca()[2]  # acima da cabeça de quem está em foco, olhando para baixo


# ---------------------------------------------------------------------------------------------------- compilador
def _palavras_com_chuva():
    palavras, dur = _palavras()
    palavras[48]["text"], palavras[49]["text"] = "na", "chuva."  # "Ele passa fome na chuva."
    return palavras, dur


def test_decupagem_vira_encenacao_valida():
    palavras, dur = _palavras_com_chuva()
    enc, avisos = CP.compila(_dec(), palavras, dur, audio="voz/voz.wav")
    formato.valida(enc)
    assert [p["w"] for p in enc["planos"]] == [0, 5, 9, 15, 18, 32, 34, 42, 45]
    assert enc["elenco"]["beto"]["escala"] == K.PORTES["adolescente"]
    assert "escala" not in enc["elenco"]["ana"]
    pad = enc["cenas"]["padaria"]
    assert pad["cenario"] == "padaria" and set(pad["pers"]) == {"ana", "jorge"}
    # pose pedida no primeiro plano da cena vale desde o começo; depois, transição no corte
    jorge = pad["pers"]["jorge"]
    assert jorge["poses"][0] == [0, "apoia_balcao"]
    assert jorge["poses"][1] == [[15, 0.1], "bracos_cruzados", "out_back", 0.35]
    assert jorge["poses"][2][1] == "bracos_abertos"
    assert ["pulo", 32] in jorge["eventos"]
    ana = pad["pers"]["ana"]
    assert ana["eventos"][0] == ["acena", 9, palavras[10]["end"], "d"]
    assert ana["fala"] == "ana" and "fala" not in enc["cenas"]["rua_beto"]["pers"]["beto"]
    # olhando o padeiro: corpo vira em direção a ele e a cabeça completa
    assert ana["yaw"] > 0 and ana["cabeca"][0][1][0] > 0
    # chuva só na rua de tempestade, com raio no começo da cena
    beto = enc["cenas"]["rua_beto"]
    assert beto["opcoes"]["clima"] == "tempestade"
    assert beto["chuva_global"]["area"] == list(K.CENARIOS["rua"].chuva)
    t42, t45 = palavras[42]["start"], palavras[45]["start"]
    assert beto["raios"][0][0] == pytest.approx(t42 + min(0.8, (t45 - t42) / 2), abs=0.01)
    assert beto["nuvens"] == [{"pessoa": "beto", "tipo": "chuva", "k": 0.62}]
    assert "chuva_global" not in enc["cenas"]["rua_ana"]
    # objeto na mão: prop do motor e braço levantado
    pb = beto["pers"]["beto"]
    assert pb["props"] == [list(K.OBJETOS["guarda_chuva"][2])]
    assert enc["poses"][pb["poses"][0][1]]["ombro_d"] == K.OBJETOS["guarda_chuva"][1]["ombro_d"]


def test_sem_chuva_no_roteiro_tira_nuvem_e_tempestade():
    """Os 3 vídeos de 05/12 saíram com nuvem de chuva em cima do narrador triste e rua de tempestade sem que o roteiro
    falasse de chuva: virou vício. Sem palavra de chuva no roteiro, a cena fica seca e o aviso conta o que saiu."""
    assert not CP.fala_de_chuva(_palavras()[0]) and CP.fala_de_chuva(_palavras_com_chuva()[0])
    palavras, dur = _palavras()
    enc, avisos = CP.compila(_dec(), palavras, dur)
    formato.valida(enc)
    beto = enc["cenas"]["rua_beto"]
    assert beto["opcoes"]["clima"] == "dia" and beto["nuvens"] == []
    assert "chuva_global" not in beto and "raios" not in beto
    assert any("rua_beto" in a and "'dia'" in a for a in avisos)
    assert any("nuvem tirada de beto" in a for a in avisos)
    # o guarda-chuva na mão é objeto da cena: fica
    assert beto["pers"]["beto"]["props"] == [list(K.OBJETOS["guarda_chuva"][2])]


def test_rostos_piscadas_e_camera_por_plano():
    palavras, dur = _palavras()
    enc, _ = CP.compila(_dec(), palavras, dur)
    p4 = enc["planos"][4]
    assert p4["faces"]["ana"]["e"] == "nervoso"
    assert p4["faces"]["ana"]["ev"] == [[[27, -0.1], "sorrisao"]]
    assert p4["faces"]["ana"]["talk"] == "ana" and p4["faces"]["jorge"]["talk"] == "jorge"
    # expressão continua no plano seguinte da mesma pessoa
    assert enc["planos"][6]["faces"]["ana"]["e"] == "sorrisao"
    # jorge ficou em "deboche" desde o plano 3 até pedir outra
    assert enc["planos"][4]["faces"]["jorge"]["e"] == "deboche"
    t0, t1 = palavras[18]["start"], palavras[32]["start"]
    pisc = p4["faces"]["ana"]["blink"]
    assert pisc and all(t0 < b < t1 for b in pisc)
    assert all(b - a > 2.0 for a, b in zip(pisc, pisc[1:], strict=False))
    assert enc["planos"][0]["cam"]["alvo"][0] != "ana"  # aberto mira um ponto
    assert enc["planos"][2]["cam"]["alvo"][0] == "ana"
    assert enc["planos"][3]["cam"]["dof"] == C.TAMANHOS["ombro"].dof


def test_sentado_pede_bracos_sem_perder_as_pernas():
    dados = _dados()
    dados["cenas"].append({"id": "cine", "cenario": "cinema", "clima": "", "nuvens": [],
                           "lugares": [{"quem": "beto", "marca": "poltrona_meio", "olha": "", "objeto": "pipoca"}]})
    dados["planos"][-1]["palavra"] = 48
    dados["planos"][-1]["acoes"] = [{"quem": "beto", "acao": "treme", "de": 48, "ate": 49}]
    dados["planos"].insert(-1, _plano(45, "cine", "medio", ["beto"],
                                      poses=[{"quem": "beto", "pose": "bracos_cruzados"}]))
    palavras, dur = _palavras()
    enc, _ = CP.compila(_dec(dados), palavras, dur)
    beto = enc["cenas"]["cine"]["pers"]["beto"]
    nome = beto["poses"][0][1]
    assert nome == "sentado+bracos_cruzados"  # a pipoca fica no colo e solta os braços
    juntas = enc["poses"][nome]
    assert juntas["joelho_d"] == K.POSES["sentado"]["joelho_d"]  # pernas da marca
    assert juntas["ombro_d"] == K.POSES["bracos_cruzados"]["ombro_d"]
    assert beto["props"] == [list(K.OBJETOS["pipoca"][2])] and beto["joelho"] is True


def test_objeto_na_mao_segura_o_braco_e_pipoca_sem_pose_fica_nas_maos():
    dados = _dados()
    dados["cenas"].append({"id": "cine", "cenario": "cinema", "clima": "", "nuvens": [],
                           "lugares": [{"quem": "beto", "marca": "poltrona_meio", "olha": "", "objeto": "pipoca"}]})
    dados["planos"][-1]["palavra"] = 48
    dados["planos"][-1]["acoes"] = [{"quem": "beto", "acao": "treme", "de": 48, "ate": 49}]
    dados["planos"].insert(-1, _plano(45, "cine", "medio", ["beto"]))
    dados["planos"][7]["poses"] = [{"quem": "beto", "pose": "aponta_camera"}]  # rua_beto, de guarda-chuva
    palavras, dur = _palavras()
    enc, _ = CP.compila(_dec(dados), palavras, dur)
    cine = enc["cenas"]["cine"]["pers"]["beto"]["poses"][0][1]
    assert cine == "sentado+pipoca"
    assert enc["poses"][cine]["ombro_d"] == K.OBJETOS["pipoca"][1]["ombro_d"]
    rua = enc["cenas"]["rua_beto"]["pers"]["beto"]["poses"][0][1]
    assert rua == "aponta_camera+guarda_chuva"
    assert enc["poses"][rua]["ombro_d"] == K.OBJETOS["guarda_chuva"][1]["ombro_d"]  # o guarda-chuva manda no braço
    assert enc["poses"][rua]["ombro_e"] == K.POSES["aponta_camera"]["ombro_e"]


def test_erros_em_portugues_para_o_diretor_corrigir():
    dados = _dados()
    dados["elenco"][0]["cabelo"] = "moicano"
    dados["elenco"][1]["tronco"] = "branco"
    dados["cenas"][1]["lugares"][0]["marca"] = "no_teto"
    dados["cenas"][2]["clima"] = "neve"
    dados["planos"][0]["palavra"] = 1
    dados["planos"][2]["rostos"] = [_rosto("ana", "raiva_extrema")]
    dados["planos"][3]["de"] = ""
    dados["planos"][5]["poses"] = [{"quem": "jorge", "pose": "sentado"}]
    dados["planos"][7]["acoes"] = [{"quem": "beto", "acao": "voa", "de": 42, "ate": 42}]
    dados["elenco"][1]["nome"] = "seu_jorge"
    palavras, dur = _palavras()
    erros = CP.valida(_dec(dados), palavras, dur)
    texto = "\n".join(erros)
    for trecho in ("'moicano' não existe", "tronco: cor no formato #RRGGBB", "'no_teto' não existe em padaria",
                   "'neve' não vale em rua", "o primeiro plano começa na palavra 0", "'raiva_extrema' não existe",
                   "diga por cima do ombro de quem", "'sentado' não vale para quem está em pé",
                   "ação 'voa' não existe", "'jorge' fala no roteiro e tem de estar no elenco"):
        assert trecho in texto, trecho
    with pytest.raises(CP.DecupagemInvalida) as exc:
        CP.compila(_dec(dados), palavras, dur)
    assert exc.value.erros


def test_plano_curto_avisa_e_junta_com_o_anterior():
    dados = _dados()
    # "educada." sozinha: uma palavra e a pausa, menos que o mínimo
    dados["planos"].insert(7, _plano(41, "rua_ana", "close", ["ana"], rostos=[_rosto("ana", "susto")]))
    palavras, dur = _palavras()
    assert any("planos[7] (palavra 41): dura 0.7 s" in e for e in CP.valida(_dec(dados), palavras, dur))
    enc, avisos = CP.compila(_dec(dados), palavras, dur)
    assert [p["w"] for p in enc["planos"]] == [0, 5, 9, 15, 18, 32, 34, 42, 45]
    assert any("juntado" in a for a in avisos)
    assert enc["planos"][6]["faces"]["ana"]["ev"] == [[[41, -0.1], "susto"]]


def test_esquema_aceita_so_campos_conhecidos():
    dados = _dados()
    dados["planos"][0]["zoom"] = 3
    with pytest.raises(ValueError):
        _dec(dados)


def test_extra_sem_cor_tem_cor_padrao_no_blender():
    """O diretor pede o extra pelo nome do catálogo ("saia"), sem cor: o Blender caía em cor("") e o vídeo do 05/12
    falhou na conferência das câmeras. Toda cor que vem do argumento do extra precisa de um padrão."""
    src = (Path(CP.__file__).parent / "blender" / "r6.py").read_text(encoding="utf-8")
    for no in ast.walk(ast.parse(src)):
        if isinstance(no, ast.Call) and getattr(no.func, "id", "") == "material" and len(no.args) > 1:
            cor = no.args[1]
            assert not (isinstance(cor, ast.Name) and cor.id == "arg"), ast.get_source_segment(src, no)


def test_olhar_e_angulos():
    m = K.Marca((0.0, 0.0, 0.0), 0, "x")
    outro = K.Marca((3.0, 0.0, 0.0), 0, "y")
    lg = CP.Lugar(quem="a", marca="x", olha="b", objeto="")
    corpo, cabeca = CP._olhar(lg, m, {"b": outro})
    assert corpo == pytest.approx(0.45 * 90) and cabeca == pytest.approx(min(25, 0.4 * (90 - corpo)))
    assert CP._angulo((0, 0), (0, -1)) == pytest.approx(0)  # -Y = de frente para a câmera padrão
    assert math.isclose(CP._olhar(CP.Lugar(quem="a", marca="x", olha="camera", objeto=""), m, {})[0], 0.0)
    # deitado, o corpo não sai da marca nem para olhar a câmera
    cama = K.Marca((0.0, 0.0, 1.0), 10, "x", pose="deitado", rot=(-50.0, 0.0, 0.0))
    assert CP._olhar(lg, cama, {"b": outro}) == (10, pytest.approx(min(25, 0.4 * (90 - 10))))
    assert CP._olhar(CP.Lugar(quem="a", marca="x", olha="camera", objeto=""), cama, {}) == (10, 0.0)
    # a diferença de ângulos dá a volta pelo lado mais curto: de 170 para -178 são 12 graus para a esquerda
    atras = K.Marca((-0.1, 3.0, 0.0), 0, "y")
    giro = CP._olhar(lg, K.Marca((0.0, 0.0, 1.0), 170, "x", rot=(-50.0, 0.0, 0.0)), {"b": atras})[1]
    assert giro == pytest.approx(0.4 * (360 - 170 + CP._angulo((0, 0), (-0.1, 3.0))), abs=1e-6) and 0 < giro < 6


# ---------------------------------------------------------------------------------------------------- diretor
def test_esquema_segue_as_regras_do_cli():
    from studio.engine3d import diretor

    def anda(no, onde="raiz"):
        if no.get("type") == "object":
            assert no["additionalProperties"] is False, onde
            assert set(no["required"]) == set(no["properties"]), onde
            for k, v in no["properties"].items():
                anda(v, f"{onde}.{k}")
        elif no.get("type") == "array":
            assert "maxItems" not in no, onde
            anda(no["items"], f"{onde}[]")
        else:
            assert no.get("type") in ("string", "integer"), onde
            assert None not in no.get("enum", []), onde

    anda(diretor.esquema())
    texto = diretor.texto_catalogo()
    assert "frente_do_balcao" in texto and "(sentado)" in texto and "choro_feliz" in texto
    palavras, dur = _palavras()
    fala = diretor.texto_fala(palavras)
    assert fala.splitlines()[1].startswith("[ana] (") and "9:Bom" in fala


def test_diretor_offline_com_mock():
    from studio.engine3d import diretor
    from studio.workers.pipeline import mock_content

    palavras, dur = _palavras()
    chamadas = []

    def chama(sistema, texto, schema, contexto):
        chamadas.append(texto)
        return mock_content.mock_encenacao3d(contexto)

    enc, dec, avisos = diretor.dirige(palavras, dur, chama=chama)
    formato.valida(enc)
    assert {"ana", "jorge"} == set(enc["elenco"])
    assert enc["planos"][0]["w"] == 0 and len(enc["planos"]) >= 4
    assert len(chamadas) <= 2


def test_diretor_manda_os_erros_de_volta_e_aceita_a_correcao():
    from studio.engine3d import diretor

    palavras, dur = _palavras()
    ruim = _dados()
    ruim["elenco"][0]["cabelo"] = "moicano"
    respostas = [ruim, _dados()]
    pedidos = []

    def chama(sistema, texto, schema, contexto):
        pedidos.append((texto, contexto))
        return respostas[len(pedidos) - 1]

    enc, dec, _ = diretor.dirige(palavras, dur, chama=chama)
    assert len(pedidos) == 2
    assert "'moicano' não existe" in pedidos[1][0] and pedidos[1][1]["erros"]
    assert dec["elenco"][0]["cabelo"] == "longo"
    formato.valida(enc)


def test_diretor_desiste_com_erro_depois_da_correcao():
    from studio.engine3d import diretor

    palavras, dur = _palavras()
    ruim = _dados()
    ruim["cenas"][0]["cenario"] = "lua"
    with pytest.raises(CP.DecupagemInvalida) as exc:
        diretor.dirige(palavras, dur, chama=lambda *a: ruim)
    assert any("'lua' não existe" in e for e in exc.value.erros)


def test_ajusta_cameras_recalcula_so_os_planos_recusados(tmp_path):
    from studio.engine3d import diretor

    palavras, dur = _palavras()
    vistos = []
    cams = []

    def mira(arq, planos):
        enc = json.loads(arq.read_text(encoding="utf-8"))
        vistos.append(planos)
        cams.append(enc["planos"][2]["cam"])
        alvo = range(len(enc["planos"])) if planos is None else planos
        # a primeira câmera do plano 2 bate na parede; as outras passam
        return {i: (["parede na frente do rosto de ana (começo)"] if i == 2 and len(vistos) == 1 else [])
                for i in alvo}

    enc, avisos = diretor.ajusta_cameras(_dec(), palavras, dur, tmp_path / "enc.json", mira=mira, log=lambda m: None)
    assert vistos == [None, [2]]
    assert cams[0] != cams[1]
    assert not any("parede" in a for a in avisos)
    assert json.loads((tmp_path / "enc.json").read_text(encoding="utf-8"))["planos"][2]["cam"] == cams[1]

    sempre = lambda arq, planos: {i: ["parede"] for i in (planos or [2])}  # noqa: E731
    _, avisos = diretor.ajusta_cameras(_dec(), palavras, dur, tmp_path / "enc.json", mira=sempre, rodadas=2,
                                       log=lambda m: None)
    assert "plano 2: parede" in avisos
