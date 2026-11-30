"""Anexo automático da mídia real achada na internet (QA dos testadores, 26/11).

A busca já rodava sozinha no fim do storyboard (arte oficial e notícias pelo `media_find`, fotos livres pela pré-busca
do Commons/Openverse/Pexels), mas só guardava os achados na sugestão da cena: anexar pedia o botão "Usar as primeiras"
ou a escolha cena a cena ("o app não pesquisa imagens na internet automaticamente, tudo manual"). Aqui o servidor
anexa sozinho, na cena destravada e ainda sem mídia:

- arte oficial e notícia: o primeiro achado do `media_find` que baixa (os seguintes são a reserva);
- foto livre: o primeiro candidato da busca da sugestão (em inglês) cujo título divide uma palavra de verdade com a
  busca e que é grande o bastante; a licença é conferida na fonte no download, como no anexo à mão.

O documento é relido antes de gravar: a cena que ganhou mídia, mudou de sugestão ou foi travada enquanto baixava fica
como está. O usuário continua podendo trocar ou tirar a mídia na aba Cenas.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable
from typing import Any

from studio.core.project import media_edit, service
from studio.core.project.document import FoundMedia, MediaRef, ProjectDoc, RealHint, Scene

log = logging.getLogger(__name__)

MAX_TRIES = 3
"""Achados tentados por cena (o primeiro que baixa fica)."""
PHOTO_MIN_SIDE = 800
"""Foto livre com o lado maior menor que isto não entra sozinha (fica para a escolha à mão)."""
_STOP = frozenset({"with", "from", "that", "this", "photo", "image", "picture", "view", "file", "jpg", "jpeg", "png",
                   "the", "and", "for", "of", "in", "on", "at", "de", "da", "do", "das", "dos"})


def _words(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z0-9]+", plain) if len(w) >= 4 and w not in _STOP}


def photo_matches(query: str, title: str) -> bool:
    """O título do candidato divide com a busca pelo menos uma palavra de verdade (nome, lugar, objeto)."""
    return bool(_words(query) & _words(title))


def _found_url(item: FoundMedia) -> str:
    return item.page_url if item.kind == "news" and item.page_url else item.image


def _same_hint(a: RealHint | None, b: RealHint | None) -> bool:
    return a is not None and b is not None and (a.kind, a.note, a.query, a.source_ref) == (
        b.kind, b.note, b.query, b.source_ref)


def _open(scene: Scene) -> bool:
    return scene.real is not None and scene.visual.media is None and not scene.locked


def _commit(project_id: str, asked: dict[str, RealHint], got: dict[str, MediaRef], message: str) -> tuple[int, int | None]:
    """Relê o documento e grava a mídia só nas cenas que continuam sem mídia, destravadas e com a mesma sugestão."""
    if not got:
        return 0, None
    doc = service.get_doc(project_id)
    new_doc: ProjectDoc = doc
    attached = 0
    for scene_id, media in got.items():
        try:
            scene = new_doc.scene(scene_id)
        except KeyError:
            continue
        if not _open(scene) or not _same_hint(asked.get(scene_id), scene.real):
            continue
        new_doc = media_edit.attach_media(new_doc, scene_id, media)
        attached += 1
    if not attached:
        return 0, None
    return attached, service.commit(project_id, new_doc, message.format(n=attached), author="ai")


def attach_found(project_id: str, *, http: Any = None, cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Anexa o primeiro achado do `media_find` (arte oficial e notícia) que baixa em cada cena aberta. Nunca levanta
    erro de download: a cena sem achado que baixe fica com a escolha à mão. Devolve `{attached, version, warnings}`."""
    from studio.media import real_media
    from studio.media.safe_http import BlockedUrl, FetchError, TooLarge

    doc = service.get_doc(project_id)
    asked: dict[str, RealHint] = {}
    got: dict[str, MediaRef] = {}
    warnings: list[str] = []
    for scene in doc.ordered_scenes():
        if not _open(scene) or scene.real is None or scene.real.kind == "photo" or not scene.real.found:
            continue
        for item in scene.real.found[:MAX_TRIES]:
            if cancelled is not None and cancelled():
                return {"attached": 0, "version": None, "warnings": []}
            url = _found_url(item)
            if not (item.image and url):
                continue
            found = {"image": item.image, "page_url": item.page_url, "title": item.title, "outlet": item.outlet}
            try:
                media, notes = real_media.media_from_link(url, project_id, kind=item.kind, lang=doc.primary_language,
                                                          http=http, found=found)
            except (real_media.MediaError, FetchError, BlockedUrl, TooLarge, OSError, ValueError) as exc:
                log.info("anexo automático: %s não baixou (%s)", url[:120], exc)
                continue
            asked[scene.id], got[scene.id] = scene.real, media
            warnings += notes
            break
    attached, version = _commit(project_id, asked, got,
                                "Mídia real anexada sozinha em {n} cena(s): a primeira imagem achada na web")
    return {"attached": attached, "version": version, "warnings": list(dict.fromkeys(warnings))}


