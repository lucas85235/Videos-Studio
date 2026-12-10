"""Canais novos (ADR 0006, fase 4): do nicho à proposta, da proposta aprovada ao canal montado no app, e a meta.

1. **Proposta** (`start` → job `channel_proposal` → `generate`): a partir de um nicho (do radar, da conversa ou seu), o
   Claude monta público, promessa, persona, 3 nomes, estilo base, formato, cadência, horários, 30 ideias com nota,
   plano de 90 dias, meta com piso de tração, caminhos de dinheiro, riscos de política e os textos para gerar banner e
   avatar. A evidência do radar (o nicho e os canais para modelar) vai junto. Pronta, ela vira a ação `montar_canal`,
   que sempre espera a sua aprovação.
2. **Montagem** (`assemble`, quando você aprova): cria o `Channel` no app (nicho, persona, público, cadência, estoque,
   estilo, horários), as ideias (as de nota 7 ou mais já aprovadas, até 10), a série inicial (fonte: ideias aprovadas,
   piloto desligado), a meta (`AgentGoal`), a estratégia na memória e as pendências: criar o canal no YouTube e
   vincular, e gerar banner e avatar. **Você cria a conta:** o agente nunca cria contas, nem gasta para gerar imagens.
3. **Critério de parada** (`check_goals`, na rotina da manhã): a meta é medida todo dia pelos números dos vídeos do
   canal. No ponto de checagem (60 dias ou 30 vídeos), abaixo do piso, o agente propõe pausar, pivotar ou continuar
   (`revisar_canal`, sempre com a sua aprovação). Canal pausado não ganha projeto novo do agente.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from studio.db import session_scope
from studio.ids import new_id
from studio.models import (
    AgentAction,
    AgentGoal,
    Channel,
    ChannelProposal,
    Project,
    Publication,
    Series,
    VideoMetric,
)
from studio.workers.agent.memory import norm

log = logging.getLogger(__name__)

TASK = "channel_proposal"
STATUSES: dict[str, str] = {"gerando": "Gerando", "pronta": "Esperando você", "montada": "Montada",
                            "recusada": "Recusada", "falhou": "Falhou"}
GOAL_KINDS: dict[str, str] = {"views": "views", "inscritos": "inscritos", "videos": "vídeos publicados",
                              "receita": "receita (US$)"}
GOAL_STATUSES: dict[str, str] = {"ativa": "Ativa", "batida": "Batida", "pausada": "Pausada", "abandonada": "Abandonada"}
OPEN_MAX = 3  # propostas abertas (gerando ou esperando você) ao mesmo tempo
IDEAS_MAX = 30
APPROVE_SCORE = 7.0
APPROVE_MAX = 10
CHECKPOINT_DAYS = 60
DEADLINE_DAYS = 90
CHECKPOINT_VIDEOS = 30
CONTINUE_DAYS = 30  # "continuar": a próxima checagem fica para daqui a 30 dias
PUBLIC_STATUSES = ("scheduled", "uploaded", "published")
# Nichos que o agente não propõe: risco de política do YouTube e de dano a quem assiste.
BLOCKED: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(apostas?|cassinos?|bets?|tigrinho|jogo do bicho|gambling|casino)\b", re.I), "apostas e cassino"),
    (re.compile(r"(\+18|conte[uú]do adulto|\bnsfw\b|\bporn)", re.I), "conteúdo adulto"),
]


class ChannelError(ValueError):
    pass


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat().replace("+00:00", "Z")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def blocked_niche(text: str) -> str | None:
    for pattern, label in BLOCKED:
        if pattern.search(text or ""):
            return label
    return None


# ------------------------------------------------------------------------------------------------------------------
# O que o Claude devolve
# ------------------------------------------------------------------------------------------------------------------


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class RefOut(_M):
    id: str = Field(max_length=40)
    o_que_modelar: str = Field(default="", max_length=600)


class SlotOut(_M):
    dias: list[int] = Field(min_length=1, max_length=7)
    hora: str = Field(pattern=r"^\d{1,2}:\d{2}$")

    @field_validator("dias")
    @classmethod
    def _days(cls, value: list[int]) -> list[int]:
        days = sorted({d for d in value if 0 <= d <= 6})
        if not days:
            raise ValueError("dias de 0 (segunda) a 6 (domingo)")
        return days

    @field_validator("hora")
    @classmethod
    def _hour(cls, value: str) -> str:
        hour, minute = (int(x) for x in value.split(":"))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("hora inválida")
        return f"{hour:02d}:{minute:02d}"


class IdeaOut(_M):
    titulo: str = Field(min_length=3, max_length=300)
    angulo: str = Field(default="", max_length=1000)
    nota: float = Field(ge=0, le=10)
    formato: str = Field(default="", max_length=10)


class PlanStep(_M):
    periodo: str = Field(max_length=60)
    objetivo: str = Field(max_length=400)
    acoes: list[str] = Field(default_factory=list, max_length=8)


class GoalOut(_M):
    tipo: Literal["views", "inscritos", "videos", "receita"] = "views"
    alvo: float = Field(gt=0)
    piso: float = Field(ge=0)
    descricao: str = Field(default="", max_length=400)


class MoneyOut(_M):
    caminho: str = Field(max_length=120)
    como: str = Field(default="", max_length=600)
    quando: str = Field(default="", max_length=200)


class ProposalOut(_M):
    nicho: str = Field(min_length=2, max_length=200)
    por_que_agora: str = Field(default="", max_length=2000)
    referencias: list[RefOut] = Field(default_factory=list, max_length=8)
    publico: str = Field(default="", max_length=1000)
    promessa: str = Field(default="", max_length=600)
    persona: str = Field(default="", max_length=1500)
    nomes: list[str] = Field(min_length=1, max_length=5)
    estilo_id: str = Field(default="", max_length=100)
    formato: Literal["short", "long"] = "short"
    cadencia: str = Field(default="", max_length=200)
    posts_por_dia: int = Field(default=1, ge=0, le=20)
    estoque_minimo: int = Field(default=3, ge=0, le=50)
    horarios: list[SlotOut] = Field(default_factory=list, max_length=6)
    ideias: list[IdeaOut] = Field(default_factory=list, max_length=40)
    plano_90_dias: list[PlanStep] = Field(default_factory=list, max_length=12)
    meta: GoalOut
    dinheiro: list[MoneyOut] = Field(default_factory=list, max_length=8)
    riscos: list[str] = Field(default_factory=list, max_length=10)
    banner_prompt: str = Field(default="", max_length=1500)
    avatar_prompt: str = Field(default="", max_length=1500)

    @field_validator("nomes")
    @classmethod
    def _names(cls, value: list[str]) -> list[str]:
        names = list(dict.fromkeys(" ".join(n.split())[:60] for n in value if n and n.strip()))
        if not names:
            raise ValueError("pelo menos um nome")
        return names[:3]


def schema() -> dict[str, Any]:
    from studio.workers.pipeline.schemas import NS, S, _obj

    arr = lambda item: {"type": "array", "items": item}  # noqa: E731
    return _obj({
        "nicho": S, "por_que_agora": S,
        "referencias": arr(_obj({"id": S, "o_que_modelar": S})),
        "publico": S, "promessa": S, "persona": S,
        "nomes": arr(S), "estilo_id": S, "formato": S, "cadencia": S,
        "posts_por_dia": {"type": "integer"}, "estoque_minimo": {"type": "integer"},
        "horarios": arr(_obj({"dias": arr({"type": "integer"}), "hora": S})),
        "ideias": arr(_obj({"titulo": S, "angulo": S, "nota": {"type": "number"}, "formato": S})),
        "plano_90_dias": arr(_obj({"periodo": S, "objetivo": S, "acoes": arr(S)})),
        "meta": _obj({"tipo": S, "alvo": {"type": "number"}, "piso": {"type": "number"}, "descricao": S}),
        "dinheiro": arr(_obj({"caminho": S, "como": S, "quando": S})),
        "riscos": arr(S), "banner_prompt": NS, "avatar_prompt": NS,
    })


SYSTEM = """Você monta propostas de canal do YouTube sem rosto para o dono do Offscreen (você fala com ele como
"você"). A proposta precisa ser honesta e executável pelo app: roteiro, narração por voz sintética, imagens e vídeos
de banco ou gerados, Shorts e longos.

