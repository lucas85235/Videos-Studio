"""Info produtos (ADR 0006, fase 5): da demanda à venda. Preço, página, lançamento e descarte esperam você.

1. **Sinais de demanda** (`signals`, sem LLM): perguntas que se repetem nos comentários do canal, os vídeos que mais
   seguram a audiência e as ideias com nota alta.
2. **Hipótese** (`start` → job `product_proposal` → `generate`): público, dor, promessa honesta, formato, preço,
   conteúdo e o plano de validação. Pronta, vira `validar_produto`, que espera você (preço é dinheiro).
3. **Validação barata** (`validate`): antes de produzir, um vídeo com chamada para a lista de espera (o formulário é
   seu, com consentimento). Você anota os inscritos; a validação fecha quando bate a meta ou no prazo, e o agente
   propõe produzir ou descartar.
4. **Produção** (`produce` → job `product_assets` → `generate_assets`): a página de vendas (HTML estático montado pelo
   app, sempre com a garantia de 7 dias), os e-mails (rascunhos para você mandar), a divulgação e o roteiro do
   conteúdo. Você aprova cada peça.
5. **Cadastro:** você cria a conta e o produto na plataforma que escolher e cola o link do checkout. O agente nunca
   cria conta nem mexe em pagamento.
6. **Lançamento** (`launch`): links por vídeo (`?src=<id do vídeo>`) para saber de onde veio cada venda.
7. **Vendas** (`import_sales`): o CSV que a plataforma exporta, sem dado de quem comprou (LGPD). Vendas, receita,
   reembolso e conversão por vídeo voltam para o cérebro e para a retro.
"""

from __future__ import annotations

import csv
import html
import io
import json
import logging
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from studio.db import session_scope
from studio.ids import new_id
from studio.models import (
    AgentAction,
    Channel,
    Idea,
    Product,
    ProductAsset,
    ProductLaunch,
    ProductSale,
    Project,
    Publication,
    VideoMetric,
    YouTubeComment,
)
from studio.workers.agent.memory import norm

log = logging.getLogger(__name__)

TASK_PROPOSAL = "product_proposal"
TASK_ASSETS = "product_assets"
STATUSES: dict[str, str] = {
    "gerando": "Gerando", "hipotese": "Hipótese pronta", "validando": "Validando", "produzindo": "Produzindo",
    "pronto": "Pronto para cadastrar", "a_venda": "À venda", "pausado": "Pausado", "descartado": "Descartado",
    "falhou": "Falhou",
}
OPEN_STATUSES = ("gerando", "hipotese", "validando", "produzindo", "pronto")
FORMATS: dict[str, str] = {"guia": "Guia em PDF", "minicurso": "Minicurso em vídeo", "planilhas": "Planilhas e modelos",
                           "presets": "Pacote de presets", "mentoria": "Mentoria"}
ASSET_KINDS: dict[str, str] = {"pagina": "Página de vendas", "email": "E-mail", "divulgacao": "Divulgação",
                               "conteudo": "Roteiro do conteúdo"}
SALE_STATUSES: dict[str, str] = {"aprovada": "Aprovada", "reembolsada": "Reembolsada", "chargeback": "Chargeback",
                                 "pendente": "Pendente", "cancelada": "Cancelada"}
GUARANTEE_DAYS = 7  # direito de arrependimento (CDC, art. 49)
OPEN_PER_CHANNEL = 2
PRICE_MIN, PRICE_MAX = 9.0, 5000.0
ASK_GRACE_DAYS = 3  # sem os números da validação no prazo: o agente pede e espera mais 3 dias
CSV_MAX = 2_000_000
CSV_ROWS_MAX = 20_000
BRT = timezone(timedelta(hours=-3))  # datas sem fuso no CSV são do horário de Brasília
PAGE_TEXT_FIELDS = ("titulo", "subtitulo", "como_funciona", "sobre", "chamada")
LINK = "{{link}}"  # onde entra o link do checkout nos e-mails e na divulgação
# Regras só dos textos de venda (além das regras duras do governador): urgência, escassez e números sem prova.
SALES_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(restam|sobram)\s+(apenas\s+|s[oó]\s+)?\d+", re.I), "escassez inventada"),
    (re.compile(r"\boferta\s+(acaba|termina|expira|v[aá]lida\s+at[eé])\b", re.I), "prazo inventado"),
    (re.compile(r"\b(s[oó]\s+hoje|[uú]ltimo\s+dia|[uú]ltimas\s+horas|[uú]ltima\s+chance)\b", re.I), "urgência inventada"),
    (re.compile(r"\bpre[cç]o\s+(sobe|vai\s+subir|aumenta)\b", re.I), "urgência inventada"),
    (re.compile(r"\b(mais\s+de|\+)\s*\d[\d.,]*\s*(mil\s+)?(alunos|clientes|compradores|vendas)\b", re.I),
     "número de alunos ou vendas sem prova"),
]


class ProductError(ValueError):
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


def money(value: float | None) -> str:
    """R$ 1.234,56."""
    if value is None:
        return "—"
    text = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {text}"


def _texts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, list | tuple):
        return [t for v in value for t in _texts(v)]
    return []


def sales_rule(public: Any) -> str | None:
    """A regra que o texto público de venda quebra (regras duras do governador e as de venda)."""
    from studio.workers.agent import governor

    if (broken := governor.hard_rule(public if isinstance(public, dict) else {"texto": public})):
        return broken
    for text in _texts(public):
        for pattern, label in SALES_RULES:
            if pattern.search(text):
                return label
    return None


