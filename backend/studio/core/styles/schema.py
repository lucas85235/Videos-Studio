"""StyleSpec: a especificação validada de um estilo (README §5.4).

O mesmo formato é usado pelos presets em YAML, pelos estilos do usuário e pelo renderer.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from studio.core.styles.visual import VISUAL_LANGUAGES, validate_languages


class Family(StrEnum):
    still_cinema = "still_cinema"
    motion_graphics = "motion_graphics"
    data_geo = "data_geo"
    illustrated_2d = "illustrated_2d"
    handmade = "handmade"
    three_d = "three_d"
    analog = "analog"
    screen_ui = "screen_ui"
    ai_video = "ai_video"


FAMILY_LABELS: dict[Family, str] = {
    Family.still_cinema: "Cinema de imagens paradas",
    Family.motion_graphics: "Motion graphics editorial",
    Family.data_geo: "Dados e geografia",
    Family.illustrated_2d: "Ilustrado 2D",
    Family.handmade: "Textura artesanal",
    Family.three_d: "3D e simulação",
    Family.analog: "Analógico e atmosfera",
    Family.screen_ui: "Interface de tela",
    Family.ai_video: "Vídeo IA",
}

# Famílias que o renderer já desenha (as outras caem no modo imagens paradas).
FAMILIES_V1 = {
    Family.still_cinema,
    Family.motion_graphics,
    Family.analog,
    Family.ai_video,
    Family.data_geo,
    Family.illustrated_2d,
    Family.handmade,
    Family.screen_ui,
}

# O 3D de blocos (ADR 0005) não passa pelo renderer de imagens: o vídeo sai do motor 3D, que roda no Blender.
FAMILIES_BLENDER = {Family.three_d}


def implemented_families() -> set[Family]:
    """Famílias que o app desenha nesta máquina: as do renderer e, com o Blender instalado, o 3D de blocos."""
    from studio.engine3d.blender_exec import disponivel

    return FAMILIES_V1 | FAMILIES_BLENDER if disponivel() else set(FAMILIES_V1)


def needs_blender(style: StyleSpec | dict[str, Any]) -> bool:
    """O vídeo do estilo sai do motor 3D (ADR 0005)? Aceita o estilo ou o JSON dele (a lista de estilos)."""
    family = style.get("family") if isinstance(style, dict) else style.family
    return family in FAMILIES_BLENDER


class Structure(StrEnum):
    none = "none"
    top10 = "top10"
    iceberg = "iceberg"
    tierlist = "tierlist"
    quiz = "quiz"
    timeline = "timeline"
    history_in_n = "history_in_n"
    pov = "pov"
    series = "series"
    would_you_rather = "would_you_rather"


CAMERA_MOVES = (
    "ken_burns_in",
    "ken_burns_out",
    "pan_left",
    "pan_right",
    "pan_up",
    "pan_down",
    "punch_zoom",
    "drift",
    "static",
    "push",  # aproximação lenta e reta no centro (sem deriva lateral), o "push-in" de editor (ADR 0004)
    "zoom_to",  # aproxima do foco da cena (Scene.focus); feito para imagem reaproveitada
    "parallax",  # 2.5D: camadas pelo mapa de profundidade (studio.media.depth); sem o modelo vira ken_burns_in
)
# Movimentos que os LLMs (storyboard, estilo gerado) podem escolher sozinhos. O parallax fica de fora: baixa um modelo de
# ~99 MB e custa CPU por imagem, então só entra quando o usuário (ou o editor, a pedido dele) escolhe. O `push` ficou
# aqui até o `renderer-fx` desenhar o movimento (VisualLayer, aproximação reta no foco); agora é automático.
NOT_AUTO_CAMERA_MOVES = frozenset({"parallax"})
AUTO_CAMERA_MOVES = tuple(m for m in CAMERA_MOVES if m not in NOT_AUTO_CAMERA_MOVES)
TRANSITIONS = ("cut", "flash", "fade_black", "glitch", "light_leak", "zoom_blur", "film_burn", "static_burst")
EFFECTS = (
    "grain",
    "vignette",
    "grade",
    "scanlines",
    "chromatic",
    "vhs",
    "light_leak",
    "film_scratches",
    "halftone",
    "duotone",
    "sepia",
    "blur_edges",
    "flicker",
    "dust",
    "lut",  # LUT .cube (pronto ou da biblioteca), aplicado nas imagens antes do render (media/lut.py)
)
# LUTs prontos, gerados no código (media/lut.py). O preset do efeito "lut" é um destes ou um arquivo .cube da
# biblioteca (library/luts/<nome>.cube).
LUT_PRESETS = ("teal-orange", "faded-film", "cold-night", "warm-amber", "cross-process", "mono-contrast")
_LUT_FILE = re.compile(r"^[\w\- .()]{1,80}\.cube$", re.IGNORECASE)
GRADE_PRESETS = (
    "neutral",
    "vivid",
    "warm-soft",
    "clean-cool",
    "cold-teal-dark",
    "warm-sepia",
    "noir",
    "bleach-bypass",
    "vhs-faded",
    "vhs-dark",
    "blood-red",
    "night-green",
)
# Como a cena de imagem é desenhada: "plain" é a imagem com câmera; as outras são variações de família
# (whiteboard: o traço vai sendo desenhado; collage: recorte de papel sobre textura; screen: dentro de uma
# janela, celular ou feed, com cursor).
TREATMENTS = ("plain", "whiteboard", "collage", "screen")
# Tratamento de cada família quando o estilo não define `edit.treatments`.
FAMILY_TREATMENTS: dict[Family, str] = {
    Family.illustrated_2d: "whiteboard",
    Family.handmade: "collage",
    Family.screen_ui: "screen",
}
# Templates do compositor de thumbs por camadas (espelho de `ThumbTemplate` em `core/project/document.py`).
THUMB_TEMPLATES = ("heroi-palavra", "avatar-reage", "lugar-mapa", "numero-lista", "versus", "livre", "prova", "objeto")
# Paleta padrão das thumbs (Vice): amarelo, rosa, laranja, verde-água e a tinta do contorno.
DEFAULT_THUMB_PALETTE: dict[str, str] = {
    "yellow": "#FFD400", "pink": "#FF2E88", "orange": "#FF8A1F", "teal": "#19D3C5", "ink": "#1A0B2E",
    # cores do texto da thumb além do amarelo (alto contraste com o contorno escuro)
    "white": "#FFFFFF", "red": "#FF2D3A", "cyan": "#2FE6FF", "lime": "#B6FF2E",
}
SCENE_KINDS = ("image", "text", "title", "count", "document", "quote", "video", "stat", "compare", "chart", "map")
# Níveis de fonte do material na tela, do mais real ao gerado (espelho de `Prov` em `core/project/document.py`).
SOURCE_TIERS = ("own", "official", "capture", "free", "stock", "graphic", "meme", "ai")
# Política de fontes padrão (ADR 0004): o real é o padrão e a IA é apoio declarado, medida em tempo de tela.
DEFAULT_SOURCE_MIX: dict[str, float] = {
    "official": 0.25, "capture": 0.15, "free": 0.15, "stock": 0.10, "graphic": 0.15, "meme": 0.0, "ai": 0.20,
}
DEFAULT_HOOK_TIERS = ("own", "official", "capture", "free")
# Tipos do cartão `chart` (família de dados): barras, linha, pizza e rosca.
CHART_TYPES = ("bar", "line", "pie", "donut")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Range(StrictModel):
    min: float
    max: float

    @model_validator(mode="after")
    def _order(self) -> Range:
        if self.min > self.max:
            raise ValueError("min deve ser menor ou igual a max")
        return self


class DurationSpec(StrictModel):
    target_s: float = Field(gt=0)
    min_s: float | None = None
    max_s: float | None = None


class FormatSpec(StrictModel):
    type: Literal["short", "long"] = "short"
    aspect: Literal["9:16", "16:9", "1:1", "4:5"] = "9:16"
    resolution: str = "1080x1920"
    fps: int = Field(default=30, ge=12, le=60)
    duration: DurationSpec = DurationSpec(target_s=55, min_s=40, max_s=59)

    @field_validator("resolution")
    @classmethod
    def _res(cls, value: str) -> str:
        try:
            w, h = (int(x) for x in value.lower().split("x"))
        except ValueError as exc:  # pragma: no cover - mensagem
            raise ValueError("resolução deve ser LARGURAxALTURA, ex.: 1080x1920") from exc
        if w % 2 or h % 2:
            raise ValueError("largura e altura precisam ser pares")
        return f"{w}x{h}"

    @property
    def width(self) -> int:
        return int(self.resolution.split("x")[0])

    @property
    def height(self) -> int:
        return int(self.resolution.split("x")[1])


class LanguagesSpec(StrictModel):
    primary: str = "pt-BR"
    outputs: list[str] = ["pt-BR"]
    delivery: Literal["separate_videos", "multi_audio_track"] = "separate_videos"

    @model_validator(mode="after")
    def _primary_in_outputs(self) -> LanguagesSpec:
        if self.primary not in self.outputs:
            self.outputs = [self.primary, *self.outputs]
        return self


class SpeakerSpec(StrictModel):
    voice_profile: str | None = None
    voice: str | None = None
    style_prompt: str | None = None


class ScriptSpec(StrictModel):
    kind: Literal["informativo", "ficcao"] = "informativo"
    """informativo: fatos reais em torno de uma pergunta. ficcao: história inventada contada como causo (o 3D de
    blocos): outro pedido de roteiro, sem fontes, com falas de personagem em voz própria e a chamada escrita para o
    vídeo quando o estilo não fixa uma."""
    tone: str = "narrativo, envolvente"
    structure: list[str] = ["hook", "contexto", "desenvolvimento", "cta"]
    hook_max_s: float = 3.0
    fact_check: bool = False
    cta: str | None = None
    banned_phrases: list[str] = []
    speakers: dict[str, SpeakerSpec] = {"narrator": SpeakerSpec()}
    words_per_minute: dict[str, int] = {"pt-BR": 150, "en-US": 155, "es-ES": 160}


class TimbreSpec(StrictModel):
    rvc_model: str | None = None
    enabled: bool = False


class QaSpec(StrictModel):
    """Controle de qualidade da narração: transcreve cada trecho e regenera se errar demais."""

    enabled: bool = True
    max_wer: float = Field(default=0.2, ge=0, le=1)
    retries: int = Field(default=1, ge=0, le=3)


class PreviewVoiceSpec(StrictModel):
    local: bool = True
    """Prévia com a voz local grátis (Kokoro). Desligado, a prévia já usa a voz final e gasta a cota dela."""
    voice: str | None = None
    """Voz local (ex.: 'pf_dora'). Vazio: uma do mesmo gênero da voz final."""


class VoiceSpec(StrictModel):
    chain: list[str] = ["gemini_tts", "google_chirp3hd", "qwen3_tts_local"]
    """Voz do vídeo final, em ordem de preferência (a prévia usa a voz local, ver `preview`)."""
    preview: PreviewVoiceSpec = PreviewVoiceSpec()
    voice_profile: str | None = None
    voice: str | None = None
    """Nome da voz no provedor (ex.: 'Charon' no Gemini)."""
    style_prompt: str | None = None
    """Instrução de interpretação (ex.: 'voz grave e baixa, ritmo lento, suspense')."""
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    timbre: TimbreSpec = TimbreSpec()
    qa: QaSpec = QaSpec()
    gap_s: float = Field(default=0.25, ge=0, le=3)
    """Pausa entre segmentos de narração."""


def normalize_mix(mix: dict[str, float]) -> dict[str, float]:
    """A mistura por nível somando 1 (pesos → frações, 6 casas). Já normalizada (soma 1 ± 1e-4), volta igual: a
    validação é idempotente e o padrão fica exatamente `DEFAULT_SOURCE_MIX`."""
    total = sum(mix.values())
    if total <= 0:
        raise ValueError("a mistura de fontes precisa de pelo menos um nível com fração maior que zero")
    if abs(total - 1.0) <= 1e-4:
        return dict(mix)
    return {k: round(v / total, 6) for k, v in mix.items()}


def _check_tiers(value: list[str], label: str) -> list[str]:
    for tier in value:
        if tier not in SOURCE_TIERS:
            raise ValueError(f"{label} desconhecido: {tier} (válidos: {', '.join(SOURCE_TIERS)})")
    return list(dict.fromkeys(value))


class SourcePolicy(StrictModel):
    """De onde vem o que aparece na tela (ADR 0004 §3.0). A IA tem teto em TEMPO DE TELA (`ai_max_share`), não em
    número de cenas; o resto é a mistura-alvo por nível de fonte."""

    mix: dict[str, float] = dict(DEFAULT_SOURCE_MIX)
    """Fração-alvo do tempo de tela por nível (`SOURCE_TIERS`). Sempre soma 1: o que vier é lido como pesos e
    normalizado na validação (`{"stock": 1, "ai": 1}` vira 0,5 e 0,5). Nível ausente vale 0. Os consumidores
    (storyboard, planejador, métricas) leem `mix[nível]` direto como fração do tempo de tela."""
    ai_max_share: float = Field(default=0.20, ge=0, le=1)
    """Teto de imagem de IA, em fração do tempo de tela."""
    ai_photo: bool = False
    """A IA pode imitar foto (com rótulo de conteúdo sintético). Padrão: linguagem assumidamente não fotográfica."""
    hook: list[str] = list(DEFAULT_HOOK_TIERS)
    """Níveis aceitos no gancho (os primeiros segundos)."""
    official_max_clip_s: float = Field(default=4.0, gt=0, le=30)
    """Duração máxima de cada trecho de material oficial (trailer, gameplay)."""
    official_max_share: float = Field(default=0.35, ge=0, le=1)
    """Teto de material oficial no tempo de tela (risco de Content ID)."""
    require_ai_reason: bool = True
    """Cena de IA precisa de motivo declarado (hipótese, futuro, conceito)."""

    @field_validator("mix")
    @classmethod
    def _mix(cls, value: dict[str, float]) -> dict[str, float]:
        for key, share in value.items():
            if key not in SOURCE_TIERS:
                raise ValueError(f"nível de fonte desconhecido: {key} (válidos: {', '.join(SOURCE_TIERS)})")
            if share < 0:
                raise ValueError(f"fração negativa para {key}")
        return normalize_mix(value)

    def share(self, tier: str) -> float:
        """A fração-alvo do tempo de tela de um nível (0 quando ele não está na mistura)."""
        return self.mix.get(tier, 0.0)

    @field_validator("hook")
    @classmethod
    def _hook(cls, value: list[str]) -> list[str]:
        return _check_tiers(value, "nível de fonte do gancho")


class ArtSpec(StrictModel):
    bible: str = "ilustração digital detalhada e limpa, cores naturais e equilibradas, luz suave, composição clara com um sujeito em destaque"
    banned: list[str] = ["texto", "letras", "logotipos", "marca d'água"]
    anchors: list[str] = []
    image_chain: list[str] = ["codex_cli", "antigravity_cli"]
    thumbnail_chain: list[str] = ["codex_cli", "antigravity_cli"]
    video_chain: list[str] = ["fal_kling_turbo", "fal_kling_3"]
    """Vídeo IA (image-to-video) das cenas-chave, na ordem de fallback."""
    video_scenes: int | None = Field(default=None, ge=0, le=20)
    """Máximo de cenas com vídeo IA por vídeo (é pago). None: 2 no Short e 6 no longo (README §15.2); 0 desliga."""
    sources_mix: dict[str, float] = {"ai_image": 1.0}
    """OBSOLETO (ADR 0004): nunca foi lido. Vale `sources`; o validador copia para lá as chaves que são nível de fonte."""
    sources: SourcePolicy = SourcePolicy()
    """Política de fontes: mistura por nível, teto de IA em tempo de tela, gancho e material oficial."""
    photoreal: bool = False
    """Arte fotorrealista exige rótulo de conteúdo sintético nas plataformas."""
    languages: list[str] = []
    """Linguagens visuais preferidas (ids de `visual.VISUAL_LANGUAGES`), a primeira dominante. Vazio: livre."""

    @field_validator("languages")
    @classmethod
    def _languages(cls, value: list[str]) -> list[str]:
        return validate_languages(value)

    @model_validator(mode="before")
    @classmethod
    def _legacy_sources(cls, data: Any) -> Any:
        """Estilo antigo (sem `sources`): a política padrão. As chaves de `sources_mix` que são nível de fonte entram
        na mistura por cima do padrão e o resultado é normalizado para somar 1 (`SourcePolicy._mix`); o
        `{"ai_image": 1.0}` de sempre (campo que nunca foi lido) fica só o padrão."""
        if not isinstance(data, dict) or "sources" in data:
            return data
        legacy = data.get("sources_mix")
        if isinstance(legacy, dict):
            valid = {k: v for k, v in legacy.items()
                     if k in SOURCE_TIERS and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0}
            if valid:
                return {**data, "sources": {"mix": {**DEFAULT_SOURCE_MIX, **valid}}}
        return data

    @model_validator(mode="after")
    def _photoreal_languages(self) -> ArtSpec:
        # Sem fotorrealismo, as linguagens fotorrealistas são ignoradas (não derruba estilo com ajuste antigo).
        if not self.photoreal:
            self.languages = [x for x in self.languages if not VISUAL_LANGUAGES[x].photoreal]
        return self


class EffectSpec(StrictModel):
    type: str
    amount: float = Field(default=0.5, ge=0, le=1)
    preset: str | None = None
    params: dict[str, Any] = {}

    @field_validator("type")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in EFFECTS:
            raise ValueError(f"efeito desconhecido: {value} (válidos: {', '.join(EFFECTS)})")
        return value

    @model_validator(mode="after")
    def _grade_preset(self) -> EffectSpec:
        if self.type == "grade":
            preset = self.preset or "neutral"
            if preset not in GRADE_PRESETS:
                raise ValueError(f"preset de cor desconhecido: {preset}")
            self.preset = preset
        elif self.type == "lut":
            preset = (self.preset or LUT_PRESETS[0]).strip()
            if preset not in LUT_PRESETS and not _LUT_FILE.match(preset):
                raise ValueError(f"LUT desconhecido: {preset} (use um pronto: {', '.join(LUT_PRESETS)}, ou um arquivo .cube)")
            self.preset = preset
        return self


class CaptionSpec(StrictModel):
    style: Literal["karaoke", "word", "line", "none"] = "karaoke"
    font: str = "Montserrat"
    weight: int = 800
    size: int = Field(default=72, ge=12, le=240)
    color: str = "#FFFFFF"
    highlight: str = "#FFD400"
    stroke: int = Field(default=6, ge=0, le=30)
    stroke_color: str = "#000000"
    position: Literal["top", "center", "bottom"] = "center"
    max_words_per_line: int = Field(default=3, ge=1, le=12)
    uppercase: bool = True
    background: str | None = None


class TextCardSpec(StrictModel):
    font: str = "Bebas Neue"
    color: str = "#F2F2F2"
    accent: str = "#C9A227"
    background: str = "#07080B"
    animation: Literal["fade_up", "typewriter", "pop", "slide", "flicker"] = "fade_up"


class HookGrammar(StrictModel):
    """Cotas próprias da janela do gancho (None: as do vídeo)."""

    window_s: float = Field(default=5.0, gt=0, le=60)
    shot_median_s: float | None = Field(default=None, gt=0, le=30)
    punch_per_min: float | None = Field(default=None, ge=0, le=60)
    text_pop_per_min: float | None = Field(default=None, ge=0, le=60)
    sfx_per_min: float | None = Field(default=None, ge=0, le=120)


HUMOR_MEME_PER_MIN = 0.5
"""Cota de piadas (meme ou "meme sem meme") por minuto quando o estilo liga o humor e não escreve `meme_per_min`."""


class EditGrammar(StrictModel):
    """Gramática de edição (ADR 0004 §3.0): ritmo dos planos, densidade de eventos por minuto e travas. O planejador
    (`workers/pipeline/edit_plan`) transforma isto em `Scene.shots` e `Scene.fx`; `grammar_for` dá a efetiva."""

    editor: Literal["off", "auto"] = "auto"
    """off: o planejador não mexe na cena (fica um plano por cena, como antes)."""
    intensity: int = Field(default=2, ge=0, le=3)
    """Escala as cotas: 0→0,5×, 1→0,75×, 2→1×, 3→1,4×."""
    shot_median_s: float = Field(default=2.6, gt=0, le=30)
    shot_cv: float = Field(default=0.6, ge=0, le=3)
    shot_max_s: float = Field(default=7.0, gt=0, le=60)
    micro_per_min: float = Field(default=1.0, ge=0, le=60)
    burst_prob: float = Field(default=0.15, ge=0, le=1)
    punch_per_min: float = Field(default=3.0, ge=0, le=60)
    punch_scale: Range = Range(min=1.12, max=1.30)
    shake_per_min: float = Field(default=0.3, ge=0, le=60)
    text_pop_per_min: float = Field(default=2.0, ge=0, le=60)
    meme_per_min: float = Field(default=0.0, ge=0, le=30)
    """Padrão 0 (conservador, como `humor="none"`): o humor entra por preset ou pelo perfil da referência, nunca por
    padrão num vídeo de true crime ou mistério. Com `humor` ligado e sem `meme_per_min` escrito, vale
    `HUMOR_MEME_PER_MIN` (a cota das piadas do planejador, com ou sem meme). Com `humor="none"` e a cota escrita, ela é
    só das figurinhas de reação sóbrias (`core.editing.reactions.SOBER`: pensando, desconfiado, surpreso, medo; no
    estilo calmo, `intensity` até 1, só pensando), nunca de piada do roteiro."""
    annot_per_min: float = Field(default=0.5, ge=0, le=30)
    sfx_per_min: float = Field(default=4.0, ge=0, le=120)
    sfx_on_cut_share: float = Field(default=0.3, ge=0, le=1)
    sfx_palette: dict[str, float] = {}
    """Pesos por tipo de SFX ou id da biblioteca. Vazio: o padrão do planejador."""
    sfx_tonal_ok: bool = True
    """SFX tonal (com nota, que briga com a trilha) pode entrar no automático."""
    switch_per_min: float = Field(default=2.0, ge=0, le=60)
    max_still_s: float = Field(default=6.0, gt=0, le=60)
    slow_zoom_share: float = Field(default=0.30, ge=0, le=1)
    static_share_min: float = Field(default=0.25, ge=0, le=1)
    humor: Literal["none", "light", "meme"] = "none"
    """none: nada cômico (padrão; só as figurinhas sóbrias quando `meme_per_min` é escrito); light: a piada que o
    roteiro marca (gag), paga com meme da biblioteca quando pedido ou com o "meme sem meme"; meme: as piadas e mais as
    figurinhas de reação de qualquer emoção nas batidas com emoção clara na fala, até a cota. Batida séria
    (`core.editing.serious.is_serious`) nunca recebe humor, seja qual for o valor."""
    meme_viral: bool = False
    """Memes virais de terceiros (licença `fair_comment` e etiqueta `viral` na biblioteca: o gato chorando, o "Huh")
    entram no automático deste estilo, nas reações e nas piadas que pedem meme. O risco de reivindicação (Content ID)
    é do usuário: liga por estilo, e o estilo ganha o aviso (`policy_warnings`). Com ele, as reações valem também no
    humor `light`."""
    meme_display: Literal["auto", "cut", "corner"] = "auto"
    """Como o meme do automático aparece: `cut` (corte para o meme: a cena escurece e desfoca de leve, o meme entra no
    meio, segura ~1 s e some), `corner` (figurinha que pula num canto livre) ou `auto` (o meme viral em corte; a
    figurinha própria, CC0 ou a pose do avatar no canto)."""
    meme_emotions: list[str] = []
    """As emoções das reações deste estilo (ids de `core.editing.reactions`: surpreso, pensando, medo...); vazio: pelo
    humor (`meme` e `light` todas, `none` as sóbrias). Vale também para a emoção achada na piada."""
    meme_tags: list[str] = []
    """Etiquetas que o meme do automático precisa ter neste estilo (basta uma): `bizarro` no terror analógico põe só
    os memes bizarros em preto e branco (QA de 27/11: "esses memes de gatinho não encaixam" no UVB-76). Vazio: qualquer
    meme da emoção."""
    caption_emphasis: Literal["none", "color", "pop", "emoji"] = "pop"
    effects_policy: Literal["global", "per_tier"] = "per_tier"
    """per_tier: grão e vinheta só no material de arquivo (a timeline marca `clean` em captura, gráfico e próprio)."""
    music_drop_before_reveal: bool = True
    hook: HookGrammar | None = None
    profile_refs: list[str] = []
    """Ids das referências cujo perfil gerou esta gramática."""
    tolerance: float = Field(default=0.35, gt=0, le=3)
    """Tolerância relativa das cotas (aderência e conferência)."""

    @model_validator(mode="before")
    @classmethod
    def _humor_quota(cls, data: Any) -> Any:
        """Humor ligado (preset `humor: light`) ou memes virais ligados sem cota escrita: as piadas e as reações usam
        a cota de antes, não o 0 do padrão."""
        if isinstance(data, dict) and "meme_per_min" not in data and (
                data.get("humor", "none") != "none" or data.get("meme_viral") is True):
            return {**data, "meme_per_min": HUMOR_MEME_PER_MIN}
        return data

    @field_validator("meme_tags")
    @classmethod
    def _meme_tags(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(v.strip().lower() for v in value if isinstance(v, str) and v.strip()))

    @field_validator("meme_emotions")
    @classmethod
    def _meme_emotions(cls, value: list[str]) -> list[str]:
        from studio.core.editing.reactions import REACTION_IDS  # import tardio: reactions → document → schema

        clean = list(dict.fromkeys(v.strip().lower() for v in value if isinstance(v, str) and v.strip()))
        unknown = [v for v in clean if v not in REACTION_IDS]
        if unknown:
            raise ValueError(f"emoção de reação desconhecida: {', '.join(unknown)} (use {', '.join(REACTION_IDS)})")
        return clean

    @field_validator("sfx_palette")
    @classmethod
    def _palette(cls, value: dict[str, float]) -> dict[str, float]:
        for key, weight in value.items():
            if weight < 0:
                raise ValueError(f"peso negativo para {key}")
        return value


class EditSpec(StrictModel):
    shot_seconds: Range = Range(min=2.0, max=3.5)
    """Duração de cada cena (batida) em segundos: o storyboard corta a narração por frase nessa faixa."""
    new_image_ratio: float = Field(default=0.5, ge=0.1, le=1.0)
    """Fração das cenas que ganha imagem nova de IA (mínimo 3 por vídeo); o resto reaproveita ou é cartão."""
    camera: dict[str, float] = {"ken_burns_in": 3, "ken_burns_out": 2, "pan_left": 1, "pan_right": 1}
    transitions: dict[str, float] = {"cut": 6, "flash": 1}
    transition_seconds: float = Field(default=0.35, ge=0.05, le=2)
    effects: list[EffectSpec] = [EffectSpec(type="grain", amount=0.15), EffectSpec(type="vignette", amount=0.25)]
    captions: CaptionSpec = CaptionSpec()
    text_cards: TextCardSpec = TextCardSpec()
    progress_bar: bool = False
    progress_color: str = "#FFD400"
    watermark: str | None = None
    zoom_strength: float = Field(default=0.12, ge=0, le=0.6)
    treatments: dict[str, float] = {}
    """Pesos do tratamento das cenas de imagem (ids de `TREATMENTS`). Vazio: automático pela família."""
    presenter: Literal["auto", "off"] = "auto"
    """Avatar do apresentador nas cenas: "auto" segue o canal/projeto; "off" desliga neste estilo."""
    grammar: EditGrammar = EditGrammar()
    """Gramática de edição (subplanos, eventos, cotas). Use `grammar_for(style)` para a efetiva (o Short troca os
    valores que estão no padrão, menos na gramática medida de uma referência)."""

    @field_validator("treatments")
    @classmethod
    def _treatments(cls, value: dict[str, float]) -> dict[str, float]:
        # Vazio vale (automático pela família); preenchido segue a regra dos outros sorteios.
        return _validate_pool(value, TREATMENTS, "tratamento de cena") if value else value

    @field_validator("camera")
    @classmethod
    def _camera(cls, value: dict[str, float]) -> dict[str, float]:
        return _validate_pool(value, CAMERA_MOVES, "movimento de câmera")

    @field_validator("transitions")
    @classmethod
    def _transitions(cls, value: dict[str, float]) -> dict[str, float]:
        return _validate_pool(value, TRANSITIONS, "transição")


def _validate_pool(value: dict[str, float], allowed: tuple[str, ...], label: str) -> dict[str, float]:
    if not value:
        raise ValueError(f"defina pelo menos um {label}")
    for key, weight in value.items():
        if key not in allowed:
            raise ValueError(f"{label} desconhecido: {key} (válidos: {', '.join(allowed)})")
        if weight < 0:
            raise ValueError(f"peso negativo para {key}")
    if sum(value.values()) <= 0:
        raise ValueError(f"a soma dos pesos de {label} precisa ser positiva")
    return value


class MusicSpec(StrictModel):
    source: Literal["procedural", "library", "none"] = "procedural"
    mood: str = "neutral"
    """Clima da trilha (neutral, upbeat, inspiring, lofi, corporate, playful, calm, epic...; ver `media/audio.py`)."""
    volume_db: float = Field(default=-22, ge=-60, le=0)
    ducking: bool = True


class SfxSpec(StrictModel):
    auto: bool = True
    pack: str = "basic"
    volume_db: float = Field(default=-10, ge=-60, le=6)


class AudioSpec(StrictModel):
    music: MusicSpec = MusicSpec()
    sfx: SfxSpec = SfxSpec()
    loudness_lufs: float = Field(default=-14, ge=-30, le=-5)


class ThumbnailSpec(StrictModel):
    template: Literal["texto-grande-esquerda", "texto-centro", "texto-baixo", "sem-texto"] = "texto-grande-esquerda"
    variations: int = Field(default=3, ge=1, le=6)
    per_language: bool = True
    font: str = "Bebas Neue"
    color: str = "#FFFFFF"
    accent: str = "#FFD400"
    # --- Pacote (título e thumb antes do roteiro) e compositor por camadas. Todos com padrão: os estilos gravados
    # antes deles continuam validando (o modelo é estrito).
    templates: list[str] = ["heroi-palavra", "numero-lista", "avatar-reage"]
    """Templates do compositor, em ordem de preferência (ids de `THUMB_TEMPLATES`)."""
    title_candidates: int = Field(default=5, ge=3, le=8)
    thumb_candidates: int = Field(default=3, ge=2, le=4)
    presenter: bool = True
    """Usa o avatar do apresentador na thumb quando o canal o tem ligado (o canal é quem liga; padrão desligado)."""
    palette: dict[str, str] = dict(DEFAULT_THUMB_PALETTE)
    logo_asset: str | None = None
    """Id do ativo do logo na biblioteca de thumbs do canal."""
    allow_editorial: bool = False
    """Libera frame oficial e key art na thumb (com aviso de direitos). O canal pode ligar/desligar por cima
    (`style_bible["thumbs"].allow_editorial`)."""
    gate_package: bool = True
    """Projeto longo novo para na etapa do pacote. Ignorado (vale False) quando o formato efetivo é Short."""

    @field_validator("templates")
    @classmethod
    def _templates(cls, value: list[str]) -> list[str]:
        for item in value:
            if item not in THUMB_TEMPLATES:
                raise ValueError(f"template de thumb desconhecido: {item} (válidos: {', '.join(THUMB_TEMPLATES)})")
        return list(dict.fromkeys(value))

    @field_validator("palette")
    @classmethod
    def _palette(cls, value: dict[str, str]) -> dict[str, str]:
        for key, color in value.items():
            if not re.match(r"^#[0-9A-Fa-f]{6}$", color):
                raise ValueError(f"cor inválida na paleta da thumb: {key}={color} (use #RRGGBB)")
        return {**DEFAULT_THUMB_PALETTE, **value}


def package_gate_default(style: StyleSpec) -> bool:
    """O gate `package` de um projeto NOVO: ligado no longo quando o estilo pede; nunca no Short. Passe o estilo
    efetivo (depois de `style_overrides`): um Short derivado pode usar um estilo longo com override de formato."""
    return style.format.type != "short" and style.thumbnail.gate_package


class VariationSpec(StrictModel):
    seed_scope: Literal["video", "channel"] = "video"
    avoid_repeat_last: int = Field(default=5, ge=0, le=50)


class PublishTarget(StrictModel):
    platform: Literal["youtube", "tiktok", "instagram", "facebook", "threads", "x"]
    driver: Literal["youtube_native", "instagram_native", "buffer", "manual_helper", "uploadpost"] = "manual_helper"
    privacy: str | None = None
    schedule: str | None = None


class PublishSpec(StrictModel):
    targets: list[PublishTarget] = [PublishTarget(platform="youtube", driver="youtube_native", privacy="private")]
    ai_label: Literal["auto", "always", "never"] = "auto"


class StyleSpec(StrictModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9\-]{1,80}$")
    name: str
    description: str = ""
    family: Family = Family.still_cinema
    families_mix: list[Family] = []
    structure: Structure = Structure.none
    tags: list[str] = []
    format: FormatSpec = FormatSpec()
    languages: LanguagesSpec = LanguagesSpec()
    script: ScriptSpec = ScriptSpec()
    voice: VoiceSpec = VoiceSpec()
    art: ArtSpec = ArtSpec()
    edit: EditSpec = EditSpec()
    audio: AudioSpec = AudioSpec()
    thumbnail: ThumbnailSpec = ThumbnailSpec()
    variation: VariationSpec = VariationSpec()
    publish: PublishSpec = PublishSpec()

    @model_validator(mode="after")
    def _mix_contains_family(self) -> StyleSpec:
        if self.families_mix and self.family not in self.families_mix:
            self.families_mix = [self.family, *self.families_mix]
        return self

    def all_families(self) -> list[Family]:
        return self.families_mix or [self.family]


# No Short, os valores da gramática e da política que estão no padrão do longo trocam por estes (ADR 0004 §3.0).
SHORT_GRAMMAR_DEFAULTS: dict[str, float] = {"shot_median_s": 1.6, "max_still_s": 3.0, "sfx_per_min": 6.0}
SHORT_SOURCES_DEFAULTS: dict[str, float] = {"ai_max_share": 0.30}


def _short_swap[M: StrictModel](model: M, swaps: dict[str, float]) -> M:
    fields = type(model).model_fields
    update = {k: v for k, v in swaps.items() if getattr(model, k) == fields[k].default}
    return model.model_copy(update=update) if update else model


def _measured(style: StyleSpec) -> bool:
    """A gramática e a política saíram do perfil medido de uma referência (`profile_refs`): valor igual ao padrão do
    longo ali é medida, não "não escolhido", e o Short não troca (o estilo da referência já grava os do Short)."""
    return bool(style.edit.grammar.profile_refs)


def grammar_for(style: StyleSpec) -> EditGrammar:
    """A gramática efetiva do estilo. No Short, o que está no valor padrão troca: mediana 1,6 s, `max_still_s` 3 s e
    6 SFX/min. Valor escolhido (diferente do padrão) fica, e gramática medida (`profile_refs`) não troca nada."""
    grammar = style.edit.grammar
    if style.format.type != "short" or _measured(style):
        return grammar
    return _short_swap(grammar, SHORT_GRAMMAR_DEFAULTS)


def sources_for(style: StyleSpec) -> SourcePolicy:
    """A política de fontes efetiva. No Short, o teto de IA no padrão (0,20) vira 0,30 (menos com `profile_refs`)."""
    policy = style.art.sources
    if style.format.type != "short" or _measured(style):
        return policy
    return _short_swap(policy, SHORT_SOURCES_DEFAULTS)


def treatment_pool(style: StyleSpec) -> dict[str, float]:
    """Pesos do tratamento das cenas de imagem: os do estilo ou, sem eles, um por família com variação
    (família sem variação conta como "plain"). Só "plain" no resultado: imagem com câmera, como sempre."""
    if style.edit.treatments:
        return {k: v for k, v in style.edit.treatments.items() if v > 0}
    pool: dict[str, float] = {}
    for family in style.all_families():
        key = FAMILY_TREATMENTS.get(family, "plain")
        pool[key] = pool.get(key, 0.0) + 1.0
    return pool


# Formatos de conteúdo com alto risco de desmonetização/remoção (README §5.6).
BLOCKED_TAGS: dict[str, str] = {
    "reddit-gameplay": "histórias do Reddit sobre gameplay (conteúdo reutilizado)",
    "talking-animals": "micro-dramas com animais ou objetos falantes",
    "brainrot": "'brainrot' e personagens absurdos de IA",
    "fake-trailer": "trailers falsos",
    "ai-expert-persona": "persona de IA dando conselho de saúde, finanças ou direito",
    "fabricated-true-crime": "true crime ou história inventados apresentados como reais",
}


def policy_warnings(style: StyleSpec) -> list[str]:
    """Avisos de política de monetização para um estilo."""
    warnings: list[str] = []
    for tag in style.tags:
        if tag in BLOCKED_TAGS:
            warnings.append(f"Bloqueado para canal monetizado: {BLOCKED_TAGS[tag]}.")
    if style.art.photoreal:
        warnings.append("Arte fotorrealista: o rótulo de conteúdo sintético será ligado em todas as plataformas.")
    if Family.ai_video in style.all_families():
        warnings.append("Vídeo IA é pago e deve ficar restrito a poucos planos-chave.")
    if len(style.edit.camera) == 1 and len(style.edit.transitions) == 1 and not needs_blender(style):
        # (no 3D de blocos a câmera e os cortes são do motor 3D: o estilo só emenda os trechos)
        warnings.append("Pouca variação de câmera e transições: risco de parecer template repetido.")
    if style.edit.grammar.meme_viral:
        warnings.append("Memes virais de terceiros no automático: podem gerar reivindicação (Content ID); uso por sua "
                        "conta.")
    if style.thumbnail.allow_editorial:
        warnings.append("Material oficial na capa: o dono pode reivindicar os direitos (Content ID); uso por sua conta.")
    implemented = implemented_families()
    unsupported = [f for f in style.all_families() if f not in implemented]
    if unsupported:
        names = ", ".join(FAMILY_LABELS[f] for f in unsupported)
        warnings.append(f"Famílias ainda não implementadas no renderer (usarão o modo imagens paradas): {names}.")
    return warnings
