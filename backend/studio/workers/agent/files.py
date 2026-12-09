"""Arquivos do agente na pasta de dados, lidos pelo supervisor e pelo vigia (`studio/supervisor.py`).

Contrato (o supervisor só usa a biblioteca padrão e não importa este módulo, então os nomes ficam iguais nos dois):

- `<dados>/agente/servidor.json`: o servidor em pé, gravado quando o laço do agente começa e apagado quando ele
  para. `{"pid", "created", "instance", "port", "service", "started_at"}`. O vigia usa o `pid` (conferido pelo
  `created`, a hora de criação do processo) para derrubar um servidor travado.
- `<dados>/agente/.token`: segredo que o `POST /api/agent/shutdown` exige no cabeçalho `X-Offscreen-Token`. O nome
  começa com ponto: a rota `/files` não serve arquivos assim.
- `<dados>/agente/parado`: existe quando você pausou o agente; o supervisor não sobe o servidor e o vigia não religa.
- `<dados>/agente/supervisor.json`: estado do supervisor (gravado só por ele).
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from studio.config import get_settings

DIR = "agente"
SERVER_FILE = "servidor.json"
SUPERVISOR_FILE = "supervisor.json"
TOKEN_FILE = ".token"
STOP_FLAG = "parado"
INSTANCE_ENV = "VS_SUPERVISOR_INSTANCE"  # o supervisor reconhece o servidor que ele mesmo subiu
SERVICE_ENV = "VS_SERVICE"  # "1": servidor em segundo plano (`serve --background`)
REPLACE_TRIES = 10


def agent_dir() -> Path:
    path = get_settings().data_dir / DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def service_mode() -> bool:
    return os.environ.get(SERVICE_ENV) == "1"


def instance() -> str | None:
    return os.environ.get(INSTANCE_ENV) or None


def _write_json(path: Path, data: dict[str, Any]) -> None:
    """Grava inteiro ou nada. No Windows a troca falha enquanto o vigia lê o arquivo: tenta de novo algumas vezes."""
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


def read_json(name: str) -> dict[str, Any] | None:
    try:
        data = json.loads((agent_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_server_file(started_at: datetime | None = None) -> None:
    from studio.workers.ops.lock import process_created

    pid = os.getpid()
    _write_json(agent_dir() / SERVER_FILE, {
        "pid": pid, "created": process_created(pid), "instance": instance(), "port": get_settings().port,
        "service": service_mode(), "started_at": (started_at or datetime.now(UTC)).isoformat(),
    })


def remove_server_file() -> None:
    """Apaga o `servidor.json`, só se for deste processo."""
    data = read_json(SERVER_FILE)
    if data and data.get("pid") == os.getpid():
        (agent_dir() / SERVER_FILE).unlink(missing_ok=True)


def ensure_token() -> str:
    path = agent_dir() / TOKEN_FILE
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if len(token) < 32:
        token = secrets.token_hex(24)
        path.write_text(token, encoding="utf-8")
    return token


def read_token() -> str | None:
    try:
        token = (agent_dir() / TOKEN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return token or None


def paused() -> bool:
    return (agent_dir() / STOP_FLAG).exists()
