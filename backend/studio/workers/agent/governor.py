"""Governador do agente (ADR 0006, decisões 3, 4 e 8): decide o que pode ser feito sem você.

Para cada ação pedida (pelo cérebro ou por uma regra), em ordem:

1. **Catálogo e argumentos:** ação fora do catálogo ou com argumentos inválidos fica bloqueada.
2. **Regras duras:** texto com promessa de ganho, escassez inventada ou garantia de resultado fica bloqueado. O
   agente também nunca cria conta, digita senha ou cartão, mexe em pagamento ou compra anúncio: essas ações nem
   existem no catálogo.
3. **Modo da categoria** (`settings.mode_for`): desligado bloqueia; aprovar deixa na fila; livre e avisar executam.
   A exceção é a fase 6: agendar no YouTube num canal com a regra de publicação ligada sai sozinho (com aviso) quando
   o vídeo passa na regra (`autonomy.publish_check`); quando não passa, a sua aprovação vem com o motivo.
4. **Orçamento**, só quando ia executar sozinho: projetos novos por dia, gasto do dia em provedores pagos e a fração
   da cota do YouTube. Passou do teto: em vez de executar, pede a sua aprovação (com o motivo).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func

from studio.db import session_scope
from studio.models import AgentAction, CostEntry
from studio.workers.agent import settings

EXECUTE = "executar"
APPROVE = "proposta"
BLOCK = "bloqueada"

# Promessas e pressões que o agente nunca escreve (ADR 0006: regras duras de info produto e de publicação).
FORBIDDEN: list[tuple[re.Pattern[str], str]] = [
    # A negação honesta não conta: "sem resultado garantido", "não há lucro garantido", "não garantimos que você vai
    # ganhar" (um lookbehind de largura fixa para cada forma).
    (re.compile(r"(?<!sem\s)(?<!nenhum\s)(?<!h[aá]\s)\b(lucro|renda|ganhos?|resultados?|retorno)\s+(\w+\s+)?"
                r"garantid[oa]s?\b", re.I),
     "promessa de ganho ou de resultado garantido"),
    (re.compile(r"(?<!n[aã]o\s)\bgarant\w*\s+(que\s+)?(voc[eê]\s+)?(vai\s+)?(ganhar|lucrar|faturar|ficar\s+rico)",
                re.I),
     "promessa de ganho"),
    (re.compile(r"\bganhe\s+(at[eé]\s+)?(R\$|US\$|\$)\s?\d", re.I), "promessa de ganho em dinheiro"),
    (re.compile(r"\b(fique|ficar)\s+rico\b|\bdinheiro\s+f[aá]cil\b|\brenda\s+passiva\s+garantida\b", re.I),
     "promessa de enriquecimento"),
    (re.compile(r"\b([uú]ltimas|poucas)\s+vagas\b|\bvagas\s+(acabando|limitadas)\b", re.I),
     "escassez ou urgência inventada"),
    (re.compile(r"\bguaranteed\s+(income|profit|results?|earnings)\b|\bget\s+rich\b", re.I),
     "promessa de ganho"),
]


@dataclass(frozen=True)
class Decision:
    status: str  # executar|proposta|bloqueada
    mode: str  # o modo da categoria que valeu (ou "" quando bloqueou antes)
    note: str  # o motivo, em português, para o diário


def _texts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, list | tuple):
        return [t for v in value for t in _texts(v)]
    return []


def hard_rule(args: dict[str, Any]) -> str | None:
    """A regra dura que o texto da ação quebra, se quebrar alguma. Só os argumentos contam (são eles que viram texto
    público); o motivo é interno e pode citar a regra ("sem promessa de ganho garantido")."""
    for text in _texts(args):
        for pattern, label in FORBIDDEN:
            if pattern.search(text):
                return label
    return None


def _day_start(now: datetime) -> datetime:
    local = now.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def projects_started_today(now: datetime | None = None) -> int:
    """Projetos que o agente começou hoje sozinho (os que você aprovou não contam)."""
    from studio.workers.agent.catalog import project_actions

    now = now or datetime.now(UTC)
    with session_scope() as s:
        rows = s.query(AgentAction.result).filter(
            AgentAction.kind.in_(project_actions()), AgentAction.status == "executada",
            AgentAction.decided_by == "agente", AgentAction.decided_at >= _day_start(now)).all()
    return sum(len((result or {}).get("project_ids") or []) for (result,) in rows)


def paid_spend_today(now: datetime | None = None) -> float:
    """Gasto de hoje em provedores pagos (os grátis gravam custo zero)."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        return float(s.query(func.coalesce(func.sum(CostEntry.cost_usd), 0.0)).filter(
            CostEntry.created_at >= _day_start(now)).scalar() or 0.0)


