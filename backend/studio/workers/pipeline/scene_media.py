"""Material real para as cenas que o pedido (ou o "Ajustar tudo") quer preencher: acha, mostra à IA e distribui.

1. `collect`: para cada assunto, o material que existe. Jogo: imagens e trailers oficiais das lojas (`media/game_media`,
   GOG e Steam, sem chave). Pessoa, lugar, objeto e o resto: fotos livres (`media_search`) e, quando isso não basta, a
   arte oficial e a imprensa (`media_find`, uma chamada do Claude com busca web). Também o que o acervo do projeto já
   tem de próprio, oficial e captura. Tudo entra no `pool.json` (o usuário vê e arrasta na Timeline).
2. `look`: a IA olha folhas com as miniaturas numeradas e diz, por cena, quais combinam com a fala e quais não servem
   (tela de título, logo, menu, outro assunto). Sem visão, a distribuição segue sem preferência.
3. `distribute`: cada cena leva um item que ainda não apareceu; o que se repete fica longe da outra vez.
4. `attach`: baixa ou corta o escolhido; o que não abre cede o lugar ao próximo.
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from studio.config import get_settings
from studio.core.project.document import MediaRef, ProjectDoc
from studio.core.project.pool import Pool, PoolItem, load_pool, save_pool
from studio.core.styles.schema import StyleSpec
from studio.media import clips, game_media
from studio.media.ffmpeg import FFmpegError
from studio.workers.pipeline import media_find, media_pool

log = logging.getLogger(__name__)

GAME, OTHER = "game", "other"
SUBJECT_KINDS = ("game", "person", "place", "product", "event", "film", "other")
STOCK_KINDS = frozenset({"place", "other"})
MAX_SUBJECTS = 4
GAMES_PER_SUBJECT = 2
GAME_MIN_SCORE = 0.6
"""Nota mínima do jogo achado na loja. Abaixo disto é outro jogo da série (pedido: Diablo de 1996; achado: Diablo IV)."""
GAME_OTHER_YEAR = 0.46
"""Nota mínima quando nada chega à de cima: o mesmo título em outro ano (a versão de PC, o remaster)."""
IMAGES_PER_GAME = 16
VIDEOS_PER_GAME = 2
SHOTS_PER_VIDEO = 18
FREE_PER_SUBJECT = 8
ENOUGH = 6
"""Com tantos candidatos o assunto não precisa da busca web (1 a 3 minutos e cota do plano)."""
MAX_CANDIDATES = 60
SAME_MAX = 2
"""Quantos quadros quase iguais (a mesma tomada cortada em vários planos) ficam na lista."""
PER_SHEET = 30
COLS = 5
CELL = (256, 144)
BAR = 22
REPEAT_GAP_S = 12.0
MAX_TRIES = 4
PREFIX = "game"
"""Prefixo do `source_id` do material de loja (`game:gog-1412601690:<arquivo>`)."""


@dataclass(frozen=True)
class Subject:
    """Um assunto que a fala cita e que precisa aparecer: o jogo, a pessoa, o lugar."""

    id: str
    name: str
    kind: str = OTHER
    year: int | None = None
    search: str = ""


@dataclass(frozen=True)
class Want:
    """Uma cena a preencher."""

    scene_id: str
    n: int
    start: float
    seconds: float
    text: str
    subject: str = ""
    prefer: str = "any"
    look_for: str = ""
    keep_card: bool = False


@dataclass
class Cand:
    """Um item do acervo como candidato, com a miniatura que a IA olha."""

    n: int
    item: PoolItem
    thumb: Path
    subject: str = ""
    media: MediaRef | None = None
    """Já baixado para a pasta do projeto (o item sem arquivo local precisa baixar para ter miniatura)."""

    @property
    def video(self) -> bool:
        return self.item.media == "clip"


@dataclass
class Found:
    pool: Pool
    cands: list[Cand] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


Say = Callable[[float, str], None]


def _abs(rel: str | None) -> Path | None:
    path = get_settings().data_dir / rel if rel else None
    return path if path is not None and path.is_file() else None


# --------------------------------------------------------------------------------------------
# Coleta
# --------------------------------------------------------------------------------------------


def game_items(subject: Subject, style: StyleSpec, notes: list[str], *, http: Any = None, runner: Any = None,
               say: Say | None = None, cancelled: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
    """As imagens e os planos dos trailers oficiais do jogo, como itens do acervo. Nada achado: lista vazia e o motivo
    em `notes`. Um arquivo que não baixa não derruba os outros."""
    stop = cancelled or (lambda: False)
    tell = say or (lambda f, m: None)
    try:
        found = game_media.search(subject.name, year=subject.year, http=http)
    except game_media.GameMediaError as exc:
        notes.append(f"As lojas de jogos não responderam sobre {subject.name}: {exc}")
        return []
    games = [g for g in found if g.score >= GAME_MIN_SCORE]
    if not games and subject.year is not None:
        games = [g for g in found if g.score >= GAME_OTHER_YEAR][:1]
        notes += [f"Nas lojas, {g.title} é de {g.year}, e o do vídeo é de {subject.year}: usei o material de lá."
                  for g in games]
    if not games:
        notes.append(f"Não achei {subject.name} nas lojas de jogos (GOG e Steam).")
        return []
    out: list[dict[str, Any]] = []
    for game in games[:GAMES_PER_SUBJECT]:
        if stop():
            break
        tell(0.0, f"Baixando imagens de {game.title}")
        try:
            media = game_media.listing(game, http=http)
        except game_media.GameMediaError as exc:
            notes.append(f"{game.title}: {exc}")
            continue
        base = {"tier": "official", "page_url": game.page_url, "credit": game.credit or game.title, "editorial": True,
                "topic": subject.name}

        def save(image: game_media.GameImage, game: game_media.Game = game) -> Path | None:
            if stop():
                return None
            try:
                return game_media.save_image(game, image, http=http)
            except (game_media.GameMediaError, OSError) as exc:
                log.info("imagem de %s não baixou: %s", game.title, exc)
                return None

        images = media.images[:IMAGES_PER_GAME]
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="loja") as workers:
            paths = list(workers.map(save, images))
        for i, path in enumerate(paths, 1):
            rel = clips.rel_or_none(path) if path is not None else None
            if path is None or rel is None:
                continue
            with Image.open(path) as im:
                width, height = im.size
            out.append({**base, "media": "image", "desc": f"{game.title}: imagem oficial {i}", "path": rel,
                        "url": images[i - 1].url, "w": width, "h": height,
                        "source_id": f"{PREFIX}:{game.store}-{game.id}:{path.stem}"})
        for video in media.videos[:VIDEOS_PER_GAME]:
            if stop():
                break
            tell(0.0, f"Baixando vídeo de {game.title}")
            try:
                source = game_media.save_video(game, video, http=http, runner=runner, cancelled=cancelled)
                shots = clips.analyze(source.path, max_clip_s=float(style.art.sources.official_max_clip_s),
                                      label=source.title, max_shots=SHOTS_PER_VIDEO, cancelled=cancelled, see=False)
            except (game_media.GameMediaError, clips.ClipError, FFmpegError, OSError) as exc:
                notes.append(f"O vídeo “{video.title}” de {game.title} não entrou: {exc}")
                continue
            out += [{**i, "page_url": game.page_url} for i in media_pool._clip_items(
                shots or [], tier="official", prefix=PREFIX, key=clips.link_key(video.url), url=video.url,
                credit=game.credit or game.title, editorial=True, topic=subject.name)]
    return out


def free_items(subject: Subject, orientation: str, *, http: Any = None) -> list[dict[str, Any]]:
    """Fotos livres do assunto (Commons, Openverse, Pexels)."""
    from studio.providers import media_search

    query = " ".join((subject.search or subject.name).split())[:120]
    if not query or (get_settings().offline and http is None):
        return []
    try:
        result = media_search.search(query, orientation=orientation, http=http)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001 - a busca é só uma das fontes
        log.info("busca de fotos livres de %r falhou: %s", query, exc)
        return []
    out = []
    for c in result.candidates:
        item = {"tier": "stock" if c.source == "pexels" else "free", "media": "image", "desc": c.title,
                "url": c.download_url, "page_url": c.page_url, "w": c.width, "h": c.height, "license": c.license,
                "credit": c.credit, "source_id": c.id, "topic": subject.name}
        if not c.warning and not media_pool.is_mockup(item) and not media_pool.is_synthetic(item):
            out.append(item)
    return out[:FREE_PER_SUBJECT]


def official_items(doc: ProjectDoc, subjects: Sequence[Subject], *, job_id: str | None, notes: list[str],
                   http: Any = None) -> list[dict[str, Any]]:
    """Arte oficial e imprensa dos assuntos, numa chamada só do Claude com busca web."""
    topics = [(s.id, s.name, s.search or s.name) for s in subjects]
    if not topics or not media_find.web_available():
        return []
    try:
        found = media_find.find_for_topics(doc, topics, project_id=doc.id, job_id=job_id, http=http)
    except Exception as exc:  # noqa: BLE001 - sem a busca, ficam as outras fontes
        log.warning("busca de arte oficial falhou: %s", exc)
        notes.append("A busca de arte oficial na web não rodou agora.")
        return []
    names = {s.id: s.name for s in subjects}
    return [{"tier": "capture" if f.kind == "news" else "official", "media": "image", "desc": f.title or names[tid],
             "url": f.image, "page_url": f.page_url, "w": f.width, "h": f.height, "credit": f.outlet,
             "editorial": True, "source_id": f"found:{f.image}", "topic": names[tid]}
            for tid, items in found.items() if tid in names for f in items]


def merge(doc: ProjectDoc, raw: list[dict[str, Any]]) -> Pool:
    """O acervo gravado do projeto com os itens novos no fim (o que já estava fica como está, com o mesmo id)."""
    try:
        previous = load_pool(doc.id)
    except ValueError:
        previous = Pool()
    known = {i.source_id for i in previous.items}
    fresh: list[dict[str, Any]] = []
    for item in raw:
        if item["source_id"] in known:
            continue
        known.add(item["source_id"])
        fresh.append({**item, "dhash": media_pool._hash_local(item), "score": media_pool.base_score(item)})
    if not fresh:
        return previous
    registry, next_id = media_pool._assign_ids(fresh, previous, doc)
    added: list[PoolItem] = []
    for item in fresh:
        try:
            added.append(PoolItem.model_validate(item))
        except ValueError as exc:
            log.warning("item do acervo descartado (%s): %s", item.get("source_id"), exc)
    pool = previous.model_copy(update={"items": [*previous.items, *added], "ids": registry, "next_id": next_id,
                                       "gathered_at": datetime.now(UTC).isoformat(timespec="seconds")})
    save_pool(doc.id, pool)
    return pool


def _uses(doc: ProjectDoc) -> dict[str, int]:
    out: dict[str, int] = {}
    for pid in media_pool._scene_pool_ids(doc):
        out[pid] = out.get(pid, 0) + 1
    return out


def _thumbs(doc: ProjectDoc, style: StyleSpec, items: list[tuple[PoolItem, str]], *, http: Any = None,
            cancelled: Callable[[], bool] | None = None) -> list[Cand]:
    """Cada item com a miniatura: a do arquivo local (imagem ou pôster) ou, no que só tem endereço, baixando agora."""
    stop = cancelled or (lambda: False)

    def one(pair: tuple[PoolItem, str]) -> Cand | None:
        item, subject = pair
        local = _abs(item.poster) if item.media == "clip" else _abs(item.path)
        if local is not None:
            return Cand(0, item, local, subject)
        if stop() or item.media == "clip":
            return None
        try:
            media = media_pool.materialize(item, doc, style, http=http)
            media_pool.refuse_empty_screen(item, media, media_pool._frame_of(style))
        except Exception as exc:  # noqa: BLE001 - o candidato que não baixa sai da lista
            log.info("candidato %s não baixou: %s", item.source_id, exc)
            return None
        shown = _abs(media.asset)
        return Cand(0, item, shown, subject, media) if shown is not None else None

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="miniatura") as workers:
        found = [c for c in workers.map(one, items) if c is not None]
    for n, cand in enumerate(found, 1):
        cand.n = n
    return found


def _balanced(items: list[tuple[PoolItem, str]], limit: int) -> list[tuple[PoolItem, str]]:
    """Até `limit` itens, em rodízio por assunto e por tipo (vídeo e imagem): nenhum assunto some da lista."""
    groups: dict[tuple[str, str], list[tuple[PoolItem, str]]] = {}
    for item, subject in items:
        groups.setdefault((subject, item.media), []).append((item, subject))
    out: list[tuple[PoolItem, str]] = []
    queues = list(groups.values())
    while queues and len(out) < limit:
        for queue in list(queues):
            if len(out) < limit:
                out.append(queue.pop(0))
            if not queue:
                queues.remove(queue)
    return out


def unlike(items: list[tuple[PoolItem, str]], keep: int = SAME_MAX) -> list[tuple[PoolItem, str]]:
    """Os itens sem a repetição da mesma tomada: o trailer parado numa imagem vira dez planos iguais, e o vídeo mostraria
    a mesma coisa em dez cenas."""
    from studio.media import novelty

    kept: list[tuple[PoolItem, str]] = []
    for item, subject in items:
        same = sum(1 for other, _s in kept if item.dhash and other.dhash and other.media == item.media
                   and novelty.similar(item.dhash, other.dhash))
        if same < keep:
            kept.append((item, subject))
    return kept


def collect(doc: ProjectDoc, style: StyleSpec, subjects: Sequence[Subject], *, need: int = 0,
            job_id: str | None = None, say: Say | None = None, cancelled: Callable[[], bool] | None = None,
            http: Any = None, runner: Any = None) -> Found:
    """O material de cada assunto, já no acervo do projeto, com as miniaturas para a IA escolher. `need`: quantas cenas
    vão ser preenchidas. A busca web (a parte cara: 1 a 3 minutos e dezenas de milhares de tokens do plano) só roda
    quando o que já apareceu não dá para elas."""
    tell = say or (lambda f, m: None)
    stop = cancelled or (lambda: False)
    fmt = style.format
    orientation = "portrait" if fmt.height > fmt.width else "landscape" if fmt.width > fmt.height else "square"
    notes: list[str] = []
    raw: list[dict[str, Any]] = []
    owner: dict[str, str] = {}

    def add(subject: Subject, items: list[dict[str, Any]]) -> None:
        for item in items:
            owner.setdefault(str(item["source_id"]), subject.id)
        raw.extend(items)

    poor: list[Subject] = []
    for i, subject in enumerate(subjects[:MAX_SUBJECTS]):
        if stop():
            break
        f = 0.8 * i / max(1, len(subjects))
        tell(f, f"Procurando imagens de {subject.name}")
        got: list[dict[str, Any]] = []
        if subject.kind == GAME:
            got = game_items(subject, style, notes, http=http, runner=runner, cancelled=cancelled,
                             say=lambda _f, m, f=f: tell(f, m))
        if len(got) < ENOUGH:
            # Banco de imagens não tem o jogo, a pessoa nem o filme: só serve para lugar e coisa.
            got += [i for i in free_items(subject, orientation, http=http)
                    if i["tier"] != "stock" or subject.kind in STOCK_KINDS]
        add(subject, got)
        if sum(1 for g in got if g["tier"] != "stock") < ENOUGH:
            poor.append(subject)
    real = len({str(i["source_id"]) for i in raw if i["tier"] != "stock"})
    if poor and real < max(ENOUGH, need) and not stop():
        tell(0.8, "Procurando arte oficial e imprensa")
        names = {s.name: s for s in poor}
        for item in official_items(doc, poor, job_id=job_id, notes=notes, http=http):
            add(names[item["topic"]], [item])
    pool = merge(doc, raw)
    uses = _uses(doc)
    chosen: list[tuple[PoolItem, str]] = []
    for item in pool.items:
        if item.source_id in owner:
            chosen.append((item, owner[item.source_id]))
        elif item.tier in ("own", "official", "capture") and uses.get(item.id, 0) < 2:
            chosen.append((item, ""))  # o que o projeto já tinha de real também serve
    tell(0.9, "Preparando as miniaturas")
    listed = _balanced(unlike(chosen), MAX_CANDIDATES)
    return Found(pool, _thumbs(doc, style, listed, http=http, cancelled=cancelled), notes)


# --------------------------------------------------------------------------------------------
# A IA olha
# --------------------------------------------------------------------------------------------


def _font() -> Any:
    for path in ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/consolab.ttf"):
        try:
            return ImageFont.truetype(path, 17)
        except OSError:
            continue
    return ImageFont.load_default(size=17)


def sheets(cands: Sequence[Cand], folder: Path) -> list[Path]:
    """Folhas de miniaturas numeradas (30 por folha, 5 colunas): o número e o tipo embaixo de cada uma."""
    font = _font()
    cw, ch = CELL
    out: list[Path] = []
    for s in range(0, len(cands), PER_SHEET):
        part = cands[s:s + PER_SHEET]
        rows = (len(part) + COLS - 1) // COLS
        sheet = Image.new("RGB", (COLS * cw, rows * (ch + BAR)), (18, 18, 22))
        draw = ImageDraw.Draw(sheet)
        for i, cand in enumerate(part):
            x, y = (i % COLS) * cw, (i // COLS) * (ch + BAR)
            try:
                with Image.open(cand.thumb) as im:
                    thumb = im.convert("RGB")
                    thumb.thumbnail((cw - 4, ch - 2))
                    sheet.paste(thumb, (x + (cw - thumb.width) // 2, y + (ch - thumb.height) // 2))
            except OSError as exc:
                log.info("miniatura %s ilegível: %s", cand.thumb, exc)
            kind = f"vídeo {cand.item.dur_s:.0f}s" if cand.video and cand.item.dur_s else "vídeo" if cand.video else "imagem"
            draw.text((x + 6, y + ch + 1), f"{cand.n} · {kind}", fill=(255, 230, 80), font=font)
        path = folder / f"folha{s // PER_SHEET + 1:02d}.jpg"
        sheet.save(path, "JPEG", quality=84)
        out.append(path)
    return out


LOOK_SYSTEM = """Você escolhe as imagens de um vídeo narrado sem rosto. As imagens anexadas são folhas com miniaturas
numeradas (o número está embaixo de cada uma, com o tipo: imagem ou vídeo). Leia cada folha com a ferramenta Read.

