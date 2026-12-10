"""Ajustes do agente (ADR 0006, decisões 4 e 8): autonomia por categoria e por canal, e orçamento.

Ficam em `AppSetting["agent_settings"]`. Cada ação do catálogo tem um nível (0 livre, 1 faz e avisa, 2 pede
aprovação) e uma categoria. O modo de uma categoria diz o que o governador faz com as ações dela:

- `livre`: faz sem perguntar (aparece no diário);
- `avisar`: faz e avisa na conversa;
- `aprovar`: deixa na fila de aprovação, esperando você;
- `desligado`: não faz (a ação fica bloqueada, com o motivo).

Sem ajuste seu, o modo sai do nível da ação (0 → livre, 1 → avisar, 2 → aprovar). O ajuste de um canal vale por
cima do geral. O orçamento segura o uso do plano do Claude (ciclos do cérebro por dia), a produção (projetos novos
por dia), o dinheiro (teto diário em US$ para provedores pagos, padrão 0) e a cota do YouTube (fração do dia).

Fase 6: a regra de publicação de cada canal (`publish_rules`, desligada por padrão) deixa o agente agendar sozinho o
vídeo que passa nela; quem confere é `autonomy.publish_check`. O piso da categoria "publicacao" continua "aprovar".
"""

from __future__ import annotations

import threading
from typing import Any

from studio.db import session_scope
from studio.models import AppSetting

KEY = "agent_settings"

MODES: dict[str, str] = {
    "livre": "Faz sem perguntar",
    "avisar": "Faz e avisa",
    "aprovar": "Pede aprovação",
    "desligado": "Não faz",
}
LEVEL_MODE = {0: "livre", 1: "avisar", 2: "aprovar"}

CATEGORIES: dict[str, str] = {
    "leitura": "Ler dados do app",
    "pesquisa": "Pesquisa (radar, pesquisa de vídeos, métricas)",
    "ideias": "Ideias (criar, dar nota, aprovar)",
    "producao": "Produção (projetos, séries, prévias, Shorts)",
    "aprendizado": "Aprendizado (lições, experimentos, preferências)",
    "comunicacao": "Conversa e pendências",
    "publicacao": "Publicação (agendar vídeos)",
    "comentarios": "Respostas a comentários",
    "estrategia": "Estratégia (nicho, cadência, metas)",
    "canais": "Canais novos",
    "produtos": "Info produtos e funil",
    "dinheiro": "Afiliados e receita",
    "autonomia": "Pedir mais autonomia (com os seus dados)",
}

# Do mais solto ao mais preso. O piso de uma categoria é o modo mais solto que ela aceita: o que é público, mexe com
# dinheiro ou muda a estratégia sempre pede a sua aprovação (Decisão sua 2: nada sai sem aprovação no começo), e o
# pedido de mais autonomia também. A fase 6 abre a publicação automática pela regra de cada canal, não por este ajuste.
ORDER = ("livre", "avisar", "aprovar", "desligado")
FLOOR: dict[str, str] = {
    "publicacao": "aprovar",
    "comentarios": "aprovar",
    "estrategia": "aprovar",
    "canais": "aprovar",
    "produtos": "aprovar",
    "dinheiro": "aprovar",
    "autonomia": "aprovar",
}

# Regra de publicação automática por canal (fase 6).
PUBLISH_FORMATS: dict[str, str] = {"short": "Shorts", "long": "Longos"}
PER_DAY_MAX = 10
RULE_DEFAULT: dict[str, Any] = {"ligada": False, "formatos": ["short"], "por_dia": 1, "aceitar_avisos": False,
                                "desde": "", "origem": "", "pausada": ""}

LIMITS: dict[str, tuple[float, float]] = {
    "cycles_per_day": (0, 200),
    "projects_per_day": (0, 50),
    "paid_usd_per_day": (0, 1000),
    "youtube_quota_share": (0, 1),
    "explore_share": (0, 1),
}

DEFAULTS: dict[str, Any] = {
    "active": True,  # desligado: o cérebro não roda sozinho e as regras não criam ações (a conversa continua)
    "autonomy": {},  # {categoria: modo}
    "channel_autonomy": {},  # {channel_id: {categoria: modo}}
    "cycles_per_day": 24,  # ciclos do cérebro (cada um chama o Claude de 1 a 4 vezes)
    "projects_per_day": 3,  # projetos novos que o agente pode começar por dia
    "paid_usd_per_day": 0.0,  # 0 = só provedores grátis, como o resto do app (README §15)
    "youtube_quota_share": 0.8,  # o agente não passa desta fração da cota diária do YouTube sem pedir
    "explore_share": 0.2,  # fase 2: fração da produção da semana que testa coisas novas
    "publish_rules": {},  # fase 6: {channel_id: regra de publicação automática} (ver RULE_DEFAULT)
}

_lock = threading.Lock()


class SettingsError(ValueError):
    pass


def get() -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(AppSetting, KEY)
        value = row.value if row is not None and isinstance(row.value, dict) else {}
    return {**DEFAULTS, **{k: v for k, v in value.items() if k in DEFAULTS}}


