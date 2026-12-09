"""Energia no Windows (ADR 0006, fase 0): manter o computador acordado na tomada e conferir o plano de energia.

- `keep_awake(True)` pede ao Windows para não suspender por inatividade enquanto o pedido valer
  (`SetThreadExecutionState` com `ES_SYSTEM_REQUIRED`). O pedido é da thread que chamou e acaba com ela; a tela
  continua podendo apagar. Não impede a suspensão pela tampa nem pelo botão de energia.
- `check()` lê o plano de energia atual (`powercfg /qh`, que mostra também as configurações escondidas, como a ação
  da tampa no esquema da Samsung) e diz o que pode derrubar o agente. A saída do `powercfg` vem no idioma do
  Windows, então só os números são lidos: as duas últimas ocorrências de `0x........` são o valor na tomada (CA) e
  na bateria (CC), nessa ordem.

Fora do Windows tudo é "não suportado" e nada é feito.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
import time
from typing import Any

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
CACHE_S = 300

# (subgrupo, configuração) do powercfg
SLEEP = ("SUB_SLEEP", "STANDBYIDLE")  # segundos sem uso até suspender; 0 = nunca
HIBERNATE = ("SUB_SLEEP", "HIBERNATEIDLE")  # segundos sem uso até hibernar; 0 = nunca
LID = ("SUB_BUTTONS", "LIDACTION")  # 0 nada, 1 suspender, 2 hibernar, 3 desligar
LID_ACTIONS = {0: "não faz nada", 1: "suspende", 2: "hiberna", 3: "desliga"}

_HEX = re.compile(r"0x([0-9a-fA-F]{8})")
_cache: tuple[float, dict[str, Any]] | None = None


def supported() -> bool:
    return sys.platform == "win32"


def on_ac_power() -> bool | None:
    """Na tomada? None quando o Windows não sabe dizer (ou fora do Windows)."""
    if not supported():
        return None
    import ctypes

    class SystemPowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = SystemPowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):  # type: ignore[attr-defined]
        return None
    if status.ACLineStatus == 1:
        return True
    if status.ACLineStatus == 0:
        return False
    return None


def keep_awake(on: bool) -> bool:
    """Liga ou desliga o pedido de "sistema necessário" da thread atual. Devolve se o pedido foi feito (só no Windows).

    O retorno do Windows (o estado anterior, ou zero na falha) não diz se deu certo: o estado anterior de uma thread
    que nunca pediu nada também pode ser zero."""
    if not supported():
        return False
    import ctypes

    fn = ctypes.windll.kernel32.SetThreadExecutionState  # type: ignore[attr-defined]
    fn.argtypes = [ctypes.c_uint]
    fn.restype = ctypes.c_uint
    fn(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    return True


def parse_query(text: str) -> tuple[int | None, int | None]:
    """(valor na tomada, valor na bateria) da saída do `powercfg /qh` de uma configuração."""
    values = _HEX.findall(text or "")
    if len(values) < 2:
        return None, None
    return int(values[-2], 16), int(values[-1], 16)


def _query(sub: str, setting: str) -> tuple[int | None, int | None]:
    from studio.core.subproc import run_tree

    try:
        proc = run_tree(["powercfg", "/qh", "SCHEME_CURRENT", sub, setting], timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("powercfg %s %s: %s", sub, setting, exc)
        return None, None
    if proc.returncode != 0:
        return None, None
    return parse_query(proc.stdout)


def _minutes(seconds: int) -> str:
    if seconds % 3600 == 0 and seconds >= 3600:
        hours = seconds // 3600
        return f"{hours} h" if hours < 48 else f"{hours // 24} dias"
    return f"{max(1, round(seconds / 60))} min"


def assess(sleep_ac: int | None, hibernate_ac: int | None, lid_ac: int | None,
           keep_awake_on: bool) -> list[dict[str, Any]]:
    """Itens da lista "para ficar ligado" sobre energia: `ok`, `warn` (pode parar o agente) ou `unknown`."""
    items: list[dict[str, Any]] = []
    if lid_ac is None:
        items.append({"key": "lid", "state": "unknown", "text": "Não deu para ler o que a tampa faz na tomada."})
    elif lid_ac == 0:
        items.append({"key": "lid", "state": "ok", "text": "Fechar a tampa na tomada não faz nada: o agente segue."})
    else:
        action = LID_ACTIONS.get(lid_ac, "para o computador")
        items.append({"key": "lid", "state": "warn",
                      "text": f"Fechar a tampa na tomada {action} o computador, e o agente para junto."})
    for key, value, verb in (("sleep", sleep_ac, "suspende"), ("hibernate", hibernate_ac, "hiberna")):
        if value is None:
            items.append({"key": key, "state": "unknown", "text": f"Não deu para ler quando o Windows {verb}."})
        elif value == 0:
            items.append({"key": key, "state": "ok", "text": f"Na tomada, o Windows nunca {verb} por inatividade."})
        elif keep_awake_on:
            items.append({"key": key, "state": "ok",
                          "text": f"Na tomada, o Windows {verb} depois de {_minutes(value)} sem uso, mas o agente "
                                  "impede enquanto estiver no ar."})
        else:
            items.append({"key": key, "state": "warn",
                          "text": f"Na tomada, o Windows {verb} depois de {_minutes(value)} sem uso, e o agente para "
                                  "junto."})
    return items


def check(keep_awake_on: bool = True, refresh: bool = False) -> dict[str, Any]:
    """O plano de energia atual e o que ele faz com o agente (consulta guardada por 5 min)."""
    global _cache
    if not supported():
        return {"supported": False, "on_ac": None, "sleep_ac_s": None, "hibernate_ac_s": None, "lid_ac": None,
                "items": []}
    if refresh or _cache is None or time.monotonic() - _cache[0] >= CACHE_S:
        found = {"sleep_ac_s": _query(*SLEEP)[0], "hibernate_ac_s": _query(*HIBERNATE)[0], "lid_ac": _query(*LID)[0]}
        _cache = (time.monotonic(), found)
    found = _cache[1]
    return {"supported": True, "on_ac": on_ac_power(), **found,
            "items": assess(found["sleep_ac_s"], found["hibernate_ac_s"], found["lid_ac"], keep_awake_on)}
