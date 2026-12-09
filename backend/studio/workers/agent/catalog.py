"""Catálogo de ações do agente (ADR 0006, decisão 3): tudo o que o cérebro pode pedir, com argumentos tipados.

Cada ação tem um nome, uma categoria (ver `settings.CATEGORIES`), um nível (0 livre, 1 faz e avisa, 2 pede
aprovação), os argumentos (um modelo pydantic que recusa campo desconhecido) e a função que chama o serviço que já
existe no app. O cérebro não consegue fazer o que não está aqui: ação nova = função nova, com nível e teste.

Ações de leitura (`read=True`) devolvem dados ao cérebro, que pode pedir mais uma volta no mesmo ciclo.

O que não existe de propósito (ADR 0006, "Nunca"): criar conta, digitar senha ou cartão, mexer em pagamento,
comprar anúncio, aprovar no seu lugar uma etapa de projeto (roteiro, cenas, prévia) ou publicar sem a conferência
final. O agendamento passa pelo mesmo caminho do botão "Agendar" (conferência antes de publicar, rótulo de conteúdo
sintético e cota de envios).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from studio.db import session_scope
from studio.models import AgentFeedback, Channel, Idea, Lesson, Project, Series, YouTubeComment

READ_RESULT_MAX = 6000  # caracteres de cada leitura que voltam ao cérebro


class CatalogError(ValueError):
    """Ação desconhecida ou argumentos inválidos."""


class ActionFailed(RuntimeError):
    """A ação não pôde ser feita (o motivo vai para o diário)."""


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoArgs(Args):
    pass


@dataclass
class Ctx:
    """O que a ação recebe além dos argumentos."""

    submit: Callable[..., dict[str, Any]]
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    run_id: str | None = None
    action_id: str | None = None


@dataclass(frozen=True)
class ActionSpec:
    name: str
    label: str
    category: str
    level: int
    args: type[Args]
    fn: Callable[[Any, Ctx], dict[str, Any]]
    description: str
    read: bool = False
    creates_project: bool = False  # conta no teto de projetos novos por dia
    youtube_quota: bool = False  # gasta cota do YouTube
    estimate: Callable[[Any], float] | None = None  # custo estimado em US$ (provedores pagos)
    classify: Callable[[Any], tuple[str, int]] | None = None  # categoria e nível que dependem dos argumentos
    on_reject: Callable[[Any, str], None] | None = None  # o que fazer quando você recusa a proposta

    def parse(self, raw: Any) -> Args:
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise CatalogError(f"{self.name}: os argumentos precisam ser um objeto")
        try:
            return self.args.model_validate(raw)
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'args'}: {e['msg']}" for e in exc.errors())
            raise CatalogError(f"{self.name}: argumentos inválidos ({problems})") from exc

    def category_level(self, args: Args) -> tuple[str, int]:
        return self.classify(args) if self.classify else (self.category, self.level)

    def signature(self) -> str:
        parts = []
        for name, info in self.args.model_fields.items():
            ann = getattr(info.annotation, "__name__", None) or str(info.annotation).replace("typing.", "")
            if info.is_required():
                parts.append(f"{name}: {ann}")
            else:
                default = info.get_default(call_default_factory=True)
                parts.append(f"{name}: {ann} = {json.dumps(default, ensure_ascii=False)}")
        return f"{self.name}({', '.join(parts)})"


_ACTIONS: dict[str, ActionSpec] = {}


def action(name: str, *, label: str, category: str, level: int, args: type[Args] = NoArgs, description: str,
           **flags: Any) -> Callable[[Callable[[Any, Ctx], dict[str, Any]]], Callable[[Any, Ctx], dict[str, Any]]]:
    def decorator(fn: Callable[[Any, Ctx], dict[str, Any]]) -> Callable[[Any, Ctx], dict[str, Any]]:
        _ACTIONS[name] = ActionSpec(name=name, label=label, category=category, level=level, args=args, fn=fn,
                                    description=description, **flags)
        return fn

    return decorator


def get(name: str) -> ActionSpec:
    spec = _ACTIONS.get(name)
    if spec is None:
        raise CatalogError(f"ação desconhecida: '{name}'")
    return spec


def all_specs() -> list[ActionSpec]:
    return list(_ACTIONS.values())


def project_actions() -> tuple[str, ...]:
    return tuple(n for n, s in _ACTIONS.items() if s.creates_project)


def describe() -> list[dict[str, Any]]:
    """O catálogo para a tela e para a API."""
    return [{"name": s.name, "label": s.label, "category": s.category, "level": s.level, "read": s.read,
             "description": s.description, "signature": s.signature(), "schema": s.args.model_json_schema()}
            for s in _ACTIONS.values()]


def prompt_lines() -> str:
    """O catálogo em texto, para o pedido do cérebro."""
    lines = []
    for s in _ACTIONS.values():
        tag = "leitura" if s.read else f"nível {s.level}"
        lines.append(f"- {s.signature()} [{s.category}, {tag}]: {s.description}")
    return "\n".join(lines)


def channel_of(args: Args | dict[str, Any]) -> str | None:
    """O canal a que a ação se refere (para a autonomia por canal)."""
    data = args if isinstance(args, dict) else args.model_dump()
    if data.get("channel_id"):
        return str(data["channel_id"])
    with session_scope() as s:
        if data.get("project_id") and (p := s.get(Project, data["project_id"])) is not None:
            return p.channel_id
        if data.get("idea_id") and (i := s.get(Idea, data["idea_id"])) is not None:
            return i.channel_id
        if data.get("idea_ids"):
            first = s.get(Idea, data["idea_ids"][0])
            return first.channel_id if first is not None else None
        if data.get("series_id") and (r := s.get(Series, data["series_id"])) is not None:
            return r.channel_id
        if data.get("comment_id") and (c := s.get(YouTubeComment, data["comment_id"])) is not None:
            return c.channel_id
        if data.get("lesson_id") and (le := s.get(Lesson, data["lesson_id"])) is not None:
            scope = le.scope or ""
            return scope.split(":", 1)[1] if scope.startswith("canal:") else None
    return None


def trim(data: Any, limit: int = READ_RESULT_MAX) -> str:
    text = json.dumps(data, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 20] + "… (cortado)"


def _http_detail(exc: Exception) -> str:
    return str(getattr(exc, "detail", "") or exc)


def _channel_row(channel_id: str) -> Channel:
    with session_scope() as s:
        row = s.get(Channel, channel_id)
        if row is None:
            raise ActionFailed(f"canal não encontrado: {channel_id}")
        s.expunge(row)
        return row


def _project_row(project_id: str) -> dict[str, Any]:
    from studio.core.project import service

    try:
        return service.get_project_row(project_id)
    except service.ProjectNotFound as exc:
        raise ActionFailed(f"projeto não encontrado: {project_id}") from exc


# ------------------------------------------------------------------------------------------------------------------
# Leitura
# ------------------------------------------------------------------------------------------------------------------


class ChannelArgs(Args):
    channel_id: str = Field(min_length=1, max_length=32)


class OptionalChannelArgs(Args):
    channel_id: str | None = Field(default=None, max_length=32)


class MetricsArgs(Args):
    channel_id: str | None = Field(default=None, max_length=32)
    limite: int = Field(default=15, ge=1, le=50)


def _metrics_rows(channel_id: str | None, limit: int) -> list[dict[str, Any]]:
    from studio.workers.analytics.metrics import latest_metrics

    titles: dict[str, str] = {}
    rows = list(latest_metrics(channel_id).values())
    with session_scope() as s:
        ids = {r["project_id"] for r in rows if r.get("project_id")}
        if ids:
            titles = {p.id: p.title for p in s.query(Project).filter(Project.id.in_(ids)).all()}
    rows.sort(key=lambda r: -(r.get("views") or 0))
    keys = ("youtube_id", "project_id", "age_hours", "views", "likes", "comments", "ctr", "avg_view_s",
            "pct_watched", "subscribers_gained", "revenue_usd", "day")
    out = []
    for r in rows[:limit]:
        item = {k: r.get(k) for k in keys if r.get(k) is not None}
        if r.get("project_id") in titles:
            item["titulo"] = titles[r["project_id"]]
        out.append(item)
    return out


@action("ler_estado_canal", label="Ler o estado do canal", category="leitura", level=0, args=ChannelArgs, read=True,
        description="nicho, cadência, estoque, ideias, séries, pendências e os vídeos com mais views do canal")
def ler_estado_canal(a: ChannelArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.business import ideas
    from studio.workers.ops.pending import list_pending
    from studio.workers.ops.stock import channel_stock
    from studio.workers.series.core import list_series

    row = _channel_row(a.channel_id)
    all_ideas = ideas.list_ideas(channel_id=a.channel_id, limit=500)
    counts: dict[str, int] = {}
    for i in all_ideas:
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    best = [{"id": i["id"], "titulo": i["title"], "nota": i["score"], "status": i["status"], "formato": i["format"]}
            for i in all_ideas if i["status"] in ("nova", "aprovada")][:8]
    series = [{"id": x["id"], "nome": x["name"], "piloto": x["autopilot"], "ativa": x["active"],
               "fonte": x["source"], "temas_na_fila": len(x.get("topics") or []), "abertos": x["counts"]["open"],
               "meta": x["stock_target"], "ultima_rodada": x.get("last_run_message")}
              for x in list_series(a.channel_id)]
    return {"dados": {
        "canal": {"id": row.id, "nome": row.name, "nicho": row.niche, "persona": (row.persona or "")[:400],
                  "publico": (row.audience or "")[:300], "cadencia": row.cadence, "posts_por_dia": row.posts_per_day,
                  "estoque_minimo": row.min_stock, "formato_estoque": row.stock_format,
                  "estilo_padrao": row.default_style_id},
        "estoque": channel_stock(row, ctx.now),
        "ideias_por_status": counts,
        "melhores_ideias": best,
        "series": series,
        "pendencias": [{"id": p["id"], "texto": p["text"]} for p in list_pending(channel_id=a.channel_id)][:10],
        "videos_top": _metrics_rows(a.channel_id, 5),
    }}


@action("ler_metricas", label="Ler as métricas", category="leitura", level=0, args=MetricsArgs, read=True,
        description="última leitura de cada vídeo (views, CTR, retenção, inscritos, receita), do mais visto ao menos")
def ler_metricas(a: MetricsArgs, ctx: Ctx) -> dict[str, Any]:
    return {"dados": _metrics_rows(a.channel_id, a.limite)}


class ListIdeasArgs(Args):
    channel_id: str | None = Field(default=None, max_length=32)
    status: Literal["nova", "aprovada", "rejeitada", "em_producao", "feita", "descartada"] | None = None
    limite: int = Field(default=20, ge=1, le=60)


@action("listar_ideias", label="Listar ideias", category="leitura", level=0, args=ListIdeasArgs, read=True,
        description="ideias do banco, da nota maior para a menor")
def listar_ideias(a: ListIdeasArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.business import ideas

    rows = ideas.list_ideas(channel_id=a.channel_id, status=a.status, limit=a.limite)
    return {"dados": [{"id": i["id"], "titulo": i["title"], "angulo": (i["angle"] or "")[:200], "nota": i["score"],
                       "status": i["status"], "formato": i["format"], "origem": i["origin"],
                       "project_id": i["project_id"]} for i in rows]}


class CommentsArgs(Args):
    channel_id: str | None = Field(default=None, max_length=32)
    filtro: Literal["todos", "nao_respondidos", "perguntas", "nao_lidos"] = "perguntas"
    limite: int = Field(default=20, ge=1, le=50)


@action("ler_comentarios", label="Ler comentários", category="leitura", level=0, args=CommentsArgs, read=True,
        description="comentários dos vídeos (por padrão, as perguntas sem resposta)")
def ler_comentarios(a: CommentsArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.comments.inbox import list_comments

    data = list_comments(channel_id=a.channel_id, flt=a.filtro, limit=a.limite)
    return {"dados": {"total": data.get("total"), "contagens": data.get("counts"), "itens": [
        {"id": c["id"], "video": c.get("video_title"), "autor": c.get("author"), "texto": (c.get("text") or "")[:400],
         "curtidas": c.get("like_count"), "pergunta": c.get("is_question"), "respondido": c.get("answered"),
         "sugestao": (c.get("suggestion") or "")[:300]} for c in data.get("items", [])]}}


class RadarArgs(Args):
    top: int = Field(default=4, ge=1, le=10)


@action("ler_radar", label="Ler o radar", category="leitura", level=0, args=RadarArgs, read=True,
        description="o resumo do último radar de nichos (Modelar/Observar, mercados, vídeos fora da curva)")
def ler_radar(a: RadarArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.radar.panel import report_lines

    return {"dados": report_lines(top=a.top)}


class ProjectArgs(Args):
    project_id: str = Field(min_length=1, max_length=32)


@action("ler_projeto", label="Ler um projeto", category="leitura", level=0, args=ProjectArgs, read=True,
        description="status, portões, vídeo final por idioma, Shorts sugeridos e cortados de um projeto")
def ler_projeto(a: ProjectArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.shorts.derive import children_of

    row = _project_row(a.project_id)
    settings = row.get("settings") or {}
    last = (settings.get("last_final") or {}).get("langs") or {}
    sugg = settings.get("shorts_suggestions") or {}
    return {"dados": {
        "id": row["id"], "titulo": row["title"], "status": row["status"], "canal": row.get("channel_id"),
        "estilo": row.get("style_id"), "pai": row.get("parent_id"), "portoes": settings.get("gates"),
        "video_final": {lang: bool(isinstance(v, dict) and v.get("video")) for lang, v in last.items()},
        "shorts_sugeridos": [{"indice": n, "titulo": it.get("title"), "gancho": it.get("hook"),
                              "duracao_s": it.get("duration_s"), "motivo": it.get("reason")}
                             for n, it in enumerate(sugg.get("items") or [])],
        "shorts_cortados": [{"id": c["project_id"], "titulo": c["title"], "status": c["status"]}
                            for c in children_of(a.project_id)],
    }}


@action("ler_licoes", label="Ler as lições", category="leitura", level=0, args=OptionalChannelArgs, read=True,
        description="lições propostas e aplicadas (globais e do canal)")
def ler_licoes(a: OptionalChannelArgs, ctx: Ctx) -> dict[str, Any]:
    with session_scope() as s:
        q = s.query(Lesson).filter(Lesson.status.in_(("proposta", "aplicada")))
        rows = q.order_by(Lesson.created_at.desc()).limit(60).all()
        out = [{"id": r.id, "escopo": r.scope, "texto": r.text[:300], "status": r.status, "origem": r.origin,
                "revisar_em": r.review_at.date().isoformat() if r.review_at else None}
               for r in rows if not a.channel_id or r.scope in ("global", f"canal:{a.channel_id}")
               or not r.scope.startswith("canal:")]
    return {"dados": out[:30]}


# ------------------------------------------------------------------------------------------------------------------
# Pesquisa
# ------------------------------------------------------------------------------------------------------------------


@action("coletar_metricas", label="Coletar métricas", category="pesquisa", level=0, args=OptionalChannelArgs,
        youtube_quota=True, description="busca no YouTube as métricas novas dos vídeos publicados (job)")
def coletar_metricas(a: OptionalChannelArgs, ctx: Ctx) -> dict[str, Any]:
    job = ctx.submit("metrics_collect", {"channel_id": a.channel_id} if a.channel_id else {})
    return {"texto": "coleta de métricas na fila", "job_id": job.get("id")}


@action("rodar_radar", label="Rodar o radar", category="pesquisa", level=0, youtube_quota=True,
        description="coleta o radar de nichos no YouTube (gasta cota de busca; uma rodada por vez)")
def rodar_radar(a: NoArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.radar.collect import active_job

    running = active_job()
    if running:
        return {"texto": "o radar já está rodando", "job_id": running}
    job = ctx.submit("radar_collect", {})
    return {"texto": "radar na fila", "job_id": job.get("id")}


@action("pesquisar_videos", label="Pesquisar vídeos", category="pesquisa", level=0, args=ChannelArgs,
        youtube_quota=True,
        description="pesquisa de vídeos do canal (concorrentes, buscas, comentários) que vira ideias com nota (job)")
def pesquisar_videos(a: ChannelArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.research import service

    _channel_row(a.channel_id)
    ready = service.readiness(a.channel_id)
    if not ready["access"]["ok"] and not ready["web"]["ok"]:
        raise ActionFailed("sem acesso à YouTube Data API nem busca na web: " + ready["access"]["message"])
    with service.SUBMIT_LOCK:
        if service.active_job(a.channel_id) is not None:
            return {"texto": "já há uma pesquisa deste canal em andamento"}
        if service.next_manual_at(a.channel_id, ctx.now):
            raise ActionFailed(f"a próxima pesquisa deste canal só libera depois de {service.MANUAL_COOLDOWN_H} h "
                               "da anterior (limite de uso do plano do Claude)")
        job = ctx.submit(service.KIND, {"channel_id": a.channel_id})
    return {"texto": "pesquisa de vídeos na fila", "job_id": job.get("id")}


# ------------------------------------------------------------------------------------------------------------------
# Ideias
# ------------------------------------------------------------------------------------------------------------------


class NewIdeaArgs(Args):
    channel_id: str = Field(min_length=1, max_length=32)
    titulo: str = Field(min_length=3, max_length=300)
    angulo: str = Field(default="", max_length=2000)
    formato: Literal["", "short", "long"] = ""
    evidencia: str = Field(default="", max_length=2000)
    nota: float | None = Field(default=None, ge=0, le=10)


@action("criar_ideia", label="Criar ideia", category="ideias", level=0, args=NewIdeaArgs,
        description="cria uma ideia no banco (título repetido no canal não duplica); evidência = de onde veio")
def criar_ideia(a: NewIdeaArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.business import ideas

    try:
        row = ideas.create({"channel_id": a.channel_id, "title": a.titulo, "angle": a.angulo, "format": a.formato,
                            "evidence": a.evidencia, "score": a.nota, "origin": "agente"})
    except ideas.DuplicateIdea as exc:
        return {"texto": f"já existia: {exc.idea['title']}", "idea_id": exc.idea["id"], "duplicada": True}
    except ideas.IdeaError as exc:
        raise ActionFailed(str(exc)) from exc
    return {"texto": f"ideia criada: {row['title']}", "idea_id": row["id"]}


class ScoreArgs(Args):
    idea_id: str = Field(min_length=1, max_length=32)
    nota: float = Field(ge=0, le=10)


@action("dar_nota", label="Dar nota a uma ideia", category="ideias", level=0, args=ScoreArgs,
        description="nota de 0 a 10 (potencial de views no canal)")
def dar_nota(a: ScoreArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.business import ideas

    try:
        row = ideas.update(a.idea_id, {"score": a.nota})
    except (ideas.IdeaNotFound, ideas.IdeaError) as exc:
        raise ActionFailed(f"ideia: {exc}") from exc
    return {"texto": f"nota {a.nota:g} para {row['title']}", "idea_id": row["id"]}


class DecideIdeasArgs(Args):
    idea_ids: list[str] = Field(min_length=1, max_length=20)
    motivo: str = Field(default="", max_length=1000)


def _decide(ids: list[str], status: str, reason: str) -> dict[str, Any]:
    from studio.workers.business import ideas

    try:
        rows = ideas.decide(ids, status, reason or None)
    except (ideas.IdeaNotFound, ideas.IdeaError) as exc:
        raise ActionFailed(f"ideia: {exc}") from exc
    return {"texto": f"{len(rows)} ideia(s) {status}: " + "; ".join(r["title"] for r in rows[:5]),
            "idea_ids": [r["id"] for r in rows]}


@action("aprovar_ideia", label="Aprovar ideias", category="ideias", level=1, args=DecideIdeasArgs,
        description="aprova ideias (as séries com fonte 'ideias' e os projetos novos usam as aprovadas)")
def aprovar_ideia(a: DecideIdeasArgs, ctx: Ctx) -> dict[str, Any]:
    return _decide(a.idea_ids, "aprovada", a.motivo)


@action("descartar_ideia", label="Descartar ideias", category="ideias", level=1, args=DecideIdeasArgs,
        description="descarta ideias fracas, repetidas ou fora do nicho")
def descartar_ideia(a: DecideIdeasArgs, ctx: Ctx) -> dict[str, Any]:
    return _decide(a.idea_ids, "descartada", a.motivo)


# ------------------------------------------------------------------------------------------------------------------
# Produção
# ------------------------------------------------------------------------------------------------------------------


class IdeaArgs(Args):
    idea_id: str = Field(min_length=1, max_length=32)
    # Exploração (ADR 0006, decisão 6): o projeto testa algo novo (tema, ângulo ou formato) em vez de repetir o que
    # já funcionou. Só marca: a conta de quanto da produção foi exploração sai do diário.
    explorar: bool = False


@action("ideia_para_projeto", label="Transformar ideia em projeto", category="producao", level=1, args=IdeaArgs,
        creates_project=True,
        description="cria o projeto da ideia e começa a produção; para no primeiro portão (título/thumb ou roteiro) "
                    "esperando você; explorar=true quando o vídeo testa algo novo")
def ideia_para_projeto(a: IdeaArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.business import ideas

    try:
        out = ideas.to_project(a.idea_id)
    except (ideas.IdeaNotFound, ideas.IdeaError) as exc:
        raise ActionFailed(f"ideia: {exc}") from exc
    project = out["project"]
    job = ctx.submit("autopilot", {}, project["id"])  # sem skip_gates: para no portão e espera a sua revisão
    return {"texto": f"projeto criado: {project['title']}", "project_id": project["id"],
            "project_ids": [project["id"]], "job_id": job.get("id")}


class SeriesArgs(Args):
    series_id: str = Field(min_length=1, max_length=32)
    quantidade: int | None = Field(default=None, ge=1, le=5)
    explorar: bool = False


@action("rodar_serie", label="Rodar uma série", category="producao", level=1, args=SeriesArgs, creates_project=True,
        description="cria os próximos episódios da série (até a meta de estoque, ou a quantidade pedida); cada um "
                    "para no roteiro esperando você")
def rodar_serie(a: SeriesArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.series.core import SeriesNotFound, run_series

    try:
        out = run_series(a.series_id, manual=True, count=a.quantidade, now=ctx.now, submit=ctx.submit)
    except SeriesNotFound as exc:
        raise ActionFailed(f"série não encontrada: {a.series_id}") from exc
    if out.get("error"):
        raise ActionFailed(out["message"])
    created = out.get("created") or []
    return {"texto": out["message"], "project_ids": [c["project_id"] for c in created],
            "job_ids": [c.get("job_id") for c in created]}


@action("sugerir_shorts", label="Sugerir Shorts de um longo", category="producao", level=0, args=ProjectArgs,
        description="o LLM escolhe os melhores trechos do longo para virar Short (job; não corta nada)")
def sugerir_shorts(a: ProjectArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.shorts.derive import ShortsError, segments_overview

    row = _project_row(a.project_id)
    if row.get("parent_id"):
        raise ActionFailed("este projeto já é um Short cortado de outro vídeo")
    try:
        segments_overview(a.project_id, None)
    except ShortsError as exc:
        raise ActionFailed(exc.message) from exc
    job = ctx.submit("shorts_suggest", {}, a.project_id)
    return {"texto": f"sugestões de Shorts de {row['title']} na fila", "job_id": job.get("id")}


class CutArgs(Args):
    project_id: str = Field(min_length=1, max_length=32)
    indice: int = Field(ge=0, le=30)


@action("cortar_short", label="Cortar um Short", category="producao", level=1, args=CutArgs,
        description="corta o Short sugerido número `indice` do longo (projeto filho, sem voz nem imagem nova)")
def cortar_short(a: CutArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.shorts.derive import ShortsError, children_of, derive_short

    row = _project_row(a.project_id)
    items = ((row.get("settings") or {}).get("shorts_suggestions") or {}).get("items") or []
    if a.indice >= len(items):
        raise ActionFailed(f"não há sugestão de Short número {a.indice} (são {len(items)}); rode sugerir_shorts")
    item = items[a.indice]
    title = " ".join(str(item.get("title") or "").split())
    if any(" ".join(str(c.get("title") or "").split()) == title for c in children_of(a.project_id)):
        return {"texto": f"o Short '{title}' já foi cortado", "duplicada": True}
    try:
        out = derive_short(a.project_id, item.get("ranges") or [], title, item.get("hook") or "",
                           item.get("tipo") or "normal", (row.get("settings") or {}).get("shorts_suggestions", {})
                           .get("lang"))
    except ShortsError as exc:
        raise ActionFailed(exc.message) from exc
    return {"texto": f"Short cortado: {title}", "project_id": out["project_id"], "warnings": out.get("warnings")}


def _final_estimate(a: ProjectArgs) -> float:
    from studio.workers.pipeline.build import plan

    try:
        return float(plan(a.project_id, mode="final").get("estimated_cost_usd") or 0.0)
    except Exception:  # noqa: BLE001 - sem estimativa: o governador trata como custo desconhecido (zero)
        return 0.0


@action("renderizar_short", label="Gerar o vídeo final de um Short cortado", category="producao", level=1,
        args=ProjectArgs, estimate=_final_estimate,
        description="gera o vídeo final de um Short cortado de um longo (o longo já foi revisado por você)")
def renderizar_short(a: ProjectArgs, ctx: Ctx) -> dict[str, Any]:
    row = _project_row(a.project_id)
    if not row.get("parent_id"):
        raise ActionFailed("só Shorts cortados de um longo: o vídeo final de um projeto passa pela sua revisão")
    job = ctx.submit("render", {}, a.project_id)
    return {"texto": f"vídeo final de {row['title']} na fila", "job_id": job.get("id")}


@action("gerar_previa", label="Gerar a prévia", category="producao", level=1, args=ProjectArgs,
        description="gera imagens e rascunho de um projeto com roteiro e cenas já aprovados por você")
def gerar_previa(a: ProjectArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.core.project import service

    row = _project_row(a.project_id)
    doc = service.get_doc(a.project_id)
    if not (doc.script_approved and doc.storyboard_approved):
        raise ActionFailed("o roteiro e as cenas ainda não foram aprovados por você")
    if (row.get("settings") or {}).get("last_preview"):
        return {"texto": "a prévia já existe", "duplicada": True}
    job = ctx.submit("preview", {}, a.project_id)
    return {"texto": f"prévia de {row['title']} na fila", "job_id": job.get("id")}


# ------------------------------------------------------------------------------------------------------------------
# Aprendizado
# ------------------------------------------------------------------------------------------------------------------


class LessonArgs(Args):
    escopo: str = Field(default="global", max_length=120)
    texto: str = Field(min_length=3, max_length=2000)
    evidencia: str = Field(min_length=3, max_length=2000)
    confianca: float | None = Field(default=None, ge=0, le=1)
    n_evidencias: int | None = Field(default=None, ge=0, le=10_000)


@action("propor_licao", label="Propor lição", category="aprendizado", level=0, args=LessonArgs,
        description="propõe uma lição com evidência numérica (escopo: global, canal:<id>, estilo:<id>, "
                    "formato:short ou formato:long); você aplica ou descarta em Desempenho")
def propor_licao(a: LessonArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.api.routes_analytics import LessonBody, create_lesson

    try:
        row = create_lesson(LessonBody(scope=a.escopo, text=a.texto, evidence=a.evidencia, origin="agente"))
    except ValidationError as exc:
        raise ActionFailed(f"lição: {exc.errors()[0]['msg']}") from exc
    except Exception as exc:
        raise ActionFailed(_http_detail(exc)) from exc
    if a.confianca is not None or a.n_evidencias is not None:
        with session_scope() as s:
            lesson = s.get(Lesson, row["id"])
            if lesson is not None:
                lesson.confidence = a.confianca
                lesson.n_evidence = a.n_evidencias or 0
    return {"texto": f"lição proposta: {row['text'][:120]}", "lesson_id": row["id"]}


class ExperimentArgs(Args):
    channel_id: str = Field(min_length=1, max_length=32)
    hipotese: str = Field(min_length=3, max_length=2000)
    variavel: Literal["formato", "tipo", "faixa_duracao", "faixa_nota", "hora", "dia", "origem", "estilo", "versao"]
    variantes: list[str] = Field(min_length=2, max_length=6)
    metrica: Literal["views", "views_dia", "ctr", "retencao", "avd_s", "likes"] = "views"


@action("abrir_experimento", label="Abrir experimento", category="aprendizado", level=1, args=ExperimentArgs,
        description="abre um experimento A/B no canal (regra: 3+ vídeos por variante e vantagem de 1,3x)")
def abrir_experimento(a: ExperimentArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.api.routes_analytics import ExperimentBody, create_experiment

    try:
        row = create_experiment(ExperimentBody(channel_id=a.channel_id, hypothesis=a.hipotese, variable=a.variavel,
                                               variants=a.variantes, metric=a.metrica))
    except ValidationError as exc:
        raise ActionFailed(f"experimento: {exc.errors()[0]['msg']}") from exc
    except Exception as exc:
        raise ActionFailed(_http_detail(exc)) from exc
    return {"texto": f"experimento aberto: {row['hypothesis'][:120]}", "experiment_id": row["id"]}


def open_experiments(channel_id: str | None = None) -> list[dict[str, Any]]:
    """Experimentos abertos com a leitura de cada um (vencedor só com 3+ vídeos por variante e vantagem de 1,3x)."""
    from studio.models import Experiment
    from studio.workers.analytics import experiments as ex

    with session_scope() as s:
        q = s.query(Experiment).filter(Experiment.status == "aberto")
        if channel_id:
            q = q.filter(Experiment.channel_id == channel_id)
        rows = [ex.experiment_dict(r) for r in q.order_by(Experiment.created_at).limit(20).all()]
    out = []
    for e in rows:
        ev = ex.evaluate(e)
        out.append({"id": e["id"], "canal": e.get("channel_id"), "hipotese": e.get("hypothesis"),
                    "variavel": e.get("variable"), "variantes": e.get("variants"), "metrica": e.get("metric"),
                    "leitura": ev["text"], "vencedor": ev["winner"],
                    "maduro": all(g["n"] >= ex.MIN_POR_VARIANTE for g in ev["variants"]) and bool(ev["variants"])})
    return out


@action("ler_experimentos", label="Ler os experimentos", category="leitura", level=0, args=OptionalChannelArgs,
        read=True, description="experimentos abertos, com a leitura de cada um e se já estão maduros")
def ler_experimentos(a: OptionalChannelArgs, ctx: Ctx) -> dict[str, Any]:
    return {"dados": open_experiments(a.channel_id)}


class CloseExperimentArgs(Args):
    experiment_id: str = Field(min_length=1, max_length=32)
    resultado: str = Field(min_length=3, max_length=2000)
    aprendizado: str = Field(min_length=3, max_length=2000)
    salvar_licao: bool = True


@action("fechar_experimento", label="Fechar um experimento", category="aprendizado", level=1,
        args=CloseExperimentArgs,
        description="fecha um experimento maduro (3+ vídeos por variante) com o resultado e o aprendizado; "
                    "salvar_licao=true propõe a lição (origem experimento)")
def fechar_experimento(a: CloseExperimentArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.api.routes_analytics import CloseBody, close_experiment

    mature = {e["id"]: e for e in open_experiments()}
    if a.experiment_id not in mature:
        raise ActionFailed("experimento não está aberto (ou não existe)")
    if not mature[a.experiment_id]["maduro"]:
        raise ActionFailed(f"ainda cedo para fechar: {mature[a.experiment_id]['leitura']}")
    try:
        row = close_experiment(a.experiment_id, CloseBody(result=a.resultado, learning=a.aprendizado,
                                                          save_lesson=a.salvar_licao))
    except Exception as exc:
        raise ActionFailed(_http_detail(exc)) from exc
    return {"texto": f"experimento fechado: {row['hypothesis'][:100]}", "experiment_id": row["id"]}


class ApplyLessonArgs(Args):
    lesson_id: str = Field(min_length=1, max_length=32)
    onde: str = Field(default="", max_length=500)


def _lesson_class(a: ApplyLessonArgs) -> tuple[str, int]:
    """Lição de experimento com escopo de canal ou formato: aprendizado (nível 1). O resto é estratégia (nível 2)."""
    with session_scope() as s:
        row = s.get(Lesson, a.lesson_id)
        if row is not None and row.origin == "experimento" and (row.scope or "").startswith(("canal:", "formato:")):
            return "aprendizado", 1
    return "estrategia", 2


@action("aplicar_licao", label="Aplicar lição", category="aprendizado", level=1, args=ApplyLessonArgs,
        classify=_lesson_class,
        description="aplica uma lição proposta (as aplicadas entram no pedido do roteiro); lição que não veio de "
                    "experimento pede a sua aprovação")
def aplicar_licao(a: ApplyLessonArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.api.routes_analytics import DecideBody, decide_lesson

    try:
        row = decide_lesson(a.lesson_id, DecideBody(status="aplicada", applied_where=a.onde or "roteiro"))
    except Exception as exc:
        raise ActionFailed(_http_detail(exc)) from exc
    return {"texto": f"lição aplicada: {row['text'][:120]}", "lesson_id": row["id"]}


class PreferenceArgs(Args):
    texto: str = Field(min_length=3, max_length=1000)
    channel_id: str | None = Field(default=None, max_length=32)


@action("anotar_preferencia", label="Anotar uma preferência sua", category="aprendizado", level=0,
        args=PreferenceArgs,
        description="guarda algo que você ensinou na conversa (ex.: 'nunca use a palavra insano')")
def anotar_preferencia(a: PreferenceArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.ids import new_id
    from studio.workers.agent import memory

    with session_scope() as s:
        row = AgentFeedback(id=new_id("fbk"), action_id=ctx.action_id, kind="ensinou", category="aprendizado",
                            action_kind="anotar_preferencia", channel_id=a.channel_id, after={"texto": a.texto},
                            reason=a.texto)
        s.add(row)
        feedback_id = row.id
    try:
        mem = memory.remember("preferencia", a.texto, scope=memory.scope_for(a.channel_id), origin="voce",
                              evidence="você ensinou na conversa", feedback_ids=[feedback_id], now=ctx.now)
    except memory.AgentMemoryError as exc:
        raise ActionFailed(f"preferência: {exc}") from exc
    return {"texto": f"anotado: {a.texto[:120]}", "feedback_id": feedback_id, "memory_id": mem["id"]}


class ChannelProposalArgs(Args):
    nicho: str = Field(min_length=2, max_length=200)
    referencias: list[str] = Field(default_factory=list, max_length=8)  # ids de canal do radar
    observacao: str = Field(default="", max_length=2000)


@action("propor_canal", label="Propor um canal novo", category="pesquisa", level=0, args=ChannelProposalArgs,
        description="monta (job) a proposta de um canal novo para um nicho: público, persona, nomes, estilo, 30 "
                    "ideias, plano de 90 dias, meta, dinheiro e riscos; referencias = ids de canais do radar. Só com "
                    "evidência (radar) ou pedido seu; a montagem do canal sempre espera você")
def propor_canal(a: ChannelProposalArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import channels

    try:
        out = channels.start(a.nicho, note=a.observacao, radar_ids=a.referencias, submit=ctx.submit, now=ctx.now)
    except channels.ChannelError as exc:
        raise ActionFailed(str(exc)) from exc
    if out.get("duplicate"):
        return {"texto": f"já há proposta aberta para {out['niche']}", "proposal_id": out["id"], "duplicada": True}
    return {"texto": f"proposta de canal em preparo: {out['niche']}", "proposal_id": out["id"],
            "job_id": out["job_id"]}


class AssembleArgs(Args):
    proposal_id: str = Field(min_length=1, max_length=32)
    nome: str = Field(min_length=2, max_length=200)


def _assemble_rejected(args: Any, reason: str) -> None:
    from studio.workers.agent import channels

    channels.mark_rejected(args.proposal_id, reason)


@action("montar_canal", label="Montar o canal novo no app", category="canais", level=2, args=AssembleArgs,
        on_reject=_assemble_rejected,
        description="monta no app o canal de uma proposta pronta (canal, ideias, série inicial, meta, horários e as "
                    "pendências de criar a conta no YouTube e o banner); nunca cria conta")
def montar_canal(a: AssembleArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import channels

    try:
        return channels.assemble(a.proposal_id, a.nome, now=ctx.now)
    except channels.ChannelError as exc:
        raise ActionFailed(str(exc)) from exc
    except Exception as exc:
        raise ActionFailed(_http_detail(exc)) from exc


class ReviewChannelArgs(Args):
    channel_id: str = Field(min_length=1, max_length=32)
    decisao: Literal["pausar", "pivotar", "continuar"]
    motivo: str = Field(min_length=3, max_length=2000)
    novo_nicho: str = Field(default="", max_length=200)


@action("revisar_canal", label="Pausar, pivotar ou continuar um canal", category="canais", level=2,
        args=ReviewChannelArgs,
        description="canal abaixo do piso da meta no ponto de checagem: pausar (para a produção do agente), pivotar "
                    "(novo_nicho) ou continuar mais 30 dias")
def revisar_canal(a: ReviewChannelArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import channels

    try:
        return channels.review(a.channel_id, a.decisao, a.motivo, a.novo_nicho, now=ctx.now)
    except channels.ChannelError as exc:
        raise ActionFailed(str(exc)) from exc


class GoalArgs(Args):
    channel_id: str = Field(min_length=1, max_length=32)
    tipo_meta: Literal["views", "inscritos", "videos", "receita"]
    alvo: float = Field(gt=0)
    piso: float = Field(ge=0)
    descricao: str = Field(default="", max_length=400)


@action("definir_meta", label="Definir a meta do canal", category="estrategia", level=2, args=GoalArgs,
        description="meta de 90 dias do canal (alvo) com o piso de tração aos 60 dias; troca a meta ativa")
def definir_meta(a: GoalArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import channels

    try:
        goal = channels.create_goal(a.channel_id, {"tipo": a.tipo_meta, "alvo": a.alvo, "piso": a.piso,
                                                   "descricao": a.descricao}, now=ctx.now)
    except channels.ChannelError as exc:
        raise ActionFailed(str(exc)) from exc
    except Exception as exc:
        raise ActionFailed(_http_detail(exc)) from exc
    return {"texto": f"meta: {a.alvo:g} {channels.GOAL_KINDS[a.tipo_meta]} em 90 dias (piso {a.piso:g})",
            "goal_id": goal["id"], "channel_id": a.channel_id}


@action("ler_produtos", label="Ler os info produtos", category="leitura", level=0, args=OptionalChannelArgs,
        read=True, description="info produtos (status, validação, vendas, receita, reembolso) e os sinais de demanda "
                               "do canal (perguntas repetidas nos comentários, retenção alta, ideias com nota alta)")
def ler_produtos(a: OptionalChannelArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import products

    rows = products.list_products(a.channel_id, limit=20)
    return {"dados": {"produtos": [{k: r[k] for k in ("id", "channel_id", "name", "status", "format", "price_brl",
                                                       "stats")} for r in rows],
                      "sinais": products.signals(a.channel_id, now=ctx.now)}}


class ProductProposalArgs(Args):
    channel_id: str = Field(min_length=1, max_length=32)
    tema: str = Field(default="", max_length=300)
    observacao: str = Field(default="", max_length=2000)


@action("propor_produto", label="Propor um info produto", category="pesquisa", level=0, args=ProductProposalArgs,
        description="monta (job) a hipótese de um info produto para o canal a partir dos sinais de demanda: público, "
                    "dor, promessa honesta, formato, preço, conteúdo e o plano de validação. Só com sinal de demanda "
                    "ou pedido dele; preço, página e lançamento sempre esperam a aprovação dele")
def propor_produto(a: ProductProposalArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import products

    try:
        out = products.start(a.channel_id, theme=a.tema, note=a.observacao, submit=ctx.submit, now=ctx.now)
    except products.ProductError as exc:
        raise ActionFailed(str(exc)) from exc
    if out.get("duplicate"):
        return {"texto": f"já há produto em andamento sobre {out['theme']}", "product_id": out["id"],
                "duplicado": True}
    return {"texto": f"hipótese de produto em preparo{': ' + out['theme'] if out['theme'] else ''}",
            "product_id": out["id"], "job_id": out["job_id"]}


class ValidateProductArgs(Args):
    product_id: str = Field(min_length=1, max_length=32)
    preco_brl: float = Field(ge=9, le=5000)


def _product_rejected(args: Any, reason: str) -> None:
    from studio.workers.agent import products

    products.discard(args.product_id, f"você recusou a hipótese{': ' + reason if reason else ''}")


@action("validar_produto", label="Validar o info produto (preço e lista de espera)", category="produtos", level=2,
        args=ValidateProductArgs, on_reject=_product_rejected,
        description="aprova a hipótese e o preço e abre a validação: um vídeo com chamada para a lista de espera e a "
                    "meta de inscritos; recusar descarta a hipótese")
def validar_produto(a: ValidateProductArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import products

    try:
        return products.validate(a.product_id, a.preco_brl, now=ctx.now)
    except products.ProductError as exc:
        raise ActionFailed(str(exc)) from exc
    except Exception as exc:
        raise ActionFailed(_http_detail(exc)) from exc


class ProductArgs(Args):
    product_id: str = Field(min_length=1, max_length=32)


@action("produzir_produto", label="Produzir o info produto", category="produtos", level=2, args=ProductArgs,
        description="escreve (job) a página de vendas, os e-mails, a divulgação e o roteiro do conteúdo; depois da "
                    "validação passar (ou a pedido dele)")
def produzir_produto(a: ProductArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import products

    try:
        return products.produce(a.product_id, submit=ctx.submit, now=ctx.now)
    except products.ProductError as exc:
        raise ActionFailed(str(exc)) from exc


@action("lancar_produto", label="Pôr o info produto à venda", category="produtos", level=2, args=ProductArgs,
        description="com a página aprovada e o link do checkout colado por ele: o produto fica à venda, entra nas "
                    "frentes de dinheiro do canal e ganha os links por vídeo")
def lancar_produto(a: ProductArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import products

    try:
        return products.launch(a.product_id, now=ctx.now)
    except products.ProductError as exc:
        raise ActionFailed(str(exc)) from exc


class DiscardProductArgs(Args):
    product_id: str = Field(min_length=1, max_length=32)
    motivo: str = Field(min_length=3, max_length=2000)


@action("descartar_produto", label="Descartar o info produto", category="produtos", level=2, args=DiscardProductArgs,
        description="validação que não passou ou produto que não vende: descarta e guarda o motivo")
def descartar_produto(a: DiscardProductArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import products

    try:
        return products.discard(a.product_id, a.motivo, now=ctx.now)
    except products.ProductError as exc:
        raise ActionFailed(str(exc)) from exc


class MemoryArgs(Args):
    # "tipo" e "motivo" são do item do cérebro (o nome da ação e o porquê): aqui o campo tem outro nome.
    tipo_memoria: Literal["preferencia", "estrategia", "fato"]
    texto: str = Field(min_length=3, max_length=1000)
    channel_id: str | None = Field(default=None, max_length=32)
    evidencia: str = Field(default="", max_length=2000)
    feedback_ids: list[str] = Field(default_factory=list, max_length=30)


@action("guardar_memoria", label="Guardar na memória", category="aprendizado", level=0, args=MemoryArgs,
        description="guarda uma preferência sua tirada das suas decisões (cite os feedback_ids: com 3 ela passa a "
                    "valer), a estratégia do canal ou um fato confirmado; sem channel_id vale para todos")
def guardar_memoria(a: MemoryArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import memory

    ids: list[str] = []
    if a.feedback_ids:
        with session_scope() as s:
            found = {f.id for f in s.query(AgentFeedback).filter(AgentFeedback.id.in_(a.feedback_ids)).all()}
        ids = [f for f in a.feedback_ids if f in found]
    if a.tipo_memoria == "preferencia" and not ids:
        raise ActionFailed("preferência sem decisão sua que a sustente: cite os feedback_ids (ou peça para você "
                           "ensinar na conversa)")
    try:
        mem = memory.remember(a.tipo_memoria, a.texto, scope=memory.scope_for(a.channel_id),
                              origin="reflexao" if a.tipo_memoria == "preferencia" else "agente",
                              evidence=a.evidencia,
                              feedback_ids=ids, now=ctx.now)
    except memory.AgentMemoryError as exc:
        raise ActionFailed(f"memória: {exc}") from exc
    state = "valendo" if mem["status"] == "ativa" else f"candidata ({mem['signals']} de {memory.ACTIVE_SIGNALS} sinais)"
    return {"texto": f"{memory.KINDS[a.tipo_memoria].lower()} guardada, {state}: {a.texto[:100]}",
            "memory_id": mem["id"]}


class ForgetArgs(Args):
    memory_id: str = Field(min_length=1, max_length=32)
    motivo: str = Field(min_length=3, max_length=1000)


def _forget_class(a: ForgetArgs) -> tuple[str, int]:
    """O que você ensinou só sai com a sua aprovação; o resto o agente revê sozinho (faz e avisa)."""
    from studio.models import AgentMemory

    with session_scope() as s:
        row = s.get(AgentMemory, a.memory_id)
        if row is not None and row.origin == "voce":
            return "estrategia", 2
    return "aprendizado", 1


@action("esquecer_memoria", label="Esquecer uma memória", category="aprendizado", level=1, args=ForgetArgs,
        classify=_forget_class,
        description="tira da memória o que deixou de valer (o que você ensinou pede a sua aprovação)")
def esquecer_memoria(a: ForgetArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import memory

    try:
        mem = memory.set_status(a.memory_id, "descartada", a.motivo, now=ctx.now)
    except LookupError as exc:
        raise ActionFailed(f"memória não encontrada: {a.memory_id}") from exc
    return {"texto": f"esqueci: {mem['text'][:100]}", "memory_id": mem["id"]}


class ReviewLessonArgs(Args):
    lesson_id: str = Field(min_length=1, max_length=32)
    manter: bool
    motivo: str = Field(min_length=3, max_length=2000)


def _review_class(a: ReviewLessonArgs) -> tuple[str, int]:
    if a.manter:
        return "aprendizado", 0
    return _lesson_class(ApplyLessonArgs(lesson_id=a.lesson_id))


@action("revisar_licao", label="Revisar uma lição", category="aprendizado", level=1, args=ReviewLessonArgs,
        classify=_review_class,
        description="lição aplicada com a revisão vencida: manter (revisa de novo em 60 dias) ou retirar dos "
                    "próximos roteiros, com o motivo tirado dos números (retirar lição sua pede a sua aprovação)")
def revisar_licao(a: ReviewLessonArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import learning

    try:
        row = learning.review_lesson(a.lesson_id, a.manter, a.motivo, now=ctx.now)
    except LookupError as exc:
        raise ActionFailed(f"lição não encontrada: {a.lesson_id}") from exc
    except ValueError as exc:
        raise ActionFailed(str(exc)) from exc
    verb = "mantida" if a.manter else "retirada"
    return {"texto": f"lição {verb}: {row['text'][:100]}", "lesson_id": row["id"]}


# ------------------------------------------------------------------------------------------------------------------
# Conversa e pendências
# ------------------------------------------------------------------------------------------------------------------


class PendingArgs(Args):
    texto: str = Field(min_length=3, max_length=500)
    onde: str = Field(default="", max_length=200)
    channel_id: str | None = Field(default=None, max_length=32)


@action("criar_pendencia", label="Criar pendência", category="comunicacao", level=0, args=PendingArgs,
        description="cria uma pendência para você na página Hoje (onde = caminho da tela, ex.: /canais)")
def criar_pendencia(a: PendingArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.ops.pending import create_pending

    try:
        row = create_pending(a.texto, a.onde, a.channel_id, kind="agente")
    except (ValueError, LookupError) as exc:
        raise ActionFailed(str(exc)) from exc
    return {"texto": f"pendência criada: {row['text'][:120]}", "pending_id": row["id"]}


class TextArgs(Args):
    texto: str = Field(min_length=1, max_length=2000)


@action("avisar_voce", label="Avisar você", category="comunicacao", level=0, args=TextArgs,
        description="manda um aviso na conversa")
def avisar_voce(a: TextArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import chat

    msg = chat.post_agent(a.texto, run_id=ctx.run_id, refs={"aviso": True})
    return {"texto": "aviso enviado", "message_id": msg["id"]}


@action("perguntar", label="Perguntar a você", category="comunicacao", level=0, args=TextArgs,
        description="faz uma pergunta na conversa (use quando faltar uma decisão sua)")
def perguntar(a: TextArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import chat

    msg = chat.post_agent(a.texto, run_id=ctx.run_id, refs={"pergunta": True})
    return {"texto": "pergunta enviada", "message_id": msg["id"]}


# ------------------------------------------------------------------------------------------------------------------
# Público, dinheiro e estratégia (nível 2: sempre pedem a sua aprovação)
# ------------------------------------------------------------------------------------------------------------------


class PublishArgs(Args):
    project_id: str = Field(min_length=1, max_length=32)
    idioma: str | None = Field(default=None, max_length=10)


@action("agendar_publicacao", label="Agendar no YouTube", category="publicacao", level=2, args=PublishArgs,
        youtube_quota=True,
        description="agenda o vídeo final no próximo horário livre do canal (passa pela conferência antes de "
                    "publicar e pelo rótulo de conteúdo sintético, como o botão Agendar)")
def agendar_publicacao(a: PublishArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.publish.schedule import plan_youtube_batch, ready_for_youtube

    ready = [r for r in ready_for_youtube() if r["project_id"] == a.project_id]
    if a.idioma:
        ready = [r for r in ready if r["lang"] == a.idioma]
    if not ready:
        raise ActionFailed("sem vídeo final novo para enviar (ou já está na fila ou foi enviado)")
    out = plan_youtube_batch([{"project_id": a.project_id, "lang": ready[0]["lang"]}], ctx.submit)[0]
    if out.get("error"):
        raise ActionFailed(out["error"])
    try:  # no fuso do canal, como na agenda
        when = datetime.fromisoformat(str(out["publish_at"]).replace("Z", "+00:00")).strftime("%d/%m/%Y às %H:%M")
    except ValueError:
        when = str(out["publish_at"])
    return {"texto": f"{out.get('title') or a.project_id} agendado para {when}",
            "job_id": out.get("job_id"), "publish_at": out["publish_at"]}


@action("conferir_video", label="Conferir o vídeo final", category="producao", level=1, args=PublishArgs,
        description="roda a conferência do vídeo final (volume, tela preta, textos perto do corte, novidade frente "
                    "aos últimos vídeos do canal); a publicação automática do canal só sai com ela feita e limpa")
def conferir_video(a: PublishArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.publish.schedule import ready_for_youtube

    ready = [r for r in ready_for_youtube() if r["project_id"] == a.project_id and (not a.idioma or r["lang"] == a.idioma)]
    if not ready:
        raise ActionFailed("sem vídeo final novo para conferir (ou já foi enviado)")
    job = ctx.submit("final_check", {"lang": ready[0]["lang"]}, a.project_id)
    return {"texto": f"conferência do vídeo final de {ready[0]['title']} na fila", "job_id": job.get("id")}


class AutonomyArgs(Args):
    channel_id: str = Field(min_length=1, max_length=32)
    categoria: str = Field(min_length=1, max_length=30)
    modo: Literal["livre", "avisar"] = "avisar"
    formatos: list[Literal["short", "long"]] = Field(default_factory=lambda: ["short"], min_length=1, max_length=2)
    por_dia: int = Field(default=1, ge=1, le=10)
    aceitar_avisos: bool = False

    @field_validator("categoria")
    @classmethod
    def _category(cls, value: str) -> str:
        from studio.workers.agent import settings

        if value not in settings.CATEGORIES:
            raise ValueError(f"categoria desconhecida: '{value}'")
        if value != "publicacao" and value in settings.FLOOR:
            raise ValueError(f"'{settings.CATEGORIES[value]}' sempre pede a sua aprovação")
        return value


@action("liberar_autonomia", label="Liberar mais autonomia", category="autonomia", level=2, args=AutonomyArgs,
        description="pede para você liberar mais autonomia num canal, com os seus dados (aprovações seguidas sem "
                    "mudança): ligar a publicação automática (categoria publicacao, com formatos short/long, por_dia "
                    "e aceitar_avisos) ou passar uma categoria que pede aprovação para modo 'avisar'")
def liberar_autonomia(a: AutonomyArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.agent import autonomy, settings

    with session_scope() as s:
        row = s.get(Channel, a.channel_id)
        if row is None:
            raise ActionFailed(f"canal não encontrado: {a.channel_id}")
        name = row.name
    if a.categoria == "publicacao":
        autonomy.set_publish_rule(a.channel_id, ligada=True, formatos=list(a.formatos), por_dia=a.por_dia,
                                  aceitar_avisos=a.aceitar_avisos, origem="você aprovou o pedido do agente",
                                  now=ctx.now)
        what = " e ".join(settings.PUBLISH_FORMATS[f] for f in a.formatos)
        return {"texto": f"publicação automática ligada em {name}: {what}, até {a.por_dia} por dia",
                "channel_id": a.channel_id}
    try:
        settings.set_category_mode(a.categoria, a.modo, a.channel_id)
    except settings.SettingsError as exc:
        raise ActionFailed(str(exc)) from exc
    return {"texto": f"{settings.CATEGORIES[a.categoria]} em {name}: {settings.MODES[a.modo].lower()}",
            "channel_id": a.channel_id}


class ReplyArgs(Args):
    comment_id: str = Field(min_length=1, max_length=64)
    texto: str = Field(min_length=1, max_length=2000)


@action("responder_comentario", label="Responder comentário", category="comentarios", level=2, args=ReplyArgs,
        youtube_quota=True, description="responde um comentário no YouTube com o texto dado")
def responder_comentario(a: ReplyArgs, ctx: Ctx) -> dict[str, Any]:
    from studio.workers.comments.inbox import reply

    try:
        row = reply(a.comment_id, a.texto)
    except KeyError as exc:
        raise ActionFailed(f"comentário não encontrado: {a.comment_id}") from exc
    except ValueError as exc:
        raise ActionFailed(str(exc)) from exc
    return {"texto": f"resposta enviada em {row.get('video_title') or 'vídeo'}", "comment_id": a.comment_id}


class StrategyArgs(Args):
    channel_id: str = Field(min_length=1, max_length=32)
    nicho: str | None = Field(default=None, max_length=200)
    persona: str | None = Field(default=None, max_length=4000)
    publico: str | None = Field(default=None, max_length=2000)
    cadencia: str | None = Field(default=None, max_length=200)
    posts_por_dia: int | None = Field(default=None, ge=0, le=20)
    estoque_minimo: int | None = Field(default=None, ge=0, le=60)
    formato_estoque: Literal["short", "long", "any"] | None = None


STRATEGY_FIELDS = {"nicho": "niche", "persona": "persona", "publico": "audience", "cadencia": "cadence",
                   "posts_por_dia": "posts_per_day", "estoque_minimo": "min_stock", "formato_estoque": "stock_format"}


@action("mudar_estrategia", label="Mudar a estratégia do canal", category="estrategia", level=2, args=StrategyArgs,
        description="muda nicho, persona, público, cadência, posts por dia ou estoque mínimo do canal")
def mudar_estrategia(a: StrategyArgs, ctx: Ctx) -> dict[str, Any]:
    changes = {col: getattr(a, key) for key, col in STRATEGY_FIELDS.items() if getattr(a, key) is not None}
    if not changes:
        raise ActionFailed("nada para mudar")
    with session_scope() as s:
        row = s.get(Channel, a.channel_id)
        if row is None:
            raise ActionFailed(f"canal não encontrado: {a.channel_id}")
        before = {col: getattr(row, col) for col in changes}
        for col, value in changes.items():
            setattr(row, col, value)
        name = row.name
    return {"texto": f"estratégia de {name} mudou: " + ", ".join(changes), "antes": before, "depois": changes}
