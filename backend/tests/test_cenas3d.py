"""3D de blocos dentro do app (ADR 0005, fase 2): o estilo, as cenas sem imagem, o motor no Builder (aqui falso, sem
Blender) e o trecho de cada cena no quadro exato."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from studio.core.graph.store import ArtifactStore
from studio.core.project import service
from studio.engine3d import blender_exec, clipes, motor
from studio.engine3d.blender.encenacao import Encenacao
from studio.workers.jobs import get_job, get_runner
from studio.workers.pipeline import cenas3d
from studio.workers.pipeline.build import BuildCancelled, BuildStats, ProgressSink, scene_needs_image

STYLE = "3d-blocos-short"
W, H = 64, 112


def _run(kind: str, project_id: str, payload: dict | None = None) -> dict:
    job = get_runner().submit(kind, payload or {}, project_id, run_inline=True)
    final = get_job(job["id"])
    assert final is not None
    assert final["status"] == "done", final["error"]
    return final["result"]


def _valor(q: int) -> int:
    """Cinza do quadro q da linha do tempo: vizinhos ficam 37 tons longe um do outro."""
    return (q * 37) % 256


def _video_numerado(quadros: list[int], fps: float, saida: Path) -> None:
    """Um quadro liso por número da linha do tempo, sem perda (x264 qp 0)."""
    saida.parent.mkdir(parents=True, exist_ok=True)
    raw = b"".join(np.full((H, W), _valor(q), np.uint8).tobytes() for q in quadros)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}",
                    "-framerate", f"{fps:g}", "-i", "-", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p",
                    str(saida)], input=raw, check=True)


def _cinzas(video: Path) -> list[int]:
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    quadros = np.frombuffer(out, np.uint8).reshape(-1, H, W)
    return [int(round(float(q.mean()))) for q in quadros]


def _perto(a: int, b: int, tol: int = 4) -> bool:
    return abs(a - b) <= tol


class _Builder:
    """O mínimo do Builder que o `cenas3d` usa."""

    def __init__(self, mode: str = "final") -> None:
        self.store = ArtifactStore()
        self.stats = BuildStats()
        self.sink = ProgressSink()
        self.mode = mode
        self.project_id = "prj_teste3d"
        self.ticks: list[tuple[str, float]] = []
        self.ditos: list[str] = []

    def _tick(self, message: str, weight: float = 1) -> None:
        self.ticks.append((message, weight))

    def _say(self, message: str) -> None:
        self.ditos.append(message)

    def _check(self) -> None:
        if self.sink.cancelled():
            raise BuildCancelled("cancelado pelo usuário")


@pytest.fixture
def com_blender(monkeypatch):
    monkeypatch.setattr(blender_exec, "disponivel", lambda: True)


@pytest.fixture
def motor_falso(monkeypatch, com_blender):
    """O motor sem Blender: a mira aprova toda câmera e o render grava cada quadro com o cinza do número dele."""
    renders: list[dict] = []

    def mira(encenacao, trabalho=None, planos=None, log=print):
        return {}

    def render(encenacao, trabalho=None, op=None, previa=False, log=print, cancelado=None, ao_plano=None):
        op = op or motor.Opcoes()
        enc = Encenacao.de_arquivo(encenacao, fps=op.qps, trabalho=trabalho)
        raiz = enc.trabalho / "previa" if previa else enc.trabalho
        planos = enc.planos()
        feitos = []
        for p in planos:
            clipe = raiz / "clipes" / f"p{p['i']:03d}.mp4"
            _video_numerado(list(range(p["f0"], p["f1"], op.passo)), op.qps / op.passo, clipe)
            feitos.append(clipe)
            if ao_plano:
                ao_plano(len(feitos), len(planos))
        video = raiz / ("video_previa.mp4" if previa else "video_3d.mp4")
        clipes.junta(feitos, video)
        renders.append({"previa": previa, "op": op, "planos": len(planos), "quadros": enc.n_quadros()})
        return motor.Resultado(raiz, video, {"planos": [], "com_problema": [], "total": len(planos)})

    monkeypatch.setattr(motor, "mira", mira)
    monkeypatch.setattr(motor, "render", render)
    return renders


# ------------------------------------------------------------------------------------------------ estilo
def test_estilo_3d_so_aparece_com_blender(monkeypatch):
    from studio.core.styles.library import list_styles, load_presets
    from studio.core.styles.schema import implemented_families, policy_warnings
    from studio.workers.pipeline.authoring import style_catalog

    style = load_presets()[STYLE]
    monkeypatch.setattr(blender_exec, "disponivel", lambda: False)
    assert STYLE not in {i["style"]["id"] for i in list_styles()}
    assert any("não implementadas" in w for w in policy_warnings(style))
    monkeypatch.setattr(blender_exec, "disponivel", lambda: True)
    assert STYLE in {i["style"]["id"] for i in list_styles()}
    assert style.family in implemented_families()
    assert policy_warnings(style) == []  # nem "pouca variação": a câmera e os cortes são do 3D
    # a prévia já com a voz final (os cortes e a boca seguem o tempo das palavras); nada por cima do 3D
    assert style.voice.preview.local is False
    assert style.edit.effects == [] and style.edit.grammar.editor == "off" and style.edit.presenter == "off"
    assert list(style.edit.transitions) == ["cut"] and style.audio.sfx.auto is False
    # a sugestão de estilo do storyboard nunca troca um vídeo comum pelo 3D
    assert STYLE not in style_catalog()


def test_disponivel_guarda_a_resposta_e_pergunta_de_novo_quando_a_variavel_muda(monkeypatch, tmp_path):
    chamadas: list[int] = []

    def ausente():
        chamadas.append(1)
        raise blender_exec.BlenderAusente("não achei")

    monkeypatch.delenv(blender_exec.ENV_BLENDER, raising=False)
    monkeypatch.setattr(blender_exec, "_achado", None)
    monkeypatch.setattr(blender_exec, "acha_blender", ausente)
    assert blender_exec.disponivel() is False
    assert blender_exec.disponivel() is False
    assert len(chamadas) == 1
    exe = tmp_path / "blender.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setenv(blender_exec.ENV_BLENDER, str(exe))
    monkeypatch.setattr(blender_exec, "acha_blender", lambda: exe)
    assert blender_exec.disponivel() is True


# ------------------------------------------------------------------------------------------------ motor
def test_cancelar_encerra_o_blender_mesmo_calado():
    """O Blender passa minutos sem escrever num plano longo: o cancelamento não espera a próxima linha."""
    inicio = time.monotonic()
    cmd = [sys.executable, "-c", "import time; time.sleep(60)"]
    with pytest.raises(blender_exec.Cancelado):
        blender_exec.roda(cmd, cancelado=lambda: time.monotonic() - inicio > 0.5)
    assert time.monotonic() - inicio < 15


def test_espera_a_vez_do_blender_e_cancela_na_espera(monkeypatch):
    monkeypatch.setattr(cenas3d, "ESPERA_S", 0.01)
    b = _Builder()
    tentativas: list[int] = []

    def ocupado_uma_vez() -> str:
        tentativas.append(1)
        if len(tentativas) == 1:
            raise blender_exec.MotorOcupado("já tem um render 3D rodando")
        return "pronto"

    assert cenas3d._no_motor(b, ocupado_uma_vez) == "pronto"
    assert any("Esperando" in d for d in b.ditos)

    class Cancelado(ProgressSink):
        def cancelled(self) -> bool:
            return True

    b.sink = Cancelado()

    def sempre_ocupado() -> str:
        raise blender_exec.MotorOcupado("ocupado")

    with pytest.raises(BuildCancelled):
        cenas3d._no_motor(b, sempre_ocupado)


# ------------------------------------------------------------------------------------------------ cortes
def test_cada_cena_recebe_o_trecho_no_quadro_exato_com_um_de_folga(isolated_settings):
    b = _Builder("final")
    video = isolated_settings.data_dir / "fonte" / "video_3d.mp4"
    _video_numerado(list(range(100)), 30, video)
    cenas = [{"id": "a", "from": 0, "durationInFrames": 37}, {"id": "b", "from": 37, "durationInFrames": 46},
             {"id": "c", "from": 83, "durationInFrames": 17}]
    videos, posters = cenas3d._cortes(b, video, "fonte", {"fps": 30, "scenes": cenas}, previa=False)
    for cena in cenas:
        f0, n = cena["from"], cena["durationInFrames"]
        clip = videos[cena["id"]]
        assert clip["prov"] == "own" and clip["seconds"] == pytest.approx((n + 1) / 30)
        # o renderer arredonda `video_seconds` em 3 casas e conta os quadros por baixo: nunca menos que os da cena
        assert int(round(clip["seconds"], 3) * 30) >= n
        cinzas = _cinzas(isolated_settings.data_dir / clip["path"])
        assert len(cinzas) == n + 1
        esperado = [_valor(min(q, 99)) for q in range(f0, f0 + n + 1)]  # a última cena repete o último quadro
        assert all(_perto(a, e) for a, e in zip(cinzas, esperado, strict=True)), (cena["id"], cinzas[:3], esperado[:3])
        assert (isolated_settings.data_dir / posters[cena["id"]]).stat().st_size > 0
    # de novo: tudo do cache
    again, _ = cenas3d._cortes(b, video, "fonte", {"fps": 30, "scenes": cenas}, previa=False)
    assert again == videos


# ------------------------------------------------------------------------------------------------ app
def test_storyboard_3d_uma_cena_por_fala_e_nenhuma_imagem(isolated_settings, com_blender):
    pid = service.create_project(title="O dentista que cobra por sorriso", style_id=STYLE,
                                 topic="um dentista cobra cada sorriso do paciente").id
    _run("script", pid)
    res = _run("storyboard", pid)
    doc = service.get_doc(pid)
    assert res["provider"] == "3d" and res["new_images"] == 0
    assert [s.segment_id for s in doc.ordered_scenes()] == [s.id for s in doc.segments]
    assert all(s.visual.type == "none" and not scene_needs_image(s) for s in doc.scenes)


def test_roteiro_de_ficcao_segue_a_receita_e_da_voz_a_quem_fala(isolated_settings, monkeypatch):
    """O roteiro do dentista (05/12) saiu fraco: pedido de vídeo informativo ("E o contrário também existe:"), lista de
    piadas em terceira pessoa e a chamada fixa do estilo. O 3D pede ficção, com a receita do teste aprovado."""
    from studio.core.styles.library import get_style
    from studio.providers.base import LLMResult, Usage
    from studio.workers.pipeline import authoring

    pedidos: list[tuple[str, str, dict]] = []

    def llm(task, system, prompt, schema, context, project_id, job_id):
        pedidos.append((system, prompt, schema))
        seg = lambda role, quem, texto: {"role": role, "speaker": quem, "chapter": None, "number": None,  # noqa: E731
                                         "text": texto}
        data = {"title": "A geladeira que só abre com elogio", "sources": [], "segments": [
            seg("hook", "narrator", "Lá em casa, a geladeira só abre com elogio."),
            seg("body", "bia", "Que geladeira linda!"),
            seg("body", "seu_rui", "Abre, sua fria."),
            seg("cta", "narrator", "Curte o vídeo, senão a geladeira fica sabendo."),
        ], "voices": [
            {"speaker": "bia", "voice": "Leda"},
            {"speaker": "seu_rui", "voice": "Puck"},  # a do narrador: a fala soaria como narração
            {"speaker": "narrator", "voice": "Charon"},  # o narrador não troca de voz
            {"speaker": "ninguem", "voice": "Kore"},  # não fala no roteiro
        ]}
        return LLMResult(data=data, text="", usage=Usage()), "falso"

    monkeypatch.setattr(authoring, "_llm", llm)
    pid = service.create_project(title="Geladeira", style_id=STYLE, topic="uma geladeira que só abre com elogio").id
    style = get_style(STYLE)
    doc, _ = authoring.generate_script(service.get_doc(pid), style)
    system, prompt, schema = pedidos[-1]
    assert system == authoring.FICTION_SYSTEM and "voices" in schema["properties"]
    assert authoring.SHORT_LOOP_RULE not in prompt and "Siga para mais" not in prompt
    assert "Chamada final: opcional" in prompt and "Vídeos recentes" not in prompt
    # a receita de 05/12 deixou os 3 vídeos iguais: os vícios dela agora são proibidos, não exemplos
    for vicio in ("Ploft", "Curte o vídeo, senão", "em três tentativas", "contra o relógio"):
        assert vicio not in authoring.FICTION_SYSTEM
    assert "já tentei" in style.script.banned_phrases and style.format.duration.target_s >= 90
    # e a de 06/12 deu o mesmo molde aos 3: as etapas da ficção são ingredientes, sem ordem nem anúncio
    assert "Ingredientes da história" in prompt and "nesta ordem" not in prompt
    assert "as regras são" in style.script.banned_phrases
    assert "Leda (feminina, jovem)" in prompt and "Puck (" not in prompt  # a voz do narrador não vai para personagem
    assert doc.style_overrides["script"]["speakers"] == {"bia": {"voice": "Leda",
                                                                 "style_prompt": authoring.FICTION_CHARACTER_PROMPT}}
    final = get_style(doc.style_id, doc.style_overrides)
    assert final.script.speakers["bia"].voice == "Leda" and "seu_rui" not in final.script.speakers
    assert final.voice.voice == "Puck"
    # os roteiros recentes do estilo entram no pedido, para o novo não repetir premissa, nomes e final
    recentes = [{"titulo": "O bicho da última fileira", "comeco": "No cinema mora um bicho.",
                 "fim": "A última fileira tá de olho.", "nomes": ["bia", "bicho"],
                 "partes": ["As regras são", "Por isso ninguém"]}]
    authoring.generate_script(service.get_doc(pid), style, recent=recentes)
    _, prompt, _ = pedidos[-1]
    assert 'Vídeos recentes deste formato' in prompt and '"O bicho da última fileira"' in prompt
    assert "personagens: bia, bicho" in prompt
    assert 'os trechos do meio abrem com "As regras são…", "Por isso ninguém…"' in prompt
    # o estilo informativo continua com o pedido de antes (e sem os vídeos recentes)
    info = get_style("curiosidades-short")
    authoring.generate_script(service.get_doc(pid).model_copy(update={"style_id": info.id}), info, recent=recentes)
    system, prompt, schema = pedidos[-1]
    assert system == authoring.SCRIPT_SYSTEM and "voices" not in schema["properties"]
    assert authoring.SHORT_LOOP_RULE in prompt and "Vídeos recentes" not in prompt
    assert "Estrutura (um ou mais segmentos por etapa, nesta ordem)" in prompt


def test_roteiros_recentes_do_mesmo_estilo(isolated_settings):
    from studio.core.project.document import Segment
    from studio.workers import tasks

    def cria(titulo, estilo, falas):
        pid = service.create_project(title=titulo, style_id=estilo, topic=titulo).id
        doc = service.get_doc(pid)
        doc.segments = [Segment(speaker=quem, text={"pt-BR": texto}) for quem, texto in falas]
        service.commit(pid, doc, "roteiro")
        return pid

    cria("A avó lutadora", STYLE, [("narrator", "Minha avó luta."), ("marcao", "Ih!"), ("narrator", "Fim da avó.")])
    cria("Outro estilo", "curiosidades-short", [("narrator", "Fato.")])
    cria("Sem roteiro", STYLE, [])
    novo = cria("O espirro", STYLE, [("narrator", "Quem espirra vira chefe."), ("narrator", "As regras são duas: x."),
                                      ("chefe", "Saúde!"), ("narrator", "Fim do espirro.")])
    atual = service.create_project(title="Novo", style_id=STYLE, topic="novo").id
    rec = tasks.recent_fiction(atual, STYLE)
    assert [r["titulo"] for r in rec] == ["O espirro", "A avó lutadora"]  # o mais novo primeiro, só o mesmo estilo
    assert rec[0]["partes"] == ["As regras são"]  # só os trechos do meio narrados: o molde que o novo não repete
    assert rec[1] == {"titulo": "A avó lutadora", "comeco": "Minha avó luta.", "fim": "Fim da avó.",
                      "nomes": ["marcao"], "partes": []}
    assert tasks.recent_fiction(novo, STYLE, limit=1)[0]["titulo"] == "A avó lutadora"  # o próprio fica de fora


def test_previa_3d_pelo_app_corta_o_video_nas_cenas(isolated_settings, motor_falso):
    pid = service.create_project(title="O dentista que cobra por sorriso", style_id=STYLE,
                                 topic="um dentista cobra cada sorriso do paciente").id
    _run("script", pid)
    _run("storyboard", pid)
    preview = _run("preview", pid)
    assert motor_falso and motor_falso[-1]["previa"] and motor_falso[-1]["op"].passo == 2
    assert preview["generated"].get("image", 0) == 0
    assert preview["generated"].get(cenas3d.KIND_DECUPAGEM) == 1
    entry = preview["langs"]["pt-BR"]
    cenas = [c for c in json.loads((isolated_settings.data_dir / entry["timeline"]).read_text(encoding="utf-8"))["scenes"]
             if c.get("id") != "endscreen"]
    assert preview["generated"].get(cenas3d.KIND_CENA) == len(cenas)
    timeline = json.loads((isolated_settings.data_dir / entry["timeline"]).read_text(encoding="utf-8"))
    assert motor_falso[-1]["quadros"] == timeline["durationInFrames"]
    for cena in timeline["scenes"]:
        assert cena["prov"] == "own" and cena["video"] and not cena.get("src")
        n = cena["durationInFrames"]
        assert int(cena["video_seconds"] * timeline["fps"]) >= n
        cinzas = _cinzas(isolated_settings.data_dir / cena["video"])
        assert len(cinzas) == n + 1
        # a prévia tem um quadro a cada 2, dobrado: o 1º da cena é o dele ou o vizinho
        f0 = cena["from"]
        assert any(_perto(cinzas[0], _valor(q)) for q in (f0 - 1, f0, f0 + 1)), (f0, cinzas[0])

    # De novo, sem mudança: o diretor, as câmeras e o render vêm do cache
    feitos = len(motor_falso)
    again = _run("preview", pid)
    assert len(motor_falso) == feitos
    assert again["generated"].get(cenas3d.KIND_DECUPAGEM, 0) == 0
    assert again["reused"].get(cenas3d.KIND_VIDEO) == 1
    assert again["reused"].get(cenas3d.KIND_CENA) == len(cenas) and not again["generated"].get(cenas3d.KIND_CENA)
