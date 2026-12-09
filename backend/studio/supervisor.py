"""Supervisor e vigia do agente sempre ligado (ADR 0006, fase 0). Só biblioteca padrão.

Por que só a biblioteca padrão: o supervisor fica rodando o tempo todo com o Python do ambiente do app. Se ele
importasse os pacotes do app (pydantic, numpy...), os arquivos .pyd desses pacotes ficariam presos e o `uv sync` de
uma atualização não conseguiria trocá-los. Pelo mesmo motivo ele não importa `studio.config`: a pasta de dados, o
host e a porta vêm das mesmas variáveis `VS_*` (ou do `.env` da raiz) que a configuração do app lê.

Comandos (`pythonw -X utf8 -m studio.supervisor <comando> [--data-dir PASTA]`):

- `run`: o supervisor. Sobe o servidor (`python -m studio serve --background`) sem janela e sobe de novo quando ele
  cai, esperando mais a cada queda rápida (5 s, 10 s, 20 s... até 5 min). Antes de subir, sincroniza as dependências
  se o `backend/uv.lock` mudou (como o `scripts/start.ps1`). Se outro servidor já responde na porta (o app aberto à
  mão pelo `iniciar.cmd`), espera ele fechar. Um supervisor por vez (trava em arquivo).
- `vigia`: uma conferência (a tarefa agendada roda a cada 5 min). Supervisor parado: sobe outro. Servidor sem
  resposta ou com o laço travado em duas conferências seguidas (com `RECHECK_S` entre elas): derruba o servidor, e o
  supervisor sobe outro.
- `parar`: pausa o agente (cria `<dados>/agente/parado`) e desliga o servidor (pelo `POST /api/agent/shutdown`; se
  não fechar a tempo, derruba). Enquanto a pausa existir, nem o supervisor nem o vigia sobem nada.
- `ligar`: tira a pausa e sobe o supervisor, se ele não estiver rodando.
- `status`: mostra como está tudo.

Arquivos em `<dados>/agente/`, os mesmos de `studio/workers/agent/files.py`: `servidor.json`, `.token`, `parado` e
`supervisor.json` (este, só o supervisor grava), além de `supervisor.lock`. Logs em `<dados>/logs/`:
`supervisor.log`, `vigia.log`, `supervisor-comandos.log` (parar e ligar) e `servidor-saida.log` (a saída do servidor
fora do log dele, como um erro antes de o log começar; recomeça a cada subida). O log do próprio servidor é o
`agente.log` (`serve --background`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

AGENT_DIR = "agente"
SERVER_FILE = "servidor.json"
SUPERVISOR_FILE = "supervisor.json"
SUPERVISOR_LOCK = "supervisor.lock"
TOKEN_FILE = ".token"
STOP_FLAG = "parado"
INSTANCE_ENV = "VS_SUPERVISOR_INSTANCE"
SERVICE_ENV = "VS_SERVICE"

BACKOFF_MIN_S = 5.0
BACKOFF_MAX_S = 300.0
HEALTHY_S = 120.0  # o servidor que ficou de pé mais que isto volta a esperar o mínimo na próxima queda
POLL_S = 2.0  # de quanto em quanto o supervisor olha o servidor e a pausa
WAIT_FOREIGN_S = 30.0  # outro servidor na porta: espera e olha de novo
STOP_WAIT_S = 30.0  # pedido de desligar: quanto esperar antes de derrubar
RECHECK_S = 90.0  # vigia: segunda conferência antes de derrubar (o PC pode ter acabado de voltar da suspensão)
HEALTH_TIMEOUT_S = 20.0
SYNC_TIMEOUT_S = 1800
REPLACE_TRIES = 10  # gravar um .json enquanto outro processo lê: até ~2,7 s tentando

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
# Prioridade normal, como o app aberto à mão: a tarefa agendada roda abaixo do normal, e o filho herdaria.
NORMAL_PRIORITY = getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0)
BREAKAWAY = 0x01000000  # CREATE_BREAKAWAY_FROM_JOB: o supervisor não morre junto com a tarefa do vigia

log = logging.getLogger("studio.supervisor")


# ----------------------------------------------------------------------------- configuração


def _dotenv() -> dict[str, str]:
    """As variáveis do `.env` da raiz (nomes em maiúsculas), como a configuração do app lê."""
    values: dict[str, str] = {}
    try:
        text = (REPO_ROOT / ".env").read_text(encoding="utf-8")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.lower().startswith("export "):
            key = key[7:].strip()
        values[key.upper()] = value.strip().strip('"').strip("'")
    return values


def _setting(name: str, default: str) -> str:
    return os.environ.get(name) or _dotenv().get(name) or default


@dataclass(frozen=True)
class Config:
    data_dir: Path
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT

    @property
    def agent_dir(self) -> Path:
        return self.data_dir / AGENT_DIR

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def stop_flag(self) -> Path:
        return self.agent_dir / STOP_FLAG

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def ensure_dirs(self) -> None:
        self.agent_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)


def config_from(data_dir: str | None = None) -> Config:
    home = os.environ.get("USERPROFILE") or str(Path.home())
    folder = Path(data_dir or _setting("VS_DATA_DIR", str(Path(home) / "VideosStudioData")))
    host = _setting("VS_HOST", DEFAULT_HOST)
    if host in ("0.0.0.0", "::", ""):
        host = DEFAULT_HOST
    try:
        port = int(_setting("VS_PORT", str(DEFAULT_PORT)))
    except ValueError:
        port = DEFAULT_PORT
    return Config(data_dir=folder, host=host, port=port)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _setup_log(cfg: Config, name: str) -> None:
    cfg.ensure_dirs()
    handler = RotatingFileHandler(cfg.logs_dir / name, maxBytes=1024 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.handlers = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False


# ----------------------------------------------------------------------------- processos


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def process_created(pid: int) -> int | None:
    """Hora de criação do processo (número do sistema, só para comparar), ou None se não dá para saber."""
    if pid <= 0:
        return None
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            created, exited, kernel, user = (ctypes.c_ulonglong() for _ in range(4))
            if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                            ctypes.byref(kernel), ctypes.byref(user)):
                return None
            return int(created.value)
        finally:
            kernel32.CloseHandle(handle)
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def same_process(record: dict[str, Any] | None) -> int | None:
    """O pid do registro, se o processo ainda é o mesmo (vivo e com a mesma hora de criação); senão None."""
    if not record:
        return None
    try:
        pid = int(record.get("pid") or 0)
    except (TypeError, ValueError):
        return None
    if not pid_alive(pid):
        return None
    created = record.get("created")
    if created is not None:
        now = process_created(pid)
        if now is not None and now != created:
            return None  # o pid foi reaproveitado por outro processo
    return pid


def kill_tree(pid: int) -> None:
    """Derruba o processo e os filhos (o renderer, o ffmpeg)."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30,
                       creationflags=NO_WINDOW, check=False)
        return
    import signal

    try:
        os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def server_python() -> str:
    """O Python com console do ambiente (o servidor roda sem janela, mas com saída para o arquivo)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        return str(exe.with_name("python.exe"))
    return str(exe)


def gui_python() -> str:
    """O Python sem console (`pythonw.exe`) para subir o supervisor sem abrir janela."""
    exe = Path(sys.executable)
    if sys.platform == "win32" and exe.with_name("pythonw.exe").exists():
        return str(exe.with_name("pythonw.exe"))
    return str(exe)


# ----------------------------------------------------------------------------- arquivos


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Grava inteiro ou nada (arquivo temporário + troca). No Windows a troca falha enquanto outro processo lê o
    arquivo (o app, o vigia, o script): tenta de novo algumas vezes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))


class FileLock:
    """Trava exclusiva num arquivo, solta sozinha se o processo morre."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: Any = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")  # noqa: SIM115 - fica aberto enquanto a trava valer
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self._fh.close()
        self._fh = None


