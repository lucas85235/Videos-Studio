"""Figurinhas de reação (ADR 0004 §3.8): o pacote de figurinhas de gato (busca, recorte, cara de figurinha e
registro), a licença do Pexels no automático, as pistas de emoção da fala, o planejador pondo a figurinha certa na
batida certa e o lugar livre da figurinha no renderer.

Tudo offline: a busca e o download passam por um `httpx.MockTransport`; o recorte (rembg) é trocado por um recorte
falso pela cor; o renderer roda as contas de `math.ts` no Node (pula sem Node 22.6+).
"""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

import httpx
import pytest
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from studio.config import REPO_ROOT
from studio.core.editing import reactions
from studio.core.project.document import BeatMark, GagHint, ProjectDoc, Scene, Visual
from studio.core.project.document import Segment as Seg
from studio.core.project.pool import Pool
from studio.core.styles.library import get_style
from studio.core.styles.schema import grammar_for
from studio.media import meme_library, meme_stickers, safe_http, thumb_assets
from studio.workers.pipeline import edit_plan
from tests.test_renderer_fx import _node

# --- pistas de emoção --------------------------------------------------------------------------------------------------


def test_cue_finds_the_emotion_word_and_respects_negation_priority_and_palette():
    cue = reactions.find_cue("Isso é simplesmente inacreditável .".split())
    assert cue is not None and cue.reaction == "surpreso" and cue.index == 3 and cue.strength == reactions.WORD_CUE
    assert reactions.find_cue("Ele ficou com medo do escuro".split()).reaction == "medo"
    # a expressão conta inteira e a reação cai na última palavra dela
    cue = reactions.find_cue("Será que ele voltou mesmo".split())
    assert cue.reaction == "pensando" and cue.index == 1
    # negada logo antes ("sem medo", "não é estranho") não conta
    assert reactions.find_cue("Ele entrou sem medo nenhum".split()) is None
    assert reactions.find_cue("Não é nada estranho".split()) is None
    # a emoção específica ganha da genérica: medo antes de pensando
    assert reactions.find_cue("Que medo, será que alguém viu?".split()).reaction == "medo"
    # sem palavra da emoção, a pontuação: pergunta pensa, exclamação se espanta (pista mais fraca)
    cue = reactions.find_cue("E a resposta é a França!".split())
    assert cue.reaction == "surpreso" and cue.index == 5 and cue.strength == reactions.PUNCT_CUE
    assert reactions.find_cue("E quem tem mais fusos?".split()).reaction == "pensando"
    assert reactions.find_cue("Uma frase qualquer sem nada".split()) is None
    # paleta sóbria (estilo sem humor): riso não entra
    assert reactions.find_cue("kkk que piada boa".split(), reactions.SOBER) is None
    assert reactions.find_cue("kkk que piada boa".split()).reaction == "rindo"
    assert reactions.palette("none") == reactions.SOBER and reactions.palette("none", 1) == reactions.CALM
    assert reactions.palette("meme") == reactions.REACTION_IDS == reactions.palette("light")


def test_sticker_tags_carry_the_emotion_the_sticker_tag_and_the_generic_one():
    tags = reactions.sticker_tags("surpreso")
    assert {"surpreso", "choque", reactions.STICKER_TAG, "gato", reactions.GENERIC_TAG} <= set(tags)
    assert reactions.GENERIC_TAG not in reactions.sticker_tags("medo")  # medo não é reação genérica
    # as etiquetas dos templates "meme sem meme" que a emoção cobre (uma etiqueta da piada acha a figurinha)
    assert "suspeita" in reactions.sticker_tags("desconfiado") and "piada" in reactions.sticker_tags("rindo")
    assert set(meme_stickers.QUERIES) == set(reactions.REACTION_IDS) == set(meme_stickers.HINTS)


# --- licença ------------------------------------------------------------------------------------------------------------


def _png(size: tuple[int, int] = (512, 512), color: tuple[int, int, int, int] = (230, 140, 40, 255)) -> bytes:
    buf = io.BytesIO()
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([size[0] * 0.2, size[1] * 0.2, size[0] * 0.8, size[1] * 0.8], fill=color)
    im.save(buf, "PNG")
    return buf.getvalue()