def _https(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc or len(url) > 500:
        raise ProductError("o link precisa começar com https://")
    return url


# ------------------------------------------------------------------------------------------------------------------
# Sinais de demanda
# ------------------------------------------------------------------------------------------------------------------

_STOP = set("""para como voce isso esse essa esses essas qual quais quando onde porque porqu quem mais muito tambem sobre
pode podem fazer tem ter tenho vai vou seu sua seus suas meu minha meus minhas dele dela deles delas este esta estes
estas aqui alguem algum alguma alguns algumas coisa coisas video videos canal obrigado obrigada sabe saber seria fica
ficar nao sim entao mesmo ainda agora depois antes tipo gente cara mano voces fala falar falou fiz feito pra pro pela
pelo pelos pelas numa num uma umas uns com sem das dos nas nos the and what how""".split())


def _question_themes(texts: list[tuple[str, int, str]], limit: int = 6) -> list[dict[str, Any]]:
    """Perguntas agrupadas pela palavra que mais se repete (sem LLM)."""
    count: dict[str, set[int]] = {}
    for n, (text, _likes, _video) in enumerate(texts):
        for word in set(norm(text).split()):
            if len(word) >= 4 and word not in _STOP and not word.isdigit():
                count.setdefault(word, set()).add(n)
    themes: list[dict[str, Any]] = []
    used: set[int] = set()
    for word, rows in sorted(count.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        fresh = rows - used
        if len(rows) < 2 or len(fresh) < 2:
            continue
        sample = sorted(fresh, key=lambda i: -texts[i][1])[:3]
        themes.append({"tema": word, "vezes": len(rows), "exemplos": [texts[i][0][:200] for i in sample],
                       "videos": sorted({texts[i][2] for i in sample if texts[i][2]})[:3]})
        used |= rows
        if len(themes) >= limit:
            break
    return themes


def signals(channel_id: str | None = None, *, days: int = 90, now: datetime | None = None) -> dict[str, Any]:
    """Sinais de demanda: perguntas repetidas nos comentários, retenção alta e ideias com nota alta."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    with session_scope() as s:
        q = s.query(YouTubeComment).filter(YouTubeComment.is_question.is_(True))
        if channel_id:
            q = q.filter(YouTubeComment.channel_id == channel_id)
        rows = [r for r in q.order_by(YouTubeComment.like_count.desc()).limit(600).all()
                if _aware(r.published_at) is None or _aware(r.published_at) >= since]
        questions = [(r.text or "", r.like_count or 0, r.video_title or "") for r in rows]
        mq = s.query(VideoMetric).filter(VideoMetric.pct_watched.isnot(None))
        if channel_id:
            mq = mq.filter(VideoMetric.channel_id == channel_id)
        latest: dict[str, VideoMetric] = {}
        for m in mq.all():
            if m.youtube_id not in latest or m.day > latest[m.youtube_id].day:
                latest[m.youtube_id] = m
        titles = {p.id: p.title for p in s.query(Project).filter(
            Project.id.in_([m.project_id for m in latest.values() if m.project_id])).all()}
        retention = sorted(latest.values(), key=lambda m: -(m.pct_watched or 0))[:5]
        iq = s.query(Idea).filter(Idea.score.isnot(None), Idea.status.notin_(("descartada", "rejeitada")))
        if channel_id:
            iq = iq.filter(Idea.channel_id == channel_id)
        top_ideas = [{"titulo": i.title, "nota": i.score} for i in iq.order_by(Idea.score.desc()).limit(5).all()]
        return {
            "perguntas": _question_themes(questions),
            "perguntas_lidas": len(questions),
            "retencao": [{"titulo": titles.get(m.project_id or "", m.youtube_id), "retencao_pct": m.pct_watched,
                          "views": m.views} for m in retention],
            "ideias": top_ideas,
        }


# ------------------------------------------------------------------------------------------------------------------
# O que o Claude devolve
# ------------------------------------------------------------------------------------------------------------------


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class ModuleOut(_M):
    titulo: str = Field(min_length=2, max_length=200)
    entrega: str = Field(default="", max_length=600)


class ValidationOut(_M):
    formato: Literal["short", "long"] = "short"
    titulo_video: str = Field(min_length=3, max_length=200)
    chamada: str = Field(min_length=3, max_length=600)
    meta_inscritos: int = Field(ge=5, le=100_000)
    dias: int = Field(ge=3, le=60)


class FaqOut(_M):
    pergunta: str = Field(min_length=3, max_length=300)
    resposta: str = Field(min_length=1, max_length=1500)


class ProductOut(_M):
    nome: str = Field(min_length=3, max_length=120)
    publico: str = Field(default="", max_length=1000)
    dor: str = Field(default="", max_length=1000)
    promessa: str = Field(min_length=3, max_length=400)
    formato: Literal["guia", "minicurso", "planilhas", "presets", "mentoria"]
    preco_brl: float = Field(ge=PRICE_MIN, le=PRICE_MAX)
    por_que: str = Field(default="", max_length=2000)
    conteudo: list[ModuleOut] = Field(min_length=1, max_length=12)
    validacao: ValidationOut
    riscos: list[str] = Field(default_factory=list, max_length=10)
    perguntas: list[FaqOut] = Field(default_factory=list, max_length=10)


class PageOut(_M):
    titulo: str = Field(min_length=3, max_length=200)
    subtitulo: str = Field(default="", max_length=600)
    para_quem: list[str] = Field(default_factory=list, max_length=8)
    nao_e_para: list[str] = Field(default_factory=list, max_length=6)
    o_que_tem: list[ModuleOut] = Field(min_length=1, max_length=12)
    como_funciona: str = Field(default="", max_length=1500)
    sobre: str = Field(default="", max_length=1500)
    chamada: str = Field(default="Quero o acesso", max_length=80)
    faq: list[FaqOut] = Field(default_factory=list, max_length=10)


class EmailOut(_M):
    assunto: str = Field(min_length=3, max_length=150)
    texto: str = Field(min_length=10, max_length=5000)
    quando: str = Field(default="", max_length=200)


class PromoOut(_M):
    roteiro: str = Field(default="", max_length=600)
    descricao: str = Field(default="", max_length=600)
    comentario: str = Field(default="", max_length=600)
    short: str = Field(default="", max_length=600)


class PartOut(_M):
    modulo: str = Field(min_length=2, max_length=200)
    partes: list[str] = Field(default_factory=list, max_length=15)
    entrega: str = Field(default="", max_length=600)


class AssetsOut(_M):
    pagina: PageOut
    emails: list[EmailOut] = Field(min_length=1, max_length=5)
    divulgacao: PromoOut
    conteudo: list[PartOut] = Field(min_length=1, max_length=15)


def _schemas() -> tuple[dict[str, Any], dict[str, Any]]:
    from studio.workers.pipeline.schemas import S, _obj

    arr = lambda item: {"type": "array", "items": item}  # noqa: E731
    num, integer = {"type": "number"}, {"type": "integer"}
    module = _obj({"titulo": S, "entrega": S})
    faq = _obj({"pergunta": S, "resposta": S})
    proposal = _obj({
        "nome": S, "publico": S, "dor": S, "promessa": S, "formato": S, "preco_brl": num, "por_que": S,
        "conteudo": arr(module),
        "validacao": _obj({"formato": S, "titulo_video": S, "chamada": S, "meta_inscritos": integer, "dias": integer}),
        "riscos": arr(S), "perguntas": arr(faq),
    })
    assets = _obj({
        "pagina": _obj({"titulo": S, "subtitulo": S, "para_quem": arr(S), "nao_e_para": arr(S), "o_que_tem": arr(module),
                        "como_funciona": S, "sobre": S, "chamada": S, "faq": arr(faq)}),
        "emails": arr(_obj({"assunto": S, "texto": S, "quando": S})),
        "divulgacao": _obj({"roteiro": S, "descricao": S, "comentario": S, "short": S}),
        "conteudo": arr(_obj({"modulo": S, "partes": arr(S), "entrega": S})),
    })
    return proposal, assets


RULES = """Regras que valem sempre:
1. Promessa honesta: o que a pessoa aprende ou recebe. Nada de ganho, renda ou resultado garantido, nem para negar.
2. Nada de depoimento, número de alunos ou de vendas, escassez, prazo ou urgência inventados ("últimas vagas",
   "só hoje", "o preço sobe"). Se ele tiver um prazo real, ele mesmo escreve.
3. Garantia de 7 dias com reembolso integral (direito de arrependimento, CDC art. 49); a página já traz essa seção.
4. Português do Brasil, direto, falando com "você". Siga as preferências do dono que vierem no contexto."""

SYSTEM_PROPOSAL = f"""Você monta hipóteses de info produto para um canal do YouTube do dono do Offscreen. O produto nasce
do que o público já pede (os sinais de demanda do contexto) e precisa ser feito por uma pessoa só, com o que o app
produz: guia em PDF, minicurso em vídeo, planilhas e modelos, pacote de presets ou mentoria.

Devolva: nome, público, dor, promessa, formato, preço em reais (entre R$ 9 e R$ 5.000, coerente com o formato e o
público), por que (citando os sinais), o conteúdo em módulos, a validação (um vídeo com chamada para a lista de
espera, a meta de inscritos e os dias) e os riscos.

{RULES}"""

SYSTEM_ASSETS = f"""Você escreve as peças de venda de um info produto aprovado pelo dono do canal: a página de vendas
(por seções), 3 e-mails para a lista de espera (o primeiro agradece e diz o que vem; o segundo conta que o produto
saiu, com o preço; o terceiro responde às dúvidas), a divulgação (a frase de chamada no vídeo, a linha da descrição, o
comentário fixado e a ideia de um Short) e o roteiro do conteúdo do produto (módulos, partes e o que cada um entrega).

Use "{LINK}" onde entra o link do produto. A página não tem seção de depoimentos nem de bônus.

{RULES}"""


# ------------------------------------------------------------------------------------------------------------------
# Leitura
# ------------------------------------------------------------------------------------------------------------------


def _action_brief(s: Any, action_id: str | None) -> dict[str, Any] | None:
    if not action_id:
        return None
    row = s.get(AgentAction, action_id)
    if row is None or row.status != "proposta":
        return None
    from studio.workers.agent import catalog

    try:
        label = catalog.get(row.kind).label
    except catalog.CatalogError:
        label = row.kind
    return {"id": row.id, "kind": row.kind, "label": label, "args": row.args or {}, "reason": row.reason}


def asset_dict(row: ProductAsset) -> dict[str, Any]:
    return {"id": row.id, "product_id": row.product_id, "kind": row.kind,
            "kind_label": ASSET_KINDS.get(row.kind, row.kind), "title": row.title, "body": row.body,
            "data": row.data or {}, "status": row.status, "order": row.order, "created_at": _iso(row.created_at),
            "approved_at": _iso(row.approved_at)}


def launch_dict(row: ProductLaunch) -> dict[str, Any]:
    return {"id": row.id, "product_id": row.product_id, "kind": row.kind, "status": row.status, "goal": row.goal,
            "signups": row.signups, "clicks": row.clicks, "idea_id": row.idea_id, "starts_at": _iso(row.starts_at),
            "ends_at": _iso(row.ends_at), "reported_at": _iso(row.reported_at), "closed_at": _iso(row.closed_at),
            "note": row.note}


def product_dict(row: Product, s: Any = None, *, detail: bool = False) -> dict[str, Any]:
    out = {"id": row.id, "channel_id": row.channel_id, "name": row.name, "theme": row.theme, "note": row.note,
           "status": row.status, "status_label": STATUSES.get(row.status, row.status), "format": row.format,
           "format_label": FORMATS.get(row.format, row.format), "price_brl": row.price_brl,
           "price_label": money(row.price_brl), "guarantee_days": row.guarantee_days, "data": row.data or {},
           "evidence": row.evidence or {}, "platform": row.platform, "checkout_url": row.checkout_url,
           "waitlist_url": row.waitlist_url, "job_id": row.job_id, "error": row.error, "reason": row.reason,
           "created_at": _iso(row.created_at), "decided_at": _iso(row.decided_at),
           "waiting": _action_brief(s, row.action_id) if s is not None else None}
    if detail and s is not None:
        link = row.checkout_url
        rank = {k: n for n, k in enumerate(ASSET_KINDS)}  # página, e-mails, divulgação, conteúdo
        assets = sorted(s.query(ProductAsset).filter(ProductAsset.product_id == row.id,
                                                     ProductAsset.status != "descartado").all(),
                        key=lambda a: (rank.get(a.kind, 9), a.order, _aware(a.created_at) or datetime.min.replace(tzinfo=UTC)))
        out["assets"] = [{**asset_dict(a), "filled": a.body.replace(LINK, link) if link else a.body} for a in assets]
        out["launches"] = [launch_dict(launch) for launch in s.query(ProductLaunch)
                           .filter(ProductLaunch.product_id == row.id).order_by(ProductLaunch.created_at.desc()).all()]
        out["stats"] = _stats(s, row)
        out["links"] = _links(s, row)
    return out


def list_products(channel_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    with session_scope() as s:
        q = s.query(Product)
        if channel_id:
            q = q.filter(Product.channel_id == channel_id)
        rows = q.order_by(Product.created_at.desc()).limit(limit).all()
        return [{**product_dict(r, s), "stats": _stats(s, r)} for r in rows]


def get_product(product_id: str) -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None:
            raise LookupError(product_id)
        return product_dict(row, s, detail=True)


def brain_rows(limit: int = 6) -> list[dict[str, Any]]:
    """Os produtos para o contexto do cérebro (o que está aberto e o que vende)."""
    out = []
    with session_scope() as s:
        rows = (s.query(Product).filter(Product.status.notin_(("descartado", "falhou")))
                .order_by(Product.created_at.desc()).limit(limit).all())
        for r in rows:
            stats = _stats(s, r)
            launch = (s.query(ProductLaunch).filter(ProductLaunch.product_id == r.id, ProductLaunch.kind == "validacao")
                      .order_by(ProductLaunch.created_at.desc()).first())
            out.append({"id": r.id, "nome": r.name or r.theme, "canal": r.channel_id, "status": r.status,
                        "preco": r.price_brl, "esperando_voce": bool(_action_brief(s, r.action_id)),
                        "validacao": ({"inscritos": launch.signups, "meta": launch.goal, "status": launch.status,
                                       "ate": _iso(launch.ends_at)} if launch else None),
                        "vendas": stats["vendas"], "receita": stats["receita"],
                        "reembolso_pct": stats["reembolso_pct"]})
    return out


# ------------------------------------------------------------------------------------------------------------------
# Hipótese
# ------------------------------------------------------------------------------------------------------------------


def start(channel_id: str, *, theme: str = "", note: str = "", submit: Any = None,
          now: datetime | None = None) -> dict[str, Any]:
    """Abre o produto e põe o job da hipótese na fila. Tema aberto no mesmo canal não duplica."""
    now = now or datetime.now(UTC)
    theme = " ".join((theme or "").split())[:300]
    with session_scope() as s:
        if not channel_id or s.get(Channel, channel_id) is None:
            raise ProductError("escolha o canal do produto")
        open_rows = (s.query(Product).filter(Product.channel_id == channel_id, Product.status.in_(OPEN_STATUSES))
                     .all())
        if theme:
            for row in open_rows:
                if norm(row.theme) == norm(theme):
                    return {**product_dict(row, s), "duplicate": True}
        if len(open_rows) >= OPEN_PER_CHANNEL:
            raise ProductError(f"este canal já tem {OPEN_PER_CHANNEL} produtos em andamento: decida um antes")
    evidence = signals(channel_id, now=now)
    with session_scope() as s:
        row = Product(id=new_id("prd"), channel_id=channel_id, theme=theme, note=(note or "").strip()[:2000],
                      status="gerando", evidence=evidence, guarantee_days=GUARANTEE_DAYS, created_at=now)
        s.add(row)
        product_id = row.id
    if submit is None:
        from studio.workers.jobs import get_runner

        submit = get_runner().submit
    job = submit(TASK_PROPOSAL, {"product_id": product_id})
    with session_scope() as s:
        row = s.get(Product, product_id)
        assert row is not None
        row.job_id = job.get("id")
        return product_dict(row, s)


def _channel_ctx(s: Any, channel_id: str | None) -> dict[str, Any]:
    ch = s.get(Channel, channel_id) if channel_id else None
    if ch is None:
        return {}
    return {"nome": ch.name, "nicho": ch.niche, "publico": ch.audience, "persona": ch.persona}


def _prefs(channel_id: str | None) -> list[str]:
    from studio.workers.agent import memory

    items, _ = memory.for_context([channel_id] if channel_id else [])
    return [m["texto"] for m in items if m["tipo"] == "preferencia"]


def _llm(task: str, system: str, prompt: str, schema: dict[str, Any], context: dict[str, Any],
         job_id: str | None) -> dict[str, Any]:
    from studio.providers import registry

    result, _provider, _ = registry.run_chain(
        "llm", registry.resolve_chain("llm", None),
        lambda p: p.complete_json(task=task, system=system, prompt=prompt, schema=schema, context=context),
        usage_of=lambda r: (r.usage.units, r.usage.unit_name, r.usage.cost_usd), job_id=job_id)
    return result.data if isinstance(result.data, dict) else {}


def _fail(product_id: str, exc: Exception, what: str, *, status: str | None = None) -> dict[str, Any]:
    from studio.workers.agent import chat

    detail = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
    with session_scope() as s:
        row = s.get(Product, product_id)
        assert row is not None
        if status:
            row.status = status
        row.error = f"{type(exc).__name__}: {detail}"[:2000]
        out = product_dict(row, s)
    chat.post_agent(f"Não consegui {what} de \"{out['name'] or out['theme'] or 'produto'}\": {detail}",
                    refs={"product_id": product_id}, channel_id=out["channel_id"])
    return out


def _record(kind: str, args: dict[str, Any], reason: str, now: datetime, *, origin: str = "cerebro") -> dict[str, Any]:
    """Põe a ação na fila (o que é de produto sempre espera você) e guarda o id no produto."""
    from studio.workers.agent import journal

    action = journal.record(kind, args, reason=reason, origin=origin, now=now)
    with session_scope() as s:
        row = s.get(Product, args["product_id"])
        if row is not None:
            row.action_id = action["id"]
    return action


def generate(product_id: str, *, job_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Pede a hipótese ao Claude, confere e põe `validar_produto` na fila de aprovação."""
    from studio.workers.agent import chat

    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None:
            raise LookupError(product_id)
        if row.status != "gerando":
            return product_dict(row, s)
        context = {"canal": _channel_ctx(s, row.channel_id), "tema": row.theme, "pedido": row.note,
                   "sinais_de_demanda": row.evidence or {}, "formatos": FORMATS,
                   "preferencias": _prefs(row.channel_id), "garantia_dias": GUARANTEE_DAYS}
    prompt = (f"Monte a hipótese de info produto{' sobre ' + repr(context['tema']) if context['tema'] else ''} para o "
              f"canal.\n\nContexto (JSON):\n{json.dumps(context, ensure_ascii=False)}\n\nResponda com o JSON do esquema.")
    try:
        out = ProductOut.model_validate(_llm(TASK_PROPOSAL, SYSTEM_PROPOSAL, prompt, _schemas()[0], context, job_id))
        public = {"nome": out.nome, "promessa": out.promessa, "video": out.validacao.titulo_video,
                  "chamada": out.validacao.chamada}
        if (broken := sales_rule(public)):
            raise ProductError(f"a hipótese quebrou uma regra ({broken})")
    except Exception as exc:  # noqa: BLE001 - a falha fica no produto e na conversa
        return _fail(product_id, exc, "montar a hipótese", status="falhou")
    data = out.model_dump(mode="json")
    with session_scope() as s:
        row = s.get(Product, product_id)
        assert row is not None
        row.data = data
        row.name = out.nome
        row.format = out.formato
        row.price_brl = round(out.preco_brl, 2)
        row.status = "hipotese"
        row.error = None
        channel_id = row.channel_id
    action = _record("validar_produto", {"product_id": product_id, "preco_brl": round(out.preco_brl, 2)},
                     f"hipótese de produto pronta: {out.nome} ({FORMATS[out.formato]})", now)
    chat.post_agent(f"Hipótese de produto pronta: {out.nome} ({FORMATS[out.formato]}, {money(out.preco_brl)}). "
                    f"Antes de produzir, eu valido com um vídeo e uma lista de espera (meta: "
                    f"{out.validacao.meta_inscritos} inscritos em {out.validacao.dias} dias). Veja e aprove em "
                    "Agente → Produtos.", refs={"product_id": product_id, "actions": [action["id"]]},
                    channel_id=channel_id)
    return get_product(product_id)


# ------------------------------------------------------------------------------------------------------------------
# Validação
# ------------------------------------------------------------------------------------------------------------------


def validate(product_id: str, price: float, *, now: datetime | None = None) -> dict[str, Any]:
    """Você aprovou a hipótese e o preço: abre a validação (vídeo + lista de espera)."""
    from studio.workers.agent import memory
    from studio.workers.business import ideas
    from studio.workers.ops.pending import create_pending

    now = now or datetime.now(UTC)
    if not PRICE_MIN <= price <= PRICE_MAX:
        raise ProductError(f"preço entre {money(PRICE_MIN)} e {money(PRICE_MAX)}")
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None:
            raise ProductError(f"produto não encontrado: {product_id}")
        if row.status not in ("hipotese", "validando"):
            raise ProductError(f"o produto está '{STATUSES.get(row.status, row.status)}'")
        if s.query(ProductLaunch).filter(ProductLaunch.product_id == product_id, ProductLaunch.status == "ativo").count():
            raise ProductError("já há uma validação em andamento")
        if not row.channel_id:
            raise ProductError("o produto precisa de um canal para validar")
        v = dict((row.data or {}).get("validacao") or {})
        name, cid = row.name, row.channel_id
        row.price_brl = round(price, 2)
    idea = ideas.create({"channel_id": cid, "title": v.get("titulo_video") or f"{name}: o que vem aí",
                         "angle": f"Validação de \"{name}\": {v.get('chamada', '')}", "format": v.get("formato", ""),
                         "score": 8, "evidence": f"validação do produto {product_id}", "origin": "agente"}, force=True)
    ideas.decide([idea["id"]], "aprovada", "vídeo de validação do produto (aprovado com a hipótese)")
    days = int(v.get("dias") or 14)
    with session_scope() as s:
        launch = ProductLaunch(id=new_id("pla"), product_id=product_id, kind="validacao", channel_id=cid,
                               status="ativo", goal=int(v.get("meta_inscritos") or 50), idea_id=idea["id"],
                               starts_at=now, ends_at=now + timedelta(days=days), created_at=now)
        s.add(launch)
        row = s.get(Product, product_id)
        assert row is not None
        row.status = "validando"
        row.decided_at = now
        goal, ends, launch_id = launch.goal, launch.ends_at, launch.id
    create_pending(f"Lista de espera de \"{name}\": crie o formulário (com a caixa de consentimento para receber "
                   "e-mails, LGPD), cole o link em Agente → Produtos e ponha na descrição do vídeo de validação "
                   "(já está nas ideias aprovadas).", "Agente → Produtos", cid, kind="agente")
    memory.remember("fato", f"Produto \"{name}\" em validação até {ends.astimezone(BRT):%d/%m/%Y}: meta de {goal} "
                            "inscritos na lista de espera.", scope=memory.scope_for(cid), origin="agente", now=now)
    return {"texto": f"validação aberta: {goal} inscritos em {days} dias; o vídeo está nas ideias aprovadas",
            "product_id": product_id, "launch_id": launch_id, "idea_id": idea["id"]}


def record_launch(launch_id: str, *, signups: int | None = None, clicks: int | None = None,
                  now: datetime | None = None) -> dict[str, Any]:
    """Você anota os números da validação (inscritos na lista e cliques). Bateu a meta, ela fecha na hora."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(ProductLaunch, launch_id)
        if row is None:
            raise LookupError(launch_id)
        for value in (signups, clicks):
            if value is not None and not 0 <= value <= 10_000_000:
                raise ProductError("número inválido")
        if signups is not None:
            row.signups = signups
        if clicks is not None:
            row.clicks = clicks
        row.reported_at = now
        out = launch_dict(row)
    if out["kind"] == "validacao" and out["status"] == "ativo" and out["goal"] and out["signups"] >= out["goal"]:
        check_validations(now)
        return get_launch(launch_id)
    return out


def get_launch(launch_id: str) -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(ProductLaunch, launch_id)
        if row is None:
            raise LookupError(launch_id)
        return launch_dict(row)


def check_validations(now: datetime | None = None) -> list[str]:
    """Fecha as validações que bateram a meta ou passaram do prazo e propõe produzir ou descartar."""
    from studio.workers.agent import chat

    now = now or datetime.now(UTC)
    notes: list[str] = []
    todo: list[tuple[str, str, dict[str, Any], str]] = []
    asks: list[tuple[str, str | None, str]] = []
    with session_scope() as s:
        for launch in s.query(ProductLaunch).filter(ProductLaunch.kind == "validacao",
                                                    ProductLaunch.status == "ativo").all():
            product = s.get(Product, launch.product_id)
            if product is None or product.status != "validando":
                continue
            passed = launch.goal > 0 and launch.signups >= launch.goal
            expired = _aware(launch.ends_at) is not None and now >= _aware(launch.ends_at)
            if not passed and not expired:
                continue
            if not passed and launch.reported_at is None and launch.asked_at is None:
                launch.asked_at = now
                launch.ends_at = now + timedelta(days=ASK_GRACE_DAYS)
                asks.append((product.name, product.channel_id, product.id))
                continue
            launch.status = "passou" if passed else "nao_passou"
            launch.closed_at = now
            numbers = f"{launch.signups} de {launch.goal} inscritos"
            if passed:
                todo.append(("produzir_produto", product.id, {"product_id": product.id},
                             f"a validação de {product.name} passou: {numbers}"))
                notes.append(f"{product.name}: validação passou ({numbers})")
            else:
                why = (f"a validação não passou: {numbers}" if launch.reported_at
                       else "a validação terminou sem os números anotados")
                todo.append(("descartar_produto", product.id, {"product_id": product.id, "motivo": why},
                             f"{product.name}: {why}"))
                notes.append(f"{product.name}: validação não passou ({numbers})")
    for name, channel_id, pid in asks:
        chat.post_agent(f"A validação de \"{name}\" chegou ao prazo e eu não tenho os números. Anote os inscritos da "
                        f"lista de espera em Agente → Produtos; espero mais {ASK_GRACE_DAYS} dias.",
                        refs={"product_id": pid}, channel_id=channel_id)
        notes.append(f"{name}: pedi os números da validação")
    for kind, _pid, args, reason in todo:
        _record(kind, args, reason, now, origin="regra")
    return notes


# ------------------------------------------------------------------------------------------------------------------
# Produção
# ------------------------------------------------------------------------------------------------------------------


def produce(product_id: str, *, submit: Any = None, now: datetime | None = None) -> dict[str, Any]:
    """Você aprovou produzir: põe na fila o job que escreve a página, os e-mails, a divulgação e o conteúdo."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None:
            raise ProductError(f"produto não encontrado: {product_id}")
        if row.status not in ("hipotese", "validando", "produzindo"):
            raise ProductError(f"o produto está '{STATUSES.get(row.status, row.status)}'")
        for launch in s.query(ProductLaunch).filter(ProductLaunch.product_id == product_id,
                                                    ProductLaunch.status == "ativo").all():
            launch.status, launch.closed_at = "encerrado", now
        row.status = "produzindo"
        row.error = None
        name = row.name
    if submit is None:
        from studio.workers.jobs import get_runner

        submit = get_runner().submit
    job = submit(TASK_ASSETS, {"product_id": product_id})
    with session_scope() as s:
        row = s.get(Product, product_id)
        assert row is not None
        row.job_id = job.get("id")
    return {"texto": f"escrevendo a página, os e-mails e a divulgação de {name}", "product_id": product_id,
            "job_id": job.get("id")}


def generate_assets(product_id: str, *, job_id: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    from studio.workers.agent import chat

    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None:
            raise LookupError(product_id)
        if row.status != "produzindo":
            return product_dict(row, s)
        context = {"canal": _channel_ctx(s, row.channel_id), "produto": {**(row.data or {}), "preco_brl": row.price_brl,
                                                                         "preco": money(row.price_brl)},
                   "garantia_dias": row.guarantee_days, "preferencias": _prefs(row.channel_id)}
        name, channel_id = row.name, row.channel_id
    prompt = (f"Escreva as peças de venda de \"{name}\".\n\nContexto (JSON):\n{json.dumps(context, ensure_ascii=False)}"
              "\n\nResponda com o JSON do esquema.")
    try:
        out = AssetsOut.model_validate(_llm(TASK_ASSETS, SYSTEM_ASSETS, prompt, _schemas()[1], context, job_id))
        public = {"pagina": out.pagina.model_dump(), "emails": [e.model_dump() for e in out.emails],
                  "divulgacao": out.divulgacao.model_dump()}
        if (broken := sales_rule(public)):
            raise ProductError(f"um texto de venda quebrou uma regra ({broken})")
    except Exception as exc:  # noqa: BLE001
        return _fail(product_id, exc, "escrever as peças de venda")
    footer = (f"\n\n—\nVocê recebe este e-mail porque entrou na lista de espera de {name}. Para sair da lista, "
              "responda SAIR.")
    promo = out.divulgacao
    with session_scope() as s:
        s.query(ProductAsset).filter(ProductAsset.product_id == product_id,
                                     ProductAsset.status != "aprovado").delete(synchronize_session=False)
        page = out.pagina.model_dump(mode="json")
        s.add(ProductAsset(id=new_id("pas"), product_id=product_id, kind="pagina", title=out.pagina.titulo,
                           body=_page_text(page), data=page, created_at=now))
        for n, e in enumerate(out.emails):
            s.add(ProductAsset(id=new_id("pas"), product_id=product_id, kind="email", title=e.assunto,
                               body=e.texto + footer, data={"quando": e.quando}, order=n, created_at=now))
        s.add(ProductAsset(id=new_id("pas"), product_id=product_id, kind="divulgacao", title="Divulgação",
                           body=(f"Chamada no vídeo: {promo.roteiro}\n\nDescrição: {promo.descricao}\n\n"
                                 f"Comentário fixado: {promo.comentario}\n\nIdeia de Short: {promo.short}"),
                           data=promo.model_dump(mode="json"), created_at=now))
        s.add(ProductAsset(id=new_id("pas"), product_id=product_id, kind="conteudo", title="Roteiro do conteúdo",
                           body="\n\n".join(f"{p.modulo}: {p.entrega}\n" + "\n".join(f"- {x}" for x in p.partes)
                                            for p in out.conteudo),
                           data={"modulos": [p.model_dump(mode="json") for p in out.conteudo]}, created_at=now))
        row = s.get(Product, product_id)
        assert row is not None
        row.error = None
    chat.post_agent(f"Rascunhos de \"{name}\" prontos: a página de vendas, {len(out.emails)} e-mails, a divulgação e o "
                    "roteiro do conteúdo. Aprove a página e os e-mails em Agente → Produtos; depois você cadastra o "
                    "produto na plataforma e cola o link.", refs={"product_id": product_id}, channel_id=channel_id)
    return get_product(product_id)


def _page_text(page: dict[str, Any]) -> str:
    parts = [page.get("titulo", ""), page.get("subtitulo", ""), page.get("como_funciona", ""), page.get("sobre", "")]
    parts += [f"{m['titulo']}: {m['entrega']}" for m in page.get("o_que_tem") or []]
    return "\n\n".join(p for p in parts if p)


PAGE_CSS = """*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
color:#1d1d1f;background:#fafaf7;line-height:1.6}main{max-width:720px;margin:0 auto;padding:40px 20px 64px}
h1{font-size:2rem;line-height:1.2;margin:0 0 12px}h2{font-size:1.3rem;margin:40px 0 12px}.sub{font-size:1.15rem;
color:#4a4a4f}.cta{display:inline-block;margin:20px 0;padding:14px 28px;border-radius:10px;background:#1f6f4a;
color:#fff;text-decoration:none;font-weight:600}.box{border:1px solid #e3e3dc;border-radius:12px;padding:16px 20px;
background:#fff}.price{font-size:1.8rem;font-weight:700;margin:0}ul{padding-left:20px}dt{font-weight:600;
margin-top:12px}dd{margin:4px 0 0}.note{background:#fff7d6;border:1px solid #e8d48a;padding:8px 12px;
border-radius:8px;font-size:.9rem}footer{margin-top:48px;font-size:.85rem;color:#6b6b70}"""


def page_html(asset_id: str, *, preview: bool = False) -> str:
    """A página de vendas em HTML estático (sem script, todo texto escapado), com a garantia sempre."""
    with session_scope() as s:
        asset = s.get(ProductAsset, asset_id)
        if asset is None or asset.kind != "pagina":
            raise LookupError(asset_id)
        product = s.get(Product, asset.product_id)
        assert product is not None
        page, name, price = dict(asset.data or {}), product.name, product.price_brl
        days, link = product.guarantee_days or GUARANTEE_DAYS, product.checkout_url
    e = html.escape
    href = e(link or "#comprar")
    cta = f'<a class="cta" href="{href}">{e(page.get("chamada") or "Quero o acesso")}</a>'

    def items(values: list[str]) -> str:
        return "<ul>" + "".join(f"<li>{e(v)}</li>" for v in values if v) + "</ul>"

    body = ['<p class="note">Prévia: cole o link do checkout em Agente → Produtos.</p>' if preview and not link else "",
            f"<h1>{e(page.get('titulo') or name)}</h1>",
            f'<p class="sub">{e(page.get("subtitulo", ""))}</p>' if page.get("subtitulo") else "", cta]
    if page.get("para_quem"):
        body += ["<h2>Para quem é</h2>", items(page["para_quem"])]
    if page.get("nao_e_para"):
        body += ["<h2>Para quem não é</h2>", items(page["nao_e_para"])]
    body += ["<h2>O que você recebe</h2>", "<ul>" + "".join(
        f"<li><strong>{e(m.get('titulo', ''))}</strong>{': ' + e(m['entrega']) if m.get('entrega') else ''}</li>"
        for m in page.get("o_que_tem") or []) + "</ul>"]
    if page.get("como_funciona"):
        body += ["<h2>Como funciona</h2>", f"<p>{e(page['como_funciona'])}</p>"]
    if page.get("sobre"):
        body += ["<h2>Quem faz</h2>", f"<p>{e(page['sobre'])}</p>"]
    body += ['<h2>Preço</h2><div class="box">', f'<p class="price">{e(money(price))}</p>', cta, "</div>",
             f"<h2>Garantia de {days} dias</h2>",
             f"<p>Se não for para você, peça o reembolso em até {days} dias e receba 100% do valor de volta, sem "
             "precisar explicar o motivo (direito de arrependimento, art. 49 do Código de Defesa do Consumidor).</p>"]
    if page.get("faq"):
        body += ["<h2>Perguntas frequentes</h2><dl>"] + [
            f"<dt>{e(f.get('pergunta', ''))}</dt><dd>{e(f.get('resposta', ''))}</dd>" for f in page["faq"]] + ["</dl>"]
    body += ["<footer>Os resultados dependem do seu estudo e da sua prática; não há promessa de ganho.</footer>"]
    return ('<!DOCTYPE html>\n<html lang="pt-BR"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{e(page.get('titulo') or name)}</title><style>{PAGE_CSS}</style></head>"
            f"<body><main>{''.join(b for b in body if b)}</main></body></html>\n")


def edit_asset(asset_id: str, *, title: str | None = None, body: str | None = None,
               data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Você muda o texto de uma peça (volta a rascunho). Na página, só os textos principais."""
    with session_scope() as s:
        row = s.get(ProductAsset, asset_id)
        if row is None:
            raise LookupError(asset_id)
        if row.status == "descartado":
            raise ProductError("a peça foi descartada")
        if title is not None:
            row.title = title.strip()[:300]
        if row.kind == "pagina":
            if data:
                page = dict(row.data or {})
                for key in PAGE_TEXT_FIELDS:
                    if key in data and isinstance(data[key], str):
                        page[key] = data[key].strip()[:1500]
                row.data = page
                row.body = _page_text(page)
        elif body is not None:
            if not body.strip():
                raise ProductError("o texto não pode ficar vazio")
            row.body = body.strip()[:20000]
        row.status = "rascunho"
        row.approved_at = None
        return asset_dict(row)


def decide_asset(asset_id: str, approve: bool, *, now: datetime | None = None) -> dict[str, Any]:
    """Você aprova (ou descarta) uma peça. Página e e-mails aprovados deixam o produto pronto para cadastrar."""
    from studio.workers.ops.pending import create_pending

    now = now or datetime.now(UTC)
    ready: tuple[str, str | None, float | None, int] | None = None
    with session_scope() as s:
        row = s.get(ProductAsset, asset_id)
        if row is None:
            raise LookupError(asset_id)
        if not approve:
            row.status = "descartado"
            return asset_dict(row)
        others = s.query(ProductAsset).filter(ProductAsset.product_id == row.product_id, ProductAsset.kind == row.kind,
                                              ProductAsset.id != row.id, ProductAsset.status == "aprovado")
        if row.kind == "email":
            others = others.filter(ProductAsset.order == row.order)
        for old in others.all():
            old.status = "descartado"
        row.status = "aprovado"
        row.approved_at = now
        out = asset_dict(row)
        s.flush()
        product = s.get(Product, row.product_id)
        assert product is not None
        live = s.query(ProductAsset).filter(ProductAsset.product_id == product.id,
                                            ProductAsset.status != "descartado").all()
        page_ok = any(a.kind == "pagina" and a.status == "aprovado" for a in live)
        emails = [a for a in live if a.kind == "email"]
        if product.status == "produzindo" and page_ok and emails and all(a.status == "aprovado" for a in emails):
            product.status = "pronto"
            ready = (product.name, product.channel_id, product.price_brl, product.guarantee_days)
    if ready:
        name, cid, price, days = ready
        create_pending(f"Cadastre \"{name}\" na plataforma de venda que você escolher (preço {money(price)}, garantia de "
                       f"{days} dias) e cole o link do checkout em Agente → Produtos.", "Plataforma de venda", cid,
                       kind="agente")
        _propose_launch(out["product_id"], now)
    return out


def _propose_launch(product_id: str, now: datetime | None = None) -> None:
    """Pronto, com a página aprovada e o link do checkout: põe `lancar_produto` na fila (uma vez)."""
    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None or row.status != "pronto" or not row.checkout_url or _action_brief(s, row.action_id):
            return
        name = row.name
    _record("lancar_produto", {"product_id": product_id}, f"{name} está pronto e o link do checkout está colado",
            now, origin="regra")


def set_platform(product_id: str, *, platform: str | None = None, checkout_url: str | None = None,
                 waitlist_url: str | None = None) -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None:
            raise LookupError(product_id)
        if platform is not None:
            row.platform = " ".join(platform.split())[:60]
        if checkout_url is not None:
            row.checkout_url = _https(checkout_url)
        if waitlist_url is not None:
            row.waitlist_url = _https(waitlist_url)
    _propose_launch(product_id)
    return get_product(product_id)


# ------------------------------------------------------------------------------------------------------------------
# Lançamento e descarte
# ------------------------------------------------------------------------------------------------------------------


def launch(product_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Você aprovou o lançamento: o produto fica à venda e entra nas frentes de dinheiro do canal."""
    from studio.workers.agent import memory
    from studio.workers.business import monetization
    from studio.workers.ops.pending import create_pending

    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None:
            raise ProductError(f"produto não encontrado: {product_id}")
        if row.status not in ("pronto", "pausado"):
            raise ProductError(f"o produto está '{STATUSES.get(row.status, row.status)}'")
        if not row.checkout_url:
            raise ProductError("falta o link do checkout (cadastre o produto na plataforma e cole o link)")
        if not s.query(ProductAsset).filter(ProductAsset.product_id == product_id, ProductAsset.kind == "pagina",
                                            ProductAsset.status == "aprovado").count():
            raise ProductError("falta aprovar a página de vendas")
        row.status = "a_venda"
        row.decided_at = now
        s.add(ProductLaunch(id=new_id("pla"), product_id=product_id, kind="lancamento", channel_id=row.channel_id,
                            status="ativo", starts_at=now, created_at=now))
        name, cid = row.name, row.channel_id
    if cid:
        cfg = monetization.channel_config(cid)
        fronts = [f for f in cfg["fronts"] if f["id"] != product_id]
        fronts.append({"id": product_id, "name": f"Produto: {name}", "status": "ativa",
                       "next": "vendas e conversão por vídeo em Agente → Produtos", "requirement": ""})
        monetization.save_channel_config(cid, {"fronts": fronts})
        memory.remember("fato", f"Produto \"{name}\" à venda desde {now.astimezone(BRT):%d/%m/%Y}.",
                        scope=memory.scope_for(cid), origin="agente", now=now)
        create_pending(f"Divulgue \"{name}\": a chamada, a linha da descrição e o comentário fixado estão em Agente → "
                       "Produtos, com o link de cada vídeo (para saber de onde vem cada venda).", "Agente → Produtos",
                       cid, kind="agente")
    return {"texto": f"{name} à venda; os links por vídeo estão em Agente → Produtos", "product_id": product_id}


def discard(product_id: str, reason: str, *, now: datetime | None = None) -> dict[str, Any]:
    from studio.workers.agent import memory

    now = now or datetime.now(UTC)
    with session_scope() as s:
        row = s.get(Product, product_id)
        if row is None:
            raise ProductError(f"produto não encontrado: {product_id}")
        if row.status == "descartado":
            return {"texto": f"{row.name or row.theme} já estava descartado", "product_id": product_id}
        row.status = "descartado"
        row.reason = (reason or "").strip()[:2000]
        row.decided_at = now
        for launch_row in s.query(ProductLaunch).filter(ProductLaunch.product_id == product_id,
                                                        ProductLaunch.status == "ativo").all():
            launch_row.status, launch_row.closed_at = "encerrado", now
        name, cid = row.name or row.theme or "produto", row.channel_id
    if cid:
        memory.remember("fato", f"Produto \"{name}\" descartado em {now.astimezone(BRT):%d/%m/%Y}: {reason}"[:1000],
                        scope=memory.scope_for(cid), origin="agente", now=now)
    return {"texto": f"{name} descartado", "product_id": product_id}


# ------------------------------------------------------------------------------------------------------------------
# Vendas
# ------------------------------------------------------------------------------------------------------------------

_COLUMNS: dict[str, tuple[str, ...]] = {
    "id": ("transacao", "codigo da transacao", "id da transacao", "transaction", "transaction id", "order id",
           "id do pedido", "pedido", "codigo", "id da venda", "id"),
    "date": ("data de aprovacao", "data da venda", "data da compra", "data do pedido", "data", "date", "created at",
             "approved date"),
    "amount": ("valor da venda", "valor pago", "valor", "preco", "price", "amount", "total", "valor liquido"),
    "status": ("status da transacao", "status da venda", "status", "situacao", "state"),
    "source": ("src", "sck", "utm source", "origem", "source", "utm campaign"),
}


def _columns(header: list[str]) -> dict[str, int]:
    names = [norm(h) for h in header]
    found: dict[str, int] = {}
    for key, aliases in _COLUMNS.items():
        for alias in aliases:
            if alias in names:
                found[key] = names.index(alias)
                break
    return found


def _sale_status(text: str) -> str:
    t = norm(text)
    if not t:
        return "aprovada"
    if any(w in t for w in ("reembols", "refund", "estorn", "devolv")):
        return "reembolsada"
    if any(w in t for w in ("chargeback", "contest", "disput")):
        return "chargeback"
    if any(w in t for w in ("cancel", "recus", "expir", "declin", "fail", "falh")):
        return "cancelada"
    if any(w in t for w in ("aprov", "approv", "pago", "paid", "complet", "conclu", "finaliz", "sucesso", "success")):
        return "aprovada"
    return "pendente"


def _amount(text: str) -> float | None:
    t = re.sub(r"[^\d,.\-]", "", text or "")
    if not t:
        return None
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".")
    try:
        return round(float(t), 2)
    except ValueError:
        return None


def _when(text: str) -> datetime | None:
    t = (text or "").strip()
    if not t:
        return None
    try:
        value = datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        value = None
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
            try:
                value = datetime.strptime(t, fmt)
                break
            except ValueError:
                continue
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=BRT)).astimezone(UTC)


def import_sales(product_id: str, text: str, *, platform: str = "", now: datetime | None = None) -> dict[str, Any]:
    """Importa o CSV de vendas da plataforma. Lê só id, data, valor, status e origem: nome, e-mail, CPF e telefone de
    quem comprou nunca entram no app. A mesma transação importada de novo só atualiza o status (ex.: reembolso)."""
    now = now or datetime.now(UTC)
    if len(text or "") > CSV_MAX:
        raise ProductError("arquivo grande demais (até 2 MB)")
    text = (text or "").lstrip("﻿")
    lines = text.splitlines()
    if len(lines) < 2:
        raise ProductError("o CSV precisa do cabeçalho e de pelo menos uma venda")
    try:
        dialect: Any = csv.Sniffer().sniff(lines[0], delimiters=",;\t")
    except csv.Error:
        dialect = "excel"
    rows = list(csv.reader(io.StringIO(text), dialect))
    cols = _columns(rows[0])
    if "id" not in cols:
        raise ProductError("não achei a coluna do id da transação (ex.: Transação, Código, Pedido, ID)")
    with session_scope() as s:
        product = s.get(Product, product_id)
        if product is None:
            raise LookupError(product_id)
        default_amount = product.price_brl or 0.0
        platform = " ".join((platform or product.platform or "").split())[:60]
        existing = {r.external_id: r for r in s.query(ProductSale).filter(ProductSale.product_id == product_id).all()}
        new = updated = skipped = 0

        def cell(row: list[str], key: str) -> str:
            i = cols.get(key)
            return row[i].strip() if i is not None and i < len(row) else ""

        for row in rows[1:CSV_ROWS_MAX + 1]:
            ext = cell(row, "id")[:120]
            if not ext:
                skipped += 1
                continue
            status = _sale_status(cell(row, "status"))
            if ext in existing:
                if existing[ext].status != status:
                    existing[ext].status = status
                    updated += 1
                else:
                    skipped += 1
                continue
            amount = _amount(cell(row, "amount"))
            sale = ProductSale(id=new_id("psl"), product_id=product_id, external_id=ext, status=status,
                               sold_at=_when(cell(row, "date")), source=cell(row, "source")[:120], platform=platform,
                               amount_brl=amount if amount is not None else default_amount, imported_at=now)
            s.add(sale)
            existing[ext] = sale
            new += 1
        stats = _stats(s, product)
    return {"novas": new, "atualizadas": updated, "ignoradas": skipped,
            "colunas": sorted(cols), "stats": stats}


def _views(s: Any, youtube_ids: list[str]) -> dict[str, int]:
    latest: dict[str, tuple[str, int]] = {}
    if not youtube_ids:
        return {}
    for yid, day, views in (s.query(VideoMetric.youtube_id, VideoMetric.day, VideoMetric.views)
                            .filter(VideoMetric.youtube_id.in_(youtube_ids), VideoMetric.views.isnot(None)).all()):
        if yid not in latest or day > latest[yid][0]:
            latest[yid] = (day, int(views))
    return {k: v for k, (_, v) in latest.items()}


def _video_titles(s: Any, youtube_ids: list[str]) -> dict[str, str]:
    if not youtube_ids:
        return {}
    rows = (s.query(Publication.external_id, Project.title).join(Project, Project.id == Publication.project_id)
            .filter(Publication.external_id.in_(youtube_ids)).all())
    return {ext: title for ext, title in rows if ext}


def _stats(s: Any, product: Product) -> dict[str, Any]:
    sales = s.query(ProductSale).filter(ProductSale.product_id == product.id).all()
    ok = [x for x in sales if x.status == "aprovada"]
    refunds = [x for x in sales if x.status in ("reembolsada", "chargeback")]
    by_source: dict[str, list[ProductSale]] = {}
    for x in ok:
        by_source.setdefault(x.source or "", []).append(x)
    ids = [k for k in by_source if k]
    views, titles = _views(s, ids), _video_titles(s, ids)
    sources = []
    for key, items in sorted(by_source.items(), key=lambda kv: -len(kv[1])):
        v = views.get(key)
        sources.append({"source": key or "(sem origem)", "video": titles.get(key), "vendas": len(items),
                        "receita": round(sum(x.amount_brl for x in items), 2), "views": v,
                        "conversao_pct": round(100 * len(items) / v, 3) if v else None})
    total = len(ok) + len(refunds)
    return {"vendas": len(ok), "receita": round(sum(x.amount_brl for x in ok), 2), "reembolsos": len(refunds),
            "reembolso_pct": round(100 * len(refunds) / total, 1) if total else None,
            "pendentes": sum(1 for x in sales if x.status == "pendente"), "por_origem": sources[:20]}


def _links(s: Any, product: Product, limit: int = 30) -> list[dict[str, Any]]:
    """Os vídeos do canal com o link do produto marcado com a origem (`src=<id do vídeo>`)."""
    if not product.channel_id:
        return []
    rows = (s.query(Publication.external_id, Project.title, Publication.created_at)
            .join(Project, Project.id == Publication.project_id)
            .filter(Project.channel_id == product.channel_id, Publication.platform == "youtube",
                    Publication.external_id.isnot(None),
                    Publication.status.in_(("scheduled", "uploaded", "published")))
            .order_by(Publication.created_at.desc()).limit(limit).all())
    base = product.checkout_url
    sep = "&" if "?" in base else "?"
    return [{"youtube_id": ext, "title": title, "url": f"{base}{sep}src={ext}" if base else None}
            for ext, title, _ in rows if ext]


def sales_since(since: datetime) -> list[dict[str, Any]]:
    """Vendas por produto desde a data (para a retro)."""
    with session_scope() as s:
        out = []
        for p in s.query(Product).filter(Product.status.in_(("a_venda", "pausado"))).all():
            rows = [x for x in s.query(ProductSale).filter(ProductSale.product_id == p.id).all()
                    if _aware(x.sold_at) is None or _aware(x.sold_at) >= since]
            ok = [x for x in rows if x.status == "aprovada"]
            out.append({"produto": p.name, "vendas": len(ok), "receita": round(sum(x.amount_brl for x in ok), 2),
                        "reembolsos": sum(1 for x in rows if x.status in ("reembolsada", "chargeback"))})
        return out
