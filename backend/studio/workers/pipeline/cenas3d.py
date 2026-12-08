"""Cenas do 3D de blocos dentro do Builder (ADR 0005, fase 2).

Com a narração pronta e a timeline montada (as cenas do app já em quadros), o motor 3D faz um vídeo contínuo sobre a
fala inteira, e cada cena do app recebe o trecho dela, no quadro exato. Cada etapa fica no cache de artefatos:

  decupagem3d  o LLM decupa as palavras. A chave são os textos, sem os tempos: a prévia e o vídeo final usam a mesma
               decupagem (e ela sobrevive a uma voz regravada com outro ritmo).
  encenacao3d  compila a decupagem com os tempos reais e confere as câmeras com raios no Blender.
  video3d      o render da prévia (25% do tamanho, 1 amostra, um quadro a cada 2, levado a 30 qps) ou o do final.
  cena3d       o trecho de cada cena, sem som e com um quadro de folga no fim, e o pôster dela (o quadro do meio, base
               da capa).

A cena recebe `prov: "own"`: o renderer toca o trecho como vídeo próprio, em velocidade normal (ele tem os quadros da
cena e mais um) e sem efeito por cima (o estilo 3D não tem efeito, câmera nem transição).
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from studio.core.hashing import hash_obj
from studio.core.subproc import _NO_WINDOW
from studio.core.timeline import NarrationClip, normalize_words
from studio.engine3d import VERSAO_MOTOR, blender_exec, clipes, diretor, motor
from studio.engine3d import compila as CP
from studio.engine3d.blender.encenacao import Encenacao
from studio.media import audio as audio_mod

if TYPE_CHECKING:
    from studio.workers.pipeline.build import Builder

log = logging.getLogger(__name__)

KIND_DECUPAGEM, KIND_ENCENACAO, KIND_VIDEO, KIND_CENA = "decupagem3d", "encenacao3d", "video3d", "cena3d"
V = 1  # versão das chaves deste módulo
W_DIRETOR, W_PREVIA, W_FINAL, W_CORTES = 3.0, 8.0, 60.0, 1.0
"""Pesos na barra de progresso (a imagem de IA pesa 4): a prévia leva ~1 min a cada 25 s de vídeo; o final, ~12."""
ESPERA_S = 5.0
CRF_PREVIA, CRF_FINAL = 20, 14
NARRADOR = frozenset({"narrator", "narrador"})
MULTI_TRACK = ("O 3D de blocos ainda não faz vídeo com várias faixas de idioma: troque para um vídeo por idioma na "
               "aba Idiomas.")
SEM_BLENDER = "O 3D de blocos precisa do Blender 4.2 ou mais novo instalado neste computador."


def peso(mode: str) -> float:
    """Quanto o 3D de um idioma pesa na barra do build (`Builder._total`)."""
    return W_DIRETOR + (W_FINAL if mode == "final" else W_PREVIA) + W_CORTES


def palavras(builder: Builder, narration: dict[str, NarrationClip], timeline: dict[str, Any]) -> list[dict[str, Any]]:
    """As palavras da fala inteira no tempo do vídeo (s), como o diretor 3D lê. Quem fala vai em `who`; o narrador fica
    sem nome (voz de fora, que só vira boneco se o diretor quiser)."""
    starts = {n["segment_id"]: float(n["start"]) for n in timeline["narration"]}
    out: list[dict[str, Any]] = []
    for seg in builder.doc.segments:
        clip = narration[seg.id]
        t0 = starts[seg.id]
        who = None if seg.speaker in NARRADOR else seg.speaker
        for w in normalize_words(clip.words, clip.duration):
            item: dict[str, Any] = {"text": w.text, "start": round(t0 + w.start, 3), "end": round(t0 + w.end, 3)}
            if who:
                item["who"] = who
            out.append(item)
    return out


def ideia(builder: Builder) -> str:
    doc = builder.doc
    partes = [doc.title.strip(), (doc.topic or "").strip(), (doc.brief or "").strip()]
    vistos: list[str] = []
    for p in partes:
        if p and p not in vistos:
            vistos.append(p)
    return ". ".join(vistos)


def build(builder: Builder, lang: str, narration: dict[str, NarrationClip],
          timeline: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """O 3D do idioma, fatiado nas cenas da timeline: ({cena: {"path", "seconds", "prov"}}, {cena: pôster})."""
    from studio.workers.pipeline.build import BuildError

    fps = int(timeline["fps"])
    dur = int(timeline["durationInFrames"]) / fps
    words = palavras(builder, narration, timeline)
    if not words:
        raise BuildError("o 3D de blocos precisa de narração com palavras")
    previa = builder.mode != "final"

    def diz(msg: str) -> None:
        log.info("3d %s (%s): %s", builder.project_id, lang, msg)

    try:
        dados, dec_h = _decupagem(builder, lang, words, dur, diz)
        voz = [(n["path"], round(float(n["start"]), 3)) for n in timeline["narration"]]
        arq, enc_h = _encenacao(builder, dados, dec_h, words, dur, voz, diz)
        builder._tick("Encenação 3D pronta", W_DIRETOR)
        video, video_h = _render(builder, arq, enc_h, fps, previa, diz)
        out = _cortes(builder, video, video_h, timeline, previa)
    except clipes.ClipeFalhou as exc:
        raise BuildError(f"o vídeo 3D não foi cortado nas cenas: {exc}") from exc
    builder._tick("Cenas 3D prontas", W_CORTES)
    return out


# ------------------------------------------------------------------------------------------------ etapas
def _decupagem(builder: Builder, lang: str, words: list[dict[str, Any]], dur: float,
               diz: Callable[[str], None]) -> tuple[dict[str, Any], str]:
    inputs = {"words": [(w["text"], w.get("who")) for w in words], "ideia": ideia(builder), "lang": lang,
              "sistema": hash_obj(diretor.SISTEMA), "catalogo": hash_obj(diretor.texto_catalogo()), "v": V}
    h = hash_obj(inputs)
    store = builder.store
    with store.building(KIND_DECUPAGEM, h):
        cached = store.lookup(KIND_DECUPAGEM, h)
        if cached:
            builder.stats.hit(KIND_DECUPAGEM, True)
            return cached["decupagem"], h
        builder._check()
        builder._say("Diretor 3D decupando o roteiro")
        chama = diretor.chamada_do_app(builder.project_id, builder.sink.job_id)
        try:
            _enc, dados, avisos = diretor.dirige(words, dur, ideia=str(inputs["ideia"]), chama=chama)
        except CP.DecupagemInvalida as exc:
            from studio.workers.pipeline.build import BuildError

            raise BuildError(f"o diretor 3D devolveu uma decupagem inválida: {exc}") from exc
        for aviso in avisos:
            diz(f"decupagem: {aviso}")
        store.save(KIND_DECUPAGEM, h, {"decupagem": dados, "avisos": avisos}, "llm")
        builder.stats.hit(KIND_DECUPAGEM, False)
        return dados, h


def _encenacao(builder: Builder, dados: dict[str, Any], dec_h: str, words: list[dict[str, Any]], dur: float,
               voz: list[tuple[str, float]], diz: Callable[[str], None]) -> tuple[Path, str]:
    """A encenação compilada com os tempos reais, com as câmeras conferidas, e a voz inteira ao lado (`voz.wav`: a
    boca e o aceno dos bonecos seguem o volume dela)."""
    inputs = {"dec": dec_h, "words": [(w["text"], w["start"], w["end"], w.get("who")) for w in words],
              "dur": round(dur, 3), "voz": voz, "motor": VERSAO_MOTOR, "v": V}
    h = hash_obj(inputs)
    store = builder.store
    with store.building(KIND_ENCENACAO, h):
        cached = store.lookup(KIND_ENCENACAO, h)
        if cached:
            builder.stats.hit(KIND_ENCENACAO, True)
            return store.abs(cached["path"]), h
        pasta = store.dir_for(KIND_ENCENACAO, h)
        audio_mod.place_clips([(store.abs(rel), start, 1.0) for rel, start in voz], dur, pasta / "voz.wav")
        dec = CP.Decupagem.model_validate(dados)
        arq = pasta / "encenacao.json"
        builder._say("Conferindo as câmeras do 3D")
        _enc, avisos = _no_motor(builder, lambda: diretor.ajusta_cameras(dec, words, dur, arq, audio="voz.wav", log=diz))
        for aviso in avisos:
            diz(f"encenação: {aviso}")
        shutil.rmtree(pasta / "trabalho3d", ignore_errors=True)  # rostos e raios da conferência: o render refaz
        files = [store.rel(arq), store.rel(pasta / "voz.wav")]
        store.save(KIND_ENCENACAO, h, {"path": files[0], "files": files, "avisos": avisos}, "engine3d")
        builder.stats.hit(KIND_ENCENACAO, False)
        return arq, h


def _render(builder: Builder, arq: Path, enc_h: str, fps: int, previa: bool,
            diz: Callable[[str], None]) -> tuple[Path, str]:
    op = motor.Opcoes(qps=fps)
    if previa:
        op = motor.opcoes_previa(op)
    inputs = {"enc": enc_h, "previa": previa, "op": asdict(op), "motor": VERSAO_MOTOR, "v": V}
    h = hash_obj(inputs)
    store = builder.store
    w = W_PREVIA if previa else W_FINAL
    with store.building(KIND_VIDEO, h):
        cached = store.lookup(KIND_VIDEO, h)
        if cached:
            builder.stats.hit(KIND_VIDEO, True)
            builder._tick("Vídeo 3D pronto", w)
            return store.abs(cached["path"]), h
        trabalho = store.dir_for(KIND_VIDEO, h)
        feitos = [0]

        def ao_plano(n: int, total: int) -> None:
            builder._tick(f"{'Prévia' if previa else 'Vídeo'} 3D: plano {n} de {total}", w * (n - feitos[0]) / total)
            feitos[0] = n

        builder._say("Renderizando a prévia 3D" if previa else "Renderizando o vídeo 3D")
        res = _no_motor(builder, lambda: motor.render(arq, trabalho=trabalho, op=op, previa=previa, log=diz,
                                                       cancelado=builder.sink.cancelled, ao_plano=ao_plano))
        ruins = res.conferencia.get("com_problema") or []
        if ruins:
            diz(f"conferência: {len(ruins)} plano(s) com problema: {ruins}")
        if previa:
            video = _previa_30qps(arq, res.pasta, fps, res.pasta / "video_previa_30qps.mp4")
        elif res.video is None:
            from studio.workers.pipeline.build import BuildError

            raise BuildError("o vídeo 3D não foi montado: faltam clipes de planos")
        else:
            video = res.video
        rel = store.rel(video)
        store.save(KIND_VIDEO, h, {"path": rel, "files": [rel], "com_problema": ruins,
                                   "tempos": {k: round(v, 1) for k, v in res.tempos.items()}}, "engine3d")
        builder.stats.hit(KIND_VIDEO, False)
        return video, h


def _previa_30qps(arq: Path, pasta: Path, fps: int, saida: Path) -> Path:
    """A prévia sai com um quadro a cada 2, e cada plano arredonda os seus para cima: juntos, os clipes escorregam do
    tempo da fala. Aqui cada plano volta ao número exato de quadros a 30 qps (cada quadro dobrado) antes de juntar."""
    enc = Encenacao.de_arquivo(arq, fps=fps)
    tmp = pasta / "clipes_30qps"
    tmp.mkdir(parents=True, exist_ok=True)
    partes: list[Path] = []
    for p in enc.planos():
        parte = tmp / f"p{p['i']:03d}.mp4"
        _ffmpeg(["-i", str(pasta / "clipes" / f"p{p['i']:03d}.mp4"), "-an",
                 "-vf", f"fps={fps},tpad=stop_mode=clone:stop_duration=1", "-frames:v", str(p["f1"] - p["f0"]),
                 *_x264(CRF_PREVIA), str(parte)])
        partes.append(parte)
    clipes.junta(partes, saida)
    shutil.rmtree(tmp, ignore_errors=True)
    return saida


def _cortes(builder: Builder, video: Path, video_h: str, timeline: dict[str, Any],
            previa: bool) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    fps = int(timeline["fps"])
    crf = CRF_PREVIA if previa else CRF_FINAL
    store = builder.store
    cenas = [s for s in timeline["scenes"] if s.get("id") != "endscreen"]

    def corta(cena: dict[str, Any]) -> tuple[str, str, str, int]:
        f0, n = int(cena["from"]), int(cena["durationInFrames"])
        h = hash_obj({"video": video_h, "f0": f0, "n": n, "fps": fps, "crf": crf, "v": V})
        with store.building(KIND_CENA, h):
            cached = store.lookup(KIND_CENA, h)
            if cached:
                builder.stats.hit(KIND_CENA, True)
                return cena["id"], cached["path"], cached["poster"], n
            pasta = store.dir_for(KIND_CENA, h)
            clipe, poster = pasta / "cena.mp4", pasta / "poster.jpg"
            # Meio quadro antes do primeiro: o -ss em decimal não pode cair depois dele e perdê-lo.
            ini = max(0.0, (f0 - 0.5) / fps)
            _ffmpeg(["-ss", f"{ini:.6f}", "-i", str(video), "-an",
                     "-vf", "setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=1", "-frames:v", str(n + 1),
                     *_x264(crf), str(clipe)])
            _ffmpeg(["-ss", f"{n / 2 / fps:.6f}", "-i", str(clipe), "-frames:v", "1", "-q:v", "3", str(poster)])
            files = [store.rel(clipe), store.rel(poster)]
            store.save(KIND_CENA, h, {"path": files[0], "poster": files[1], "files": files}, "ffmpeg")
            builder.stats.hit(KIND_CENA, False)
            return cena["id"], files[0], files[1], n

    videos: dict[str, dict[str, Any]] = {}
    posters: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="cena3d") as pool:
        for sid, rel, poster, n in pool.map(corta, cenas):
            # Um quadro de folga: o renderer toca em velocidade normal e nunca chega ao último quadro do arquivo.
            videos[sid] = {"path": rel, "seconds": (n + 1) / fps, "prov": "own"}
            posters[sid] = poster
    return videos, posters


# ------------------------------------------------------------------------------------------------ apoio
def _no_motor[T](builder: Builder, fn: Callable[[], T]) -> T:
    """Roda no motor 3D: espera a vez (um Blender por vez na máquina), cancela junto com o job e troca os erros do
    motor pelos do build."""
    from studio.workers.pipeline.build import BuildCancelled, BuildError

    avisou = False
    while True:
        builder._check()
        try:
            return fn()
        except blender_exec.MotorOcupado:
            if not avisou:
                builder._say("Esperando o outro vídeo 3D terminar (um Blender por vez)")
                avisou = True
            time.sleep(ESPERA_S)
        except blender_exec.Cancelado as exc:
            raise BuildCancelled("cancelado pelo usuário") from exc
        except blender_exec.BlenderAusente as exc:
            raise BuildError(SEM_BLENDER) from exc
        except (blender_exec.BlenderFalhou, clipes.ClipeFalhou) as exc:
            raise BuildError(f"o motor 3D falhou: {str(exc)[-800:]}") from exc


def _x264(crf: int) -> list[str]:
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags",
            "+faststart"]


def _ffmpeg(args: list[str]) -> None:
    from studio.config import get_settings

    cmd = [get_settings().ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=_NO_WINDOW, check=False)
    if proc.returncode != 0:
        raise clipes.ClipeFalhou(f"ffmpeg falhou: {proc.stderr.strip()[-800:]}")