def _sticker(tmp_path: Path, reaction: str, n: int = 1, license: str = "own") -> meme_library.MemeItem:
    """Uma figurinha na biblioteca (a do usuário, licença própria: a do Pexels ficou fora do automático)."""
    src = tmp_path / f"{reaction}-{n}.png"
    src.write_bytes(_png())
    return meme_library.add(src, license=license, tags=reactions.sticker_tags(reaction), max_ms=1400,
                            sfx_id=reactions.STICKER_SFX, author="Fotógrafo", lib_id=f"gato-{reaction}",
                            source_url=f"https://www.pexels.com/photo/{reaction}-{n}/")


def test_stock_pexels_stickers_stay_for_manual_use_and_cc_by_stays_out(isolated_settings, tmp_path):
    """As figurinhas de gato de banco (Pexels) seguem na biblioteca, mas fora do automático: o canal quer o meme
    viral, não o gato de banco de imagens. Próprio e CC0 continuam no automático."""
    assert "pexels" in meme_library.MEME_LICENSES and meme_library.AUTO_LICENSES == {"own", "cc0"}
    assert meme_library.check_license("Pexels") == "pexels"
    stock = _sticker(tmp_path, "surpreso", license="pexels")
    assert stock.license == "pexels" and not stock.auto() and stock.sticker and stock.warning() is None
    assert stock.public()["sticker"] is True and "fora do automático" in stock.public()["license_label"]
    assert meme_library.pick("surpreso", 3) is None and meme_library.pick("surpreso", 3, viral=True) is None
    own = _sticker(tmp_path, "pensando")
    assert own.auto() and meme_library.pick("pensando", 3).id == own.id
    assert meme_library.pick(reactions.GENERIC_TAG, 3).id == own.id  # reação genérica
    src = tmp_path / "by.png"
    src.write_bytes(_png())
    by = meme_library.add(src, license="cc_by", author="Fulana", tags=["triste"], lib_id="by")
    assert not by.auto() and not by.sticker and meme_library.pick("triste", 1) is None


# --- busca --------------------------------------------------------------------------------------------------------------


PEXELS = {"photos": [
    {"id": 1, "url": "https://www.pexels.com/photo/gato-1/", "photographer": "Ana", "alt": "Close-up of a surprised ginger cat",
     "width": 3000, "height": 2000, "src": {"large2x": "https://images.pexels.com/photos/1/a.jpeg?w=1880",
                                            "medium": "https://images.pexels.com/photos/1/a.jpeg?h=350"}},
    {"id": 2, "url": "https://www.pexels.com/photo/gato-2/", "photographer": "Bia", "alt": "Woman holding a cat",
     "src": {"large2x": "https://images.pexels.com/photos/2/b.jpeg"}},
    {"id": 3, "url": "https://www.pexels.com/photo/gato-3/", "photographer": "Caio", "alt": "Two cats sleeping",
     "src": {"large2x": "https://images.pexels.com/photos/3/c.jpeg"}},
    {"id": 4, "url": "https://www.pexels.com/photo/gato-4/", "photographer": "Duda", "alt": "Kitten with wide eyes",
     "src": {"large2x": "https://images.pexels.com/photos/4/d.jpeg"}},
]}
OPENVERSE = {"results": [
    {"id": "ov-by", "url": "https://live.staticflickr.com/x/by.jpg", "license": "by", "title": "cat surprised",
     "foreign_landing_url": "https://flickr.com/by", "creator": "Edu"},
    {"id": "ov-cc0", "url": "https://live.staticflickr.com/x/cc0.jpg", "license": "cc0", "title": "shocked cat",
     "foreign_landing_url": "https://flickr.com/cc0", "creator": "Fabi", "thumbnail": "https://api.openverse.org/t/",
     "tags": [{"name": "kitty"}]},
]}


