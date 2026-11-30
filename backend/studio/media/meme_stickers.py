"""Memes de reação da biblioteca (ADR 0004 §3.8): a importação dos memes virais e o pacote de figurinhas de banco.

**Importação** (`import_folder`, `python -m studio.media.meme_stickers --importar <pasta>`): os memes famosos de
gatinho do WhatsApp (gato chorando, "Huh", gato julgando) que o usuário escolheu usar por conta e risco. Cada arquivo
(.webp do WhatsApp, animado ou não, .png ou .jpg) diz a emoção no nome (`gato-chorando__triste.webp`,
`huh__confuso+surpreso.webp`); a figurinha transparente perde as bordas vazias, a foto retangular fica como está (sem
recorte falso), tudo cabe em `IMPORT_MAX_SIDE` e vira PNG na biblioteca com licença `fair_comment`, as etiquetas da
emoção, `viral` e `gato`. O nome do meme, a origem e o link vêm de `<arquivo>.json` ou de `memes.json` na pasta
(`{"nome", "origem", "url"}`). Importar de novo atualiza o mesmo item (o id é o nome antes de `__`). O meme viral só
entra no automático do estilo que liga `grammar.meme_viral`.

**Pacote de banco** (`generate_pack`): fotos de gato de licença livre que não pedem crédito, recortadas como figurinha
de WhatsApp, uma emoção por figurinha. As do Pexels ficaram fora do automático (só escolha manual):

1. **busca** por emoção (`QUERIES`, em inglês) no Pexels (licença do Pexels; precisa da chave do app) e no Openverse
   (só CC0); fica a foto cuja descrição fala de um gato e não de gente (`is_cat_photo`), fora as já importadas (pela
   página de origem);
2. **escolha** (`rank`): com a visão (Claude Code pela conta do usuário, `vision=True`) cada foto ganha nota de "a
   cara do gato lê pequena e diz a emoção"; sem visão, vale a ordem da busca;
3. **recorte** do gato (`thumb_assets.cutout`, rembg) e conferência (`cutout_problems`): gato grande o bastante na
   foto, inteiro (a orelha cortada pela borda de cima não serve), sem pedaço solto nem buraco;
4. **cara de figurinha** (`make_sticker`): PNG quadrado de 512 px com alfa, contorno branco grosso e sombra suave;
5. **registro** na biblioteca de memes (`register_sticker`): licença `pexels` ou `cc0`, autor e página de origem,
   as etiquetas da emoção (`reactions.sticker_tags`), som `pop` e até `STICKER_MS` na tela.

Uso: `python -m studio.media.meme_stickers --por-emocao 3` (ou `generate_pack`). Com `register=False` as figurinhas
ficam só na pasta de trabalho (`staged`), para revisão antes de entrar na biblioteca. Sem rede (`VS_OFFLINE=1`) e
sem `http`, não busca nada.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import httpx
from PIL import Image, ImageChops, ImageFilter

from studio.config import get_settings
from studio.core.editing import reactions
from studio.media import meme_library, safe_http
from studio.media.sfx_library import slug

log = logging.getLogger(__name__)

PEXELS_SEARCH = "https://api.pexels.com/v1/search"
OPENVERSE_SEARCH = "https://api.openverse.org/v1/images/"
TIMEOUT = httpx.Timeout(15.0, connect=6.0)
PER_QUERY = 15
STICKER_SIZE = 512
"""Lado da figurinha (o do WhatsApp)."""
OUTLINE_PX = 14
"""Contorno branco a 512 px."""
SHADOW_BLUR_PX = 7
SHADOW_OFFSET_PX = 6
SHADOW_ALPHA = 0.38
STICKER_MS = 1400
"""Quanto a figurinha fica na tela (o planejador limita a 1,5 s)."""
STICKER_MODEL = "birefnet-general"
"""Modelo do rembg do recorte: o que melhor separa pelo de fundo nas fotos de gato (o padrão da capa como reserva)."""
MIN_FIGURE_SHARE = 0.06
"""Área mínima do gato na foto (fração): menor que isso, a figurinha sai borrada."""
TOP_CUT_MAX = 0.02
"""Fração da borda de cima tocada pelo gato a partir da qual a cabeça está cortada."""
SIDE_CUT_MAX = 0.75
"""Fração da borda do lado tocada pelo gato a partir da qual a figurinha fica com um lado reto demais. O lado reto
de foto bem fechada no gato é comum em figurinha (o corpo que a foto cortou); cortado dos dois lados, não serve."""
MIN_SOLIDITY = 0.3
"""Área do gato sobre a da caixa dele: abaixo disso o recorte pegou fiapos (fundo, grade, planta)."""

QUERIES: dict[str, tuple[str, ...]] = {
    "surpreso": ("surprised cat", "shocked cat face", "cat wide eyes"),
    "triste": ("sad cat", "sad kitten face", "cat looking sad"),
    "rindo": ("cat mouth open", "funny cat yawning", "happy cat smiling"),
    "pensando": ("curious cat head tilt", "cat looking up curious", "thinking cat"),
    "confuso": ("confused cat", "cat head tilt confused", "puzzled cat"),
    "bravo": ("angry cat hissing", "grumpy cat", "annoyed cat face"),
    "medo": ("scared cat", "frightened cat", "startled cat", "scared kitten hissing"),
    "desconfiado": ("suspicious cat", "cat side eye", "cat squinting"),
    "tedio": ("bored cat", "sleepy cat", "lazy cat lying"),
    "comemorando": ("excited cat", "happy cat jumping", "cat playing happy"),
}
"""Buscas por emoção (as fontes indexam em inglês)."""
HINTS: dict[str, str] = {
    "surpreso": "olhos arregalados, boca aberta de espanto",
    "triste": "olhar caído, orelhas baixas, cara de choro ou de pena",
    "rindo": "boca aberta como quem ri (bocejo serve), cara de quem achou graça",
    "pensando": "olhar para cima ou para longe, cara de quem pensa",
    "confuso": "cabeça inclinada, olhar perdido, cara de \"hein?\"",
    "bravo": "chiando, dentes à mostra, cara fechada de bravo",
    "medo": "orelhas para trás, olhos arregalados, encolhido de medo",
    "desconfiado": "olhar de lado, olhos semicerrados, cara de quem não acredita",
    "tedio": "bocejando, dormindo ou largado, cara de tédio",
    "comemorando": "pulando, patas para cima, cara feliz e animada",
}
"""O que a cara do gato precisa mostrar em cada emoção (vai para a visão)."""

_CAT_WORDS = re.compile(r"\b(cat|cats|kitten|kittens|kitty|kitties|feline|gato|gata|gatinho|gatinha)\b")
_PLURAL = re.compile(r"\b(cats|kittens|kitties|two|three|four|pair|group|litter|siblings|together)\b")
_NOT_ALONE = re.compile(
    r"\b(person|people|man|men|woman|women|girl|boy|child|children|kid|kids|baby|hand|hands|holding|held|owner|"
    r"human|lady|guy|couple|family|dog|dogs|puppy|toy|toys|costume|hat|cartoon|illustration|drawing|painting|"
    r"statue|figurine|plush|sculpture|art|logo|text)\b"
)


@dataclass
class Photo:
    """Uma foto candidata (da busca)."""

    id: str
    """"pexels:<id>" ou "openverse:<uuid>"."""
    provider: Literal["pexels", "openverse"]
    license: Literal["pexels", "cc0"]
    page_url: str
    image_url: str
    """O arquivo do recorte (~1300-1900 px)."""
    thumb_url: str
    """A miniatura da escolha pela visão."""
    author: str
    title: str
    width: int = 0
    height: int = 0


@dataclass
class Staged:
    """Uma figurinha montada (ainda fora da biblioteca, com `register=False`)."""

    reaction: str
    photo: Photo
    sticker: Path
    score: float | None = None
    item_id: str | None = None
    """Id na biblioteca de memes depois do registro."""


@dataclass
class PackReport:
    staged: list[Staged] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    """(foto, motivo) das que ficaram de fora."""
    notes: list[str] = field(default_factory=list)

    def by_reaction(self) -> dict[str, list[Staged]]:
        out: dict[str, list[Staged]] = {}
        for item in self.staged:
            out.setdefault(item.reaction, []).append(item)
        return out


# --- busca ----------------------------------------------------------------------------------------------------------


def _text(value: object, limit: int = 200) -> str:
    """Texto limpo da fonte: sem caractere invisível de formatação (marca de direção do nome do autor) e com os
    espaços normalizados."""
    clean = "".join(ch for ch in str(value or "") if unicodedata.category(ch) != "Cf")
    return " ".join(clean.split())[:limit]


def is_cat_photo(text: str) -> bool:
    """A descrição fala de um gato só, sem gente nem outro bicho, e não de desenho ou boneco."""
    low = text.lower()
    return bool(_CAT_WORDS.search(low)) and not _PLURAL.search(low) and not _NOT_ALONE.search(low)


def parse_pexels(data: dict[str, Any]) -> list[Photo]:
    """As fotos de uma busca do Pexels (licença do Pexels: uso comercial e alterado sem crédito)."""
    out: list[Photo] = []
    for photo in (data or {}).get("photos") or []:
        if not isinstance(photo, dict) or photo.get("id") is None:
            continue
        src = photo.get("src") or {}
        image = str(src.get("large2x") or src.get("original") or "")
        if not image:
            continue
        out.append(Photo(
            id=f"pexels:{photo['id']}", provider="pexels", license="pexels", page_url=str(photo.get("url") or ""),
            image_url=image, thumb_url=str(src.get("medium") or src.get("small") or image),
            author=_text(photo.get("photographer"), 120), title=_text(photo.get("alt")),
            width=int(photo.get("width") or 0), height=int(photo.get("height") or 0),
        ))
    return out


def parse_openverse(data: dict[str, Any]) -> list[Photo]:
    """As fotos CC0 de uma busca do Openverse (as de outra licença ficam de fora: CC BY pede crédito)."""
    out: list[Photo] = []
    for item in (data or {}).get("results") or []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("url"):
            continue
        if str(item.get("license") or "").lower() != "cc0":
            continue
        if str(item.get("filetype") or "").lower() in ("svg", "gif"):
            continue
        tags = " ".join(_text(t.get("name"), 40) for t in item.get("tags") or [] if isinstance(t, dict))
        out.append(Photo(
            # a miniatura do Openverse (`/thumb/`) responde 406 a pedido de imagem: a visão lê o próprio arquivo
            id=f"openverse:{item['id']}", provider="openverse", license="cc0",
            page_url=str(item.get("foreign_landing_url") or item.get("url") or ""), image_url=str(item["url"]),
            thumb_url=str(item["url"]), author=_text(item.get("creator"), 120),
            title=_text(f"{item.get('title') or ''} {tags}"),
            width=int(item.get("width") or 0), height=int(item.get("height") or 0),
        ))
    return out


def _pexels_key() -> str | None:
    from studio.providers import credentials

    return credentials.resolve("pexels", "api_key", ("PEXELS_API_KEY",))


def _get_json(client: httpx.Client, url: str, params: dict[str, str], headers: dict[str, str] | None = None
              ) -> dict[str, Any] | None:
    try:
        resp = client.get(url, params=params, headers=headers or {})
    except httpx.HTTPError as exc:
        log.warning("busca de figurinha falhou (%s): %s", url, exc)
        return None
    if resp.status_code != 200:
        log.warning("busca de figurinha: %s respondeu %s", url, resp.status_code)
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def known_sources() -> set[str]:
    """As páginas de origem já importadas na biblioteca (a mesma foto não vira duas figurinhas)."""
    return {i.source_url for i in meme_library.user_items() if i.source_url}


def search_photos(reaction_id: str, *, http: httpx.Client, key: str | None = None, per_query: int = PER_QUERY,
                  exclude: Iterable[str] = ()) -> list[Photo]:
    """As fotos candidatas da emoção, na ordem da busca alternando as consultas e as fontes (Pexels primeiro), sem
    repetidas, só de um gato e fora das páginas em `exclude`."""
    skip = set(exclude)
    lists: list[list[Photo]] = []
    for query in QUERIES[reaction_id]:
        if key:
            data = _get_json(http, PEXELS_SEARCH, {"query": query, "per_page": str(per_query)}, {"Authorization": key})
            lists.append(parse_pexels(data or {}))
        data = _get_json(http, OPENVERSE_SEARCH, {"q": query, "license": "cc0", "page_size": str(per_query),
                                                  "mature": "false"})
        lists.append(parse_openverse(data or {}))
    seen: set[str] = set()
    out: list[Photo] = []
    for k in range(max((len(x) for x in lists), default=0)):
        for photos in lists:
            if k >= len(photos):
                continue
            photo = photos[k]
            if photo.id in seen or photo.page_url in skip or not is_cat_photo(photo.title):
                continue
            seen.add(photo.id)
            out.append(photo)
    return out


def fetch(url: str, *, http: httpx.Client | None = None) -> bytes:
    """A imagem (com a checagem de site público e o teto de tamanho do `safe_http`)."""
    got = safe_http.fetch(url, max_bytes=safe_http.IMAGE_MAX_BYTES, accept=safe_http.ACCEPT_IMAGE, http=http)
    return got.content


def save_photo(data: bytes, path: Path, max_side: int = 1600) -> Path:
    """Grava a foto baixada como JPEG (RGB, até `max_side`): o recorte e a visão leem dela."""
    with Image.open(io.BytesIO(data)) as im:
        rgb = im.convert("RGB")
    if max(rgb.size) > max_side:
        rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    rgb.save(path, "JPEG", quality=92)
    return path


# --- escolha pela visão ---------------------------------------------------------------------------------------------

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["cat_face", "single_cat", "people", "expression", "small_read", "separable", "head_inside"],
    "properties": {
        "cat_face": {"type": "boolean"},
        "single_cat": {"type": "boolean"},
        "people": {"type": "boolean"},
        "expression": {"type": "integer"},
        "small_read": {"type": "integer"},
        "separable": {"type": "integer"},
        "head_inside": {"type": "boolean"},
    },
}
JUDGE_SYSTEM = (
    "Você escolhe fotos de gato para virar figurinha de reação (sticker de WhatsApp) num vídeo curto. Para cada "
    "imagem, responda com o índice `i` e: cat_face (a cara do gato aparece de frente ou de lado, nítida), single_cat "
    "(um gato só), people (aparece gente ou mão), head_inside (a cabeça inteira, com as orelhas, cabe na foto), "
    "expression (0 a 10: o quanto a cara e o corpo do gato mostram a emoção pedida), small_read (0 a 10: a expressão "
    "ainda se lê com a figurinha pequena, num canto da tela do celular) e separable (0 a 10: o gato se separa fácil "
    "do fundo para o recorte). Leia as imagens com a ferramenta Read."
)
Judge = Callable[[list[Path], str], list[dict[str, Any]]]
"""(miniaturas, emoção) → uma resposta do `JUDGE_SCHEMA` por miniatura."""


def claude_judge(paths: list[Path], reaction_id: str) -> list[dict[str, Any]]:
    """A visão do app (Claude Code pela conta do usuário, tarefa `vision_classify`) dando nota a cada miniatura."""
    from studio.providers import registry
    from studio.providers.llm import VISION_TASK
    from studio.providers.vision import _by_index, _items_schema

    item = reactions.reaction(reaction_id)
    label = item.label if item is not None else reaction_id
    names = [f"img{n:02d}{p.suffix.lower() or '.jpg'}" for n, p in enumerate(paths)]
    listing = "\n".join(f"{i}: {name}" for i, name in enumerate(names))
    prompt = (f"Emoção pedida: gato {label} ({HINTS.get(reaction_id, '')}).\nImagens (na pasta atual), na ordem:\n"
              f"{listing}\n\nLeia cada uma com Read e devolva `items` com uma entrada por imagem, com o índice `i`.")
    result, _provider, _ = registry.run_chain(
        "llm", ["claude_code"],
        lambda llm: llm.complete_json(task=VISION_TASK, system=JUDGE_SYSTEM, prompt=prompt,
                                      schema=_items_schema(JUDGE_SCHEMA),
                                      context={"images": [str(p) for p in paths], "names": names}),
        usage_of=lambda r: (r.usage.units, r.usage.unit_name, r.usage.cost_usd),
    )
    return _by_index(result.data, len(paths), JUDGE_SCHEMA)


def judge_score(answer: dict[str, Any]) -> float | None:
    """Nota da foto (0 a 10) pela resposta da visão; None quando ela não serve (sem cara de gato, mais de um gato,
    gente, cabeça cortada ou resposta faltando)."""
    if answer.get("missing") or not answer.get("cat_face") or not answer.get("single_cat") or answer.get("people"):
        return None
    if not answer.get("head_inside"):
        return None

    def num(key: str) -> float:
        try:
            return max(0.0, min(10.0, float(answer.get(key) or 0)))
        except (TypeError, ValueError):
            return 0.0

    score = num("expression") * 0.5 + num("small_read") * 0.3 + num("separable") * 0.2
    return round(score, 2) if num("expression") >= 5 else None


def rank(photos: list[Photo], thumbs: list[Path], reaction_id: str, judge: Judge | None,
         batch: int = 10) -> list[tuple[Photo, float | None]]:
    """As fotos na ordem em que vale tentar o recorte: pela nota da visão (as reprovadas saem); sem visão, a ordem da
    busca (nota None)."""
    if judge is None:
        return [(p, None) for p in photos]
    scored: list[tuple[Photo, float]] = []
    for start in range(0, len(photos), batch):
        chunk = list(zip(photos[start:start + batch], thumbs[start:start + batch], strict=True))
        try:
            answers = judge([t for _p, t in chunk], reaction_id)
        except Exception as exc:  # noqa: BLE001 - visão fora: segue pela ordem da busca
            log.warning("visão indisponível para as figurinhas (%s): segue pela ordem da busca", exc)
            return [(p, None) for p in photos]
        for (photo, _thumb), answer in zip(chunk, answers, strict=False):
            score = judge_score(answer)
            if score is not None:
                scored.append((photo, score))
    scored.sort(key=lambda ps: -ps[1])
    return [(p, s) for p, s in scored]


# --- recorte e figurinha --------------------------------------------------------------------------------------------


def cut_cat(photo: Path, out: Path, model: str | None = None) -> Path | None:
    """Recorte do gato (rembg, `thumb_assets.cutout`), PNG com alfa aparado na figura. None sem o rembg ou sem figura."""
    from studio.media import thumb_assets

    if not thumb_assets.rembg_available():
        return None
    return thumb_assets.cutout(photo, out, model=model or STICKER_MODEL, min_part=0.08, force=True)


def _edge_share(alpha: Image.Image, side: str) -> float:
    """Fração da borda `side` da figura aparada que o gato toca (alfa >= 128): onde a foto cortou o bicho."""
    w, h = alpha.size
    box = {"top": (0, 0, w, 2), "bottom": (0, h - 2, w, h), "left": (0, 0, 2, h), "right": (w - 2, 0, w, h)}[side]
    strip = alpha.crop(box).point(lambda v: 255 if v >= 128 else 0)
    hist = strip.histogram()
    return hist[255] / max(1, sum(hist))


def cutout_problems(cut: Path) -> list[str]:
    """Por que o recorte não serve para figurinha (vazio: serve): gato pequeno na foto, cabeça cortada pela borda
    de cima, lado reto demais, pedaço solto ou recorte em fiapos."""
    from studio.media import thumb_assets

    problems: list[str] = []
    with Image.open(cut) as im:
        info = dict(im.info)
        rgba = im.convert("RGBA")
    alpha = rgba.getchannel("A")
    solid = alpha.point(lambda v: 255 if v >= 128 else 0)
    box = solid.getbbox()
    if box is None:
        return ["recorte vazio"]
    src = [float(v) for v in str(info.get(thumb_assets.SRC_BOX_KEY) or "").split(",") if v.strip()]
    if len(src) == 4 and (src[2] - src[0]) * (src[3] - src[1]) < MIN_FIGURE_SHARE:
        problems.append("gato pequeno demais na foto")
    cut_sides = {s for s in str(info.get(thumb_assets.CUT_TEXT_KEY) or "").split(",") if s}
    if "top" in cut_sides and _edge_share(alpha, "top") > TOP_CUT_MAX:
        problems.append("a cabeça encosta na borda de cima da foto")
    if {"left", "right"} <= cut_sides:
        problems.append("o gato sai cortado pelos dois lados")
    for side in ("left", "right"):
        if side in cut_sides and _edge_share(alpha, side) > SIDE_CUT_MAX:
            problems.append(f"o gato sai cortado pelo lado {'esquerdo' if side == 'left' else 'direito'}")
    hist = solid.crop(box).histogram()
    area = hist[255] / max(1, sum(hist))
    if area < MIN_SOLIDITY:
        problems.append("recorte em fiapos")
    try:
        import numpy as np
        from scipy import ndimage  # type: ignore[import-untyped]

        labels, n = ndimage.label(np.asarray(solid, dtype=np.uint8) > 0)
        if n > 1:
            sizes = sorted(ndimage.sum(labels > 0, labels, range(1, n + 1)), reverse=True)
            if sizes[1] >= sizes[0] * 0.03:
                problems.append("pedaço solto no recorte")
    except Exception:  # noqa: BLE001 - scipy vem com o rembg; sem ele, só não mede
        pass
    if thumb_assets.detect_holes(alpha):
        problems.append("buraco dentro do gato")
    return problems


def _grow(alpha: Image.Image, radius: int) -> Image.Image:
    """O alfa engordado em `radius` px com borda redonda (o contorno da figurinha), suavizado em 1 px."""
    try:
        import numpy as np
        from scipy import ndimage  # type: ignore[import-untyped]

        solid = np.asarray(alpha, dtype=np.uint8) >= 128
        dist = ndimage.distance_transform_edt(~solid)
        ring = np.clip((radius + 0.5 - dist) * 255.0, 0, 255).astype(np.uint8)
        grown = Image.fromarray(ring, "L")
    except Exception:  # noqa: BLE001 - sem scipy: dilatação quadrada do PIL
        grown = alpha.point(lambda v: 255 if v >= 128 else 0)
        for _ in range(max(1, radius // 2)):
            grown = grown.filter(ImageFilter.MaxFilter(5))
    return ImageChops.lighter(grown.filter(ImageFilter.GaussianBlur(0.8)), alpha)


def make_sticker(cut: Image.Image, *, size: int = STICKER_SIZE, outline: int = OUTLINE_PX,
                 shadow: bool = True) -> Image.Image:
    """Figurinha de WhatsApp a partir do recorte (RGBA): o gato centrado num quadrado de `size` px transparente, com
    contorno branco de `outline` px (redondo, fecha os vãos pequenos) e sombra suave embaixo."""
    rgba = cut.convert("RGBA")
    box = rgba.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    if box is None:
        raise ValueError("recorte vazio")
    rgba = rgba.crop(box)
    pad = outline + (SHADOW_BLUR_PX * 2 + SHADOW_OFFSET_PX if shadow else 2)
    inner = size - 2 * pad
    scale = min(inner / rgba.width, inner / rgba.height)
    figure = rgba.resize((max(1, round(rgba.width * scale)), max(1, round(rgba.height * scale))),
                         Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    x = (size - figure.width) // 2
    y = (size - figure.height) // 2 - (SHADOW_OFFSET_PX // 2 if shadow else 0)
    placed = Image.new("L", (size, size), 0)
    placed.paste(figure.getchannel("A"), (x, y))
    ring = _grow(placed, outline)
    if shadow:
        blur = ring.filter(ImageFilter.GaussianBlur(SHADOW_BLUR_PX))
        shade = Image.new("L", (size, size), 0)
        shade.paste(blur.point(lambda v: round(v * SHADOW_ALPHA)), (0, SHADOW_OFFSET_PX))
        canvas = Image.merge("RGBA", (*Image.new("RGB", (size, size), (0, 0, 0)).split(), shade))
    white = Image.merge("RGBA", (*Image.new("RGB", (size, size), (255, 255, 255)).split(), ring))
    canvas = Image.alpha_composite(canvas, white)
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    layer.paste(figure, (x, y))  # cópia direta: com máscara, o alfa da borda (o pelo) sairia ao quadrado
    return Image.alpha_composite(canvas, layer)


def save_sticker(image: Image.Image, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.stem}.tmp.png")
    image.save(tmp, "PNG", optimize=True)
    tmp.replace(path)
    return path


# --- registro -------------------------------------------------------------------------------------------------------


def register_sticker(staged: Staged) -> meme_library.MemeItem:
    """A figurinha na biblioteca de memes: licença da fonte (`pexels` ou `cc0`, as duas sem crédito obrigatório),
    autor e página de origem, etiquetas da emoção, som `pop` e `STICKER_MS` na tela."""
    item = reactions.reaction(staged.reaction)
    if item is None:
        raise ValueError(f"emoção desconhecida: {staged.reaction}")
    source = "Pexels" if staged.photo.provider == "pexels" else "Openverse (CC0)"
    added = meme_library.add(
        staged.sticker, license=staged.photo.license, tags=reactions.sticker_tags(item.id), risk="low",
        max_ms=STICKER_MS, sfx_id=reactions.STICKER_SFX, author=staged.photo.author,
        source_url=staged.photo.page_url, lib_id=f"gato-{item.id}",
        note=f"figurinha: gato {item.label} ({source}, foto de {staged.photo.author or 'autor não informado'})",
    )
    staged.item_id = added.id
    return added


def stickers_of(reaction_id: str) -> list[meme_library.MemeItem]:
    """As figurinhas da emoção já na biblioteca."""
    return [i for i in meme_library.user_items() if i.sticker and reaction_id in i.tags]


# --- o pacote -------------------------------------------------------------------------------------------------------


def work_root() -> Path:
    return get_settings().cache_dir / "meme-stickers"


def stage(photo: Photo, reaction_id: str, *, http: httpx.Client | None, work: Path,
          cutter: Callable[[Path, Path], Path | None] = cut_cat) -> tuple[Staged | None, str]:
    """Baixa, recorta e monta a figurinha de uma foto: (figurinha, "") ou (None, o motivo)."""
    slug = re.sub(r"[^a-z0-9]+", "-", photo.id.lower()).strip("-")
    try:
        src = save_photo(fetch(photo.image_url, http=http), work / "fotos" / f"{slug}.jpg")
    except (safe_http.FetchError, OSError, ValueError) as exc:
        return None, f"download falhou: {exc}"
    cut = cutter(src, work / "recortes" / f"{slug}.png")
    if cut is None:
        return None, "sem recorte (rembg ausente ou nenhuma figura)"
    problems = cutout_problems(cut)
    if problems:
        return None, "; ".join(problems)
    with Image.open(cut) as im:
        sticker = make_sticker(im)
    path = save_sticker(sticker, work / "figurinhas" / reaction_id / f"{slug}.png")
    return Staged(reaction=reaction_id, photo=photo, sticker=path), ""


def generate_pack(reaction_ids: Iterable[str] | None = None, per_reaction: int = 3, *,
                  http: httpx.Client | None = None, key: str | None = None, judge: Judge | None = None,
                  vision: bool = False, register: bool = True, max_tries: int = 8, work: Path | None = None,
                  cutter: Callable[[Path, Path], Path | None] = cut_cat) -> PackReport:
    """Monta (e, com `register`, registra) até `per_reaction` figurinhas por emoção, contando as que a biblioteca já
    tem. `judge`: a nota das fotos (`vision=True` usa a visão do app, `claude_judge`); sem nota, a ordem da busca.
    Tenta até `max_tries` fotos por emoção. Sem `http` e offline, não busca nada."""
    report = PackReport()
    ids = [r for r in (reaction_ids or reactions.REACTION_IDS) if r in QUERIES]
    if http is None and get_settings().offline:
        report.notes.append("offline: nenhuma busca feita")
        return report
    key = key if key is not None else _pexels_key()
    if not key:
        report.notes.append("sem chave do Pexels: só o Openverse (CC0)")
    judge = judge or (claude_judge if vision else None)
    work = work or work_root()
    client = http or httpx.Client(timeout=TIMEOUT, headers={"User-Agent": safe_http.MEDIA_USER_AGENT},
                                  follow_redirects=True)
    try:
        known = known_sources()
        for reaction_id in ids:
            need = per_reaction - (len(stickers_of(reaction_id)) if register else 0)
            if need <= 0:
                report.notes.append(f"{reaction_id}: a biblioteca já tem {per_reaction}")
                continue
            photos = search_photos(reaction_id, http=client, key=key, exclude=known)[: max_tries * 2]
            thumbs: list[Path] = []
            if judge is not None:
                kept: list[Photo] = []
                for photo in photos:
                    slug = re.sub(r"[^a-z0-9]+", "-", photo.id.lower()).strip("-")
                    try:
                        thumbs.append(save_photo(fetch(photo.thumb_url, http=http), work / "miniaturas" / f"{slug}.jpg",
                                                 max_side=600))
                        kept.append(photo)
                    except (safe_http.FetchError, OSError, ValueError) as exc:
                        report.skipped.append((photo.id, f"miniatura falhou: {exc}"))
                photos = kept
            done = 0
            for photo, score in rank(photos, thumbs, reaction_id, judge)[:max_tries]:
                staged, why = stage(photo, reaction_id, http=http, work=work, cutter=cutter)
                if staged is None:
                    report.skipped.append((photo.id, why))
                    continue
                staged.score = score
                if register:
                    register_sticker(staged)
                known.add(photo.page_url)
                report.staged.append(staged)
                done += 1
                if done >= need:
                    break
            if done < need:
                report.notes.append(f"{reaction_id}: {done} de {need} figurinhas")
    finally:
        if http is None:
            client.close()
    return report


# --- importação dos memes virais -------------------------------------------------------------------------------------

IMPORT_EXTS = frozenset({".webp", ".png", ".jpg", ".jpeg"})
IMPORT_MAX_SIDE = 1024
"""Lado maior do PNG importado (o meme em corte ocupa até ~80% da largura do vertical: 1024 px sobra)."""
IMPORT_MAX_BYTES = 20_000_000
IMPORT_MS = 1400
"""Quanto o meme importado fica na tela (o corte entra, segura ~1,1 s e sai; o planejador limita a 1,5 s)."""
CREDITS_FILE = "memes.json"
"""Na pasta da importação: `{"<arquivo ou nome>": {"nome", "origem", "url"}}` (o arquivo `<arquivo>.json` vale mais)."""
EMOTION_SEP, EMOTION_JOIN = "__", "+"
OPAQUE_MIN = 250
"""Alfa a partir do qual o pixel conta como opaco: imagem sem pixel abaixo disso é foto retangular."""
TRIM_ALPHA = 8
GOOD_FRAME_SHARE = 0.05
"""Quadro bom do WebP animado: pelo menos 5% de pixel visível e não todo da mesma cor (o começo costuma ser vazio)."""


@dataclass
class Imported:
    file: str
    item_id: str | None = None
    updated: bool = False
    """Já estava na biblioteca (a importação de novo trocou o arquivo e os dados)."""
    shape: str = ""
    """"figurinha" (transparente) ou "foto" (retangular)."""
    reason: str = ""
    """Por que ficou de fora."""


@dataclass
class ImportReport:
    done: list[Imported] = field(default_factory=list)
    skipped: list[Imported] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def parse_name(stem: str) -> tuple[str, list[str]]:
    """O nome do meme e as emoções do nome do arquivo: `gato-chorando__triste+medo` → ("gato-chorando",
    ["triste", "medo"]); sem `__`, nenhuma emoção."""
    base, sep, tail = stem.partition(EMOTION_SEP)
    emotions = [slug(e) for e in tail.split(EMOTION_JOIN)] if sep else []
    return base.strip(), [e for e in dict.fromkeys(emotions) if e]


def _visible(frame: Image.Image) -> bool:
    rgba = frame.convert("RGBA")
    hist = rgba.getchannel("A").point(lambda v: 255 if v > 128 else 0).histogram()
    if hist[255] / max(1, sum(hist)) < GOOD_FRAME_SHARE:
        return False
    lo, hi = rgba.convert("L").getextrema()
    return hi - lo > 12


def first_good_frame(im: Image.Image) -> Image.Image:
    """O primeiro quadro com o meme na tela (o WebP animado costuma começar vazio ou preto); sem nenhum, o primeiro.
    Imagem parada: ela mesma. Sempre RGBA."""
    first: Image.Image | None = None
    for k in range(max(1, int(getattr(im, "n_frames", 1) or 1))):
        im.seek(k)
        frame = im.convert("RGBA")
        if first is None:
            first = frame
        if _visible(frame):
            return frame
    return first if first is not None else im.convert("RGBA")


def prepare_meme(path: Path, max_side: int = IMPORT_MAX_SIDE) -> tuple[Image.Image, bool]:
    """A imagem pronta para a biblioteca e se é figurinha (tem transparência). A figurinha perde as bordas
    transparentes; a foto retangular fica como está (sem recorte nem moldura), em RGB. Tudo cabe em `max_side`."""
    with Image.open(path) as src:
        frame = first_good_frame(src)
    alpha = frame.getchannel("A")
    transparent = alpha.getextrema()[0] < OPAQUE_MIN
    if transparent:
        box = alpha.point(lambda v: 255 if v > TRIM_ALPHA else 0).getbbox()
        if box is None:
            raise ValueError("imagem toda transparente")
        out = frame.crop(box)
    else:
        out = frame.convert("RGB")
    if max(out.size) > max_side:
        out = out.copy()
        out.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return out, transparent


def _json_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _credit_fields(data: dict[str, Any]) -> dict[str, str]:
    url = str(data.get("url") or data.get("fonte") or data.get("source_url") or "").strip()
    return {
        "nome": _text(data.get("nome") or data.get("name"), 120),
        "origem": _text(data.get("origem") or data.get("credito") or data.get("credit") or data.get("autor"), 200),
        "url": url[:500] if url.startswith(("http://", "https://")) else "",
    }


def read_credits(folder: Path, file: Path) -> dict[str, str]:
    """Nome, origem e link do meme: `<arquivo>.json` (ou `<nome sem extensão>.json`) e, sem ele, a entrada do arquivo
    em `memes.json` da pasta (chave: o nome do arquivo, sem extensão ou só o nome antes de `__`). Vazio: nada."""
    for side in (file.with_name(file.name + ".json"), file.with_suffix(".json")):
        data = _json_file(side) if side.is_file() else None
        if isinstance(data, dict):
            return _credit_fields(data)
    table = _json_file(folder / CREDITS_FILE) if (folder / CREDITS_FILE).is_file() else None
    if isinstance(table, dict):
        for key in (file.name, file.stem, parse_name(file.stem)[0]):
            entry = table.get(key)
            if isinstance(entry, dict):
                return _credit_fields(entry)
    return {}


def import_file(path: Path, *, license: str = "fair_comment", tags: Iterable[str] = ("gato",),
                credits: dict[str, str] | None = None, work: Path | None = None) -> Imported:
    """Um meme para a biblioteca: emoções do nome (`nome__emocao+emocao.ext`), imagem preparada (`prepare_meme`), PNG
    com a licença (`fair_comment` ganha a etiqueta `viral`), as emoções e as `tags`, nome e origem na nota e no autor e
    o link de origem. O id é o nome antes de `__`: importar de novo troca o mesmo item."""
    base, emotions = parse_name(path.stem)
    lib_id = slug(base)
    if not lib_id:
        return Imported(path.name, reason="nome vazio")
    if not emotions:
        return Imported(path.name, reason=f"sem emoção no nome: use {base}{EMOTION_SEP}<emoção>{path.suffix} "
                                          f"({', '.join(reactions.REACTION_IDS)})")
    unknown = [e for e in emotions if reactions.reaction(e) is None]
    if unknown:
        return Imported(path.name, reason=f"emoção desconhecida: {', '.join(unknown)} "
                                          f"(use {', '.join(reactions.REACTION_IDS)})")
    try:
        image, transparent = prepare_meme(path)
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        return Imported(path.name, reason=f"imagem ilegível: {exc}")
    credits = credits or {}
    existed = meme_library.get(lib_id) is not None
    tmp = (work or work_root() / "importacao") / f"{lib_id}.png"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    image.save(tmp, "PNG", optimize=True)
    viral = [meme_library.VIRAL_TAG] if license == "fair_comment" else []
    name = credits.get("nome") or base.replace("-", " ").replace("_", " ").strip()
    try:
        item = meme_library.add(tmp, license=license, tags=[*emotions, *viral, *tags], max_ms=IMPORT_MS,
                                author=credits.get("origem", ""), source_url=credits.get("url", ""), lib_id=lib_id,
                                note=f"meme viral: {name}" if viral else name, replace=True)
    except meme_library.MemeLibraryError as exc:
        return Imported(path.name, reason=str(exc))
    finally:
        tmp.unlink(missing_ok=True)
    return Imported(path.name, item.id, updated=existed, shape="figurinha" if transparent else "foto")


def import_folder(folder: Path, *, license: str = "fair_comment", tags: Iterable[str] = ("gato",),
                  work: Path | None = None) -> ImportReport:
    """Importa os memes da pasta (.webp, .png, .jpg; ver `import_file`). Idempotente: o mesmo nome atualiza o item."""
    folder = Path(folder)
    report = ImportReport()
    if not folder.is_dir():
        report.notes.append(f"pasta não encontrada: {folder}")
        return report
    extra = [t for t in tags if t]
    for path in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMPORT_EXTS):
        if path.stat().st_size > IMPORT_MAX_BYTES:
            report.skipped.append(Imported(path.name, reason="arquivo grande demais (até 20 MB)"))
            continue
        credits = read_credits(folder, path)
        result = import_file(path, license=license, tags=extra, credits=credits, work=work)
        (report.done if result.item_id else report.skipped).append(result)
        if result.item_id and not credits.get("url"):
            report.notes.append(f"{path.name}: sem link de origem ({CREDITS_FILE} ou {path.name}.json)")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Memes de reação da biblioteca: importa os memes virais de uma pasta "
                                                 "(--importar) ou gera o pacote de figurinhas de banco.")
    parser.add_argument("--importar", metavar="PASTA", help="importa os memes da pasta (nome__emocao.webp)")
    parser.add_argument("--licenca", default="fair_comment", help="licença dos importados (padrão: fair_comment)")
    parser.add_argument("--etiquetas", default="gato", help="etiquetas a mais dos importados (padrão: gato)")
    parser.add_argument("--emocoes", default="", help=f"lista separada por vírgula (padrão: {','.join(QUERIES)})")
    parser.add_argument("--por-emocao", type=int, default=3)
    parser.add_argument("--visao", action="store_true", help="dá nota às fotos com a visão do app (Claude Code)")
    parser.add_argument("--so-montar", action="store_true", help="monta na pasta de trabalho, sem registrar")
    args = parser.parse_args(argv)
    if args.importar:
        try:
            license = meme_library.check_license(args.licenca, author="importação")
        except meme_library.MemeLibraryError as exc:
            print(exc)
            return 2
        imported = import_folder(Path(args.importar), license=license,
                                 tags=[t.strip() for t in args.etiquetas.split(",") if t.strip()])
        for row in imported.done:
            print(f"{'atualizado' if row.updated else 'importado'}: {row.file} -> {row.item_id} ({row.shape})")
        for row in imported.skipped:
            print(f"fora: {row.file}: {row.reason}")
        for note in imported.notes:
            print(note)
        return 0 if imported.done or not imported.skipped else 1
    chosen = [e.strip() for e in args.emocoes.split(",") if e.strip()] or None
    report = generate_pack(chosen, args.por_emocao, vision=args.visao, register=not args.so_montar)
    for reaction_id, items in report.by_reaction().items():
        for staged in items:
            print(f"{reaction_id}: {staged.item_id or staged.sticker} ({staged.photo.page_url})")
    for photo_id, why in report.skipped:
        print(f"fora: {photo_id}: {why}")
    for note in report.notes:
        print(note)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
