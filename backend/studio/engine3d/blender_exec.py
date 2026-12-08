"""Chamada do Blender: acha o executável, garante um Blender por vez (trava) e lê o progresso plano a plano.

O render é limitado pela placa de vídeo (95–98% de uso): dois Blenders ao mesmo tempo não aceleram e só gastam RAM.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from studio.core.subproc import _NO_WINDOW, kill_tree

ENV_BLENDER = "ENGINE3D_BLENDER"
SCRIPT = Path(__file__).resolve().parent / "blender" / "cena3d.py"
LINHA_PLANO = re.compile(r"^plano (\d+): (\d+) quadros em (\d+)s \(([\d.]+)s/quadro")
LINHA_MONTADO = re.compile(r"^montado em ([\d.]+)s; (\d+) objetos")


class BlenderAusente(RuntimeError):
    pass


class BlenderFalhou(RuntimeError):
    pass


class MotorOcupado(RuntimeError):
    pass


class Cancelado(RuntimeError):
    pass


def _versao(p: Path) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)", p.parent.name)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def acha_blender() -> Path:
    """`ENGINE3D_BLENDER`, depois o Blender 4.x mais novo em Arquivos de Programas, depois o PATH."""
    env = os.environ.get(ENV_BLENDER)
    if env:
        if Path(env).is_file():
            return Path(env)
        raise BlenderAusente(f"{ENV_BLENDER} aponta para um arquivo que não existe: {env}")
    for base in {os.environ.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files"}:
        achados = sorted(Path(base, "Blender Foundation").glob("Blender 4.*/blender.exe"), key=_versao)
        achados = [p for p in achados if _versao(p) >= (4, 2)]
        if achados:
            return achados[-1]
    w = shutil.which("blender")
    if w:
        return Path(w)
    raise BlenderAusente("Blender 4.2 ou mais novo não encontrado (instale ou defina ENGINE3D_BLENDER)")


DISPONIVEL_S = 300.0
_achado: tuple[float, str | None, bool] | None = None  # (quando, ENGINE3D_BLENDER, achou)


def disponivel() -> bool:
    """O app acha o Blender? A resposta vale 5 min: a lista de estilos pergunta a cada tela que abre."""
    global _achado
    agora, env = time.monotonic(), os.environ.get(ENV_BLENDER)
    if _achado is None or _achado[1] != env or agora - _achado[0] > DISPONIVEL_S:
        try:
            acha_blender()
            ok = True
        except BlenderAusente:
            ok = False
        _achado = (agora, env, ok)
    return _achado[2]


# ------------------------------------------------------------------------------------------------ trava
def _vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return k32.GetLastError() == 5  # acesso negado: existe, mas é de outro usuário
        try:
            code = ctypes.c_ulong()
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


_NESTE_PROCESSO = threading.Lock()


class Trava:
    """Um Blender do motor por vez na máquina. Dentro do processo, um Lock (os jobs do app são threads); entre
    processos, um arquivo criado com O_EXCL com o PID de quem segura. Arquivo de processo que morreu é retomado."""

    def __init__(self, caminho: Path | None = None):
        self.caminho = caminho or Path(tempfile.gettempdir()) / "studio-engine3d.trava"

    def __enter__(self) -> Trava:
        if not _NESTE_PROCESSO.acquire(blocking=False):
            raise MotorOcupado("já tem um render 3D rodando neste app")
        try:
            for _ in range(3):
                try:
                    fd = os.open(self.caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    try:
                        pid = int(self.caminho.read_text(encoding="utf-8").strip() or 0)
                    except (OSError, ValueError):
                        pid = 0
                    # o próprio PID no arquivo é sobra: quem segura a trava neste processo segura o Lock acima
                    if pid and pid != os.getpid() and _vivo(pid):
                        raise MotorOcupado(f"já tem um render 3D rodando (PID {pid})") from None
                    self.caminho.unlink(missing_ok=True)
                    continue
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(str(os.getpid()))
                return self
            raise MotorOcupado(f"não consegui pegar a trava {self.caminho}")
        except BaseException:
            _NESTE_PROCESSO.release()
            raise

    def __exit__(self, *exc) -> None:
        try:
            self.caminho.unlink(missing_ok=True)
        finally:
            _NESTE_PROCESSO.release()


# ------------------------------------------------------------------------------------------------ execução
def comando(blender: Path, nome_set: str, encenacao: Path, trabalho: Path, qps: int, escala: float,
            amostras: int, leve: bool = True, passo: int = 1, planos: list[int] | None = None,
            saida: Path | None = None, extra: list[str] | None = None) -> list[str]:
    cmd = [str(blender), "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(SCRIPT), "--",
           nome_set, "--encenacao", str(encenacao), "--trabalho", str(trabalho), "--qps", str(qps),
           "--escala", f"{escala:g}", "--amostras", str(amostras), "--passo", str(passo)]
    if leve:
        cmd.append("--leve")
    if planos:
        cmd += ["--planos", ",".join(str(i) for i in planos)]
    if saida is not None:
        cmd += ["--saida", str(saida)]
    return cmd + list(extra or [])


def roda(cmd: list[str], ao_plano: Callable[[int, int, float], None] | None = None,
         log: Callable[[str], None] | None = None, cancelado: Callable[[], bool] | None = None) -> float | None:
    """Roda um Blender e chama `ao_plano(i, quadros, s_por_quadro)` a cada plano pronto. Devolve o tempo de
    montagem do cenário. Levanta BlenderFalhou (com o fim da saída) ou Cancelado (e mata a árvore). O cancelamento é
    conferido a cada segundo, não só quando o Blender escreve: um plano longo passa minutos calado."""
    extra: dict = {"creationflags": _NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", **extra)
    fim: deque[str] = deque(maxlen=40)
    montado = None
    parar, cancelou = threading.Event(), threading.Event()

    def vigia() -> None:
        while not parar.wait(1.0):
            if cancelado is not None and cancelado():
                cancelou.set()
                kill_tree(proc)
                return

    if cancelado is not None:
        threading.Thread(target=vigia, daemon=True, name="vigia-blender").start()
    try:
        assert proc.stdout is not None
        for linha in proc.stdout:
            linha = linha.rstrip()
            fim.append(linha)
            m = LINHA_PLANO.match(linha)
            if m:
                if log:
                    log(linha)
                if ao_plano:
                    ao_plano(int(m.group(1)), int(m.group(2)), float(m.group(4)))
            elif (m := LINHA_MONTADO.match(linha)) is not None:
                montado = float(m.group(1))
            elif log and (linha.startswith(("Error", "Traceback", "leve:")) or "Erro" in linha):
                log(linha)
            if cancelado and cancelado():
                raise Cancelado("render 3D cancelado")
        rc = proc.wait()
    except BaseException:
        kill_tree(proc)
        raise
    finally:
        parar.set()
    if cancelou.is_set():
        raise Cancelado("render 3D cancelado")
    if rc != 0:
        raise BlenderFalhou(f"Blender saiu com {rc}:\n" + "\n".join(fim))
    return montado
