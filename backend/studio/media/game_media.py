"""Imagens e vídeos oficiais de um jogo, da página dele nas lojas (GOG e Steam), sem chave nem conta.

De onde vem:

- GOG (`catalog.gog.com` e `api.gog.com`): as capturas no tamanho em que a editora as enviou (o endereço sem formato,
  `<hash>.jpg`; os formatos prontos encolhem, recomprimem ou recortam) e os vídeos que ele hospeda no Wistia, em MP4.
  O ano costuma ser o do lançamento original: Diablo é de 1996, mesmo à venda lá só desde 2019. É o que separa o
  Diablo de 1996 das continuações.
- Steam (`store.steampowered.com`): as capturas (até 1920x1080) e os trailers, que hoje só saem em HLS: quem baixa é o
  ffmpeg, sem o som. O ano é o da página na Steam: a versão de PC que saiu anos depois e o relançamento de um clássico
  vêm com o ano deles.

Vídeo que só existe no YouTube fica de fora: aqui não há quem o baixe.

Limites: é material de divulgação da editora, não de licença livre. Quem usa marca o item como `editorial` e credita a
editora (`Game.credit`); o dono ainda pode reivindicar direitos (Content ID), por isso o trailer entra em trechos curtos
e sem som. Só entra o que a loja publica sobre o jogo: nada de DLC, trilha, demo, artbook, passe ou pacote de coisas.

Rede: só o nome do jogo sai daqui (nada do usuário nem do projeto), com o User-Agent genérico, e todo endereço passa
pelo `safe_http`. Busca e listagem ficam guardadas por um dia (`Artifact` kind "game_media", sem arquivos), as imagens
em `library/game_media/<loja>-<id>/` e os vídeos com as outras fontes de trecho (`clips.source_dir`). Offline, vale só
o que já está guardado.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import logging
import re
import shutil
import subprocess
import time
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit

import httpx
from PIL import Image

from studio.config import get_settings
from studio.core.graph.store import ArtifactStore
from studio.core.hashing import hash_obj
from studio.core.media_title import clean_media_title
from studio.media import clips, safe_http

log = logging.getLogger(__name__)

GOG, STEAM = "gog", "steam"
MP4, HLS = "mp4", "hls"
GOG_CATALOG = "https://catalog.gog.com/v1/catalog"
GOG_PRODUCT = "https://api.gog.com/products/"
GOG_IMAGES = "https://images.gog-statics.com/"
WISTIA_MEDIA = "https://fast.wistia.net/embed/medias/"
STEAM_SEARCH = "https://store.steampowered.com/api/storesearch/"
STEAM_RESULTS = "https://store.steampowered.com/search/results/"
"""A busca do site, em JSON: põe o título igual na frente. A `storesearch` devolve só os 10 mais populares, e o jogo
antigo de nome comum (Rogue) não aparece nela."""
STEAM_DETAILS = "https://store.steampowered.com/api/appdetails"
STEAM_GAMES = "998"
"""Categoria "jogos" da busca do site: sem DLC, trilha e demo."""
STREAM_DOMAIN = "steamstatic.com"
"""O ffmpeg só abre HLS daqui (o domínio dos arquivos da Steam e os subdomínios dele)."""

CACHE_KIND = "game_media"
CACHE_VERSION = 1
CACHE_TTL = timedelta(days=1)
ERROR_TTL = timedelta(hours=1)
"""Resposta em que uma loja (ou um vídeo) falhou vale menos tempo: a próxima tenta de novo."""
NAME_MAX = 120
TITLE_MAX = 200
MAX_GAMES = 8
GOG_LIMIT = 20
STEAM_MAX_DETAILS = 6
"""Jogos da Steam consultados por busca: cada um é um pedido (a loja limita a uns 200 por 5 minutos)."""
STEAM_BUDGET_S = 40.0
MAX_WISTIA = 8
JSON_MAX_BYTES = 3_000_000
PLAYLIST_MAX_BYTES = 500_000
ACCEPT_JSON = "application/json,text/javascript;q=0.9,*/*;q=0.5"
ACCEPT_PLAYLIST = "application/vnd.apple.mpegurl,application/x-mpegurl,*/*;q=0.5"

MIN_LONG_SIDE = 600
IMAGE_WALL_S = 60.0
ACCEPT_IMAGE = "image/jpeg,image/png,image/webp;q=0.8,image/*;q=0.5"
_IMAGE_EXT = {"JPEG": ".jpg", "MPO": ".jpg", "PNG": ".png", "WEBP": ".webp"}

VIDEO_MAX_BYTES = 160_000_000
VIDEO_WALL_S = 240.0
"""Teto de relógio de um vídeo inteiro (redirecionamentos e download)."""
WISTIA_MAX_BYTES = 120_000_000
MAX_SHORT_SIDE, MAX_LONG_SIDE = 1080, 1920
HLS_MAX_S = 150
HLS_PROTOCOLS = "https,tls,tcp,crypto"
"""O que o ffmpeg pode abrir a partir da playlist: nunca `file` (uma playlist hostil leria arquivos do computador)."""
IO_TIMEOUT_US = 15_000_000
POLL_S = 0.25
ACCEPT_VIDEO = "video/mp4,video/*;q=0.9,application/octet-stream;q=0.8,*/*;q=0.5"
_VIDEO_TYPES = ("video/", "application/mp4", "application/octet-stream", "binary/octet-stream")
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

OFFLINE = "Modo offline: as lojas de jogos não podem ser consultadas agora."
OFFLINE_FILE = "Modo offline: o arquivo não pode ser baixado agora."
CANCELLED = "Download cancelado."
TOO_SLOW = "O vídeo demorou demais para baixar."
TOO_BIG = f"O vídeo passa de {VIDEO_MAX_BYTES / 1_000_000:g} MB."
NOT_IMAGE = "A loja não devolveu uma imagem que o app lê."
NOT_VIDEO = "A loja não devolveu um vídeo."
BAD_STREAM = "Endereço de vídeo não aceito: o trailer em HLS só entra direto da Steam, por https."

_ID_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")
_SLUG_RE = re.compile(r"[A-Za-z0-9_\-]{1,200}")
_GOG_IMAGE_RE = re.compile(r"/([0-9a-f]{32,64})(?:_\{formatter\})?\.(?:png|jpe?g|webp)", re.I)
_WISTIA_RE = re.compile(r"//(?:fast\.)?wistia\.(?:net|com)/(?:embed/)?(?:iframe|medias)/([a-z0-9]{6,20})", re.I)
_STEAM_LOGO_RE = re.compile(r"/apps/(\d{1,12})/")
_YEAR_RE = re.compile(r"(?<!\d)((?:19[5-9]|20[0-4])\d)(?!\d)")
_WEAK_VIDEO_RE = re.compile(r"\b(?:accolades?|live[ -]action|interview|diary|diaries|behind the scenes|making of|"
                            r"pre[ -]?(?:order|purchase))\b", re.I)
_VIDEO_FILE_RE = re.compile(r"\.(?:mp4|mov|mkv|webm|m4v|avi)$", re.I)
_GAMEPLAY_RE = re.compile(r"\bgame[ -]?play\b|\b(?:play|walk)[ -]?through\b", re.I)


class GameMediaError(RuntimeError):
    """Falha ao consultar as lojas ou baixar o material do jogo: mensagem em português."""


class GameMediaCancelled(GameMediaError):
    """O download foi cancelado no meio."""

    def __init__(self, message: str = CANCELLED) -> None:
        super().__init__(message)


@dataclass(frozen=True)
class Game:
    store: str
    """"gog" ou "steam"."""
    id: str
    title: str
    """O título da loja, limpo ("Diablo + Hellfire", "Diablo II: Resurrected")."""
    year: int | None
    """Ano que a loja diz (ou que vem no título: "DOOM (2016)"); None quando ela não diz."""
    page_url: str
    credit: str
    """A editora (ou quem fez), para a linha de crédito; "" quando a loja não diz."""
    score: float
    """Quanto o título casa com o nome e o ano pedidos, de 0 a 1 (1: mesmo título e mesmo ano)."""


@dataclass(frozen=True)
class GameImage:
    url: str
    w: int = 0
    """0: as lojas não dizem o tamanho de verdade ("1920x1080" no endereço da Steam é só o teto)."""
    h: int = 0


@dataclass(frozen=True)
class GameVideo:
    url: str
    """O MP4 direto ou a playlist (.m3u8)."""
    kind: str
    """"mp4" ou "hls"."""
    title: str
    seconds: float | None = None
    w: int = 0
    h: int = 0
    gameplay: bool = False


@dataclass
class GameMedia:
    game: Game
    images: list[GameImage]
    videos: list[GameVideo]


# --------------------------------------------------------------------------------------------
# O nome pedido e o título da loja
# --------------------------------------------------------------------------------------------

# Quanto o título casa com o nome, sem olhar o ano. De `SUBTITLE` para cima é (ou deve ser) o próprio jogo.
SAME = 1.0
"""Título igual."""
EDITION = 0.95
"""O mesmo jogo numa edição: "Grand Theft Auto V Enhanced", "Tomb Raider GOTY", "Sid Meier's Civilization VI"."""
PLUS = 0.9
"""O jogo com a expansão ou o par dele: "Diablo + Hellfire", "DOOM + DOOM II"."""
NUMBERED_SUBTITLE = 0.85
"""Nome com número e o subtítulo que faltava: "The Witcher 3" pedido, "The Witcher 3: Wild Hunt" achado."""
NO_NUMBER = 0.85
"""Só faltou o número no pedido: "Assassin's Creed Black Flag" e "Assassin's Creed IV Black Flag"."""
AFTER_COLON = 0.7
"""O nome fecha o título: "Skyrim" pedido, "The Elder Scrolls V: Skyrim" achado."""
NUMBERED_EXTRA = 0.65
"""Nome com número e mais palavras: "Persona 5" pedido, "Persona 5 Royal" achado."""
SUBTITLE = 0.6
"""Nome sem número e um subtítulo: "Sekiro: Shadows Die Twice" (o próprio) ou "Tomb Raider: Legend" (outro da série)."""
EXTRA = 0.45
"""Nome sem número e mais palavras: "God of War Ragnarök", "Rogue Legacy"."""
FRANCHISE = 0.4
"""O nome no meio de outro título da série: "Shadow of the Tomb Raider"."""
OTHER_NUMBER = 0.35
"""Outro jogo numerado da série: pedido "Diablo", achado "Diablo IV"."""
LOOSE = 0.3
"""As palavras todas, mas fora de ordem ou longe umas das outras."""
YEAR_CAP = 0.5
"""Teto da nota de quem é de outro ano (mais de 1 de diferença)."""
RIVAL_CAP = 0.45
"""Teto de quem só tem o nome no título quando a loja tem o próprio jogo, sem o ano para dizer que são o mesmo: com
"Fallout" na loja, "Fallout: New Vegas" é outro."""
OTHER_YEAR = 0.55
"""Peso do título de outro ano. Entre 0,46 e 0,5 é o mesmo título (versão de PC, remaster ou um novo com o mesmo nome);
abaixo disso, outro da série."""
UNKNOWN_YEAR = 0.85
NEXT_YEAR = 0.97
"""Um ano de diferença: lançamento na virada do ano ou em outro país."""

_REGION = re.compile(r"\s*\([^()]*\)\s*$")
_MARKS = re.compile(r"[®™©℠]|\((?:r|tm)\)", re.I)
_PAREN_YEAR = re.compile(r"[(\[][^()\[\]]*?(?<!\d)((?:19[5-9]|20[0-4])\d)(?!\d)[^()\[\]]*[)\]]")
_PARENS = re.compile(r"[(\[][^()\[\]]*[)\]]")
_QUOTES = re.compile(r"[\"“”„«»]")
_APOSTROPHES = re.compile(r"['’‘`´ʼ]")
_ACRONYM = re.compile(r"\b(?:\w\.){2,}\w?")
_THOUSANDS = re.compile(r"(?<=\d)[.,](?=\d{3}(?!\d))")
_DELIMITERS = re.compile(r"[:;|~/()\[\]{}•·‒–—―]|(?:^|\s)-+(?:\s|$)")
_WORD = re.compile(r"[^\W_]+")
_ORDINAL = re.compile(r"\d+(?:st|nd|rd|th)")
_ARTICLES = ("the", "a", "an")
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9",
          "x": "10", "xi": "11", "xii": "12", "xiii": "13", "xiv": "14", "xv": "15", "xvi": "16", "xvii": "17",
          "xviii": "18", "xix": "19", "xx": "20"}
_PARTS = frozenset({"part", "episode", "chapter", "volume", "vol", "book", "act", "season"})
_EDITION_WORDS = frozenset(
    "edition editions version remaster remastered remastering resurrected reforged redux enhanced definitive complete "
    "goty game of the year ultimate deluxe digital gold platinum premium standard special legendary anniversary "
    "celebration classic classics extended expanded director directors cut limited collector collectors original hd "
    "uhd bfg rtx pc windows steam".split())
"""Palavras que dizem a edição, não outro jogo."""
_LABEL_ENDS = frozenset({"edition", "cut", "version"})
"""A palavra antes de uma destas, num trecho à parte, é o nome da edição (": Infernal Edition", " - The Final Cut")."""
_BRANDS = frozenset({"sid meiers", "tom clancys", "marvel", "marvels", "disney", "disneys", "american mcgees",
                     "clive barkers", "star wars", "ea sports"})
"""Marca antes do nome, que quase ninguém fala: "Sid Meier's Civilization VI"."""
_NOISE = ("soundtrack", "soundtracks", "ost", "original score", "piano collections", "demo", "demos", "playtest",
          "beta", "prologue", "artbook", "artbooks", "art book", "concept art", "making of", "behind the scenes",
          "wallpaper", "wallpapers", "dlc", "season pass", "battle pass", "story pass", "fighter pass",
          "character pass", "year pass", "expansion", "expansions", "pack", "packs", "bundle", "bundles", "upgrade",
          "bonus content", "digital extras", "mod", "modkit", "redkit", "redmod", "toolkit", "creation kit", "sdk",
          "editor", "dedicated server", "benchmark")
"""Não é o jogo (DLC, trilha, demo, artbook, passe, pacote, mod, ferramenta), a não ser que o pedido diga a palavra
("Garry's Mod")."""
_MANY_GAMES = ("collection", "trilogy", "anthology", "compendium", "saga", "duology", "quadrilogy")
"""No pacote do GOG (`productType` "pack"), são vários jogos juntos: as capturas misturam todos."""
_ALIASES = {"gta": "Grand Theft Auto", "rdr": "Red Dead Redemption", "cod": "Call of Duty", "mgs": "Metal Gear Solid",
            "nfs": "Need for Speed", "tlou": "The Last of Us", "40k": "40,000"}
_ALIAS_RE = re.compile(rf"\b({'|'.join(_ALIASES)})[ -]?(\d{{1,2}}|[ivx]{{1,4}})?(?![\w])", re.I)


@dataclass(frozen=True)
class _Name:
    """Um nome ou título em palavras comparáveis."""

    words: tuple[str, ...]
    """Minúsculas, sem acento nem apóstrofo, com o numeral romano em algarismo."""
    literal: tuple[str, ...]
    """As mesmas palavras, com o numeral como foi escrito."""
    segment: tuple[int, ...]
    """O trecho de cada palavra, entre os dois-pontos, travessões e parênteses."""
    side: tuple[int, ...]
    """O lado do "+" de cada palavra ("Diablo + Hellfire")."""
    year: int | None = None
    """O ano entre parênteses ("DOOM (2016)")."""

    def take(self, indexes: Sequence[int]) -> _Name:
        return _Name(tuple(self.words[i] for i in indexes), tuple(self.literal[i] for i in indexes),
                     tuple(self.segment[i] for i in indexes), tuple(self.side[i] for i in indexes), self.year)

    def sides(self) -> list[_Name]:
        return [self.take([i for i, s in enumerate(self.side) if s == side]) for side in sorted(set(self.side))]


def clean_title(text: object) -> str:
    """O título como se lê: sem ®/™, sem código HTML e com os espaços no lugar."""
    value = _MARKS.sub("", html.unescape(str(text or "")))
    value = "".join(ch if ch.isprintable() else " " for ch in value)
    return " ".join(value.split())[:TITLE_MAX].strip()


def expand_alias(name: str) -> str:
    """A sigla que todo mundo fala por extenso, como está nas lojas ("GTA V" → "Grand Theft Auto V")."""
    return _ALIAS_RE.sub(lambda m: f"{_ALIASES[m.group(1).lower()]} {m.group(2) or ''}".strip(), name or "")


def _parse(text: str) -> _Name:
    shown = clean_title(text)
    year = _PAREN_YEAR.search(shown)
    folded = unicodedata.normalize("NFKD", _PAREN_YEAR.sub(" ", shown))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch)).casefold()
    folded = _APOSTROPHES.sub("", folded).replace("&", " and ")
    folded = _THOUSANDS.sub("", _ACRONYM.sub(lambda m: m.group(0).replace(".", ""), folded))
    literal: list[str] = []
    segment: list[int] = []
    side: list[int] = []
    count = 0
    for s, half in enumerate(folded.split("+")):
        for piece in _DELIMITERS.split(half):
            found = _WORD.findall(piece)
            literal += found
            segment += [count] * len(found)
            side += [s] * len(found)
            count += bool(found)
    if len(literal) > 1 and literal[0] in _ARTICLES:
        literal, segment, side = literal[1:], segment[1:], side[1:]
    # A primeira palavra nunca é numeral ("V Rising", "XIII", "I Am Alive").
    words = [w if i == 0 else _ROMAN.get(w, w) for i, w in enumerate(literal)]
    return _Name(tuple(words), tuple(literal), tuple(segment), tuple(side), int(year.group(1)) if year else None)


def _span(asked: Sequence[str], words: Sequence[str]) -> tuple[int, int] | None:
    """Onde o nome aparece inteiro no título, em palavras seguidas. A divisão das palavras não conta ("Half-Life" e
    "HalfLife", "Pac-Man" e "Pacman"), mas o nome começa e acaba em palavra inteira."""
    target = "".join(asked)
    for i in range(len(words)):
        built = ""
        for j in range(i, len(words)):
            built += words[j]
            if built == target:
                return i, j + 1
            if not target.startswith(built):
                break
    return None


def _extras(t: _Name, j: int) -> tuple[list[int], bool]:
    """O que o título ainda diz da palavra `j` em diante, fora o nome da edição: as palavras (índices) e se há entre
    elas um número (outro jogo da série). "Part I" e "1" não contam: são o próprio primeiro."""
    core: list[int] = []
    number = False
    for k in range(j, len(t.words)):
        word, prev = t.words[k], t.words[k - 1] if k else ""
        following = t.words[k + 1] if k + 1 < len(t.words) else ""
        if word in _EDITION_WORDS or _ORDINAL.fullmatch(word):
            continue
        if (word == "1" and (k == j or prev in _PARTS)) or (word in _PARTS and following == "1"):
            continue
        if word.isdigit() and following in ("year", "years", "anniversary"):
            continue
        if following in _LABEL_ENDS and t.segment[j - 1] != t.segment[k] == t.segment[k + 1]:
            continue
        core.append(k)
        number = number or (word.isdigit() and len(word) <= 4)
    return core, number


def _scattered(q: _Name, t: _Name) -> float:
    """As palavras do nome aparecem todas, mas não seguidas. No começo do título e na ordem, só com o número ou a
    edição no meio, é o mesmo jogo; senão, só parecido."""
    need = Counter(q.words)
    have = Counter(t.words)
    if any(have[w] < n for w, n in need.items()):
        return 0.0
    at = 0
    for k, word in enumerate(t.words):
        if word == q.words[at]:
            at += 1
            if at == len(q.words):
                core, number = _extras(t, k + 1)
                return OTHER_NUMBER if number else EXTRA if core else NO_NUMBER
        elif at == 0 or not (word.isdigit() or word in _EDITION_WORDS):
            break
    return LOOSE


def _relation(q: _Name, t: _Name, *, pack: bool = False) -> float:
    """Quanto o título casa com o nome, sem olhar o ano (0: não é o jogo nem a série dele)."""
    if not q.words or not t.words:
        return 0.0
    asked, text = f" {' '.join(q.words)} ", f" {' '.join(t.words)} "
    if any(f" {n} " in text and f" {n} " not in asked for n in (*_NOISE, *(_MANY_GAMES if pack else ()))):
        return 0.0
    sides = t.sides()
    if len(sides) > 1 and len(q.sides()) == 1:
        # "Diablo + Hellfire" é o Diablo com a expansão; "Fallout 4 + Skyrim" é um pacote de outra coisa.
        scores = [_relation(q, side) for side in sides]
        best = scores.index(max(scores))
        own = set(q.words) - _EDITION_WORDS - {"and"}
        kin = all(len(side.words) <= 2 or own & set(side.words) for i, side in enumerate(sides) if i != best)
        return min(scores[best], PLUS) if kin else 0.0
    span = _span(q.words, t.words)
    if span is None and len(q.words) > 1 and q.words[-1] == "1" and q.words[-2] not in _PARTS:
        return _relation(q.take(range(len(q.words) - 1)), t)  # "Diablo 1": a loja chama só de "Diablo"
    if span is None:
        return _scattered(q, t)
    i, j = span
    core, number = _extras(t, j)
    before = t.words[:i - 1] if i > 1 and t.words[i - 1] in _ARTICLES else t.words[:i]
    if not set(before) <= _EDITION_WORDS and " ".join(before) not in _BRANDS:
        # O nome no meio ou no fim de outro título. De uma palavra só ("Rogue" em "Streets of Rogue"), é outra coisa.
        label = j < len(t.words) and t.words[j] in _LABEL_ENDS and t.segment[j] == t.segment[j - 1]
        if t.segment[i - 1] != t.segment[i] and not core and not label:
            return AFTER_COLON
        return FRANCHISE if len(q.words) > 1 else 0.0
    if number:
        return OTHER_NUMBER
    if not core:
        return SAME if i == 0 and j == len(t.words) else EDITION
    after_colon = t.segment[core[0]] != t.segment[j - 1]
    if any(w.isdigit() for w in q.words) or (j < len(t.words) and t.words[j] == "1"):
        return NUMBERED_SUBTITLE if after_colon else NUMBERED_EXTRA
    return SUBTITLE if after_colon else EXTRA


def _score(base: float, asked: int | None, year: int | None, *, soon: bool = False) -> float:
    """A nota com o ano: o ano certo confirma o título, o que falta tira um pouco e o de outro ano fica no teto. O que
    ainda vai sair (`soon`), sem data, não é de um ano que já passou (o novo "Fable" não é o de 2004)."""
    if asked is None:
        return base
    if year is None and not (soon and asked < datetime.now(UTC).year):
        return base * UNKNOWN_YEAR
    gap = abs(asked - year) if year is not None else 2
    if gap > 1:
        return min(YEAR_CAP, base * OTHER_YEAR)
    sure = base + (1.0 - base) * 0.4 if base >= SUBTITLE else base
    return sure if gap == 0 else sure * NEXT_YEAR


def _year(value: object) -> int | None:
    """O ano da data da loja ("1996.12.31", "Feb 11, 2026", "Q4 2026"). Sem ano ("Coming soon"), None."""
    found = _YEAR_RE.findall(str(value or ""))
    return int(found[-1]) if found else None


def _credit(publishers: object, developers: object) -> str:
    """A editora; sem ela (ou quando a editora é a própria loja), quem fez o jogo."""

    def names(value: object) -> list[str]:
        items = value if isinstance(value, list) else [value]
        shown = (_REGION.sub("", clean_title(v)).strip()[:NAME_MAX] for v in items if isinstance(v, str))
        return [n for n in shown if n]

    owners = [n for n in names(publishers) if n.lower() not in ("gog", "gog.com")]
    found = owners or names(developers) or names(publishers)
    return found[0] if found else ""


# --------------------------------------------------------------------------------------------
# Rede e cache das respostas
# --------------------------------------------------------------------------------------------


@contextmanager
def _client(http: httpx.Client | None) -> Iterator[httpx.Client]:
    if http is not None:
        yield http
        return
    with safe_http.new_client() as own:
        yield own


def _address(base: str, **params: str) -> str:
    return f"{base}?{urlencode(params, quote_via=quote)}"


def _fetch(url: str, **options: Any) -> safe_http.Fetched:
    """`safe_http.fetch` em que o redirecionamento para um endereço malformado ("https://[") também é `FetchError`."""
    try:
        return safe_http.fetch(url, **options)
    except ValueError as exc:
        raise safe_http.FetchError("Não consegui abrir o link.") from exc


def _join(base: str, ref: str) -> str:
    """O endereço relativo a `base`; "" quando ele é malformado (e `check_url` recusa o vazio)."""
    try:
        return urljoin(base, ref)
    except ValueError:
        return ""


def _get_json(client: httpx.Client, url: str) -> dict[str, Any]:
    """O objeto JSON do endereço. `FetchError` em qualquer falha, inclusive resposta que não é um objeto (a Steam
    responde `null` quando passa do limite de pedidos)."""
    fetched = _fetch(url, max_bytes=JSON_MAX_BYTES, accept=ACCEPT_JSON, http=client)
    try:
        data = json.loads(fetched.content.decode("utf-8-sig", errors="replace"))
    except ValueError as exc:
        raise safe_http.FetchError("A loja respondeu algo que não entendi.") from exc
    if not isinstance(data, dict):
        raise safe_http.FetchError("A loja não respondeu.")
    return data


def _items(value: object) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _fresh(cached: dict[str, Any]) -> bool:
    try:
        when = datetime.fromisoformat(str(cached.get("fetched_at")))
    except ValueError:
        return False
    age = datetime.now(UTC) - (when if when.tzinfo else when.replace(tzinfo=UTC))
    return age < (ERROR_TTL if "erro" in (cached.get("sources") or {}).values() else CACHE_TTL)


def _remembered(what: dict[str, str], load: Callable[[dict[str, Any]], dict[str, Any]], *,
                online: bool) -> dict[str, Any]:
    """A resposta guardada (vale `CACHE_TTL`) ou a nova, de `load(guardada ou vazia)`. Sem rede, ou com a loja fora do
    ar, vale a guardada mesmo vencida."""
    store = ArtifactStore()
    key = hash_obj({**what, "v": CACHE_VERSION})
    cached = store.lookup(CACHE_KIND, key)
    if cached and (not online or _fresh(cached)):
        return cached
    if not online:
        raise GameMediaError(OFFLINE)
    try:
        output = load(cached or {})
    except (GameMediaError, safe_http.FetchError) as exc:
        if cached:
            log.warning("loja fora do ar, vale a resposta guardada: %s", exc)
            return cached
        raise
    output = {**output, "fetched_at": datetime.now(UTC).isoformat(), "files": []}
    store.save(CACHE_KIND, key, output, CACHE_KIND)
    return output


def _online(http: httpx.Client | None) -> bool:
    return http is not None or not get_settings().offline


# --------------------------------------------------------------------------------------------
# Busca
# --------------------------------------------------------------------------------------------


def _search_gog(client: httpx.Client, text: str, asked: _Name) -> tuple[list[dict[str, Any]], str]:
    # Pacote também: no GOG o próprio jogo é um "pack" quando vem com extras (Fallout, Quake, Cyberpunk 2077). A vírgula
    # sai do nome porque lá ela separa duas buscas ("Warhammer 40,000").
    query = " ".join(_THOUSANDS.sub("", text).replace(",", " ").split())
    data = _get_json(client, _address(GOG_CATALOG, limit=str(GOG_LIMIT), query=f"like:{query}", order="desc:score",
                                      productType="in:game,pack", countryCode="US", locale="en-US",
                                      currencyCode="USD"))
    out: list[dict[str, Any]] = []
    for product in _items(data.get("products")):
        ident, slug = str(product.get("id") or ""), str(product.get("slug") or "")
        kind, title = str(product.get("productType") or "game").lower(), clean_title(product.get("title"))
        if kind not in ("game", "pack") or not _ID_RE.fullmatch(ident) or not _SLUG_RE.fullmatch(slug):
            continue
        name, pack = _parse(title), kind == "pack"
        if _relation(asked, name, pack=pack) <= 0:
            continue
        out.append({"store": GOG, "id": ident, "title": title, "year": name.year or _year(product.get("releaseDate")),
                    "page_url": f"https://www.gog.com/game/{slug}", "pack": pack,
                    "soon": product.get("productState") == "coming-soon",
                    "credit": _credit(product.get("publishers"), product.get("developers"))})
    return out, "ok" if out else "vazio"


def _steam_app(client: httpx.Client, ident: str) -> dict[str, Any]:
    """A página do jogo na Steam, só o que interessa (guardada um dia: a busca e a listagem usam a mesma)."""

    def load(_old: dict[str, Any]) -> dict[str, Any]:
        entry = _get_json(client, _address(STEAM_DETAILS, appids=ident, cc="us", l="english")).get(ident)
        data = entry.get("data") if isinstance(entry, dict) and entry.get("success") else None
        data = data if isinstance(data, dict) else {}
        release = data.get("release_date")
        return {
            "type": str(data.get("type") or ""), "title": clean_title(data.get("name")),
            "date": str(release.get("date") or "") if isinstance(release, dict) else "",
            "soon": bool(release.get("coming_soon")) if isinstance(release, dict) else False,
            "credit": _credit(data.get("publishers"), data.get("developers")),
            "screenshots": [str(s.get("path_full") or "") for s in _items(data.get("screenshots"))],
            "movies": [{"name": clean_title(m.get("name")), "hls": str(m.get("hls_h264") or "")}
                       for m in _items(data.get("movies"))],
        }  # fmt: skip

    return _remembered({"op": "app", "store": STEAM, "id": ident}, load, online=True)


def _steam_titles(client: httpx.Client, text: str, asked: _Name) -> list[tuple[float, str]]:
    """(nota, id) dos títulos que a busca da Steam devolve, do melhor ao pior. Sem nenhum título igual entre os mais
    populares, pergunta também à busca do site e traz só os iguais."""
    data = _get_json(client, _address(STEAM_SEARCH, term=text, cc="us", l="english"))
    found: dict[str, float] = {}
    for item in _items(data.get("items")):
        ident = str(item.get("id") or "")
        base = _relation(asked, _parse(clean_title(item.get("name"))))
        if str(item.get("type") or "app") == "app" and ident.isdigit() and base > 0:
            found.setdefault(ident, base)
    if not any(base >= EDITION for base in found.values()):
        try:
            data = _get_json(client, _address(STEAM_RESULTS, term=text, category1=STEAM_GAMES, json="1", start="0",
                                              count="50", cc="us", l="english"))
        except safe_http.FetchError as exc:
            log.info("a busca do site da Steam não respondeu: %s", exc)
            data = {}
        for item in _items(data.get("items")):
            logo = _STEAM_LOGO_RE.search(str(item.get("logo") or ""))
            base = _relation(asked, _parse(clean_title(item.get("name"))))
            if logo and base >= EDITION:
                found.setdefault(logo.group(1), base)
    return sorted(((base, ident) for ident, base in found.items()), key=lambda pair: -pair[0])


def _search_steam(client: httpx.Client, text: str, asked: _Name) -> tuple[list[dict[str, Any]], str]:
    deadline = time.monotonic() + STEAM_BUDGET_S
    out: list[dict[str, Any]] = []
    failed = False
    for _base, ident in _steam_titles(client, text, asked)[:STEAM_MAX_DETAILS]:
        if time.monotonic() > deadline:
            failed = True
            break
        try:
            app = _steam_app(client, ident)
        except safe_http.FetchError as exc:
            log.warning("a Steam não respondeu sobre o jogo %s: %s", ident, exc)
            failed = True
            continue
        name = _parse(app["title"])
        if app["type"] != "game" or _relation(asked, name) <= 0:
            continue  # DLC, trilha, demo, vídeo, ferramenta
        out.append({"store": STEAM, "id": ident, "title": app["title"], "year": name.year or _year(app["date"]),
                    "page_url": f"https://store.steampowered.com/app/{ident}", "pack": False, "soon": app["soon"],
                    "credit": app["credit"]})
    return out, "erro" if failed else "ok" if out else "vazio"


def _ask_stores(text: str, asked: _Name, http: httpx.Client | None, old: dict[str, Any]) -> dict[str, Any]:
    """Os jogos achados nas duas lojas. A que falhar não derruba a outra (e vale o que ela tinha respondido antes)."""
    games: list[dict[str, Any]] = []
    sources: dict[str, str] = {}
    answered = False
    with _client(http) as client:
        for store, ask in ((STEAM, _search_steam), (GOG, _search_gog)):
            try:
                found, sources[store] = ask(client, text, asked)
            except safe_http.FetchError as exc:
                log.warning("a busca de jogos no %s falhou: %s", store, exc)
                found, sources[store] = [], "erro"
            answered = answered or bool(found) or sources[store] != "erro"
            if sources[store] == "erro":
                known = {g["id"] for g in found}
                found += [g for g in _items(old.get("games")) if g.get("store") == store and g.get("id") not in known]
            games += found
    if not answered:
        raise GameMediaError("O GOG e a Steam não responderam agora.")
    return {"query": text, "games": games, "sources": sources}


def search(name: str, *, year: int | None = None, http: httpx.Client | None = None) -> list[Game]:
    """O jogo nas duas lojas, do que mais casa com o nome (e o ano, quando vem) ao que menos casa.

    Só entra título que é o jogo ou da série dele: todas as palavras do nome, inteiras, com numeral romano igual ao
    algarismo e sem contar ®, ™ e acento. DLC, trilha, demo, artbook, passe e pacote ficam de fora. Outro jogo numerado
    da série fica bem abaixo do certo (`OTHER_NUMBER`), e com o ano pedido quem é de outro ano não passa de `YEAR_CAP`.

    Uma loja fora do ar não perde o resultado da outra; as duas fora (sem nada guardado) é `GameMediaError`."""
    shown = expand_alias(_QUOTES.sub(" ", clean_title(name)))
    # O que vem entre parênteses no pedido explica, não faz parte do título: "Diablo (1996)", "Doom (PC)".
    text = (" ".join(_PARENS.sub(" ", shown).split()) or shown)[:NAME_MAX]
    asked = _parse(text)
    if not asked.words:
        return []
    when = year if isinstance(year, int) and 1950 <= year < 2050 else _parse(shown).year
    data = _remembered({"op": "search", "q": " ".join(asked.words)}, lambda old: _ask_stores(text, asked, http, old),
                       online=_online(http))
    found: list[tuple[dict[str, Any], float, float, bool]] = []
    for item in _items(data.get("games")):
        title = _parse(item["title"])
        base = _relation(asked, title, pack=bool(item.get("pack")))
        if base > 0:
            score = _score(base, when, item["year"], soon=bool(item.get("soon")))
            found.append((item, base, score, _span(asked.literal, title.literal) is not None))
    itself = any(base >= PLUS and score > YEAR_CAP for _item, base, score, _literal in found)
    ranked: list[tuple[Game, bool]] = []
    for item, base, score, literal in found:
        if itself and base < PLUS and (when is None or item["year"] is None):
            score = min(score, RIVAL_CAP)
        ranked.append((Game(item["store"], item["id"], item["title"], item["year"], item["page_url"], item["credit"],
                            round(score, 3)), literal))
    # Empate: o título escrito igual ao pedido ("Mega Man X" antes de "Mega Man 10"); depois, a ordem das lojas.
    ranked.sort(key=lambda pair: (-pair[0].score, not pair[1]))
    return [game for game, _literal in ranked[:MAX_GAMES]]


# --------------------------------------------------------------------------------------------
# Material do jogo
# --------------------------------------------------------------------------------------------


def _https(url: str) -> str:
    """O endereço https sem o que muda a cada edição da página (o `?t=` da Steam): o mesmo arquivo, a mesma chave."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return ""
    return parts._replace(query="", fragment="").geturl() if parts.scheme == "https" and parts.hostname else ""