Regras:
1. Use só os canais de referência que vieram na evidência do radar (campo "id"); diga o que modelar (estrutura, ritmo,
   formato), nunca copiar vídeos. Sem evidência, a lista fica vazia (a tela já avisa que falta dado do radar) e
   "por_que_agora" diz por que o nicho vale a tentativa, sem inventar números.
2. Nada de promessa de ganho, resultado garantido, escassez ou urgência falsas. Nada de nicho de apostas, conteúdo
   adulto ou que dependa de reutilizar conteúdo alheio (Content ID): o YouTube desmonetiza conteúdo repetitivo.
3. Nomes: 3 opções curtas, fáceis de buscar, sem marca registrada de terceiros.
4. "estilo_id" é um dos estilos da lista "estilos", do formato escolhido.
5. Ideias: 30, com título, ângulo (o porquê de alguém assistir), nota de 0 a 10 (potencial de views) e formato.
6. Meta de 90 dias realista para um canal novo, com "piso": o mínimo de tração aos 60 dias para valer continuar.
7. Dinheiro: Programa de Parcerias (use os requisitos de "fatos_monetizacao" e diga para conferir no YouTube Studio),
   afiliados e produto próprio, com quando cada caminho faz sentido.
8. Horários: dias de 0 (segunda) a 6 (domingo) e hora HH:MM no fuso de São Paulo.
9. Português do Brasil, direto. Siga as preferências do dono que vierem no contexto."""


# ------------------------------------------------------------------------------------------------------------------
# Evidência do radar
# ------------------------------------------------------------------------------------------------------------------


def radar_evidence(niche: str, ids: list[str] | None = None) -> dict[str, Any]:
    """O que o radar sabe do nicho: os nichos parecidos (mediana, hits, RPM) e os canais para modelar."""
    from studio.workers.radar.collect import RadarError
    from studio.workers.radar.panel import panel_data

    try:
        data = panel_data()
    except RadarError:
        return {"aviso": "sem coleta do radar ainda: a proposta sai sem evidência de mercado"}
    except Exception:  # noqa: BLE001 - radar quebrado não impede a proposta
        log.exception("agente: evidência do radar não lida")
        return {"aviso": "o radar não pôde ser lido agora"}
    key = norm(niche)
    words = {w for w in key.split() if len(w) > 3}

    def match(name: str) -> bool:
        n = norm(name)
        return bool(key) and (key in n or n.split(" ")[0] in key or bool(words & set(n.split())))

    niches = [{"nome": n["name"], "videos": n["n"], "mediana_views": n["med"], "p75": n["p75"], "hits_100k": n["h100"],
               "canais_novos_com_hit": n["newCh"], "rpm_usd": n["rpm"], "categoria": n["cat"]}
              for n in data.get("niches", []) if match(n["name"])][:6]
    wanted = set(ids or [])
    refs = []
    for c in data.get("channels", []):
        if wanted and c["id"] not in wanted:
            continue
        if not wanted and (c.get("flag") or c.get("verdict") not in ("Modelar", "Observar")
                           or not any(match(n) for n in c.get("niches", []))):
            continue
        refs.append({"id": c["id"], "nome": c["name"], "url": c.get("url") or "", "inscritos": c.get("subs"),
                     "views_por_mes": c.get("vpm"), "videos": c.get("videos"), "veredito": c.get("verdict"),
                     "formato": c.get("format"), "nichos": c.get("niches", [])[:3]})
    refs.sort(key=lambda r: (r["veredito"] != "Modelar", -(r["views_por_mes"] or 0)))
    return {"coleta": data.get("meta", {}).get("captured"), "nichos": niches, "referencias": refs[:6],
            "evitar": data.get("avoid", [])[:10]}


def suggestions(limit: int = 8) -> list[dict[str, Any]]:
    """Nichos do radar com canal para modelar (para a tela pedir uma proposta)."""
    from studio.workers.radar.panel import panel_data

    try:
        data = panel_data()
    except Exception:  # noqa: BLE001 - sem coleta, sem sugestão
        return []
    count: dict[str, int] = {}
    for c in data.get("channels", []):
        if c.get("verdict") == "Modelar" and not c.get("flag"):
            for n in c.get("niches", []):
                count[n] = count.get(n, 0) + 1
    by_name = {n["name"]: n for n in data.get("niches", [])}
    out = [{"name": name, "channels": k, "median": (by_name.get(name) or {}).get("med"),
            "rpm": (by_name.get(name) or {}).get("rpm")} for name, k in count.items()]
    out.sort(key=lambda x: (-x["channels"], -(x["median"] or 0)))
    return out[:limit]


# ------------------------------------------------------------------------------------------------------------------
# Propostas
# ------------------------------------------------------------------------------------------------------------------


def proposal_dict(row: ChannelProposal) -> dict[str, Any]:
    return {"id": row.id, "niche": row.niche, "note": row.note, "status": row.status,
            "status_label": STATUSES.get(row.status, row.status), "data": row.data or {}, "evidence": row.evidence or {},
            "chosen_name": row.chosen_name, "channel_id": row.channel_id, "job_id": row.job_id,
            "action_id": row.action_id, "error": row.error, "reason": row.reason, "created_at": _iso(row.created_at),
            "decided_at": _iso(row.decided_at)}


def list_proposals(limit: int = 30) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.query(ChannelProposal).order_by(ChannelProposal.created_at.desc()).limit(limit).all()
        return [proposal_dict(r) for r in rows]


def get_proposal(proposal_id: str) -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(ChannelProposal, proposal_id)
        if row is None:
            raise LookupError(proposal_id)
        return proposal_dict(row)


def start(niche: str, *, note: str = "", radar_ids: list[str] | None = None, submit: Any = None,
          now: datetime | None = None) -> dict[str, Any]:
    """Abre a proposta e põe o job na fila. Proposta aberta para o mesmo nicho não duplica."""
    niche = " ".join((niche or "").split())[:200]
    if len(niche) < 2:
        raise ChannelError("diga o nicho do canal")
    if (why := blocked_niche(f"{niche} {note}")):
        raise ChannelError(f"o agente não propõe canais de {why}")
    now = now or datetime.now(UTC)
    key = norm(niche)
    with session_scope() as s:
        open_rows = s.query(ChannelProposal).filter(ChannelProposal.status.in_(("gerando", "pronta"))).all()
        for row in open_rows:
            if norm(row.niche) == key:
                return {**proposal_dict(row), "duplicate": True}
        if len(open_rows) >= OPEN_MAX:
            raise ChannelError(f"já há {OPEN_MAX} propostas de canal abertas: decida uma antes de pedir outra")
    evidence = radar_evidence(niche, radar_ids)
    with session_scope() as s:
        row = ChannelProposal(id=new_id("cpr"), niche=niche, note=(note or "").strip()[:2000], status="gerando",
                              evidence=evidence, created_at=now)
        s.add(row)
        proposal_id = row.id
    if submit is None:
        from studio.workers.jobs import get_runner

        submit = get_runner().submit
    job = submit("channel_proposal", {"proposal_id": proposal_id})
    with session_scope() as s:
        row = s.get(ChannelProposal, proposal_id)
        assert row is not None
        row.job_id = job.get("id")
        return proposal_dict(row)


def _styles() -> list[dict[str, Any]]:
    from studio.core.styles.library import list_styles

    out = []
    for item in list_styles():
        st = item.get("style") or {}
        fmt = ((st.get("format") or {}).get("type")) or ""
        if st.get("id") and fmt in ("short", "long"):
            out.append({"id": st["id"], "nome": st.get("name") or st["id"], "formato": fmt})
    return out


def _context(row: ChannelProposal) -> dict[str, Any]:
    from studio.workers.agent import memory
    from studio.workers.radar.panel import FACTS

    with session_scope() as s:
        channels = [{"nome": c.name, "nicho": c.niche} for c in s.query(Channel).order_by(Channel.name).all()]
    prefs, _ = memory.for_context([])
    return {"nicho": row.niche, "pedido": row.note, "evidencia_radar": row.evidence or {}, "estilos": _styles(),
            "canais_que_ja_existem": channels, "preferencias": [p["texto"] for p in prefs if p["tipo"] != "fato"],
            "fatos_monetizacao": [f"{f['label']}: {f['text']}" for f in FACTS]}


def _fix(out: ProposalOut, evidence: dict[str, Any]) -> dict[str, Any]:
    """Confere o que o Claude devolveu com o que existe (referências do radar, estilos) e completa o que faltar."""
    styles = _styles()
    data = out.model_dump(mode="json")
    known = {r["id"]: r for r in evidence.get("referencias") or []}
    data["referencias"] = [{**known[r["id"]], "o_que_modelar": r["o_que_modelar"]}
                           for r in data["referencias"] if r["id"] in known]
    ids = {st["id"]: st for st in styles}
    if data["estilo_id"] not in ids or ids[data["estilo_id"]]["formato"] != data["formato"]:
        same = [st for st in styles if st["formato"] == data["formato"]]
        data["estilo_id"] = same[0]["id"] if same else ""
    for idea in data["ideias"]:
        if idea["formato"] not in ("short", "long"):
            idea["formato"] = data["formato"]
    data["ideias"] = sorted(data["ideias"], key=lambda i: -i["nota"])[:IDEAS_MAX]
    return data


def generate(proposal_id: str, *, job_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Pede a proposta ao Claude, confere e põe `montar_canal` na fila de aprovação."""
    from studio.providers import registry
    from studio.workers.agent import chat, governor, journal

    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(ChannelProposal, proposal_id)
        if row is None:
            raise LookupError(proposal_id)
        if row.status != "gerando":
            return proposal_dict(row)
        data = _context(row)
        evidence = dict(row.evidence or {})
    prompt = (f"Monte a proposta de canal para o nicho \"{data['nicho']}\".\n\nContexto (JSON):\n"
              f"{json.dumps(data, ensure_ascii=False)}\n\nResponda com o JSON do esquema.")
    try:
        result, _provider, _ = registry.run_chain(
            "llm", registry.resolve_chain("llm", None),
            lambda p: p.complete_json(task=TASK, system=SYSTEM, prompt=prompt, schema=schema(), context=data),
            usage_of=lambda r: (r.usage.units, r.usage.unit_name, r.usage.cost_usd), job_id=job_id)
        out = ProposalOut.model_validate(result.data if isinstance(result.data, dict) else {})
        fixed = _fix(out, evidence)
        public = {"nomes": fixed["nomes"], "promessa": fixed["promessa"],
                  "ideias": [{"titulo": i["titulo"], "angulo": i["angulo"]} for i in fixed["ideias"]]}
        if (broken := governor.hard_rule(public)) or (broken := blocked_niche(fixed["nicho"])):
            raise ChannelError(f"a proposta quebrou uma regra dura ({broken})")
    except Exception as exc:  # noqa: BLE001 - a falha fica na proposta e na conversa
        detail = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
        with session_scope() as s:
            row = s.get(ChannelProposal, proposal_id)
            assert row is not None
            row.status = "falhou"
            row.error = f"{type(exc).__name__}: {detail}"[:2000]
            out_row = proposal_dict(row)
        chat.post_agent(f"Não consegui montar a proposta de canal para \"{out_row['niche']}\": {detail}",
                        refs={"proposal_id": proposal_id})
        return out_row
    with session_scope() as s:
        row = s.get(ChannelProposal, proposal_id)
        assert row is not None
        row.data = fixed
        row.status = "pronta"
        niche = row.niche
    action = journal.record("montar_canal", {"proposal_id": proposal_id, "nome": fixed["nomes"][0]},
                            reason=f"proposta de canal pronta: {fixed['nicho']}", origin="cerebro", now=now)
    with session_scope() as s:
        row = s.get(ChannelProposal, proposal_id)
        assert row is not None
        row.action_id = action["id"]
        result_row = proposal_dict(row)
    names = ", ".join(fixed["nomes"])
    chat.post_agent(f"Proposta de canal pronta: {niche} (nomes: {names}; {len(fixed['ideias'])} ideias; meta: "
                    f"{fixed['meta']['descricao'] or fixed['meta']['tipo']}). Veja em Agente → Canais novos e aprove "
                    "para eu montar o canal no app. A conta no YouTube quem cria é você.",
                    refs={"proposal_id": proposal_id, "actions": [action["id"]]})
    return result_row


