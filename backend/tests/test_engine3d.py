"""Motor 3D (studio.engine3d) sem o Blender: formato, cortes e tempos, boca e rostos, conferência, trava e CLI."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import wave

import numpy as np
import pytest
from PIL import Image

from studio.engine3d import __main__ as cli
from studio.engine3d import blender_exec, clipes, confere, formato, rostos
from studio.engine3d.blender.encenacao import Encenacao

CAM = {"alvo": [0, 1, 4], "yaw": [0, 5], "pitch": [5, 5], "dist": [8, 7], "lente": [35, 35], "perfil": "easy_ease"}
PERS = {"pele": "#E9A774", "cabelo": ["curto", "#2B2B2B"], "tronco": "#3A5DB5", "calca": "#C8A878",
        "sapato": "#5C3A21", "manga": "curta"}
ENC = {
    "versao": 1,
    "titulo": "teste",
    "voz": {"dur": 3.3, "palavras": [
        {"text": "Era", "start": 0.10, "end": 0.40, "who": "narrador"},
        {"text": "uma", "start": 0.45, "end": 0.70, "who": "narrador"},
        {"text": "vez", "start": 0.75, "end": 1.20, "who": "narrador"},
        {"text": "Oi!", "start": 1.40, "end": 1.90, "who": "bia"},
        {"text": "Tchau", "start": 2.10, "end": 2.60, "who": "narrador"},
        {"text": "fim", "start": 2.70, "end": 3.10, "who": "narrador"},
    ]},
    "elenco": {"homem": dict(PERS, extras=["gola_polo", "chapeu:#111111"]), "bia": dict(PERS, escala=0.8)},
    "poses": {"reto": {}, "aceno": {"ombro_d": [-150, 0, 10]}},
    "cenas": {
        "rua": {"pers": {
            "homem": {"pos": [0, 0, 0], "poses": [[0, "reto"], [{"corte": 3}, "aceno", "out_back", 0.3]],
                      "extras_menos": ["chapeu"]},
            "bia": {"pos": [1, 0, 0], "eventos": [["pulo", [3, 0.1]]]},
        }},
        "casa": {"pers": {"homem": {"pos": [0, 0, 0], "joelho": True}}},
    },
    "planos": [
        {"w": 0, "set": "rua", "cam": CAM,
         "faces": {"homem": {"e": "neutro", "talk": "narrador", "ev": [[2, "sorriso", 6]], "blink": [[1, 0.0]]},
                   "bia": {"e": "sorriso"}}},
        {"w": 3, "set": "rua", "cam": CAM, "faces": {"bia": {"e": "sorrisao", "talk": "bia"}}},
        {"w": 4, "set": "casa", "cam": CAM, "faces": {"homem": {"e": "sorriso", "talk": "auto"}}},
    ],
}


def _enc(fps: int = 30, trabalho=None, dados=None) -> Encenacao:
    return Encenacao(copy.deepcopy(dados or ENC), fps=fps, trabalho=trabalho)


# ------------------------------------------------------------------------------------------------ tempo e cortes
def test_cortes_no_meio_da_ultima_palavra_arredondados_ao_quadro():
    p30 = _enc(30).planos()
    assert [p["f0"] for p in p30] == [0, 31, 52]
    assert p30[-1]["f1"] == 99
    assert all(abs(p["t0"] - p["f0"] / 30) < 1e-9 for p in p30)
    p60 = _enc(60).planos()
    assert [p["f0"] for p in p60] == [0, 63, 103]  # 1,725 s x 60 = 103,4999... no float
    assert p60[-1]["f1"] == 198


def test_corte_respeita_intervalo_minimo():
    dados = copy.deepcopy(ENC)
    dados["planos"][1]["cut"] = 0.1  # colado no primeiro corte: vai para 0,3 s
    ps = _enc(30, dados=dados).planos()
    assert ps[1]["f0"] == 9


def test_formas_de_tempo():
    e = _enc(30)
    assert e.at(2) == 0.75
    assert e.at([2, 0.1]) == pytest.approx(0.85)
    assert e.at(1.5) == 1.5
    t0 = e.planos()[1]["t0"]
    assert t0 - 1 / 30 < e.at({"corte": 3}) < t0  # cai no último quadro do plano anterior


def test_spec_pers_tira_e_poe_extras():
    e = _enc()
    sp = e.spec_pers("homem", e.cenas["rua"]["pers"]["homem"])
    assert sp["extras"] == ["gola_polo"]
    assert e.spec_pers("homem", e.cenas["casa"]["pers"]["homem"])["joelho"] is True
    assert "joelho" not in e.elenco["homem"]  # não muda o elenco


def test_faixa_e_ordem_das_cenas():
    e = _enc()
    assert e.faixa("rua") == (0, 52)
    assert e.faixa("casa") == (52, 99)
    assert e.ordem_cenas() == ["rua", "casa"]
    assert e.n_quadros() == 99


# ------------------------------------------------------------------------------------------------ formato
def test_piscas_de_proposito_raio_e_nuvem():
    dados = copy.deepcopy(ENC)
    dados["cenas"]["rua"]["raios"] = [[[1, 0.05], [0, 10], 1.0]]
    dados["cenas"]["rua"]["nuvens"] = [{"pessoa": "homem", "tipo": "chuva"}, {"pessoa": "bia", "tempestade": 0}]
    dados["cenas"]["casa"]["nuvens"] = [{"pessoa": "homem", "tipo": "tempestade"}]
    e = _enc(30, dados=dados)
    rua = e.piscas_de_proposito("rua")
    assert (0.5, 0.8) in [(round(a, 3), round(b, 3)) for a, b in rua]  # raio: palavra 1 + 0,05 s, 0,3 s de clarão
    nuvem = [a for a, b in rua if round(b - a, 3) == 0.12]  # só a nuvem que vira tempestade relampeia
    assert nuvem[0] == pytest.approx(0.1 + 0.35)
    assert all(0.45 <= y - x <= 1.1 for x, y in zip(nuvem, nuvem[1:], strict=False))
    fim = e.faixa("rua")[1] / 30
    assert nuvem[-1] < fim and nuvem == Encenacao.piscas_nuvem(0.1, 1, fim)  # o mesmo sorteio que o Blender usa
    assert e.piscas_de_proposito("casa")[0][0] == pytest.approx(e.faixa("casa")[0] / 30)  # já nasce tempestade


def test_valida_encenacao_boa():
    assert formato.valida(copy.deepcopy(ENC)) == []


@pytest.mark.parametrize("mexe, trecho", [
    (lambda d: d["planos"][0]["cam"].update(lentes=[35, 35]), "planos.0.cam.lentes"),
    (lambda d: d["planos"][0].update(set="praia"), "cena 'praia' não existe"),
    (lambda d: d["cenas"]["rua"]["pers"]["homem"]["poses"].append([4, "danca"]), "pose desconhecida"),
    (lambda d: d["planos"][1]["faces"]["bia"].update(e="feliz"), "expressão desconhecida 'feliz'"),
    (lambda d: d["planos"][2]["faces"].update(bia={"e": "sorriso"}), "não está na cena 'casa'"),
    (lambda d: d["planos"][0]["faces"]["homem"]["blink"].append(40), "palavra 40 fora da fala"),
    (lambda d: d["planos"][1]["faces"]["bia"].update(talk="vo"), "ninguém fala como 'vo'"),
    (lambda d: d["planos"][1].update(cut={"corte": 3}), "não vale aqui"),
    (lambda d: d["cenas"]["rua"]["pers"]["bia"]["eventos"].append(["voa", 1]), "evento desconhecido"),
    (lambda d: d["cenas"]["casa"]["pers"].update(zé={"pos": [0, 0, 0]}), "não está no elenco"),
    (lambda d: d["planos"][2].update(w=2), "volta no tempo"),
])
def test_valida_acha_erros(mexe, trecho):
    dados = copy.deepcopy(ENC)
    mexe(dados)
    with pytest.raises(formato.EncenacaoInvalida) as exc:
        formato.valida(dados)
    assert trecho in str(exc.value)


def test_valida_avisa_cena_sem_plano():
    dados = copy.deepcopy(ENC)
    dados["cenas"]["sobra"] = {"pers": {}}
    assert formato.valida(dados) == ["cenas.sobra: nenhum plano usa"]


# ------------------------------------------------------------------------------------------------ boca e rostos
def _wav(caminho, palavras, dur, sr=48000):
    t = np.arange(int(dur * sr)) / sr
    env = np.zeros_like(t)
    for w in palavras:
        env[(t >= w["start"]) & (t < w["end"])] = 0.5
    x = (env * np.sin(2 * np.pi * 220 * t) * 32767).astype(np.int16)
    with wave.open(str(caminho), "wb") as wv:
        wv.setnchannels(1)
        wv.setsampwidth(2)
        wv.setframerate(sr)
        wv.writeframes(x.tobytes())


def test_boca_abre_so_nas_palavras_de_quem_fala(tmp_path):
    e = _enc(30)
    _wav(tmp_path / "voz.wav", e.palavras, e.fim)
    boca = rostos.boca_por_quadro(e, tmp_path / "voz.wav")
    assert set(boca) == {"narrador", "bia", "auto"}
    assert not boca["narrador"][45:56].any()  # palavra da Bia (1,40–1,90 s)
    assert boca["bia"][45:56].any()
    assert (boca["auto"] == (boca["narrador"] | boca["bia"])).all()
    assert not boca["narrador"][:2].any()  # antes da primeira palavra
    # trocas nunca mais rápidas que o mínimo (2 quadros a 30 qps)
    for st in (boca["narrador"], boca["bia"]):
        trocas = np.nonzero(np.diff(st.astype(int)))[0]
        assert (np.diff(trocas) >= 2).all()


def test_boca_sem_audio_segue_as_palavras():
    e = _enc(30)
    boca = rostos.boca_por_quadro(e, None)
    assert boca["narrador"][5:12].any()
    assert not boca["narrador"][45:56].any()


def test_piscada_dura_um_decimo_e_fusao_de_emocao():
    e = _enc(30)
    boca = rostos.boca_por_quadro(e, None)
    fs = ENC["planos"][0]["faces"]["homem"]
    piscando = [f for f in range(30) if rostos.estado_rosto(e, fs, f / 30, f, boca)[1]]
    assert piscando == [14, 15, 16]  # 0,45 s + 0,1 s
    assert rostos.estado_rosto(e, fs, 0.75, 22, boca)[3] == ("neutro", 1.0)
    expr, _, _, mix = rostos.estado_rosto(e, fs, 0.80, 24, boca)
    assert expr == "sorriso" and mix[0] == "neutro" and mix[1] == pytest.approx(0.5)
    assert rostos.estado_rosto(e, fs, 0.86, 25, boca)[3] is None


def test_prepara_gera_rostos_boca_e_texturas(tmp_path):
    e = _enc(30, trabalho=tmp_path / "trab")
    logs: list[str] = []
    rostos.prepara(e, log=logs.append)
    homem = sorted((tmp_path / "trab" / "rostos" / "homem").glob("r_*.png"))
    assert [p.name for p in homem[:1] + homem[-1:]] == ["r_00001.png", "r_00100.png"]
    assert len(homem) == 100  # rua 0–51 + casa 52–98 + 1 de folga no fim
    assert len(list((tmp_path / "trab" / "rostos" / "bia").glob("r_*.png"))) == 53  # + folga no corte
    assert len(list((tmp_path / "trab" / "rostos" / "homem").glob("u_*.png"))) < 20  # repetidos são links
    boca = json.loads((tmp_path / "trab" / "boca.json").read_text(encoding="utf-8"))
    assert len(boca["auto"]) == 99
    assert (tmp_path / "trab" / "texturas" / "olhos_nuvem.png").exists()
    logs.clear()
    rostos.prepara(e, log=logs.append)
    assert logs == ["rostos: nada mudou"]


def test_textura_citada_vai_para_a_pasta(tmp_path):
    Image.new("RGB", (8, 8), (200, 10, 10)).save(tmp_path / "pano.jpg")
    dados = copy.deepcopy(ENC)
    dados["arquivos"] = {"texturas": {"sueter": "pano.jpg"}}
    e = Encenacao(dados, fps=30, base=tmp_path, trabalho=tmp_path / "trab")
    rostos.prepara_texturas(e)
    assert Image.open(tmp_path / "trab" / "texturas" / "sueter.png").size == (8, 8)


# ------------------------------------------------------------------------------------------------ conferência
def _rampa(n: int = 20) -> np.ndarray:
    x = np.arange(confere.W, dtype=np.float32)
    return np.stack([np.broadcast_to(((x + k) * 1.5)[None, :, None], (confere.H, confere.W, 3)) for k in range(n)])


def test_piscada_de_um_quadro_e_achada():
    q = _rampa().copy()
    assert confere.piscadas(q)[0] == []
    q[10] += 40
    assert confere.piscadas(q)[0] == [10]


def test_piscada_num_pedaco_do_quadro():
    q = _rampa().copy()
    q[7, 100:140, 40:80] = 255  # mancha de um quadro (z-fighting, pingo na lente)
    assert 7 in confere.piscadas(q)[0]


def _textura(semente: int, h: int = confere.H, w: int = confere.W) -> np.ndarray:
    """Textura suave (ruído pequeno ampliado), parecida com um quadro de verdade reduzido."""
    peq = np.random.default_rng(semente).uniform(0, 255, (h // 8 + 1, w // 8 + 1, 3)).astype(np.uint8)
    return np.asarray(Image.fromarray(peq).resize((w, h), Image.Resampling.BILINEAR), dtype=np.float32)


def test_balanco_e_soco_de_camera_nao_sao_piscada():
    # boneco balançando 2 px pra lá e pra cá a cada quadro (risada a 30 qps) sobre fundo parado
    fundo, boneco = _textura(1), _textura(2, 60, 40)
    q = np.repeat(fundo[None], 12, axis=0)
    for k in range(12):
        x = 40 + 2 * (k % 2)
        q[k, 90:150, x:x + 40] = boneco
    assert confere.piscadas(q, raio=0)[0]  # a diferença simples confundia com piscada
    assert confere.piscadas(q)[0] == []
    # soco de câmera: um quadro deslocado 2 px no meio de quadros iguais
    q = np.repeat(fundo[None], 12, axis=0)
    q[6] = np.roll(fundo, 2, axis=1)
    assert confere.piscadas(q, raio=0)[0] == [6]
    assert confere.piscadas(q)[0] == []


def test_quadro_liso_e_ponta_que_destoa():
    q = np.random.default_rng(0).uniform(0, 255, (5, confere.H, confere.W, 3)).astype(np.float32)
    q[3] = 128.0
    assert confere.lisos(q) == [3]
    q = _rampa().copy()
    q[0] += 30
    ini, fim = confere.pontas(q)
    assert ini > confere.LIM_MEDIA and fim < confere.LIM_MEDIA


# ------------------------------------------------------------------------------------------------ Blender e trava
def test_linha_de_progresso_do_blender():
    m = blender_exec.LINHA_PLANO.match("plano 12: 64 quadros em 40s (0.62s/quadro, 1º 2.1s, mediana 0.60s)")
    assert m and (m.group(1), m.group(2), m.group(4)) == ("12", "64", "0.62")


def test_comando_do_blender(tmp_path):
    cmd = blender_exec.comando(tmp_path / "blender.exe", "rua", tmp_path / "e.json", tmp_path, 30, 0.25, 1,
                               leve=True, passo=2, planos=[1, 2], saida=tmp_path / "q")
    assert cmd[1:5] == ["-b", "--factory-startup", "--python-exit-code", "1"]
    assert cmd[cmd.index("--") + 1] == "rua"
    assert "--leve" in cmd and cmd[cmd.index("--planos") + 1] == "1,2"
    assert cmd[cmd.index("--qps") + 1] == "30" and cmd[cmd.index("--escala") + 1] == "0.25"


def test_acha_blender_pela_variavel(tmp_path, monkeypatch):
    exe = tmp_path / "blender.exe"
    exe.write_bytes(b"")
    monkeypatch.setenv(blender_exec.ENV_BLENDER, str(exe))
    assert blender_exec.acha_blender() == exe
    monkeypatch.setenv(blender_exec.ENV_BLENDER, str(tmp_path / "nao.exe"))
    with pytest.raises(blender_exec.BlenderAusente):
        blender_exec.acha_blender()


def test_trava_um_por_vez_e_retoma_a_de_processo_morto(tmp_path):
    arq = tmp_path / "trava"
    with blender_exec.Trava(arq):
        assert arq.read_text(encoding="utf-8") == str(os.getpid())
        with pytest.raises(blender_exec.MotorOcupado):
            blender_exec.Trava(tmp_path / "outra").__enter__()  # mesmo processo, outra thread/job
    assert not arq.exists()
    morto = subprocess.Popen([sys.executable, "-c", "pass"])
    morto.wait()
    arq.write_text(str(morto.pid), encoding="utf-8")
    with blender_exec.Trava(arq):
        assert arq.read_text(encoding="utf-8") == str(os.getpid())


def test_trava_de_processo_vivo_barra(tmp_path):
    vivo = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        arq = tmp_path / "trava"
        arq.write_text(str(vivo.pid), encoding="utf-8")
        with pytest.raises(blender_exec.MotorOcupado):
            with blender_exec.Trava(arq):
                pass
        assert arq.exists()
    finally:
        vivo.kill()
        vivo.wait()


# ------------------------------------------------------------------------------------------------ clipes (ffmpeg)
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ausente")
def test_clipe_por_plano_e_junta(tmp_path):
    pngs = []
    for k in range(6):
        p = tmp_path / f"q_{k + 1:05d}.png"
        Image.fromarray(np.full((96, 64, 3), 40 * k, np.uint8)).save(p)
        pngs.append(p)
    clipes.codifica(pngs[:3], 30, tmp_path / "a.mp4")
    clipes.codifica(pngs[3:], 30, tmp_path / "b.mp4")
    clipes.junta([tmp_path / "a.mp4", tmp_path / "b.mp4"], tmp_path / "ab.mp4")
    q = confere.le_clipe(tmp_path / "ab.mp4", 32, 48)
    assert q.shape == (6, 48, 32, 3)
    assert abs(q[5].mean() - 200) < 6
    with pytest.raises(clipes.ClipeFalhou):
        clipes.codifica([tmp_path / "nao.png"], 30, tmp_path / "c.mp4")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ausente")
@pytest.mark.parametrize("dur_voz", [0.19, 0.5])
def test_junta_com_voz_nao_perde_o_ultimo_quadro(tmp_path, dur_voz):
    """A voz do teste da fase 1 acabava 3 ms antes do vídeo e o -shortest cortava o último quadro."""
    import wave

    pngs = []
    for k in range(6):
        p = tmp_path / f"q_{k + 1:05d}.png"
        Image.fromarray(np.full((96, 64, 3), 40 * k, np.uint8)).save(p)
        pngs.append(p)
    clipes.codifica(pngs, 30, tmp_path / "a.mp4")  # 0,2 s
    with wave.open(str(tmp_path / "voz.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(np.zeros(int(48000 * dur_voz), np.int16).tobytes())
    clipes.junta([tmp_path / "a.mp4"], tmp_path / "av.mp4", audio=tmp_path / "voz.wav")
    q = confere.le_clipe(tmp_path / "av.mp4", 32, 48)
    assert q.shape[0] == 6 and abs(q[5].mean() - 200) < 6


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg ausente")
def test_confere_nao_conta_pisca_de_proposito(tmp_path):
    fundo = _textura(3).astype(np.uint8)
    (tmp_path / "q").mkdir()
    (tmp_path / "clipes").mkdir()
    pngs = []
    for k in range(12):
        p = tmp_path / "q" / f"q_{k + 1:05d}.png"
        Image.fromarray(fundo if k != 6 else np.clip(fundo.astype(int) + 60, 0, 255).astype(np.uint8)).save(p)
        pngs.append(p)
    clipes.codifica(pngs, 30, tmp_path / "clipes" / "p000.mp4")
    plano = {"i": 0, "set": "rua", "t0": 1.0, "t1": 1.4, "f0": 30, "f1": 42}
    rel, _ = confere.confere([plano], tmp_path / "clipes", 30)
    assert rel["com_problema"] == [0] and rel["planos"][0]["piscadas"] == [1.2]
    rel, _ = confere.confere([plano], tmp_path / "clipes", 30, de_proposito=[(1.18, 1.3)])
    assert rel["com_problema"] == [] and rel["planos"][0]["de_proposito"] == [1.2]


# ------------------------------------------------------------------------------------------------ CLI
def test_cli_valida(tmp_path, capsys):
    ok = tmp_path / "e.json"
    ok.write_text(json.dumps(ENC), encoding="utf-8")
    assert cli.main(["valida", str(ok)]) == 0
    assert "3 planos, 2 cenários, 99 quadros a 30 qps" in capsys.readouterr().out
    ruim = copy.deepcopy(ENC)
    ruim["planos"][0]["set"] = "praia"
    (tmp_path / "r.json").write_text(json.dumps(ruim), encoding="utf-8")
    assert cli.main(["valida", str(tmp_path / "r.json")]) == 1