def video_title(name: str) -> str:
    """O nome do vídeo como se lê ("diablo_intro.mp4" → "diablo intro"). Nunca vazio."""
    title = clean_title(name)
    if _VIDEO_FILE_RE.search(title):
        title = clean_media_title(title, from_filename=True)
    return " ".join(title.replace("_", " ").split()) or "trailer"


def _best_first(videos: list[GameVideo]) -> list[GameVideo]:
    """Sem repetir, com o gameplay na frente e, no fim, o que mostra pouco do jogo (notas da imprensa, entrevista, ator
    de carne e osso). Fora isso, a ordem da loja."""
    unique: dict[str, GameVideo] = {}
    for video in videos:
        unique.setdefault(video.url, video)
    return sorted(unique.values(), key=lambda v: (not v.gameplay, bool(_WEAK_VIDEO_RE.search(v.title))))


def _number(value: object) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _wistia_asset(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    """O melhor MP4 até 1080p e até `WISTIA_MAX_BYTES` (o "original" é enorme e fica de fora)."""

    def fits(a: dict[str, Any]) -> bool:
        w, h = _number(a.get("width")), _number(a.get("height"))
        return (str(a.get("type") or "").endswith("video") and a.get("ext") == "mp4"
                and str(a.get("codec") or "h264") == "h264" and a.get("status", 2) == 2
                and 0 < min(w, h) <= MAX_SHORT_SIDE and max(w, h) <= MAX_LONG_SIDE
                and 0 < _number(a.get("size")) <= WISTIA_MAX_BYTES and bool(_https(str(a.get("url") or ""))))

    return max((a for a in assets if fits(a)), default=None,
               key=lambda a: (_number(a.get("width")) * _number(a.get("height")), _number(a.get("bitrate"))))


def _wistia_video(client: httpx.Client, ident: str) -> GameVideo | None:
    media = _get_json(client, f"{WISTIA_MEDIA}{ident}.json").get("media")
    if not isinstance(media, dict) or str(media.get("type") or "Video") != "Video":
        return None
    asset = _wistia_asset(_items(media.get("assets")))
    if asset is None:
        return None
    url = _https(str(asset["url"]))
    title = video_title(str(media.get("name") or ""))
    return GameVideo(url=f"{url[:-4]}.mp4" if url.endswith(".bin") else url, kind=MP4, title=title,
                     seconds=_number(media.get("duration")) or None, w=int(_number(asset.get("width"))),
                     h=int(_number(asset.get("height"))), gameplay=bool(_GAMEPLAY_RE.search(title)))


def _list_gog(client: httpx.Client, ident: str) -> tuple[list[GameImage], list[GameVideo], dict[str, str]]:
    data = _get_json(client, _address(f"{GOG_PRODUCT}{ident}", expand="screenshots,videos", locale="en-US"))
    hashes: list[str] = []
    for shot in _items(data.get("screenshots")):
        found = _GOG_IMAGE_RE.search(str(shot.get("formatter_template_url") or ""))
        if found:
            hashes.append(found.group(1).lower())
    videos: list[GameVideo] = []
    sources = {GOG: "ok"}
    links = [_WISTIA_RE.search(str(v.get("video_url") or "")) for v in _items(data.get("videos"))]
    for match in [m for m in links if m][:MAX_WISTIA]:
        try:
            video = _wistia_video(client, match.group(1))
        except safe_http.FetchError as exc:
            log.warning("o vídeo %s do GOG não respondeu: %s", match.group(1), exc)
            sources["wistia"] = "erro"
            continue
        if video is not None:
            videos.append(video)
    return [GameImage(f"{GOG_IMAGES}{h}.jpg") for h in dict.fromkeys(hashes)], videos, sources


def _list_steam(client: httpx.Client, ident: str) -> tuple[list[GameImage], list[GameVideo], dict[str, str]]:
    app = _steam_app(client, ident)
    images = dict.fromkeys(u for u in (_https(s) for s in app["screenshots"]) if u)
    videos: list[GameVideo] = []
    for movie in app["movies"]:
        url = _https(movie["hls"])
        if url and _steam_host(url):
            title = video_title(movie["name"])
            videos.append(GameVideo(url=url, kind=HLS, title=title, gameplay=bool(_GAMEPLAY_RE.search(title))))
    return [GameImage(u) for u in images], videos, {STEAM: "ok"}


def listing(game: Game, *, http: httpx.Client | None = None) -> GameMedia:
    """As capturas (o maior tamanho, sem repetir) e os vídeos que dá para baixar, gameplay na frente. O vídeo que só
    está no YouTube fica de fora."""
    reader = {GOG: _list_gog, STEAM: _list_steam}.get(game.store)
    if reader is None or not _ID_RE.fullmatch(game.id):
        raise GameMediaError("Não conheço a loja deste jogo.")

    def load(_old: dict[str, Any]) -> dict[str, Any]:
        with _client(http) as client:
            images, videos, sources = reader(client, game.id)
        return {"images": [asdict(i) for i in images], "videos": [asdict(v) for v in _best_first(videos)],
                "sources": sources}

    try:
        data = _remembered({"op": "listing", "store": game.store, "id": game.id}, load, online=_online(http))
    except safe_http.FetchError as exc:
        raise GameMediaError(f"A loja não mostrou o material de {game.title}: {exc}") from exc
    return GameMedia(game, [GameImage(**i) for i in _items(data.get("images"))],
                     [GameVideo(**v) for v in _items(data.get("videos"))])


# --------------------------------------------------------------------------------------------
# Download das imagens
# --------------------------------------------------------------------------------------------


def _game_dir(game: Game) -> Path:
    if not (_ID_RE.fullmatch(game.store) and _ID_RE.fullmatch(game.id)):
        raise GameMediaError("Não conheço a loja deste jogo.")
    return get_settings().library_dir / "game_media" / f"{game.store}-{game.id}"


def _image_ext(data: bytes) -> str:
    """A extensão da imagem, decodificada inteira. `GameMediaError` se não é imagem que o app lê ou se é pequena."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            ext, (w, h) = _IMAGE_EXT.get(im.format or ""), im.size
            if ext is not None:
                im.load()
    except Exception as exc:  # noqa: BLE001 - arquivo estragado quebra o Pillow de muitos jeitos
        raise GameMediaError(NOT_IMAGE) from exc
    if ext is None:
        raise GameMediaError(NOT_IMAGE)
    if max(w, h) < MIN_LONG_SIDE:
        raise GameMediaError(f"A imagem é pequena demais ({w}x{h}; mínimo {MIN_LONG_SIDE} px no lado maior).")
    return ext


def save_image(game: Game, image: GameImage, *, http: httpx.Client | None = None) -> Path:
    """Baixa a imagem uma vez para `library/game_media/<loja>-<id>/<hash do endereço>.<ext>` e devolve o arquivo. O que
    não é imagem, está cortado ou tem o lado maior menor que `MIN_LONG_SIDE` não entra (`GameMediaError`)."""
    folder = _game_dir(game)
    key = hashlib.sha256(image.url.encode("utf-8")).hexdigest()[:16]
    for ext in dict.fromkeys(_IMAGE_EXT.values()):
        saved = folder / f"{key}{ext}"
        if saved.is_file() and saved.stat().st_size > 0:
            return saved
    if not _online(http):
        raise GameMediaError(OFFLINE_FILE)
    try:
        fetched = _fetch(image.url, max_bytes=safe_http.IMAGE_MAX_BYTES, accept=ACCEPT_IMAGE, http=http,
                         wall_clock_s=IMAGE_WALL_S)
    except safe_http.FetchError as exc:
        raise GameMediaError(f"A imagem de {game.title} não baixou: {exc}") from exc
    out = folder / f"{key}{_image_ext(fetched.content)}"
    folder.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.{uuid.uuid4().hex[:10]}.tmp{out.suffix}")
    try:
        tmp.write_bytes(fetched.content)
        clips.place(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


# --------------------------------------------------------------------------------------------
# Download dos vídeos
# --------------------------------------------------------------------------------------------


def _never() -> bool:
    return False


def _download_mp4(url: str, out: Path, *, http: httpx.Client | None, stop: Callable[[], bool]) -> None:
    """Baixa o MP4 aos pedaços direto para o arquivo (100 MB nunca ficam na memória), com a checagem do `safe_http` em
    cada redirecionamento e os tetos de tamanho e de tempo."""
    deadline = time.monotonic() + VIDEO_WALL_S
    headers = {"Accept": ACCEPT_VIDEO, "Accept-Encoding": "identity", "User-Agent": safe_http.MEDIA_USER_AGENT}
    current = safe_http.check_url(url)
    with _client(http) as client:
        for _hop in range(safe_http.MAX_REDIRECTS + 1):
            if stop():
                raise GameMediaCancelled()
            if time.monotonic() > deadline:
                raise GameMediaError(TOO_SLOW)
            with client.stream("GET", current, headers=headers, follow_redirects=False) as resp:
                if resp.status_code in _REDIRECTS and resp.headers.get("location"):
                    current = safe_http.check_url(_join(current, resp.headers["location"]))
                    continue
                if resp.status_code != 200:
                    raise GameMediaError(f"O site do vídeo respondeu {resp.status_code}.")
                kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                coding = resp.headers.get("content-encoding", "identity").strip().lower()
                if (kind and not kind.startswith(_VIDEO_TYPES)) or coding not in ("", "identity"):
                    raise GameMediaError(NOT_VIDEO)
                declared = resp.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > VIDEO_MAX_BYTES:
                    raise GameMediaError(TOO_BIG)
                _write_stream(resp, out, deadline, stop)
                return
    raise GameMediaError("O endereço do vídeo redireciona demais.")


def _write_stream(resp: httpx.Response, out: Path, deadline: float, stop: Callable[[], bool]) -> None:
    size = 0
    with open(out, "wb") as fh:
        for chunk in resp.iter_bytes():
            if stop():
                raise GameMediaCancelled()
            if time.monotonic() > deadline:
                raise GameMediaError(TOO_SLOW)
            if size == 0 and chunk and len(chunk) >= 8 and chunk[4:8] != b"ftyp":
                raise GameMediaError(NOT_VIDEO)  # página de erro servida como vídeo: nem baixa o resto
            size += len(chunk)
            if size > VIDEO_MAX_BYTES:
                raise GameMediaError(TOO_BIG)
            fh.write(chunk)
    with open(out, "rb") as fh:
        if fh.read(8)[4:8] != b"ftyp":
            raise GameMediaError(NOT_VIDEO)


def _steam_host(url: str) -> bool:
    """https num host da Steam (o domínio ou um subdomínio, nunca um nome que só termina igual), na porta normal."""
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return False
    return (parts.scheme == "https" and port in (None, 443) and re.fullmatch(r"[a-z0-9.\-]+", host) is not None
            and (host == STREAM_DOMAIN or host.endswith(f".{STREAM_DOMAIN}")))


def _stream_url(url: str) -> str:
    """O endereço de HLS que o ffmpeg pode abrir: da Steam, por https, e de um host que resolve para IP público."""
    if not _steam_host(url.strip()):
        raise GameMediaError(BAD_STREAM)
    return safe_http.check_url(url)


def _variants(text: str) -> list[str]:
    """As variantes da playlist mestre, da melhor à pior: primeiro as de até 1080p (a maior na frente), depois as
    maiores que isso (a menor na frente). Vazia quando a playlist já é a do vídeo."""
    found: list[tuple[int, int, int, str]] = []
    info = ""
    for line in (ln.strip() for ln in text.splitlines()):
        if line.startswith("#EXT-X-STREAM-INF:"):
            info = line
        elif line and not line.startswith("#"):
            size = re.search(r"RESOLUTION=(\d{1,5})x(\d{1,5})", info)
            rate = re.search(r"(?<![A-Z-])BANDWIDTH=(\d{1,10})", info)
            if info and size:
                w, h = int(size.group(1)), int(size.group(2))
                big = min(w, h) > MAX_SHORT_SIDE or max(w, h) > MAX_LONG_SIDE
                speed = int(rate.group(1)) if rate else 0
                found.append((1, w * h, speed, line) if big else (0, -w * h, -speed, line))
            info = ""
    return [uri for *_order, uri in sorted(found, key=lambda v: v[:3])]


def _best_stream(url: str, http: httpx.Client | None) -> str:
    """A playlist da melhor variante até 1080p (ou a própria, quando não é a mestre)."""
    fetched = _fetch(url, max_bytes=PLAYLIST_MAX_BYTES, accept=ACCEPT_PLAYLIST, http=http)
    if not _steam_host(fetched.url):
        raise GameMediaError(BAD_STREAM)
    text = fetched.content.decode("utf-8-sig", errors="replace")
    if not text.lstrip().startswith("#EXTM3U"):
        raise GameMediaError(NOT_VIDEO)
    variants = [_join(fetched.url, uri) for uri in _variants(text)]
    if not variants:
        return url
    allowed = next((v for v in variants if _steam_host(v)), None)
    if allowed is None:
        raise GameMediaError(BAD_STREAM)
    return _stream_url(allowed)


def _hls_command(url: str, out: Path) -> list[str]:
    return [get_settings().ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
            "-protocol_whitelist", HLS_PROTOCOLS, "-rw_timeout", str(IO_TIMEOUT_US),
            "-user_agent", safe_http.MEDIA_USER_AGENT, "-i", url,
            "-t", str(HLS_MAX_S), "-fs", str(VIDEO_MAX_BYTES), "-map", "0:v:0", "-an", "-sn", "-dn", "-c", "copy",
            "-movflags", "+faststart", str(out)]


def _run_ffmpeg(cmd: list[str], *, timeout: float, stop: Callable[[], bool]) -> tuple[int, str]:
    """Roda o ffmpeg olhando o cancelamento e o teto de tempo a cada instante (o `run_ffmpeg` só volta no fim)."""
    deadline = time.monotonic() + timeout
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    except OSError as exc:
        raise GameMediaError("Não consegui abrir o ffmpeg.") from exc
    try:
        while True:
            try:
                _out, err = proc.communicate(timeout=POLL_S)
                return proc.returncode, err or ""
            except subprocess.TimeoutExpired:
                if stop():
                    raise GameMediaCancelled() from None
                if time.monotonic() > deadline:
                    raise GameMediaError(TOO_SLOW) from None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def _download_hls(url: str, out: Path, *, http: httpx.Client | None, runner: Callable[..., Any] | None,
                  stop: Callable[[], bool]) -> None:
    """O trailer em HLS por cópia (sem recodificar), sem som, no máximo `HLS_MAX_S` segundos."""
    stream = _stream_url(url)
    if _online(http):
        stream = _best_stream(stream, http)
    if stop():
        raise GameMediaCancelled()
    cmd = _hls_command(stream, out)
    if runner is None:
        code, err = _run_ffmpeg(cmd, timeout=VIDEO_WALL_S, stop=stop)
    else:
        try:
            proc = runner(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=VIDEO_WALL_S,
                          creationflags=_NO_WINDOW)
        except subprocess.TimeoutExpired as exc:
            raise GameMediaError(TOO_SLOW) from exc
        code, err = int(getattr(proc, "returncode", 0) or 0), str(getattr(proc, "stderr", "") or "")
    if stop():
        raise GameMediaCancelled()
    if code != 0 or not out.is_file() or out.stat().st_size == 0:
        log.warning("o ffmpeg não baixou %s (%s): %s", stream, code, err.strip()[-500:])
        raise GameMediaError("O ffmpeg não conseguiu baixar o trailer da Steam.")


def save_video(game: Game, video: GameVideo, *, http: httpx.Client | None = None,
               runner: Callable[..., Any] | None = None,
               cancelled: Callable[[], bool] | None = None) -> clips.LinkSource:
    """Baixa o vídeo uma vez para as fontes de trecho (`clips.source_dir`, pela chave do endereço: o resto do app acha
    com `clips.cached_source`). MP4 vai por download direto; HLS, pelo ffmpeg. `cancelled` é olhado durante o download.

    `runner` (testes) recebe o comando inteiro do ffmpeg e os argumentos do `subprocess.run`, como em `clips.fetch`;
    `http` serve ao MP4 e à playlist."""
    found = clips.cached_source(video.url)
    if found is not None:
        return found
    if video.kind not in (MP4, HLS):
        raise GameMediaError("Este tipo de vídeo não dá para baixar.")
    if get_settings().offline and (http if video.kind == MP4 else runner) is None:
        raise GameMediaError(OFFLINE_FILE)
    stop = cancelled or _never
    if stop():
        raise GameMediaCancelled()
    folder = clips.source_dir(video.url)
    work = folder / f".dl-{uuid.uuid4().hex[:10]}"
    work.mkdir(parents=True, exist_ok=True)
    out = work / "video.mp4"
    try:
        if video.kind == MP4:
            _download_mp4(video.url, out, http=http, stop=stop)
        else:
            _download_hls(video.url, out, http=http, runner=runner, stop=stop)
        return clips.save_source(video.url, out, title=f"{game.title} · {video.title}", uploader=game.credit)
    except safe_http.FetchError as exc:
        raise GameMediaError(f"O vídeo não baixou: {exc}") from exc
    except httpx.TimeoutException as exc:
        raise GameMediaError(TOO_SLOW) from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise GameMediaError("O vídeo não baixou: a conexão com o site caiu.") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            folder.rmdir()  # só sai se ficou vazia (o download não deu certo)
        except OSError:
            pass