def youtube_quota_left_share(now: datetime | None = None) -> float:
    """Fração da cota do YouTube de hoje que ainda sobra (1 = intacta)."""
    from studio.workers.publish import quota

    st = quota.status(now)
    limit = max(1, int(st["limit"]))
    return max(0.0, 1.0 - float(st["used"]) / limit)


def _budget(spec: Any, args: Any, st: dict[str, Any], now: datetime) -> str | None:
    """O teto que esta ação passaria, se passar algum."""
    if spec.creates_project and projects_started_today(now) >= int(st["projects_per_day"]):
        return f"teto de {st['projects_per_day']} projetos novos por dia atingido"
    if spec.estimate is not None:
        cost = float(spec.estimate(args) or 0.0)
        cap = float(st["paid_usd_per_day"])
        if cost > 0 and paid_spend_today(now) + cost > cap:
            return f"custaria cerca de US$ {cost:.2f} em provedores pagos (teto do dia: US$ {cap:.2f})"
    if spec.youtube_quota and youtube_quota_left_share(now) < 1.0 - float(st["youtube_quota_share"]):
        return f"a cota do YouTube de hoje já passou de {round(100 * float(st['youtube_quota_share']))}%"
    return None


def _publish_rule(spec: Any, args: Any, channel_id: str | None, st: dict[str, Any], now: datetime) -> Decision:
    """Agendar no YouTube: espera você, a não ser que a regra de publicação do canal deixe (fase 6)."""
    from studio.workers.agent import autonomy

    try:
        allowed, why = autonomy.publish_check(args.project_id, getattr(args, "idioma", None), channel_id, st=st,
                                              now=now)
    except Exception as exc:  # noqa: BLE001 - na dúvida, espera você
        allowed, why = False, f"não deu para conferir a regra de publicação do canal ({exc})"
    if allowed is None:
        return Decision(APPROVE, "aprovar", "espera a sua aprovação")
    if allowed is False:
        return Decision(APPROVE, "aprovar", f"pede aprovação: {why}")
    over = _budget(spec, args, st, now)
    if over:
        return Decision(APPROVE, "aprovar", f"pede aprovação: {over}")
    return Decision(EXECUTE, "avisar", why)


def decide(spec: Any, args: Any, *, channel_id: str | None = None, st: dict[str, Any] | None = None,
           now: datetime | None = None) -> Decision:
    """O que fazer com a ação (`args` já validados pelo catálogo)."""
    st = st or settings.get()
    now = now or datetime.now(UTC)
    broken = hard_rule(args.model_dump() if hasattr(args, "model_dump") else dict(args))
    if broken:
        return Decision(BLOCK, "", f"regra dura: {broken}")
    if getattr(spec, "creates_project", False) and channel_id:
        from studio.workers.agent.channels import paused

        if paused(channel_id):
            return Decision(BLOCK, "", "canal pausado: o agente não começa projeto novo nele")
    category, level = spec.category_level(args)
    mode = settings.mode_for(category, level, channel_id, st)
    if mode == "desligado":
        return Decision(BLOCK, mode, f"a categoria '{settings.CATEGORIES.get(category, category)}' está "
                                     "desligada nos ajustes do agente")
    if mode == "aprovar":
        if getattr(spec, "name", "") == "agendar_publicacao":
            return _publish_rule(spec, args, channel_id, st, now)
        return Decision(APPROVE, mode, "espera a sua aprovação")
    over = _budget(spec, args, st, now)
    if over:
        return Decision(APPROVE, mode, f"pede aprovação: {over}")
    return Decision(EXECUTE, mode, "liberada pelos ajustes" if mode == "livre" else "liberada, com aviso")
