"""Build do vídeo: executa o grafo de artefatos e regenera só o que mudou (README §6.3).

Etapas:
  A. narração (TTS) por segmento/idioma e imagens por cena  → caros, em paralelo
  B. alinhamento por palavra, timeline, trilha, SFX e mix     → locais
  C. render dos blocos (Remotion)                             → só no modo "final"
  D. montagem final, legendas SRT e thumbnail                 → só no modo "final"

Cada artefato tem hash das entradas; se já existe no cache, é reaproveitado.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any, Literal

from PIL import Image

from studio.config import get_settings
from studio.core import edit_resolve
from studio.core.graph.store import ArtifactStore
from studio.core.hashing import hash_file, hash_obj, seed_from
from studio.core.project import characters as characters_mod
from studio.core.project import service
from studio.core.project.document import (
    ArtDirection,
    Character,
    MediaRef,
    Presenter,
    ProjectDoc,
    Scene,
    Visual,
)
from studio.core.project.media_edit import scene_label
from studio.core.project.pool import Pool, PoolItem
from studio.core.speech import (
    SPEECH_VERSION,
    PronunciationEntry,
    SpeechPlan,
    pronunciation_of,
    script_words,
    speech_plan,
)
from studio.core.styles.library import get_style
from studio.core.styles.schema import StyleSpec, grammar_for, needs_blender
from studio.core.styles.visual import composition_text, language_prefix, rotate_variant, shot_text
from studio.core.timeline import (
    PARALLAX,
    NarrationClip,
    build_timeline,
    chunk_timeline,
    edit_pool,
    normalize_words,
    scene_motion,
)
from studio.db import session_scope
from studio.media import audio as audio_mod
from studio.media import audio_check, music_library, sfx_library, text_regions, voice_clean
from studio.media import depth as depth_mod
from studio.media import lut as lut_mod
from studio.media.ffmpeg import read_wav, wav_duration
from studio.media.real_media import CONTAIN_RATIO, EDITORIAL_WARNING, anchor_for, fit_media, resolve_fit
from studio.media.render import get_render_client, renderer_version
from studio.media.thumbnail import make_thumbnail
from studio.media.video import assemble
from studio.models import Channel
from studio.providers import kokoro, registry
from studio.providers.align import map_to_script, narration_problems, word_error_rate
from studio.providers.base import Word
from studio.workers.pipeline import cenas3d, dubbing, video_clips, voice_pace
from studio.workers.pipeline.lighting import names_light, strip_light

log = logging.getLogger(__name__)

Mode = Literal["preview", "final"]

_codex_lock = threading.Lock()
# Geradores por CLI do plano (Codex, Antigravity): um pedido por vez em cada um, cada um com a sua trava.
_CLI_IMAGE_LOCKS = {"codex_cli": _codex_lock, "antigravity_cli": threading.Lock()}
# Segundos por imagem na estimativa do plano de geração (os outros geradores: 12 s).
_IMAGE_SECONDS = {"codex_cli": 40, "antigravity_cli": 40}
# Tipos de cena que não desenham o VisualLayer (o documento é um cartão com a imagem parada): sem parallax.
NO_VISUAL_LAYER_KINDS = frozenset({"document"})
_depth_lock = threading.Lock()  # mesma imagem em duas cenas: um mapa e um jogo de camadas só
_media_lock = threading.Lock()  # duas cenas com a mesma mídia real não recortam nem gravam o mesmo cache ao mesmo tempo
_key_locks: dict[str, threading.Lock] = {}
_key_locks_guard = threading.Lock()


@lru_cache(maxsize=4096)
def _speech_plan(text: str, lang: str, entries: tuple[str, ...], local: bool) -> SpeechPlan:
    """`speech_plan` guardado: a mesma fala é consultada várias vezes por build e a cada edição na Timeline."""
    return speech_plan(text, lang, [PronunciationEntry.model_validate_json(e) for e in entries], auto=local)


def _key_lock(key: str) -> threading.Lock:
    """Trava por chave de cache: o trabalho demorado (FFmpeg) de uma chave não segura as outras."""
    with _key_locks_guard:
        return _key_locks.setdefault(key, threading.Lock())


_clip_seconds_cache: dict[tuple[str, int, int], float] = {}


def _clip_seconds(path: Path) -> float | None:
    """Duração do proxy de um clipe real pelo ffprobe, com cache pelo caminho, tamanho e data do arquivo. None: sem
    ffprobe ou arquivo ilegível."""
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _clip_seconds_cache:
        try:
            from studio.media.ffmpeg import duration_of

            _clip_seconds_cache[key] = round(duration_of(path), 3)
        except Exception as exc:  # noqa: BLE001 - sem duração: o clipe fica no pôster, com aviso
            log.warning("duração do clipe %s: %s", path, exc)
            return None
    return _clip_seconds_cache[key] or None


class BuildCancelled(Exception):
    pass


class BuildError(RuntimeError):
    pass


@dataclass
class BuildStats:
    generated: dict[str, int] = field(default_factory=dict)
    reused: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0
    noncommercial: set[str] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def hit(self, kind: str, reused: bool, cost: float = 0.0) -> None:
        with self.lock:
            bucket = self.reused if reused else self.generated
            bucket[kind] = bucket.get(kind, 0) + 1
            self.cost_usd += cost


class ProgressSink:
    """Recebe progresso (0..1) e mensagens; o JobRunner implementa isso."""

    def progress(self, fraction: float, message: str = "") -> None:  # pragma: no cover - interface
        pass

    def cancelled(self) -> bool:  # pragma: no cover - interface
        return False

    @property
    def job_id(self) -> str | None:  # pragma: no cover - interface
        return None


# Bíblias dos estilos antes de tirar delas a hora do dia, o céu e a luz fixa (a imagem dirigida não usa a bíblia). A
# cena antiga (sem linguagem) continua com o prompt de antes e a mesma chave de cache: nada é gerado de novo.
_LEGACY_BIBLES: dict[str, str] = {
    "cores saturadas e neon, contraste limpo, sem grão":
        "cores saturadas de pôr do sol e neon, contraste limpo, luz de fim de tarde, sem grão",
    "pintura clássica a óleo, estátuas de mármore greco-romanas, templos e paisagens mediterrâneas, tons quentes, "
    "atmosfera serena e contemplativa":
        "pintura clássica a óleo, estátuas de mármore greco-romanas, templos e paisagens mediterrâneas, luz dourada do "
        "amanhecer, céu aberto e tons quentes, atmosfera serena e contemplativa",
    "pintura digital histórica realista e luminosa, cores naturais da época, luz natural suave, cenas amplas de "
    "cidades, mercados, paisagens e pessoas comuns, figurinos e arquitetura fiéis ao período":
        "pintura digital histórica realista e luminosa, cores naturais da época, luz do dia suave, cenas amplas de "
        "cidades, mercados, paisagens e pessoas comuns, figurinos e arquitetura fiéis ao período",
    "pintura editorial luminosa e realista, cenas de cada fase da vida e da época, lugares, objetos e paisagens "
    "marcantes, cores naturais, luz natural suave; a pessoa retratada aparece de costas, em silhueta ou à distância":
        "pintura editorial luminosa e realista, cenas de cada fase da vida e da época, lugares, objetos e paisagens "
        "marcantes, cores naturais, luz suave de janela; a pessoa retratada aparece de costas, em silhueta ou à distância",
    "pintura a óleo sombria e cinematográfica, paleta azul petróleo e dourado envelhecido, pouca luz, contraste "
    "dramático, grão de tela":
        "pintura a óleo sombria e cinematográfica, paleta azul petróleo e dourado envelhecido, luz de vela, contraste "
        "dramático, grão de tela",
    "fotografia granulada de câmera VHS, corredores vazios, luz fluorescente doentia, espaços liminares, cores "
    "lavadas, sem pessoas nítidas":
        "fotografia noturna granulada de câmera VHS, corredores vazios, luz fluorescente doentia, espaços liminares, "
        "cores lavadas, sem pessoas nítidas",
    "estética noir de arquivo policial, fotografias antigas em preto e branco, papel envelhecido, mesa de "
    "investigação, luz baixa e contrastada, sem rostos identificáveis":
        "estética noir de arquivo policial, fotografias antigas em preto e branco, papel envelhecido, mesa de "
        "investigação, luz de luminária, sem rostos identificáveis",
}  # fmt: skip


def compose_image_prompt(style: StyleSpec, prompt: str) -> str:
    banned = ", ".join(style.art.banned)
    bible = _LEGACY_BIBLES.get(style.art.bible, style.art.bible)
    return (
        f"{prompt.strip().rstrip('.')}. Estilo visual: {bible}. "
        f"Sem nenhum texto, letra, número, legenda ou marca d'água. Evitar: {banned}."
    )


ORIGINAL_ONLY = "Original designs only: no logos, no brand typography, no official characters, no game interface"


def directed_variant(art: ArtDirection, visual: Visual, *, one_language: bool = False
                     ) -> tuple[str | None, str | None, str | None]:
    """Plano, composição e linguagem da imagem dirigida: "Outra imagem" (variation) gira os três. Com `one_language`
    (storyboard novo: um estilo de IA por vídeo) a linguagem não gira: a variação muda plano e composição e fica na
    técnica das outras imagens (girar levava a imagem de "key_art" para "render_3d" no meio do vídeo)."""
    languages = [] if one_language else art.languages
    return rotate_variant(visual.shot, visual.composition, visual.language, languages, visual.variation)


def media_pending(media: MediaRef | None) -> bool:
    """Mídia do acervo que o storyboard escolheu e ainda não foi anexada: `pool_id` sem arquivo (`asset`/`video`).
    Espelho de `media_pool.is_pending`. Enquanto pendente, o build mostra o prompt de reserva da cena (com aviso)."""
    return media is not None and bool(media.pool_id) and not media.asset and not media.video


def lean_prompts(doc: ProjectDoc) -> bool:
    """O documento saiu do storyboard do ADR 0004 (alguma cena com marca de edição, motivo de IA ou item do acervo)?
    Só nele o prompt da IA deixa de levar mundo, cores e tratamento em toda imagem (`wants_world`); projeto antigo só
    muda com storyboard novo ou "Reeditar" (ADR 0004 §2), então "Outra imagem" e as variações continuam iguais."""
    return any(s.mark is not None or s.visual.ai_reason or (s.visual.media is not None and s.visual.media.pool_id)
               for s in doc.scenes)


def wants_world(art: ArtDirection, visual: Visual) -> bool:
    """O mundo e as cores de destaque da direção entram no prompt desta imagem? Só quando a cena declara entidade (o
    personagem ou o lugar que volta precisa do mesmo mundo) ou quando a direção é do usuário (ele pediu). Fora disso,
    cada imagem de IA fica com o sujeito dela: o mesmo "World"/"Accent colors" em toda imagem é o que deixa as
    ilustrações iguais demais entre si, a assinatura de IA (ADR 0004). O tratamento (a técnica: pintura, traço, grão)
    entra sempre (`compose_directed_prompt`): sem ele, cada imagem saía numa técnica (pintura, cozy, neon 3D, anime) no
    mesmo vídeo."""
    return bool(visual.entities) or art.source == "user"


def compose_directed_prompt(style: StyleSpec, art: ArtDirection, visual: Visual, *, lean: bool = False,
                            treatment: bool = True) -> str:
    """Prompt em camadas da cena dirigida: enquadramento, linguagem, sujeito, entidades e o mundo do vídeo.

    A bible do estilo não entra (a direção já adaptou o tratamento ao assunto) e o "sem texto" vai no
    envelope do gerador de imagem. A paleta entra como cores de destaque, não como a cor da imagem toda. Quando o
    prompt da cena já diz a hora, o clima ou a luz, a hora, o clima e o céu saem do mundo, das aparências e da
    paleta, e a luz sai também do tratamento (direção antiga com "golden hour" não pinta todas as imagens iguais).
    A direção definida pelo usuário fica como ele escreveu. Com `lean` (documento do storyboard novo,
    `lean_prompts`), mundo e cores só entram quando `wants_world`; o tratamento entra sempre: é o estilo de IA do
    vídeo (um só, o do canal), e sem ele o gerador escolhia uma técnica por imagem (QA do prj_gq4krrs11w). Sem `lean`,
    o prompt de antes do ADR 0004. Com `lean` a linguagem também não gira nas variações (`directed_variant`).
    `treatment=False` só remonta o prompt enxuto de antes desta regra (sem tratamento e com a linguagem girando), para
    achar no cache a imagem já gerada com ele (`Builder.image_keys`).
    """
    shot, composition, language = directed_variant(art, visual, one_language=lean and treatment)
    if lean and not wants_world(art, visual):
        art = art.model_copy(update={"world": "", "palette": [], "treatment": art.treatment if treatment else ""})
    framing = ", ".join(t for t in (shot_text(shot), composition_text(composition)) if t)
    own_light = art.source != "user" and names_light(visual.prompt)

    def keep(text: str, *, light: bool = False) -> str:
        return strip_light(text, light=light) if own_light else text.strip()

    looks = [keep(e.look) for e in (art.entity(i) for i in visual.entities) if e and e.look.strip()]
    palette = [c for c in (keep(x) for x in art.palette if x.strip()) if c]
    world, treatment = keep(art.world), keep(art.treatment, light=True)
    avoid = list(dict.fromkeys(x.strip() for x in (*style.art.banned, *art.avoid) if x and x.strip()))
    parts = [
        framing[:1].upper() + framing[1:],
        language_prefix(language),
        visual.prompt.strip(),
        "; ".join(look for look in looks if look),
        f"World: {world}" if world else "",
        f"Accent colors: {', '.join(palette)}" if palette else "",
        f"Treatment: {treatment}" if treatment else "",
        ORIGINAL_ONLY,
        f"Avoid: {', '.join(avoid)}" if avoid else "",
    ]
    return ". ".join(p.strip().rstrip(".") for p in parts if p and p.strip().rstrip(".")) + "."


def legacy_directed_prompt(style: StyleSpec, art: ArtDirection, visual: Visual) -> str:
    """Prompt da cena dirigida de antes ("Palette:", com a direção inteira, sem tirar a luz). Só serve para achar no
    cache a imagem já gerada com ele (ver `Builder.cached_image`): a prévia aprovada não muda na renderização e a
    cena antiga não é gerada de novo. Imagem nova (cena nova, "Outra imagem", prompt editado) usa o prompt novo."""
    shot, composition, language = directed_variant(art, visual)
    framing = ", ".join(t for t in (shot_text(shot), composition_text(composition)) if t)
    looks = [e.look.strip() for e in (art.entity(i) for i in visual.entities) if e and e.look.strip()]
    avoid = list(dict.fromkeys(x.strip() for x in (*style.art.banned, *art.avoid) if x and x.strip()))
    palette = [c.strip() for c in art.palette if c.strip()]
    parts = [framing[:1].upper() + framing[1:], language_prefix(language), visual.prompt.strip(), "; ".join(looks),
             f"World: {art.world.strip()}" if art.world.strip() else "",
             f"Palette: {', '.join(palette)}" if palette else "",
             f"Treatment: {art.treatment.strip()}" if art.treatment.strip() else "",
             ORIGINAL_ONLY, f"Avoid: {', '.join(avoid)}" if avoid else ""]
    return ". ".join(p.strip().rstrip(".") for p in parts if p and p.strip().rstrip(".")) + "."


# Cadeias de imagem de versões anteriores. A chave do cache das imagens incluía a cadeia de provedores, e trocar
# a cadeia (ex.: tirar os provedores pagos) escondia imagens já geradas, que eram geradas de novo gastando cota.
# A chave nova não depende da cadeia; estas só servem para achar o que foi guardado com a chave antiga.
_LEGACY_IMAGE_CHAINS: tuple[list[str], ...] = (
    ["codex_cli", "bfl_flux", "fal_image", "openai_image", "placeholder"],
)


def image_key(inputs: dict[str, Any]) -> str:
    """Chave da imagem no cache: o que define a imagem (prompt, tamanho, semente), não quem pode gerá-la."""
    return hash_obj({**{k: v for k, v in inputs.items() if k != "chain"}, "key": 2})


def scene_needs_image(scene: Scene) -> bool:
    """A cena gera imagem própria? (cena que reaproveita a imagem de outra não gera; ver `ProjectDoc.reuse_root`).
    Cena com mídia real mostra a mídia: o prompt fica de reserva e nada é gerado."""
    visual = scene.visual
    if visual.media is not None:
        return False
    if visual.reuse_of:
        return False
    if visual.type in ("none", "upload"):
        return False
    if scene.kind == "text" and not visual.prompt:
        return False
    if scene.kind == "map":
        return False  # o mapa ocupa a tela inteira: a imagem nunca apareceria (o prompt fica para quando voltar a imagem)
    return bool(visual.prompt or visual.query)


def scenes_without_direction(doc: ProjectDoc) -> list[str]:
    """Cenas dirigidas que perderam a direção de arte (o estilo foi trocado e as cenas não foram refeitas).

    Gerar essas imagens agora usaria o prompt antigo e jogaria a cota fora: elas seriam refeitas com as cenas.
    """
    if doc.art is not None:
        return []
    return [s.id for s in doc.ordered_scenes()
            if s.visual.language and scene_needs_image(s) and not s.visual.asset and s.visual.type != "stock"]


DIRECTION_MISSING = "O estilo do projeto mudou e as cenas ficaram sem direção de arte: refaça as cenas antes de gerar as imagens."


def branch_outputs_dir(outputs_dir: Path, project_id: str, branch: str | None) -> Path:
    """Pasta de saída do projeto (principal) ou de um ramo A/B (`ramos/<nome>`), sem o idioma."""
    base = outputs_dir / project_id
    return base / "ramos" / branch if branch and branch != service.MAIN_BRANCH else base


W_VOICE, W_CACHED, W_IMAGE, W_ALIGN, W_MIX, W_CHUNK, W_FINAL, W_THUMB = 2, 0.2, 4, 0.5, 2, 10, 2, 1
"""Quanto cada parte do build pesa na barra de andamento (o que demora é gravar, gerar imagem e renderizar os blocos; o
que já está no cache quase não anda)."""


def music_key(doc: ProjectDoc, style: StyleSpec) -> str:
    """O que decide a escolha das faixas (volume não conta): mudou, o que tocou antes não vale mais."""
    cues = [c.model_dump(mode="json", exclude={"volume_db"}) for c in doc.music]
    spec = style.audio.music
    return hash_obj({"cues": cues, "source": spec.source, "mood": spec.mood})[:16]


class Builder:
    _lean: bool | None = None
    cover_error = ""
    """Por que a capa pelo pacote não saiu (`package_thumbnail`)."""
    pending_media: tuple[str, ...] | list[str] = ()
    """Cenas cuja mídia do acervo ainda não foi anexada (o build mostra a reserva delas)."""
    keep_voice: bool = False
    """Prévia com a voz final quando ela já está toda gravada (`recorded_voice`): a Timeline atualiza o áudio de um
    vídeo já renderizado sem trocar a narração pela voz local."""

    def __init__(self, project_id: str, *, mode: Mode = "preview", langs: list[str] | None = None,
                 version: int | None = None, sink: ProgressSink | None = None, branch: str | None = None,
                 keep_voice: bool = False) -> None:
        self.project_id = project_id
        self.mode = mode
        self.keep_voice = keep_voice
        self._recorded: dict[str, bool] = {}
        self.version = version
        # Ramo A/B: a saída vai para outputs/<projeto>/ramos/<nome>/<idioma> e não pisa na da principal.
        self.branch = branch if branch and branch != service.MAIN_BRANCH else None
        self.doc: ProjectDoc = service.get_doc(project_id, version)
        self.style: StyleSpec = get_style(self.doc.style_id, self.doc.style_overrides)
        self.langs = langs or list(self.doc.languages)
        self.sink = sink or ProgressSink()
        self.store = ArtifactStore()
        self.settings = get_settings()
        self.stats = BuildStats()
        self.warnings: list[str] = []
        self.lut_graded: dict[str, str] = {}  # imagem original → versão com o LUT do estilo (lut_images)
        # Camada de edição (ADR 0004): o acervo dos subplanos e o arquivo de cada um como o renderer recebe.
        self.edit_pool: Pool | None = None
        self.shot_files: dict[str, str | None] | None = None
        self.music_used: dict[str, Any] | None = None
        self.free_music_checked: set[str] = set()  # climas já conferidos neste build (`fetch_free_music`)
        self.pace: dict[str, dict[str, Any]] = {}  # ritmo da prévia pela voz final, por idioma (`voice_pace`)
        self.bg_proxies: list[dict[str, Any]] = []  # proxies do vídeo de fundo (a capa sem imagem usa um quadro)
        self.covers: dict[str, str] = {}  # como a capa de cada idioma saiu (`thumbs.cover_state`): vai no resultado
        self._done = 0
        self._total = 1
        self._progress_lock = threading.Lock()
        self.multi_track = dubbing.is_multi_track(self.style, self.doc)
        if self.multi_track:
            # Modo B: a imagem é a do idioma principal e serve a todas as faixas. O principal sempre entra (é a
            # referência do tempo) e nada de legenda queimada: as legendas vão como faixas de closed caption.
            primary = self.doc.primary_language
            if primary not in self.langs:
                self.langs = [primary, *self.langs]
            self.style.edit.captions.style = "none"
        self._pronunciation: list[PronunciationEntry] | None = None
        self._settle_pending_media()

    @property
    def lean(self) -> bool:
        """Prompt de IA do storyboard novo (`lean_prompts`), decidido com o documento como ele foi gravado. Builder
        montado sem `__init__` (atalhos de cache) decide na primeira consulta."""
        if getattr(self, "_lean", None) is None:
            self._lean = lean_prompts(self.doc)
        return bool(self._lean)

    def _settle_pending_media(self) -> None:
        """Mídia do acervo ainda pendente de anexo (`media_pending`): o build não tem arquivo para mostrar nem crédito
        para dar. A cena sai sem ela (com o prompt de IA de reserva, quando há; senão o fundo animado) e com um aviso
        por cena; `pending_media` guarda as cenas para o plano. `lean` (prompt do storyboard novo) é decidido antes,
        com o `pool_id` ainda na cena."""
        self._lean = lean_prompts(self.doc)
        pending = [s for s in self.doc.ordered_scenes() if media_pending(s.visual.media)]
        self.pending_media = [s.id for s in pending]
        if not pending:
            return
        doc = self.doc.model_copy(deep=True)
        for scene in doc.scenes:
            if scene.id in self.pending_media:
                scene.visual.media = None
        for scene in pending:
            what = ("a cena usa a imagem de IA de reserva" if scene_needs_image(doc.scene(scene.id))
                    else "a cena fica com o fundo animado")
            self.warnings.append(f"A mídia do acervo da {scene_label(self.doc, scene.id)} ainda não foi baixada; "
                                 f"{what}. Anexe a mídia na cena ou refaça as cenas.")
        self.doc = doc

    # ---------------------------------------------------------------------------------------
    # utilidades
    # ---------------------------------------------------------------------------------------
    def _check(self) -> None:
        if self.sink.cancelled():
            raise BuildCancelled("cancelado pelo usuário")

    def _tick(self, message: str, weight: float = 1) -> None:
        with self._progress_lock:
            self._done += weight
            fraction = self._fraction()
        self.sink.progress(fraction, message)

    def _fraction(self) -> float:
        """Quanto já foi (com a trava segura): nunca volta, e só o fim do job mostra 100%."""
        self._shown = max(getattr(self, "_shown", 0.0), min(0.99, self._done / max(1, self._total)))
        return self._shown

    def _say(self, message: str) -> None:
        with self._progress_lock:
            fraction = self._fraction()
        self.sink.progress(fraction, message)

    def _better_available(self, chain: list[str], used: str | None) -> bool:
        """Saída veio de um provedor de prévia, mas agora existe um melhor disponível na cadeia?"""
        if not used or used not in chain:
            return False
        provider = registry.get(used)
        if provider.info.commercial_use:
            return False
        for candidate in chain[: chain.index(used)]:
            ok, _ = registry.get(candidate).availability()
            if ok and not registry.quota_exhausted_today(candidate):
                return True
        return False

    def final_voice_only(self) -> bool:
        """No vídeo final, a narração só pode sair de voz que vai para o canal (nada de voz de teste)."""
        return self.mode == "final" and not self.settings.offline

    @staticmethod
    def final_chain(chain: list[str]) -> list[str]:
        return [p for p in chain if registry.get(p).info.commercial_use]

    def narrations_to_record(self) -> list[tuple[str, str, int]]:
        """Narrações que esta build ainda precisa gravar: (segmento, idioma, caracteres)."""
        missing = []
        final = self.final_voice_only()
        for lang in self.langs:
            for seg in self.doc.segments:
                inputs = self.narration_inputs(seg.id, lang)
                cached = self.store.lookup("tts", hash_obj(inputs))
                if not cached or (final and not cached.get("commercial", True)):
                    missing.append((seg.id, lang, len(inputs["text"])))
        return missing

    def check_final_voice(self) -> None:
        """Falha logo no início se o vídeo final precisa gravar narração e nenhuma voz final está disponível."""
        if not self.final_voice_only() or not self.narrations_to_record():
            return
        chain = self.final_chain(registry.resolve_chain("tts", self.style.voice.chain))
        reasons = []
        for provider_id in chain:
            provider = registry.get(provider_id)
            ok, reason = provider.availability()
            if ok and not registry.quota_exhausted_today(provider_id):
                return
            reasons.append(f"{provider.info.name}: {'cota esgotada hoje' if ok else reason}")
        detail = "; ".join(reasons) or "nenhuma voz final configurada"
        raise BuildError(
            f"A voz do vídeo final não está disponível ({detail}). Escolha outra voz final na aba Vídeo final ou "
            "tente de novo quando a cota voltar."
        )

    def _usage(self, result: Any) -> tuple[float, str, float]:
        return result.usage.units, result.usage.unit_name, result.usage.cost_usd

    def outputs_dir(self, lang: str) -> Path:
        path = branch_outputs_dir(self.settings.outputs_dir, self.project_id, self.branch) / lang
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ---------------------------------------------------------------------------------------
    # nós
    # ---------------------------------------------------------------------------------------
    def local_preview(self, lang: str) -> bool:
        """A narração desta build sai da voz local grátis (prévia) em vez da voz final?"""
        return (self.mode == "preview" and self.style.voice.preview.local and not self.settings.offline
                and kokoro.supports(lang) and not self.recorded_voice(lang))

    def recorded_voice(self, lang: str) -> bool:
        """Prévia pedida com a voz final (`keep_voice`) e todos os trechos já gravados com ela: nada é gravado de
        novo. Falta um trecho (texto editado): False, e a prévia inteira sai da voz local."""
        if not self.keep_voice:
            return False
        if lang not in self._recorded:
            found = (self.store.lookup("tts", hash_obj(self.narration_inputs(seg.id, lang, local=False)))
                     for seg in self.doc.segments)
            self._recorded[lang] = all(out is not None and out.get("commercial", True) for out in found)
        return self._recorded[lang]

    def _final_gender(self, voice: str | None, lang: str) -> str | None:
        if not voice:
            return None
        for provider_id in self.style.voice.chain[:1]:
            try:
                provider = registry.get(provider_id)
            except Exception:  # noqa: BLE001
                return None
            for option in getattr(provider, "voices", lambda _lang: [])(lang):
                if option.id == voice:
                    return option.gender
        return None

    def preview_voice(self, lang: str, speaker_voice: str | None = None) -> str | None:
        """Voz local do narrador (a escolhida ou uma do mesmo gênero da voz final). Personagens com voz própria
        ganham outra voz local, do gênero da voz final deles."""
        narrator = kokoro.pick_voice(lang, self.style.voice.preview.voice,
                                     self._final_gender(self.style.voice.voice, lang))
        if not speaker_voice or speaker_voice == self.style.voice.voice:
            return narrator
        return kokoro.pick_voice(lang, None, self._final_gender(speaker_voice, lang), avoid=narrator)

    @property
    def pronunciation(self) -> list[PronunciationEntry]:
        """Dicionário de pronúncia do canal do projeto (vazio sem canal)."""
        if getattr(self, "_pronunciation", None) is None:
            entries: list[PronunciationEntry] = []
            if self.doc.channel_id:
                with session_scope() as s:
                    row = s.get(Channel, self.doc.channel_id)
                    entries = pronunciation_of(row.settings) if row is not None else []
            self._pronunciation = entries
        return self._pronunciation

    def speech(self, text: str, lang: str, *, local: bool) -> SpeechPlan:
        """Texto falado: o dicionário do canal sempre; nas vozes locais, também números, datas, siglas e
        estrangeirismos por extenso (`core.speech`). A legenda continua com `text`."""
        plan = _speech_plan(text, lang, tuple(e.model_dump_json() for e in self.pronunciation), local)
        return SpeechPlan(plan.text, plan.spoken, list(plan.groups))

    def narration_inputs(self, seg_id: str, lang: str, *, local: bool | None = None) -> dict[str, Any]:
        """Entrada (e chave do cache) da narração do trecho. `local`: None segue a build (voz local na prévia);
        False dá a entrada da voz do vídeo final (o ritmo da prévia acha a gravação final pela chave dela); True, a
        da voz local."""
        seg = self.doc.segment(seg_id)
        text = seg.text_for(lang)
        speaker = self.style.script.speakers.get(seg.speaker)
        voice = (speaker.voice if speaker and speaker.voice else None) or self.style.voice.voice
        style_prompt = (speaker.style_prompt if speaker and speaker.style_prompt else None) or self.style.voice.style_prompt
        if self.local_preview(lang) if local is None else local:
            # Voz local: sem instrução de estilo (não há o que interpretar nem o que vazar no áudio).
            inputs = {
                "text": text,
                "lang": lang,
                "voice": self.preview_voice(lang, voice),
                "style_prompt": None,
                "speed": self.style.voice.speed,
                "chain": registry.resolve_chain("tts", registry.PREVIEW_TTS_CHAIN),
                "v": 2,
            }
            plan = self.speech(text, lang, local=True)
        else:
            inputs = {
                "text": text,
                "lang": lang,
                "voice": voice,
                "style_prompt": style_prompt,
                "speed": self.style.voice.speed,
                "chain": registry.resolve_chain("tts", self.style.voice.chain),
                # v2: novo pedido ao Gemini TTS e conferência de cada narração. As gravações antigas podiam ter a
                # instrução de estilo lida em voz alta, então não são reaproveitadas.
                "v": 2,
            }
            plan = self.speech(text, lang, local=False)
            if "elevenlabs" in inputs["chain"]:
                # Modelo da ElevenLabs na chave: trocar o modelo grava de novo só as narrações das cadeias com ela.
                from studio.providers.tts import ELEVEN_MODEL

                inputs["eleven_model"] = ELEVEN_MODEL
        if plan.changed:
            # Só quando o texto falado muda: as gravações de antes continuam valendo para os textos sem troca.
            inputs["spoken"] = plan.spoken
            inputs["speech_v"] = SPEECH_VERSION
        return inputs

    def narration(self, seg_id: str, lang: str) -> tuple[str, dict[str, Any]]:
        inputs = self.narration_inputs(seg_id, lang)
        if not inputs["text"].strip():
            raise BuildError(f"o segmento {seg_id} não tem texto em {lang} (traduza antes)")
        h = hash_obj(inputs)
        with self.store.building("tts", h):
            return self._narration(seg_id, lang, inputs, h)

    def _narration(self, seg_id: str, lang: str, inputs: dict[str, Any], h: str) -> tuple[str, dict[str, Any]]:
        cached = self.store.lookup("tts", h)
        final = self.final_voice_only()
        if cached and final and not cached.get("commercial", True):
            cached = None  # gravação com voz de teste (ex.: cota esgotada na prévia) não vai para o vídeo final
        if cached and self._stale_local_speech(cached, inputs["text"], lang):
            cached = None
        if cached and not self._better_available(inputs["chain"], cached.get("provider")):
            cached = self._clean_cached_tail(h, cached)
            self.stats.hit("tts", True)
            if not cached.get("commercial", True):
                self.stats.noncommercial.add(cached.get("provider", "?"))
            problems = self._recheck_wer(cached, inputs["text"], lang, cached.get("spoken"))
            if problems:
                self.warnings.append(
                    f"Narração de {seg_id} ({lang}) com problema: {'; '.join(problems)}. Ouça esse trecho antes "
                    "de publicar."
                )
            return h, cached
        out_dir = self.store.dir_for("tts", h)
        qa_spec = self.style.voice.qa
        wpm = self.style.script.words_per_minute.get(lang, 150)

        # O hash usa a cadeia completa (as gravações já feitas continuam valendo); no vídeo final, só as vozes que
        # podem ir para o canal entram: sem elas, a build falha antes (ver `check_final_voice`) em vez de cair na
        # voz do Windows.
        chain = self.final_chain(inputs["chain"]) if final else inputs["chain"]

        # Texto falado de cada tipo de voz: as locais recebem números, siglas etc. por extenso.
        plans = {local: self.speech(inputs["text"], lang, local=local) for local in (False, True)}

        def plan_for(provider: Any) -> SpeechPlan:
            return plans[bool(getattr(provider.info, "spoken_text", False))]

        def take(target: Path, style_prompt: str | None) -> dict[str, Any]:
            result, provider, _ = registry.run_chain(
                "tts",
                chain,
                lambda p: p.synthesize(text=plan_for(p).spoken, lang=lang, voice=inputs["voice"],
                                       style_prompt=style_prompt, speed=inputs["speed"], out_dir=target),
                usage_of=self._usage,
                project_id=self.project_id,
                job_id=self.sink.job_id,
            )
            plan = plan_for(provider)
            qa = self._qa(inputs["text"], lang, result.path, plan.spoken if plan.changed else None)
            heard = [w["text"] for w in qa["heard"]] if qa else None
            problems = narration_problems(qa["ref"] if qa else inputs["text"], heard, result.duration_s,
                                          style_prompt=inputs["style_prompt"], words_per_minute=wpm,
                                          speed=inputs["speed"] or 1.0)
            if qa and qa["wer"] > qa_spec.max_wer and not problems:
                problems.append(f"{qa['wer']:.0%} das palavras diferem do roteiro")
            return {"result": result, "provider": provider, "qa": qa, "problems": problems, "plan": plan}

        def rank(t: dict[str, Any]) -> tuple[bool, float]:
            return bool(t["problems"]), t["qa"]["wer"] if t["qa"] else 0.0

        best = take(out_dir, inputs["style_prompt"])
        attempts = 1
        # Voz que falou fora do roteiro é refeita. A última tentativa vai sem a instrução de estilo: é o único
        # pedido em que não há instrução para ler em voz alta.
        retries = max(qa_spec.retries, 2)
        while best["problems"] and not best["provider"].info.deterministic and attempts <= retries:
            self._check()
            last = attempts == retries
            style_prompt = None if last and inputs["style_prompt"] else inputs["style_prompt"]
            log.warning("narração de %s (%s) com problema (%s); tentativa %d", seg_id, lang,
                        "; ".join(best["problems"]), attempts + 1)
            again = take(out_dir / f"tentativa{attempts + 1}", style_prompt)
            attempts += 1
            if rank(again) < rank(best):
                best = again
        result, provider, qa, problems = best["result"], best["provider"], best["qa"], best["problems"]
        plan = best["plan"]
        # O lixo do fim da voz da API (o estouro do Gemini depois da última palavra) sai antes de ir para o vídeo.
        duration = result.duration_s
        if voice_clean.clean_tail(Path(result.path)):
            duration = wav_duration(Path(result.path))
        if problems:
            self.warnings.append(
                f"Narração de {seg_id} ({lang}) com problema depois de {attempts} tentativa(s): {'; '.join(problems)}. "
                "Ouça esse trecho antes de publicar."
            )
        output = {
            "path": self.store.rel(result.path),
            "duration": round(duration, 4),
            "tail_clean": voice_clean.VERSION,
            "words": [w.to_dict() for w in result.words] if result.words else None,
            "heard": qa["heard"] if qa else None,
            "qa": {"wer": round(qa["wer"], 4), "attempts": attempts, "ok": not problems} if qa else None,
            "problems": problems,
            "attempts": attempts,
            "provider": provider.info.id,
            "model": result.model,
            "commercial": provider.info.commercial_use,
            "files": [self.store.rel(result.path)],
        }
        if plan.changed:
            # O que a voz recebeu e o mapa para devolver os tempos às palavras do roteiro (a legenda).
            output["spoken"] = plan.spoken
            output["spoken_map"] = [list(g) for g in plan.groups]
        self.store.save("tts", h, output, provider.info.id, result.usage.cost_usd)
        self.stats.hit("tts", False, result.usage.cost_usd)
        if not provider.info.commercial_use:
            self.stats.noncommercial.add(provider.info.id)
        return h, output

    # --- ritmo da prévia pela voz final (`voice_pace`) ------------------------------------------------------------
    def _final_provider(self, chain: list[str]) -> str | None:
        """A voz que o vídeo final vai usar: a primeira da cadeia final disponível. A cota do dia não conta: a prévia
        mede o ritmo da voz, não se ela grava hoje (com a cota do Gemini esgotada, as prévias de 26/11 saíram sem o
        ritmo do final)."""
        for provider_id in self.final_chain(chain):
            try:
                ok, _ = registry.get(provider_id).availability()
            except Exception:  # noqa: BLE001 - provedor que não abre não conta
                continue
            if ok:
                return provider_id
        return None

    @staticmethod
    def _local_voice(provider_id: str) -> bool:
        """A gravação saiu de voz local (recebe o texto falado por extenso: Kokoro, Windows, Qwen3)?"""
        try:
            return bool(getattr(registry.get(provider_id).info, "spoken_text", False))
        except Exception:  # noqa: BLE001
            return False

    def preview_pace(self, lang: str, tts_out: dict[tuple[str, str], tuple[str, dict[str, Any]]], *,
                     learn: bool = True) -> tuple[dict[str, float], dict[str, Any] | None]:
        """Tempo de cada trecho da prévia com a voz local para durar o que vai durar no final, e o resumo para a
        timeline ({"tempo", "source"}). Fora da prévia com voz local: nada. Aprende a razão do par de vozes quando
        há trechos com as duas gravações (`learn=False`: só lê, para o rascunho da Timeline)."""
        if self.mode != "preview" or not self.local_preview(lang) or self.multi_track:
            return {}, None
        preview_s: dict[str, float] = {}
        final_s: dict[str, float | None] = {}
        keys: tuple[str, str] | None = None
        for seg in self.doc.segments:
            _h, out = tts_out[(seg.id, lang)]
            if not self._local_voice(str(out.get("provider") or "")):
                continue  # trecho que não saiu da voz local (cota, falha): fica como está
            preview_s[seg.id] = float(out["duration"])
            final_inputs = self.narration_inputs(seg.id, lang, local=False)
            fh = hash_obj(final_inputs)
            cached = self.store.lookup("tts", fh)
            if cached and cached.get("commercial", True):
                cached = self._clean_cached_tail(fh, cached)
                final_s[seg.id] = float(cached["duration"])
            else:
                final_s[seg.id] = None
            if keys is None:
                provider = (cached or {}).get("provider") or self._final_provider(final_inputs["chain"])
                if provider:
                    local_inputs = self.narration_inputs(seg.id, lang, local=True)
                    keys = (voice_pace.voice_key(str(out.get("provider")), local_inputs["voice"], lang,
                                                 local_inputs["speed"]),
                            voice_pace.voice_key(str(provider), final_inputs["voice"], lang, final_inputs["speed"]))
        if not preview_s or keys is None:
            return {}, None
        both = [sid for sid, d in final_s.items() if d]
        if both and learn:
            voice_pace.learn(keys[0], keys[1], sum(preview_s[sid] for sid in both),
                             sum(float(final_s[sid] or 0.0) for sid in both))
        tempos, source = voice_pace.plan(preview_s, final_s, voice_pace.learned_ratio(*keys))
        if not tempos:
            return {}, None
        total_p = sum(preview_s[sid] for sid in tempos)
        total_t = sum(preview_s[sid] / tempos[sid] for sid in tempos)
        return tempos, {"tempo": round(total_p / total_t, 3), "source": source}

    def paced(self, tts_hash: str, tts_out: dict[str, Any], tempo: float) -> tuple[str, str, float]:
        """A narração da prévia esticada por `tempo` (`atempo`, sem mudar o tom), em cache: (caminho, hash,
        duração)."""
        h = hash_obj({"tts": tts_hash, "tempo": round(tempo, 4), "v": 1})
        with self.store.building("pace", h):
            cached = self.store.lookup("pace", h)
            if cached and self.store.abs(cached["path"]).is_file():
                return cached["path"], h, float(cached["duration"])
            from studio.media.ffmpeg import to_wav

            out = to_wav(self.store.abs(tts_out["path"]), self.store.dir_for("pace", h) / "voice.wav", tempo=tempo)
            rel = self.store.rel(out)
            duration = round(wav_duration(out), 4)
            self.store.save("pace", h, {"path": rel, "files": [rel], "tempo": round(tempo, 4), "duration": duration},
                            "ffmpeg")
        return rel, h, duration

    def learn_pace(self, lang: str, tts_out: dict[tuple[str, str], tuple[str, dict[str, Any]]]) -> None:
        """No vídeo final: a razão do par de vozes pelos trechos que também têm a gravação da voz local no cache (a
        próxima prévia, deste projeto ou de outro com as mesmas vozes, já sai no ritmo do final)."""
        if self.mode != "final" or self.multi_track or not (self.style.voice.preview.local and kokoro.supports(lang)):
            return
        preview_total = final_total = 0.0
        keys: tuple[str, str] | None = None
        for seg in self.doc.segments:
            _h, out = tts_out[(seg.id, lang)]
            local_inputs = self.narration_inputs(seg.id, lang, local=True)
            local = self.store.lookup("tts", hash_obj(local_inputs))
            if not local or not out.get("provider") or self._local_voice(str(out["provider"])):
                continue
            preview_total += float(local["duration"])
            final_total += float(out["duration"])
            if keys is None:
                final_inputs = self.narration_inputs(seg.id, lang, local=False)
                keys = (voice_pace.voice_key(str(local.get("provider") or "local"), local_inputs["voice"], lang,
                                             local_inputs["speed"]),
                        voice_pace.voice_key(str(out["provider"]), final_inputs["voice"], lang, final_inputs["speed"]))
        if keys is not None:
            voice_pace.learn(keys[0], keys[1], preview_total, final_total)

    def _clean_cached_tail(self, h: str, cached: dict[str, Any]) -> dict[str, Any]:
        """Gravação guardada antes da limpeza do fim (`voice_clean`): corta o estouro do Gemini no próprio arquivo, uma
        vez, e acerta a duração no registro. Não grava de novo (sem cota) e não muda a chave: a próxima build já usa o
        áudio limpo."""
        if cached.get("tail_clean") == voice_clean.VERSION:
            return cached
        path = self.store.abs(str(cached.get("path") or ""))
        updated = {**cached, "tail_clean": voice_clean.VERSION}
        try:
            removed = voice_clean.clean_tail(path) if path.is_file() else 0.0
            if removed:
                updated["duration"] = round(wav_duration(path), 4)
                log.info("narração %s: %.3f s de lixo no fim cortados", h[:12], removed)
        except Exception as exc:  # noqa: BLE001 - sem a limpeza, a gravação vale como está
            log.warning("limpeza do fim da narração %s falhou: %s", h[:12], exc)
            return cached
        self.store.update_output("tts", h, updated)
        return updated

    def _stale_local_speech(self, cached: dict[str, Any], text: str, lang: str) -> bool:
        """Gravação de voz local (Kokoro, Windows, Qwen3: recebem o texto falado das vozes locais) feita com outro
        texto falado. A chave do cache só leva o texto das vozes de API (assim a ElevenLabs não regrava à toa), então
        uma linha do dicionário marcada "Só a voz local" que mudou depois da gravação só aparece aqui."""
        try:
            provider = registry.get(str(cached.get("provider") or ""))
        except Exception:  # noqa: BLE001 - provedor que saiu do app: a gravação vale como está
            return False
        if not getattr(provider.info, "spoken_text", False):
            return False
        plan = self.speech(text, lang, local=True)
        return cached.get("spoken") != (plan.spoken if plan.changed else None)

    def _recheck_wer(self, cached: dict[str, Any], text: str, lang: str, spoken: str | None = None) -> list[str]:
        """Problemas de uma narração já gravada, refazendo a conta do erro com os números por extenso (as gravações
        de antes de 14/11/2026 contavam "2025" × "dois mil e vinte e cinco" como erro)."""
        problems = list(cached.get("problems") or [])
        heard = cached.get("heard")
        if not problems or not heard:
            return problems
        suffix = "das palavras diferem do roteiro"
        if not any(p.endswith(suffix) for p in problems):
            return problems
        problems = [p for p in problems if not p.endswith(suffix)]
        said = [w["text"] for w in heard]
        wer = min(word_error_rate(ref, said, lang) for ref in (text, spoken) if ref)
        if wer > self.style.voice.qa.max_wer:
            problems.append(f"{wer:.0%} {suffix}")
        return problems

    def _qa(self, text: str, lang: str, audio_path: Path, spoken: str | None = None) -> dict[str, Any] | None:
        """Transcreve a narração e mede o erro contra o roteiro (só com o Whisper local instalado). Com o texto
        falado (voz local), vale o menor erro entre o roteiro e o texto falado (o Whisper escreve "FBI" ou "efe bê
        i"); `ref` é o que ficou mais perto do que foi ouvido."""
        if not self.style.voice.qa.enabled or self.settings.offline:
            return None
        try:
            whisper = registry.get("faster_whisper")
        except Exception:  # noqa: BLE001
            return None
        ok, _ = whisper.availability()
        if not ok:
            return None
        try:
            heard = whisper.transcribe(audio_path, lang)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 - QA nunca derruba o build
            log.warning("controle de qualidade da narração falhou: %s", exc)
            return None
        said = [w.text for w in heard]
        wer, ref = min((word_error_rate(r, said, lang), r) for r in (text, spoken) if r)
        return {"wer": wer, "ref": ref, "heard": [w.to_dict() for w in heard]}

    def align_inputs(self, seg_id: str, lang: str, tts_hash: str, tts_out: dict[str, Any]) -> dict[str, Any]:
        inputs = {"tts": tts_hash, "text": self.doc.segment(seg_id).text_for(lang),
                  "chain": registry.resolve_chain("align", None), "from_tts": bool(tts_out.get("words")),
                  "heard": bool(tts_out.get("heard")), "v": 2}
        if _spoken_text(tts_out):
            inputs["spoken"] = True
        return inputs

    def alignment(self, seg_id: str, lang: str, tts_hash: str, tts_out: dict[str, Any]) -> list[Word]:
        inputs = self.align_inputs(seg_id, lang, tts_hash, tts_out)
        text, chain = inputs["text"], inputs["chain"]
        spoken = _spoken_text(tts_out)
        h = hash_obj(inputs)
        cached = self.store.lookup("align", h)
        if cached and not (not tts_out.get("words") and not tts_out.get("heard") and self._better_available(chain, cached.get("provider"))):
            self.stats.hit("align", True)
            return [Word.from_dict(w) for w in cached["words"]]
        audio_path = self.store.abs(tts_out["path"])
        # A voz recebeu o texto falado ("dois mil e vinte e cinco"): alinha contra ele e devolve os tempos às
        # palavras do roteiro ("2025"), que são as da legenda.
        target = spoken or text
        if tts_out.get("words"):
            words = map_to_script(target, [Word.from_dict(w) for w in tts_out["words"]], audio_path)
            provider_id = "tts"
        elif tts_out.get("heard"):
            words = map_to_script(target, [Word.from_dict(w) for w in tts_out["heard"]], audio_path)
            provider_id = "faster_whisper"
        else:
            words, provider, _ = registry.run_chain(
                "align", chain, lambda p: p.align(audio_path=audio_path, text=target, lang=lang),
                project_id=self.project_id, job_id=self.sink.job_id,
            )
            provider_id = provider.info.id
        if spoken:
            words = script_words(text, words, tts_out["spoken_map"])
        self.store.save("align", h, {"words": [w.to_dict() for w in words], "provider": provider_id, "files": []}, provider_id)
        self.stats.hit("align", False)
        return words

    def image_inputs(self, scene: Scene) -> dict[str, Any] | None:
        if not scene_needs_image(scene):
            return None
        visual = scene.visual
        if visual.type == "stock":
            chain = registry.resolve_chain("image", ["pexels"])
            prompt = visual.query or visual.prompt
        else:
            chain = registry.resolve_chain("image", self.style.art.image_chain)
            if visual.language and self.doc.art is not None:
                # Personagem cadastrado: a descrição do cadastro entra no prompt (nunca o nome).
                art, visual = self.character_view(visual)
                prompt = compose_directed_prompt(self.style, art, visual, lean=self.lean)
            else:
                # Cena antiga (sem linguagem ou sem direção): o prompt de sempre, com a mesma chave de cache.
                prompt = compose_image_prompt(self.style, visual.prompt)
        inputs: dict[str, Any] = {
            "prompt": prompt,
            "width": self.style.format.width,
            "height": self.style.format.height,
            "seed": seed_from(visual.seed, visual.variation),
            "variation": visual.variation,
            "type": visual.type,
            "chain": chain,
        }
        refs = self.reference_images(scene)
        if refs:
            # Só quando há imagem âncora: as cenas sem personagem mantêm a chave de cache de antes. O nome do arquivo
            # já é o hash do conteúdo (trocar a imagem do personagem gera a cena de novo).
            inputs["references"] = [p.stem for p in refs]
        return inputs

    def character_view(self, visual: Visual) -> tuple[ArtDirection, Visual]:
        """Direção com a descrição atual dos personagens e a cena com a referência ao personagem em dia no prompt
        (editar a descrição não deixa "The tall woman" no prompt de quem virou homem idoso)."""
        assert self.doc.art is not None
        art = characters_mod.with_characters(self.doc.art, self.characters)
        if self.characters and visual.entities:
            from studio.workers.pipeline.characters import (
                current_prompt,  # import circular (storyboard_check)
            )

            prompt = current_prompt(visual.prompt, self.doc.art, self.characters, visual.entities)
            if prompt != visual.prompt:
                visual = visual.model_copy(update={"prompt": prompt})
        return art, visual

    def references_pending(self, chain: list[str], cached: dict[str, Any]) -> bool:
        """A imagem do cache saiu sem as imagens âncora (o gerador que as aceita estava sem cota ou fora do ar) e
        agora há na cadeia um gerador que as aceita disponível: gera de novo para manter o personagem."""
        if cached.get("references_used", True):
            return False
        for candidate in chain:
            provider = registry.get(candidate)
            if not provider.info.accepts_references:
                continue
            ok, _ = provider.availability()
            if ok and not registry.quota_exhausted_today(candidate):
                return True
        return False

    @cached_property
    def characters(self) -> list[Character]:
        """Personagens do projeto e do canal (lidos uma vez por build)."""
        try:
            return characters_mod.for_doc(self.doc)
        except Exception as exc:  # noqa: BLE001 - sem o canal, fica só o que está no projeto
            log.warning("não deu para ler os personagens do canal: %s", exc)
            return list(self.doc.characters)

    def reference_images(self, scene: Scene) -> list[Path]:
        """Imagens âncora dos personagens da cena (só cena dirigida de imagem de IA)."""
        visual = scene.visual
        if visual.type == "stock" or not visual.language or self.doc.art is None or not visual.entities:
            return []
        return characters_mod.reference_images(visual, self.characters, self.settings.data_dir)

    def image_keys(self, inputs: dict[str, Any], scene: Scene | None = None) -> list[str]:
        """Todas as chaves de cache em que a imagem desta cena pode estar (a atual primeiro, depois as antigas)."""
        variants = [inputs]
        visual = scene.visual if scene is not None else None
        if visual is not None and visual.type != "stock" and visual.language and self.doc.art is not None:
            # Com os personagens de agora: depois de editar a descrição, a imagem velha não é achada pelo prompt antigo.
            art, current = self.character_view(visual)
            # O prompt de antes do ADR 0004 (mundo, cores e tratamento em toda imagem): no documento do storyboard novo,
            # a imagem já gerada com ele continua valendo (a prévia aprovada não muda e nada gasta cota de novo).
            before = compose_directed_prompt(self.style, art, current)
            old = legacy_directed_prompt(self.style, art, current)
            # O prompt enxuto de antes do tratamento fixo (cada imagem na técnica dela): a prévia aprovada não muda.
            bare = compose_directed_prompt(self.style, art, current, lean=self.lean, treatment=False)
            for prompt in (bare, before, old):
                if all(prompt != v["prompt"] for v in variants):
                    variants.append({**inputs, "prompt": prompt})
        keys = [k for v in variants for k in (
            image_key(v), *(hash_obj({**v, "chain": chain}) for chain in (inputs["chain"], *_LEGACY_IMAGE_CHAINS)))]
        return list(dict.fromkeys(keys))

    def cached_image(self, inputs: dict[str, Any],
                     scene: Scene | None = None) -> tuple[str, dict[str, Any] | None]:
        """Chave da imagem e o que já existe no cache (também com a chave antiga). Entre as guardadas, prefere a
        que pode ir para o canal: uma imagem de teste guardada depois não esconde a imagem boa. A cena dirigida
        também acha a imagem gerada com o prompt de antes (`legacy_directed_prompt`); a imagem nova vai na chave nova."""
        h = image_key(inputs)
        found = None
        for key in self.image_keys(inputs, scene):
            cached = self.store.lookup("image", key)
            if cached and cached.get("commercial", True):
                return h, cached
            found = found or cached
        return h, found

    def media_image(self, scene: Scene) -> str | None:
        """A mídia real da cena no tamanho do vídeo (cache "media": recortar de novo é só tempo de máquina). None:
        notícia sem imagem (fundo animado) ou arquivo sumido (com aviso; nunca gera IA no lugar sem avisar)."""
        media = scene.visual.media
        if media is not None and not media.asset and media.video:
            poster = self.clip_poster(scene)
            media = media.model_copy(update={"asset": poster}) if poster else None
        if media is None or not media.asset:
            return None
        src = self.store.abs(media.asset)
        if not src.is_file():
            self.warnings.append(f"A mídia real da {scene_label(self.doc, scene.id)} sumiu da pasta de dados; a cena "
                                 "ficou sem imagem. Anexe de novo ou tire a mídia.")
            return None
        width, height = self.style.format.width, self.style.format.height
        fit = resolve_fit(media, width, height)
        anchor = anchor_for(width, height, self.style.edit.captions.position)
        inputs = {"media": media.asset, "size": [width, height], "fit": fit, "focus": media.focus or "center",
                  "anchor": anchor, "v": 1}
        h = hash_obj(inputs)
        # Trava: duas cenas com a mesma mídia (mesma chave) não recortam juntas nem gravam o mesmo cache duas vezes
        # (o banco recusaria a segunda e o build inteiro falharia). Recortar é rápido: a trava global sai barata.
        with _media_lock:
            cached = self.store.lookup("media", h)
            if cached:
                self.stats.hit("media", True)
                return cached["path"]
            out = fit_media(src, self.store.dir_for("media", h) / "image.jpg", width, height, fit=fit,
                            focus=media.focus, anchor_y=anchor)
            rel = self.store.rel(out)
            self.store.save("media", h, {"path": rel, "files": [rel], "source": media.source}, "pillow")
        self.stats.hit("media", False)
        return rel

    def clip_poster(self, scene: Scene) -> str | None:
        """Pôster JPEG do clipe real (`MediaRef.video`) sem `asset`: o quadro de entrada do trecho (cache "media").
        É a imagem da cena enquanto o renderer não toca o vídeo e o fundo do cartão sobre ela. None: sem o arquivo
        ou sem o FFmpeg (com aviso)."""
        media = scene.visual.media
        if media is None or not media.video:
            return None
        src = self.store.abs(media.video)
        if not src.is_file():
            self.warnings.append(f"O clipe real da {scene_label(self.doc, scene.id)} sumiu da pasta de dados; a cena "
                                 "ficou sem imagem. Anexe de novo ou tire a mídia.")
            return None
        h = hash_obj({"poster": media.video, "t": round(media.start_s, 3), "v": 1})
        # O FFmpeg (até 120 s) roda fora da trava global das mídias (que serializa os recortes de foto das outras
        # cenas): só a mesma chave espera, e a trava global cobre o lookup e o save do cache.
        with _key_lock(h):
            with _media_lock:
                cached = self.store.lookup("media", h)
                if cached:
                    return cached["path"]
                out = self.store.dir_for("media", h) / "poster.jpg"
            try:
                from studio.media.thumb_assets import extract_frame

                extract_frame(src, media.start_s, out)
            except Exception as exc:  # noqa: BLE001 - sem pôster a cena fica no fundo animado, com aviso
                self.warnings.append(f"O pôster do clipe real da {scene_label(self.doc, scene.id)} não saiu: {exc}")
                return None
            rel = self.store.rel(out)
            with _media_lock:
                self.store.save("media", h, {"path": rel, "files": [rel], "source": media.source}, "ffmpeg")
        return rel

    def real_clips(self) -> dict[str, dict[str, Any]]:
        """Clipes reais (`MediaRef.video`) das cenas de imagem que os mostram, no formato de `video_clips.build_clips`
        ({"path", "seconds"}) mais o nível do material (`prov`): a timeline passa o caminho ao renderer e emite o
        `prov` da cena, e o renderer toca o vídeo na cena de imagem de nível real (o pôster é o `src`, o quadro de
        entrada). `seconds` é a duração útil (`dur_s` ou, sem ela, a medida do proxy): o renderer congela no último
        quadro quando a cena é mais longa. Só o trecho que começa no início do proxy (`start_s` 0, o que o anexo do
        acervo grava: o proxy já é o trecho); outro ponto de entrada fica no pôster, com aviso (os subplanos, com
        `clipIn`, carregam o ponto de entrada). Cena sem clipe real fica fora: a timeline dela não muda."""
        from studio.core.sources import prov_of_media

        out: dict[str, dict[str, Any]] = {}
        for scene in self.doc.scenes:
            media = scene.visual.media
            if scene.kind != "image" or media is None or not media.video:
                continue
            src = self.store.abs(media.video)
            if not src.is_file():
                continue  # o aviso sai no pôster
            if media.start_s > 0.05:
                self.warnings.append(f"O clipe real da {scene_label(self.doc, scene.id)} começa no meio do arquivo "
                                     f"({media.start_s:.1f} s); a cena mostra só o quadro de entrada.")
                continue
            seconds = media.dur_s or _clip_seconds(src)
            if not seconds:
                self.warnings.append("Não deu para medir a duração do clipe real da "
                                     f"{scene_label(self.doc, scene.id)}; a cena mostra só o quadro de entrada.")
                continue
            out[scene.id] = {"path": media.video, "seconds": seconds, "prov": prov_of_media(media)}
        return out

    def image(self, scene: Scene) -> str | None:
        if scene.visual.media is not None:
            return self.media_image(scene)  # mídia real vale mais que a imagem fixada, o reaproveitamento e a IA
        if scene.visual.asset:
            return scene.visual.asset  # upload ou imagem fixada (qualquer tipo): nada a gerar
        inputs = self.image_inputs(scene)
        if inputs is None:
            return None
        if self.background is not None and self.background.mode == "all":
            # Vídeo de fundo no vídeo todo: a imagem de IA nunca apareceria (o gameplay toma o lugar dela). Sem gasto.
            return None
        h, cached = self.cached_image(inputs, scene)
        if cached and inputs.get("references") and self.references_pending(inputs["chain"], cached):
            cached = None
        if cached and not self._better_available(inputs["chain"], cached.get("provider")):
            self.stats.hit("image", True)
            if not cached.get("commercial", True):
                self.stats.noncommercial.add(cached.get("provider", "?"))
            return cached["path"]
        out_dir = self.store.dir_for("image", h)

        refs = self.reference_images(scene) if inputs.get("references") else []
        sent: dict[str, bool] = {}

        def call(provider):
            self._check()
            # Imagens âncora só para o gerador que as aceita; os outros ficam com a descrição do prompt.
            extra = {"references": refs} if refs and provider.info.accepts_references else {}
            sent[provider.info.id] = bool(extra)
            cli_lock = _CLI_IMAGE_LOCKS.get(provider.info.id)
            if cli_lock is not None:
                with cli_lock:
                    self._check()  # cancelado enquanto esperava a vez do CLI: não começa outra imagem
                    return provider.generate(prompt=inputs["prompt"], width=inputs["width"], height=inputs["height"],
                                             seed=inputs["seed"], out_dir=out_dir, **extra)
            return provider.generate(prompt=inputs["prompt"], width=inputs["width"], height=inputs["height"],
                                     seed=inputs["seed"], out_dir=out_dir, **extra)

        result, provider, _ = registry.run_chain("image", inputs["chain"], call, usage_of=self._usage,
                                                 project_id=self.project_id, job_id=self.sink.job_id)
        rel = self.store.rel(result.path)
        output = {"path": rel, "provider": provider.info.id, "model": result.model, "commercial": provider.info.commercial_use,
                  "license": result.meta.get("license"), "files": [rel]}
        if refs:
            # Saiu sem as imagens âncora (outro gerador da cadeia): o próximo build tenta de novo com elas.
            output["references_used"] = sent.get(provider.info.id, False)
        self.store.save("image", h, output, provider.info.id, result.usage.cost_usd)
        self.stats.hit("image", False, result.usage.cost_usd)
        if not provider.info.commercial_use:
            self.stats.noncommercial.add(provider.info.id)
        return rel

    def depth_map(self, image_rel: str, *, estimate: bool = True) -> tuple[str, str]:
        """Mapa de profundidade da imagem (cache "depth" pelo hash do arquivo e do modelo). Devolve (hash, caminho).
        Com `estimate=False` só serve o cache (sem o modelo): levanta DepthUnavailable se precisar estimar."""
        src = self.store.abs(image_rel)
        inputs = {"image": hash_file(src), "model": depth_mod.MODEL_ID, "v": 1}
        h = hash_obj(inputs)
        with _depth_lock:
            cached = self.store.lookup("depth", h)
            if cached:
                self.stats.hit("depth", True)
                return h, cached["path"]
            if not estimate:
                raise depth_mod.DepthUnavailable("sem mapa de profundidade guardado")
            depth = depth_mod.get_estimator()(src)
            out = depth_mod.save_depth(depth, self.store.dir_for("depth", h) / "depth.png")
            rel = self.store.rel(out)
            self.store.save("depth", h, {"path": rel, "files": [rel], "model": depth_mod.MODEL_ID}, "depth_anything")
        self.stats.hit("depth", False)
        return h, rel

    def parallax_layers(self, image_rel: str, *, estimate: bool = True) -> list[str]:
        """Camadas do parallax 2.5D (cache "parallax" pela imagem e pelo mapa). Levanta DepthUnavailable sem modelo
        (com `estimate=False`, sempre que o mapa não estiver no cache). Mapa plano dá uma camada só."""
        depth_h, depth_rel = self.depth_map(image_rel, estimate=estimate)
        inputs = {"image": hash_file(self.store.abs(image_rel)), "depth": depth_h, "layers": depth_mod.LAYERS,
                  "v": depth_mod.LAYERS_VERSION}
        h = hash_obj(inputs)
        with _depth_lock:
            cached = self.store.lookup("parallax", h)
            if cached:
                self.stats.hit("parallax", True)
                return list(cached["layers"])
            with Image.open(self.store.abs(image_rel)) as im:
                image = im.convert("RGB")
            paths = depth_mod.make_layers(image, depth_mod.load_depth(self.store.abs(depth_rel)),
                                          self.store.dir_for("parallax", h))
            rels = [self.store.rel(p) for p in paths]
            self.store.save("parallax", h, {"layers": rels, "files": rels, "depth": depth_rel}, "numpy")
        self.stats.hit("parallax", False)
        return rels

    def _download_depth_model(self) -> None:
        """Baixa o modelo de profundidade mostrando o andamento no passo atual; cancelar o build interrompe."""
        with self._progress_lock:
            fraction = self._fraction()
        total_mb = depth_mod.MODEL_MB
        self.sink.progress(fraction, f"Baixando o modelo de profundidade (0/{total_mb} MB)")
        shown = [0]

        def on_chunk(done: int) -> None:
            self._check()
            mb = done // 1_000_000
            if mb - shown[0] >= 5:  # a cada 5 MB: não escreve no banco a cada pedaço
                shown[0] = mb
                self.sink.progress(fraction, f"Baixando o modelo de profundidade ({mb}/{total_mb} MB)")

        depth_mod.ensure_model(on_chunk=on_chunk)

    def parallax(self, images: dict[str, str | None]) -> dict[str, list[str]]:
        """Camadas das cenas com movimento "parallax" e imagem. Sem o modelo de profundidade (ou se falhar), a
        cena fica sem camadas (a timeline usa o Ken Burns) e o usuário recebe um aviso só. Camadas que já estão no
        cache valem mesmo sem o modelo."""
        wanted = [s for s in self.doc.ordered_scenes()
                  if images.get(s.id) and s.kind not in NO_VISUAL_LAYER_KINDS
                  and scene_motion(self.doc, self.style, s) == PARALLAX]
        if not wanted:
            return {}
        ok, reason = depth_mod.availability()
        out: dict[str, list[str]] = {}
        todo: list[str] = []
        # 1ª passada: o que já está no cache (não precisa do modelo).
        for scene in wanted:
            self._check()
            try:
                out[scene.id] = self.parallax_layers(images[scene.id], estimate=False)  # type: ignore[arg-type]
            except depth_mod.DepthUnavailable:
                todo.append(scene.id)
            except Exception as exc:  # noqa: BLE001 - imagem ruim: só esta cena cai no Ken Burns
                self._parallax_failed(scene.id, exc)
        problem = None if ok else reason
        if todo and problem is None and depth_mod.uses_model() and not depth_mod.model_ready():
            try:
                self._download_depth_model()
            except depth_mod.DepthUnavailable as exc:
                problem = str(exc)
        fallback: list[str] = []
        for scene_id in todo:
            self._check()
            if problem is None:
                try:
                    out[scene_id] = self.parallax_layers(images[scene_id])  # type: ignore[arg-type]
                    continue
                except depth_mod.DepthUnavailable as exc:
                    problem = str(exc)
                except Exception as exc:  # noqa: BLE001
                    self._parallax_failed(scene_id, exc)
                    continue
            fallback.append(scene_id)
        if fallback:
            n = len(fallback)
            self.warnings.append(
                f"Parallax 2.5D indisponível ({problem}): {n} cena{'s' if n > 1 else ''} "
                f"ficara{'m' if n > 1 else ''} com o Ken Burns.")
        # Mapa plano dá uma camada só: sem o que separar, a cena fica com o Ken Burns.
        return {sid: layers for sid, layers in out.items() if len(layers) > 1}

    def _parallax_failed(self, scene_id: str, exc: Exception) -> None:
        log.warning("parallax falhou na cena %s: %s", scene_id, exc)
        self.warnings.append(f"Parallax da {scene_label(self.doc, scene_id)} falhou ({exc}); a cena usa o Ken Burns.")

    def lut_images(self, images: dict[str, str | None], extra: Iterable[str] = ()) -> dict[str, str | None]:
        """Imagens das cenas com o LUT do estilo aplicado (efeito "lut"), em cache por imagem + LUT + intensidade.
        Sem LUT, devolve as mesmas. LUT que sumiu da biblioteca vira aviso e o vídeo sai sem ele.

        `extra` são outras imagens que aparecem no vídeo (a foto do cartão de notícia): ficam gradadas em
        `self.lut_graded` (original → gradada). Cena de vídeo fica sem LUT, com aviso (a cor dela destoa)."""
        effect = next((e for e in self.style.edit.effects if e.type == "lut" and e.amount > 0), None)
        if effect is None or not effect.preset:
            return images
        try:
            lut = lut_mod.load_lut(effect.preset)
        except (lut_mod.LutError, OSError) as exc:
            self.warnings.append(f"LUT de cor ignorado: {exc}")
            return images
        amount = round(effect.amount, 3)
        done: dict[str, str] = {}

        def grade(rel: str) -> str:
            src = self.store.abs(rel)
            h = hash_obj({"v": lut_mod.LUT_VERSION, "src": hash_file(src), "lut": lut.digest, "amount": amount})
            cached = self.store.lookup("lut", h)
            if cached:
                self.stats.hit("lut", True)
                return cached["path"]
            out = lut_mod.grade_image(src, self.store.dir_for("lut", h), lut, amount)
            out_rel = self.store.rel(out)
            self.store.save("lut", h, {"path": out_rel, "files": [out_rel], "source": rel, "lut": effect.preset}, "numpy")
            self.stats.hit("lut", False)
            return out_rel

        videos = sum(1 for rel in images.values() if rel and not rel.lower().endswith(lut_mod.IMAGE_EXTS))
        if videos:
            self.warnings.append(f"LUT de cor não é aplicado em cenas de vídeo ({videos} "
                                 f"{'cena' if videos == 1 else 'cenas'}): a cor delas fica diferente das imagens.")
        todo = sorted({rel for rel in [*images.values(), *extra]
                       if rel and rel.lower().endswith(lut_mod.IMAGE_EXTS) and self.store.abs(rel).is_file()})
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [(rel, pool.submit(grade, rel)) for rel in todo]
            for rel, future in futures:
                if self.sink.cancelled():
                    # Cancela o que ainda não começou: o `with` só espera as (no máximo 4) imagens em andamento.
                    for _, f in futures:
                        f.cancel()
                    raise BuildCancelled("cancelado pelo usuário")
                try:
                    done[rel] = future.result()
                except Exception as exc:  # noqa: BLE001 - imagem ilegível fica sem LUT, o vídeo segue
                    log.warning("LUT não aplicado em %s: %s", rel, exc)
                    self.warnings.append(f"LUT de cor não aplicado em uma imagem: {exc}")
        if todo:
            self._tick("Cor (LUT) aplicada", 0)
        self.lut_graded = done
        return {sid: done.get(rel, rel) if rel else rel for sid, rel in images.items()}

    def _lut_news_photos(self, timeline: dict[str, Any]) -> None:
        """Troca a foto do cartão de notícia pela versão com LUT (gradada em lut_images)."""
        if not self.lut_graded:
            return
        for scene in timeline.get("scenes", []):
            news = scene.get("news")
            if isinstance(news, dict) and news.get("image") in self.lut_graded:
                news["image"] = self.lut_graded[news["image"]]

    def music(self, duration: float, timeline: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]] | None:
        """Trilha do vídeo. Uma faixa ativa sem `loop` = o caminho de sempre (mesma chave de cache: projeto antigo não
        refaz o áudio). Com várias faixas ou `loop` (e a `timeline`, que diz onde cada segmento começa), monta uma
        cama por faixa com `audio.build_beds` (ADR 0003, bloco G).

        Estilo na trilha gerada pelo app ("procedural"): faixa do clima na biblioteca (a do usuário antes da livre,
        `music_library.pick_track`) vale mais; a procedural fica para o clima sem nenhuma faixa."""
        music_spec = self.style.audio.music
        cues = [c for c in self.doc.music if c.enabled]
        if music_spec.source == "none" or not cues:
            return None
        if timeline is not None and (len(cues) > 1 or any(c.loop for c in cues)):
            return self._music_beds_of(cues, duration, timeline)
        cue = cues[0]
        mood = cue.mood or music_spec.mood
        bucket = float(int(duration // 5 + 1) * 5)
        volume = cue.volume_db if cue.volume_db is not None else music_spec.volume_db
        if not self._heard_generated(cue) and (
                music_spec.source == "library" or cue.track or music_library.has_mood(mood)):
            found = self._library_music(mood, bucket, cue.track, cue_id=cue.id)
            if found:
                return found[0], {**found[1], "volume_db": volume}
        # v2: a trilha sai sem os fades longos (o mix faz a entrada e a saída contra o vídeo real).
        inputs = {"mood": audio_mod.mood_key(mood), "duration": bucket, "seed": seed_from(self.doc.seed, "music", mood), "v": 2}
        h = hash_obj(inputs)
        with self.store.building("music", h):
            cached = self.store.lookup("music", h)
            if cached:
                self.stats.hit("music", True)
                return h, {**cached, "volume_db": volume}
            path = audio_mod.generate_music(mood, bucket, inputs["seed"], self.store.dir_for("music", h) / "music.wav")
            output = {"path": self.store.rel(path), "files": [self.store.rel(path)], "mood": inputs["mood"]}
            self.store.save("music", h, output, "procedural")
            self.stats.hit("music", False)
        return h, {**output, "volume_db": volume}

    def _music_beds_of(self, cues: list[Any], duration: float, timeline: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Parte de `music()`: uma cama por faixa ativa, trocando no início da narração do segmento marcado.

        Ordem pelo segmento de início (vazio = começo do vídeo); a 1ª cama começa em 0. Duas faixas no mesmo ponto:
        vale a que vem depois na lista."""
        music_spec = self.style.audio.music
        seg_order = {s.id: i for i, s in enumerate(self.doc.segments)}
        seg_start = {n["segment_id"]: float(n["start"]) for n in timeline.get("narration", [])}

        def order(pair: tuple[int, Any]) -> tuple[int, int]:
            index, cue = pair
            return (seg_order.get(cue.start_segment, -1) if cue.start_segment else -1, index)

        # Faixa que começa num segmento que não existe mais (apagado, roteiro refeito): fica fora, com aviso. Sem
        # isso ela caía no 0,0 e tomava o lugar da faixa de abertura.
        lost = [c for c in cues if c.start_segment and (c.start_segment not in seg_order or c.start_segment not in seg_start)]
        kept = [c for c in cues if c not in lost]
        if not kept:  # só sobraram faixas soltas: a 1ª delas toca o vídeo todo, como antes das várias faixas
            kept, lost = lost[:1], lost[1:]
        if lost:
            self.warnings.append(f"{len(lost)} faixa(s) de música começava(m) num trecho que não está mais no vídeo "
                                 "(apagado ou sem narração) e ficou(aram) fora. Escolha outro início no painel Trilha.")
        cues = kept
        library = music_library.list_tracks()
        has_library = bool(library)
        by_start: dict[float, Any] = {}
        for _index, cue in sorted(enumerate(cues), key=order):
            start = seg_start.get(cue.start_segment, 0.0) if cue.start_segment else 0.0
            by_start[round(min(max(0.0, start), duration), 3)] = cue
        starts = sorted(by_start)
        chosen = [by_start[s] for s in starts]
        starts[0] = 0.0  # a 1ª cama começa no início do vídeo
        durs = audio_mod.bed_durations(starts, duration)
        beds: list[dict[str, Any]] = []
        base_volume: float | None = None
        for i, (cue, start, dur) in enumerate(zip(chosen, starts, durs, strict=True)):
            mood = cue.mood or music_spec.mood
            volume = cue.volume_db if cue.volume_db is not None else music_spec.volume_db
            base_volume = volume if base_volume is None else base_volume
            # a 1ª faixa mantém a semente de sempre; as outras, uma por faixa
            seed = seed_from(self.doc.seed, "music", mood) if i == 0 else seed_from(self.doc.seed, "music", cue.id)
            bed: dict[str, Any] = {"cue_id": cue.id, "start_s": round(start, 3), "dur_s": round(dur, 3),
                                   "gain_db": round(volume - base_volume, 2), "loop": None, "intro": False}
            lib = None
            # `loop` só puxa a biblioteca quando ela tem faixas: com o estilo procedural e a biblioteca vazia, a
            # faixa segue procedural sem o aviso de "biblioteca vazia" (o usuário não pediu biblioteca). Com o estilo
            # procedural, faixa do clima na biblioteca (sua ou livre) vale mais que a procedural.
            if not self._heard_generated(cue) and (
                    music_spec.source == "library" or cue.track or (cue.loop and has_library)
                    or music_library.has_mood(mood, library)):
                lib = self._library_music(mood, 0.0, cue.track, seed=seed, prepare=False, prefer_used=i == 0,
                                          cue_id=cue.id)
            if lib:
                key, info = lib
                bed.update({"src": info["src"], "key": key, "source": "library", "track": info["track"],
                            "mood": info["mood"]})
                if cue.loop:
                    cur = music_library.curate_track(info["track"])
                    if cur.get("ok"):
                        bed.update({"loop": [cur["loop_start_s"], cur["loop_s"]], "intro": bool(cur.get("intro")),
                                    "voz_db": cur.get("voz_db"), "trim_db": cur.get("trim_db")})
                    else:
                        reason = cur.get("reason") or "sem curadoria"
                        self.warnings.append(f"A faixa '{info['track']}' ficou sem loop no compasso ({reason}): "
                                             "tocou desde o começo.")
            else:
                bucket = float(int(dur // 5 + 1) * 5)
                inputs = {"mood": audio_mod.mood_key(mood), "duration": bucket, "seed": seed, "v": 2}
                h = hash_obj(inputs)
                with self.store.building("music", h):
                    cached = self.store.lookup("music", h)
                    if cached:
                        self.stats.hit("music", True)
                    else:
                        out = audio_mod.generate_music(mood, bucket, seed, self.store.dir_for("music", h) / "music.wav")
                        cached = {"path": self.store.rel(out), "files": [self.store.rel(out)], "mood": inputs["mood"]}
                        self.store.save("music", h, cached, "procedural")
                        self.stats.hit("music", False)
                bed.update({"src": str(self.store.abs(cached["path"])), "key": h, "source": "procedural",
                            "track": None, "mood": inputs["mood"]})
            beds.append(bed)
        spec = [(b["key"], b["start_s"], b["dur_s"], b["loop"], b["intro"], b["gain_db"], b.get("voz_db"),
                 b.get("trim_db")) for b in beds]
        h = hash_obj({"beds": spec, "total": duration, "v": 1})
        public = [{"cue_id": b["cue_id"], "track": b["track"], "mood": b["mood"], "start_s": b["start_s"],
                   "dur_s": b["dur_s"], "loop": b["loop"]} for b in beds]
        first = beds[0]
        meta = {"mood": first["mood"], "source": first["source"], "track": first["track"], "beds": public}
        with self.store.building("music", h):
            cached = self.store.lookup("music", h)
            if cached:
                self.stats.hit("music", True)
                return h, {**cached, **meta, "volume_db": base_volume}
            path = audio_mod.build_beds(beds, duration, self.store.dir_for("music", h) / "beds.wav")
            output = {"path": self.store.rel(path), "files": [self.store.rel(path)], **meta}
            self.store.save("music", h, output, "beds")
            self.stats.hit("music", False)
        return h, {**output, "volume_db": base_volume}

    @cached_property
    def music_key(self) -> str:
        return music_key(self.doc, self.style)

    @cached_property
    def heard_music(self) -> dict[str, str | None]:
        """A faixa que tocou por último em cada trilha (`music_library.heard`): o vídeo final usa a que o usuário ouviu
        nas cenas, e o rascunho refeito não troca de música só porque entrou faixa nova na biblioteca. Ramo A/B: nada."""
        if getattr(self, "branch", None):
            return {}
        return music_library.heard(service.get_project_row(self.project_id)["settings"], self.music_key)

    def _heard_generated(self, cue: Any) -> bool:
        """No vídeo final: nesta trilha o usuário ouviu a música gerada pelo app."""
        return self.mode == "final" and not cue.track and self.heard_music.get(cue.id, "") is None

    def _library_music(self, mood: str, bucket: float, pinned: str | None, *, seed: int | None = None,
                       prepare: bool = True, prefer_used: bool = True, cue_id: str | None = None
                       ) -> tuple[str, dict[str, Any]] | None:
        """Trilha da biblioteca do usuário (library/music), ajustada à duração. None = biblioteca vazia.

        Com `prepare=False` (camas de várias faixas), só escolhe a faixa: devolve o hash do arquivo e `src` (absoluto)."""
        tracks = music_library.list_tracks()
        pinned_found = bool(pinned) and any(t.path == pinned for t in tracks)
        if pinned and not pinned_found:
            self.warnings.append(f"A faixa fixada '{pinned}' não está mais na biblioteca; escolhi outra.")
        seed = seed_from(self.doc.seed, "music", mood) if seed is None else seed
        # Sem repetir a faixa dos últimos vídeos do canal (a fixada vale mais; a que o projeto já usava fica, só na
        # 1ª cama: nas outras ela não é preferida, para as faixas seguintes não repetirem a de abertura).
        avoid = [] if pinned_found else music_library.recent_tracks(self.project_id)
        prefer = (music_library.used_track(service.get_project_row(self.project_id)["settings"])
                  if avoid and prefer_used else None)
        last = self.heard_music.get(cue_id) if cue_id and not pinned else None
        # O vídeo final toca a faixa que o usuário ouviu (mesmo que outro vídeo do canal a tenha usado no meio).
        track = next((t for t in tracks if t.path == last), None) if last and self.mode == "final" else None
        kept = track is not None
        if track is None:
            track = music_library.pick_track(tracks, mood, seed, pinned, avoid=avoid, prefer=last or prefer)
        if track is not None and not kept and track.path in avoid:
            self.warnings.append(
                f"Todas as faixas do clima '{track.mood}' tocaram nos últimos vídeos do canal; repeti a que tocou há "
                f"mais tempo ({track.path}). Coloque mais músicas desse clima em {music_library.music_root()}."
            )
        src = music_library.resolve(track.path) if track else None
        if track is None or src is None:
            if tracks:  # só músicas livres de outros climas (elas não servem para outro clima)
                self.warnings.append(
                    f"A biblioteca de músicas não tem faixa do clima '{audio_mod.mood_key(mood)}'; usei a trilha "
                    f"procedural. Coloque faixas desse clima em {music_library.music_root()}."
                )
            else:
                self.warnings.append(
                    "A biblioteca de músicas está vazia; usei a trilha procedural. "
                    f"Coloque arquivos de áudio em {music_library.music_root()}."
                )
            return None
        if not prepare:
            return hash_file(src), {"source": "library", "track": track.path, "mood": track.mood, "src": str(src)}
        inputs = {"source": "library", "track": hash_file(src), "duration": bucket, "v": 1}
        h = hash_obj(inputs)
        with self.store.building("music", h):
            cached = self.store.lookup("music", h)
            if cached:
                self.stats.hit("music", True)
                return h, {**cached, "track": track.path}
            path = music_library.prepare_track(src, bucket, self.store.dir_for("music", h) / "music.wav")
            output = {"path": self.store.rel(path), "files": [self.store.rel(path)], "mood": track.mood,
                      "source": "library", "track": track.path}
            self.store.save("music", h, output, "library")
            self.stats.hit("music", False)
        return h, output

    def music_track(self, timeline: dict[str, Any]) -> tuple[Path, dict[str, Any]] | None:
        """Trilha já montada para a timeline (a mesma do mix), para a conferência de áudio: (arquivo, medidas)."""
        found = self.music(timeline["duration"], timeline)
        if found is None:
            return None
        return self.store.abs(found[1]["path"]), found[1]

    def sfx_file(self, kind: str) -> Path:
        """Efeito procedural do tipo, no cache (chave com a `SFX_VERSION`)."""
        return sfx_library.procedural_path(kind, self.store)

    @cached_property
    def sfx_tonal_ok(self) -> bool:
        return bool(grammar_for(self.style).sfx_tonal_ok)

    def sfx_source(self, ref: str, explicit: bool = False) -> Path:
        """Arquivo pronto para o mix (`lib_id` ou tipo; ver `sfx_library.resolve`)."""
        return sfx_library.resolve(ref, store=self.store, tonal_ok=self.sfx_tonal_ok, explicit=explicit)

    def sfx_plan(self, timeline: dict[str, Any]) -> list[dict[str, Any]]:
        """Os efeitos da timeline como entram no mix (`type, start, ref, explicit, played, gain_db, lib_id, extra`), sem
        os bloqueados pela guarda de apito (regra 13 do padrão do estúdio), com aviso.

        - Evento de antes (`start`, sem `lib_id`): igual ao que era (o procedural do tipo).
        - Evento do ADR 0004 (`at`, `lib_id?`, `gain_db?`): o `lib_id` da biblioteca (ou o tipo, se o id ou o arquivo
          sumiu), posto em `at - hit_s` para o ponto forte cair na palavra (`sfx_library.event_start`), mesmo que o
          evento traga também o `start` do timeline-fx.
        - Efeito da biblioteca com licença desconhecida toca se foi pedido pelo `lib_id` por alguém: com `origin` no
          evento, só o do usuário (o do planejador ou do LLM toca o tipo); sem `origin`, toca com aviso (e a
          conferência final acusa erro). CC BY toca com o aviso do crédito a pôr na descrição.
        """
        tonal_ok = self.sfx_tonal_ok
        planned = self.sfx_events(timeline)
        blocked: set[tuple[str, bool]] = set()
        for ref, explicit in sorted({(p["ref"], p["explicit"]) for p in planned}):
            item = sfx_library.lookup(ref, tonal_ok=tonal_ok, explicit=explicit)
            if item is None or item.procedural:
                kind = item.kind if item is not None else ref
                gh = hash_obj({"sfx_guard": kind, "sfx_v": audio_mod.SFX_VERSION, "v": 1})
                banned = kind in audio_check.SFX_BANNED
            else:
                gh = hash_obj({"sfx_guard": item.id, "content": sfx_library.prep_key(item), "v": 2})
                banned = item.banned
                if item.license == sfx_library.UNKNOWN_LICENSE:
                    self.warnings.append(f"efeito '{item.id}' com licença desconhecida no vídeo: declare a licença na "
                                         "biblioteca de efeitos")
                elif item.license == "cc_by":
                    self.warnings.append(f"efeito '{item.id}' é CC BY: ponha o crédito na descrição do vídeo "
                                         f"(\"Efeitos sonoros: {item.credit()}\")")
            guard = self.store.lookup("sfx_guard", gh)
            if guard:
                report = guard["report"]
            else:
                sound, _rate = read_wav(self.sfx_source(ref, explicit))
                report = audio_check.tone_report(sound)
                self.store.save("sfx_guard", gh, {"report": report, "files": []}, "numpy")
            if banned or report.get("apito"):
                blocked.add((ref, explicit))
                self.warnings.append(f"efeito sonoro '{ref}' tem apito: ficou fora do mix (padrão do estúdio: sem apito)")
        return [p for p in planned if (p["ref"], p["explicit"]) not in blocked]

    def sfx_events(self, timeline: dict[str, Any]) -> list[dict[str, Any]]:
        """Os efeitos da timeline resolvidos (o que toca e onde começa), antes da guarda de apito: o mesmo para o mix
        (`sfx_plan`) e para a conferência de áudio."""
        tonal_ok = self.sfx_tonal_ok
        planned: list[dict[str, Any]] = []
        for e in timeline.get("sfx", []):
            ref, explicit = sfx_library.event_ref(e)
            lib_id = e.get("lib_id")
            if lib_id and not explicit:
                gone = sfx_library.get(str(lib_id))
                why = "o arquivo dele sumiu da pasta da biblioteca" if gone is not None else "não está na biblioteca"
                self.warnings.append(f"efeito '{lib_id}': {why}; tocou o '{e['type']}' no lugar")
            elif explicit and e.get("origin") not in (None, "user"):
                chosen = sfx_library.get(ref)
                if chosen is not None and chosen.license == sfx_library.UNKNOWN_LICENSE:
                    self.warnings.append(f"efeito '{ref}' (licença desconhecida) escolhido pelo {e['origin']}, não "
                                         f"por você: tocou o '{e['type']}' no lugar")
                    ref, explicit = str(e.get("type") or "whoosh"), False
            item = sfx_library.lookup(ref, tonal_ok=tonal_ok, explicit=explicit)
            played = item.id if item is not None and item.origin == "builtin" else ref
            start = sfx_library.event_start({**e, "lib_id": ref if explicit else None}, tonal_ok=tonal_ok)
            planned.append({"type": e["type"], "start": start, "ref": ref, "explicit": explicit, "played": played,
                            "gain_db": float(e.get("gain_db") or 0.0), "lib_id": lib_id,
                            "extra": "lib_id" in e or "gain_db" in e})
        return planned

    def stale_moods(self) -> list[str]:
        """Os climas das faixas ativas sem nenhuma faixa nova na biblioteca (nenhuma, ou todas tocadas nos últimos
        vídeos do canal). Faixa fixada não conta, nem, no vídeo final, a trilha que o usuário já ouviu."""
        spec = self.style.audio.music
        if spec.source == "none" or self.settings.offline:
            return []
        known = self.heard_music if self.mode == "final" else {}
        moods = [audio_mod.mood_key(c.mood or spec.mood) for c in self.doc.music
                 if c.enabled and not c.track and c.id not in known]
        if not moods:
            return []
        avoid = music_library.recent_tracks(self.project_id)
        fresh = {t.mood for t in music_library.list_tracks() if t.path not in avoid}
        return [m for m in dict.fromkeys(moods) if m not in fresh]

    def fetch_free_music(self) -> int:
        """Antes da trilha: online, os climas sem faixa nova na biblioteca (`stale_moods`) ganham músicas livres (CC0 e
        CC BY, `music_search.ensure_mood`). Uma vez por clima no build. Offline (e nos testes), nada. Devolve quantas
        faixas entraram."""
        todo = [m for m in self.stale_moods() if m not in self.free_music_checked]
        if not todo:
            return 0
        self.free_music_checked.update(todo)
        added = 0
        try:
            from studio.media import music_search

            avoid = music_library.recent_tracks(self.project_id)
            for mood in todo:
                self._check()
                self._say(f"Buscando músicas livres do clima '{mood}'")
                got = music_search.ensure_mood(mood, avoid=avoid)
                added += got
                if got:
                    log.info("build %s: %d música(s) livre(s) do clima %s na biblioteca", self.project_id, got, mood)
        except BuildCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - sem rede ou fonte fora do ar: segue com o que a biblioteca tem
            log.warning("busca de músicas livres falhou no build: %s", exc)
        return added

    def mix(self, lang: str, timeline: dict[str, Any], tts_hashes: dict[str, str], *, wav: bool = False) -> str:
        total = timeline["duration"]
        self.fetch_free_music()
        music = self.music(total, timeline)
        beds = music[1].get("beds") if music else None
        if music:
            first_cue = next((c.id for c in self.doc.music if c.enabled), None)
            single = [{"cue_id": first_cue, "track": music[1].get("track"), "mood": music[1].get("mood"),
                       "start_s": 0.0, "dur_s": total, "loop": None}]
            self.music_used = {"source": music[1].get("source", "procedural"), "track": music[1].get("track"),
                               "mood": music[1].get("mood"), "beds": beds or single, "key": self.music_key}
            # Crédito das faixas com licença (música livre CC BY/CC0, ou faixa do usuário com o `.json` ao lado): vai
            # para a descrição (`publish/credits.py`), mesmo que a faixa saia da biblioteca depois.
            credits = music_library.track_credits(b.get("track") for b in self.music_used["beds"])
            if credits:
                self.music_used["credits"] = credits
        else:
            self.music_used = None
        # Guarda de apito (regra 13 do padrão do estúdio): efeito com apito ou banido sai do mix, com aviso.
        sfx_events = self.sfx_plan(timeline)
        short = self.style.format.type == "short"
        music_hp = audio_mod.music_highpass(music[1].get("mood")) if music else None
        music_ref = music_ref_s(music[1]) if music else None
        # v5: o ganho da trilha de várias faixas é medido só na 1ª cama (`music_ref_s`). v4: várias faixas ou loop no compasso (uma cama por faixa, `build_beds`). v3: trilha medida em mono depois do
        # passa-altas; o mix dura exatamente o vídeo e termina num fade curto (v2: passa-altas e ducking leve, fades
        # contra o fim real, SFX normalizados e master com ganho medido).
        inputs = {
            "voice": [(tts_hashes[n["segment_id"]], n["start"]) for n in timeline["narration"]],
            "music": (music[0], music[1]["volume_db"], self.style.audio.music.ducking, music_hp) if music else None,
            # evento de antes: (tipo, início), a chave de sempre; o do ADR 0004 leva também o lib_id e o ganho
            "sfx": [(e["type"], e["start"], e["lib_id"], e["gain_db"]) if e["extra"] else (e["type"], e["start"])
                    for e in sfx_events],
            "sfx_db": self.style.audio.sfx.volume_db,
            "loudness": self.style.audio.loudness_lufs,
            "total": total,
            "short": short,
            "v": 5 if beds else 3,
        }
        # Efeito que mudou de som em SFX_RETUNED_VERSION (glitch e riser perderam o apito): essa versão entra na chave
        # e o mix guardado com o som antigo é refeito. Efeito de evento (tipo novo da v4): a versão atual entra (um
        # tipo novo pedido antes da v4 saía como whoosh). Sem esses tipos, a chave fica a de antes (nada é refeito).
        # (`played`: o que toca de fato; é o `ref`, salvo o riser trocado pela trava tonal pelo riser_short)
        played = {e["played"] for e in sfx_events}
        if played & set(audio_mod.EVENT_SFX_KINDS):
            inputs["sfx_v"] = audio_mod.SFX_VERSION
        elif any(e["type"] in audio_mod.SFX_RETUNED for e in sfx_events):
            inputs["sfx_v"] = audio_mod.SFX_RETUNED_VERSION
        # Efeito da biblioteca: o conteúdo do arquivo entra na chave (trocar o arquivo refaz o mix).
        lib_keys = [(ref, explicit, key) for ref, explicit in sorted({(e["ref"], e["explicit"]) for e in sfx_events})
                    if (key := sfx_library.mix_key(ref, tonal_ok=self.sfx_tonal_ok, explicit=explicit)) is not None]
        if lib_keys:
            inputs["sfx_lib"] = lib_keys
        # Queda da trilha antes do reveal (`timeline.music_drops`, só quando houver).
        drops = audio_mod.clamp_drops(timeline.get("music_drops"), total) if music else []
        if drops:
            inputs["music_drops"] = drops
        if wav:
            inputs["fmt"] = "wav"  # faixa do Modo B para o YouTube Studio (sem perda)
        h = hash_obj(inputs)
        with self.store.building("mix", h):
            return self._mix(h, timeline, total, music, sfx_events, short=short, music_hp=music_hp,
                             music_ref=music_ref, drops=drops, wav=wav)

    def _mix(self, h: str, timeline: dict[str, Any], total: float, music: tuple[str, dict[str, Any]] | None,
             sfx_events: list[dict[str, Any]], *, short: bool, music_hp: float | None, music_ref: float | None,
             drops: list[Any], wav: bool) -> str:
        cached = self.store.lookup("mix", h)
        if cached:
            self.stats.hit("mix", True)
            return cached["path"]
        out_dir = self.store.dir_for("mix", h)
        voice = audio_mod.place_clips(
            [(self.store.abs(n["path"]), n["start"], 1.0) for n in timeline["narration"]], total, out_dir / "voice.wav"
        )
        sfx_track = None
        if sfx_events:
            volume_db = self.style.audio.sfx.volume_db
            sfx_track = audio_mod.place_clips(
                [(self.sfx_source(e["ref"], e["explicit"]), e["start"], 10 ** ((volume_db + e["gain_db"]) / 20))
                 for e in sfx_events],
                total, out_dir / "sfx.wav")
        mixed = audio_mod.mix_tracks(
            voice,
            out_dir / ("mix.wav" if wav else "mix.m4a"),
            music=self.store.abs(music[1]["path"]) if music else None,
            music_db=music[1]["volume_db"] if music else -22,
            ducking=self.style.audio.music.ducking,
            sfx=sfx_track,
            loudness=self.style.audio.loudness_lufs,
            total=total,
            short=short,
            music_highpass=music_hp or audio_mod.MUSIC_HIGHPASS_HZ,
            music_ref_s=music_ref,
            music_drop_spans=drops or None,  # os trechos da chave, sem prender de novo
        )
        for tmp in (voice, sfx_track):
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        rel = self.store.rel(mixed)
        # `sfx_v`: a conferência de áudio sabe com que versão dos efeitos este mix foi montado
        self.store.save("mix", h, {"path": rel, "files": [rel], "sfx_v": audio_mod.SFX_VERSION}, "ffmpeg")
        self.stats.hit("mix", False)
        return rel

    def _images_to_draw(self, scenes: list[Scene]) -> set[str]:
        """As cenas cuja imagem de IA ainda não está no cache (para a barra de andamento)."""
        out: set[str] = set()
        for scene in scenes:
            if scene.visual.asset or not scene_needs_image(scene):
                continue
            inputs = self.image_inputs(scene)
            if inputs is not None and not self.cached_image(inputs, scene)[1]:
                out.add(scene.id)
        return out

    def _chunk_guess(self) -> int:
        """Quantos blocos o vídeo deve ter, antes de a timeline existir."""
        return max(1, len(self.doc.scenes) // 6)

    def render_chunks(self, lang: str, timeline: dict[str, Any], on_chunk: Callable[[str], None]) -> list[Path]:
        version = renderer_version()
        chunks = chunk_timeline(timeline, version)
        with self._progress_lock:  # agora se sabe quantos blocos são: a barra acerta a conta
            self._total += (len(chunks) - self._chunk_guess()) * W_CHUNK
        paths: list[Path] = []
        client = None
        for index, chunk in enumerate(chunks, 1):
            self._check()
            cached = self.store.lookup("chunk", chunk["key"])
            if cached:
                self.stats.hit("chunk", True)
                paths.append(self.store.abs(cached["path"]))
                on_chunk(f"bloco {index}/{len(chunks)} reaproveitado")
                continue
            client = client or get_render_client()
            out = self.store.dir_for("chunk", chunk["key"]) / "chunk.mp4"
            client.render(chunk["props"], out)
            rel = self.store.rel(out)
            self.store.save("chunk", chunk["key"], {"path": rel, "files": [rel], "scenes": chunk["scene_ids"]}, "remotion")
            self.stats.hit("chunk", False)
            paths.append(out)
            on_chunk(f"bloco {index}/{len(chunks)} renderizado")
        return paths

    def final_video(self, lang: str, timeline: dict[str, Any], chunk_paths: list[Path], mix_rel: str) -> str:
        style = self.style
        watermark = self.settings.library_dir / style.edit.watermark if style.edit.watermark else None
        inputs = {
            "chunks": [self.store.rel(p) for p in chunk_paths],
            "mix": mix_rel,
            "progress": style.edit.progress_color if style.edit.progress_bar else None,
            "watermark": watermark.as_posix() if watermark and watermark.exists() else None,
            "fps": timeline["fps"],
            "size": [timeline["width"], timeline["height"]],
            "duration": timeline["duration"],
            "v": 1,
        }
        h = hash_obj(inputs)
        cached = self.store.lookup("final", h)
        if cached:
            self.stats.hit("final", True)
            return cached["path"]
        out = self.store.dir_for("final", h) / "video.mp4"
        assemble(
            chunk_paths,
            self.store.abs(mix_rel),
            out,
            width=timeline["width"],
            height=timeline["height"],
            fps=timeline["fps"],
            duration=timeline["duration"],
            progress_color=inputs["progress"],
            watermark=watermark if inputs["watermark"] else None,
        )
        rel = self.store.rel(out)
        self.store.save("final", h, {"path": rel, "files": [rel]}, "ffmpeg")
        self.stats.hit("final", False)
        return rel

    def default_thumbnail_scene(self, images: dict[str, str | None]) -> str | None:
        """Base padrão da thumbnail: a primeira cena com imagem que não é material de terceiros (a capa é o que mais
        chama reivindicação de direitos); sem nenhuma, a primeira com imagem, a não ser que o usuário tenha tirado o
        material de terceiros da capa deste vídeo."""
        doc = self.doc
        with_image = [s for s in doc.ordered_scenes() if images.get(s.id)]
        free = next((s.id for s in with_image if not ((m := doc.shown_media(s)) is not None and m.editorial)), None)
        if free is None and doc.thumbnail.allow_editorial is False:
            return None
        return free or (with_image[0].id if with_image else None)

    def package_thumbnail(self, lang: str, images: dict[str, str | None]) -> str | None:
        """Capa pelo candidato escolhido no pacote: o mesmo desenho da prévia (compositor por camadas), no tamanho que
        a capa já usa (1280 x 720 no longo, 1080 x 1920 no Short), com o texto da thumb no idioma. None sem pacote
        escolhido ou se o compositor falhar (vale a capa antiga, pela cena; o motivo fica em `cover_error`)."""
        doc, style = self.doc, self.style
        chosen = doc.locked_package()
        if chosen is None:
            return None
        from studio.workers.visual import thumbs as visual_thumbs

        width, height = (1280, 720) if style.format.type == "long" else (1080, 1920)
        try:
            from studio.media import thumb_compose

            bible = visual_thumbs.channel_bible(doc.channel_id)
            allow = visual_thumbs.allow_editorial(doc, style, bible)
            shown = {k: v for k, v in images.items() if v}
            # Canal sem kit de thumb: o degradê do pacote era só a prévia; a capa sai com a imagem do próprio vídeo.
            # Sem imagem de cena (vídeo de fundo no lugar das imagens): um quadro do gameplay.
            proxies = self.bg_proxies
            fallback = None
            if proxies and not shown:
                from studio.media import background_video

                fallback = background_video.poster(proxies[0])
            layers = visual_thumbs.cover_layers(doc, chosen, lang, shown, allow=allow, fallback=fallback)
            # Só há material de terceiros e ele não está liberado: a capa sai lisa, e o usuário precisa saber.
            self.covers[lang] = visual_thumbs.cover_state(doc, style, shown, chosen, bible=bible)["state"]
            if self.covers[lang] == "blocked":
                self.warnings.append(visual_thumbs.COVER_BLOCKED)
            resolver = visual_thumbs.resolver_for(doc, style, bible=bible, images=shown)
            # A chave inclui o conteúdo do que as camadas usam (imagem da cena em `media:`, quadros, poses, o
            # manifesto da biblioteca) e a versão do compositor: trocar qualquer um refaz a capa.
            inputs = {"layers": layers.model_dump(mode="json"), "title": doc.effective_title(), "size": [width, height],
                      "palette": dict(style.thumbnail.palette), "logo": style.thumbnail.logo_asset, "allow": allow,
                      "candidate": chosen.id, "v": thumb_compose.VERSION,
                      "files": visual_thumbs.assets_stamp(layers, resolver)}
            h = hash_obj(inputs)
            cached = self.store.lookup("thumbnail", h)
            if cached:
                return cached["path"]
            img = thumb_compose.render(layers, (width, height), resolver, inputs["palette"],
                                       logo_asset=style.thumbnail.logo_asset)
        except Exception as exc:  # noqa: BLE001 - a capa antiga (pela cena) segura o render
            log.warning("a capa pelo pacote falhou; vale a capa pela cena: %s", exc)
            self.cover_error = str(exc)
            self.warnings.append(f"A capa pelo candidato escolhido falhou ({exc}): saiu a capa pela cena.")
            return None
        out = self.store.dir_for("thumbnail", h) / "thumbnail.jpg"
        out.parent.mkdir(parents=True, exist_ok=True)
        img.convert("RGB").save(out, "JPEG", quality=92)
        rel = self.store.rel(out)
        self.store.save("thumbnail", h, {"path": rel, "files": [rel]}, "pillow")
        return rel

    def thumbnail(self, lang: str, images: dict[str, str | None]) -> str | None:
        packaged = self.package_thumbnail(lang, images)
        if packaged:
            return packaged
        doc, style = self.doc, self.style
        base_scene = doc.thumbnail.scene_id or self.default_thumbnail_scene(images)
        base = images.get(base_scene) if base_scene else None
        text = doc.thumbnail.text.get(lang) or doc.thumbnail.text.get(doc.primary_language) or ""
        if style.format.type == "long":
            width, height = 1280, 720
        else:
            width, height = 1080, 1920
        inputs = {"base": base, "text": text, "template": style.thumbnail.model_dump(), "size": [width, height],
                  "variation": doc.thumbnail.variation, "v": 1}
        h = hash_obj(inputs)
        cached = self.store.lookup("thumbnail", h)
        if cached:
            return cached["path"]
        out = self.store.dir_for("thumbnail", h) / "thumbnail.jpg"
        make_thumbnail(
            self.store.abs(base) if base else None,
            out,
            text=text,
            template=style.thumbnail.template,
            width=width,
            height=height,
            font=style.thumbnail.font,
            color=style.thumbnail.color,
            accent=style.thumbnail.accent,
        )
        rel = self.store.rel(out)
        self.store.save("thumbnail", h, {"path": rel, "files": [rel]}, "pillow")
        return rel

    # ---------------------------------------------------------------------------------------
    # execução
    # ---------------------------------------------------------------------------------------
    def validate(self) -> None:
        doc = self.doc
        if not doc.segments:
            raise BuildError("o projeto ainda não tem roteiro")
        if not doc.scenes:
            raise BuildError("o projeto ainda não tem storyboard (cenas)")
        for lang in self.langs:
            missing = [s.id for s in doc.segments if not s.text_for(lang).strip()]
            if missing:
                raise BuildError(f"faltam textos em {lang} para {len(missing)} segmento(s); traduza antes")
        seg_with_scenes = {s.segment_id for s in doc.scenes}
        orphan = [s.id for s in doc.segments if s.id not in seg_with_scenes]
        if orphan:
            raise BuildError(f"{len(orphan)} segmento(s) sem cenas; rode o storyboard de novo")
        if scenes_without_direction(doc):
            raise BuildError(DIRECTION_MISSING)

    def run(self) -> dict[str, Any]:
        self.validate()
        # 3D de blocos (ADR 0005): o vídeo das cenas sai do motor 3D, depois da narração (`cenas3d`).
        engine3d = needs_blender(self.style)
        if engine3d and self.multi_track:
            raise BuildError(cenas3d.MULTI_TRACK)
        self.check_final_voice()
        doc = self.doc
        scenes = doc.ordered_scenes()
        n_seg = len(doc.segments) * len(self.langs)
        bg_all = self.background is not None and self.background.mode == "all"
        # Só o que falta gravar ou gerar demora: o que já está no disco (mídia real, imagem fixada, cache) não pesa.
        drawn = set() if bg_all else self._images_to_draw(scenes)
        record = {(seg_id, lang) for seg_id, lang, _chars in self.narrations_to_record()}
        self._total = (len(record) * W_VOICE + (n_seg - len(record)) * W_CACHED + n_seg * W_ALIGN
                       + len(drawn) * W_IMAGE + len(self.langs) * W_MIX)
        if engine3d:
            self._total += len(self.langs) * cenas3d.peso(self.mode)
        if self.mode == "final":
            videos_n = 1 if self.multi_track else len(self.langs)
            self._total += videos_n * (self._chunk_guess() * W_CHUNK + W_FINAL + W_THUMB)
        self.sink.progress(0.0, "Gerando narração e imagens")

        tts_out: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
        images: dict[str, str | None] = {}
        errors: dict[str, list[str]] = {}  # mensagem → itens que falharam com ela
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="tts") as tts_pool, ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="img"
        ) as img_pool:
            futures = {}
            for lang in self.langs:
                for seg in doc.segments:
                    futures[tts_pool.submit(self.narration, seg.id, lang)] = ("tts", seg.id, lang)
            for scene in scenes:
                futures[img_pool.submit(self.image, scene)] = ("image", scene.id, None)
            for future in as_completed(futures):
                # Confere antes de tudo: um item que falha não pode pular o cancelamento (senão os próximos
                # continuam rodando e gastando cota).
                if self.sink.cancelled():
                    for f in futures:
                        f.cancel()
                    raise BuildCancelled("cancelado pelo usuário")
                kind, ident, lang = futures[future]
                try:
                    value = future.result()
                except Exception as exc:  # noqa: BLE001 - junta os erros e falha no fim
                    errors.setdefault(f"{'narração' if kind == 'tts' else 'imagem'}: {exc}", []).append(
                        f"{ident}{f' ({lang})' if lang else ''}")
                    continue
                if kind == "tts":
                    tts_out[(ident, lang)] = value
                    self._tick(f"Narração pronta ({len(tts_out)}/{n_seg})", W_VOICE if (ident, lang) in record else W_CACHED)
                else:
                    images[ident] = value
                    if ident in drawn:
                        self._tick("Imagem pronta", W_IMAGE)
                if self.sink.cancelled():
                    for f in futures:
                        f.cancel()
                    raise BuildCancelled("cancelado pelo usuário")
        if errors:
            # A mesma falha em vários itens (ex.: cota acabou no meio) vira uma linha só.
            lines = [f"{message} ({items[0]}{f' e mais {len(items) - 1}' if len(items) > 1 else ''})"
                     for message, items in errors.items()]
            raise BuildError("falhas na geração:\n- " + "\n- ".join(lines[:20]))
        resolve_reused_images(doc, images)
        # LUT do estilo: a timeline mostra as imagens já gradadas (a thumbnail continua com as originais), inclusive
        # a foto do cartão de notícia (que usa a original da mídia, não a versão enquadrada da cena). As camadas do
        # parallax saem da imagem gradada, para a cor bater com as outras cenas.
        news_photos = [m.asset for s in scenes if s.kind == "image" and (m := s.visual.media) is not None
                       and m.kind == "news" and m.asset]
        timeline_images = self.lut_images(images, news_photos)
        layers = self.parallax(timeline_images)
        videos = video_clips.build_clips(self, images)  # só do cache: o build nunca gera vídeo IA (é pago)
        real = self.real_clips()  # clipe real do acervo (ADR 0004): nunca convive com vídeo IA na cena
        if self.lut_graded:
            ai_n = len(set(videos) - set(real))
            if ai_n:
                self.warnings.append(f"LUT de cor não é aplicado nos clipes de vídeo IA ({ai_n} "
                                     f"{'cena' if ai_n == 1 else 'cenas'}): a cor deles fica diferente das imagens.")
            if real:
                self.warnings.append(f"LUT de cor não é aplicado nos trechos de vídeo real ({len(real)} "
                                     f"{'cena' if len(real) == 1 else 'cenas'}): a cor deles fica diferente das "
                                     "imagens.")
        videos.update(real)
        # Camada de edição: o acervo dos subplanos e os arquivos deles já recortados e gradados como os da cena.
        self.edit_pool = edit_pool(doc) if edit_resolve.edit_active(doc) else None
        self.shot_files = self.prepare_shot_files(self.edit_pool) if edit_resolve.edit_active(doc) else None
        # O material dos subplanos (B-roll de terceiros) também pede o aviso de Content ID.
        if any(m.editorial for m in edit_resolve.shown_materials(doc, self.edit_pool)):
            self.warnings.append(EDITORIAL_WARNING)

        results: dict[str, Any] = {}
        extra: dict[str, Any] = {}
        if self.multi_track:
            results, extra = self._run_multi_track(tts_out, timeline_images, layers, videos)
        for lang in [] if self.multi_track else self.langs:
            self._check()
            narration: dict[str, NarrationClip] = {}
            hashes: dict[str, str] = {}
            # Prévia com a voz local: cada trecho dura o que vai durar no vídeo final (`voice_pace`).
            tempos, pace = self.preview_pace(lang, tts_out)
            self.learn_pace(lang, tts_out)
            for seg in doc.segments:
                h, out = tts_out[(seg.id, lang)]
                words = self.alignment(seg.id, lang, h, out)
                tempo = tempos.get(seg.id, 1.0)
                if tempo != 1.0:
                    words = dubbing.scale_words(normalize_words(words, float(out["duration"])), tempo)
                    path, h, duration = self.paced(h, out, tempo)
                    out = {**out, "path": path, "duration": duration}
                narration[seg.id] = NarrationClip(segment_id=seg.id, path=out["path"], duration=out["duration"], words=words)
                hashes[seg.id] = h
                self._tick("Alinhamento das palavras", W_ALIGN)
            timeline = self.timeline(lang, narration, timeline_images, layers, videos)
            lang_images = images
            if engine3d:
                # As cenas já em quadros: o 3D sai contínuo sobre a fala e cada cena recebe o trecho dela. O pôster
                # (quadro do meio) não vai para a tela, só para a base da capa.
                clips3d, posters = cenas3d.build(self, lang, narration, timeline)
                lang_images = {**images, **posters}
                timeline = self.timeline(lang, narration, timeline_images, layers, {**videos, **clips3d})
            if pace:
                timeline["pace"] = pace
                self.pace[lang] = pace
            self._lut_news_photos(timeline)
            text_regions.annotate_timeline(timeline, self.store.abs)
            self.warnings += timeline.pop("warnings", [])  # ex.: manchete do cartão de notícia sem tempo de leitura
            mix_rel = self.mix(lang, timeline, hashes)
            self._tick("Áudio mixado", W_MIX)
            entry = self._write_outputs(lang, timeline, mix_rel, timeline_to_srt(timeline))
            if self.mode == "final":
                self._render_final(lang, timeline, mix_rel, lang_images, entry)
            results[lang] = entry
        self.sink.progress(1.0, "Concluído")
        return {
            **extra,
            "mode": self.mode,
            "langs": results,
            "generated": self.stats.generated,
            "reused": self.stats.reused,
            "cost_usd": round(self.stats.cost_usd, 4),
            "preview_only_providers": sorted(self.stats.noncommercial),
            "warnings": list(dict.fromkeys(self.warnings)),
            **({"preview_pace": dict(self.pace)} if self.pace else {}),
            "music": self.music_used,
            "artifacts": sorted(f"{kind}:{h}" for kind, h in self.store.touched),
        }

    @cached_property
    def video_presenter(self) -> Presenter | None:
        """O avatar do apresentador que vale nas cenas deste projeto (canal + projeto + estilo; None desligado)."""
        if not self.doc.channel_id:
            return None
        try:
            from studio.core.project import presenter as presenter_core

            return presenter_core.project_presenter(self.doc, self.style, purpose="video")
        except Exception as exc:  # noqa: BLE001 - sem avatar o vídeo sai como antes
            log.warning("avatar do apresentador indisponível no build: %s", exc)
            return None

    @cached_property
    def background(self) -> Any:
        """O vídeo de fundo que vale no projeto (projeto + canal; `BackgroundVideo`) ou None desligado."""
        from studio.core.project.characters import channel_bible
        from studio.core.project.document import effective_background

        try:
            return effective_background(self.doc.background, channel_bible(self.doc.channel_id))
        except Exception as exc:  # noqa: BLE001 - sem o fundo o vídeo sai como antes
            log.warning("vídeo de fundo indisponível no build: %s", exc)
            return None

    def apply_background(self, timeline: dict[str, Any]) -> None:
        """Põe o vídeo de fundo (`bg`) nas cenas da timeline: os proxies dos arquivos e o trecho de cada cena."""
        bg = self.background
        if bg is None:
            return
        from studio.media import background_video

        fmt = self.style.format
        proxies, warnings = background_video.prepare(bg, self.doc.id, f"{self.doc.id}:{self.doc.seed}",
                                                     float(timeline.get("duration") or 0.0), width=fmt.width,
                                                     height=fmt.height, fps=fmt.fps)
        self.warnings += warnings
        if not proxies:
            self.warnings.append("O vídeo de fundo está ligado, mas nenhum arquivo pôde ser usado: o vídeo saiu "
                                 "sem ele.")
            return
        background_video.assign(timeline["scenes"], proxies, bg.mode, bg.dim, int(timeline["fps"]))
        self.bg_proxies = proxies

    def timeline(self, lang: str, narration: dict[str, NarrationClip], images: dict[str, str | None],
                 layers: dict[str, list[str]] | None, videos: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
        """A timeline do idioma com o vídeo de fundo (quando ligado) nas cenas."""
        out = self._timeline(lang, narration, images, layers, videos)
        self.apply_background(out)
        return out

    def _timeline(self, lang: str, narration: dict[str, NarrationClip], images: dict[str, str | None],
                  layers: dict[str, list[str]] | None, videos: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
        """A timeline do idioma. Com o avatar ligado, distribui o avatar pelas cenas com os tempos reais da narração
        (`workers.pipeline.presenter.assign`, numa cópia do documento: o manual vence, o automático é refeito) e
        monta a timeline com a camada do avatar. Sem avatar, é a timeline de sempre (mesmos hashes de bloco)."""
        presenter = self.video_presenter
        edit = {"pool": self.edit_pool, "shot_files": self.shot_files}
        if presenter is None:
            return build_timeline(self.doc, self.style, lang, narration, images, layers, videos, **edit)
        from studio.workers.pipeline import presenter as presenter_scenes

        draft = build_timeline(self.doc, self.style, lang, narration, images, layers, videos, **edit)
        fps = float(draft["fps"])
        words: dict[str, list[Word]] = {}
        times: dict[str, tuple[float, float]] = {}
        for scene in draft["scenes"]:
            f0 = int(scene["from"])
            times[scene["id"]] = (f0 / fps, (f0 + int(scene["durationInFrames"])) / fps)
            words[scene["id"]] = [Word(w["text"], (f0 + w["from"]) / fps, (f0 + w["to"]) / fps)
                                  for w in scene.get("words") or []]
        doc = self.doc.model_copy(deep=True)
        vertical = self.style.format.height > self.style.format.width
        issues = presenter_scenes.assign(doc, presenter, words, scene_times=times, vertical=vertical)
        if issues:
            log.info("avatar: %s", "; ".join(i.message for i in issues))
        return build_timeline(doc, self.style, lang, narration, images, layers, videos, presenter=presenter, **edit)

    def prepare_shot_files(self, pool: Pool | None) -> dict[str, str | None]:
        """Os arquivos dos subplanos de mídia e do acervo como o renderer recebe: a imagem recortada no tamanho do
        vídeo (`fit_media`, cache "media", como a da cena) e com o LUT do estilo; o vídeo como está. None: o arquivo
        sumiu (o plano fica com o visual da cena, com aviso da timeline). Assim o corte dentro da cena não troca de
        cor, o renderer não lê foto em resolução cheia a cada quadro e item apagado não derruba o render."""
        width, height = self.style.format.width, self.style.format.height
        anchor = anchor_for(width, height, self.style.edit.captions.position)
        files: dict[str, str | None] = {}
        for rel, owner in edit_resolve.shot_sources(self.doc, pool):
            src = self.store.abs(rel)
            if not src.is_file():
                files[rel] = None
                continue
            if not rel.lower().endswith(lut_mod.IMAGE_EXTS):
                files[rel] = rel  # vídeo: o renderer toca o arquivo (sem LUT, como o clipe da cena)
                continue
            if isinstance(owner, PoolItem):
                ratio = (owner.w / owner.h) / (width / height) if owner.w and owner.h and width and height else 1.0
                fit, focus = ("contain" if max(ratio, 1 / ratio) > CONTAIN_RATIO else "cover"), None
            else:
                fit, focus = resolve_fit(owner, width, height), owner.focus
            inputs = {"media": rel, "size": [width, height], "fit": fit, "focus": focus or "center", "anchor": anchor,
                      "v": 1}
            h = hash_obj(inputs)
            with _media_lock:
                cached = self.store.lookup("media", h)
                if cached:
                    self.stats.hit("media", True)
                    files[rel] = cached["path"]
                    continue
                out = fit_media(src, self.store.dir_for("media", h) / "image.jpg", width, height, fit=fit,
                                focus=focus, anchor_y=anchor)
                out_rel = self.store.rel(out)
                self.store.save("media", h, {"path": out_rel, "files": [out_rel], "source": "shot"}, "pillow")
            self.stats.hit("media", False)
            files[rel] = out_rel
        images = {k: v for k, v in files.items() if v and v.lower().endswith(lut_mod.IMAGE_EXTS)}
        if images:
            before = dict(self.lut_graded)  # `lut_images` troca o mapa; o da foto do cartão de notícia fica
            graded = self.lut_images(images)
            self.lut_graded = {**before, **self.lut_graded}
            files.update(graded)
        return files

    def _write_outputs(self, lang: str, timeline: dict[str, Any], mix_rel: str, srt: str) -> dict[str, Any]:
        """Grava a timeline e as legendas do idioma na pasta de saída e devolve a entrada do resultado.

        `timeline.json` e `legendas.srt` são da última prévia ou render (o player lê a timeline daí). No render final
        também sai uma cópia própria (`timeline-final.json`, `legendas-final.srt`) e a entrada aponta para ela: uma
        prévia depois do render (tradução editada, outro modo de entrega) regrava os arquivos comuns, e as legendas
        enviadas ao YouTube ou postas no pacote precisam bater com o MP4 e as faixas do último render final."""
        out_dir = self.outputs_dir(lang)
        timeline_doc = {**timeline, "mix": mix_rel, "version": self.version or service.get_project_row(self.project_id)["current_version"]}
        timeline_text = json.dumps(timeline_doc, ensure_ascii=False)
        (out_dir / "timeline.json").write_text(timeline_text, encoding="utf-8")
        srt_path = out_dir / "legendas.srt"
        srt_path.write_text(srt, encoding="utf-8")
        timeline_path = out_dir / "timeline.json"
        if self.mode == "final":
            timeline_path = out_dir / "timeline-final.json"
            timeline_path.write_text(timeline_text, encoding="utf-8")
            srt_path = out_dir / "legendas-final.srt"
            srt_path.write_text(srt, encoding="utf-8")
        return {
            "timeline": self.store.rel(timeline_path),
            "mix": mix_rel,
            "srt": self.store.rel(srt_path),
            "duration": timeline["duration"],
            "scenes": len(timeline["scenes"]),
            "chapters": timeline.get("chapters", []),
        }

    def _render_final(self, lang: str, timeline: dict[str, Any], mix_rel: str, images: dict[str, str | None],
                      entry: dict[str, Any]) -> None:
        """Renderiza os blocos, monta o MP4 e a thumbnail do idioma (modo "final")."""
        out_dir = self.outputs_dir(lang)
        chunk_paths = self.render_chunks(lang, timeline, lambda msg: self._tick(msg, W_CHUNK))
        final_rel = self.final_video(lang, timeline, chunk_paths, mix_rel)
        slug = "".join(ch if ch.isalnum() else "-" for ch in self.doc.title.lower())[:60].strip("-") or "video"
        target = out_dir / f"{slug}.mp4"
        shutil.copyfile(self.store.abs(final_rel), target)
        entry["video"] = self.store.rel(target)
        self._tick("Vídeo final montado", W_FINAL)
        thumb_rel = self.thumbnail(lang, images)
        if thumb_rel:
            thumb_target = out_dir / "thumbnail.jpg"
            shutil.copyfile(self.store.abs(thumb_rel), thumb_target)
            entry["thumbnail"] = self.store.rel(thumb_target)
            if lang in self.covers:
                entry["cover"] = self.covers[lang]
        self._tick("Thumbnail pronta", W_THUMB)

    # ---------------------------------------------------------------------------------------
    # Modo B: várias faixas de idioma no mesmo vídeo (README §7.3)
    # ---------------------------------------------------------------------------------------
    def stretched(self, tts_hash: str, tts_out: dict[str, Any], tempo: float) -> tuple[str, str]:
        """Narração acelerada ou desacelerada por `tempo` (FFmpeg atempo), em cache: (caminho relativo, hash). Sem
        ajuste (`fit_segments` já arredonda para 1.0 o que o FFmpeg não aplicaria), devolve a própria narração."""
        if abs(tempo - 1.0) < dubbing.TEMPO_STEP:
            return tts_out["path"], tts_hash
        inputs = {"tts": tts_hash, "tempo": round(tempo, 3), "v": 1}
        h = hash_obj(inputs)
        cached = self.store.lookup("dub", h)
        if cached and self.store.abs(cached["path"]).is_file():
            self.stats.hit("dub", True)
            return cached["path"], h
        out = dubbing.stretch(self.store.abs(tts_out["path"]), self.store.dir_for("dub", h) / "voice.wav", tempo)
        rel = self.store.rel(out)
        self.store.save("dub", h, {"path": rel, "files": [rel], "tempo": round(tempo, 3)}, "ffmpeg")
        self.stats.hit("dub", False)
        return rel, h

    def _run_multi_track(self, tts_out: dict[tuple[str, str], tuple[str, dict[str, Any]]],
                         images: dict[str, str | None],
                         layers: dict[str, list[str]] | None = None,
                         videos: dict[str, dict[str, Any]] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """Uma imagem (a do idioma principal) e uma faixa de áudio por idioma, todas com a mesma duração.

        O tempo de cada segmento é o da narração principal, esticado só quando outro idioma não cabe nem acelerado
        até `dubbing.MAX_SPEEDUP`. Cada idioma é mixado sobre a mesma timeline (mesma trilha e efeitos). No modo
        "final", só o idioma principal vira MP4; os outros viram WAV e entram no pacote para o YouTube Studio.
        """
        from studio.workers.pipeline.authoring import lang_name

        doc = self.doc
        primary = doc.primary_language
        others = [lang for lang in self.langs if lang != primary]
        seg_ids = [seg.id for seg in doc.segments]
        durations = {lang: {sid: float(tts_out[(sid, lang)][1]["duration"]) for sid in seg_ids} for lang in self.langs}
        fits = {f.segment_id: f for f in dubbing.fit_segments(seg_ids, durations, primary)}
        self.warnings += dubbing.fit_warnings(list(fits.values()), primary, lang_name)
        if any(s.overlay_text or s.card is not None for s in doc.scenes):
            self.warnings.append(
                f"Faixas de idioma no mesmo vídeo: os textos na tela ficam em {lang_name(primary)} em todas as faixas "
                "(as legendas não são queimadas: vão como legenda de cada idioma)."
            )
        gap = self.style.voice.gap_s

        # Idioma principal: a timeline do vídeo, com a vaga de cada segmento (a narração e silêncio no fim).
        clips: dict[str, NarrationClip] = {}
        hashes: dict[str, str] = {}
        for seg in doc.segments:
            h, out = tts_out[(seg.id, primary)]
            words = self.alignment(seg.id, primary, h, out)
            clips[seg.id] = NarrationClip(segment_id=seg.id, path=out["path"], duration=fits[seg.id].slot, words=words)
            hashes[seg.id] = h
            self._tick("Alinhamento das palavras", W_ALIGN)
        timeline = self.timeline(primary, clips, images, layers, videos)
        self._lut_news_photos(timeline)
        text_regions.annotate_timeline(timeline, self.store.abs)
        self.warnings += timeline.pop("warnings", [])
        starts = {n["segment_id"]: n["start"] for n in timeline["narration"]}
        placed = [
            (starts[seg.id], starts[seg.id] + fits[seg.id].slot + gap,
             normalize_words(clips[seg.id].words, float(tts_out[(seg.id, primary)][1]["duration"])))
            for seg in doc.segments
        ]
        final = self.mode == "final"
        mix_rel = self.mix(primary, timeline, hashes)
        self._tick("Áudio mixado", W_MIX)
        results: dict[str, Any] = {primary: self._write_outputs(primary, timeline, mix_rel, dubbing.narration_srt(placed))}

        # Outros idiomas: a narração (acelerada quando precisa) nos mesmos inícios de segmento.
        for lang in others:
            self._check()
            narration = []
            dub_hashes: dict[str, str] = {}
            placed = []
            for seg in doc.segments:
                h, out = tts_out[(seg.id, lang)]
                fit = fits[seg.id]
                tempo = fit.tempos.get(lang, 1.0)
                words = normalize_words(self.alignment(seg.id, lang, h, out), float(out["duration"]))
                path, dh = self.stretched(h, out, tempo)
                narration.append({"segment_id": seg.id, "path": path, "start": starts[seg.id],
                                  "duration": round(float(out["duration"]) / tempo, 3)})
                dub_hashes[seg.id] = dh
                placed.append((starts[seg.id], starts[seg.id] + fit.slot + gap, dubbing.scale_words(words, tempo)))
                self._tick("Alinhamento das palavras", W_ALIGN)
            dub_timeline = {**timeline, "lang": lang, "narration": narration}
            dub_mix = self.mix(lang, dub_timeline, dub_hashes, wav=final)
            self._tick("Faixa de idioma mixada", W_MIX)
            entry = self._write_outputs(lang, dub_timeline, dub_mix, dubbing.narration_srt(placed))
            entry["dub_of"] = primary
            entry["max_tempo"] = max((fits[sid].tempos.get(lang, 1.0) for sid in seg_ids), default=1.0)
            entry["min_tempo"] = min((fits[sid].tempos.get(lang, 1.0) for sid in seg_ids), default=1.0)
            results[lang] = entry

        if final:
            self._render_final(primary, timeline, mix_rel, images, results[primary])
        summary = dubbing.fit_summary(list(fits.values()), primary)
        extra: dict[str, Any] = {"delivery": dubbing.MULTI_TRACK, "dub": summary}
        if final:
            folder = self.outputs_dir("faixas-youtube")
            try:
                manifest = dubbing.write_package(folder, doc=doc, entries=results, data_dir=self.settings.data_dir,
                                                 summary=summary, warnings=list(dict.fromkeys(self.warnings)),
                                                 label=lang_name)
            except OSError as exc:
                # O vídeo e as faixas já estão prontos: o pacote é só a cópia para o Studio e pode ser refeito na
                # aba Saída. Não perde o render por um arquivo aberto no player ou no editor.
                log.warning("pacote de faixas não gravado: %s", exc)
                self.warnings.append(f"{dubbing.PACKAGE_BUSY[0].upper()}{dubbing.PACKAGE_BUSY[1:]} (aba Saída).")
            else:
                extra["dub_package"] = {"folder": self.store.rel(folder),
                                        "checklist": self.store.rel(folder / "CHECKLIST.md"),
                                        "langs": manifest["langs"]}
        return results, extra


def music_ref_s(info: dict[str, Any]) -> float | None:
    """Trecho (s) onde o mix mede o ganho da trilha: com várias camas, só a 1ª (cada faixa fica no `volume_db` dela);
    com uma, None (o arquivo todo). Vai até o início da 2ª cama (antes do cruzamento)."""
    beds = info.get("beds") or []
    return float(beds[1]["start_s"]) if len(beds) > 1 else None


def resolve_reused_images(doc: ProjectDoc, images: dict[str, str | None]) -> None:
    """Cena que reaproveita mostra a imagem da raiz da cadeia; referência solta ou ciclo fica sem imagem (o
    renderer usa o fundo animado). Imagem fixada na própria cena vale mais que a da raiz."""
    for scene in doc.scenes:
        if scene.visual.reuse_of and not scene.visual.asset:
            root = doc.reuse_root(scene)
            images[scene.id] = images.get(root.id) if root else None


def _srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def timeline_to_srt(timeline: dict[str, Any]) -> str:
    fps = timeline["fps"]
    entries = []
    for scene in timeline["scenes"]:
        for line in scene.get("captions", []):
            start = (scene["from"] + line["from"]) / fps
            end = (scene["from"] + line["to"]) / fps
            text = " ".join(w["text"] for w in line["words"]).strip()
            if text:
                entries.append((start, end, text))
    out = []
    for i, (start, end, text) in enumerate(entries, 1):
        out.append(f"{i}\n{_srt_time(start)} --> {_srt_time(max(end, start + 0.3))}\n{text}\n")
    return "\n".join(out)


def _spoken_text(tts_out: dict[str, Any]) -> str | None:
    """Texto falado que a voz recebeu ("dois mil e vinte e cinco" no lugar de "2025"), quando há mapa de volta."""
    return tts_out.get("spoken") if tts_out.get("spoken_map") is not None else None


def _bare_builder(project_id: str, mode: Mode, doc: ProjectDoc | None = None,
                  langs: list[str] | None = None) -> Builder:
    """Builder só para fazer contas (plano, chaves de cache): não grava nada nem chama provedores."""
    builder = Builder.__new__(Builder)
    builder.project_id = project_id
    builder.mode = mode
    builder.doc = doc or service.get_doc(project_id)
    builder.style = get_style(builder.doc.style_id, builder.doc.style_overrides)
    builder.langs = langs or list(builder.doc.languages)
    if dubbing.is_multi_track(builder.style, builder.doc) and builder.doc.primary_language not in builder.langs:
        # Modo B: o build sempre grava o idioma principal (referência do tempo), como em `Builder.__init__`.
        builder.langs = [builder.doc.primary_language, *builder.langs]
    builder.sink = ProgressSink()
    builder.store = ArtifactStore()
    builder.settings = get_settings()
    builder.stats = BuildStats()
    builder.warnings = []
    builder._pronunciation = None
    builder.edit_pool = None  # a camada de edição só é montada no `run`
    builder.shot_files = None
    builder.pace = {}
    builder.bg_proxies = []  # o vídeo de fundo só é preparado no `run` (a capa sem imagem fica sem o quadro dele)
    builder.covers = {}
    builder._settle_pending_media()
    return builder


def refresh_cover(project_id: str, doc: ProjectDoc | None = None) -> list[str]:
    """Refaz só a capa do último vídeo final, em cada idioma com MP4 (o material oficial foi liberado ou tirado depois
    do render): no computador, sem tocar na voz, nas imagens nem no vídeo. Devolve os idiomas refeitos: nenhum sem
    vídeo final, sem pacote travado (a capa antiga, pela cena) ou com a capa que não depende de material oficial.
    `BuildError` quando a capa não sai: nada é trocado."""
    from studio.workers.visual import thumbs as visual_thumbs

    row = service.get_project_row(project_id)
    langs = ((row["settings"] or {}).get("last_final") or {}).get("langs") or {}
    builder = _bare_builder(project_id, "final", doc)
    chosen = builder.doc.locked_package()
    made: dict[str, str] = {}
    for lang in [lang for lang, entry in langs.items() if entry.get("video") and chosen is not None]:
        images = visual_thumbs.scene_images(row, builder.doc, lang)
        if visual_thumbs.cover_state(builder.doc, builder.style, images, chosen)["state"] == "ok":
            continue
        rel = builder.package_thumbnail(lang, dict(images))
        if rel is None:
            raise BuildError(f"A capa nova não saiu; a do vídeo continua a mesma: {builder.cover_error}")
        made[lang] = rel
    if not made:
        return []
    # Desenhar leva um instante: o resultado é relido para não desfazer o que outro job gravou nele nesse meio tempo.
    last = (service.get_project_row(project_id)["settings"] or {}).get("last_final") or {}
    entries = dict(last["langs"])
    for lang, rel in made.items():
        target = builder.settings.outputs_dir / project_id / lang / "thumbnail.jpg"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(builder.store.abs(rel), target)
        entries[lang] = {**entries[lang], "thumbnail": builder.store.rel(target), "cover": builder.covers[lang]}
    warnings = [w for w in last.get("warnings") or [] if w != visual_thumbs.COVER_BLOCKED]
    if visual_thumbs.COVER_BLOCKED in builder.warnings:
        warnings.append(visual_thumbs.COVER_BLOCKED)
    service.update_settings_key(project_id, "last_final", "langs", entries)
    service.update_settings_key(project_id, "last_final", "warnings", warnings)
    if isinstance(last.get("artifacts"), list):  # build antigo, sem manifesto, continua sem (a limpeza lê a timeline)
        kept = [a for a in last["artifacts"] if not a.startswith("thumbnail:")]
        covers = [f"{kind}:{h}" for kind, h in builder.store.touched]
        service.update_settings_key(project_id, "last_final", "artifacts", sorted([*kept, *covers]))
    return list(made)


def current_artifact_keys(project_id: str, doc: ProjectDoc | None = None) -> set[tuple[str, str]]:
    """(tipo, hash) das narrações, alinhamentos e imagens que a versão atual do projeto (ou `doc`, ex.: a cabeça de
    um ramo A/B) usa, na prévia e no vídeo final, existam ou não no cache. A limpeza do cache protege essas chaves
    mesmo sem build salvo (ex.: render que gravou as narrações pagas e falhou depois). Só faz contas: não marca o
    último uso nem chama provedores."""
    keys: set[tuple[str, str]] = set()
    doc = doc or service.get_doc(project_id)
    modes: tuple[Mode, ...] = ("preview", "final")
    for mode in modes:
        builder = _bare_builder(project_id, mode, doc)
        for lang in builder.langs:
            for seg in doc.segments:
                inputs = builder.narration_inputs(seg.id, lang)
                tts_hash = hash_obj(inputs)
                keys.add(("tts", tts_hash))
                tts_out = builder.store.peek("tts", tts_hash)
                if tts_out is not None:
                    keys.add(("align", hash_obj(builder.align_inputs(seg.id, lang, tts_hash, tts_out))))
        for scene in doc.ordered_scenes():
            inputs = builder.image_inputs(scene)
            if inputs is not None:
                keys.update(("image", key) for key in builder.image_keys(inputs, scene))
    return keys


def plan(project_id: str, langs: list[str] | None = None, doc: ProjectDoc | None = None,
         mode: Mode = "final") -> dict[str, Any]:
    """Estimativa do que um build vai gerar: no modo "final", o que a renderização grava com a voz final; no
    "preview", o que a prévia refaz depois de uma edição (a narração da prévia sai da voz local, sem cota)."""
    builder = _bare_builder(project_id, mode, doc, langs)
    missing_tts = [{"segment_id": seg_id, "lang": lang, "chars": chars}
                   for seg_id, lang, chars in builder.narrations_to_record()]
    missing_images = []
    # Cenas dirigidas sem direção (estilo trocado): o build recusa até as cenas serem refeitas, então não entram.
    lost_ids = scenes_without_direction(builder.doc)
    lost = set(lost_ids)
    # Vídeo de fundo no vídeo todo: nenhuma imagem de IA é gerada (o gameplay toma o lugar delas).
    bg_all = builder.background is not None and builder.background.mode == "all"
    for scene in builder.doc.ordered_scenes():
        if bg_all or scene.visual.asset or scene.id in lost:
            continue  # imagem fixada (ou upload): nada a gerar
        inputs = builder.image_inputs(scene)
        if inputs is None:
            continue
        # Imagem de teste (placeholder) é refeita quando há um gerador melhor: também entra na conta.
        _, cached = builder.cached_image(inputs, scene)
        if (not cached or builder._better_available(inputs["chain"], cached.get("provider"))
                or (inputs.get("references") and builder.references_pending(inputs["chain"], cached))):
            missing_images.append(scene.id)
    # Só a voz local quando todos os trechos que faltam saem dela (idioma sem voz local usa a voz final).
    langs = {m["lang"] for m in missing_tts} or set(builder.langs)
    local = all(builder.local_preview(lang) for lang in langs)
    if local:
        tts_provider = _first_available(registry.resolve_chain("tts", registry.PREVIEW_TTS_CHAIN))
    else:
        tts_chain = registry.resolve_chain("tts", builder.style.voice.chain)
        tts_provider = _first_available(builder.final_chain(tts_chain) if builder.final_voice_only() else tts_chain)
    img_provider = _first_available(registry.resolve_chain("image", builder.style.art.image_chain))
    img_price = getattr(registry.get(img_provider), "price", 0.0) if img_provider else 0.0
    est = len(missing_images) * img_price
    tts_seconds = sum(m["chars"] for m in missing_tts) / 15 * 0.5 if local else len(missing_tts) * 6
    result: dict[str, Any] = {
        "mode": mode,
        "tts_missing": missing_tts,
        "tts_chars": sum(m["chars"] for m in missing_tts),
        "tts_local": local,
        # nada a pagar pela voz: a local, a de teste (offline) ou tudo já gravado (o som de rascunho só sai assim)
        "tts_free": local or builder.settings.offline or not missing_tts,
        "images_missing": missing_images,
        "direction_missing": lost_ids,
        "tts_provider": tts_provider,
        "tts_voice": builder.style.voice.voice,
        "image_provider": img_provider,
        "estimated_cost_usd": round(est, 4),
        "estimated_seconds": round(tts_seconds + len(missing_images) * _IMAGE_SECONDS.get(img_provider, 12)),
    }
    # Créditos da voz final pelo `credits_per_char` do canal (ADR 0002); None quando não se aplica.
    from studio.workers.ops.estimate import credits_estimate

    result["credits_estimate"] = credits_estimate(project_id, result["tts_chars"], local, tts_provider)
    # Mídia real (só quando há: o plano de um projeto sem mídia fica igual): cenas que mostram a mídia em vez de
    # gerar imagem, e as que perderam o arquivo.
    media_scenes = [s for s in builder.doc.ordered_scenes() if s.visual.media is not None and s.visual.media.asset]
    if media_scenes:
        result["media_scenes"] = [s.id for s in media_scenes]
    if builder.pending_media:
        # Mídia do acervo ainda não anexada: o build mostra a reserva (que entra em `images_missing` quando é IA).
        result["media_pending"] = list(builder.pending_media)
    media_missing = [s.id for s in media_scenes if not builder.store.abs(s.visual.media.asset).is_file()]  # type: ignore[union-attr,arg-type]
    if media_missing:
        result["media_missing"] = media_missing
    # Parallax 2.5D (só quando alguma cena usa): cenas e o download do modelo de profundidade, se faltar.
    parallax_scenes = [s.id for s in builder.doc.ordered_scenes()
                       if (scene_needs_image(s) or s.visual.asset or s.visual.media is not None or s.visual.reuse_of)
                       and s.kind not in NO_VISUAL_LAYER_KINDS
                       and scene_motion(builder.doc, builder.style, s) == PARALLAX]
    if parallax_scenes:
        result["parallax_scenes"] = parallax_scenes
        depth_ok, depth_reason = depth_mod.availability()
        if not depth_ok:
            # Nada vai ser baixado: as cenas sem camadas no cache ficam com o Ken Burns.
            result["parallax_unavailable"] = depth_reason
        elif not depth_mod.model_ready():
            result["depth_model_mb"] = depth_mod.MODEL_MB
    # Vídeo IA (só quando há cena marcada): a prévia e a renderização não geram clipe; aqui só o aviso do que falta.
    marked = video_clips.video_scenes(builder.doc)
    if marked:
        missing_clips = [s.id for s in marked if video_clips.blocked_reason(builder.doc, s) is None
                         and video_clips.cached_clip(builder, s, video_clips.known_image(builder, s)) is None]
        result["video_scenes"] = [s.id for s in marked]
        if missing_clips:
            result["video_missing"] = missing_clips
    return result


def _first_available(chain: list[str]) -> str | None:
    for provider_id in chain:
        ok, _ = registry.get(provider_id).availability()
        if ok and not registry.quota_exhausted_today(provider_id):
            return provider_id
    return None
