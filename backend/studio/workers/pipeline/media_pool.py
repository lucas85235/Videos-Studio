"""Acervo de material real antes do storyboard e anexo automático do escolhido (ADR 0004 §3.4).

`gather(doc, style)` junta, ANTES do LLM do storyboard, o material real que o vídeo pode mostrar. Cada coletor é
independente: a falha de um vira aviso em `Pool.warnings` e os outros seguem.

1. Material próprio (`own`): mídia anexada à mão no projeto (também a de coletas anteriores, enquanto o arquivo
   existir), arquivos em `uploads/<projeto>/acervo/` (enviados pela tela do Acervo) e a biblioteca do canal
   (thumbkit: quadros e objetos sem transparência; os vídeos do kit viram trechos oficiais). Também os trechos dos
   Meus vídeos do canal e de todos os canais (`pool_library`), com teto, rodízio e faixa própria no corte.
2. Capturas de página (`capture`): as provas já feitas no projeto e, na coleta completa com o Playwright, as fontes
   do roteiro (`doc.sources`) — sempre a imagem LIMPA, com os retângulos dos trechos para o renderer animar o destaque.
3. Trechos de links oficiais dados pelo usuário (`settings.pool_links`), cortados em planos por `media/clips.py`.
4. Fotos livres (`media_search`: Commons, Openverse, Pexels) e vídeos do Pexels, por tópico do roteiro (só online).
   O mockup com a tela vazia (chroma crua, branca ou desligada) fica de fora: pela descrição na coleta (`is_mockup`)
   e pela imagem baixada no anexo (`media/empty_screen.py`), que passa para a reserva. Também a prévia de banco pago
   com marca d'água, a arte de fã e a proporção que pediria laterais desfocadas (`bank_misfit`, na coleta) e a foto
   de portfólio com moldura (`media/stock_frame.py`, no anexo). Se a foto tem a ver com a cena é com `fits_scene`.
5. Arte oficial e notícias (`media_find`): uma chamada por vídeo, até 15 tópicos (só com o Claude Code buscando na web).
6. Anti-repetição: item parecido (dHash) ou o mesmo (`source_id`; numa imagem, também o endereço do arquivo) usado
   nos últimos 10 vídeos do canal perde nota. Trecho de vídeo conta pelo plano, nunca pelo link inteiro.

Duas coletas: a RÁPIDA (padrão, dentro do job do storyboard) só usa o que já está baixado e analisado, sem yt-dlp,
corte de vídeo novo, navegador nem chamada paga; a COMPLETA (`full=True`, job `media_pool`, botão "Atualizar acervo",
que roda sozinho quando o usuário dá links ou envia arquivos) faz tudo, com progresso e cancelamento.

`attach_chosen(doc, pool)` anexa sozinho o item que a cena cita em `visual.media.pool_id`, seja a `MediaRef`
pendente (`pending_ref`) ou uma que aponte para fora da pasta do projeto (`needs_attach`): o trecho vira proxy mudo
do plano, a imagem é normalizada e copiada. Item que não baixa cai na reserva (`fallbacks`); sem reserva, a cena
volta à imagem de IA, repete a mídia real vizinha ou fica sem imagem, e o aviso diz qual. O anexo também distribui o
material no tempo (`sources.reuse_problem`): o mesmo item (ou o mesmo arquivo baixado) aparece no máximo
`ITEM_MAX_USES` vezes, a `ITEM_REUSE_GAP_S` ou mais uma da outra, e não fica mais que o limite de mesma imagem
seguido; o que passa disso troca por outro item real da reserva e, sem nenhum, fica com aviso. O achado `faltou_real` é
da conferência do storyboard (`missing_real` fica de helper). `prompt_block(pool)` dá as linhas do acervo para o
pedido do storyboard.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image

from studio.config import get_settings
from studio.core.project.document import MediaRef, ProjectDoc, Scene, SceneCard
from studio.core.project.pool import POOL_ID_RE, Pool, PoolItem, load_pool
from studio.core.sources import (
    CARD_BACKDROP_KINDS,
    FALLBACK,
    ITEM_MAX_USES,
    ITEM_REUSE_GAP_S,
    OWN_SOURCE_PREFIXES,
    REAL_TIERS,
    TOUCH_S,
    item_tokens,
    looks_synthetic,
    media_tokens,
    overlay_blocks,
    prov_of_scene,
    reuse_problem,
)
from studio.core.styles.schema import StyleSpec
from studio.media import own_videos
from studio.media.lookalike import LookIndex
from studio.workers.jobs import JobContext, job
from studio.workers.pipeline import pool_library

log = logging.getLogger(__name__)

LINKS_KEY = "pool_links"
"""Chave em `projects.settings` com os links oficiais dados pelo usuário: `[{url, label, tier}]`."""
MAX_LINKS = 12
OWN_DIR = "acervo"
"""Pasta do projeto onde o usuário larga material próprio: `uploads/<projeto>/acervo/`."""
MAX_TOPICS = 15
MAX_PHOTO_TOPICS = 14  # cada país, cidade e pessoa citados ganha foto (QA de 25/11: China sem imagem)
MAX_VIDEO_TOPICS = 4
MAX_SOURCE_CAPTURES = 8
"""Fontes do roteiro capturadas por coleta completa (o vídeo longo cita 6 a 8 matérias; com 4, as do fim ficavam
sem prova na tela)."""
MAX_KIT_VIDEOS = 4
MAX_ITEMS = 240
MAX_PER_TOPIC = 30
"""Por tópico, fora os níveis reservados (foto livre, banco, meme...)."""
RESERVED_TIERS = ("own", "official", "capture")
"""Os níveis mais reais têm lugar garantido no corte do acervo e no pedido do storyboard."""
RESERVED_MAX = 180
RESERVED_PER_TOPIC = 60
MAX_ID_REGISTRY = 5000
MAX_FALLBACK_TRIES = 3
"""Reservas tentadas por cena quando o item escolhido não anexa."""
MAX_ATTACH_DOWNLOADS = 24
"""Piso de downloads por anexo (rede ruim não trava o storyboard por minutos)."""
ATTACH_DOWNLOAD_SLACK = 8
"""Folga para as reservas além de um download por cena pendente."""
MAX_ATTACH_DOWNLOADS_CAP = 160
"""Teto absoluto: um vídeo longo de 90 cenas cabe, um roteiro gigante não baixa sem fim."""


def attach_download_budget(pending: int) -> int:
    """Downloads permitidos num anexo com `pending` cenas esperando mídia do acervo. O piso fixo de 24 deixava o
    vídeo longo (dezenas de cenas com foto ou trecho de banco) cair na imagem de IA a partir da 25ª cena."""
    return min(MAX_ATTACH_DOWNLOADS_CAP, max(MAX_ATTACH_DOWNLOADS, pending + ATTACH_DOWNLOAD_SLACK))
VIDEO_WALL_CLOCK_S = 180.0
NOVELTY_WINDOW = 10
NOVELTY_PENALTY = 0.5
FIND_CACHE_KIND = "pool_find"
FIND_CACHE_VERSION = 2
"""Versão das regras da busca de arte oficial e notícias (`media_find`). A 2 recusa a capa de blog que é ilustração
(o campo `made`): a coleta completa não reaproveita a busca da versão anterior."""
OWN_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
OWN_VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v"})
VIDEO_MAX_BYTES = 120_000_000
OWN_VIDEO_MAX_BYTES = 2_000_000_000
"""Vídeo próprio enviado pela tela do Acervo."""

TIER_SCORE: dict[str, float] = {"own": 1.0, "official": 0.9, "capture": 0.85, "free": 0.7, "stock": 0.55,
                                "meme": 0.45, "graphic": 0.3, "ai": 0.0}
MOCKUP_TIERS = ("stock", "free")
"""Banco de imagens e fotos livres: de onde vêm os mockups com a tela vazia (chroma crua, branca ou desligada; ver
`media/empty_screen.py`). Material próprio, oficial e captura nunca são barrados por isso."""

TOPIC_DOC = "Já no projeto"
TOPIC_FILES = "Arquivos do projeto"
TOPIC_KIT = "Biblioteca do canal"
TOPIC_SOURCES = "Fontes do roteiro"
TOPIC_LINKS = "Links oficiais"
TOPIC_VIDEOS = pool_library.TOPIC

# Origem do item (prefixo do `source_id`) → `MediaRef.source`.
_PREFIX_SOURCE = {"acervo": "upload", "kit": "library", "kitvideo": "library", "yt": "youtube", "cap": "capture",
                  "capurl": "capture", "commons": "commons", "openverse": "openverse", "pexels": "pexels",
                  "pexels-video": "pexels", "found": "link", "own": "upload", own_videos.SOURCE_PREFIX: "library",
                  "game": "link"}


# --------------------------------------------------------------------------------------------
# Tópicos do roteiro
# --------------------------------------------------------------------------------------------


@dataclass
class Topic:
    id: str
    label: str
    query: str


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return " ".join("".join(ch if ch.isalnum() else " " for ch in text if not unicodedata.combining(ch)).split())


_TOKEN = re.compile(r"[\wÀ-ÿ'’\-]+|[.!?;:]")
_CONNECTORS = frozenset({"de", "da", "do", "das", "dos", "of", "the", "del", "la"})
# Palavras que só estão em maiúscula por abrir a frase (artigo, preposição, pronome): não são nome próprio.
_LEADING = frozenset(
    "o a os as um uma uns umas e em no na nos nas de do da dos das se mas mais ele ela eles elas isso isto esse essa "
    "este esta aquele aquela quando onde por para com como que foi era é sim não já hoje agora depois antes então "
    "the a an and in on at it this that these those when where el la los las un una y en".split()
)


def _proper_runs(text: str) -> list[tuple[str, bool]]:
    """Sequências de palavras com inicial maiúscula (com números colados, "GTA 6", e conectores no meio, "Rio de
    Janeiro"). Devolve (sequência, começa a frase)."""
    runs: list[tuple[str, bool]] = []
    current: list[str] = []
    start_of_sentence = True
    run_at_start = False

    def close() -> None:
        at_start = run_at_start
        while current and current[0].lower() in _LEADING:  # "O GTA 6", "A Rockstar": o artigo da frase sai
            current.pop(0)
            at_start = False
        while current and current[-1].lower() in _CONNECTORS:
            current.pop()
        if current:
            runs.append((" ".join(current), at_start))
        current.clear()

    for token in _TOKEN.findall(text):
        if token in ".!?;:":
            close()
            start_of_sentence = True
            continue
        proper = token[:1].isupper() or (token.isdigit() and bool(current)) or (
            len(token) > 1 and token.isupper())
        if proper:
            if not current:
                run_at_start = start_of_sentence
            current.append(token)
        elif current and token.lower() in _CONNECTORS:
            current.append(token)
        else:
            close()
        start_of_sentence = False
    close()
    return runs


def topics_of(doc: ProjectDoc, max_topics: int = MAX_TOPICS) -> list[Topic]:
    """Até `max_topics` tópicos do roteiro, sem LLM: entidades reais da direção de arte, nomes próprios que o roteiro
    repete (os mais citados primeiro) e, se faltar, o tema do vídeo."""
    labels: list[str] = []
    seen: set[str] = set()

    def add(label: str) -> None:
        clean = " ".join(label.split()).strip(" -'’")[:80]
        key = fold(clean)
        if len(key) >= 2 and key not in seen and len(labels) < max_topics:
            seen.add(key)
            labels.append(clean)

    if doc.art is not None:
        for entity in doc.art.entities:
            if entity.real and (entity.name or "").strip():
                add(entity.name)
    counts: dict[str, int] = {}
    first: dict[str, int] = {}
    shown: dict[str, str] = {}
    mid_sentence: set[str] = set()
    order = 0
    for seg in doc.segments:
        for run, at_start in _proper_runs(seg.text_for(doc.primary_language)):
            key = fold(run)
            if not key:
                continue
            counts[key] = counts.get(key, 0) + 1
            if key not in first:
                first[key], shown[key] = order, run
                order += 1
            if not at_start or len(run.split()) > 1 or any(c.isdigit() for c in run) or run.isupper():
                mid_sentence.add(key)
    ranked = sorted((k for k in counts if k in mid_sentence), key=lambda k: (-counts[k], first[k]))
    for key in ranked:
        add(shown[key])
    if len(labels) < 3:
        for text in (doc.topic, doc.title):
            if text and text.strip():
                add(text[:80])
    return [Topic(id=f"t{i}", label=label, query=label) for i, label in enumerate(labels, 1)]


# --------------------------------------------------------------------------------------------
# Banco de imagens: a foto tem a ver com a cena?
# --------------------------------------------------------------------------------------------

KEYWORD_TIERS = ("stock", "free")
"""Níveis que chegam por busca de palavra-chave (Pexels, Commons, Openverse). O resultado pode não ter nada a ver com a
cena: "ESET" devolve robôs, "ISO" devolve rolo de filme. Os outros níveis são a própria fonte (oficial, captura) ou a
escolha do usuário (próprio)."""

_TERM_MIN_LEN = 4
# Palavras que não dizem o assunto: ligação (pt/en) e o vocabulário de legenda de banco ("Close-up of a sleek ...").
_TERM_STOP = frozenset(
    "para pela pelo como mais muito isso esse essa este esta aqui onde quando ainda depois antes sobre entre todo toda "
    "todos todas agora cada porque the with from that this into over their there what when where which and for its "
    "close closeup photo image picture shot view background featuring showcasing detailed sleek modern vibrant "
    "white black dark light blue green".split()
)
# Palavra logo depois da marca que diz o modelo ("Xbox One", "Xbox Series", "iPhone Pro").
_MODEL_WORDS = frozenset("one series pro max mini lite slim plus ultra".split())
# Palavras curtas de ligação que não são marca ("pacote de 3", "pack of 3").
_HEAD_STOP = frozenset("de da do em no na of in on at to by and the com por".split())
# Palavras de conteúdo que não dizem o assunto da foto: o "vídeo" da fala ("vídeo curto") não é o "video" da legenda de
# banco ("close up video of a man"), "digital" e "online" servem a qualquer coisa, pessoa e adjetivo de luz e tamanho
# descrevem a pose, não o assunto.
_WEAK_TERMS = frozenset(
    "video videos clip footage stock real digital online internet live show total normal final original simple "
    "person people young group hand hands playing play using large small glowing bright colorful concept scene "
    "style design room backdrop setting indoor indoors outdoor outdoors game games gaming gamer".split()
)
# Marcas de aparelho: na foto, só com a marca citada na cena (e o mesmo modelo, se a foto diz o modelo).
_HARDWARE = frozenset(
    "xbox ps nintendo wii gameboy iphone ipad macbook geforce rtx gtx radeon ryzen".split()
)
_HARDWARE_ALIAS = {"playstation": "ps", "psn": "ps"}
# Linha de produto dentro da marca: "GeForce RTX 4090" e "RTX 4090" são a mesma placa.
_HARDWARE_FAMILY = {"rtx": "geforce", "gtx": "geforce"}
# Aparelho sem marca na descrição ("joysticks on a video game console"): com o modelo citado na cena, a foto não prova
# que é ele.
_HARDWARE_NOUNS = frozenset(
    "console consoles controller controllers joystick joysticks gamepad gamepads handheld smartphone smartphones "
    "cellphone gpu".split()
)
# Onde o prompt de reserva (em inglês) deixa o assunto e passa ao cenário: "A sealed parcel | on a gaming desk".
_PROMPT_TAIL = re.compile(
    r"[,.;:]|\b(?:on|in|at|beside|behind|near|under|over|against|next|while|during|inside|atop|above|below|beneath"
    r"|across|into|onto|from|amid|among)\b", re.I)
_MODEL_JOIN = frozenset("e ou and or".split())
_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9"}
_YEAR = re.compile(r"(?:19|20)\d\d")


def content_terms(*texts: object) -> set[str]:
    """Palavras de conteúdo dos textos, sem acento nem caixa (com o singular de quem termina em "s"). A sigla curta
    vale quando vem em maiúscula ou com número ("PC", "ISO", "PS5"): é o nome do assunto."""
    out: set[str] = set()
    for text in texts:
        if not isinstance(text, str):
            continue
        for word in re.findall(r"[^\W_]+", text):
            token = fold(word).replace(" ", "")
            if not token or token in _TERM_STOP:
                continue
            if len(token) >= _TERM_MIN_LEN:
                single = token[:-1] if token.endswith("s") and len(token) > _TERM_MIN_LEN else ""
                if single in _TERM_STOP:
                    continue  # "lights" é "light"
                out.add(token)
                if single:
                    out.add(single)
            elif len(token) >= 2 and (word.isupper() or any(ch.isdigit() for ch in word)):
                out.add(token)
    return out


def common_terms(*texts: object) -> set[str]:
    """`content_terms` só das palavras comuns da cena: sem os nomes próprios (maiúscula no meio da frase, sigla, sigla
    com número: "Rockstar", "Xbox Cloud Gaming", "ISO", "PC") e sem o texto todo em maiúscula (faixa, título: ali
    não dá para saber o que é nome). Nome próprio na fala não prova que a foto de banco é dele: o banco acha a palavra
    em qualquer sentido."""
    words: list[tuple[str, bool, bool]] = []  # (palavra, nome próprio pela caixa, abre a frase)
    for text in texts:
        if not isinstance(text, str) or not any(ch.islower() for ch in text):
            continue
        start = True
        for token in _TOKEN.findall(text):
            if token in ".!?;:":
                start = True
                continue
            proper = ((token[:1].isupper() and not start) or (len(token) > 1 and token.isupper())
                      or (any(ch.isdigit() for ch in token) and any(ch.isalpha() for ch in token)))
            words.append((token, proper, start))
            start = False
    # No começo da frase a maiúscula não diz nada: vale o que a mesma palavra é no resto ("Xbox. O Xbox confirmou").
    names = {fold(w) for w, proper, _ in words if proper}
    return content_terms(" ".join(w for w, proper, at_start in words
                                  if not proper and not (at_start and w[:1].isupper() and fold(w) in names)))


def _model_words(text: str) -> list[str]:
    """Palavras do texto com a sigla separada do número ("PS5" → "ps", "5"), para achar o modelo depois da marca."""
    out: list[str] = []
    for word in fold(text.replace("'", "").replace("’", "")).split():
        out += re.findall(r"[a-z]+|\d+", word)
    return out


def _is_model(token: str) -> bool:
    if token.isdigit():
        return not _YEAR.fullmatch(token)  # ano não é modelo ("consoles em 2013")
    return token in _MODEL_WORDS or token in _ROMAN or (len(token) == 1 and token not in "aeiouy")


def model_marks(*texts: object) -> dict[str, set[str]]:
    """Marca → modelos citados logo depois dela ("Xbox Series S" → {"xbox": {"series"}, "series": {"s"}}; "GTA V" e
    "GTA 5" dão o mesmo modelo)."""
    out: dict[str, set[str]] = {}
    for text in texts:
        if not isinstance(text, str):
            continue
        words = _model_words(text)
        for i, (head, nxt) in enumerate(zip(words, words[1:], strict=False)):
            if head.isdigit() or head in _TERM_STOP or head in _HEAD_STOP or len(head) < 2 or not _is_model(nxt):
                continue
            models = out.setdefault(head, set())
            models.add(_ROMAN.get(nxt, nxt))
            # "Series X|S", "Series X e S": a letra seguinte (com ou sem "e"/"ou" no meio) é outro modelo da mesma
            # marca. Só letra depois de letra: "Xbox One S" não vira o modelo "S" do Xbox.
            j = i + 2
            while len(nxt) == 1 and j < len(words):
                if words[j] in _MODEL_JOIN and j + 1 < len(words):
                    j += 1
                if len(words[j]) != 1 or not _is_model(words[j]):
                    break
                models.add(words[j])
                j += 1
    return out


def _hardware_brands(*texts: object) -> set[str]:
    """Marcas de aparelho citadas nos textos ("PlayStation" e "PS" contam como a mesma; "RTX" e "GTX" são
    "GeForce")."""
    out: set[str] = set()
    for text in texts:
        if isinstance(text, str):
            found = {_HARDWARE_ALIAS.get(w, w) for w in _model_words(text)} & _HARDWARE
            out |= {_HARDWARE_FAMILY.get(b, b) for b in found}
    return out


def _hardware_marks(*texts: object) -> dict[str, set[str]]:
    """`model_marks` só das marcas de aparelho, com os apelidos juntos ("PS5" e "PlayStation 5" dão {"ps": {"5"}})."""
    out: dict[str, set[str]] = {}
    for head, models in model_marks(*texts).items():
        brand = _HARDWARE_ALIAS.get(head, head)
        if brand in _HARDWARE:
            out.setdefault(brand, set()).update(models)
    return out


# Palavra que pendura um modelo de carona no fim da frase ("e até no velho Xbox One", "inclusive no PS4").
_TAG_ON = frozenset("ate inclusive incluindo tambem even including also".split())
_TAG_ON_WINDOW = 4


def _tagged_models(*texts: object) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """(modelos de carona, modelos principais) de cada marca de aparelho. De carona é o modelo que só aparece logo
    depois de "até", "inclusive", "também" ("Funciona nos Xbox Series X e Series S, e até no velho Xbox One" → o One);
    principal é o citado ao menos uma vez sem isso. Negação e comparação ("Não roda no Xbox One, só no Series X", "do
    PS4 pro PS5") não penduram nada: os dois modelos são o assunto."""
    plain: dict[str, set[str]] = {}
    tagged: dict[str, set[str]] = {}
    for text in texts:
        if not isinstance(text, str):
            continue
        words = _model_words(text)
        for i, (head, nxt) in enumerate(zip(words, words[1:], strict=False)):
            brand = _HARDWARE_ALIAS.get(head, head)
            if brand not in _HARDWARE or not _is_model(nxt):
                continue
            model = _ROMAN.get(nxt, nxt)
            on = any(w in _TAG_ON for w in words[max(0, i - _TAG_ON_WINDOW):i])
            (tagged if on else plain).setdefault(brand, set()).add(model)
    return ({b: m - plain.get(b, set()) for b, m in tagged.items() if m - plain.get(b, set())},
            {b: m for b, m in plain.items() if m})


class ScenePrompt(str):
    """O prompt de reserva da cena (a imagem de IA, em inglês) entre os `texts` de `fits_scene`. Ele descreve uma
    composição inteira: o assunto vem na frente e o cenário depois ("A sealed parcel | on a gaming desk next to the
    PC"). Para provar que a foto de banco mostra a cena só vale a cabeça (`prompt_head`): o cenário é acaso ("gaming
    desk setup" não ilustra a encomenda). O portão do tópico e a marca do aparelho leem o prompt inteiro."""

    __slots__ = ()


def prompt_head(text: str) -> str:
    """O assunto do prompt: o trecho até a primeira vírgula, ponto ou preposição de lugar."""
    return _PROMPT_TAIL.split(text, maxsplit=1)[0]


def _stem(token: str) -> str:
    return token[:-1] if len(token) > 3 and token.endswith("s") else token


_GATE_STOP = frozenset(fold(w) for w in _LEADING | _CONNECTORS | _HEAD_STOP | _TERM_STOP | {"pra", "pro"})


def _gate_tokens(text: str) -> set[str]:
    """Palavras que dizem o assunto num rótulo ou numa cena, com os apelidos de marca juntos ("PS5" e "PlayStation 5"
    dão "ps") e sem número nem algarismo romano ("GTA VI" e "GTA 6" dão "gta"), para o portão do tópico."""
    out: set[str] = set()
    for word in _model_words(text):
        word = _HARDWARE_ALIAS.get(word, word)
        word = _HARDWARE_FAMILY.get(word, word)
        if word.isdigit() or word in _ROMAN or word in _GATE_STOP or word in _WEAK_TERMS or len(word) < 2:
            continue
        out.add(_stem(word))
    return out


def fits_text(tier: str, desc: str, tags: Iterable[str] = (), topic: str = "", *texts: object,
              curated: bool = False) -> bool:
    """`fits_scene` pelos campos do item (nível, descrição, etiquetas e tópico da busca), sem precisar do `PoolItem`.
    `curated`: o item passou pela curadoria por IA; com o tópico citado na cena, não precisa da prova por palavra."""
    if tier not in KEYWORD_TIERS:
        return True
    from studio.media.stock_frame import describes_watermark

    tags = [t for t in tags if isinstance(t, str)]
    shown_text = " ".join([desc, *tags])
    if describes_watermark(shown_text) is not None:
        return False  # arte de fã ("GTA 6 Fan Cover") e prévia marcada nunca são a cena, nem no acervo já coletado
    scene = " ".join(t for t in texts if isinstance(t, str))
    topic_words = _gate_tokens(topic) if topic.strip() else set()
    # A busca foi por outro assunto: o que a foto divide com a cena é acaso ("console" de uma busca por "Xbox" numa
    # fala sobre o PC; "vídeo" de uma busca por "Rockstar" numa fala sobre vídeo curto). Basta uma palavra do tópico
    # na cena: o rótulo pode ser longo (o tema do vídeo, quando o roteiro tem poucos nomes) ou citado em parte ("o
    # farol" para "Farol da Ilha Rasa", "PS5" para "PlayStation 5", "GTA VI" para "GTA 6").
    if topic_words and not topic_words & _gate_tokens(scene):
        return False
    # Aparelho com marca: a cena cita a marca e, se a foto diz o modelo, o mesmo modelo (Xbox 360 não ilustra "Steam,
    # PlayStation e Xbox"; Xbox One não ilustra "os consoles de 2013").
    shown_brands = _hardware_brands(shown_text)
    if shown_brands - _hardware_brands(*texts):
        return False
    cited_hw = _hardware_marks(*texts)
    shown_hw = _hardware_marks(shown_text)
    carona, principal = _tagged_models(*(t for t in texts if not isinstance(t, ScenePrompt)))
    for brand, models in shown_hw.items():
        if not models & cited_hw.get(brand, set()):
            return False
        # A foto é só do modelo que a fala pendura de carona e a fala tem outro como assunto: o Xbox One branco na tela
        # enquanto a fala diz "Series X e Series S, e até no velho Xbox One".
        if principal.get(brand) and models & cited_hw.get(brand, set()) <= carona.get(brand, set()):
            return False
    # A cena cita o modelo ("Xbox Series S", "PS5") e a foto mostra um aparelho sem dizer qual: não prova que é ele
    # (os "joysticks on a video game console" eram um Series S).
    if any(cited_hw.values()) and not shown_hw and (
            shown_brands or {_stem(w) for w in _model_words(shown_text)} & {_stem(w) for w in _HARDWARE_NOUNS}):
        return False
    cited = model_marks(*texts)
    shown = model_marks(shown_text)
    for head, models in shown.items():
        if cited.get(head) and not models & cited[head]:
            return False
    # Item que a curadoria por IA conferiu (assunto, época e lugar do vídeo) e cujo tópico a cena cita: a foto da Torre
    # Eiffel ("Stunning view of the Eiffel Tower in Paris") ilustra "quando Paris marca meio-dia". A prova por palavra
    # em comum, abaixo, nunca passava com a descrição em inglês e a fala em português (QA de 26/11: o Short dos fusos
    # saiu só com cartões e IA, com Paris, Taiti e Moscou no acervo).
    if curated and topic_words:
        return True
    # O nome próprio solto da fala não prova nada quando é o que foi buscado: o banco devolve o que tem a palavra em
    # qualquer sentido ("Rockstar" é a estrela do rock, "ISO" é a sensibilidade da câmera). A prova (com o prompt de
    # reserva reduzido ao assunto, `ScenePrompt`) é uma palavra comum em comum ("o farol" na fala, "lighthouse farol"
    # na foto), outro nome próprio, que não é o buscado nem marca de aparelho ("Colosseum" e "Rome" numa busca por
    # "Coliseu"), o nome inteiro de duas ou mais palavras ("Farol da Ilha Rasa") ou a marca com o mesmo modelo dos
    # dois lados ("GTA 6").
    proof = tuple(prompt_head(t) if isinstance(t, ScenePrompt) else t for t in texts)
    shown_terms = content_terms(shown_text) - _WEAK_TERMS
    common = common_terms(*proof)
    if shown_terms & (common - _WEAK_TERMS):
        return True
    cased = [t for t in proof if isinstance(t, str) and any(ch.islower() for ch in t)]  # faixa em maiúscula: não dá
    names = {n for n in content_terms(*cased) - common - _WEAK_TERMS - _HARDWARE - set(_HARDWARE_ALIAS)
             if len(n) >= _TERM_MIN_LEN and _stem(n) not in topic_words}
    if shown_terms & names:
        return True
    shown_blob = f" {fold(shown_text)} "
    for text in proof:
        if not isinstance(text, str) or not any(ch.islower() for ch in text):
            continue
        for run, _ in _proper_runs(text):
            name = fold(run)
            if len(name.split()) >= 2 and name != fold(topic) and f" {name} " in shown_blob:
                return True
    return any(models & cited.get(head, set()) for head, models in shown.items())


CAPTURE_SHARED_MIN = 2
"""Palavras de conteúdo diferentes em comum (fora as do assunto do vídeo inteiro) para a captura entrar numa cena que
não cita o veículo dela."""
CAPTURE_NAME_MAX = 3
"""Nomes próprios no trecho para o nome do título da página dizer que o trecho é dela: com mais, é uma lista."""
_DOMAIN_SUFFIXES = frozenset("com br net org co uk io gg tv info news pt es fr de it us ca au jp me app".split())
_OUTLET_SPLIT = re.compile(r"\s+[·•|—–-]\s+")


def is_source_capture(item: PoolItem) -> bool:
    """Captura de página (a matéria, a página oficial): é a prova de UM fato de UMA fonte, não material de assunto."""
    return item.tier == "capture" or item.media == "capture"


def _host_label(url: str) -> str:
    """O nome do site no endereço ("https://www.welivesecurity.com/pt/..." → "welivesecurity")."""
    host = re.sub(r"^[a-z]+://", "", (url or "").strip().lower()).split("/", 1)[0].split(":", 1)[0]
    labels = [part for part in host.split(".") if part and part != "www"]
    while len(labels) > 1 and labels[-1] in _DOMAIN_SUFFIXES:
        labels.pop()
    return fold(labels[-1]).replace(" ", "") if labels else ""


def outlet_keys(item: PoolItem) -> set[str]:
    """Como a fala cita a fonte da captura, sem acento, caixa nem espaço: o nome do site no endereço e no crédito
    ("gamesbeat", "welivesecurity"), o veículo que abre o título da página ("Windows Central" → "windowscentral", e a
    1ª palavra longa: "rockstar"), e o nome que vem entre parênteses ("WeLiveSecurity (ESET)" → "eset"; a nota em
    minúscula, "(site oficial)", não é nome: "site oficial do fabricante" não cita a Rockstar)."""
    keys = {_host_label(item.page_url), _host_label(item.url)}
    credit = (item.credit or "").strip()
    keys.add(_host_label(credit) if "." in credit and " " not in credit else fold(credit).replace(" ", ""))
    quoted = re.findall(r"[\"“]([^\"”]+)[\"”]", item.desc or "")
    phrases = [_OUTLET_SPLIT.split(q, maxsplit=1)[0] for q in quoted]
    if not quoted and _OUTLET_SPLIT.search(item.desc or ""):
        phrases.append(_OUTLET_SPLIT.split(item.desc)[-1])
    for phrase in phrases:
        for inner in re.findall(r"\(([^)]+)\)", phrase):
            if inner.strip()[:1].isupper():
                keys.add(fold(inner).replace(" ", ""))
        bare = fold(re.sub(r"\([^)]*\)", " ", phrase))
        if bare and len(bare.split()) <= 4:
            keys.add(bare.replace(" ", ""))
            first = bare.split()[0]
            if len(first) >= 5:
                keys.add(first)
    return {k for k in keys if len(k) >= 3}


def _mentions(keys: set[str], texts: Iterable[object]) -> bool:
    """Algum texto cita uma das `keys` (palavra inteira, ou 2 a 3 palavras seguidas juntas: "Windows Central")."""
    for text in texts:
        if not isinstance(text, str):
            continue
        words = fold(text).split()
        grams = {"".join(words[i:i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1)}
        if keys & grams:
            return True
    return False


def video_terms(doc: ProjectDoc) -> frozenset[str]:
    """As palavras do assunto do vídeo inteiro (o título): toda fala do vídeo divide com toda captura ("GTA", "PC"),
    então não dizem que a captura é daquele trecho."""
    return frozenset(content_terms(doc.title))


def _names(*texts: object) -> set[str]:
    """Nomes próprios e siglas dos textos, sem acento nem caixa: "Xbox", "PlayStation", "Huntress", "ESET". Fica de fora
    a palavra que só está em maiúscula por abrir a frase ("Funciona", "Segunda") e a de faixa em caixa alta ("ATIVE A
    VERIFICAÇÃO" não tem nome nenhum; a sigla curta, de até 5 letras, conta)."""
    out: set[str] = set()
    for text in texts:
        if not isinstance(text, str):
            continue
        for match in re.finditer(r"[^\W\d_][\w'’]*", text):
            word = match.group(0).split("'")[0].split("’")[0]
            if len(word) < 3 or not word[0].isupper():
                continue
            if word.isupper() and len(word) > 5:
                continue  # caixa alta de faixa, não sigla
            before = text[:match.start()].rstrip()
            if not before or before[-1] in ".!?:…—–-\"“":
                continue  # abre a frase
            out.add(fold(word).replace(" ", ""))
    return out


def _in_outlet(term: str, keys: set[str]) -> bool:
    """A palavra é o complemento do nome do veículo ("games" em "rockstargames", "central" em "windowscentral"): não
    diz nada do assunto. A que abre o nome ("rockstar") é o próprio veículo e conta."""
    return len(term) >= 4 and any(term in key and not key.startswith(term) for key in keys)


_NOTE = re.compile(r"\((?=\s*[a-zà-ÿ])[^)]*\)")
"""Nota do coletor entre parênteses e em minúscula ("(site oficial)"): não é o assunto da página."""


class Sentence(str):
    """A frase inteira que a cena corta (`sentence_context`), junto dos textos da cena: a captura confere nela se a
    fonte é citada e se o nome próprio do trecho é item de uma lista; as palavras em comum e a foto de banco ficam só
    com os textos da cena (a frase longa daria palavra em comum a quase tudo)."""

    __slots__ = ()


def capture_fits(item: PoolItem, *texts: object, common: Iterable[str] = ()) -> bool:
    """A captura de página entra na cena só quando o trecho fala daquele fato ou daquela fonte:

    - a cena cita o veículo (`outlet_keys`: o site, o título da página, a fonte do cartão);
    - ou divide com a página pelo menos `CAPTURE_SHARED_MIN` palavras de conteúdo diferentes ("golpe" e "golpes"
      contam uma vez);
    - ou cita um nome próprio do título da página ("Xbox" na matéria do Xbox Cloud) que é o assunto do trecho, não um
      item de lista: o trecho tem no máximo `CAPTURE_NAME_MAX` nomes ("encerra as sessões do Google, Discord, Steam,
      PSN e Xbox" não é sobre o Xbox).

    Nos dois últimos, as palavras do assunto do vídeo inteiro (`common`) e as do nome do veículo não contam. A frase
    inteira do trecho (`Sentence`, de `sentence_context`) vale para a citação do veículo e para contar os nomes: a cena
    corta a frase no meio ("e Xbox. Isso derruba os" fecha a lista de contas). Captura não é papel de parede: a página da GamesBeat sobre a data do PC não ilustra "ative a verificação em
    duas etapas", e a da ESET sobre golpes não ilustra "pra quem tá no PC"."""
    keys = outlet_keys(item)
    if _mentions(keys, texts):
        return True
    context = [t for t in texts if isinstance(t, Sentence)]
    texts = tuple(t for t in texts if not isinstance(t, Sentence))
    skip = set(common) | keys
    here = content_terms(*texts)
    shared: set[str] = set()
    for word in re.findall(r"[^\W_]+", " ".join(t for t in (_NOTE.sub(" ", item.desc or ""), *item.tags,
                                                               *item.entities) if t)):
        forms = content_terms(word)
        if forms & here and not forms & skip and not any(_in_outlet(f, keys) for f in forms):
            shared.add(min(forms, key=len))
    if len(shared) >= CAPTURE_SHARED_MIN:
        return True
    names = {n for n in _names(*texts) if n not in skip and not _in_outlet(n, keys)}
    around = names | {n for n in _names(*context) if n not in skip and not _in_outlet(n, keys)}
    return bool(names & _names(item.desc, *item.entities)) and len(around) <= CAPTURE_NAME_MAX


def line_about(item: PoolItem, spoken: str, common: Iterable[str] = ()) -> bool:
    """A fala da cena (só a fala: não a faixa, o crédito do cartão nem o prompt) é sobre este item? Captura: cita a
    fonte (`outlet_keys`). Outro item: cita o assunto da busca que o achou (`topic`: "Malwarebytes", "Xbox") ou divide
    com a descrição uma palavra de conteúdo fora do assunto do vídeo inteiro (`common`: "GTA", "PC"). É o que separa a
    prova do papel de parede quando a mesma mídia volta cedo (`attach_chosen`)."""
    if not spoken.strip():
        return False
    if is_source_capture(item):
        return _mentions(outlet_keys(item), [spoken])
    topic = fold(item.topic or "").replace(" ", "")
    if topic and _mentions({topic}, [spoken]):
        return True
    mine = content_terms(_NOTE.sub(" ", item.desc or ""), *item.tags, *item.entities) - set(common)
    return bool(mine & content_terms(spoken))


_SENTENCE_END = re.compile(r"[.!?…]+[\"”')\]]*(?=\s|$)")


def sentence_context(fragments: list[str], index: int, reach: int = 3) -> Sentence:
    """A frase (ou as frases) que o trecho `fragments[index]` corta, juntando os trechos vizinhos (até `reach` de cada
    lado): a cena "e Xbox. Isso derruba os" é o fim de "Depois encerra todas as sessões abertas: Google, Discord,
    Steam, PSN e Xbox." e o começo de "Isso derruba os cookies roubados.". Vazio quando o trecho já é a frase inteira
    (ou não há vizinho)."""
    if not 0 <= index < len(fragments):
        return Sentence("")

    def ends(text: str) -> bool:
        return not text.strip() or bool(re.search(r"[.!?…][\"”')\]]*$", text.strip()))

    a = index
    while a > 0 and index - a < reach and not ends(fragments[a - 1]):
        a -= 1
    b = index
    while b < len(fragments) - 1 and b - index < reach and not ends(fragments[b]):
        b += 1
    if a == b:
        return Sentence("")
    parts = [f.strip() for f in fragments[a:b + 1]]
    start = sum(len(p) + 1 for p in parts[:index - a])
    stop = start + len(parts[index - a])
    joined = " ".join(parts)
    bounds = [0, *(m.end() for m in _SENTENCE_END.finditer(joined)), len(joined)]
    picked = [joined[x:y].strip() for x, y in zip(bounds, bounds[1:], strict=False) if y > x and x < stop and y > start]
    return Sentence(" ".join(p for p in picked if p))


def fits_scene(item: PoolItem, *texts: object, common: Iterable[str] = ()) -> bool:
    """O item do acervo pode ilustrar a cena de `texts` (a fala, a faixa, o prompt de reserva)? Material de busca por
    palavra-chave (`KEYWORD_TIERS`) só quando:

    - a cena cita pelo menos uma palavra do assunto que foi buscado (`item.topic`, com apelido de marca e sem número:
      "PS5" é "PlayStation 5", "GTA VI" é "GTA 6"): o resto é acaso de palavra;
    - não é arte de fã nem prévia com marca d'água (`stock_frame.describes_watermark`, também no acervo antigo);
    - do prompt de reserva (`ScenePrompt`) só o assunto prova, não o cenário;
    - com a geração do aparelho citada na cena, a descrição de aparelho sem modelo não serve;
    - a descrição (ou as etiquetas) divide com a cena uma palavra comum que não é genérica (`_WEAK_TERMS`), o nome
      inteiro de duas palavras ou mais ("Farol da Ilha Rasa") ou a mesma marca com o mesmo modelo ("GTA 6"): o nome
      próprio solto e a sigla da fala não provam, o banco acha o homônimo ("Rockstar in the woods" para a Rockstar
      Games, "ISO 1600" para a ISO do jogo, `common_terms`);
    - o modelo do produto da descrição não contradiz o da cena (foto de "Xbox Series S" não ilustra "Xbox One") e, com
      vários modelos da marca na fala, não é só o pendurado de carona (`_tagged_models`: o Xbox One não ilustra
      "Series X e Series S, e até no velho Xbox One"; ilustra "Não roda no Xbox One, só no Series X");
    - aparelho de marca (console, celular, placa) só com a marca citada na cena e, se a descrição diz o modelo, o
      mesmo modelo (foto de Xbox 360 não ilustra "Steam, PlayStation e Xbox").

    Captura de página (`is_source_capture`) só no trecho que fala daquele fato ou daquela fonte (`capture_fits`, com
    `common`: as palavras do assunto do vídeo inteiro, `video_terms`).

    Fora o material do usuário e o oficial (`sources.overlay_blocks`), o plano com texto ou sobreposição de outra
    pessoa por cima (post, legenda de usuário, logo de canal, câmera do streamer, slate: `sources.foreign_overlay`)
    só entra na cena que fala dele.

    Os outros níveis sempre podem: são a própria fonte ou a escolha do usuário."""
    if overlay_blocks(item, *texts):
        return False
    if is_source_capture(item):
        return capture_fits(item, *texts, common=common)
    texts = tuple(t for t in texts if not isinstance(t, Sentence))  # a frase inteira é só para a captura
    return fits_text(item.tier, item.desc, [*item.tags, *item.entities], item.topic, *texts, curated=item.curated)


def from_library(item: dict[str, Any] | PoolItem) -> bool:
    """O item é um trecho dos Meus vídeos (a biblioteca do canal), não um arquivo que o usuário pôs neste projeto."""
    sid = item.get("source_id") if isinstance(item, dict) else item.source_id
    return str(sid or "").startswith(f"{own_videos.SOURCE_PREFIX}:")


def from_store(item: PoolItem) -> bool:
    """Imagem ou trecho oficial de uma loja de jogos (`scene_media.game_items`)."""
    return item.source_id.startswith("game:")


def library_fits(item: PoolItem, *texts: object) -> bool:
    """Os textos falam deste trecho dos Meus vídeos: dividem uma palavra de conteúdo com o que o usuário escreveu nele
    (título, o que aparece, etiquetas; `pool_library.tags_of`)."""
    return bool((content_terms(*item.tags) - _WEAK_TERMS) & content_terms(*texts))


def auto_fits(item: PoolItem, *texts: object, common: Iterable[str] = ()) -> bool:
    """`fits_scene` para o que o app põe SOZINHO na cena (gancho, reserva, preenchimento). O material próprio sempre
    passa, porque o usuário o pôs no projeto; o trecho dos Meus vídeos é do canal (ou de todos os canais) e só entra
    sozinho na cena que fala dele: sem isto, o gameplay geral virava o gancho de um vídeo sobre café. O que o storyboard
    escolhe pela descrição não passa por aqui."""
    return fits_scene(item, *texts, common=common) and (not from_library(item) or library_fits(item, *texts))


def auto_pool(pool: Pool, *texts: object) -> Pool:
    """O acervo para o passo automático que escolhe pelo VÍDEO inteiro, e não pela fala da cena (o preenchimento dos
    cartões tipográficos): uma cópia sem os trechos dos Meus vídeos que não falam do projeto (`texts`: o título e o
    tema). O resto do acervo fica como está."""
    return pool.model_copy(update={"items": [i for i in pool.items if not from_library(i) or library_fits(i, *texts)]})


def _topic_for(texts: Iterable[str], topics: list[Topic], default: str) -> str:
    """O tópico que aparece no texto (tags, título); senão `default`."""
    blob = " " + " ".join(fold(t) for t in texts if t) + " "
    for topic in topics:
        key = fold(topic.label)
        if key and f" {key} " in blob:
            return topic.label
    return default


# --------------------------------------------------------------------------------------------
# Coleta
# --------------------------------------------------------------------------------------------


@dataclass
class _Ctx:
    doc: ProjectDoc
    style: StyleSpec
    project_id: str
    topics: list[Topic]
    settings: dict[str, Any]
    offline: bool
    """`VS_OFFLINE`: só o material local. Um `http`/`open_page`/`runner` injetado vale só para o coletor que o usa."""
    full: bool = False
    """Coleta completa (job `media_pool`): baixa links, corta vídeos novos, captura páginas e faz a busca web paga.
    Rápida (dentro do storyboard): só o que já está baixado e analisado, e as buscas de foto com cache."""
    previous: Pool = field(default_factory=Pool)
    http: Any = None
    open_page: Any = None
    runner: Any = None
    job_id: str | None = None
    progress: Callable[[float, str], None] = lambda f, m: None
    cancelled: Callable[[], bool] = lambda: False
    notes: list[str] = field(default_factory=list)
    unanalyzed: int = 0
    """Vídeos locais ainda não cortados em planos (coleta rápida: ficam para o "Atualizar acervo")."""
    history: tuple[list[str], set[str]] | None = None

    def marks(self) -> tuple[list[str], set[str]]:
        """`history_marks` do canal, lido uma vez por coleta (o coletor dos Meus vídeos e a nota usam o mesmo)."""
        if self.history is None:
            self.history = history_marks(self.doc)
        return self.history

    @property
    def width(self) -> int:
        return int(self.style.format.resolution.lower().split("x")[0])

    @property
    def height(self) -> int:
        return int(self.style.format.resolution.lower().split("x")[1])

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 16 / 9

    @property
    def orientation(self) -> str:
        return "portrait" if self.height > self.width else "landscape" if self.width > self.height else "square"

    @property
    def max_clip_s(self) -> float:
        return float(self.style.art.sources.official_max_clip_s)


def _data_rel(path: Path) -> str | None:
    from studio.media import clips

    return clips.rel_or_none(path)


def _image_size(path: Path) -> tuple[int, int]:
    try:
        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception:  # noqa: BLE001 - arquivo ruim: sem tamanho
        return 0, 0


def _analyze(ctx: _Ctx, path: Path, label: str) -> list[Any]:
    """Os planos do vídeo (pôster e descrição). Na coleta rápida, só a análise que já existe: vídeo novo conta em
    `ctx.unanalyzed` e fica para a coleta completa."""
    from studio.media import clips

    shots = clips.analyze(path, max_clip_s=ctx.max_clip_s, label=label, cached_only=not ctx.full,
                          cancelled=ctx.cancelled)
    if shots is None:
        ctx.unanalyzed += 1
        return []
    return shots
def clip_source_id(prefix: str, key: str, a: float, dur: float | None) -> str:
    """O `source_id` do trecho pelo conteúdo (`yt:<chave>#<início_ms>-<duração_ms>`), não pela posição no corte: um
    corte refeito (outra `clips.ANALYSIS_VERSION`, outro teto de duração) dá id novo ao trecho que mudou, e o subplano
    que citava o antigo cai no aviso de item ausente em vez de mostrar outro pedaço do vídeo em silêncio."""
    return f"{prefix}:{key}#{int(round(float(a) * 1000))}-{int(round(float(dur or 0) * 1000))}"


def _clip_items(shots: list[Any], *, tier: str, prefix: str, key: str, topic: str, url: str = "",
                credit: str = "", editorial: bool = False, license: str = "") -> list[dict[str, Any]]:
    """Um item por plano: `path` é o vídeo de origem (quando fica na pasta de dados) e o plano vai em `start_s` e
    `dur_s`; o proxy só sai no anexo, para o plano escolhido."""
    return [{"tier": tier, "media": "clip", "desc": s.desc, "path": s.src or None, "poster": s.poster, "url": url,
             "page_url": url, "start_s": s.a, "dur_s": s.dur, "w": s.width, "h": s.height, "credit": credit,
             "editorial": editorial, "license": license, "source_id": clip_source_id(prefix, key, s.a, s.dur),
             "topic": topic, "tags": [s.material] if s.material else []}
            for s in shots]


def _own_file_item(item: PoolItem, project_id: str) -> dict[str, Any] | None:
    """Item `file:` da coleta anterior que ainda vale: o arquivo continua na pasta do projeto."""
    data_dir = get_settings().data_dir
    if not item.path or not item.path.startswith(f"uploads/{project_id}/") or not (data_dir / item.path).is_file():
        return None
    return item.model_dump(exclude={"id", "score", "dhash"})


def _collect_own(ctx: _Ctx) -> list[dict[str, Any]]:
    """Mídia anexada à mão no projeto (também a de coletas anteriores, cujo arquivo continua no projeto, mesmo que o
    storyboard novo não a tenha escolhido) e arquivos largados em `uploads/<projeto>/acervo/`."""
    from studio.core.sources import prov_of_media

    out: list[dict[str, Any]] = []
    for scene in ctx.doc.ordered_scenes():
        media = scene.visual.media
        if media is None or media.pool_id or not (media.asset or media.video):
            continue  # o que veio do acervo volta pelo próprio coletor
        kind = {"clip": "clip", "capture": "capture", "meme": "meme"}.get(media.kind, "image")
        out.append({"tier": prov_of_media(media), "media": kind,
                    "desc": media.title or media.headline_for(ctx.doc.primary_language) or media.credit or "mídia do projeto",
                    "path": media.video or media.asset, "poster": media.asset if media.video else None,
                    "url": media.url, "page_url": media.page_url, "start_s": media.start_s, "dur_s": media.dur_s,
                    "rects": media.rects, "w": media.width or 0, "h": media.height or 0, "license": media.license,
                    "credit": media.credit, "editorial": media.editorial,
                    "source_id": f"file:{media.video or media.asset}", "topic": TOPIC_DOC})
    for old in ctx.previous.items:
        if old.source_id.startswith("file:"):
            kept = _own_file_item(old, ctx.project_id)
            if kept is not None:
                out.append(kept)
    folder = get_settings().uploads_dir / ctx.project_id / OWN_DIR
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            suffix = path.suffix.lower()
            rel = _data_rel(path)
            if not path.is_file() or rel is None or path.name.startswith("."):
                continue
            topic = _topic_for([path.stem], ctx.topics, TOPIC_FILES)
            if suffix in OWN_IMAGE_EXTS:
                w, h = _image_size(path)
                out.append({"tier": "own", "media": "image", "desc": path.stem.replace("_", " "), "path": rel,
                            "w": w, "h": h, "source_id": f"acervo:{path.name}", "topic": topic})
            elif suffix in OWN_VIDEO_EXTS:
                shots = _analyze(ctx, path, path.stem.replace("_", " "))
                out += _clip_items(shots, tier="own", prefix="acervo", key=path.name, topic=topic)
    return out


def _collect_kit(ctx: _Ctx) -> list[dict[str, Any]]:
    """Biblioteca do canal (thumbkit): quadros e objetos sem transparência como imagem (o recorte com alfa da thumb
    vira colagem malfeita em tela cheia); os vídeos registrados viram trechos."""
    if not ctx.doc.channel_id:
        return []
    from studio.media import thumb_assets

    try:
        kit = thumb_assets.thumbkit_dir(ctx.doc.channel_id)
    except ValueError:
        return []
    if not kit.is_dir():
        return []
    manifest = thumb_assets.load_manifest(kit, ctx.doc.channel_id)
    out: list[dict[str, Any]] = []
    for item in manifest.get("items") or []:
        if item.get("kind") not in ("frame", "object") or not item.get("file"):
            continue
        path = kit / str(item["file"])
        rel = _data_rel(path)
        if rel is None or not path.is_file():
            continue
        try:
            if thumb_assets.has_alpha(path):
                continue
        except Exception:  # noqa: BLE001 - imagem ilegível: fora
            continue
        tags = [str(t) for t in item.get("tags") or []]
        w, h = _image_size(path)
        editorial = bool(item.get("editorial"))
        out.append({"tier": "official" if editorial else "own", "media": "image",
                    "desc": " · ".join([str(item.get("id"))] + tags[:3]), "path": rel, "w": w, "h": h,
                    "credit": str(item.get("credit") or ""), "editorial": editorial, "tags": tags[:8],
                    "source_id": f"kit:{item['id']}", "topic": _topic_for([*tags, str(item["id"])], ctx.topics, TOPIC_KIT)})
    for name, raw in list((manifest.get("videos") or {}).items())[:MAX_KIT_VIDEOS]:
        if ctx.cancelled():
            break
        path = kit_video_path(kit, raw)
        if path is None:
            continue
        label = str(name).replace("_", " ")
        shots = _analyze(ctx, path, label)
        out += _clip_items(shots, tier="official", prefix="kitvideo", key=str(name), editorial=True, credit=label,
                           topic=_topic_for([label], ctx.topics, TOPIC_KIT))
    return out


def kit_video_path(kit: Path, raw: object) -> Path | None:
    path = Path(str(raw))
    if not path.is_absolute():
        path = kit / path
    return path if path.is_file() else None


def _capture_item(entry: dict[str, Any], source_id: str, topic: str) -> dict[str, Any]:
    desc = entry.get("title") or entry.get("text") or entry.get("domain") or "página"
    if entry.get("text") and entry.get("title"):
        desc = f"{entry['title'][:70]} — \"{entry['text'][:60]}\""
    return {"tier": "capture", "media": "capture", "desc": desc, "path": entry["asset"], "url": entry.get("url", ""),
            "page_url": entry.get("url", ""), "rects": entry.get("rects") or [], "w": entry.get("width", 0),
            "h": entry.get("height", 0), "credit": entry.get("domain", ""), "editorial": True,
            "source_id": source_id, "topic": topic}


def _collect_captures(ctx: _Ctx) -> list[dict[str, Any]]:
    """As provas já capturadas no projeto (limpas) e, na coleta completa com o Playwright, as fontes do roteiro.
    Offline, a captura nova só com `open_page` injetado (nunca abre o navegador de verdade)."""
    from studio.media import page_capture
    from studio.workers.visual import proofs

    out: list[dict[str, Any]] = []
    done_urls: set[str] = set()
    for data in proofs.list_captures(ctx.project_id):
        entry = proofs.clean_from_capture(data, ctx.aspect)
        if entry is None:
            continue
        done_urls.add(entry["url"])
        topic = _topic_for([entry.get("title", ""), entry.get("text", "")], ctx.topics, TOPIC_SOURCES)
        out.append(_capture_item(entry, f"cap:{data['id']}", topic))
    sources = [s for s in ctx.doc.sources if s.url.startswith(("http://", "https://")) and s.url not in done_urls]
    if not ctx.full or (ctx.open_page is None and (ctx.offline or not page_capture.browser_status()["ok"])):
        # Coleta rápida (storyboard) ou sem navegador: as fontes já capturadas numa coleta completa continuam no
        # acervo (cache em `captures/pool-*.json`); sem isto, o storyboard regravava o acervo sem nenhuma prova.
        for source in sources[:MAX_SOURCE_CAPTURES]:
            phrase = (source.title or source.note or "").strip()
            cached = proofs.cached_capture_clean(ctx.project_id, source.url, [phrase[:160]], ctx.aspect) if phrase else None
            if cached is not None:
                out.append(_capture_item(cached, f"capurl:{source.url}",
                                         _topic_for([source.title], ctx.topics, TOPIC_SOURCES)))
            elif phrase and (why := proofs.capture_rejection(ctx.project_id, source.url, [phrase[:160]], ctx.aspect)):
                ctx.notes.append(blocked_note(source.url, why))
        return out
    for source in sources[:MAX_SOURCE_CAPTURES]:
        if ctx.cancelled():
            break
        phrase = (source.title or source.note or "").strip()
        if not phrase:
            continue
        try:
            entry = proofs.capture_clean(ctx.project_id, source.url, [phrase[:160]], ctx.aspect,
                                         open_page=ctx.open_page)
        except proofs.BlockedCapture as exc:
            reason = exc.__cause__.reason if isinstance(exc.__cause__, page_capture.BlockedPage) else str(exc)
            ctx.notes.append(blocked_note(source.url, reason))
            continue
        except Exception as exc:  # noqa: BLE001 - uma página que não abre não derruba as outras
            ctx.notes.append(f"A fonte {page_capture.domain_of(source.url)} não foi capturada: {exc}")
            continue
        out.append(_capture_item(entry, f"capurl:{source.url}", _topic_for([source.title], ctx.topics, TOPIC_SOURCES)))
    return out


def blocked_note(url: str, reason: str) -> str:
    """O aviso do acervo para a fonte cuja página só mostrou o bloqueio do site (a captura foi descartada)."""
    from studio.media import page_capture

    return (f"A fonte {page_capture.domain_of(url)} ficou sem captura: {reason.rstrip('.')}. A captura foi descartada "
            "e a cena dessa fonte usa o cartão do dado com \"Fonte:\"; envie um print da matéria se quiser a página "
            "na tela.")


def pool_links(project_id: str) -> list[dict[str, str]]:
    """Os links oficiais do projeto (`settings.pool_links`)."""
    from studio.core.project import service

    try:
        raw = (service.get_project_row(project_id).get("settings") or {}).get(LINKS_KEY) or []
    except Exception:  # noqa: BLE001 - projeto fora do banco (testes de função pura)
        return []
    return [normalize_link(x) for x in raw if isinstance(x, dict) and x.get("url")][:MAX_LINKS]


def normalize_link(raw: dict[str, Any]) -> dict[str, str]:
    url = " ".join(str(raw.get("url") or "").split())[:2000]
    tier = str(raw.get("tier") or "official")
    return {"url": url, "label": " ".join(str(raw.get("label") or "").split())[:120],
            "tier": tier if tier in ("official", "own") else "official"}


def _collect_links(ctx: _Ctx) -> list[dict[str, Any]]:
    """Trechos dos links oficiais dados pelo usuário. Só a coleta completa baixa (o yt-dlp, e offline só com `runner`
    injetado); a rápida e a offline usam os que já foram baixados."""
    from studio.media import clips

    out: list[dict[str, Any]] = []
    pending = 0
    for link in pool_links(ctx.project_id):
        if ctx.cancelled():
            break
        url = link["url"]
        found = clips.cached_source(url)
        if found is None:
            if not ctx.full or (ctx.offline and ctx.runner is None):
                pending += 1
                continue
            try:
                found = clips.fetch(url, runner=ctx.runner)
            except Exception as exc:  # noqa: BLE001 - um link ruim não derruba os outros
                ctx.notes.append(f"O link {url[:80]} não baixou: {exc}")
                continue
        label = link["label"] or found.title or "vídeo oficial"
        shots = _analyze(ctx, found.path, label)
        tier = link["tier"]
        out += _clip_items(shots, tier=tier, prefix="yt", key=clips.link_key(url), url=url,
                           credit=found.uploader or link["label"] or found.title, editorial=tier == "official",
                           topic=_topic_for([label], ctx.topics, label[:80] or TOPIC_LINKS))
    if pending:
        if ctx.offline:
            ctx.notes.append(f"Modo offline: {pending} link(s) oficial(is) ainda não baixado(s) ficaram de fora.")
        else:
            ctx.notes.append(f"{pending} link(s) oficial(is) ainda não baixado(s): use \"Atualizar acervo\" para "
                             "baixar e cortar os planos.")
    return out


def _collect_free(ctx: _Ctx) -> list[dict[str, Any]]:
    """Fotos livres e vídeos do Pexels por tópico (só online, ou com `http` injetado; as buscas têm cache)."""
    if ctx.offline and ctx.http is None:
        return []
    from studio.providers import media_search

    out: list[dict[str, Any]] = []
    for topic in ctx.topics[:MAX_PHOTO_TOPICS]:
        if ctx.cancelled():
            return out
        result = media_search.search(topic.query, orientation=ctx.orientation, http=ctx.http)  # type: ignore[arg-type]
        for c in result.candidates:
            out.append({"tier": "stock" if c.source == "pexels" else "free", "media": "image", "desc": c.title,
                        "url": c.download_url, "page_url": c.page_url, "w": c.width, "h": c.height,
                        "license": c.license, "credit": c.credit, "source_id": c.id, "topic": topic.label})
    for topic in ctx.topics[:MAX_VIDEO_TOPICS]:
        if ctx.cancelled():
            return out
        for v in media_search.search_videos(topic.query, orientation=ctx.orientation, http=ctx.http,  # type: ignore[arg-type]
                                            target=max(ctx.width, ctx.height)):
            # A cena mostra no máximo `official_max_clip_s` do vídeo: o pedido do storyboard recebe essa duração.
            dur = min(v.duration, ctx.max_clip_s) if v.duration > 0 else None
            out.append({"tier": "stock", "media": "clip", "desc": v.title or topic.label, "url": v.download_url,
                        "page_url": v.page_url, "dur_s": dur, "w": v.width, "h": v.height,
                        "license": v.license, "credit": v.credit, "source_id": v.id, "topic": topic.label})
    return out


def _collect_found(ctx: _Ctx) -> list[dict[str, Any]]:
    """Arte oficial e notícias por tópico: uma chamada do Claude Code com busca web por vídeo, só na coleta completa
    (a rápida usa o resultado em cache, de até 7 dias)."""
    if ctx.offline or not ctx.topics:
        return []
    from studio.core.graph.store import ArtifactStore
    from studio.core.hashing import hash_obj
    from studio.workers.pipeline import media_find

    topics = [(t.id, t.label, t.query) for t in ctx.topics[:media_find.MAX_TOPICS]]
    store = ArtifactStore()
    key = hash_obj({"doc": ctx.project_id, "topics": topics, "v": FIND_CACHE_VERSION})
    cached = store.lookup(FIND_CACHE_KIND, key)
    if cached is None and not ctx.full:
        # A coleta rápida ainda usa a busca da versão anterior; a completa busca de novo, com as regras de agora.
        cached = store.lookup(FIND_CACHE_KIND, hash_obj({"doc": ctx.project_id, "topics": topics,
                                                          "v": FIND_CACHE_VERSION - 1}))
    if cached is not None and _fresh(cached.get("fetched_at")):
        found = cached.get("found") or {}
    elif not ctx.full or not media_find.web_available():
        return []
    else:
        result = media_find.find_for_topics(ctx.doc, topics, project_id=ctx.project_id, job_id=ctx.job_id,
                                            http=ctx.http)
        found = {tid: [f.model_dump(mode="json") for f in items] for tid, items in result.items()}
        store.save(FIND_CACHE_KIND, key, {"found": found, "fetched_at": datetime.now(UTC).isoformat(), "files": []})
    labels = {t.id: t.label for t in ctx.topics}
    out: list[dict[str, Any]] = []
    for tid, items in found.items():
        for f in items:
            out.append({"tier": "capture" if f.get("kind") == "news" else "official", "media": "image",
                        "desc": f.get("title") or f.get("why") or labels.get(tid, ""), "url": f.get("image", ""),
                        "page_url": f.get("page_url", ""), "w": f.get("width", 0), "h": f.get("height", 0),
                        "credit": f.get("outlet", ""), "editorial": True, "source_id": f"found:{f.get('image', '')}",
                        "topic": labels.get(tid, "")})
    return out


def _fresh(when: object, days: int = 7) -> bool:
    try:
        stamp = datetime.fromisoformat(str(when))
    except ValueError:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return (datetime.now(UTC) - stamp).days < days


COLLECTORS: list[tuple[str, Callable[[_Ctx], list[dict[str, Any]]]]] = [
    ("material próprio", _collect_own),
    ("meus vídeos", pool_library.collect),
    ("biblioteca do canal", _collect_kit),
    ("capturas de página", _collect_captures),
    ("links oficiais", _collect_links),
    ("fotos e vídeos livres", _collect_free),
    ("arte oficial e notícias", _collect_found),
]


# --------------------------------------------------------------------------------------------
# Nota, anti-repetição, seleção e ids
# --------------------------------------------------------------------------------------------


def is_mockup(item: dict[str, Any]) -> bool:
    """Foto ou vídeo de banco que a própria descrição (ou o endereço da página, que no Pexels traz o título original)
    diz ser de tela de chroma, tela em branco ou mockup: sai do acervo antes do pedido do storyboard. O que a
    descrição não conta, a imagem baixada conta no anexo (`refuse_empty_screen`). A mídia anexada à mão (`file:`) é
    escolha do usuário e fica."""
    if item.get("tier") not in MOCKUP_TIERS or str(item.get("source_id") or "").startswith("file:"):
        return False
    from studio.media.empty_screen import describes_empty_screen

    return describes_empty_screen(str(item.get("desc") or ""), str(item.get("page_url") or ""))


def is_slate(item: dict[str, Any]) -> bool:
    """Plano de vídeo cuja tela a visão leu como cartela legal (classificação etária, direitos): não é material de
    cena. A análise nova já tira o plano pelos pixels (`clips.trim_dead`); isto pega a análise antiga em cache."""
    if item.get("media") != "clip":
        return False
    from studio.media import clips

    return clips.slate_text(str(item.get("desc") or ""))


def is_synthetic(item: dict[str, Any] | PoolItem) -> bool:
    """Arte de fã ou gerada por IA que a própria fonte declara (`sources.looks_synthetic` na descrição e no crédito,
    nunca no endereço): não é material real e sai do acervo antes do pedido do storyboard. Material próprio e
    biblioteca do canal (`acervo:`, `kit:`, `file:`) são escolha do usuário e ficam; a captura de página (o print da
    notícia, mesmo a que fala de arte de IA) é material real e fica."""
    get = item.get if isinstance(item, dict) else (lambda key: getattr(item, key, None))
    sid = str(get("source_id") or "")
    if sid.startswith(OWN_SOURCE_PREFIXES) or get("tier") in ("own", "capture"):
        return False
    return looks_synthetic(get("desc"), get("credit"))


TITLE_CARD_DARK = 0.75
"""Fração do quadro quase preta acima da qual o quadro com texto na tela é cartela (logo, título, aviso de
classificação sobre fundo preto: o "VI" em neon que abre e fecha o trailer, o "MAY CONTAIN CONTENT..." da ESRB). Cena
de noite com placa fica abaixo (a do trailer com "NINE IN... VICE CITY": 70%)."""
EMPTY_FRAME_DARK = 0.97
"""Quadro preto (fade do trailer): nada para mostrar, com ou sem texto."""
_SCREEN_TEXT_RE = re.compile(r'texto "([^"]*)"')


def _dark_share(rel: str | None) -> float | None:
    """Fração quase preta (luma < 28) da imagem `rel` (relativa à pasta de dados, ou absoluta); None sem arquivo."""
    if not rel:
        return None
    path = Path(rel)
    if not path.is_absolute():
        path = get_settings().data_dir / rel
    try:
        stat = path.stat()
    except OSError:
        return None
    return _dark_share_cached(str(path), stat.st_mtime, stat.st_size)


@lru_cache(maxsize=512)
def _dark_share_cached(path: str, mtime: float, size: int) -> float | None:
    try:
        with Image.open(path) as im:
            small = im.convert("L").resize((160, 90), Image.Resampling.BOX)
    except (OSError, ValueError):
        return None
    hist = small.histogram()
    return sum(hist[:28]) / max(1, sum(hist))


def is_title_card(item: PoolItem) -> bool:
    """Cartela do vídeo de origem: logo, título ou aviso de classificação sobre fundo preto (texto na tela dito pela
    visão e o quadro quase todo preto, `TITLE_CARD_DARK`), ou o quadro preto do fade (`EMPTY_FRAME_DARK`). Não
    mostra o assunto: no gancho fechava o vídeo num "VI" em neon isolado (cara de logo estilizado), e o aviso da ESRB
    entrava como imagem de "deve chegar no PC". Cartela com algarismo (data, número: "COMING MAY 26 2026") é dado e
    fica; material próprio e captura também."""
    if item.media not in ("clip", "image") or item.tier in ("own", "capture"):
        return False
    match = _SCREEN_TEXT_RE.search(item.desc or "")
    text = match.group(1).strip() if match else ""
    if any(ch.isdigit() for ch in text):
        return False
    dark = _dark_share(item.poster or item.path)
    if dark is None:
        return False
    return dark >= EMPTY_FRAME_DARK or (bool(text) and dark >= TITLE_CARD_DARK)


def bank_misfit(item: dict[str, Any], ctx: _Ctx) -> str | None:
    """Por que a foto ou o vídeo de banco (`MOCKUP_TIERS`) não entra no acervo, ou None. Na coleta, antes de baixar:
    prévia de banco pago com marca d'água ou arte de fã (`stock_frame.describes_watermark`), ou proporção que pede
    laterais desfocadas no quadro do vídeo (foto quadrada ou em pé num vídeo deitado). Se tem a ver com a cena é com
    `fits_scene`, no storyboard e no anexo (onde o prompt de reserva da cena também conta). A mídia anexada à mão
    (`file:`) é escolha do usuário e fica."""
    if item.get("tier") not in MOCKUP_TIERS or str(item.get("source_id") or "").startswith("file:"):
        return None
    from studio.media import stock_frame

    why = stock_frame.describes_watermark(str(item.get("desc") or ""), str(item.get("url") or ""),
                                          str(item.get("page_url") or ""))
    if why is None:
        why = stock_frame.pillarboxed(int(item.get("w") or 0), int(item.get("h") or 0), ctx.width, ctx.height)
    return why


def base_score(item: dict[str, Any]) -> float:
    """Nível primeiro (o mais real ganha); depois arquivo já local e resolução."""
    score = TIER_SCORE.get(str(item.get("tier")), 0.0)
    if item.get("path"):
        score += 0.05
    w, h = int(item.get("w") or 0), int(item.get("h") or 0)
    if w and h:
        score += min(0.1, (w * h) / (1920 * 1080) * 0.1)
    return round(score, 4)


def _hash_local(item: dict[str, Any]) -> str:
    from studio.media import novelty

    rel = item.get("poster") or item.get("path")
    if not rel or (item.get("media") == "clip" and not item.get("poster")):
        return ""  # trecho sem pôster: o hash do quadro custaria um ffmpeg por item
    return novelty.hash_file(get_settings().data_dir / str(rel)) or ""


def history_marks(doc: ProjectDoc, window: int = NOVELTY_WINDOW) -> tuple[list[str], set[str]]:
    """(hashes de imagem, endereços e ids) do material usado nos últimos `window` vídeos do canal. Só lê o que os
    outros projetos já guardaram (impressão digital do último build e a mídia anexada); nunca calcula neles.

    Trecho de vídeo entra só pelo `source_id` do plano usado ("yt:<chave>#3"), nunca pelo endereço: o endereço é o do
    vídeo inteiro, e um plano usado não pode rebaixar os outros planos do mesmo trailer."""
    if not doc.channel_id:
        return [], set()
    from studio.core.project import service
    from studio.workers import novelty as checker

    hashes: list[str] = []
    refs: set[str] = set()
    for other in checker._history(doc.id, doc.channel_id, window):
        try:
            fp = checker.cached_fingerprint(other)
            hashes += [i["hash"] for i in (fp or {}).get("images") or [] if i.get("hash")]
            other_doc = service.get_doc(other)
            other_pool = load_pool(other)
        except Exception as exc:  # noqa: BLE001 - um projeto quebrado não derruba a coleta
            log.warning("histórico do projeto %s ilegível: %s", other, exc)
            continue
        for scene in other_doc.scenes:
            media = scene.visual.media
            if media is None:
                continue
            if media.kind != "clip":
                refs.update(r for r in (media.url, media.candidate_id) if r)
            used = other_pool.item(media.pool_id)
            if used is not None and used.source_id:
                refs.add(used.source_id)
    return hashes, refs


def apply_novelty(items: list[dict[str, Any]], hashes: list[str], refs: set[str],
                  penalty: float = NOVELTY_PENALTY) -> int:
    """Tira `penalty` da nota do item já usado nos últimos vídeos (imagem parecida pelo dHash, o mesmo `source_id` ou,
    numa imagem, o mesmo endereço do arquivo) e marca a tag "repetido". Trecho de vídeo compara só o `source_id` do
    plano e o pôster; a página de origem nunca conta (vários achados da mesma página não são o mesmo material).
    Devolve quantos itens perderam nota."""
    from studio.media import novelty

    hit = 0
    for item in items:
        keys = (item.get("source_id"),) if item.get("media") == "clip" else (item.get("url"), item.get("source_id"))
        same_ref = any(r and r in refs for r in keys)
        same_image = bool(item.get("dhash")) and any(novelty.similar(item["dhash"], h) for h in hashes)
        if same_ref or same_image:
            item["score"] = round(float(item.get("score") or 0.0) - penalty, 4)
            item["tags"] = [*(item.get("tags") or []), "repetido"]
            hit += 1
    return hit


def _id_number(pid: str | None) -> int:
    return int(pid[1:]) if pid and POOL_ID_RE.match(pid) else 0


def _scene_pool_ids(doc: ProjectDoc) -> list[str]:
    out: list[str] = []
    for scene in doc.scenes:
        if scene.visual.media is not None and scene.visual.media.pool_id:
            out.append(scene.visual.media.pool_id)
        for shot in getattr(scene, "shots", None) or []:
            if shot.pool_id:
                out.append(shot.pool_id)
            if shot.media is not None and shot.media.pool_id:
                out.append(shot.media.pool_id)
    return out


def _assign_ids(items: list[dict[str, Any]], previous: Pool, doc: ProjectDoc | None = None) -> tuple[dict[str, str], int]:
    """Ids curtos e estáveis: o mesmo `source_id` mantém o id de sempre (registro `Pool.ids`, que não encolhe), e o
    item novo ganha um número que nunca foi dado (nem a item que saiu do acervo, nem a um `pool_id` que alguma cena
    cita). Devolve o registro novo e o próximo número livre."""
    registry: dict[str, str] = dict(previous.ids)
    for old in previous.items:
        if old.source_id:
            registry.setdefault(old.source_id, old.id)
    numbers = [_id_number(p) for p in registry.values()]
    numbers += [_id_number(i.id) for i in previous.items]
    numbers += [_id_number(p) for p in _scene_pool_ids(doc)] if doc is not None else []
    top = max([previous.next_id - 1, *numbers, 0])
    given: set[str] = set()
    for item in items:  # `source_id` já sem repetição
        sid = str(item.get("source_id") or "")
        pid = registry.get(sid)
        if pid is None or pid in given or not POOL_ID_RE.match(pid):
            top += 1
            pid = f"p{top}"
            registry[sid] = pid
        given.add(pid)
        item["id"] = pid
    if len(registry) > MAX_ID_REGISTRY:  # os mais antigos que não estão no acervo saem; o número nunca volta
        current = {str(i.get("source_id") or "") for i in items}
        extra = len(registry) - MAX_ID_REGISTRY
        for sid in [s for s in registry if s not in current][:extra]:
            registry.pop(sid)
    return registry, top + 1


def _select(items: list[dict[str, Any]], topics: list[Topic]) -> list[dict[str, Any]]:
    """O corte do acervo e a ordem de exibição. O corte é pela nota, com lugar garantido para o mais real: primeiro os
    níveis `own`/`official`/`capture` (até `RESERVED_MAX`, `RESERVED_PER_TOPIC` por tópico), depois o resto até
    `MAX_ITEMS` (`MAX_PER_TOPIC` por tópico). Os Meus vídeos têm faixa própria, fora dos reservados e só com o que eles
    não ocupam (`MAX_ITEMS - RESERVED_MAX`): a biblioteca do canal, por maior que seja, não tira o lugar do material do
    projeto, do oficial nem da captura. Só então a ordem: por tópico (na ordem do roteiro, depois os grupos fixos) e,
    dentro dele, pela nota."""
    ranked = sorted(items, key=lambda i: -float(i.get("score") or 0.0))
    kept: list[dict[str, Any]] = []
    taken: set[int] = set()
    per_reserved: dict[str, int] = {}
    for n, item in enumerate(ranked):
        if len(kept) >= RESERVED_MAX:
            break
        topic = str(item.get("topic") or "")
        if (item.get("tier") in RESERVED_TIERS and not from_library(item)
                and per_reserved.get(topic, 0) < RESERVED_PER_TOPIC):
            per_reserved[topic] = per_reserved.get(topic, 0) + 1
            kept.append(item)
            taken.add(n)
    library = [n for n, item in enumerate(ranked) if from_library(item)]
    taken.update(library)  # o que passa da faixa não volta no lugar dos outros
    kept += [ranked[n] for n in library[:MAX_ITEMS - RESERVED_MAX]]
    per_topic: dict[str, int] = {}
    for n, item in enumerate(ranked):
        if len(kept) >= MAX_ITEMS:
            break
        topic = str(item.get("topic") or "")
        if n not in taken and per_topic.get(topic, 0) < MAX_PER_TOPIC:
            per_topic[topic] = per_topic.get(topic, 0) + 1
            kept.append(item)
    rank = {t.label: i for i, t in enumerate(topics)}
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:  # a ordem de chegada desempata os grupos fixos
        groups.setdefault(str(item.get("topic") or ""), [])
    for item in kept:
        groups[str(item.get("topic") or "")].append(item)
    order = list(groups)
    keys = sorted((k for k in groups if groups[k]), key=lambda k: (rank.get(k, len(rank)), k == "", order.index(k)))
    out: list[dict[str, Any]] = []
    for key in keys:
        out += sorted(groups[key], key=lambda i: -float(i.get("score") or 0.0))
    return out


def gather(doc: ProjectDoc, style: StyleSpec, *, http: Any = None, open_page: Any = None, runner: Any = None,
           job_id: str | None = None, progress: Callable[[float, str], None] | None = None,
           cancelled: Callable[[], bool] | None = None, full: bool = False) -> Pool:
    """Coleta o acervo do projeto (falha de um coletor vira aviso em `Pool.warnings`).

    `full=False` (o padrão, dentro do storyboard): rápida, só o que já está baixado e analisado, as provas já
    capturadas, as buscas de foto (com cache) e a busca web em cache; nada de yt-dlp, corte de vídeo novo, navegador
    ou chamada paga. `full=True` (job `media_pool`, botão "Atualizar acervo"): baixa, corta, captura e busca na web,
    com `progress` e `cancelled` conferido entre os coletores e entre os planos.

    Offline (`VS_OFFLINE=1`) não toca a rede, mesmo com `http` injetado: ele só vale para os coletores httpx."""
    from studio.core.project import service

    try:
        settings = dict(service.get_project_row(doc.id).get("settings") or {})
    except Exception:  # noqa: BLE001 - documento fora do banco
        settings = {}
    try:
        previous = load_pool(doc.id)
    except ValueError:
        previous = Pool()
    say = progress or (lambda f, m: None)
    stop = cancelled or (lambda: False)
    topics = topics_of(doc)
    if not get_settings().offline:
        # O banco de fotos entende inglês: "Rússia" vira "Russia" (a busca), o rótulo fica no idioma do vídeo.
        from studio.workers.pipeline import pool_curation

        topics = pool_curation.english_topics(doc, topics, job_id=job_id)
    ctx = _Ctx(doc=doc, style=style, project_id=doc.id, topics=topics, settings=settings,
               offline=get_settings().offline, full=full, previous=previous, http=http, open_page=open_page,
               runner=runner, job_id=job_id, progress=say, cancelled=stop)
    raw: list[dict[str, Any]] = []
    warnings: list[str] = []
    for i, (label, collect) in enumerate(COLLECTORS):
        if stop():
            warnings.append("Coleta do acervo cancelada.")
            break
        say(0.05 + 0.85 * i / len(COLLECTORS), f"Acervo: {label}")
        try:
            raw += collect(ctx)
        except Exception as exc:  # noqa: BLE001 - um coletor não derruba os outros
            log.warning("coletor do acervo %r falhou: %s", label, exc)
            warnings.append(f"Acervo ({label}): {exc}")
    warnings += ctx.notes
    if ctx.unanalyzed:
        warnings.append(f"{ctx.unanalyzed} vídeo(s) do acervo ainda não cortado(s) em planos: use \"Atualizar "
                        "acervo\" para incluí-los.")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    mockups = synthetic = slates = 0
    misfits: dict[str, int] = {}
    for item in raw:
        sid = str(item.get("source_id") or "")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        if is_mockup(item):
            mockups += 1
            continue
        if is_slate(item):
            slates += 1
            continue
        if is_synthetic(item):
            synthetic += 1
            continue
        misfit = bank_misfit(item, ctx)
        if misfit is not None:
            misfits[misfit] = misfits.get(misfit, 0) + 1
            continue
        item["dhash"] = _hash_local(item)
        item["score"] = base_score(item)
        items.append(item)
    if mockups:
        warnings.append(f"{mockups} item(ns) de banco com a tela de chroma ou em branco (mockup) ficaram fora do "
                        "acervo.")
    if slates:
        warnings.append(f"{slates} trecho(s) de vídeo com a cartela legal (classificação etária, direitos) ficaram "
                        "fora do acervo.")
    if synthetic:
        warnings.append(f"{synthetic} item(ns) de arte de fã ou gerada por IA ficaram fora do acervo (não são "
                        "material real).")
    if misfits:
        told = "; ".join(f"{n} por {why}" for why, n in sorted(misfits.items(), key=lambda kv: -kv[1]))
        warnings.append(f"Fotos e vídeos de banco que ficaram fora do acervo: {told}.")
    try:
        hashes, refs = ctx.marks()
        apply_novelty(items, hashes, refs)
    except Exception as exc:  # noqa: BLE001 - sem histórico, sem penalidade
        log.warning("anti-repetição do acervo falhou: %s", exc)
    items = _select(items, ctx.topics)
    registry, next_id = _assign_ids(items, previous, doc)
    pool_items: list[PoolItem] = []
    for item in items:
        try:
            pool_items.append(PoolItem.model_validate(item))
        except Exception as exc:  # noqa: BLE001 - item torto sai, o resto fica
            log.warning("item do acervo descartado (%s): %s", item.get("source_id"), exc)
    say(1.0, f"Acervo: {len(pool_items)} itens")
    return Pool(items=pool_items, gathered_at=datetime.now(UTC).isoformat(timespec="seconds"),
                warnings=list(dict.fromkeys(warnings)), ids=registry, next_id=next_id)


# --------------------------------------------------------------------------------------------
# Pedido do storyboard
# --------------------------------------------------------------------------------------------


def _line(item: PoolItem) -> str:
    desc = " ".join(item.desc.split())[:90] or "-"
    dur = f"{item.dur_s:.1f}s" if item.dur_s else "-"
    return f"{item.id} · {item.tier} · {item.media} · {desc} · {dur}"


def prompt_block(pool: Pool, max_lines: int = 120) -> str:
    """As linhas do acervo para o pedido do storyboard: `id · nível · tipo · desc · dur`, agrupadas por tópico
    (`[tópico]`). Com mais itens que linhas, cada tópico leva a sua parte (os melhores de cada um, em rodízio) e a
    última linha diz quantos ficaram de fora. Se nem todos os tópicos cabem, ficam primeiro os grupos com material
    próprio, oficial ou captura (o mais real nunca sai da lista por ser um grupo fixo do fim). Acervo vazio: ""."""
    if not pool.items or max_lines <= 0:
        return ""
    groups: dict[str, list[PoolItem]] = {}
    for item in pool.items:
        groups.setdefault(item.topic or "Outros", []).append(item)
    topics = list(groups)
    room = max_lines - 1  # a linha final de "fora da lista", se precisar
    if len(pool.items) + len(topics) <= max_lines:
        room = max_lines
    if len(topics) * 2 > room:
        keep = max(1, room // 2)
        prio = sorted(topics, key=lambda t: (0 if any(i.tier in RESERVED_TIERS for i in groups[t]) else 1,
                                             topics.index(t)))
        chosen = set(prio[:keep])
        topics = [t for t in topics if t in chosen]
    budget = max(0, room - len(topics))
    take = {t: 0 for t in topics}
    while budget > 0:
        moved = False
        for t in topics:
            if budget > 0 and take[t] < len(groups[t]):
                take[t] += 1
                budget -= 1
                moved = True
        if not moved:
            break
    lines: list[str] = []
    shown = 0
    for t in topics:
        if not take[t]:
            continue
        lines.append(f"[{t}]")
        for item in groups[t][: take[t]]:
            lines.append(_line(item))
            shown += 1
    left = len(pool.items) - shown
    if left > 0:
        lines.append(f"… mais {left} itens fora da lista")
    return "\n".join(lines[:max_lines])


# --------------------------------------------------------------------------------------------
# Anexo automático
# --------------------------------------------------------------------------------------------


def _media_kind(item: PoolItem) -> str:
    if item.media in ("clip", "capture", "meme"):
        return item.media
    if item.tier == "official":
        return "official"
    if item.tier == "capture":
        return "news" if item.source_id.startswith("found:") else "capture"
    if item.tier == "meme":
        return "meme"
    return "photo"


def _media_source(item: PoolItem) -> str:
    prefix = item.source_id.split(":", 1)[0]
    if prefix == "file":
        return {"own": "upload", "capture": "capture"}.get(item.tier, "link")
    return _PREFIX_SOURCE.get(prefix, "library" if item.tier in ("own", "official") else "link")


def pending_ref(item: PoolItem) -> MediaRef:
    """A `MediaRef` pendente que o storyboard põe na cena que escolheu o item (sem arquivo: `attach_chosen` baixa).
    É o construtor recomendado; o anexo aceita também a cena montada de outro jeito (ver `needs_attach`)."""
    return MediaRef(kind=_media_kind(item), source=_media_source(item), tier=item.tier, pool_id=item.id,  # type: ignore[arg-type]
                    page_url=item.page_url, title=item.desc[:300], credit=item.credit, editorial=item.editorial,
                    license=item.license)


def is_pending(media: MediaRef | None) -> bool:
    return media is not None and bool(media.pool_id) and not media.asset and not media.video


def needs_attach(media: MediaRef | None, project_id: str) -> bool:
    """A mídia cita um item do acervo e ainda não está pronta no projeto: sem arquivo (pendente) ou apontando para
    fora da pasta do projeto (o cache da biblioteca, o vídeo de origem inteiro, a foto crua de `acervo/`). Pronta é
    a imagem em `uploads/<projeto>/media/` e o vídeo em `uploads/<projeto>/clips/`, que é o que o anexo produz: assim
    o anexo copia, normaliza e preenche `hold`/`mute`/`tier`/`credit` qualquer que seja a forma que o storyboard deu
    à cena."""
    if media is None or not media.pool_id:
        return False
    if not media.asset and not media.video:
        return True
    root = f"uploads/{project_id}/"
    asset_ok = media.asset is None or media.asset.startswith(root + "media/")
    video_ok = media.video is None or media.video.startswith(root + "clips/")
    return not (asset_ok and video_ok)


def _store_local(rel: str, project_id: str) -> Any:
    from studio.media import real_media

    return real_media.store_image((get_settings().data_dir / rel).read_bytes(), project_id)


def _download_video(url: str, http: Any = None) -> Path:
    """Baixa o arquivo de vídeo (Pexels) uma vez para `library/clips/src/<chave>/video.mp4`, com prazo próprio (um
    MP4 de dezenas de MB não cabe nos 20 s de uma página)."""
    from studio.media import clips, safe_http

    found = clips.cached_source(url)
    if found is not None:
        return found.path
    fetched = safe_http.fetch(url, max_bytes=VIDEO_MAX_BYTES, accept="video/mp4,video/*;q=0.9,*/*;q=0.5", http=http,
                              wall_clock_s=VIDEO_WALL_CLOCK_S)
    return clips.save_source(url, fetched.content).path


def _clip_source(item: PoolItem, doc: ProjectDoc, http: Any = None) -> Path:
    """O vídeo de origem do trecho: o arquivo local do item, o vídeo do thumbkit, o link já baixado ou (Pexels) o
    download do arquivo. O anexo nunca chama o yt-dlp (isso é da coleta completa)."""
    from studio.media import clips

    data_dir = get_settings().data_dir
    if item.path and (data_dir / item.path).is_file():
        return data_dir / item.path
    if item.source_id.startswith("kitvideo:") and doc.channel_id:
        from studio.media import thumb_assets

        name = item.source_id[len("kitvideo:"):].rsplit("#", 1)[0]
        kit = thumb_assets.thumbkit_dir(doc.channel_id)
        raw = (thumb_assets.load_manifest(kit, doc.channel_id).get("videos") or {}).get(name)
        path = kit_video_path(kit, raw) if raw else None
        if path is not None:
            return path
    if from_library(item):  # o vídeo mudou de canal depois da coleta: acha pelo conteúdo
        moved = own_videos.find_by_key(own_videos.source_key(item.source_id))
        if moved is not None:
            return data_dir / moved.path
    if item.url:
        found = clips.cached_source(item.url)
        if found is not None:
            return found.path
        if item.source_id.startswith("pexels-video:"):
            return _download_video(item.url, http)
    raise FileNotFoundError(item.id)


def _needs_network(item: PoolItem) -> bool:
    """O anexo do item vai baixar alguma coisa (conta no teto de downloads do anexo)."""
    from studio.media import clips

    data_dir = get_settings().data_dir
    if item.source_id.startswith("file:") or (item.path and (data_dir / item.path).is_file()):
        return False
    if item.media == "clip":
        if item.source_id.startswith("kitvideo:") or from_library(item):
            return False
        return not (item.url and clips.cached_source(item.url) is not None)
    return True


def _materialize_file(item: PoolItem, doc: ProjectDoc) -> MediaRef:
    """Item `file:` (mídia anexada à mão): a `MediaRef` da cena que ainda a mostra, ou refeita do próprio item (o
    storyboard novo pode ter reescrito a cena dona)."""
    from studio.media import clips

    rel = item.source_id[5:]
    same = next((s.visual.media for s in doc.scenes if s.visual.media is not None
                 and (s.visual.media.asset == rel or s.visual.media.video == rel)), None)
    if same is not None:
        return same.model_copy(deep=True)
    data_dir = get_settings().data_dir
    path = item.path or rel
    if not (data_dir / path).is_file():
        raise FileNotFoundError(path)
    project_media = f"uploads/{doc.id}/media/"
    video: str | None = None
    if item.media == "clip":
        video = path
        poster = item.poster
        if not poster or not (data_dir / poster).is_file():
            poster = _data_rel(clips.make_poster(data_dir / path, 0.3, data_dir / f"{path}.jpg"))
        assert poster is not None
        asset_rel = poster
    else:
        asset_rel = path
    width, height = item.w or None, item.h or None
    if not asset_rel.startswith(project_media):
        stored = _store_local(asset_rel, doc.id)
        asset_rel, width, height = stored.rel, stored.width, stored.height
    return MediaRef(kind=_media_kind(item), source=_media_source(item), asset=asset_rel, video=video,  # type: ignore[arg-type]
                    start_s=item.start_s, dur_s=item.dur_s, hold=item.media == "clip", mute=True, rects=item.rects,
                    url=item.url, page_url=item.page_url, title=item.desc[:300], credit=item.credit,
                    license=item.license, editorial=item.editorial, width=width, height=height)


class EmptyScreenError(ValueError):
    """Item de banco cuja imagem baixada não serve de cena (tela vazia, moldura, proporção que pede laterais
    desfocadas): o anexo tenta a reserva."""


def refuse_empty_screen(item: PoolItem, media: MediaRef, frame: tuple[int, int] | None = None) -> None:
    """`EmptyScreenError` quando o item de banco (`MOCKUP_TIERS`) anexado mostra uma tela vazia (a foto, ou o pôster
    do trecho), tem moldura lisa em volta (foto de portfólio com título e assinatura, tarja de cinema) ou, com o
    quadro do vídeo `frame` (largura, altura), é foto com proporção que só entra com as laterais desfocadas (o tamanho
    que a busca não deu, o arquivo baixado dá). Só o anexo automático pergunta; o item que o usuário escolhe à mão no
    Acervo entra como está."""
    if item.tier not in MOCKUP_TIERS or item.source_id.startswith("file:") or not media.asset:
        return
    from studio.media import stock_frame
    from studio.media.empty_screen import empty_screen_file

    path = get_settings().data_dir / media.asset
    why = empty_screen_file(path) or stock_frame.framed_file(path)
    if why is None and frame is not None and not media.video:
        why = stock_frame.pillarboxed(media.width or 0, media.height or 0, *frame)
    if why is not None:
        raise EmptyScreenError(f"é foto de banco com {why}")


def _frame_of(style: StyleSpec | None) -> tuple[int, int] | None:
    """(largura, altura) do quadro do vídeo pelo estilo; None sem estilo ou com resolução torta."""
    if style is None:
        return None
    try:
        w, h = (int(x) for x in style.format.resolution.lower().split("x"))
    except ValueError:
        return None
    return (w, h) if w and h else None


def materialize(item: PoolItem, doc: ProjectDoc, style: StyleSpec | None = None, *, http: Any = None,
                base: MediaRef | None = None) -> MediaRef:
    """Baixa/copia o item para a pasta do projeto e devolve a `MediaRef` pronta, com `tier`, `pool_id`, `video`,
    `start_s`, `dur_s`, `rects`, `editorial` e `credit`. O trecho de vídeo vira um proxy mudo do plano, no tamanho e
    fps do estilo, direto em `uploads/<projeto>/clips/`. Levanta erro quando não dá (o anexo tenta a reserva)."""
    from studio.media import clips, real_media

    project_id = doc.id
    data_dir = get_settings().data_dir
    if item.source_id.startswith("file:"):
        media = _materialize_file(item, doc)
    elif item.media == "clip":
        if style is None:
            raise ValueError("sem estilo para o tamanho do trecho")
        fmt = style.format
        w, h = (int(x) for x in fmt.resolution.lower().split("x"))
        max_clip = float(style.art.sources.official_max_clip_s)
        dur = min(float(item.dur_s or max_clip), max_clip)
        src = _clip_source(item, doc, http)
        video = clips.proxy_for_project(src, float(item.start_s), dur, project_id, width=w, height=h, fps=fmt.fps,
                                        src_w=item.w, src_h=item.h, fill=from_store(item))
        poster = clips.make_poster(data_dir / video, min(dur / 2, 1.0), (data_dir / video).with_suffix(".jpg"))
        poster_rel = _data_rel(poster)
        assert poster_rel is not None
        stored = _store_local(poster_rel, project_id)
        media = MediaRef(kind="clip", source=_media_source(item), asset=stored.rel, video=video, start_s=0.0,  # type: ignore[arg-type]
                         dur_s=dur, hold=True, mute=True, width=stored.width, height=stored.height, url=item.url,
                         page_url=item.page_url, title=item.desc[:300],
                         # Dos Meus vídeos: de que vídeo e de que segundo o trecho saiu (`own_videos.source_of`).
                         candidate_id=item.source_id if from_library(item) else "")
    elif item.path:
        stored = _store_local(item.path, project_id)
        media = MediaRef(kind=_media_kind(item), source=_media_source(item), asset=stored.rel, url=item.url,  # type: ignore[arg-type]
                         page_url=item.page_url, title=item.desc[:300], width=stored.width, height=stored.height)
    else:
        prefix = item.source_id.split(":", 1)[0]
        if prefix in ("commons", "openverse", "pexels"):
            media, _ = real_media.media_from_candidate(item.source_id, project_id, kind="photo", http=http)
        else:
            if not (item.page_url or item.url):
                raise FileNotFoundError(item.id)
            kind = "news" if _media_kind(item) == "news" else "official"
            found = {"image": item.url, "page_url": item.page_url, "title": item.desc, "outlet": item.credit}
            media, _ = real_media.media_from_link(item.page_url or item.url, project_id, kind=kind,  # type: ignore[arg-type]
                                                  lang=doc.primary_language, http=http, found=found)
    update: dict[str, Any] = {"tier": item.tier, "pool_id": item.id,
                              "editorial": bool(item.editorial or media.editorial),
                              "credit": item.credit or media.credit, "license": media.license or item.license}
    if item.rects:
        update["rects"] = item.rects
    if base is not None:
        for key in ("focus", "fit"):
            if getattr(base, key) is not None:
                update[key] = getattr(base, key)
    frame = _frame_of(style)
    if frame is not None and from_store(item) and not media.video and frame[1] > frame[0] and update.get("fit") is None:
        update["fit"] = "cover"  # imagem de jogo no Short enche a tela, como o gameplay
    if (frame is not None and item.tier in MOCKUP_TIERS and not media.video and media.asset
            and update.get("fit") is None and media.fit is None):
        from studio.media import stock_frame

        width, height = media.width or 0, media.height or 0
        if stock_frame.coverable(width, height, *frame):
            # Foto deitada no Short: preenche a tela recortada em volta do assunto (o automático poria as laterais
            # desfocadas, o que denuncia o banco).
            update["fit"] = "cover"
            if update.get("focus") is None and media.focus is None:
                update["focus"] = stock_frame.subject_focus(data_dir / media.asset, width, height, *frame)
    return MediaRef.model_validate({**media.model_dump(), **update})


def fallbacks(pool: Pool, item: PoolItem, used: set[str]) -> list[PoolItem]:
    """A reserva do item, sem os já usados nem a IA: primeiro o mesmo tópico e o mesmo tipo de mídia (trecho ou
    imagem), depois o mesmo tópico com o outro tipo, depois os tópicos vizinhos (na ordem do acervo). Em cada
    faixa, a ordem de `sources.FALLBACK` a partir do nível do item, e a nota dentro do nível."""
    order = {tier: i for i, tier in enumerate(FALLBACK)}
    start = order.get(item.tier, 0)
    topics = list(dict.fromkeys(i.topic for i in pool.items))
    here = topics.index(item.topic) if item.topic in topics else 0

    def distance(topic: str) -> int:
        return abs(topics.index(topic) - here) if topic in topics else len(topics)

    others = [i for i in pool.items if i.id != item.id and i.id not in used and i.tier != "ai"]
    return sorted(others, key=lambda i: (distance(i.topic), 0 if (i.media == "clip") == (item.media == "clip") else 1,
                                         (order.get(i.tier, len(order)) - start) % len(order), -i.score))


def _label(doc: ProjectDoc, scene: Scene) -> str:
    from studio.core.project.media_edit import scene_label

    return scene_label(doc, scene.id)


def missing_real(doc: ProjectDoc, style: StyleSpec | None = None) -> list[Scene]:
    """Cenas que mostram imagem de IA sem motivo declarado (`visual.ai_reason`), sem as travadas. A cena que
    reaproveita outra herda o motivo da dona da imagem. Com a política do estilo sem `require_ai_reason`, nenhuma.
    Helper para a conferência do storyboard (o achado `faltou_real` é dela, em `storyboard_check`)."""
    if style is not None and not style.art.sources.require_ai_reason:
        return []
    out: list[Scene] = []
    for scene in doc.ordered_scenes():
        if scene.locked or prov_of_scene(scene, doc) != "ai":
            continue
        owner = doc.reuse_root(scene) if scene.visual.reuse_of else scene
        reason = (owner or scene).visual.ai_reason or scene.visual.ai_reason
        if not (reason or "").strip():
            out.append(scene)
    return out


def faltou_real_warning(doc: ProjectDoc, style: StyleSpec | None = None) -> str | None:
    """O texto para o usuário quando há cenas de IA sem motivo e material real no acervo (sem código interno)."""
    missing = missing_real(doc, style)
    if not missing:
        return None
    labels = [_label(doc, s) for s in missing]
    shown = ", ".join(labels[:8]) + ("…" if len(labels) > 8 else "")
    return (f"{len(missing)} cena(s) usam imagem de IA sem motivo e há material real no Acervo ({shown}): troque pelo "
            "real ou diga o motivo.")


def _scene_texts(doc: ProjectDoc, scene: Scene) -> tuple[str, ...]:
    """O que a cena diz (a fala que ela cobre, o prompt de reserva, a faixa e o texto na tela), para `fits_scene`."""
    from studio.core.project.ops import scene_text

    lang = doc.primary_language
    headline = scene.card.headline.get(lang, "") if scene.card is not None else ""
    # A fonte do cartão ("GamesBeat") diz de onde vem o fato da cena: a captura daquela fonte cabe nela.
    source = (scene.card.source or "") if scene.card is not None else ""
    # A frase inteira que a cena corta: "e Xbox. Isso derruba os" é o fim de uma lista de contas (`capture_fits`).
    ordered = doc.ordered_scenes()
    at = next((i for i, s in enumerate(ordered) if s.id == scene.id), -1)
    sentence = sentence_context([scene_text(doc, s) for s in ordered], at)
    return tuple(t for t in (scene_text(doc, scene), ScenePrompt(scene.visual.prompt or ""), headline,
                             scene.overlay_text.get(lang, ""), source, sentence) if t)


def _media_fits(pool: Pool, media: MediaRef | None, texts: tuple[str, ...], common: Iterable[str]) -> bool:
    """A mídia da cena vizinha (que a cena sem mídia repetiria) tem a ver com esta cena: o item do acervo dela passa
    em `fits_scene`; mídia de fora do acervo (escolhida à mão) sempre."""
    item = pool.item(media.pool_id) if media is not None and media.pool_id else None
    return item is None or fits_scene(item, *texts, common=common)


def _has_real(scene: Scene, project_id: str) -> bool:
    media = scene.visual.media
    return media is not None and bool(media.asset or media.video) and not needs_attach(media, project_id)


def _scene_list(labels: list[str]) -> str:
    """"Cena 3", "2 cenas (Cena 3, Cena 9)" (até 8 nomes)."""
    if len(labels) == 1:
        return labels[0]
    shown = ", ".join(labels[:8]) + ("…" if len(labels) > 8 else "")
    return f"{len(labels)} cenas ({shown})"


class _Spread:
    """A distribuição do material no tempo durante o anexo: onde cada cena aparece (tempo estimado pela fala, como
    na revisão do storyboard) e o que ela mostra AGORA no documento (a mídia já anexada ou a pendente). A cena que
    reaproveita a imagem de outra (`reuse_of`, o fundo do cartão) aparece junto com a dona."""

    def __init__(self, doc: ProjectDoc, style: StyleSpec) -> None:
        from studio.workers.pipeline import storyboard_check

        self.doc = doc
        self.spans: dict[str, tuple[float, float]] = {}
        t = 0.0
        for scene, _prov, seconds in storyboard_check.screen_seconds(doc, style):
            self.spans[scene.id] = (t, t + seconds)
            t += seconds
        self.total = t
        self.max_run_s = storyboard_check.same_image_seconds(style)
        self.look = LookIndex()
        """A mesma imagem noutra fonte (outro item do acervo, dentro da captura de uma página, no meio do fundo
        desfocado) conta como o mesmo material (`media.lookalike`)."""

    def around(self, scene: Scene) -> _Around:
        """O que o resto do vídeo mostra em volta de `scene` agora (uma vez por cena: o documento só muda depois)."""
        mine: list[tuple[float, float]] = []
        others: list[tuple[frozenset[str], tuple[float, float]]] = []
        if self.total <= 0:
            return _Around(mine, others, self.max_run_s, self.look)
        for other in self.doc.scenes:
            span = self.spans.get(other.id)
            if span is None or span[1] <= span[0]:
                continue
            if other.id == scene.id:
                mine.append(span)
                continue
            root = self.doc.reuse_root(other) if other.visual.media is None else other
            if root is not None and root.id == scene.id:
                mine.append(span)  # o cartão sobre a imagem desta cena mostra o que ela mostrar
            elif root is not None and needs_attach(root.visual.media, self.doc.id):
                continue  # ainda vai ser anexada (vem depois na ordem): a primeira aparição fica, a seguinte se ajusta
            elif tokens := media_tokens(self.doc.shown_media(other), self.look):
                others.append((tokens, span))
        return _Around(mine, others, self.max_run_s, self.look)


@dataclass
class _Around:
    mine: list[tuple[float, float]]
    """Onde a cena aparece: ela e as cenas que reaproveitam a imagem dela."""
    others: list[tuple[frozenset[str], tuple[float, float]]]
    """O que as outras cenas já mostram, e onde."""
    max_run_s: float
    look: LookIndex | None = None

    def item(self, item: PoolItem) -> frozenset[str]:
        return item_tokens(item, self.look)

    def media(self, media: MediaRef | None) -> frozenset[str]:
        return media_tokens(media, self.look)

    def elsewhere(self, tokens: frozenset[str]) -> bool:
        """O material `tokens` já aparece noutra cena (fora a cena e os cartões sobre a imagem dela)."""
        return any(shown & tokens for shown, _span in self.others)

    def problem(self, tokens: frozenset[str]) -> str | None:
        """Por que a cena mostrar o material `tokens` fere a distribuição (`sources.reuse_problem`); None: cabe."""
        if not tokens or not self.mine:
            return None
        spans = [span for shown, span in self.others if shown & tokens]
        return reuse_problem(spans, self.mine, max_run_s=self.max_run_s)


def _trim_card_reuse(doc: ProjectDoc, scene: Scene, spread: _Spread, tokens: frozenset[str]) -> list[Scene]:
    """Os cartões sobre a imagem da cena (`reuse_of`) que passam do teto de aparições ficam com o fundo do estilo: a
    matéria e dois cartões sobre ela separados por outra imagem eram 3 aparições da mesma captura em 30 s (QA r4 do
    prj_gq4krrs11w). Conta também as aparições do mesmo material noutras cenas; sai o cartão mais tarde primeiro.
    Devolve os cartões que mudaram."""
    around = spread.around(scene)
    others = [span for shown, span in around.others if shown & tokens]
    cards = [c for c in doc.ordered_scenes() if c.id != scene.id and c.visual.media is None and c.visual.reuse_of
             and c.kind in CARD_BACKDROP_KINDS and not c.locked and (root := doc.reuse_root(c)) is not None
             and root.id == scene.id and c.id in spread.spans]
    own = spread.spans.get(scene.id)
    if own is None or not cards:
        return []
    changed: list[Scene] = []
    while cards:
        spans = sorted([*others, own, *(spread.spans[c.id] for c in cards)])
        runs = 0
        end = -math.inf
        for a, b in spans:
            if a - end >= TOUCH_S:
                runs += 1
            end = max(end, b)
        if runs <= ITEM_MAX_USES:
            break
        last = cards.pop()
        last.visual.reuse_of = None
        last.visual.type = "none"
        changed.append(last)
    return changed


def _spread_reserve(pool: Pool, item: PoolItem, taken: set[str], around: _Around,
                    texts: tuple[str, ...], common: Iterable[str] = ()) -> list[PoolItem]:
    """A reserva do item que fere a distribuição: os da `fallbacks` que são material real (nem meme), que têm a ver
    com a cena (`fits_scene` com os `texts` dela), que cabem onde a cena está e, se o item não é oficial, que também
    não são (o teto de material oficial já foi feito no storyboard).
    O que já entrou noutra cena (neste anexo ou citado por uma cena que ainda vai ser anexada) vale se couber (a
    distribuição é que decide), depois dos inéditos: pegar o item de uma cena adiante empurra a troca para ela."""
    fits = [c for c in fallbacks(pool, item, set())
            if c.tier in REAL_TIERS and c.media != "meme" and (c.tier != "official" or item.tier == "official")
            and auto_fits(c, *texts, common=common) and around.problem(around.item(c)) is None]
    return sorted(fits, key=lambda c: c.id in taken)


def _is_page_capture(media: MediaRef) -> bool:
    """A mídia é a foto de uma página (a captura do acervo), não a imagem publicada nela."""
    return media.kind == "capture" or media.source == "capture"


def drop_blocked_captures(doc: ProjectDoc) -> list[str]:
    """Tira das cenas (em `doc`, no lugar) a captura que é a tela de bloqueio do site (verificação anti-robô, captcha,
    "Access denied", erro: `proofs.blocked_captures`, pela imagem exata ou pela fonte sem nenhuma captura boa),
    anexada antes da checagem existir. A cena de cartão fica com o fundo do estilo (o cartão mostra o dado e a
    "Fonte:"); a cena de imagem vira o cartão tipográfico da fala com a "Fonte: <veículo>" quando fala da fonte; a
    cena que reaproveitava a imagem dela fica com o fundo do estilo. A cena travada não muda. Devolve os avisos."""
    from studio.core.sources import outlet_for_url, scene_claims_source
    from studio.workers.visual import proofs

    try:
        blocked = proofs.blocked_captures(doc.id)
    except Exception:  # noqa: BLE001 - sem o cache das capturas, nada muda
        log.warning("não deu para ler o cache das capturas do projeto %s", doc.id, exc_info=True)
        return []
    if not blocked:
        return []
    dropped: dict[str, str] = {}
    reasons: dict[str, str] = {}
    for scene in doc.ordered_scenes():
        media = scene.visual.media
        if scene.locked or media is None or not _is_page_capture(media):
            continue
        hit = blocked.reason(media)
        if hit is None:
            continue
        url = hit[0]
        reasons.setdefault(url, hit[1])
        dropped[scene.id] = url
        scene.visual.media = None
        scene.visual.reuse_of = None
        scene.visual.type = "none"
        if scene.kind != "image":
            continue  # cartão: o fundo do estilo, o dado e a fonte continuam
        scene.kind = "text"
        outlet = outlet_for_url(url, doc.sources) or media.outlet or ""
        if outlet and scene_claims_source(doc, scene, outlet):
            card = scene.card or SceneCard()
            if not card.source:
                scene.card = card.model_copy(update={"source": outlet})
    for scene in doc.scenes:
        if not scene.locked and scene.visual.reuse_of in dropped:
            scene.visual.reuse_of = None
            scene.visual.type = "none"
    warnings: list[str] = []
    for url in dict.fromkeys(dropped.values()):
        labels = [_label(doc, s) for s in doc.ordered_scenes() if dropped.get(s.id) == url]
        warnings.append(f"{_scene_list(labels)}: a captura de {_site(url)} não era a matéria ({reasons[url]}); "
                        "saiu da cena, que ficou com o cartão do dado e a fonte.")
    return warnings


def _site(url: str) -> str:
    from studio.media import page_capture

    return page_capture.domain_of(url) or url


def attach_chosen(doc: ProjectDoc, pool: Pool, *, http: Any = None) -> list[str]:
    """Anexa (em `doc`, no lugar) a mídia do acervo nas cenas que citam `pool_id` e ainda não estão prontas no
    projeto (`needs_attach`). Item que não baixa cai na reserva (`fallbacks`, até `MAX_FALLBACK_TRIES`; no máximo
    `attach_download_budget` downloads por anexo). Sem reserva, a cena volta à imagem de IA quando tem prompt; sem
    prompt, repete a mídia real da cena vizinha, ou fica sem imagem (fundo do estilo).

    Distribuição (`_Spread`): o item que voltaria cedo demais, pela 3ª vez ou por tempo demais seguido na tela (o que
    se sabe antes de baixar e, depois, pelo arquivo baixado: dois itens da mesma matéria podem baixar a mesma imagem
    de capa) troca por um item real da reserva que caiba; sem nenhum, a cena de imagem fica com o escolhido, com aviso,
    e o cartão fica com o fundo do estilo (cartão tipográfico): o fundo do cartão não repete a mesma imagem. A 3ª
    aparição é trava (a cena de imagem também vira cartão tipográfico, que o `typographic.settle` ainda tenta encher),
    e a mesma imagem noutra fonte conta como o mesmo material (`media.lookalike`); só o material do usuário passa.

    Assunto: a captura de página só entra na cena que fala daquele fato ou daquela fonte (`fits_scene`, com as
    palavras do assunto do vídeo em `video_terms`). Fora dele, troca pela reserva que caiba (outro material real do
    assunto); sem nenhuma, o cartão fica com o fundo do estilo e a cena de imagem vira cartão tipográfico (`text`: a
    fala na tela sobre o fundo do estilo), nunca a IA de reserva. A cena travada e a mídia que o usuário escolheu não
    passam por aqui: contam como aparição e nunca trocam. Devolve os avisos, dizendo o que de fato aconteceu."""
    from studio.core.styles.library import get_style

    warnings: list[str] = drop_blocked_captures(doc)
    try:
        style: StyleSpec | None = get_style(doc.style_id, doc.style_overrides)
    except Exception:  # noqa: BLE001 - sem estilo: só o trecho de vídeo fica de fora
        style = None
    spread = _Spread(doc, style) if style is not None else None
    cited = {s.visual.media.pool_id for s in doc.scenes if s.visual.media is not None and s.visual.media.pool_id}
    swapped: list[str] = []
    kept: list[str] = []
    used: set[str] = set()
    downloads = 0
    budget = attach_download_budget(sum(1 for s in doc.scenes if not s.locked and needs_attach(s.visual.media, doc.id)))
    failed: list[tuple[Scene, str]] = []
    plain: list[str] = []  # cartões que ficaram com o fundo do estilo (o fundo não cabia ali)
    typographic: list[str] = []  # cenas de imagem com captura de outro assunto que viraram cartão tipográfico
    refused: dict[str, str] = {}  # item de banco recusado pela imagem (`refuse_empty_screen`) → motivo
    frame = _frame_of(style)
    common = video_terms(doc)
    for scene in doc.ordered_scenes():
        media = scene.visual.media
        if scene.locked or not needs_attach(media, doc.id):
            continue
        assert media is not None
        item = pool.item(media.pool_id)
        if item is None:
            scene.visual.media = None
            failed.append((scene, f"o item {media.pool_id} não está no acervo"))
            continue
        chosen: MediaRef | None = None
        source: PoolItem | None = None
        reason = refused.get(item.id, "não baixou")
        # A reserva de banco só quando tem a ver com a cena (a fala, o prompt, a faixa): foto aleatória não entra.
        texts = _scene_texts(doc, scene)
        card = scene.kind in CARD_BACKDROP_KINDS
        from studio.core.project.ops import scene_text

        # Assunto: a captura de outro fato (ou de outra fonte) não entra, nem como fundo do cartão. (A foto de banco o
        # storyboard já conferiu com a fala; a captura passava sempre.)
        off_topic = is_source_capture(item) and not capture_fits(item, *texts, common=common)
        # Distribuição: o que já se sabe antes de baixar (o item, o endereço) decide; o item que fere vai por último,
        # depois da reserva que cabe (no cartão, nem vai: o fundo do cartão não repete). Sem problema, a ordem de
        # sempre (o item e a reserva de download).
        around = spread.around(scene) if spread is not None else None
        pre = around.problem(around.item(item)) if around is not None else None
        # Papel de parede: a mesma mídia volta cedo demais numa cena de imagem cuja fala não é sobre ela (a captura sem
        # a fala citar a fonte; a foto ou o quadro sem a fala citar o assunto dela: `line_about`). Repetir ali é
        # fundo, não prova (QA do prj_gq4krrs11w: a matéria da Malwarebytes 4 vezes em 12 s nos passos práticos); só
        # fica na cena que fala dela. O material do usuário fica (a escolha é dele).
        own = item.tier == "own" or item.source_id.startswith(OWN_SOURCE_PREFIXES)
        # Teto de aparições (`ITEM_MAX_USES`, contando a mesma imagem noutra fonte) é trava quando o material já está
        # noutra cena: nem a fala sobre o item a fura (QA r4 do prj_gq4krrs11w: a captura do site oficial em 4 cenas
        # porque toda fala cita a Rockstar, e a arte-chave em umas 25 aparições por seis itens diferentes). A cena e
        # os cartões sobre a imagem dela, sozinhos, são a escolha do storyboard (a primeira prova fica).
        capped = (pre == "uses" and not own and around is not None and around.elsewhere(around.item(item)))
        wallpaper = (pre is not None and not off_topic and scene.kind == "image" and not own
                     and not line_about(item, scene_text(doc, scene), common))
        if pre is None and not off_topic:
            reserve = [c for c in fallbacks(pool, item, used) if auto_fits(c, *texts, common=common)]
            order = [item, *reserve[:MAX_FALLBACK_TRIES]]
        else:
            # A reserva que cabe na cena (outro material real do assunto); o item só fica quando não é de outro
            # assunto e a cena não é cartão (o fundo do cartão não repete).
            fit_reserve = (_spread_reserve(pool, item, used | cited, around, texts, common) if around is not None else
                           [c for c in fallbacks(pool, item, used) if c.tier in REAL_TIERS and c.media != "meme"
                            and (c.tier != "official" or item.tier == "official")
                            and auto_fits(c, *texts, common=common)])
            keep_item = [] if off_topic or wallpaper or card or capped else [item]
            order = [*fit_reserve[:MAX_FALLBACK_TRIES], *keep_item]
        spread_why = pre
        held: MediaRef | None = None  # o item baixado que só fere a distribuição pelo arquivo: fica sem reserva
        k = 0
        while k < len(order):
            candidate = order[k]
            k += 1
            if candidate.id in refused:
                continue  # tela vazia já vista em outra cena: nem baixa de novo
            remote = _needs_network(candidate)
            if remote and downloads >= budget:
                continue
            downloads += int(remote)
            try:
                got = materialize(candidate, doc, style, http=http, base=media)
                refuse_empty_screen(candidate, got, frame)
            except Exception as exc:  # noqa: BLE001 - tenta a reserva
                log.warning("item %s do acervo não anexou: %s", candidate.id, exc)
                if isinstance(exc, EmptyScreenError):
                    refused[candidate.id] = str(exc)
                    if candidate is item:
                        reason = str(exc)
                continue
            late = around.problem(around.media(got)) if around is not None else None
            if late is not None and candidate is item and pre is None:
                # O arquivo baixado já está noutra cena (dois itens da mesma matéria baixam a mesma capa): no lugar
                # da reserva de download, a reserva que cabe; o item só se ela não vier (no cartão, nem assim).
                assert around is not None
                late_capped = late == "uses" and not own and around.elsewhere(around.media(got))
                held, spread_why = (None if card or late_capped else got), late
                capped = capped or late_capped
                order = [*order[:k], *(c for c in _spread_reserve(pool, item, used | cited, around, texts, common)
                                       [:MAX_FALLBACK_TRIES] if c is not item)]
                continue
            if late is not None and spread_why is not None and candidate is not item:
                continue  # a reserva baixou numa imagem que também já está perto
            chosen, source = got, candidate
            break
        if chosen is None and held is not None:
            chosen, source = held, item
        if (chosen is None or source is None) and card and (off_topic or spread_why is not None):
            # Cartão: a imagem era só o fundo. Sem uma que caiba ali, o fundo do estilo (cartão tipográfico).
            scene.visual.media = None
            scene.visual.reuse_of = None
            scene.visual.type = "none"
            plain.append(_label(doc, scene))
            continue
        if (chosen is None or source is None) and (off_topic or wallpaper or capped) and scene.kind == "image":
            # Cena de imagem com a captura de outro assunto (ou a mídia de papel de parede) e sem material real do
            # assunto na reserva: vira cartão tipográfico (a fala grande sobre o fundo do estilo), nunca a IA de
            # reserva (mais tempo de IA, sem conferir o teto) nem a repetição da mídia vizinha.
            scene.visual.media = None
            scene.visual.reuse_of = None
            scene.visual.type = "none"
            scene.kind = "text"
            typographic.append(_label(doc, scene))
            continue
        if chosen is None or source is None:
            scene.visual.media = None
            if off_topic:
                why = f"a captura do acervo ({item.id}) é de outro assunto e a reserva não tem material que caiba ali"
            else:
                tail = "e a reserva também não" if reason == "não baixou" else "e a reserva não anexou"
                why = f"a mídia do acervo ({item.id}) {reason} {tail}"
            failed.append((scene, why))
            continue
        scene.visual.media = chosen
        used.add(source.id)
        if spread is not None and not own:
            plain += [_label(doc, c) for c in _trim_card_reuse(doc, scene, spread, around.media(chosen))]
        if off_topic:
            warnings.append(f"{_label(doc, scene)}: a captura {item.id} é de outro assunto; entrou {source.id} "
                            f"({source.tier}, {source.topic or 'sem tópico'}).")
        elif spread_why is not None and item.id not in refused:
            (swapped if source.id != item.id else kept).append(_label(doc, scene))
        elif source.id != item.id:
            warnings.append(f"{_label(doc, scene)}: o item {item.id} {reason}; entrou {source.id} ({source.tier}, "
                            f"{source.topic or 'sem tópico'}).")
    rule = (f"o mesmo material aparece no máximo {ITEM_MAX_USES} vezes, a {ITEM_REUSE_GAP_S:.0f} s ou mais uma da "
            "outra")
    if swapped:
        verb = "trocou" if len(swapped) == 1 else "trocaram"
        warnings.append(f"{_scene_list(swapped)} {verb} de item do acervo ({rule}).")
    if plain:
        verb = "ficou" if len(plain) == 1 else "ficaram"
        warnings.append(f"{_scene_list(plain)} {verb} com o fundo do estilo: a imagem do acervo era de outro assunto ou "
                        f"já aparecia demais ({rule}).")
    if typographic:
        verb = "virou" if len(typographic) == 1 else "viraram"
        warnings.append(f"{_scene_list(typographic)} {verb} cartão tipográfico (a fala na tela, fundo do estilo): a "
                        "captura do acervo era de outro assunto (ou a mídia voltava cedo demais numa fala que não é "
                        f"sobre ela, ou passaria de {ITEM_MAX_USES} aparições) e o acervo não tem material real que "
                        "caiba ali.")
    if kept:
        verb = "repete" if len(kept) == 1 else "repetem"
        warnings.append(f"{_scene_list(kept)} {verb} material do acervo cedo demais ({rule}) e o acervo não tem outro "
                        "item que caiba ali: troque na cena ou junte mais material.")
    ordered = doc.ordered_scenes()
    for scene, why in failed:
        label = _label(doc, scene)
        if scene.visual.prompt.strip() and scene.visual.type in ("ai_image", "ai_video"):
            warnings.append(f"{label}: {why}; a cena ficou com a imagem de IA de reserva.")
            continue
        at = next(i for i, s in enumerate(ordered) if s.id == scene.id)
        texts = _scene_texts(doc, scene)
        near = sorted((s for s in ordered if s.id != scene.id and _has_real(s, doc.id)
                       and _media_fits(pool, s.visual.media, texts, common)),
                      key=lambda s: (abs(ordered.index(s) - at), ordered.index(s) > at))
        if near:
            scene.visual.reuse_of = near[0].id
            warnings.append(f"{label}: {why}; a cena repete a mídia real da {_label(doc, near[0])}.")
        else:
            scene.visual.type = "none"
            warnings.append(f"{label}: {why}; a cena ficou sem imagem (fundo do estilo).")
    return warnings


# --------------------------------------------------------------------------------------------
# Job: coletar de novo (botão "Atualizar acervo")
# --------------------------------------------------------------------------------------------


BUSY_KINDS = ("media_pool", "storyboard", "autopilot")
"""Jobs que escrevem ou leem o acervo do projeto: com um deles ativo, a coleta não começa outra vez."""


def active_job(project_id: str) -> dict[str, Any] | None:
    """O job ativo do projeto que mexe no acervo (coleta, storyboard ou piloto automático), se houver."""
    from studio.workers.jobs import ACTIVE_STATUSES, list_jobs

    return next((j for j in list_jobs(project_id, limit=100)
                 if j["kind"] in BUSY_KINDS and j["status"] in ACTIVE_STATUSES), None)


def summary(pool: Pool) -> dict[str, Any]:
    by_tier: dict[str, int] = {}
    for item in pool.items:
        by_tier[item.tier] = by_tier.get(item.tier, 0) + 1
    return {"items": len(pool.items), "by_tier": by_tier, "gathered_at": pool.gathered_at}


@job("media_pool")
def run_media_pool(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    """Coleta completa (baixa, corta, captura e busca na web) e grava `pool.json` (mesmo vazio: a tela mostra quando
    rodou). Cancelada, não grava nada. No fim, as fontes baixadas por link passam pelo teto de espaço."""
    from studio.core.project import service
    from studio.core.project.pool import save_pool
    from studio.core.styles.library import get_style
    from studio.media import clips

    project_id = ctx.project_id
    assert project_id
    doc = service.get_doc(project_id)
    style = get_style(doc.style_id, doc.style_overrides)
    pool = gather(doc, style, job_id=ctx.job_id, progress=lambda f, m: ctx.progress(0.02 + 0.93 * f, m),
                  cancelled=ctx.cancelled, full=True)
    if ctx.cancelled():
        return {"canceled": True}
    from studio.workers.pipeline import pool_curation

    pool, curated = pool_curation.curate(doc, pool, job_id=ctx.job_id)
    if curated:
        pool = pool.model_copy(update={"warnings": [*pool.warnings, *curated]})
    save_pool(project_id, pool)
    try:
        clips.prune_sources(keep={clips.link_key(link["url"]) for link in pool_links(project_id)})
    except OSError as exc:
        log.warning("limpeza das fontes de vídeo falhou: %s", exc)
    result = summary(pool)
    if pool.warnings:
        result["warnings"] = pool.warnings
    return result
