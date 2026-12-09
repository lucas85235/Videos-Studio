"""Tabelas do banco. O documento de projeto e os estilos ficam em JSON."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from studio.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Data/hora guardada sempre em UTC e devolvida com fuso UTC.

    O SQLite não guarda fuso: sem isto, 18:00-03:00 voltaria como 18:00 "sem fuso" (3 h de erro) e a
    interface leria horários sem fuso como hora local. Valores sem fuso são tratados como UTC.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    niche: Mapped[str] = mapped_column(String(200), default="")
    persona: Mapped[str] = mapped_column(Text, default="")
    languages: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["pt-BR"])
    default_style_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    style_bible: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # Gestão do canal (campos que vinham do canal.toml). Todos com padrão simples para as linhas antigas.
    audience: Mapped[str] = mapped_column(Text, default="")  # público do canal
    cadence: Mapped[str] = mapped_column(Text, default="")  # cadência em texto livre
    posts_per_day: Mapped[int] = mapped_column(Integer, default=0)  # 0 = sem meta
    min_stock: Mapped[int] = mapped_column(Integer, default=0)  # 0 = sem alerta de estoque
    stock_format: Mapped[str] = mapped_column(String(10), default="short")  # short | long | any
    short_hashtag: Mapped[str] = mapped_column(String(60), default="")  # hashtag no fim do título dos Shorts
    credits_per_char: Mapped[float] = mapped_column(Float, default=0.0)  # 0 = sem estimativa de créditos
    credit_price_usd: Mapped[float] = mapped_column(Float, default=0.0)  # 0 = mostra só créditos
    voice_defaults: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # {"final": {"provider", "voice"}}


class Style(Base):
    """Estilos do usuário. Os presets vêm de arquivos YAML e não ficam aqui."""

    __tablename__ = "styles"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    parent_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    channel_id: Mapped[str | None] = mapped_column(ForeignKey("channels.id", ondelete="SET NULL"), nullable=True)
    style_id: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(40), default="draft")
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
    # Projeto longo de onde este Short foi cortado (sem FK: o ALTER TABLE do SQLite fica simples).
    parent_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)


class ProjectVersion(Base):
    """Cada alteração no documento do projeto vira um commit (permite desfazer e comparar)."""

    __tablename__ = "project_versions"
    __table_args__ = (UniqueConstraint("project_id", "number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    parent_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    doc: Mapped[dict[str, Any]] = mapped_column(JSON)
    message: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(40), default="user")
    branch: Mapped[str] = mapped_column(String(20), default="main")
    """Ramo da versão: "main" (principal, a versão A) ou o nome de um ramo A/B ("b", "c"...)."""
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ProjectBranch(Base):
    """Ramo A/B de um projeto ("versão B do gancho"): uma linha de versões ao lado da principal.

    A principal não tem linha aqui (a cabeça dela é `Project.current_version`). O ramo guarda a própria cabeça e os
    últimos resultados da prévia e do vídeo final, que ficam em `outputs/<projeto>/ramos/<nome>/<idioma>`.
    """

    __tablename__ = "project_branches"
    __table_args__ = (UniqueConstraint("project_id", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(20))
    letter: Mapped[str] = mapped_column(String(4))
    note: Mapped[str] = mapped_column(Text, default="")
    base_number: Mapped[int] = mapped_column(Integer)
    head_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="aberto")
    """aberto | mesclado | promovido | descartado"""
    last_preview: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    last_final: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    experiment_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class Artifact(Base):
    """Artefato gerado (narração, imagem, bloco de render...), endereçado pelo hash das entradas."""

    __tablename__ = "artifacts"
    __table_args__ = (UniqueConstraint("kind", "input_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    input_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    output: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    provider: Mapped[str | None] = mapped_column(String(60), nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
    # Último uso (gravado ou reaproveitado num build): ordem da limpeza por limite de espaço (LRU).
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class CostEntry(Base):
    __tablename__ = "cost_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(40))
    units: Mapped[float] = mapped_column(Float, default=0.0)
    unit_name: Mapped[str] = mapped_column(String(40), default="")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ProviderCredential(Base):
    __tablename__ = "provider_credentials"

    provider: Mapped[str] = mapped_column(String(60), primary_key=True)
    secret: Mapped[str] = mapped_column(Text)
    """JSON criptografado (Fernet) com os campos da credencial."""
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class ProviderUsage(Base):
    __tablename__ = "provider_usage"
    __table_args__ = (UniqueConstraint("provider", "day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(60))
    day: Mapped[str] = mapped_column(String(10))
    calls: Mapped[int] = mapped_column(Integer, default=0)
    units: Mapped[float] = mapped_column(Float, default=0.0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    quota_exhausted: Mapped[bool] = mapped_column(default=False)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class Publication(Base):
    __tablename__ = "publications"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(30))
    language: Mapped[str] = mapped_column(String(10))
    driver: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(30), default="draft")
    scheduled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    package_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


# --------------------------------------------------------------------------------------------
# Gestão de canal (ADR 0002): métricas, experimentos, lições, pendências, ideias e dinheiro
# --------------------------------------------------------------------------------------------


class VideoMetric(Base):
    """Números de um vídeo do YouTube num dia (uma linha por vídeo por dia). Origem: tabela `metricas`."""

    __tablename__ = "video_metrics"
    __table_args__ = (UniqueConstraint("youtube_id", "day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    youtube_id: Mapped[str] = mapped_column(String(32), index=True)
    day: Mapped[str] = mapped_column(String(10))  # AAAA-MM-DD
    publication_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    channel_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    age_hours: Mapped[float | None] = mapped_column(Float, nullable=True)  # horas desde que foi ao ar
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    likes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    impressions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ctr: Mapped[float | None] = mapped_column(Float, nullable=True)  # % 0-100
    avg_view_s: Mapped[float | None] = mapped_column(Float, nullable=True)  # duração média vista (s)
    pct_watched: Mapped[float | None] = mapped_column(Float, nullable=True)  # % médio assistido, 0-100
    subscribers_gained: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revenue_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    rpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # youtube_api|youtube_analytics|manual|public
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class Experiment(Base):
    """Hipótese sobre uma variável, com variantes comparadas por uma métrica. Origem: `experimentos`."""

    __tablename__ = "experiments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("exp")
    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("channels.id", ondelete="SET NULL"), index=True, nullable=True
    )
    hypothesis: Mapped[str] = mapped_column(Text, default="")
    variable: Mapped[str] = mapped_column(String(60), default="")
    variants: Mapped[list[str]] = mapped_column(JSON, default=list)
    metric: Mapped[str] = mapped_column(String(30), default="views")  # views|views_dia|ctr|retencao|avd_s|likes
    project_ids: Mapped[list[str]] = mapped_column(JSON, default=list)  # vazio = todos os vídeos do canal
    status: Mapped[str] = mapped_column(String(20), default="aberto")  # aberto|concluido|abandonado
    result: Mapped[str] = mapped_column(Text, default="")
    learning: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Lesson(Base):
    """Lição aprendida (proposta, aplicada ou descartada). Origem: `licoes`."""

    __tablename__ = "lessons"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("lic")
    scope: Mapped[str] = mapped_column(String(120), default="global")  # global|canal:<id>|estilo:<id>|formato:...
    text: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(String(40), default="manual")  # manual|experimento|metricas|retro|agente
    experiment_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    project_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="proposta")  # proposta|aplicada|descartada
    applied_where: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # Fase 2 da ADR 0006: confiança, número de evidências e data de revisão (lição aplicada é revista em 60 dias).
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_evidence: Mapped[int] = mapped_column(Integer, default=0)
    review_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class PendingTask(Base):
    """Pendência do canal (à mão ou criada por rotina). Origem: `pendencias`.

    O "onde fazer" fica em `where_hint` (`where` é palavra reservada no SQL); na API o campo se chama `where`.
    """

    __tablename__ = "pending_tasks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("pen")
    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("channels.id", ondelete="SET NULL"), index=True, nullable=True
    )
    text: Mapped[str] = mapped_column(Text, default="")
    where_hint: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(20), default="manual")  # manual|auto
    auto_key: Mapped[str | None] = mapped_column(String(120), unique=True, nullable=True)  # rotina: não duplica
    status: Mapped[str] = mapped_column(String(20), default="aberta")  # aberta|feita|descartada
    order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    done_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Idea(Base):
    """Ideia de vídeo no banco de ideias. Origem: `ideias`."""

    __tablename__ = "ideas"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("ide")
    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("channels.id", ondelete="SET NULL"), index=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(300))
    angle: Mapped[str] = mapped_column(Text, default="")
    format: Mapped[str] = mapped_column(String(20), default="")  # short|long|""
    origin: Mapped[str] = mapped_column(String(60), default="manual")
    evidence: Mapped[str] = mapped_column(Text, default="")
    search: Mapped[str] = mapped_column(Text, default="")  # busca que trouxe a ideia
    score: Mapped[float | None] = mapped_column(Float, nullable=True)  # 0-10
    # nova|aprovada|rejeitada|em_producao|feita|descartada
    status: Mapped[str] = mapped_column(String(20), default="nova")
    reason: Mapped[str] = mapped_column(Text, default="")
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AffiliateOffer(Base):
    """Oferta de afiliado do canal. Origem: `[[monetizacao.oferta]]` do canal.toml."""

    __tablename__ = "affiliate_offers"
    __table_args__ = (UniqueConstraint("channel_id", "slug"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("ofe")
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    slug: Mapped[str] = mapped_column(String(60))  # id legível, ex. "gta6-ps5"
    name: Mapped[str] = mapped_column(String(200))
    store: Mapped[str] = mapped_column(String(40), default="amazon")
    asin: Mapped[str] = mapped_column(String(20), default="")
    link: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")  # linha da descrição
    topics: Mapped[list[str]] = mapped_column(JSON, default=list)  # "sempre" entra em todo vídeo
    status: Mapped[str] = mapped_column(String(20), default="ideia")  # ideia|ativa|pausada|descartada
    checked_on: Mapped[str] = mapped_column(String(10), default="")  # AAAA-MM-DD da última conferência
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class RevenueEntry(Base):
    """Receita de uma loja num mês: total da loja (tracking_id "") ou por ID de rastreamento. Origem: `receita`."""

    __tablename__ = "revenue_entries"
    __table_args__ = (UniqueConstraint("channel_id", "store", "period", "tracking_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    store: Mapped[str] = mapped_column(String(40))  # amazon, mercadolivre, adsense...
    period: Mapped[str] = mapped_column(String(7))  # AAAA-MM
    tracking_id: Mapped[str] = mapped_column(String(60), default="")  # "" = linha de total da loja
    clicks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    orders: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sales: Mapped[float | None] = mapped_column(Float, nullable=True)
    commission: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="BRL")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------------------------
# Qualidade e pesquisa (ADR 0003): radar de nichos, checagem de fatos, capturas, referências e
# relatórios de conferência (áudio e vídeo final)
# --------------------------------------------------------------------------------------------


class RadarRun(Base):
    """Uma coleta do radar de nichos. Origem: `radar_coletas` (estudio/radar.py)."""

    __tablename__ = "radar_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # "chave própria (YOUTUBE_API_KEY)" | "token do canal <título>"
    source: Mapped[str] = mapped_column(String(120), default="")
    searches: Mapped[int] = mapped_column(Integer, default=0)
    units: Mapped[int] = mapped_column(Integer, default=0)  # cota gasta: busca = 100, o resto = 1
    videos: Mapped[int] = mapped_column(Integer, default=0)
    channels: Mapped[int] = mapped_column(Integer, default=0)
    # "nicho/mercado" sem nenhuma busca; "(falhou)" no fim quando a busca falhou
    skipped: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="ok")  # ok|falhou
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # dias, hit_us, hit_br, novo_meses, candidatos, orcamento, nichos, mercados
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class RadarNiche(Base):
    """Agregado de um nicho num mercado numa coleta. Origem: `radar_nichos`."""

    __tablename__ = "radar_niches"
    __table_args__ = (UniqueConstraint("run_id", "niche", "market"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("radar_runs.id", ondelete="CASCADE"), index=True)
    niche: Mapped[str] = mapped_column(String(60))
    market: Mapped[str] = mapped_column(String(2))  # us|br
    n: Mapped[int] = mapped_column(Integer, default=0)
    h100: Mapped[int] = mapped_column(Integer, default=0)
    h500: Mapped[int] = mapped_column(Integer, default=0)
    new_hit: Mapped[int] = mapped_column(Integer, default=0)
    best_new: Mapped[int] = mapped_column(Integer, default=0)
    n10k: Mapped[int] = mapped_column(Integer, default=0)
    best: Mapped[int] = mapped_column(Integer, default=0)
    med: Mapped[float] = mapped_column(Float, default=0.0)
    p75: Mapped[float] = mapped_column(Float, default=0.0)
    new_share: Mapped[float] = mapped_column(Float, default=0.0)  # de 0 a 1
    subs_med: Mapped[float] = mapped_column(Float, default=0.0)
    length_med: Mapped[float] = mapped_column(Float, default=0.0)  # minutos


class RadarVideo(Base):
    """Vídeo visto numa coleta do radar (por nicho e mercado). Origem: `radar_videos`."""

    __tablename__ = "radar_videos"
    __table_args__ = (UniqueConstraint("run_id", "youtube_id", "niche", "market"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("radar_runs.id", ondelete="CASCADE"), index=True)
    youtube_id: Mapped[str] = mapped_column(String(20), index=True)
    niche: Mapped[str] = mapped_column(String(60))
    market: Mapped[str] = mapped_column(String(2))
    title: Mapped[str] = mapped_column(Text, default="")
    channel_youtube_id: Mapped[str] = mapped_column(String(32), index=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    views: Mapped[int] = mapped_column(Integer, default=0)
    duration_s: Mapped[int] = mapped_column(Integer, default=0)


class RadarChannel(Base):
    """Canal do YouTube visto pelo radar (atualizado a cada coleta). Origem: `radar_canais`."""

    __tablename__ = "radar_channels"

    youtube_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    country: Mapped[str | None] = mapped_column(String(8), nullable=True)
    created_on: Mapped[str | None] = mapped_column(String(10), nullable=True)  # AAAA-MM-DD
    subscribers: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None: canal esconde inscritos
    views: Mapped[int] = mapped_column(Integer, default=0)
    videos: Mapped[int] = mapped_column(Integer, default=0)
    # saída de `recentes`: latest, med, hits, settled, up30, typLen, verdict, format, risk
    recent: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    alert: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class ResearchRun(Base):
    """Uma rodada da pesquisa de vídeos de um canal (sinais do canal, concorrentes, buscas e comentários + síntese do
    Claude com busca na web). Os sinais e a síntese ficam em JSON da rodada; as ideias aprovadas vão para `Idea`."""

    __tablename__ = "research_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("rsr")
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="ok")  # ok|parcial|falhou
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # markets, days, budget, competitors, keywords, formats, skip, weekly
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    units: Mapped[int] = mapped_column(Integer, default=0)  # cota da YouTube Data API gasta
    llm_tokens: Mapped[int] = mapped_column(Integer, default=0)
    llm_api_equiv_usd: Mapped[float] = mapped_column(Float, default=0.0)  # o plano não cobra; só a referência
    # {own:{long,short,suggestions}, competitors:{items,channels}, keywords:{items,searches,pulados}, comments:[...],
    #  falhas:[{etapa, erro}]}
    signals: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # {resumo, temas, ideas:[...com check], web_sources, descartadas}
    synthesis: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    gaps: Mapped[list[str]] = mapped_column(JSON, default=list)  # lacunas: o que não deu para medir nesta rodada
    idea_ids: Mapped[list[str]] = mapped_column(JSON, default=list)


class FactClaim(Base):
    """Afirmação do roteiro conferida numa fonte. Origem: itens de roteiro/checagem-<slug>.json."""

    __tablename__ = "fact_claims"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("fat")
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)  # id do job de checagem
    segment_id: Mapped[str] = mapped_column(String(32), index=True)
    scene_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # citação de cena "quote"
    lang: Mapped[str] = mapped_column(String(10), default="pt-BR")
    # sha256 do texto do segmento na checagem (16 hex): mudou → "desatualizada"
    segment_hash: Mapped[str] = mapped_column(String(16), default="")
    excerpt: Mapped[str] = mapped_column(Text, default="")  # trecho literal do roteiro que a afirmação cobre
    claim: Mapped[str] = mapped_column(Text)
    verdict: Mapped[str] = mapped_column(String(20), default="sem_fonte")  # ok|corrigir|sem_fonte|boato
    source_title: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[str] = mapped_column(Text, default="")  # trecho literal da fonte, 5 a 30 palavras
    quote_found: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # None = não conferido
    check_note: Mapped[str] = mapped_column(Text, default="")  # por que não conferiu
    correction: Mapped[str] = mapped_column(Text, default="")  # texto novo para `excerpt`
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="aberta")  # aberta|aplicada|ignorada
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class PageCapture(Base):
    """Captura de página com trechos marcados (prova na tela). Origem: assets/web/shots.json."""

    __tablename__ = "page_captures"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("cap")
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    scene_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    url: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(String(300), default="")
    image: Mapped[str] = mapped_column(String(300), default="")  # PNG da página capturada (relativo)
    proof: Mapped[str] = mapped_column(String(300), default="")  # imagem final marcada e recortada (relativa)
    width: Mapped[int] = mapped_column(Integer, default=0)  # px do PNG, já com o DPR
    height: Mapped[int] = mapped_column(Integer, default=0)
    dark: Mapped[bool] = mapped_column(Boolean, default=False)  # página escura: marca-texto sem multiply
    # [{"text", "rects": [[x,y,w,h] 0..1], "view": [x0,y0,x1,y1] | None, "lock": bool}]
    phrases: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    text_path: Mapped[str] = mapped_column(String(300), default="")  # innerText salvo (checagem literal)
    status: Mapped[str] = mapped_column(String(20), default="ok")  # ok|parcial|falhou
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ReferenceVideo(Base):
    """Vídeo de referência analisado em planos. Origem: assets/trailers/planos-<nome>.json."""

    __tablename__ = "reference_videos"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("ref")
    title: Mapped[str] = mapped_column(String(300))
    source_url: Mapped[str] = mapped_column(Text, default="")
    path: Mapped[str] = mapped_column(String(300), default="")  # vídeo relativo à pasta de dados
    info: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # w, h, fps, codec, dur
    shots: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{"k", "a", "b", "dur"}]
    sheets: Mapped[list[str]] = mapped_column(JSON, default=list)  # folhas JPG relativas
    # shots, median_s, cuts_per_min, palette: ["#rrggbb"...]
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="novo")  # novo|pronto|falhou
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class QualityReport(Base):
    """Relatório de conferência: áudio (kind "audio", bloco G), vídeo final (kind "final", bloco H) ou edição
    (kind "edit", ADR 0004 §3.10: itens `perfil.*` e o índice "cara de IA" em `data`).

    Cada item: {"code", "level": "ok"|"aviso"|"erro", "title", "detail", "at_s", "scene_id"}.
    """

    __tablename__ = "quality_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # audio|final|edit
    lang: Mapped[str] = mapped_column(String(10))
    version: Mapped[int] = mapped_column(Integer, default=0)  # Project.current_version na conferência
    source: Mapped[str] = mapped_column(String(300), default="")  # arquivo conferido (relativo): mix ou vídeo
    status: Mapped[str] = mapped_column(String(10), default="ok")  # ok|aviso|erro: o pior dos itens
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # medidas brutas do bloco
    contact_sheet: Mapped[str] = mapped_column(String(300), default="")  # folha de contato (relativa)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class YouTubeQuotaUsage(Base):
    """Cota da YouTube Data API gasta por dia (no fuso do Pacífico, como o Google conta) e por método."""

    __tablename__ = "youtube_quota_usage"
    __table_args__ = (UniqueConstraint("day", "method"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    method: Mapped[str] = mapped_column(String(40))
    calls: Mapped[int] = mapped_column(Integer, default=0)
    units: Mapped[int] = mapped_column(Integer, default=0)


class YouTubeComment(Base):
    """Fio de comentários de um vídeo do canal, lido pelo `commentThreads.list` (caixa de comentários).

    O id é o do fio no YouTube. `read`, `suggestion` e a resposta enviada pelo app são só do Offscreen: ler de novo os
    comentários não apaga o que você marcou nem a sugestão.
    """

    __tablename__ = "youtube_comments"

    id: Mapped[str] = mapped_column(String(100), primary_key=True)  # id do fio (commentThread)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    youtube_channel_id: Mapped[str] = mapped_column(String(40), default="")
    video_id: Mapped[str] = mapped_column(String(40), default="", index=True)
    video_title: Mapped[str] = mapped_column(String(300), default="")
    comment_id: Mapped[str] = mapped_column(String(100), default="")  # comentário principal (parentId da resposta)
    author: Mapped[str] = mapped_column(String(200), default="")
    author_channel_id: Mapped[str] = mapped_column(String(40), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    like_count: Mapped[int] = mapped_column(Integer, default=0)
    reply_count: Mapped[int] = mapped_column(Integer, default=0)
    can_reply: Mapped[bool] = mapped_column(Boolean, default=True)
    is_question: Mapped[bool] = mapped_column(Boolean, default=False)
    answered: Mapped[bool] = mapped_column(Boolean, default=False)  # o canal já respondeu (no YouTube ou pelo app)
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    suggestion: Mapped[str] = mapped_column(Text, default="")
    suggestion_provider: Mapped[str] = mapped_column(String(60), default="")
    reply_text: Mapped[str] = mapped_column(Text, default="")  # resposta enviada pelo app
    reply_id: Mapped[str] = mapped_column(String(100), default="")
    replied_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Series(Base):
    """Série de um canal com piloto automático (README §12: Series com estilo, cadência e autopilot).

    O piloto cria episódios (projetos) a partir de uma lista de temas ou das ideias aprovadas do canal e roda cada um
    só até o portão de revisão (roteiro e cenas esperam você). Nunca publica sozinho.
    """

    __tablename__ = "series"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("ser")
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    theme: Mapped[str] = mapped_column(Text, default="")  # tema da série (vai no briefing de cada episódio)
    notes: Mapped[str] = mapped_column(Text, default="")  # instruções fixas: estrutura, bordão, chamada final
    format: Mapped[str] = mapped_column(String(10), default="")  # short|long|"" (escolhe o estilo e filtra ideias)
    style_id: Mapped[str | None] = mapped_column(String(100), nullable=True)  # vazio: o padrão do canal
    cadence_days: Mapped[int] = mapped_column(Integer, default=7)  # um episódio a cada N dias
    stock_target: Mapped[int] = mapped_column(Integer, default=2)  # episódios em produção ou prontos à frente
    max_per_run: Mapped[int] = mapped_column(Integer, default=1)  # teto de episódios novos por rodada do piloto
    source: Mapped[str] = mapped_column(String(10), default="list")  # list|ideas
    topics: Mapped[list[str]] = mapped_column(JSON, default=list)  # fila de temas: o primeiro sai no próximo episódio
    idea_filter: Mapped[str] = mapped_column(String(200), default="")  # palavra que a ideia precisa ter (opcional)
    autopilot: Mapped[bool] = mapped_column(Boolean, default=False)  # a rotina da manhã cria episódios sozinha
    active: Mapped[bool] = mapped_column(Boolean, default=True)  # pausada = nem a rotina nem o botão criam
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_run_message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class SeriesEpisode(Base):
    """Episódio da série: o projeto criado pelo piloto, com o tema e a ideia de onde veio."""

    __tablename__ = "series_episodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[str] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    project_id: Mapped[str] = mapped_column(String(32), index=True)  # sem FK: projeto apagado vira "apagado"
    topic: Mapped[str] = mapped_column(Text, default="")
    idea_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # job `autopilot` do episódio
    origin: Mapped[str] = mapped_column(String(10), default="auto")  # auto (rotina) | manual (botão)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AgentEvent(Base):
    """Gatilho do agente (ADR 0006, decisão 2): algo que aconteceu e pode pedir uma decisão.

    Fica no banco, então um reinício não perde nada. `dedupe_key` impede registrar o mesmo acontecimento duas vezes
    (a mesma tarefa, a mesma hora do relógio, a mesma manhã). Eventos com mais de 30 dias são apagados pelo laço.
    """

    __tablename__ = "agent_events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("evt")
    kind: Mapped[str] = mapped_column(String(40), index=True)  # app_subiu|relogio|manha|job_terminou
    channel_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)  # sem FK: canal apagado fica
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    dedupe_key: Mapped[str | None] = mapped_column(String(160), unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="novo", index=True)  # novo|tratado|ignorado|falhou
    note: Mapped[str] = mapped_column(Text, default="")  # o que a regra fez (ou por que não fez)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    handled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


# --------------------------------------------------------------------------------------------
# Cérebro do agente (ADR 0006, fase 1): ciclos, ações tipadas, previsões, conversa e o seu feedback
# --------------------------------------------------------------------------------------------


class AgentRun(Base):
    """Um ciclo do cérebro (ADR 0006, decisão 3): o contexto vai para o LLM, que devolve resumo e ações tipadas."""

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("run")
    kind: Mapped[str] = mapped_column(String(20), index=True)  # manha|semana|mes|evento|chat|livre|...
    channel_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    trigger_event_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # a sua mensagem que puxou o ciclo
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="rodando", index=True)  # rodando|ok|parcial|falhou|sem_cota
    summary: Mapped[str] = mapped_column(Text, default="")
    reply: Mapped[str] = mapped_column(Text, default="")  # o que ele respondeu a você (conversa)
    questions: Mapped[list[str]] = mapped_column(JSON, default=list)
    next_review: Mapped[str] = mapped_column(String(200), default="")
    model: Mapped[str] = mapped_column(String(60), default="")
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    context_chars: Mapped[int] = mapped_column(Integer, default=0)
    memory_used: Mapped[list[str]] = mapped_column(JSON, default=list)  # ids da memória que entrou no contexto
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AgentAction(Base):
    """Ação proposta pelo agente (pelo cérebro ou por uma regra) e o que aconteceu com ela.

    `level`: 0 livre, 1 faz e avisa, 2 pede aprovação. `status`: proposta (esperando você), executada, falhou,
    recusada (por você), bloqueada (pelo governador) ou desfeita.
    """

    __tablename__ = "agent_actions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("act")
    run_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)  # None: criada por regra
    channel_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(60), index=True)  # nome no catálogo (ex.: cortar_shorts)
    category: Mapped[str] = mapped_column(String(30), default="")
    level: Mapped[int] = mapped_column(Integer, default=0)
    args: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    reason: Mapped[str] = mapped_column(Text, default="")  # o motivo que o agente deu
    status: Mapped[str] = mapped_column(String(20), default="proposta", index=True)
    decision_note: Mapped[str] = mapped_column(Text, default="")  # por que o governador decidiu assim
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    memory_used: Mapped[list[str]] = mapped_column(JSON, default=list)
    origin: Mapped[str] = mapped_column(String(20), default="cerebro")  # cerebro|regra|voce
    decided_by: Mapped[str] = mapped_column(String(10), default="agente")  # agente|voce
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class AgentPrediction(Base):
    """Previsão numérica gravada antes de agir (ADR 0006, decisão 6). A fase 2 fecha com o resultado medido."""

    __tablename__ = "agent_predictions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("prv")
    action_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    channel_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    target_kind: Mapped[str] = mapped_column(String(20), default="")  # project|publication|idea|product|channel
    target_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    metric: Mapped[str] = mapped_column(String(30), default="views")
    horizon_h: Mapped[int] = mapped_column(Integer, default=168)
    low: Mapped[float] = mapped_column(Float, default=0.0)
    mid: Mapped[float] = mapped_column(Float, default=0.0)
    high: Mapped[float] = mapped_column(Float, default=0.0)
    actual: Mapped[float | None] = mapped_column(Float, nullable=True)
    verdict: Mapped[str | None] = mapped_column(String(10), nullable=True)  # abaixo|dentro|acima
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    evaluated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AgentMessage(Base):
    """Conversa com o agente na página Agente (por enquanto só pelo app)."""

    __tablename__ = "agent_messages"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("msg")
    role: Mapped[str] = mapped_column(String(10))  # voce|agente
    text: Mapped[str] = mapped_column(Text, default="")
    channel_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    refs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # {"actions": [...], "job_id": ...}
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class AgentFeedback(Base):
    """Sinal seu (ADR 0006, decisão 6): aprovou, recusou, editou ou ensinou. A fase 2 vira preferência."""

    __tablename__ = "agent_feedback"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("fbk")
    action_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(10))  # aprovou|recusou|editou|ensinou
    category: Mapped[str] = mapped_column(String(30), default="")
    action_kind: Mapped[str] = mapped_column(String(60), default="")
    channel_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    before: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    after: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class AgentMemory(Base):
    """Memória do agente (ADR 0006, decisão 5): preferências suas, estratégia por canal e fatos.

    `scope`: global ou canal:<id>. `status`: candidata (pouco sinal ainda), ativa (entra no contexto do cérebro e, se
    for preferência, no pedido do roteiro), vencida ou descartada (por você ou pela revisão).
    """

    __tablename__ = "agent_memory"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("mem")
    scope: Mapped[str] = mapped_column(String(60), default="global", index=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # preferencia|estrategia|fato
    text: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[str] = mapped_column(Text, default="")
    signals: Mapped[int] = mapped_column(Integer, default=1)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    origin: Mapped[str] = mapped_column(String(20), default="agente")  # voce|reflexao|agente
    status: Mapped[str] = mapped_column(String(20), default="ativa", index=True)
    feedback_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    uses: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    review_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")  # por que mudou de status
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class ChannelProposal(Base):
    """Proposta de canal novo (ADR 0006, fase 4): o agente monta a partir de um nicho (do radar ou seu) e você aprova.

    `data` guarda a proposta inteira (público, promessa, persona, nomes, estilo, formato, cadência, horários, 30 ideias
    com nota, plano de 90 dias, meta, caminhos de dinheiro, riscos e os textos para gerar banner e avatar). `evidence`
    guarda o que o radar mostrou do nicho e dos canais de referência no momento da proposta.
    """

    __tablename__ = "channel_proposals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("cpr")
    niche: Mapped[str] = mapped_column(String(200), default="")
    note: Mapped[str] = mapped_column(Text, default="")  # o pedido (seu ou do cérebro)
    status: Mapped[str] = mapped_column(String(20), default="gerando", index=True)  # gerando|pronta|montada|recusada|falhou
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    chosen_name: Mapped[str] = mapped_column(String(200), default="")
    channel_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # a ação "montar_canal" na fila
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AgentGoal(Base):
    """Meta de um canal (ADR 0006): alvo em 90 dias, piso de tração e o ponto de checagem (60 dias ou N vídeos).

    Abaixo do piso no ponto de checagem, o agente propõe pausar ou pivotar, sempre com a sua aprovação.
    """

    __tablename__ = "agent_goals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("gol")
    channel_id: Mapped[str] = mapped_column(ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="views")  # views|inscritos|videos|receita
    target: Mapped[float] = mapped_column(Float, default=0.0)
    floor: Mapped[float] = mapped_column(Float, default=0.0)
    description: Mapped[str] = mapped_column(Text, default="")
    baseline: Mapped[float] = mapped_column(Float, default=0.0)
    current: Mapped[float] = mapped_column(Float, default=0.0)
    videos: Mapped[int] = mapped_column(Integer, default=0)  # vídeos publicados desde o começo da meta
    deadline: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    checkpoint_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    checkpoint_videos: Mapped[int] = mapped_column(Integer, default=30)
    status: Mapped[str] = mapped_column(String(20), default="ativa", index=True)  # ativa|batida|pausada|abandonada
    plan: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # plano de 90 dias
    proposal_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class Product(Base):
    """Info produto de um canal (ADR 0006, fase 5): da hipótese à venda.

    O agente monta a hipótese, a validação, a página, os e-mails e a divulgação; preço, página, lançamento e descarte
    esperam a sua aprovação. A conta e o produto na plataforma de venda quem cria é você (`platform` é texto livre).
    """

    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("prd")
    channel_id: Mapped[str | None] = mapped_column(ForeignKey("channels.id", ondelete="SET NULL"), nullable=True,
                                                   index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    theme: Mapped[str] = mapped_column(String(300), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    # gerando|hipotese|validando|produzindo|pronto|a_venda|pausado|descartado|falhou
    status: Mapped[str] = mapped_column(String(20), default="gerando", index=True)
    format: Mapped[str] = mapped_column(String(20), default="")  # guia|minicurso|planilhas|presets|mentoria
    price_brl: Mapped[float | None] = mapped_column(Float, nullable=True)
    guarantee_days: Mapped[int] = mapped_column(Integer, default=7)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # a hipótese
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # os sinais de demanda
    platform: Mapped[str] = mapped_column(String(60), default="")
    checkout_url: Mapped[str] = mapped_column(Text, default="")
    waitlist_url: Mapped[str] = mapped_column(Text, default="")
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # a última ação do agente sobre ele
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class ProductAsset(Base):
    """Peça de um info produto: página de vendas, e-mail, divulgação ou roteiro do conteúdo. Rascunho até você aprovar."""

    __tablename__ = "product_assets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("pas")
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # pagina|email|divulgacao|conteudo
    title: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # a estrutura (a página, por seção)
    status: Mapped[str] = mapped_column(String(20), default="rascunho")  # rascunho|aprovado|descartado
    order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class ProductLaunch(Base):
    """Validação (vídeo com chamada para a lista de espera) ou lançamento de um info produto."""

    __tablename__ = "product_launches"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("pla")
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="validacao")  # validacao|lancamento
    channel_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="ativo", index=True)  # ativo|passou|nao_passou|encerrado
    goal: Mapped[int] = mapped_column(Integer, default=0)  # inscritos na lista de espera
    signups: Mapped[int] = mapped_column(Integer, default=0)
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    idea_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # o vídeo da validação
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    reported_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)  # você anotou os números
    asked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)  # o agente pediu os números
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ProductSale(Base):
    """Venda importada da plataforma (CSV). Sem dado de quem comprou (LGPD): só a transação, o valor e a origem."""

    __tablename__ = "product_sales"
    __table_args__ = (UniqueConstraint("product_id", "external_id", name="uq_product_sale"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # new_id("psl")
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(120))  # id da transação na plataforma
    sold_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    amount_brl: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="aprovada")  # aprovada|reembolsada|chargeback|pendente|cancelada
    source: Mapped[str] = mapped_column(String(120), default="")  # src/sck/utm_source: o vídeo de origem
    platform: Mapped[str] = mapped_column(String(60), default="")
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
