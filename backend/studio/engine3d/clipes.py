"""Clipes: os PNG de cada plano viram um mp4 assim que o plano fica pronto (e os PNG são apagados), e os clipes
se juntam no vídeo 3D. PNG de 1080x1920 ocupa ~2–3 MB: guardar o vídeo inteiro em PNG lota o disco."""
from __future__ import annotations

import subprocess
from pathlib import Path

from studio.config import get_settings
from studio.core.subproc import _NO_WINDOW


class ClipeFalhou(RuntimeError):
    pass


def codifica(pngs: list[Path], fps: float, saida: Path, crf: int = 12) -> None:
    """PNG em ordem -> mp4 H.264 quase sem perda (crf 12). Vale para quadros salteados (prévia)."""
    faltam = [p.name for p in pngs if not p.exists()]
    if not pngs or faltam:
        raise ClipeFalhou(f"{saida.name}: faltam quadros ({', '.join(faltam[:5]) or 'nenhum PNG'})")
    saida.parent.mkdir(parents=True, exist_ok=True)
    tmp = saida.with_name(saida.stem + ".parcial.mp4")
    cmd = [get_settings().ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "image2pipe",
           "-framerate", f"{fps:g}", "-c:v", "png", "-i", "-",
           "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
           "-pix_fmt", "yuv420p", "-threads", "4", "-movflags", "+faststart", str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            creationflags=_NO_WINDOW)
    assert proc.stdin is not None and proc.stderr is not None
    try:
        for p in pngs:
            proc.stdin.write(p.read_bytes())
        proc.stdin.close()
    except OSError:
        pass  # o ffmpeg caiu; o erro dele vem abaixo
    err = proc.stderr.read().decode("utf-8", "replace")
    if proc.wait() != 0:
        tmp.unlink(missing_ok=True)
        raise ClipeFalhou(f"{saida.name}: ffmpeg falhou: {err.strip()[-800:]}")
    tmp.replace(saida)


def junta(clipes: list[Path], saida: Path, audio: Path | None = None) -> None:
    """Concatena os clipes sem recodificar (mesmo formato) e, se houver, põe a voz por baixo. O vídeo manda na
    duração: a voz ganha silêncio no fim (apad), senão o -shortest corta o último quadro quando ela acaba antes."""
    lista = saida.with_name(saida.stem + ".lista.txt")
    lista.write_text("".join(f"file '{c.resolve().as_posix()}'\n" for c in clipes), encoding="utf-8")
    cmd = [get_settings().ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
           "-i", str(lista)]
    if audio is not None and audio.exists():
        cmd += ["-i", str(audio), "-map", "0:v", "-map", "1:a", "-af", "apad", "-c:a", "aac", "-b:a", "192k",
                "-shortest"]
    cmd += ["-c:v", "copy", "-movflags", "+faststart", str(saida)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=_NO_WINDOW, check=False)
    lista.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise ClipeFalhou(f"{saida.name}: ffmpeg falhou ao juntar: {proc.stderr.strip()[-800:]}")