def _check_modes(modes: Any, where: str) -> dict[str, str]:
    if not isinstance(modes, dict):
        raise SettingsError(f"{where}: esperado um mapa categoria → modo")
    out: dict[str, str] = {}
    for category, mode in modes.items():
        if category not in CATEGORIES:
            raise SettingsError(f"{where}: categoria desconhecida '{category}'")
        if mode in (None, ""):
            continue  # vazio = volta ao padrão
        if mode not in MODES:
            raise SettingsError(f"{where}: modo desconhecido '{mode}' (use {', '.join(MODES)})")
        floor = FLOOR.get(category)
        if floor and ORDER.index(mode) < ORDER.index(floor):
            raise SettingsError(f"{where}: '{CATEGORIES[category]}' sempre pede a sua aprovação "
                                f"(o modo mais solto aceito é '{MODES[floor]}')")
        out[category] = mode
    return out


def clean_rule(raw: Any, where: str = "regra de publicação") -> dict[str, Any]:
    """A regra de publicação de um canal, conferida (formatos, limite por dia) e com as chaves de sempre."""
    if not isinstance(raw, dict):
        raise SettingsError(f"{where}: esperado um objeto")
    formats = raw.get("formatos", RULE_DEFAULT["formatos"])
    if not isinstance(formats, list) or not formats or any(f not in PUBLISH_FORMATS for f in formats):
        raise SettingsError(f"{where}: escolha os formatos entre {', '.join(PUBLISH_FORMATS)}")
    try:
        per_day = int(raw.get("por_dia", RULE_DEFAULT["por_dia"]))
    except (TypeError, ValueError) as exc:
        raise SettingsError(f"{where}: o limite por dia precisa ser um número") from exc
    if not 1 <= per_day <= PER_DAY_MAX:
        raise SettingsError(f"{where}: o limite por dia vai de 1 a {PER_DAY_MAX}")
    return {"ligada": bool(raw.get("ligada")), "formatos": [f for f in PUBLISH_FORMATS if f in formats],
            "por_dia": per_day, "aceitar_avisos": bool(raw.get("aceitar_avisos")),
            "desde": str(raw.get("desde") or "")[:40], "origem": str(raw.get("origem") or "")[:300],
            "pausada": str(raw.get("pausada") or "")[:500]}


def update(changes: dict[str, Any]) -> dict[str, Any]:
    """Grava as mudanças (só as chaves conhecidas, conferidas). Devolve os ajustes completos."""
    clean: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise SettingsError(f"ajuste desconhecido '{key}'")
        if key == "active":
            clean[key] = bool(value)
        elif key == "publish_rules":
            if not isinstance(value, dict):
                raise SettingsError("regras de publicação: esperado um mapa canal → regra")
            clean[key] = {str(cid): clean_rule(raw, f"regra de publicação do canal {cid}") for cid, raw in value.items()}
        elif key == "autonomy":
            clean[key] = _check_modes(value, "autonomia")
        elif key == "channel_autonomy":
            if not isinstance(value, dict):
                raise SettingsError("autonomia por canal: esperado um mapa canal → (categoria → modo)")
            clean[key] = {cid: modes for cid, raw in value.items()
                          if (modes := _check_modes(raw, f"autonomia do canal {cid}"))}
        else:
            lo, hi = LIMITS[key]
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise SettingsError(f"{key}: esperado um número") from exc
            if not lo <= number <= hi:
                raise SettingsError(f"{key}: fora do limite ({lo} a {hi})")
            clean[key] = int(number) if key in ("cycles_per_day", "projects_per_day") else number
    with _lock, session_scope() as s:
        row = s.get(AppSetting, KEY)
        current = {**DEFAULTS, **(row.value if row is not None and isinstance(row.value, dict) else {})}
        merged = {k: v for k, v in {**current, **clean}.items() if k in DEFAULTS}
        if row is None:
            s.add(AppSetting(key=KEY, value=merged))
        else:
            row.value = merged
    return get()


def _floored(category: str, mode: str) -> str:
    floor = FLOOR.get(category)
    if floor and ORDER.index(mode) < ORDER.index(floor):
        return floor
    return mode


def mode_for(category: str, level: int, channel_id: str | None = None, st: dict[str, Any] | None = None) -> str:
    """O modo que vale para uma ação desta categoria e deste nível (o ajuste do canal, o geral ou o do nível),
    nunca mais solto que o piso da categoria."""
    st = st or get()
    if channel_id:
        mode = (st["channel_autonomy"].get(channel_id) or {}).get(category)
        if mode in MODES:
            return _floored(category, mode)
    mode = st["autonomy"].get(category)
    if mode in MODES:
        return _floored(category, mode)
    return _floored(category, LEVEL_MODE.get(level, "aprovar"))


def describe(st: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ajustes para a tela: valores, categorias com o modo geral efetivo e os pisos."""
    st = st or get()
    return {
        "settings": st,
        "modes": MODES,
        "floor": FLOOR,
        "limits": {k: list(v) for k, v in LIMITS.items()},
        "categories": [{"id": c, "label": label, "mode": st["autonomy"].get(c) or "", "floor": FLOOR.get(c, "")}
                       for c, label in CATEGORIES.items()],
    }


def set_category_mode(category: str, mode: str | None, channel_id: str | None = None) -> dict[str, Any]:
    """Muda o modo de uma categoria (no geral ou num canal). `None` volta ao padrão."""
    st = get()
    if channel_id:
        per = {cid: dict(modes) for cid, modes in st["channel_autonomy"].items()}
        modes = per.setdefault(channel_id, {})
        if mode:
            modes[category] = mode
        else:
            modes.pop(category, None)
        return update({"channel_autonomy": per})
    modes = dict(st["autonomy"])
    if mode:
        modes[category] = mode
    else:
        modes.pop(category, None)
    return update({"autonomy": modes})