Para cada cena da lista, devolva em `picks` até 5 números, do que mais combina com a fala para o que menos combina:
- a imagem mostra o que a fala diz (a ação, o lugar, a pessoa, o objeto) ou, sem nada tão exato, o assunto da cena;
- cada cena com números diferentes das vizinhas: o vídeo não pode repetir a mesma imagem em seguida;
- no gancho (cena 1), a imagem mais forte e mais clara;
- vídeo quando há ação na fala; imagem parada quando a fala é sobre um lugar, uma pessoa ou um objeto.

Em `drop`, os números que não servem para cena nenhuma: tela de título, logo, texto grande, créditos, menu de opções,
quadro quase preto ou borrado, o que é claramente de outro assunto, pessoa ou jogo que o vídeo não cita. Nenhum deles
pode estar em `picks`, nem como fundo de um cartão: letra atrás de letra não se lê. Com poucas opções, repita uma imagem
boa longe da primeira vez em vez de usar uma dessas.
Não descreva as imagens. Não invente números."""

LOOK_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["drop", "scenes"],
    "properties": {
        "drop": {"type": "array", "items": {"type": "integer"}},
        "scenes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["scene", "picks"],
            "properties": {"scene": {"type": "integer"}, "picks": {"type": "array", "items": {"type": "integer"}}}}},
    },
}


def look_prompt(doc: ProjectDoc, wants: Sequence[Want], cands: Sequence[Cand], names: Sequence[str],
                subjects: Sequence[Subject]) -> str:
    by_id = {s.id: s.name for s in subjects}
    groups: dict[str, list[int]] = {}
    for c in cands:
        groups.setdefault(by_id.get(c.subject, "já no acervo"), []).append(c.n)
    lines = [f"Vídeo: {doc.title}", f"Tema: {doc.topic or doc.title}", "",
             "Folhas (na pasta atual): " + ", ".join(names), "De onde veio cada número:"]
    lines += [f"- {name}: {', '.join(str(n) for n in nums)}" for name, nums in groups.items()]
    lines += ["", "Cenas a preencher (número · segundos · assunto · fala · o que procurar):"]
    for w in wants:
        subject = by_id.get(w.subject, "-")
        lines.append(f"{w.n} · {w.seconds:.1f}s · {subject} · “{w.text}”" + (f" · {w.look_for}" if w.look_for else ""))
    return "\n".join(lines)


def look(doc: ProjectDoc, wants: Sequence[Want], cands: Sequence[Cand], subjects: Sequence[Subject], *,
         job_id: str | None = None, notes: list[str] | None = None) -> tuple[dict[str, list[int]], set[int]]:
    """As preferências da IA por cena (`{cena: [números]}`) e os números que não servem. Sem visão (offline, limite do
    plano, falha): nada, e a distribuição segue sem preferência."""
    if not wants or not cands or get_settings().offline:
        return {}, set()
    from studio.providers import registry
    from studio.providers.llm import VISION_TASK

    with tempfile.TemporaryDirectory(prefix="vs-folhas-") as tmp:
        files = sheets(cands, Path(tmp))
        names = [f.name for f in files]
        context = {"images": [str(f) for f in files], "names": names}
        try:
            result, _provider, _ = registry.run_chain(
                "llm", ["claude_code"],
                lambda llm: llm.complete_json(task=VISION_TASK, system=LOOK_SYSTEM,
                                              prompt=look_prompt(doc, wants, cands, names, subjects),
                                              schema=LOOK_SCHEMA, context=context),
                usage_of=lambda r: (r.usage.units, r.usage.unit_name, r.usage.cost_usd),
                project_id=doc.id, job_id=job_id)
        except Exception as exc:  # noqa: BLE001 - sem visão, a distribuição é por ordem
            log.warning("a IA não olhou as imagens: %s", exc)
            if notes is not None:
                notes.append("A IA não conseguiu olhar as imagens agora: distribuí sem comparar com a fala.")
            return {}, set()
    return parse_look(result.data, wants, {c.n for c in cands})


def parse_look(data: Any, wants: Sequence[Want], numbers: set[int]) -> tuple[dict[str, list[int]], set[int]]:
    """A resposta conferida: só números e cenas que existem. Se a IA recusou quase tudo, a recusa não vale (a tela
    ficaria vazia por causa de um critério duro demais)."""
    data = data if isinstance(data, dict) else {}
    drop = {n for n in data.get("drop") or [] if isinstance(n, int) and n in numbers}
    by_n = {w.n: w.scene_id for w in wants}
    picks: dict[str, list[int]] = {}
    for entry in data.get("scenes") or []:
        if not isinstance(entry, dict) or entry.get("scene") not in by_n:
            continue
        nums = [n for n in entry.get("picks") or [] if isinstance(n, int) and n in numbers]
        picks[by_n[entry["scene"]]] = list(dict.fromkeys(nums))[:5]
    chosen = {n for nums in picks.values() for n in nums}
    drop -= chosen  # o que ela escolheu para uma cena não pode estar recusado
    if len(numbers - drop) < max(1, len(numbers) // 6):
        drop = set()
    return picks, drop


# --------------------------------------------------------------------------------------------
# Distribuição e anexo
# --------------------------------------------------------------------------------------------


def ranking(want: Want, cands: Sequence[Cand], picks: dict[str, list[int]], drop: set[int],
            used: dict[int, list[float]]) -> list[Cand]:
    """Os candidatos da cena, do melhor ao pior: o que ainda não apareceu, o que a IA escolheu para ela, o do assunto
    dela, o tipo pedido e, no vídeo, o trecho que cobre a cena. O que já apareceu só volta longe da outra vez."""
    order = {n: i for i, n in enumerate(picks.get(want.scene_id, []))}
    alive = [c for c in cands if c.n not in drop]
    mine = [c for c in alive if c.subject == want.subject] if want.subject else []
    others = [c for c in alive if c not in mine]

    def cost(c: Cand) -> tuple[Any, ...]:
        times = used.get(c.n, [])
        near = any(abs(want.start - t) < REPEAT_GAP_S for t in times)
        wrong = (want.prefer == "video" and not c.video) or (want.prefer == "image" and c.video)
        short = max(0.0, want.seconds - float(c.item.dur_s or 0.0)) if c.video else 0.0
        return (near, len(times), c.n not in order, order.get(c.n, 0), wrong, round(short, 1), c.n)

    # Sem material do assunto da cena, vale o resto (o assunto principal do vídeo vem primeiro na lista).
    return sorted(mine, key=cost) + sorted(others, key=cost) if mine and not all(
        any(abs(want.start - t) < REPEAT_GAP_S for t in used.get(c.n, [])) for c in mine) else sorted(alive, key=cost)


def distribute(wants: Sequence[Want], cands: Sequence[Cand], picks: dict[str, list[int]], drop: set[int]
               ) -> dict[str, list[Cand]]:
    """Por cena, os candidatos em ordem (o primeiro é o dela, os seguintes a reserva)."""
    used: dict[int, list[float]] = {}
    out: dict[str, list[Cand]] = {}
    for want in sorted(wants, key=lambda w: w.start):
        ranked = ranking(want, cands, picks, drop, used)
        if not ranked:
            continue
        out[want.scene_id] = ranked[:MAX_TRIES]
        used.setdefault(ranked[0].n, []).append(want.start)
    return out


def attach(doc: ProjectDoc, style: StyleSpec, plan: dict[str, list[Cand]], *, http: Any = None,
           cancelled: Callable[[], bool] | None = None, say: Say | None = None) -> dict[str, MediaRef]:
    """A mídia pronta de cada cena (baixada ou cortada na pasta do projeto). O que não abre cede ao próximo."""
    stop = cancelled or (lambda: False)
    tell = say or (lambda f, m: None)
    done = 0

    def one(entry: tuple[str, list[Cand]]) -> tuple[str, MediaRef | None]:
        nonlocal done
        scene_id, options = entry
        for cand in options:
            if stop():
                break
            try:
                media = cand.media or media_pool.materialize(cand.item, doc, style, http=http)
            except Exception as exc:  # noqa: BLE001 - tenta o próximo candidato
                log.info("%s não anexou: %s", cand.item.source_id, exc)
                continue
            done += 1
            tell(done / max(1, len(plan)), f"Preparando {done} de {len(plan)} cenas")
            return scene_id, media.model_copy(deep=True)
        return scene_id, None

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="anexo") as workers:
        found = list(workers.map(one, plan.items()))
    return {sid: media for sid, media in found if media is not None}
