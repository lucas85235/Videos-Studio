"""O que está instalado para o agente ficar ligado 24 horas (ADR 0006, fase 0).

- Duas tarefas do Agendador do Windows, criadas por `scripts/agente-sempre-ligado.ps1`: `TASK_AGENT` sobe o
  supervisor ao entrar no Windows; `TASK_WATCH` roda o vigia a cada 5 min.
- O supervisor (`studio/supervisor.py`) grava o estado dele em `<dados>/agente/supervisor.json`.
- A pausa (`-Parar`) é o arquivo `<dados>/agente/parado`.

A consulta às tarefas (`schtasks /Query`) fica guardada por 1 min.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from studio.config import REPO_ROOT, get_settings
from studio.workers.agent import files

TASK_AGENT = "Offscreen Agente"
TASK_WATCH = "Offscreen Vigia"
SCRIPT = REPO_ROOT / "scripts" / "agente-sempre-ligado.ps1"
CACHE_S = 60

_cache: tuple[float, dict[str, Any]] | None = None


def _default_data_dir() -> Path:
    home = os.environ.get("USERPROFILE") or str(Path.home())
    return Path(home) / "VideosStudioData"


def command(flag: str = "") -> str:
    """Comando do PowerShell para o script (com a pasta de dados quando ela não é a padrão)."""
    extra = f" {flag}" if flag else ""
    data_dir = get_settings().data_dir
    try:
        custom = data_dir.resolve() != _default_data_dir().resolve()
    except OSError:
        custom = True
    if custom:
        extra += f' -DataDir "{data_dir}"'
    return f'powershell -ExecutionPolicy Bypass -File "{SCRIPT}"{extra}'


def _task_exists(name: str) -> bool:
    from studio.core.subproc import run_tree

    proc = run_tree(["schtasks", "/Query", "/TN", name], timeout=15)
    return proc.returncode == 0


def tasks(refresh: bool = False) -> dict[str, Any]:
    global _cache
    if sys.platform != "win32":
        return {"supported": False, "agent_task": False, "watch_task": False, "error": None}
    if refresh or _cache is None or time.monotonic() - _cache[0] >= CACHE_S:
        found: dict[str, Any] = {"supported": True, "agent_task": False, "watch_task": False, "error": None}
        try:
            found["agent_task"] = _task_exists(TASK_AGENT)
            found["watch_task"] = _task_exists(TASK_WATCH)
        except (OSError, subprocess.TimeoutExpired) as exc:
            found["error"] = f"não foi possível consultar o Agendador de Tarefas ({type(exc).__name__})"
        _cache = (time.monotonic(), found)
    return dict(_cache[1])


def supervisor() -> dict[str, Any]:
    """O supervisor está vivo? (pelo `supervisor.json` e pelo processo, conferido pela hora de criação)."""
    from studio.workers.ops.lock import pid_alive, process_created

    data = files.read_json(files.SUPERVISOR_FILE) or {}
    try:
        pid = int(data.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    running = pid > 0 and pid_alive(pid)
    if running and data.get("created") is not None:
        now_created = process_created(pid)
        running = now_created is None or now_created == data.get("created")
    return {
        "running": running,
        "pid": pid or None,
        "started_at": data.get("started_at"),
        "restarts": int(data.get("restarts") or 0),
        "last_exit_code": data.get("last_exit_code"),
        "last_exit_at": data.get("last_exit_at"),
        "message": str(data.get("message") or ""),
    }


def status(refresh: bool = False) -> dict[str, Any]:
    return {
        **tasks(refresh),
        "supervisor": supervisor(),
        "paused": files.paused(),
        "commands": {
            "install": command(),
            "status": command("-Status"),
            "stop": command("-Parar"),
            "start": command("-Ligar"),
            "remove": command("-Remover"),
        },
    }
