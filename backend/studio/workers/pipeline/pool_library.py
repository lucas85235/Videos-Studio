"""Meus vídeos no acervo do projeto: os trechos da biblioteca do usuário (`media/own_videos`) que a coleta oferece.

Entram os vídeos do canal do projeto e os de todos os canais que o usuário deixou a IA usar nas cenas, como trechos de
material próprio (`own`). A biblioteca é do canal, não do projeto: pode ter horas de gameplay que não têm nada a ver com
este vídeo. Por isso, o que os arquivos do projeto (`uploads/<projeto>/acervo`) não precisam:

- teto e rodízio (`LIBRARY_MAX`, `LIBRARY_PER_VIDEO`): todo vídeo tem a sua vez, e nenhum toma o lugar dos outros;
- faixa própria no corte do acervo (`media_pool._select`): nunca tira o lugar do material do projeto, do oficial nem da
  captura; quem cede é o fim da fila do banco e da foto livre;
- os trechos mudam de projeto para projeto (pela semente do projeto, fugindo dos que o canal usou há pouco), para os
  vídeos do canal não mostrarem sempre os mesmos segundos, mas ficam os mesmos dentro do projeto;
- só entram sozinhos (gancho, reserva, preenchimento de cartão) na cena que fala deles (`media_pool.auto_fits`). O que o
  storyboard escolhe pela descrição vale como está.
"""

from __future__ import annotations

import logging
import random
import re
import subprocess
from typing import TYPE_CHECKING, Any

from studio.config import get_settings
from studio.core.project.document import MediaRef
from studio.media import clips, own_videos, real_media
from studio.media.ffmpeg import FFmpegError

if TYPE_CHECKING:
    from studio.core.styles.schema import StyleSpec
    from studio.workers.pipeline.media_pool import _Ctx

log = logging.getLogger(__name__)

TOPIC = "Meus vídeos"
"""Grupo do trecho que não fala de nenhum tópico do roteiro."""
LIBRARY_MAX = 48
"""Trechos da biblioteca por projeto: um quinto do acervo (`media_pool.MAX_ITEMS`, 240). Com planos de ~4 s são mais de
3 minutos de gameplay sem repetir, e cada trecho ainda pode aparecer duas vezes (`sources.ITEM_MAX_USES`): cobre um vídeo
longo. Somado aos 180 lugares reservados do material do projeto, do oficial e da captura dá 228: mesmo com tudo cheio, a
biblioteca não tira nenhum deles e ainda sobram 12 lugares para banco e foto livre (192 quando os reservados não enchem)."""
LIBRARY_PER_VIDEO = 6
"""Trechos por vídeo: um gameplay de 2 horas não vale mais lugares que um clipe de meio minuto (24 s em 6 planos). A
partir de 8 vídeos o total já bate em `LIBRARY_MAX` e o rodízio divide por igual: 19 vídeos dão 2 ou 3 trechos de cada,
48 ou mais dão 1."""
TAGS_MAX = 24
_WORD = re.compile(r"[^\W_]+")


def quota(available: list[int], kept: list[int] | None = None, *, total: int = LIBRARY_MAX,
          each: int = LIBRARY_PER_VIDEO) -> list[int]:
    """Quantos trechos cada vídeo leva, em rodízio: a cada volta, mais um de cada vídeo que ainda tem trecho, até
    `each` por vídeo e `total` ao todo. Os que o projeto já usa (`kept`) vêm antes e contam no total. Os primeiros da
    lista ficam com a sobra."""
    take = list(kept or [0] * len(available))
    left = total - sum(take)
    moved = True
    while left > 0 and moved:
        moved = False
        for i, count in enumerate(available):
            if left > 0 and take[i] < min(count, each):
                take[i] += 1
                left -= 1
                moved = True
    return take


