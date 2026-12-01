"""As cenas que ainda não mostram o assunto do vídeo. Só funções puras.

Um vídeo sobre um jogo com cartão de texto liso, foto de banco genérica e imagem de IA não mostra o jogo: é o que a
revisão das cenas aponta em uma linha só ("13 cenas sem imagem do assunto") e o que o "Ajustar tudo" preenche
(`workers/pipeline/scene_ai`). A cena travada está como o usuário quer: nunca entra.
"""

from __future__ import annotations

from typing import Literal

from studio.core.project.document import CARD_KINDS, ProjectDoc, Scene
from studio.core.sources import media_is_synthetic, prov_of_media
from studio.core.styles.schema import StyleSpec

Gap = Literal["texto", "banco", "ia"]
"""`texto`: só letra sobre o fundo do estilo; `banco`: foto ou vídeo de banco de imagens; `ia`: imagem de IA sem motivo."""
AI_STYLE_SHARE = 0.4
"""O estilo que aceita IA em tanto do vídeo (ou mais) tem a arte de IA como linguagem dele: não é buraco."""
SUBJECT_GENRES = frozenset({"games"})
"""Gêneros em que o banco de imagens não tem o assunto (a foto de um console não é o jogo). Nos outros (lugares,
ciência, dinheiro, dia a dia) a foto de banco que a curadoria aceitou mostra o que a fala diz."""


DRAWN_KINDS = frozenset({"chart", "map"})
"""O gráfico e o mapa enchem a tela: já são a imagem da cena."""


def ai_is_the_style(style: StyleSpec | None) -> bool:
    return style is not None and style.art.sources.ai_max_share >= AI_STYLE_SHARE


def has_subject_to_show(doc: ProjectDoc) -> bool:
    """O vídeo é sobre uma obra que tem imagem oficial (um jogo)."""
    return doc.art is not None and doc.art.genre in SUBJECT_GENRES


def stock_shows_it(doc: ProjectDoc) -> bool:
    return not has_subject_to_show(doc)


def gap_of(doc: ProjectDoc, scene: Scene, *, ai_ok: bool = False, stock_ok: bool = False) -> Gap | None:
    """Por que a cena não mostra o assunto; None: mostra (ou está travada, ou é um gráfico ou mapa)."""
    if scene.locked:
        return None
    media = doc.shown_media(scene)
    if media is not None and (media.asset or media.video):
        if prov_of_media(media) == "stock":
            return None if stock_ok else "banco"
        return "ia" if media_is_synthetic(media) and not ai_ok else None
    root = doc.reuse_root(scene)
    visual = root.visual if root is not None else scene.visual
    if scene.visual.asset or visual.asset:
        return None
    if scene.kind in DRAWN_KINDS:
        return None
    has_image = visual.type != "none" and bool(visual.prompt or visual.query)
    if scene.kind in CARD_KINDS and not (scene.visual.reuse_of and has_image):
        return "texto"
    if not has_image:
        return "texto"
    return None if ai_ok or visual.ai_reason else "ia"


def gaps(doc: ProjectDoc, style: StyleSpec | None = None) -> dict[str, Gap]:
    """As cenas com buraco, na ordem do vídeo."""
    ai_ok, stock_ok = ai_is_the_style(style), stock_shows_it(doc)
    found = ((s.id, gap_of(doc, s, ai_ok=ai_ok, stock_ok=stock_ok)) for s in doc.ordered_scenes())
    return {sid: gap for sid, gap in found if gap is not None}