def attach_photos(project_id: str, *, orientation: str, http: Any = None,
                  cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Anexa a primeira foto livre que casa com a busca da sugestão (`RealHint.query`) em cada cena aberta. Usa a
    busca em cache (a pré-busca do storyboard) e só baixa o escolhido. Devolve `{attached, version, warnings}`."""
    from studio.core.project.pool import PoolItem
    from studio.media import real_media
    from studio.media.safe_http import BlockedUrl, FetchError, TooLarge
    from studio.providers import media_search
    from studio.workers.pipeline import pool_curation

    doc = service.get_doc(project_id)
    asked: dict[str, RealHint] = {}
    got: dict[str, MediaRef] = {}
    warnings: list[str] = []
    used: set[str] = set()
    # 1) Os candidatos de cada cena (a busca da sugestão, em cache): grandes, sem restrição e com palavra da busca.
    per_scene: list[tuple[Scene, RealHint, list[Any]]] = []
    for scene in doc.ordered_scenes():
        hint = scene.real
        if not _open(scene) or hint is None or hint.kind != "photo" or not hint.query.strip():
            continue
        query = " ".join(hint.query.split())
        try:
            result = media_search.search(query, orientation=orientation, http=http)  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001 - a busca é só uma ajuda
            log.info("anexo automático de foto: busca %r falhou (%s)", query, exc)
            continue
        cands = [c for c in result.candidates
                 if not c.warning and max(c.width, c.height) >= PHOTO_MIN_SIDE and photo_matches(query, c.title)]
        if cands:
            per_scene.append((scene, hint, cands[:MAX_TRIES]))
    if not per_scene:
        return {"attached": 0, "version": None, "warnings": []}
    # 2) A curadoria por IA confere todos de uma vez (homônimo, época, lugar): a palavra em comum sozinha punha o
    # dono de mercearia de Castro Alves no lugar do presidente Rodrigues Alves e a Copacabana de hoje no Rio de 1904
    # (QA de 26/11). Sem a curadoria, nada é anexado sozinho (fica para a escolha à mão).
    items: list[PoolItem] = []
    ref: dict[str, str] = {}
    for _scene, hint, cands in per_scene:
        for cand in cands:
            item_id = f"p{90001 + len(items)}"  # id no formato do acervo (só vale neste pedido)
            ref[cand.id] = item_id
            items.append(PoolItem(id=item_id, tier="free" if cand.source in ("commons", "openverse") else "stock",
                                  desc=cand.title[:300], credit=cand.credit[:200], w=cand.width, h=cand.height,
                                  source_id=cand.id, topic=" ".join(hint.query.split())[:120]))
    rejected = pool_curation.rejected_ids(doc, items)
    if rejected is None:
        return {"attached": 0, "version": None,
                "warnings": ["As fotos livres das sugestões não foram anexadas sozinhas: a curadoria por IA não rodou "
                             "(escolha à mão na cena)."]}
    # 3) Em cada cena, o primeiro aprovado que baixa.
    for scene, hint, cands in per_scene:
        for cand in cands:
            if cancelled is not None and cancelled():
                return {"attached": 0, "version": None, "warnings": []}
            if cand.id in used or ref[cand.id] in rejected:
                continue
            try:
                media, notes = real_media.media_from_candidate(cand.id, project_id, kind="photo", http=http)
            except (real_media.MediaError, FetchError, BlockedUrl, TooLarge, OSError, ValueError) as exc:
                log.info("anexo automático de foto: %s não baixou (%s)", cand.id, exc)
                continue
            asked[scene.id], got[scene.id] = hint, media
            used.add(cand.id)  # a mesma foto não vai para duas cenas
            warnings += notes
            break
    attached, version = _commit(project_id, asked, got,
                                "Foto livre anexada sozinha em {n} cena(s): a primeira que casa com a busca")
    return {"attached": attached, "version": version, "warnings": list(dict.fromkeys(warnings))}