def _cat_jpeg() -> bytes:
    """Foto falsa: um "gato" laranja no meio de um fundo azul."""
    im = Image.new("RGB", (800, 600), (30, 60, 200))
    ImageDraw.Draw(im).ellipse([250, 120, 550, 520], fill=(235, 140, 40))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _client(calls: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        host = request.url.host
        if host == "api.pexels.com":
            if request.headers.get("Authorization") != "chave":
                return httpx.Response(401)
            return httpx.Response(200, json=PEXELS)
        if host == "api.openverse.org":
            assert request.url.params.get("license") == "cc0"
            return httpx.Response(200, json=OPENVERSE)
        return httpx.Response(200, content=_cat_jpeg(), headers={"content-type": "image/jpeg"})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_search_keeps_one_cat_photos_without_people_and_only_cc0_from_openverse(isolated_settings):
    assert meme_stickers.is_cat_photo("Close-up of a surprised ginger cat")
    assert not meme_stickers.is_cat_photo("Woman holding a cat") and not meme_stickers.is_cat_photo("Two cats")
    assert not meme_stickers.is_cat_photo("Brown dog") and not meme_stickers.is_cat_photo("Cat plush toy")
    calls: list[httpx.Request] = []
    photos = meme_stickers.search_photos("surpreso", http=_client(calls), key="chave",
                                         exclude={"https://www.pexels.com/photo/gato-4/"})
    assert [p.id for p in photos] == ["pexels:1", "openverse:ov-cc0"]  # sem gente, sem dois gatos, sem CC BY, sem repetida
    first, cc0 = photos
    assert first.license == "pexels" and first.author == "Ana" and first.page_url.endswith("gato-1/")
    assert first.image_url.endswith("w=1880") and first.thumb_url.endswith("h=350")
    assert cc0.license == "cc0" and cc0.thumb_url == cc0.image_url  # a miniatura do Openverse responde 406
    assert {c.url.host for c in calls} == {"api.pexels.com", "api.openverse.org"}
    # sem chave do Pexels: só o Openverse
    calls.clear()
    assert [p.provider for p in meme_stickers.search_photos("surpreso", http=_client(calls), key=None)] == ["openverse"]
    assert {c.url.host for c in calls} == {"api.openverse.org"}


# --- recorte e cara de figurinha ---------------------------------------------------------------------------------------


def _cut_png(path: Path, alpha: Image.Image, *, cut: str = "", src_box: str = "0.2,0.2,0.8,0.8") -> Path:
    rgba = Image.new("RGBA", alpha.size, (235, 140, 40, 255))
    rgba.putalpha(alpha)
    info = PngInfo()
    info.add_text(thumb_assets.CUT_TEXT_KEY, cut)
    info.add_text(thumb_assets.SRC_BOX_KEY, src_box)
    rgba.save(path, "PNG", pnginfo=info)
    return path


def test_cutout_problems_catch_cut_head_both_sides_fragments_and_tiny_cats(tmp_path):
    good = Image.new("L", (300, 300), 0)
    ImageDraw.Draw(good).ellipse([0, 0, 299, 299], fill=255)
    assert meme_stickers.cutout_problems(_cut_png(tmp_path / "ok.png", good, cut="bottom")) == []
    head = Image.new("L", (300, 300), 0)
    ImageDraw.Draw(head).rectangle([20, 0, 280, 299], fill=255)  # encosta em cima: orelha cortada pela foto
    assert any("cima" in p for p in meme_stickers.cutout_problems(_cut_png(tmp_path / "top.png", head, cut="top")))
    assert any("dois lados" in p for p in meme_stickers.cutout_problems(
        _cut_png(tmp_path / "lr.png", good, cut="left,right")))
    two = Image.new("L", (300, 300), 0)
    ImageDraw.Draw(two).ellipse([0, 0, 140, 299], fill=255)
    ImageDraw.Draw(two).ellipse([170, 100, 299, 230], fill=255)
    assert any("solto" in p for p in meme_stickers.cutout_problems(_cut_png(tmp_path / "two.png", two)))
    tiny = meme_stickers.cutout_problems(_cut_png(tmp_path / "tiny.png", good, src_box="0.4,0.4,0.5,0.5"))
    assert any("pequeno" in p for p in tiny)


def test_sticker_is_a_square_png_with_thick_white_outline_soft_shadow_and_transparent_corners():
    cut = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    ImageDraw.Draw(cut).ellipse([0, 0, 299, 199], fill=(235, 140, 40, 255))
    sticker = meme_stickers.make_sticker(cut)
    assert sticker.size == (512, 512) and sticker.mode == "RGBA"
    px = sticker.load()
    assert px[0, 0][3] == 0 and px[511, 511][3] == 0  # canto transparente
    alpha = sticker.getchannel("A")
    box = alpha.point(lambda v: 255 if v >= 250 else 0).getbbox()
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    assert abs(cx - 256) <= 4 and px[cx, cy][:3] == (235, 140, 40)  # o gato no meio, com a cor dele
    # da borda de dentro para fora, numa linha horizontal: gato, contorno branco grosso, depois transparente
    row = [px[x, cy] for x in range(512)]
    orange = [x for x, p in enumerate(row) if p[3] == 255 and p[0] > 200 and p[2] < 90]
    white = [x for x, p in enumerate(row) if p[3] >= 250 and min(p[:3]) >= 245 and x > max(orange)]
    assert white and meme_stickers.OUTLINE_PX - 2 <= len(white) <= meme_stickers.OUTLINE_PX + 2
    # embaixo do contorno, a sombra: escura e meio transparente
    col = [px[cx, y] for y in range(512)]
    last_white = max(y for y, p in enumerate(col) if p[3] >= 250 and min(p[:3]) >= 245)
    shadow = col[last_white + meme_stickers.SHADOW_OFFSET_PX]
    assert 10 <= shadow[3] <= 140 and max(shadow[:3]) <= 60


def _fake_cutter(src: Path, out: Path) -> Path:
    """Recorte falso pela cor (o laranja do `_cat_jpeg`), com a caixa no original como a do rembg."""
    with Image.open(src) as im:
        rgb = im.convert("RGB")
    alpha = Image.eval(rgb.split()[0], lambda v: 255 if v > 150 else 0)
    box = alpha.getbbox()
    rgba = rgb.convert("RGBA")
    rgba.putalpha(alpha)
    w, h = rgb.size
    return _cut_png_rgba(out, rgba.crop(box), f"{box[0] / w},{box[1] / h},{box[2] / w},{box[3] / h}")


def _cut_png_rgba(path: Path, rgba: Image.Image, src_box: str) -> Path:
    info = PngInfo()
    info.add_text(thumb_assets.CUT_TEXT_KEY, "")
    info.add_text(thumb_assets.SRC_BOX_KEY, src_box)
    path.parent.mkdir(parents=True, exist_ok=True)
    rgba.save(path, "PNG", pnginfo=info)
    return path


def test_generate_pack_registers_licensed_stickers_and_skips_what_is_already_there(isolated_settings, tmp_path,
                                                                                    monkeypatch):
    monkeypatch.setattr(safe_http, "resolve", lambda host: ["93.184.216.34"])
    calls: list[httpx.Request] = []
    report = meme_stickers.generate_pack(["surpreso"], 2, http=_client(calls), key="chave", work=tmp_path / "w",
                                         cutter=_fake_cutter)
    assert [s.photo.id for s in report.staged] == ["pexels:1", "openverse:ov-cc0"] and not report.notes
    items = {i.id: i for i in meme_library.user_items()}
    assert len(items) == 2
    pexels, cc0 = (items[s.item_id] for s in report.staged)
    assert pexels.license == "pexels" and cc0.license == "cc0"
    assert not pexels.auto() and cc0.auto()  # a do Pexels fica só para escolha manual
    for item in (pexels, cc0):
        assert item.sticker and item.sfx_id == "pop" and item.max_ms == meme_stickers.STICKER_MS
        assert {"surpreso", "figurinha", "gato", "reacao"} <= set(item.tags) and item.author and item.source_url
        with Image.open(item.path()) as im:
            assert im.size == (512, 512) and im.mode == "RGBA"
    assert pexels.id.startswith("gato-surpreso") and "Pexels" in pexels.note and "Ana" in pexels.note
    # de novo: a biblioteca já tem as duas, nada é buscado nem repetido
    calls.clear()
    again = meme_stickers.generate_pack(["surpreso"], 2, http=_client(calls), key="chave", work=tmp_path / "w",
                                        cutter=_fake_cutter)
    assert not again.staged and calls == [] and len(meme_library.user_items()) == 2
    # mais uma por emoção: entra a próxima foto boa; as já importadas (pela página de origem) não voltam
    more = meme_stickers.generate_pack(["surpreso"], 3, http=_client(calls), key="chave", work=tmp_path / "w",
                                       cutter=_fake_cutter)
    assert [s.photo.id for s in more.staged] == ["pexels:4"]
    none_left = meme_stickers.generate_pack(["surpreso"], 4, http=_client(calls), key="chave", work=tmp_path / "w",
                                            cutter=_fake_cutter)
    assert not none_left.staged and "surpreso: 0 de 1" in none_left.notes[-1]
    # offline e sem cliente: não busca nada
    assert meme_stickers.generate_pack(["triste"], 1).notes == ["offline: nenhuma busca feita"]


def test_vision_rank_drops_bad_photos_and_orders_by_score():
    photos = [meme_stickers.Photo(id=f"p{i}", provider="pexels", license="pexels", page_url=f"u{i}", image_url="x",
                                  thumb_url="x", author="", title="cat") for i in range(4)]
    answers = [
        {"cat_face": True, "single_cat": True, "people": False, "head_inside": True, "expression": 6, "small_read": 5,
         "separable": 5},
        {"cat_face": True, "single_cat": True, "people": True, "head_inside": True, "expression": 9, "small_read": 9,
         "separable": 9},  # gente na foto
        {"cat_face": True, "single_cat": True, "people": False, "head_inside": True, "expression": 9, "small_read": 8,
         "separable": 7},
        {"cat_face": True, "single_cat": True, "people": False, "head_inside": True, "expression": 3, "small_read": 9,
         "separable": 9},  # não diz a emoção
    ]
    ranked = meme_stickers.rank(photos, [Path("t")] * 4, "surpreso", lambda paths, r: answers)
    assert [p.id for p, _s in ranked] == ["p2", "p0"] and ranked[0][1] > ranked[1][1]
    assert meme_stickers.rank(photos, [], "surpreso", None) == [(p, None) for p in photos]

    def broken(paths, reaction):
        raise RuntimeError("sem visão")

    assert [p.id for p, _s in meme_stickers.rank(photos, [Path("t")] * 4, "surpreso", broken)] == ["p0", "p1", "p2", "p3"]


# --- planejador ---------------------------------------------------------------------------------------------------------

# `meme_viral` desligado de propósito: o preset de curiosidades liga os memes virais desde 27/11.
MEME_SHORT = {"edit": {"grammar": {"humor": "meme", "meme_per_min": 1.5, "meme_viral": False}}}
"""Short com humor de meme: as reações com a figurinha própria (no canto), sem memes virais."""
SOBER_SHORT = {"edit": {"grammar": {"meme_per_min": 0.8, "meme_viral": False}}}
"""Short sem humor com a cota de meme escrita: só as reações sóbrias."""

TEXTS = [
    "Você sabe qual país tem mais fusos horários do mundo inteiro hoje?",  # gancho: nada
    "Muita gente responde a Rússia, que atravessa a Ásia de ponta a ponta com onze fusos diferentes.",
    "Mas o dado real é inacreditável para quem olha o mapa pela primeira vez e conta as linhas com calma.",
    "A França tem territórios espalhados por todos os oceanos, do Caribe até o Pacífico Sul, longe de Paris.",
    "Por isso ela soma doze fusos, um a mais que a Rússia, e pouca gente costuma lembrar desse detalhe.",
    "Siga o canal para mais mapas como este e comente qual país você chutou.",  # chamada final: nada
]
"""Só a batida 2 tem emoção na fala ("inacreditável": surpreso)."""


def _doc(texts: list[str], style_id: str, *, roles: list[str] | None = None) -> ProjectDoc:
    roles = roles or ["hook", *(["body"] * (len(texts) - 2)), "cta"]
    segments = [Seg(id=f"seg{i}", role=roles[i], text={"pt-BR": t}) for i, t in enumerate(texts)]
    scenes = [Scene(id=f"scn{i}", segment_id=f"seg{i}", visual=Visual(prompt=f"cena {i}")) for i in range(len(texts))]
    return ProjectDoc(id="prj_fig", title="Fusos", style_id=style_id, seed=11, segments=segments, scenes=scenes)


def _memes(doc: ProjectDoc) -> list[tuple[str, object]]:
    return [(s.id, e) for s in doc.ordered_scenes() for e in s.fx if e.type == "meme"]


def _library(tmp_path: Path, *emotions: str) -> dict[str, meme_library.MemeItem]:
    return {e: _sticker(tmp_path, e) for e in emotions}


def test_meme_style_puts_the_sticker_of_the_emotion_with_pop_and_baked_look(isolated_settings, tmp_path):
    lib = _library(tmp_path, "surpreso", "desconfiado", "pensando")
    style = get_style("curiosidades-short", MEME_SHORT)
    assert grammar_for(style).humor == "meme" and grammar_for(style).meme_per_min >= 1.0
    doc = _doc(TEXTS, "curiosidades-short")
    edit_plan.plan(doc, style, Pool(), recent=set())
    memes = _memes(doc)
    assert memes, "nenhuma figurinha"
    first_and_last = {doc.ordered_scenes()[0].id, doc.ordered_scenes()[-1].id}
    for scene_id, event in memes:
        assert scene_id not in first_and_last  # nem no gancho nem na chamada final
        params = event.params
        item = lib[str(params["tag"])]
        assert params["lib_id"] == item.id and params["src"] == item.file and params["variant"] == "corner"
        assert params["baked"] is True and params["aspect"] == 1.0 and params["side"] in ("left", "right")
        assert "calm" not in params and 400 <= (event.dur_ms or 0) <= 1500
        scene = next(s for s in doc.scenes if s.id == scene_id)
        pops = [e for e in scene.fx if e.type == "sfx" and e.at == event.at]
        assert pops and pops[0].params["kind"] == "pop" and pops[0].params["purpose"] == "gag"
    assert [(s, e.params["tag"]) for s, e in memes] == [("scn2", "surpreso")]
    assert memes[0][1].at.lower().startswith("inacredit")  # na palavra da emoção
    # o texto que pula não divide a tela com a figurinha
    planner = edit_plan._Planner(doc, style, grammar_for(style), Pool(), set())
    times = [(e.type, planner._time_of(b, e.at)) for b in planner.beats for e in b.scene.fx]
    for kind, t in times:
        if kind == "meme":
            assert all(abs(t - u) >= edit_plan.MEME_POP_GAP_S for k, u in times if k == "text_pop")


def test_reveal_without_emotion_words_gets_the_surprised_cat_after_the_line_lands(isolated_settings, tmp_path):
    """Narração factual quase nunca diz a emoção: a revelação marcada no storyboard pede o gato surpreso, que entra
    no fim da frase (depois da ênfase, onde já caem o punch e o som da revelação), com o pop dele."""
    _library(tmp_path, "surpreso", "desconfiado")
    style = get_style("curiosidades-short", MEME_SHORT)
    doc = _doc([TEXTS[0], TEXTS[1], TEXTS[3], TEXTS[4], TEXTS[5]], "curiosidades-short")  # sem "inacreditável"
    doc.scenes[2].mark = BeatMark(role="reveal", emphasis=["França"], energy=2)
    edit_plan.plan(doc, style, Pool(), recent=set())
    memes = _memes(doc)
    assert [(s, e.params["tag"]) for s, e in memes] == [("scn2", "surpreso")]
    planner = edit_plan._Planner(doc, style, grammar_for(style), Pool(), set())
    beat = next(b for b in planner.beats if b.scene.id == "scn2")
    at = memes[0][1].at
    assert planner._time_of(beat, at) > planner._time_of(beat, "França") + 1.0
    assert planner._time_of(beat, at) <= beat.end - edit_plan.REACTION_MIN_S + 1e-6
    assert any(e.type == "sfx" and e.at == at and e.params["kind"] == "pop" for e in doc.scenes[2].fx)
    # o número sozinho não pede reação (no mistério ele é nome: "UVB-76")
    assert reactions.role_reaction("number") is None and reactions.role_reaction("reveal", reactions.CALM) is None
    assert reactions.role_reaction("tension", reactions.CALM) == "pensando"


def test_sober_style_gets_only_sober_reactions_and_never_on_a_serious_beat(isolated_settings, tmp_path):
    _library(tmp_path, "rindo", "desconfiado", "medo", "pensando", "surpreso")
    style = get_style("misterios-short", SOBER_SHORT)
    grammar = grammar_for(style)
    assert grammar.humor == "none" and grammar.meme_per_min > 0
    texts = [
        "Em 1982 uma rádio começou a transmitir um zumbido que ninguém sabe explicar até hoje.",
        "Os ouvintes riram, kkk, acharam que era piada de algum radioamador entediado da cidade.",
        "Mas o sinal continuou por anos, e cada detalhe da história ficou mais estranho do que o anterior.",
        "A vítima do caso morreu sem contar o que tinha ouvido naquela frequência numa madrugada de inverno.",
        "Até hoje ninguém sabe quem opera a estação nem por que ela continua no ar todas as noites.",
    ]
    doc = _doc(texts, "misterios-short")
    edit_plan.plan(doc, style, Pool(), recent=set())
    memes = _memes(doc)
    assert memes and all(e.params["tag"] in reactions.SOBER for _s, e in memes)
    assert "scn1" not in dict(memes)  # o riso não é reação sóbria
    assert "scn3" not in dict(memes)  # batida séria (vítima, morreu): nada cômico
    assert dict(memes).get("scn2") is not None and dict(memes)["scn2"].params["tag"] == "desconfiado"
    # nenhuma piada do roteiro num estilo sem humor
    assert not [e for s in doc.scenes for e in s.fx if e.type == "freeze"]


def test_calm_style_only_thinks_and_enters_without_the_bounce(isolated_settings, tmp_path):
    _library(tmp_path, "medo", "pensando", "surpreso")
    style = get_style("estoico-short")
    assert grammar_for(style).intensity == 1 and grammar_for(style).humor == "none"
    texts = [
        "Epicteto escreveu que algumas coisas dependem de nós e outras não, e isso muda tudo.",
        "O medo do futuro nasce quando tentamos controlar o que nunca esteve nas nossas mãos.",
        "Será que você está gastando energia com aquilo que não pode mudar agora mesmo?",
        "Separe o que é seu do que não é, e a calma aparece no meio do caos do dia a dia.",
        "Salve para lembrar amanhã cedo, antes de começar o seu dia de trabalho.",
    ]
    doc = _doc(texts, "estoico-short")
    edit_plan.plan(doc, style, Pool(), recent=set())
    memes = _memes(doc)
    assert len(memes) == 1  # no máximo uma por Short
    scene_id, event = memes[0]
    assert scene_id == "scn2" and event.params["tag"] == "pensando" and event.params["calm"] is True


def test_light_humor_puts_stickers_only_on_the_script_gag_using_its_emotion(isolated_settings, tmp_path):
    lib = _library(tmp_path, "surpreso", "rindo", "pensando")
    style = get_style("curiosidades-longo")
    assert grammar_for(style).humor == "light"
    texts = [TEXTS[0], TEXTS[1], TEXTS[2], TEXTS[3], TEXTS[4], TEXTS[5]]
    doc = _doc(texts, "curiosidades-longo")
    edit_plan.plan(doc, style, Pool(), recent=set())
    assert not _memes(doc)  # humor leve: nada de figurinha fora da piada do roteiro
    gagged = _doc(texts, "curiosidades-longo")
    gagged.scenes[3].mark = BeatMark(role="joke", gag=GagHint(payoff="meme", at="Caribe", line="Como assim?!"))
    edit_plan.plan(gagged, style, Pool(), recent=set())
    memes = _memes(gagged)
    assert [(s, e.params["tag"], e.at) for s, e in memes] == [("scn3", "surpreso", "Caribe")]
    assert memes[0][1].params["lib_id"] == lib["surpreso"].id and memes[0][1].params["baked"] is True


def test_used_stickers_rotate_and_a_missing_emotion_is_skipped(isolated_settings, tmp_path):
    lib = _library(tmp_path, "surpreso")
    style = get_style("curiosidades-short", MEME_SHORT)
    doc = _doc(TEXTS, "curiosidades-short")
    # a única figurinha surpresa já saiu num vídeo recente do canal: a emoção fica sem figurinha (e sem a de outra)
    edit_plan.plan(doc, style, Pool(), recent={lib["surpreso"].id})
    assert not _memes(doc)
    fresh = _doc(TEXTS, "curiosidades-short")
    edit_plan.plan(fresh, style, Pool(), recent=set())
    assert [e.params["lib_id"] for _s, e in _memes(fresh)] == [lib["surpreso"].id]


# --- renderer: lugar livre da figurinha -----------------------------------------------------------------------------------

HARNESS = r"""
import { pathToFileURL } from 'node:url';
const m = await import(pathToFileURL(process.argv[2]).href);
const out = {};
const portrait = true;
const caption = [0.6, 0.76];
const wPerH = 1920 / 1080;  // figurinha quadrada no 9:16
const corner = m.cornerStickerBox(portrait, caption);
out.corner = corner;
out.free = m.stickerSpot(corner, portrait, caption, wPerH, [], [], false);
// avatar no canto direito, na altura da figurinha: ela vai para o outro lado
const avatar = [0.55, 0.3, 0.45, 0.45];
out.avatar = m.stickerSpot(corner, portrait, caption, wPerH, [avatar], [], false);
out.avatarRect = avatar;
// faixa do topo e texto dos dois lados ocupando o meio: sobe para a faixa livre (0,14 a 0,38) e encolhe para caber
const head = [0.1, 0.06, 0.8, 0.08];
const both = [[0, 0.38, 0.5, 0.22], [0.5, 0.38, 0.5, 0.22]];
out.squeezed = m.stickerSpot(corner, portrait, caption, wPerH, [head, ...both], [], true);
out.squeezedObstacles = [head, ...both, [0, caption[0], 1, caption[1] - caption[0]]];
// tela toda tomada: não entra
out.full = m.stickerSpot(corner, portrait, caption, wPerH, [[0, 0, 1, 1]], [], true);
// letras da imagem (soft) em todo lugar: entra mesmo assim, sem cobrir texto da tela
out.soft = m.stickerSpot(corner, portrait, caption, wPerH, [], [[0, 0, 1, 1]], true);
// no deitado sem nada no caminho: o canto de sempre
out.landscape = m.stickerSpot(m.cornerStickerBox(false, null), false, null, 1080 / 1920, [], [], false);
console.log(JSON.stringify(out));
"""


def _overlap(a: list[float], b: list[float]) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 1e-6 and h > 1e-6 else 0.0


def _box(spot: dict, w_per_h: float) -> list[float]:
    h = spot["height"]
    w = h * w_per_h
    return [spot["x"] - w / 2, spot["y"] - h / 2, w, h]


@pytest.fixture(scope="module")
def spots(tmp_path_factory: pytest.TempPathFactory) -> dict:
    node = _node()
    if node is None:
        pytest.skip("Node 22.6+ (remoção de tipos) indisponível")
    script = tmp_path_factory.mktemp("sticker") / "harness.mjs"
    script.write_text(HARNESS, encoding="utf-8")
    math_ts = REPO_ROOT / "renderer" / "src" / "components" / "fx" / "math.ts"
    proc = subprocess.run([*node, "--no-warnings", str(script), str(math_ts)], capture_output=True, text=True,
                          timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_sticker_spot_keeps_the_corner_when_free_and_never_covers_screen_text(spots: dict):
    ratio = 1920 / 1080
    caption = [0, 0.6, 1, 0.16]
    free = spots["free"]
    assert free["left"] is False and free["x"] > 0.5  # o lado pedido (direito)
    assert _box(free, ratio)[1] + _box(free, ratio)[3] <= 0.6 + 1e-9  # acima da legenda
    assert _overlap(_box(free, ratio), caption) == 0
    moved = spots["avatar"]
    assert moved is not None and _overlap(_box(moved, ratio), spots["avatarRect"]) == 0
    assert _overlap(_box(moved, ratio), caption) == 0
    squeezed = spots["squeezed"]
    assert squeezed is not None and squeezed["height"] < 0.28 and squeezed["left"] is True  # menor, do lado pedido
    assert all(_overlap(_box(squeezed, ratio), r) == 0 for r in spots["squeezedObstacles"])
    box = _box(squeezed, ratio)
    assert box[1] >= 0.14 - 1e-9 and box[1] + box[3] <= 0.38 + 1e-9 and 0 <= box[0] and box[0] + box[2] <= 1
    assert spots["full"] is None  # sem lugar livre de texto da tela: a figurinha não entra
    assert spots["soft"] is not None  # letra da imagem não impede
    land = spots["landscape"]
    assert land["height"] == pytest.approx(0.42) and land["x"] > 0.5
    assert land["y"] + land["height"] / 2 == pytest.approx(0.94)  # o canto de sempre, embaixo à direita