def mark_rejected(proposal_id: str, reason: str = "", now: datetime | None = None) -> None:
    with session_scope() as s:
        row = s.get(ChannelProposal, proposal_id)
        if row is not None and row.status in ("gerando", "pronta"):
            row.status = "recusada"
            row.reason = (reason or "").strip()[:2000]
            row.decided_at = now or datetime.now(UTC)


# ------------------------------------------------------------------------------------------------------------------
# Montagem
# ------------------------------------------------------------------------------------------------------------------


def assemble(proposal_id: str, name: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Monta o canal aprovado no app. Não cria nada fora do app: a conta do YouTube é sua."""
    from studio.api.routes_misc import ChannelBody, create_channel
    from studio.workers.agent import memory
    from studio.workers.business import ideas
    from studio.workers.ops.pending import create_pending
    from studio.workers.series.core import create_series

    now = now or datetime.now(UTC)
    name = " ".join((name or "").split())[:200]
    if len(name) < 2:
        raise ChannelError("escolha o nome do canal")
    with session_scope() as s:
        row = s.get(ChannelProposal, proposal_id)
        if row is None:
            raise ChannelError(f"proposta não encontrada: {proposal_id}")
        if row.status != "pronta":
            raise ChannelError(f"a proposta está '{STATUSES.get(row.status, row.status)}'")
        if s.query(Channel).filter(Channel.name == name).first() is not None:
            raise ChannelError(f"já existe um canal chamado {name}")
        data = dict(row.data or {})
    slots = [{"weekdays": h["dias"], "time": h["hora"], "reason": "proposta do agente"}
             for h in data.get("horarios") or []]
    body = ChannelBody(name=name, niche=data.get("nicho", "")[:200], persona=data.get("persona", ""),
                       audience=data.get("publico", ""), cadence=data.get("cadencia", ""),
                       posts_per_day=int(data.get("posts_por_dia") or 0), min_stock=int(data.get("estoque_minimo") or 0),
                       stock_format=data.get("formato") or "short", default_style_id=data.get("estilo_id") or None,
                       posting={"timezone": "America/Sao_Paulo", "slots": slots} if slots else None)
    channel = create_channel(body)
    cid = channel["id"]
    idea_ids: list[str] = []
    for item in data.get("ideias") or []:
        try:
            created = ideas.create({"channel_id": cid, "title": item["titulo"], "angle": item.get("angulo", ""),
                                    "format": item.get("formato", ""), "score": item.get("nota"),
                                    "evidence": f"proposta de canal {proposal_id}", "origin": "agente"})
            idea_ids.append(created["id"])
        except (ideas.DuplicateIdea, ideas.IdeaError):
            continue
    with session_scope() as s:
        from studio.models import Idea

        best = (s.query(Idea).filter(Idea.id.in_(idea_ids), Idea.score >= APPROVE_SCORE)
                .order_by(Idea.score.desc()).limit(APPROVE_MAX).all())
        best_ids = [i.id for i in best]
    if best_ids:
        ideas.decide(best_ids, "aprovada", "aprovada junto com a proposta do canal")
    series = create_series({"channel_id": cid, "name": f"{name}: série inicial", "theme": data.get("promessa", ""),
                            "format": data.get("formato") or "", "style_id": data.get("estilo_id") or None,
                            "source": "ideas", "stock_target": min(int(data.get("estoque_minimo") or 3), 30),
                            "autopilot": False, "active": True,
                            "notes": "Criada pelo agente com a proposta do canal; ligue o piloto quando quiser."})
    goal = create_goal(cid, data.get("meta") or {}, plan=data.get("plano_90_dias") or [], proposal_id=proposal_id,
                       now=now)
    plan_text = "; ".join(f"{p['periodo']}: {p['objetivo']}" for p in (data.get("plano_90_dias") or [])[:4])
    if plan_text:
        memory.remember("estrategia", f"Plano de 90 dias de {name}: {plan_text}", scope=memory.scope_for(cid),
                        origin="agente", evidence=f"proposta {proposal_id} aprovada por você", now=now)
    create_pending(f"Criar o canal \"{name}\" no YouTube (com a sua conta) e vincular em Canais no app",
                   "YouTube Studio e Canais", cid, kind="agente")
    art = " ".join(x for x in (f"Banner: {data.get('banner_prompt')}" if data.get("banner_prompt") else "",
                                f"Avatar: {data.get('avatar_prompt')}" if data.get("avatar_prompt") else "") if x)
    if art:
        create_pending(f"Banner e avatar de \"{name}\". {art}"[:500], "Imagens", cid, kind="agente")
    with session_scope() as s:
        row = s.get(ChannelProposal, proposal_id)
        assert row is not None
        row.status = "montada"
        row.chosen_name = name
        row.channel_id = cid
        row.decided_at = now
    return {"texto": f"canal montado no app: {name} ({len(idea_ids)} ideias, {len(best_ids)} aprovadas, série "
                     "inicial e meta); falta você criar o canal no YouTube e vincular",
            "channel_id": cid, "series_id": series["id"], "goal_id": goal["id"], "idea_ids": idea_ids}


# ------------------------------------------------------------------------------------------------------------------
# Metas e critério de parada
# ------------------------------------------------------------------------------------------------------------------


def goal_dict(row: AgentGoal) -> dict[str, Any]:
    progress = round(row.current / row.target, 2) if row.target else None
    return {"id": row.id, "channel_id": row.channel_id, "kind": row.kind, "kind_label": GOAL_KINDS.get(row.kind, row.kind),
            "target": row.target, "floor": row.floor, "description": row.description, "baseline": row.baseline,
            "current": row.current, "progress": progress, "videos": row.videos, "deadline": _iso(row.deadline),
            "checkpoint_at": _iso(row.checkpoint_at), "checkpoint_videos": row.checkpoint_videos,
            "status": row.status, "status_label": GOAL_STATUSES.get(row.status, row.status), "plan": row.plan or [],
            "proposal_id": row.proposal_id, "note": row.note, "created_at": _iso(row.created_at),
            "checked_at": _iso(row.checked_at)}


def measure(s: Any, channel_id: str, kind: str, since: datetime | None = None) -> tuple[float, int]:
    """(valor da meta, vídeos publicados) pelos números dos vídeos do canal (a última leitura de cada vídeo)."""
    pubs = (s.query(Publication.id).join(Project, Project.id == Publication.project_id)
            .filter(Project.channel_id == channel_id, Publication.status.in_(PUBLIC_STATUSES)))
    if since is not None:
        pubs = pubs.filter(Publication.created_at >= since)
    videos = pubs.count()
    if kind == "videos":
        return float(videos), videos
    field = {"views": "views", "inscritos": "subscribers_gained", "receita": "revenue_usd"}.get(kind, "views")
    latest: dict[str, tuple[str, float]] = {}
    for yid, day, value in (s.query(VideoMetric.youtube_id, VideoMetric.day, getattr(VideoMetric, field))
                            .filter(VideoMetric.channel_id == channel_id).all()):
        if value is None:
            continue
        if yid not in latest or day > latest[yid][0]:
            latest[yid] = (day, float(value))
    return float(sum(v for _, v in latest.values())), videos


def create_goal(channel_id: str, meta: dict[str, Any], *, plan: list[dict[str, Any]] | None = None,
                proposal_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    try:
        g = GoalOut.model_validate(meta)
    except ValidationError as exc:
        raise ChannelError(f"meta inválida: {exc.errors()[0]['msg']}") from exc
    with session_scope() as s:
        for old in s.query(AgentGoal).filter(AgentGoal.channel_id == channel_id, AgentGoal.status == "ativa").all():
            old.status = "abandonada"
            old.note = "trocada por uma meta nova"
        baseline, _ = measure(s, channel_id, g.tipo)
        row = AgentGoal(id=new_id("gol"), channel_id=channel_id, kind=g.tipo, target=g.alvo, floor=g.piso,
                        description=g.descricao, baseline=baseline, current=0.0, deadline=now + timedelta(days=DEADLINE_DAYS),
                        checkpoint_at=now + timedelta(days=CHECKPOINT_DAYS), checkpoint_videos=CHECKPOINT_VIDEOS,
                        plan=list(plan or []), proposal_id=proposal_id, created_at=now)
        s.add(row)
        s.flush()
        return goal_dict(row)


def list_goals(channel_id: str | None = None, *, status: str | None = None) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = s.query(AgentGoal)
        if channel_id:
            q = q.filter(AgentGoal.channel_id == channel_id)
        if status:
            q = q.filter(AgentGoal.status == status)
        return [goal_dict(r) for r in q.order_by(AgentGoal.created_at.desc()).limit(100).all()]


def active_goal(channel_id: str) -> dict[str, Any] | None:
    goals = list_goals(channel_id, status="ativa")
    return goals[0] if goals else None


def paused(channel_id: str | None) -> bool:
    if not channel_id:
        return False
    with session_scope() as s:
        row = s.get(Channel, channel_id)
        return bool(row is not None and ((row.settings or {}).get("agent") or {}).get("paused"))


def _recent_review(s: Any, channel_id: str, now: datetime) -> bool:
    """Já houve proposta de revisão deste canal (aberta, ou decidida nos últimos 30 dias)."""
    for a in s.query(AgentAction).filter(AgentAction.kind == "revisar_canal", AgentAction.channel_id == channel_id).all():
        if a.status == "proposta":
            return True
        when = _aware(a.decided_at) or _aware(a.created_at)
        if when and now - when < timedelta(days=CONTINUE_DAYS):
            return True
    return False


def check_goals(now: datetime | None = None) -> list[str]:
    """Mede as metas ativas, marca as batidas e propõe revisar o canal que ficou abaixo do piso no ponto de checagem."""
    from studio.workers.agent import journal

    now = now or datetime.now(UTC)
    notes: list[str] = []
    reviews: list[tuple[str, str, str]] = []
    with session_scope() as s:
        for g in s.query(AgentGoal).filter(AgentGoal.status == "ativa").all():
            value, videos = measure(s, g.channel_id, g.kind, _aware(g.created_at))
            g.current = max(0.0, value - (g.baseline if g.kind != "videos" else 0.0))
            g.videos = videos
            g.checked_at = now
            channel = s.get(Channel, g.channel_id)
            name = channel.name if channel is not None else g.channel_id
            if g.target and g.current >= g.target:
                g.status = "batida"
                notes.append(f"meta batida em {name}: {g.current:g} de {g.target:g} {GOAL_KINDS.get(g.kind, g.kind)}")
                continue
            due = (_aware(g.checkpoint_at) and now >= _aware(g.checkpoint_at)) or videos >= g.checkpoint_videos
            if due and g.current < g.floor and not _recent_review(s, g.channel_id, now):
                days = (now - (_aware(g.created_at) or now)).days
                reviews.append((g.channel_id, name, f"{days} dias e {videos} vídeo(s) publicados: "
                                                    f"{g.current:g} {GOAL_KINDS.get(g.kind, g.kind)}, abaixo do piso "
                                                    f"de {g.floor:g} (meta {g.target:g})"))
    for channel_id, name, why in reviews:
        action = journal.record("revisar_canal", {"channel_id": channel_id, "decisao": "pausar", "motivo": why},
                                reason=f"{name} não pegou tração: {why}", origin="regra", now=now)
        notes.append(f"{name}: proposta de pausar ({action['status']})")
    return notes


def review(channel_id: str, decision: str, reason: str, new_niche: str = "", now: datetime | None = None) -> dict[str, Any]:
    """Pausar, pivotar ou continuar um canal (depois da sua aprovação)."""
    from studio.workers.agent import memory
    from studio.workers.series.core import update_series

    now = now or datetime.now(UTC)
    with session_scope() as s:
        channel = s.get(Channel, channel_id)
        if channel is None:
            raise ChannelError(f"canal não encontrado: {channel_id}")
        name = channel.name
        goal = (s.query(AgentGoal).filter(AgentGoal.channel_id == channel_id, AgentGoal.status == "ativa")
                .order_by(AgentGoal.created_at.desc()).first())
        series_ids = [r.id for r in s.query(Series).filter(Series.channel_id == channel_id).all()]
        if decision == "pausar":
            channel.settings = {**(channel.settings or {}), "agent": {**((channel.settings or {}).get("agent") or {}),
                                                                       "paused": True, "paused_at": _iso(now)}}
            if goal is not None:
                goal.status = "pausada"
                goal.note = reason
        elif decision == "pivotar":
            niche = " ".join((new_niche or "").split())[:200]
            if len(niche) < 2:
                raise ChannelError("pivotar precisa do nicho novo")
            if (why := blocked_niche(niche)):
                raise ChannelError(f"o agente não pivota para {why}")
            old_niche = channel.niche
            channel.niche = niche
            channel.settings = {**(channel.settings or {}), "agent": {**((channel.settings or {}).get("agent") or {}),
                                                                       "paused": False}}
            if goal is not None:
                goal.status = "abandonada"
                goal.note = f"pivô de {old_niche or 'nicho antigo'} para {niche}: {reason}"
        elif decision == "continuar":
            if goal is not None:
                goal.checkpoint_at = now + timedelta(days=CONTINUE_DAYS)
                goal.checkpoint_videos = goal.videos + CHECKPOINT_VIDEOS // 2
                goal.note = f"continuar até {(now + timedelta(days=CONTINUE_DAYS)):%d/%m/%Y}: {reason}"
        else:
            raise ChannelError("decisão: pausar, pivotar ou continuar")
        goal_data = goal_dict(goal) if goal is not None else None
    if decision == "pausar":
        for sid in series_ids:
            update_series(sid, {"autopilot": False, "active": False})
    if decision == "pivotar" and goal_data is not None:
        create_goal(channel_id, {"tipo": goal_data["kind"], "alvo": goal_data["target"], "piso": goal_data["floor"],
                                 "descricao": goal_data["description"]}, plan=goal_data["plan"], now=now)
    memory.remember("fato", f"{name}: {decision} em {now.astimezone():%d/%m/%Y}. Motivo: {reason}"[:1000],
                    scope=memory.scope_for(channel_id), origin="agente", now=now)
    verb = {"pausar": "pausado", "pivotar": f"pivotou para {new_niche}", "continuar": "segue com a meta"}[decision]
    return {"texto": f"{name}: {verb}", "channel_id": channel_id}