def choose(ids: list[str], count: int, seed: str, *, keep: set[str], previous: set[str], used: set[str]) -> list[int]:
    """Os índices de `count` trechos do vídeo, um por pedaço dele (do começo ao fim, nunca só a abertura). Primeiro os
    que uma cena do projeto já cita (`keep`: esses ficam mesmo além da conta); em cada pedaço, os que o acervo do
    projeto já tinha, depois os que o canal não usou há pouco (`used`), e o sorteio pela semente."""
    kept = [i for i, sid in enumerate(ids) if sid in keep]
    rest = [i for i, sid in enumerate(ids) if sid not in keep]
    want = min(max(0, count - len(kept)), len(rest))
    rng = random.Random(seed)
    out = list(kept)
    for k in range(want):
        piece = rest[k * len(rest) // want:(k + 1) * len(rest) // want]
        same = [i for i in piece if ids[i] in previous]
        fresh = [i for i in piece if ids[i] not in used]
        out.append(rng.choice(same or fresh or piece))
    return sorted(out)


def _words(*texts: str) -> list[str]:
    """As palavras de conteúdo dos textos, na ordem, sem repetir."""
    from studio.workers.pipeline.media_pool import content_terms

    found = (word for text in texts for word in _WORD.findall(text) if content_terms(word))
    return list(dict.fromkeys(found))


def tags_of(video: own_videos.OwnVideo, material: str = "") -> list[str]:
    """As etiquetas do trecho: as do usuário e as palavras do título e da nota. São elas que dizem se a cena fala do
    vídeo (`media_pool.library_fits`) e que o planejador de edição compara com a fala."""
    out: dict[str, str] = {}
    for tag in (*video.tags, *_words(video.title, video.note), material):
        if tag:
            out.setdefault(tag.lower(), tag)
    return list(out.values())[:TAGS_MAX]


def desc_of(video: own_videos.OwnVideo, shot: clips.ClipShot, index: int, total: int) -> str:
    """A descrição do trecho para o storyboard: o título e a posição, o que a visão viu no plano e a nota do usuário.
    A posição é "(3/24)" e não "plano 3, 0:42": a palavra "plano" e os segundos casariam com a fala por acaso."""
    seen = "" if shot.desc == clips.plain_desc("", shot.k, shot.a) else shot.desc
    note = " ".join(video.note.split())
    return " · ".join(p for p in (f"{video.title[:70]} ({index}/{total})", seen, note) if p)[:300]


def _ranked(ctx: _Ctx) -> list[own_videos.OwnVideo]:
    """Os vídeos que a IA pode usar, na ordem da vez: o que fala de um tópico do roteiro, depois os do próprio canal e
    os mais novos."""
    from studio.workers.pipeline.media_pool import _topic_for

    videos = [v for v in own_videos.list_videos(ctx.doc.channel_id) if v.use_in_scenes and v.dur > 0]
    for video in [v for v in videos if own_videos.breaks_url(v.file)]:  # estava aberto quando a lista tentou renomear
        ctx.notes.append(f"O vídeo “{video.title}” dos Meus vídeos ficou de fora: tire o # e o % do nome do arquivo.")
        videos.remove(video)
    return sorted(videos, key=lambda v: (not _topic_for([v.title, v.note, *v.tags], ctx.topics, ""),
                                         v.collection == own_videos.GENERAL))


def _with_shots(ctx: _Ctx) -> list[tuple[own_videos.OwnVideo, list[clips.ClipShot], list[str]]]:
    """Os vídeos da vez com os planos e a origem (`source_id`) de cada plano, até `LIBRARY_MAX` vídeos (cada um dá pelo
    menos um trecho: os seguintes não teriam lugar). A coleta rápida só usa a análise pronta."""
    from studio.workers.pipeline import media_pool

    videos = _ranked(ctx)
    keys = own_videos.keys_of(videos)
    found: list[tuple[own_videos.OwnVideo, list[clips.ClipShot], list[str]]] = []
    seen: set[str] = set()
    for video in videos:
        if ctx.cancelled() or len(found) >= LIBRARY_MAX:
            break
        key = keys[video.path]
        if not key or key in seen:
            continue  # o mesmo vídeo no canal e no geral
        seen.add(key)
        if not ctx.full and not clips.has_analysis(key, max_clip_s=ctx.max_clip_s):
            ctx.unanalyzed += 1
            continue
        try:
            shots = media_pool._analyze(ctx, get_settings().data_dir / video.path, own_videos.ANALYSIS_LABEL)
        except clips.ClipCancelled:
            break
        except (clips.ClipError, FFmpegError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
            log.warning("meus vídeos: %s não entrou no acervo: %s", video.path, exc)
            ctx.notes.append(f"O vídeo “{video.title}” dos Meus vídeos não deu para cortar em planos.")
            continue
        if shots:
            ids = [media_pool.clip_source_id(own_videos.SOURCE_PREFIX, key, s.a, s.dur) for s in shots]
            found.append((video, shots, ids))
    return found


def collect(ctx: _Ctx) -> list[dict[str, Any]]:
    """Os trechos da biblioteca para o acervo do projeto. O vídeo novo é cortado em planos pelo job `video_library`,
    quando entra na biblioteca; a coleta completa corta o que faltar. Vídeo que não abre vira aviso."""
    from studio.workers.pipeline import media_pool

    found = _with_shots(ctx)
    if not found:
        return []
    cited = set(media_pool._scene_pool_ids(ctx.doc))
    keep = {item.source_id for item in ctx.previous.items if item.id in cited}
    previous = {item.source_id for item in ctx.previous.items}
    try:
        used = ctx.marks()[1]
    except Exception as exc:  # noqa: BLE001 - sem o histórico do canal, o sorteio é só pela semente
        log.warning("histórico do canal ilegível: %s", exc)
        used = set()
    counts = quota([len(shots) for _v, shots, _ids in found],
                   [sum(1 for sid in ids if sid in keep) for _v, _shots, ids in found])
    out: list[dict[str, Any]] = []
    for (video, shots, ids), count in zip(found, counts, strict=True):
        topic = media_pool._topic_for([video.title, video.note, *video.tags], ctx.topics, TOPIC)
        for i in choose(ids, count, f"{ctx.doc.id}:{video.file}", keep=keep, previous=previous, used=used):
            shot = shots[i]
            # `path` é o da biblioteca, não o `shot.src` (vazio quando a pasta do canal é uma junção para outro disco).
            out.append({"tier": "own", "media": "clip", "desc": desc_of(video, shot, i + 1, len(shots)),
                        "path": video.path, "poster": shot.poster, "start_s": shot.a, "dur_s": shot.dur,
                        "w": shot.width, "h": shot.height, "source_id": ids[i], "topic": topic,
                        "tags": tags_of(video, shot.material)})
    return out


def scene_media(video: own_videos.OwnVideo, project_id: str, style: StyleSpec, start_s: float,
                dur_s: float | None) -> MediaRef:
    """O trecho escolhido à mão como a mídia pronta da cena: o proxy mudo (no tamanho e fps do estilo) e o pôster na
    pasta do projeto, com o último quadro parado se a cena durar mais. O trecho é o pedido, dentro do arquivo
    (`own_videos.clip_span`). A cena não depende mais da biblioteca: apagar ou mudar o vídeo de canal não mexe nela."""
    from studio.workers.pipeline.media_pool import clip_source_id

    src = own_videos.resolve(video.path)
    start, dur = own_videos.clip_span(video.dur, start_s, dur_s)
    rel = clips.proxy_for_project(src, start, dur, project_id, width=style.format.width, height=style.format.height,
                                  fps=style.format.fps, src_w=video.w, src_h=video.h)
    proxy = get_settings().data_dir / rel
    poster = clips.make_poster(proxy, min(dur / 2, 1.0), proxy.with_suffix(".jpg"))
    stored = real_media.store_image(poster.read_bytes(), project_id)
    origin = clip_source_id(own_videos.SOURCE_PREFIX, own_videos.key_of(video), start, dur)
    return MediaRef(kind="clip", source="library", asset=stored.rel, video=rel, start_s=0.0, dur_s=dur, hold=True,
                    mute=True, width=stored.width, height=stored.height, title=video.title, tier="own",
                    candidate_id=origin)
