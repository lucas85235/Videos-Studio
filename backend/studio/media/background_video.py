"""Vídeo de fundo (gameplay, clipes próprios) atrás do texto e da narração.

QA dos testadores (26/11): "não tem opção de incluir vídeos — quero gameplay de fundo enquanto o texto e a narração
aparecem" (o formato dos reels de gameplay com texto grande). O usuário envia um ou mais vídeos (no projeto ou na
biblioteca do canal, `library/background/<canal>/`) e escolhe onde eles entram:

- `cards`: só nas cenas sem imagem (cartão tipográfico, de dado, título), no lugar do fundo liso do estilo;
- `all`: em todas as cenas, no lugar das imagens.

O vídeo toca contínuo, como uma transmissão por baixo da edição: cada cena pega o trecho do instante em que ela
começa (o ponteiro anda também nas cenas que mostram imagem). Com vários arquivos, um segue o outro; o trecho que não
cabe inteiro numa cena pula para o começo do próximo arquivo (no corte, onde o pulo não se vê).

O renderer recebe um proxy por arquivo (mudo, recortado para cobrir o quadro, no tamanho e fps do vídeo), feito uma
vez e reaproveitado entre a prévia e o final: a janela do proxy vai em degraus de `WINDOW_STEP_S` (a voz da prévia e a
da API têm durações diferentes). Arquivo mais longo que o vídeo: cada projeto começa num ponto diferente dele (pela
semente), para os vídeos do mesmo canal não repetirem os mesmos segundos de gameplay.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import random
from pathlib import Path
from typing import Any

from studio.config import get_settings
from studio.core.project.document import BackgroundVideo
from studio.media import reference_video
from studio.media.ffmpeg import FFmpegError, run_ffmpeg

log = logging.getLogger(__name__)

PROJECT_DIR = "background"
"""Pasta dos vídeos de fundo do projeto: `uploads/<projeto>/background/`."""
LIBRARY_DIR = "library/background"
"""Biblioteca do canal: `library/background/<canal>/` (vale para todos os vídeos do canal)."""
VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v"})
MAX_BYTES = 2 * 1024**3
WINDOW_STEP_S = 120.0
"""Degrau da janela do proxy: a prévia (voz local) e o final (voz da API) caem no mesmo proxy."""
MIN_LOOP_S = 30.0
"""Arquivo mais curto que isto vira um proxy em loop com esta duração (o clipe de 5 s não congela na cena)."""
COVER_MARGIN = 1.2
"""Folga sobre a duração do vídeo antes de parar de preparar arquivos (os pulos de arquivo no corte gastam um pouco)."""
DEFAULT_DIM = 0.25
CARD_DIM_KINDS = frozenset({"title", "count", "quote", "text", "stat", "compare", "chart"})
"""Cartões com texto grande por cima: o fundo escurece pelo menos `CARD_MIN_DIM` (o texto se lê sobre o gameplay)."""
CARD_MIN_DIM = 0.5
BG_CRF = 24
"""Qualidade do proxy (o clipe do acervo usa 20): o fundo fica escurecido atrás do texto, e o gameplay de 10 min em
1080p com CRF 20 passava de meio giga por projeto."""


class BackgroundError(RuntimeError):
    pass


def project_dir(project_id: str) -> Path:
    return get_settings().data_dir / "uploads" / project_id / PROJECT_DIR


def library_dir(channel_id: str) -> Path:
    return get_settings().data_dir / LIBRARY_DIR / channel_id


def window_for(need_s: float, dur_s: float) -> float:
    """A janela do arquivo que o proxy cobre: o vídeo inteiro em degraus de `WINDOW_STEP_S`, no máximo o arquivo."""
    step = max(WINDOW_STEP_S, math.ceil(max(0.0, need_s) / WINDOW_STEP_S) * WINDOW_STEP_S)
    return round(min(dur_s, step), 3)


def start_offset(dur_s: float, window_s: float, seed: str) -> float:
    """Onde o proxy começa no arquivo: 0 quando o arquivo cabe inteiro; senão um ponto pela semente do projeto (em
    segundos inteiros: a mesma semente cai no mesmo proxy)."""
    room = dur_s - window_s
    if room < 1.0:
        return 0.0
    return float(int(random.Random(seed).uniform(0.0, room)))


def _proxy_filter(width: int, height: int, fps: int) -> str:
    """Cobre o quadro (recorta o que sobra: o gameplay deitado no Short fica no centro, sem barra)."""
    return (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},"
            f"fps={fps},format=yuv420p")


def make_proxy(src: Path, offset: float, length: float, out: Path, *, width: int, height: int, fps: int,
               loop: bool) -> Path:
    """O trecho `[offset, offset+length]` em h264 mudo (loop: o arquivo repetido até `length`). Já feito: não refaz."""
    from studio.media import clips

    if out.is_file() and out.stat().st_size > 0:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.{random.getrandbits(32):08x}.mp4")
    pre = ["-stream_loop", "-1"] if loop else ["-ss", f"{max(0.0, offset):.3f}"]
    try:
        run_ffmpeg([*pre, "-t", f"{length:.3f}", "-i", str(src), "-t", f"{length:.3f}", "-an", "-sn", "-dn",
                    "-vf", _proxy_filter(width, height, fps), "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", str(BG_CRF), "-g", str(clips.PROXY_GOP), "-keyint_min", str(clips.PROXY_GOP),
                    "-movflags", "+faststart", str(tmp)], timeout=max(600, int(length * 4)))
        if not tmp.is_file() or tmp.stat().st_size == 0:
            raise BackgroundError("O ffmpeg não gerou o vídeo de fundo.")
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def prepare(bg: BackgroundVideo, project_id: str, seed: str, need_s: float, *, width: int, height: int,
            fps: int, ready_only: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    """Os proxies dos arquivos do fundo ({"path", "seconds"}, na ordem) e os avisos. Arquivo que sumiu ou que não abre
    sai com aviso; para quando o que já foi preparado cobre o vídeo (os seguintes nunca seriam alcançados).
    `ready_only`: só os proxies que já existem (o rascunho da Timeline não espera o ffmpeg de um gameplay longo)."""
    from studio.media import clips

    data_dir = get_settings().data_dir
    proxies: list[dict[str, Any]] = []
    warnings: list[str] = []
    covered = 0.0
    for rel in bg.files:
        if covered >= need_s * COVER_MARGIN + 10:
            break
        src = data_dir / rel
        name = Path(rel).name
        if not src.is_file():
            warnings.append(f"O vídeo de fundo {name} sumiu da pasta: ficou de fora (envie de novo).")
            continue
        try:
            info = reference_video.probe(src)
            dur = float(info["dur"])
        except (reference_video.ReferenceVideoError, FFmpegError, OSError, KeyError, ValueError) as exc:
            warnings.append(f"O vídeo de fundo {name} não abriu ({exc}): ficou de fora.")
            continue
        if dur < 0.5:
            warnings.append(f"O vídeo de fundo {name} é curto demais: ficou de fora.")
            continue
        loop = dur < MIN_LOOP_S
        window = MIN_LOOP_S if loop else window_for(need_s, dur)
        offset = 0.0 if loop else start_offset(dur, window, f"{seed}:{rel}")
        params = {"src": clips.file_key(src), "a": offset, "len": window, "w": width, "h": height, "fps": fps,
                  "loop": loop, "v": 1}
        key = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
        out_rel = f"uploads/{project_id}/clips/bg-{key}.mp4"
        if ready_only and not (data_dir / out_rel).is_file():
            warnings.append(f"O vídeo de fundo {name} {PREPARING}.")
            continue
        try:
            make_proxy(src, offset, window, data_dir / out_rel, width=width, height=height, fps=fps, loop=loop)
        except (BackgroundError, FFmpegError, OSError) as exc:
            log.warning("vídeo de fundo %s: %s", rel, exc)
            warnings.append(f"O vídeo de fundo {name} não pôde ser preparado: ficou de fora.")
            continue
        proxies.append({"path": out_rel, "seconds": window})
        covered += window
    return proxies, warnings


PREPARING = "ainda está sendo preparado"
"""Fim do aviso do rascunho quando o proxy do arquivo ainda não existe (quem conta os avisos procura por ele)."""

POSTER_AT = 0.4
"""Onde sai o quadro da capa no proxy (fração da duração): longe da abertura do gameplay (menu, tela de carregamento)."""


def poster(proxy: dict[str, Any]) -> str | None:
    """Um quadro do vídeo de fundo, no tamanho do vídeo, para o fundo da capa quando o vídeo não tem imagem (modo
    `all`: o gameplay toma o lugar das imagens e nenhuma imagem de IA é gerada). Já feito: não refaz. None se falhar."""
    data_dir = get_settings().data_dir
    src = data_dir / proxy["path"]
    out = src.with_name(f"{src.stem}-capa.jpg")
    if out.is_file() and out.stat().st_size > 0:
        return out.relative_to(data_dir).as_posix()
    at = max(0.0, float(proxy.get("seconds") or 0.0) * POSTER_AT)
    try:
        run_ffmpeg(["-ss", f"{at:.3f}", "-i", str(src), "-frames:v", "1", "-q:v", "2", str(out)], timeout=120)
    except (FFmpegError, OSError) as exc:
        log.warning("quadro do vídeo de fundo para a capa falhou: %s", exc)
        return None
    return out.relative_to(data_dir).as_posix() if out.is_file() else None


def _backdrop_off(scene: dict[str, Any]) -> bool:
    """A imagem do cartão que o renderer troca pelo fundo do estilo (preta ou lisa demais: `cardBackdropOff`)."""
    from studio.core.timeline import CARD_BG_MIN_DETAIL, CARD_BG_MIN_LUMA

    luma, detail = scene.get("bg_luma"), scene.get("bg_detail")
    return ((isinstance(luma, (int, float)) and luma < CARD_BG_MIN_LUMA)
            or (isinstance(detail, (int, float)) and detail < CARD_BG_MIN_DETAIL))


def eligible(scene: dict[str, Any], mode: str) -> bool:
    """A cena mostra o vídeo de fundo? `all`: todas (menos a tela final); `cards`: as que ficariam com o fundo liso do
    estilo (sem imagem, sem clipe, sem subplanos, ou com a imagem que o cartão troca pelo fundo do estilo)."""
    if scene.get("kind") == "endscreen" or mode not in ("cards", "all"):
        return False
    if mode == "all":
        return True
    if scene.get("video") or scene.get("shots"):
        return False
    return not scene.get("src") or _backdrop_off(scene)


def assign(scenes: list[dict[str, Any]], proxies: list[dict[str, Any]], mode: str, dim: float, fps: int) -> int:
    """Põe `bg` ({"video", "clipIn", "seconds", "dim"}) nas cenas que mostram o fundo, com o ponteiro contínuo do
    vídeo (anda em todas as cenas). Devolve quantas cenas ganharam fundo."""
    if not proxies or mode not in ("cards", "all"):
        return 0
    k, pointer, count = 0, 0.0, 0
    for scene in scenes:
        if scene.get("kind") == "endscreen":
            continue
        dur = max(0.0, float(scene.get("durationInFrames") or 0) / fps)
        if pointer > 0 and pointer + dur > float(proxies[k]["seconds"]) + 1e-6:
            k, pointer = (k + 1) % len(proxies), 0.0
        if eligible(scene, mode):
            seconds = float(proxies[k]["seconds"]) - pointer
            scene_dim = dim
            if scene.get("kind") in CARD_DIM_KINDS:
                scene_dim = max(dim, CARD_MIN_DIM)
            scene["bg"] = {"video": proxies[k]["path"], "clipIn": round(pointer, 3), "seconds": round(seconds, 3),
                           "dim": round(min(0.85, scene_dim), 3)}
            count += 1
        pointer += dur
    return count