# ----------------------------------------------------------------------------- servidor


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))  # nada de proxy para o localhost


def health(cfg: Config, timeout: float = HEALTH_TIMEOUT_S) -> dict[str, Any] | None:
    """A saúde do laço (`GET /api/agent/health`), ou None se o servidor não responde."""
    try:
        with _opener().open(f"{cfg.base_url}/api/agent/health", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def healthy(data: dict[str, Any] | None) -> bool:
    if not data or not data.get("ok"):
        return False
    if data.get("stale"):
        return False
    return not (data.get("enabled") and not data.get("running"))


def port_open(cfg: Config) -> bool:
    try:
        with socket.create_connection((cfg.host, cfg.port), timeout=1.0):
            return True
    except OSError:
        return False


def request_shutdown(cfg: Config) -> bool:
    try:
        token = (cfg.agent_dir / TOKEN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not token:
        return False
    req = urllib.request.Request(f"{cfg.base_url}/api/agent/shutdown", data=b"", method="POST",
                                 headers={"X-Offscreen-Token": token})
    try:
        with _opener().open(req, timeout=10) as resp:
            return resp.status == 200
    except OSError:
        return False


def server_record(cfg: Config) -> dict[str, Any] | None:
    return read_json(cfg.agent_dir / SERVER_FILE)


def server_command() -> list[str]:
    return [server_python(), "-X", "utf8", "-m", "studio", "serve", "--background"]


def spawn_server(cfg: Config, instance: str) -> subprocess.Popen[bytes]:
    env = dict(os.environ)
    env.update({"PYTHONUTF8": "1", "VS_DATA_DIR": str(cfg.data_dir), INSTANCE_ENV: instance, SERVICE_ENV: "1"})
    cfg.ensure_dirs()
    with open(cfg.logs_dir / "servidor-saida.log", "wb") as out:
        return subprocess.Popen(server_command(), cwd=str(REPO_ROOT), env=env, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, creationflags=NO_WINDOW | NORMAL_PRIORITY)


def _venv_dir(cfg: Config) -> Path:
    if sys.prefix != sys.base_prefix:  # rodando de dentro do ambiente do app
        return Path(sys.prefix)
    return Path(os.environ.get("UV_PROJECT_ENVIRONMENT") or (cfg.data_dir / ".venv-backend"))


def sync_dependencies(cfg: Config) -> str | None:
    """Sincroniza o ambiente quando o `uv.lock` mudou (o mesmo carimbo do `scripts/start.ps1`). Devolve o que fez."""
    lock = REPO_ROOT / "backend" / "uv.lock"
    venv = _venv_dir(cfg)
    stamp = venv / ".uv-lock-sincronizado"
    if not lock.exists() or not venv.exists():
        return None
    digest = hashlib.sha256(lock.read_bytes()).hexdigest().upper()  # o Get-FileHash do start.ps1 grava assim
    try:
        last = stamp.read_text(encoding="ascii").strip()
    except OSError:
        last = ""
    if digest.lower() == last.lower():
        return None
    uv = shutil.which("uv")
    if not uv:
        return "o uv.lock mudou, mas o uv não está no PATH: rode scripts\\setup.ps1"
    env = dict(os.environ, UV_PROJECT_ENVIRONMENT=str(venv))
    try:
        proc = subprocess.run([uv, "sync", "--project", "backend", "--extra", "asr", "--extra", "cutout", "--inexact"],
                              cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=SYNC_TIMEOUT_S, creationflags=NO_WINDOW, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"não deu para atualizar as dependências: {exc}"
    if proc.returncode == 0:
        stamp.write_text(digest, encoding="ascii")
        return "dependências atualizadas"
    return f"uv sync falhou (código {proc.returncode}): {(proc.stderr or '').strip()[-400:]}"


def next_backoff(lived_s: float, current: float) -> float:
    """Espera antes de subir de novo: o mínimo se o servidor ficou de pé, o dobro a cada queda rápida."""
    if lived_s >= HEALTHY_S:
        return BACKOFF_MIN_S
    return min(max(current, BACKOFF_MIN_S) * 2, BACKOFF_MAX_S)


# ----------------------------------------------------------------------------- supervisor


class Supervisor:
    def __init__(self, cfg: Config, *, sync: bool = True) -> None:
        self.cfg = cfg
        self.sync = sync
        self.state: dict[str, Any] = {}

    def save(self, **changes: Any) -> None:
        self.state.update(changes)
        try:
            write_json(self.cfg.agent_dir / SUPERVISOR_FILE, self.state)
        except OSError as exc:  # o estado fica na memória e vai na próxima gravação; o supervisor não pode cair
            log.warning("não deu para gravar o %s: %s", SUPERVISOR_FILE, exc)

    def note(self, message: str) -> None:
        if self.state.get("message") != message:
            log.info(message)
            self.save(message=message)

    def paused(self) -> bool:
        return self.cfg.stop_flag.exists()

    def sleep(self, seconds: float) -> bool:
        """Espera `seconds`, olhando a pausa. Devolve True se você pausou o agente nesse meio-tempo."""
        end = time.monotonic() + seconds
        while True:
            if self.paused():
                return True
            left = end - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(POLL_S, left))

    def stop_child(self, proc: subprocess.Popen[bytes]) -> None:
        request_shutdown(self.cfg)
        try:
            proc.wait(timeout=STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            log.warning("o servidor não fechou em %.0f s: derrubando", STOP_WAIT_S)
            kill_tree(proc.pid)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass

    def run(self) -> int:
        cfg = self.cfg
        lock = FileLock(cfg.agent_dir / SUPERVISOR_LOCK)
        if not lock.acquire():
            log.info("outro supervisor já está rodando")
            return 0
        pid = os.getpid()
        self.state = {"pid": pid, "created": process_created(pid), "started_at": _now(), "restarts": 0,
                      "last_exit_code": None, "last_exit_at": None, "server_pid": None, "instance": None,
                      "message": ""}
        self.note("supervisor ligado")
        backoff = BACKOFF_MIN_S
        try:
            while True:
                if self.paused():
                    self.note("pausado por você")
                    break
                other = health(cfg, timeout=5.0)
                if other is not None or port_open(cfg):
                    self.note("outro servidor do Offscreen está aberto nesta porta: esperando ele fechar"
                              if other is not None else f"a porta {cfg.port} está ocupada por outro programa: esperando")
                    self.sleep(WAIT_FOREIGN_S)  # a pausa, se veio, é vista no começo da volta
                    continue
                if self.sync:
                    done = sync_dependencies(cfg)
                    if done:
                        log.info(done)
                instance = uuid.uuid4().hex
                try:
                    proc = spawn_server(cfg, instance)
                except OSError as exc:
                    backoff = next_backoff(0.0, backoff)
                    self.note(f"não deu para subir o servidor ({exc}): tento de novo em {backoff:.0f} s")
                    self.sleep(backoff)
                    continue
                started = time.monotonic()
                self.save(server_pid=proc.pid, instance=instance, server_started_at=_now())
                self.note("servidor no ar")
                while proc.poll() is None:
                    if self.sleep(POLL_S):
                        self.note("pausado por você: desligando o servidor")
                        self.stop_child(proc)
                        break
                code = proc.poll()
                lived = time.monotonic() - started
                self.save(last_exit_code=code, last_exit_at=_now(), server_pid=None, instance=None)
                if self.paused():
                    self.note("pausado por você")
                    break
                backoff = next_backoff(lived, backoff)
                self.save(restarts=int(self.state.get("restarts") or 0) + 1)
                self.note(f"o servidor fechou (código {code}) depois de {lived:.0f} s: sobe de novo em {backoff:.0f} s")
                self.sleep(backoff)
        finally:
            self.save(server_pid=None, instance=None, stopped_at=_now())
            lock.release()
        return 0


# ----------------------------------------------------------------------------- vigia, parar, ligar


def supervisor_pid(cfg: Config) -> int | None:
    return same_process(read_json(cfg.agent_dir / SUPERVISOR_FILE))


def start_supervisor(cfg: Config) -> None:
    """Sobe o supervisor sem janela, solto deste processo (que pode ser a tarefa do vigia, que acaba logo)."""
    cmd = [gui_python(), "-X", "utf8", "-m", "studio.supervisor", "run", "--data-dir", str(cfg.data_dir)]
    flags = DETACHED | NEW_GROUP | NORMAL_PRIORITY
    for extra in (BREAKAWAY, 0):  # a tarefa pode não deixar sair do grupo dela: aí vai sem
        try:
            subprocess.Popen(cmd, cwd=str(REPO_ROOT), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags | extra if sys.platform == "win32" else 0,
                             close_fds=True, start_new_session=sys.platform != "win32")
            return
        except OSError:
            if not extra:
                raise


def vigia(cfg: Config) -> str:
    """Uma conferência. Devolve: pausado | supervisor | ok | reiniciado | sem_servidor."""
    if cfg.stop_flag.exists():
        return "pausado"
    if supervisor_pid(cfg) is None:
        start_supervisor(cfg)
        log.info("o supervisor estava parado: subi outro")
        return "supervisor"
    if healthy(health(cfg)):
        return "ok"
    time.sleep(RECHECK_S)
    if cfg.stop_flag.exists():
        return "pausado"
    data = health(cfg)
    if healthy(data):
        return "ok"
    pid = same_process(server_record(cfg))
    if pid is None:
        log.info("servidor ainda não respondeu (subindo ou atualizando as dependências)")
        return "sem_servidor"
    why = "não responde" if data is None else ("com o laço travado" if data.get("stale") else "com o laço parado")
    log.warning("servidor (pid %s) %s em duas conferências: derrubado; o supervisor sobe outro", pid, why)
    kill_tree(pid)
    return "reiniciado"


def parar(cfg: Config) -> str:
    cfg.ensure_dirs()
    cfg.stop_flag.write_text(_now(), encoding="utf-8")
    log.info("pausado por você")
    record_pid = same_process(server_record(cfg))
    if health(cfg, timeout=5.0) is None and record_pid is None:
        return "pausado (o servidor já estava parado)"
    if supervisor_pid(cfg) is None:  # sem supervisor (app aberto à mão): este comando desliga
        request_shutdown(cfg)
    end = time.monotonic() + STOP_WAIT_S + 10
    while time.monotonic() < end:
        if health(cfg, timeout=3.0) is None and (record_pid is None or not pid_alive(record_pid)):
            return "pausado e servidor desligado"
        time.sleep(1.0)
    if record_pid is not None and pid_alive(record_pid):
        kill_tree(record_pid)
        return "pausado; o servidor não fechou a tempo e foi derrubado"
    return "pausado; o servidor ainda responde na porta (não é deste agente?)"


def ligar(cfg: Config) -> str:
    cfg.ensure_dirs()
    cfg.stop_flag.unlink(missing_ok=True)
    if supervisor_pid(cfg) is not None:
        return "o agente já estava ligado"
    start_supervisor(cfg)
    log.info("ligado por você")
    return "ligado (o servidor sobe em alguns segundos)"


def status_text(cfg: Config) -> str:
    sup = read_json(cfg.agent_dir / SUPERVISOR_FILE) or {}
    sup_pid = same_process(sup)
    data = health(cfg, timeout=5.0)
    lines = ["Agente do Offscreen", f"  Pasta de dados: {cfg.data_dir}", f"  Endereço: {cfg.base_url}",
             f"  Pausado por você: {'sim' if cfg.stop_flag.exists() else 'não'}"]
    if sup_pid:
        lines.append(f"  Supervisor: rodando (processo {sup_pid}, desde {sup.get('started_at')}, "
                     f"{int(sup.get('restarts') or 0)} reinícios do servidor)")
        if sup.get("message"):
            lines.append(f"    {sup['message']}")
    else:
        lines.append("  Supervisor: parado")
    if data is None:
        lines.append(f"  Servidor: a porta {cfg.port} está ocupada, mas não responde como o agente (app de uma versão "
                     "antiga ou outro programa)" if port_open(cfg) else "  Servidor: não responde")
    else:
        mode = "segundo plano" if data.get("service") else "aberto à mão"
        loop = "laço travado" if data.get("stale") else ("laço ok" if data.get("running") else "laço parado")
        lines.append(f"  Servidor: no ar (processo {data.get('pid')}, {mode}, {loop}, "
                     f"última volta há {data.get('round_age_s')} s)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="studio.supervisor", description="Supervisor e vigia do agente do Offscreen")
    parser.add_argument("command", choices=("run", "vigia", "parar", "ligar", "status"))
    parser.add_argument("--data-dir", default=None, help="pasta de dados (padrão: VS_DATA_DIR ou ~/VideosStudioData)")
    parser.add_argument("--sem-sync", action="store_true", help="run: não sincroniza as dependências antes de subir")
    args = parser.parse_args(argv)
    cfg = config_from(args.data_dir)
    cfg.ensure_dirs()
    if args.command == "run":
        _setup_log(cfg, "supervisor.log")
        return Supervisor(cfg, sync=not args.sem_sync).run()
    if args.command == "status":
        print(status_text(cfg))
        return 0
    _setup_log(cfg, "vigia.log" if args.command == "vigia" else "supervisor-comandos.log")
    result = {"vigia": vigia, "parar": parar, "ligar": ligar}[args.command](cfg)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
