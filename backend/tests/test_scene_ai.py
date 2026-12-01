"""Pedir à IA nas cenas e o "Ajustar tudo": o que falta, o plano, a busca de material, a distribuição e a rota."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio.api.app import create_app
from studio.config import get_settings
from studio.core.project import service
from studio.core.project.document import (
    ArtDirection,
    FxEvent,
    MediaRef,
    Scene,
    SceneCard,
    Segment,
    SubShot,
    Visual,
)
from studio.core.project.pool import Pool, PoolItem, load_pool, save_pool
from studio.core.scene_gaps import gaps
from studio.core.styles.library import get_style
from studio.media import clips, game_media
from studio.workers.pipeline import draft as draft_mod
from studio.workers.pipeline import editor_view, media_pool, scene_ai, scene_media
from studio.workers.pipeline.build import BuildCancelled
from studio.workers.pipeline.scene_media import Cand, Subject, Want

LANG = "pt-BR"
ONE = "Diablo foi criado para ser jogado por turnos e bastou uma tarde."
TWO = "Quem conta é David Brevik o criador do jogo na palestra."


def _image(rel: str, size: tuple[int, int] = (1280, 720), color: tuple[int, int, int] = (120, 40, 20)) -> str:
    path = get_settings().data_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.effect_noise(size, 60).convert("RGB").resize(size).save(path) if color == (0, 0, 0) else Image.new(
        "RGB", size, color).save(path)
    return rel


def _media(rel: str, **kw) -> MediaRef:
    return MediaRef(**{"kind": "photo", "source": "link", "asset": rel, "width": 1280, "height": 720, "title": rel, **kw})


def _project(genre: str = "games") -> str:
    doc = service.create_project(title="Diablo quase foi por turnos", topic="Diablo", style_id="curiosidades-short")
    segs = [Segment(id="seg_1", role="hook", text={LANG: ONE}), Segment(id="seg_2", text={LANG: TWO})]
    stock = _media(_image(f"uploads/{doc.id}/media/stock.jpg"), source="pexels", tier="stock", pool_id="p1")
    official = _media(_image(f"uploads/{doc.id}/media/oficial.jpg"), tier="official", kind="official", editorial=True)
    scenes = [
        Scene(id="scn_stock", segment_id="seg_1", part=0, parts=3, span=4, visual=Visual(prompt="x", media=stock)),
        Scene(id="scn_text", segment_id="seg_1", part=1, parts=3, span=4, kind="text", visual=Visual(type="none"),
              overlay_text={LANG: "por turnos"}, fx=[FxEvent(type="text_pop", at="turnos", params={"text": "turnos"})]),
        Scene(id="scn_stat", segment_id="seg_1", part=2, parts=3, span=4, kind="stat", visual=Visual(type="none"),
              card=SceneCard(value={LANG: "1996"}, label={LANG: "lançamento"})),
        Scene(id="scn_ai", segment_id="seg_2", part=0, parts=4, span=3, visual=Visual(prompt="a warrior", seed=1)),
        Scene(id="scn_quote", segment_id="seg_2", part=1, parts=4, span=3, kind="quote", visual=Visual(type="none"),
              card=SceneCard(headline={LANG: "BREVIK"}), overlay_text={LANG: "isso é incrível"}),
        Scene(id="scn_ok", segment_id="seg_2", part=2, parts=4, span=3, visual=Visual(prompt="x", media=official)),
        Scene(id="scn_lock", segment_id="seg_2", part=3, parts=4, span=2, kind="text", visual=Visual(type="none"),
              locked=True, overlay_text={LANG: "palestra"}),
    ]
    service.commit(doc.id, doc.model_copy(update={"segments": segs, "scenes": scenes,
                                                  "art": ArtDirection(genre=genre)}), "cenas")
    return doc.id


@pytest.fixture()
def pid(isolated_settings) -> str:
    return _project()


@pytest.fixture()
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


def _style(pid: str):
    doc = service.get_doc(pid)
    return get_style(doc.style_id, doc.style_overrides)


def _shown(pid: str) -> list[scene_ai.Shown]:
    return scene_ai.scenes_of(draft_mod.build_draft(pid))


class FakeStore:
    """As lojas de jogos sem rede: um jogo com imagens já no disco."""

    def __init__(self, monkeypatch, images: int = 8, games: list[game_media.Game] | None = None) -> None:
        self.saved: list[str] = []
        self.games = games if games is not None else [game_media.Game("gog", "1", "Diablo + Hellfire", 1996,
                                                                      "https://www.gog.com/game/diablo", "Blizzard", 1.0)]
        self.images = [game_media.GameImage(f"https://images.gog-statics.com/{i}.jpg", 1280, 720) for i in range(images)]
        monkeypatch.setattr(scene_media.game_media, "search", lambda name, *, year=None, http=None: list(self.games))
        monkeypatch.setattr(scene_media.game_media, "listing",
                            lambda game, *, http=None: game_media.GameMedia(game, list(self.images), []))
        monkeypatch.setattr(scene_media.game_media, "save_image", self._save)

    def _save(self, game, image, *, http=None) -> Path:
        n = int(Path(image.url).stem)
        self.saved.append(image.url)
        return get_settings().data_dir / _image(f"library/game_media/{game.store}-{game.id}/shot{n}.png",
                                                color=(20 + 20 * n, 40, 200 - 20 * n))


# --- o que falta ----------------------------------------------------------------------------------------------------


def test_gaps_of_a_game_video(pid):
    doc = service.get_doc(pid)
    assert gaps(doc, _style(pid)) == {"scn_stock": "banco", "scn_text": "texto", "scn_stat": "texto", "scn_ai": "ia",
                                      "scn_quote": "texto"}
    doc.scene("scn_stat").kind = "chart"  # o gráfico enche a tela: já é a imagem da cena
    assert "scn_stat" not in gaps(doc, _style(pid))


def test_stock_is_fine_outside_games_and_ai_is_fine_where_it_is_the_style(isolated_settings):
    doc = service.get_doc(_project("curiosidades"))
    style = get_style(doc.style_id)
    assert "scn_stock" not in gaps(doc, style)
    arty = style.model_copy(deep=True)
    arty.art.sources.ai_max_share = 0.75
    assert "scn_ai" not in gaps(doc, arty)
    doc.scene("scn_ai").visual.ai_reason = "hipótese"
    assert "scn_ai" not in gaps(doc, style)


def test_reused_stock_counts_for_the_scene_that_repeats_it(pid):
    doc = service.get_doc(pid)
    doc.scene("scn_ai").visual = Visual(type="none", reuse_of="scn_stock")
    assert gaps(doc, _style(pid))["scn_ai"] == "banco"


def test_editor_view_tells_the_gap(pid):
    view = editor_view.editor_view(draft_mod.build_draft(pid))
    assert {s["id"]: s["gap"] for s in view["scenes"]}["scn_text"] == "texto"
    assert {s["id"]: s["gap"] for s in view["scenes"]}["scn_ok"] is None


# --- o plano --------------------------------------------------------------------------------------------------------


def test_prompt_shows_what_each_scene_has(pid):
    doc = service.get_doc(pid)
    text = scene_ai.build_prompt(doc, _style(pid), _shown(pid), "troque as fotos", ["scn_text"])
    assert "[falta imagem: foto de banco, não é o assunto]" in text and "[travada]" in text
    assert "número; textos: 1996 / lançamento" in text and "Só estas cenas: 2" in text
    assert text.rstrip().endswith("Pedido: troque as fotos") and "“Diablo foi criado para”" in text


def _fill(scene: int, **kw):
    return {"scene": scene, "subject": "s1", "prefer": "any", "look_for": "", "keep_card": False, **kw}


SUBJECT = {"id": "s1", "name": "Diablo", "kind": "game", "year": 1996, "search": "Diablo 1996 game"}


def test_plan_drops_what_does_not_hold(pid):
    plan = scene_ai.parse_plan(_shown(pid), {
        "summary": "ok", "answer": None, "subjects": [SUBJECT, {"id": "", "name": "x"}, "lixo"],
        "fills": [_fill(1), _fill(1), _fill(7), _fill(99), _fill(2, subject="s9", prefer="hologram"),
                  _fill(3, keep_card=True), _fill(4, keep_card=True), "lixo"],
        "texts": [{"scene": 2, "field": "stamp", "text": "FATO"}, {"scene": 2, "field": "title", "text": "x"}],
        "remove_fx": [{"scene": 7, "type": "text_pop"}, {"scene": None, "type": "meme"}, {"scene": 1, "type": "boom"}],
        "ops": [{"op": "set_scene_look", "scene_id": "scn_ai", "brightness": 0.2},
                {"op": "regenerate_scene", "scene_id": "scn_ai"}, {"op": "nope"}]})
    assert [w.n for w in plan.wants] == [1, 2, 3, 4]  # repetida, travada e inexistente saem
    assert plan.wants[1].subject == "s1" and plan.wants[1].prefer == "any"
    assert [w.keep_card for w in plan.wants] == [False, False, True, False]  # só cartão guarda cartão
    assert plan.texts == [("scn_text", "stamp", "FATO")] and plan.remove_fx == [(None, "meme")]
    assert [o.op for o in plan.ops] == ["set_scene_look"] and len(plan.rejected) == 1
    assert plan.subjects[0] == Subject("s1", "Diablo", "game", 1996, "Diablo 1996 game")


def test_scope_keeps_the_rest_of_the_video_alone(pid):
    plan = scene_ai.parse_plan(_shown(pid), {
        "summary": "", "answer": None, "subjects": [SUBJECT], "fills": [_fill(1), _fill(2)], "texts": [],
        "remove_fx": [{"scene": None, "type": "text_pop"}],
        "ops": [{"op": "set_scene_look", "scene_id": "scn_ai", "brightness": 0.2}]}, ["scn_text"])
    assert [w.scene_id for w in plan.wants] == ["scn_text"] and plan.ops == []
    assert plan.remove_fx == [("scn_text", "text_pop")]


def test_fill_without_subject_is_not_a_fill(pid):
    plan = scene_ai.parse_plan(_shown(pid), {"fills": [_fill(1)], "subjects": []})
    assert plan.wants == [] and plan.empty


# --- distribuição ---------------------------------------------------------------------------------------------------


def _want(n: int, start: float, **kw) -> Want:
    return Want(f"s{n}", n, start, kw.pop("seconds", 3.0), f"fala {n}", kw.pop("subject", "s1"), **kw)


def _cand(n: int, media: str = "image", subject: str = "s1", dur: float | None = None) -> Cand:
    return Cand(n, PoolItem(id=f"p{n}", tier="official", media=media, dur_s=dur, source_id=f"game:x:{n}"), Path("x"),
                subject)


def _first(plan: dict[str, list[Cand]]) -> list[int]:
    return [plan[k][0].n for k in sorted(plan)]


def test_every_scene_gets_a_different_image():
    wants = [_want(i, 3.0 * i) for i in range(1, 7)]
    assert sorted(_first(scene_media.distribute(wants, [_cand(i) for i in range(1, 9)], {}, set()))) == [1, 2, 3, 4, 5, 6]


def test_what_the_ai_chose_comes_first_and_what_it_refused_never_comes():
    wants = [_want(1, 0.0), _want(2, 3.0)]
    plan = scene_media.distribute(wants, [_cand(i) for i in range(1, 6)], {"s1": [4, 2], "s2": [4, 5]}, {1, 3})
    assert _first(plan) == [4, 5]  # o 4 já foi para a primeira
    assert all(c.n not in (1, 3) for options in plan.values() for c in options)


def test_repeats_only_far_away_when_material_is_short():
    wants = [_want(i, 4.0 * i) for i in range(1, 7)]
    first = _first(scene_media.distribute(wants, [_cand(1), _cand(2)], {}, set()))
    assert len(first) == 6 and all(a != b for a, b in zip(first, first[1:], strict=False))


def test_video_when_asked_and_the_one_that_covers_the_scene():
    cands = [_cand(1), _cand(2, "clip", dur=1.0), _cand(3, "clip", dur=4.0)]
    assert _first(scene_media.distribute([_want(1, 0.0, prefer="video", seconds=3.5)], cands, {}, set())) == [3]
    assert _first(scene_media.distribute([_want(1, 0.0, prefer="image")], cands, {}, set())) == [1]


def test_scene_prefers_its_own_subject_and_falls_back_to_the_main_one():
    cands = [_cand(1, subject="s1"), _cand(2, subject="s2")]
    assert _first(scene_media.distribute([_want(1, 0.0, subject="s2")], cands, {}, set())) == [2]
    assert _first(scene_media.distribute([_want(1, 0.0, subject="s3")], cands, {}, set())) == [1]


def test_nothing_found_leaves_the_scene_out():
    assert scene_media.distribute([_want(1, 0.0)], [], {}, set()) == {}


def test_look_answer_is_checked():
    wants = [_want(1, 0.0), _want(2, 3.0)]
    picks, drop = scene_media.parse_look(
        {"drop": [1, 2, 99, "x"], "scenes": [{"scene": 1, "picks": [2, 2, 50, 3]}, {"scene": 9, "picks": [1]}, "lixo"]},
        wants, set(range(1, 13)))
    assert picks == {"s1": [2, 3]} and drop == {1}  # escolhido não fica recusado
    _picks, drop = scene_media.parse_look({"drop": list(range(1, 13)), "scenes": []}, wants, set(range(1, 13)))
    assert drop == set()  # recusou tudo: a recusa não vale


def test_look_prompt_lists_origin_and_speech():
    doc = service.create_project(title="Diablo", style_id="curiosidades-short")
    text = scene_media.look_prompt(doc, [_want(3, 0.0, look_for="guerreiro")], [_cand(1), _cand(2, subject="")],
                                   ["folha01.jpg"], [Subject("s1", "Diablo", "game")])
    assert "- Diablo: 1" in text and "- já no acervo: 2" in text
    assert "3 · 3.0s · Diablo · “fala 3” · guerreiro" in text and "folha01.jpg" in text


def test_sheets_number_every_thumb(isolated_settings, tmp_path):
    rel = _image("library/x.png")
    cands = [replace(_cand(i), thumb=get_settings().data_dir / rel) for i in range(1, 33)]
    cands[3].thumb = tmp_path / "sumiu.png"  # miniatura que não abre não derruba a folha
    files = scene_media.sheets(cands, tmp_path)
    assert [f.name for f in files] == ["folha01.jpg", "folha02.jpg"]
    with Image.open(files[0]) as im:
        assert im.size == (5 * 256, 6 * (144 + 22))


# --- coleta ---------------------------------------------------------------------------------------------------------


def test_game_material_goes_to_the_project_pool(pid, monkeypatch):
    store = FakeStore(monkeypatch)
    doc, style = service.get_doc(pid), _style(pid)
    found = scene_media.collect(doc, style, [Subject("s1", "Diablo", "game", 1996)])
    assert len(store.saved) == 8 and len(found.cands) == 8 and [c.n for c in found.cands] == list(range(1, 9))
    items = load_pool(pid).items
    assert {i.tier for i in items} == {"official"} and all(i.editorial and i.credit == "Blizzard" for i in items)
    assert all(i.page_url == "https://www.gog.com/game/diablo" and i.topic == "Diablo" for i in items)
    again = scene_media.collect(doc, style, [Subject("s1", "Diablo", "game", 1996)])
    assert [i.id for i in again.pool.items] == [i.id for i in items]  # os mesmos ids na segunda vez


def test_what_the_project_already_had_stays_with_the_same_id(pid, monkeypatch):
    FakeStore(monkeypatch, images=2)
    save_pool(pid, Pool(items=[PoolItem(id="p7", tier="own", media="image", path=_image("uploads/a.png"),
                                        source_id="acervo:a.png")], ids={"acervo:a.png": "p7"}, next_id=8))
    found = scene_media.collect(service.get_doc(pid), _style(pid), [Subject("s1", "Diablo", "game", 1996)])
    assert [i.id for i in found.pool.items] == ["p7", "p8", "p9"]
    assert {c.item.id: c.subject for c in found.cands} == {"p7": "", "p8": "s1", "p9": "s1"}


def test_another_game_of_the_series_does_not_enter(pid, monkeypatch):
    FakeStore(monkeypatch, games=[game_media.Game("steam", "2", "Diablo IV", 2023, "https://x", "Blizzard", 0.4)])
    found = scene_media.collect(service.get_doc(pid), _style(pid), [Subject("s1", "Diablo", "game", 1996)])
    assert found.cands == [] and any("Não achei Diablo" in n for n in found.notes)


def test_the_same_game_of_another_year_enters_when_there_is_no_other(pid, monkeypatch):
    port = game_media.Game("steam", "3", "Grand Theft Auto V Enhanced", 2025, "https://x", "Rockstar Games", 0.5)
    other = game_media.Game("steam", "4", "Grand Theft Auto V: Outra", 2022, "https://y", "Rockstar Games", 0.5)
    asked = [Subject("s1", "GTA V", "game", 2013)]
    FakeStore(monkeypatch, images=3, games=[port, other])
    found = scene_media.collect(service.get_doc(pid), _style(pid), asked)
    assert len(found.cands) == 3 and {c.item.page_url for c in found.cands} == {"https://x"}
    assert any("é de 2025" in n and "é de 2013" in n for n in found.notes)
    # com o do ano certo na loja, o outro nem entra
    right = game_media.Game("gog", "5", "Grand Theft Auto V", 2013, "https://z", "Rockstar Games", 1.0)
    FakeStore(monkeypatch, images=3, games=[right, port])
    items = scene_media.game_items(asked[0], _style(pid), [])
    assert {i["page_url"] for i in items} == {"https://z"}


def test_store_down_is_a_note_not_an_error(pid, monkeypatch):
    def down(name, *, year=None, http=None):
        raise game_media.GameMediaError("as lojas não responderam")

    monkeypatch.setattr(scene_media.game_media, "search", down)
    found = scene_media.collect(service.get_doc(pid), _style(pid), [Subject("s1", "Diablo", "game", 1996)])
    assert found.cands == [] and any("não responderam" in n for n in found.notes)


def test_bad_download_does_not_lose_the_others(pid, monkeypatch):
    store = FakeStore(monkeypatch)
    real = store._save

    def flaky(game, image, *, http=None):
        if image.url.endswith("/3.jpg"):
            raise game_media.GameMediaError("a imagem não baixou")
        return real(game, image, http=http)

    monkeypatch.setattr(scene_media.game_media, "save_image", flaky)
    found = scene_media.collect(service.get_doc(pid), _style(pid), [Subject("s1", "Diablo", "game", 1996)])
    assert len(found.cands) == 7


def test_stock_photos_never_stand_for_a_game_or_a_person(pid, monkeypatch):
    FakeStore(monkeypatch, games=[])
    items = [{"tier": tier, "media": "image", "desc": tier, "url": "", "page_url": "", "source_id": f"{tier}:1",
              "topic": "x", "path": _image(f"uploads/{tier}.png")} for tier in ("stock", "free")]
    monkeypatch.setattr(scene_media, "free_items", lambda subject, orientation, http=None: [dict(i) for i in items])
    monkeypatch.setattr(scene_media, "official_items", lambda *a, **kw: [])
    doc, style = service.get_doc(pid), _style(pid)
    found = scene_media.collect(doc, style, [Subject("s1", "Diablo", "game", 1996)])
    assert [c.item.tier for c in found.cands] == ["free"]
    found = scene_media.collect(doc, style, [Subject("s2", "Irvine", "place")])
    assert {c.item.tier for c in found.cands} == {"stock", "free"}


def test_web_search_only_when_the_rest_is_not_enough(pid, monkeypatch):
    FakeStore(monkeypatch, images=8)
    asked: list[list[str]] = []
    monkeypatch.setattr(scene_media, "official_items", lambda doc, subjects, **kw: asked.append([s.name for s in subjects]) or [])
    doc, style = service.get_doc(pid), _style(pid)
    subjects = [Subject("s1", "Diablo", "game", 1996), Subject("s2", "David Brevik", "person")]
    scene_media.collect(doc, style, subjects, need=8)
    assert asked == []  # as imagens do jogo já cobrem as 8 cenas
    scene_media.collect(doc, style, subjects, need=20)
    assert asked == [["David Brevik"]]
    scene_media.collect(doc, style, subjects[1:], need=1)  # o pedido é só da pessoa
    assert asked[-1] == ["David Brevik"]


def test_the_same_shot_cut_many_times_shows_up_twice_at_most():
    def item(i: int, dhash: str, media: str = "clip") -> tuple[PoolItem, str]:
        return PoolItem(id=f"p{i}", tier="official", media=media, dhash=dhash, source_id=f"game:{i}"), "s1"

    same, other = "f0f0f0f0f0f0f0f0", "0123456789abcdef"
    listed = [item(1, same), item(2, same), item(3, same), item(4, other), item(5, same, "image"), item(6, "")]
    assert [i.id for i, _s in scene_media.unlike(listed)] == ["p1", "p2", "p4", "p5", "p6"]


def test_black_bars_are_cut_and_dark_scenes_are_not():
    def frame(x0: int, x1: int, y0: int = 0, y1: int = 180) -> np.ndarray:
        out = np.zeros((180, 320), dtype=np.uint8)
        out[y0:y1, x0:x1] = 140
        return out

    assert clips.bars_box([frame(40, 280)]) == (0.125, 0.0, 0.75, 1.0)  # 4:3 dentro de 16:9
    assert clips.bars_box([frame(0, 320, 24, 156)]) == (0.0, 0.1333, 1.0, 0.7333)  # cinema
    assert clips.bars_box([frame(0, 320)]) is None and clips.bars_box([]) is None
    assert clips.bars_box([frame(0, 200)]) is None  # escuro de um lado só: é imagem
    assert clips.bars_box([frame(150, 170, 80, 100)]) is None  # quase tudo preto: fade
    assert clips.bars_box([frame(40, 280), frame(0, 320)]) is None  # só um quadro é que tinha tarja


def test_store_footage_fills_the_short(isolated_settings, monkeypatch):
    made: list[dict] = []
    monkeypatch.setattr(clips, "make_proxy", lambda src, a, dur, out, **kw: made.append(kw) or out)
    monkeypatch.setattr(clips, "content_box", lambda src, a, dur: (0.125, 0.0, 0.75, 1.0))
    src = get_settings().data_dir / "v.mp4"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b"x" * 100)
    size = {"width": 1080, "height": 1920, "fps": 30, "src_w": 1920, "src_h": 1080}
    plain = clips.proxy_for_project(src, 0.0, 3.0, "prj_x", **size)
    filled = clips.proxy_for_project(src, 0.0, 3.0, "prj_x", fill=True, **size)
    assert plain != filled and [m["fit"] for m in made] == ["blur", "cover"]
    assert made[0]["crop"] is None and made[1]["crop"] == (0.125, 0.0, 0.75, 1.0)
    assert clips.proxy_filter(1080, 1920, 30, 0.0, "cover", (0.125, 0.0, 0.75, 1.0)).startswith(
        "crop=iw*0.7500:ih*1.0000:iw*0.1250:ih*0.0000,scale=1080:1920")


def test_store_picture_fills_the_short_and_keeps_the_long_as_it_was(pid, monkeypatch):
    FakeStore(monkeypatch, images=1)
    doc, style = service.get_doc(pid), _style(pid)
    item = scene_media.collect(doc, style, [Subject("s1", "Diablo", "game", 1996)]).pool.items[0]
    assert media_pool.materialize(item, doc, style).fit == "cover"
    long = get_style("curiosidades-longo")
    assert media_pool.materialize(item, doc, long).fit is None


# --- o trabalho inteiro (offline: LLM de regras, sem visão) ---------------------------------------------------------


def test_fix_fills_only_what_was_missing_in_one_version(pid, monkeypatch):
    FakeStore(monkeypatch)
    before = service.get_doc(pid)
    version = service.get_project_row(pid)["current_version"]
    out = scene_ai.run(pid, fix=True)
    doc = service.get_doc(pid)
    assert out["version"] == version + 1 and out["before"] == version and out["filled"] == 5 and out["left"] == 0
    assert out["changed"] == ["scn_stock", "scn_text", "scn_stat", "scn_ai", "scn_quote"]
    shown = {s.id: s.visual.media for s in doc.scenes}
    used = [shown[i].pool_id for i in out["changed"]]
    assert len(set(used)) == 5 and all(shown[i].tier == "official" for i in out["changed"])
    assert doc.scene("scn_text").kind == "image"  # o cartão de texto vira a imagem
    assert doc.scene("scn_quote").kind == "quote"  # a citação fica, com a imagem atrás
    assert doc.scene("scn_stat").kind == "stat" and doc.scene("scn_stat").card == before.scene("scn_stat").card
    for same in ("scn_ok", "scn_lock"):
        assert doc.scene(same) == before.scene(same)
    assert "imagem ou vídeo de Diablo" in out["summary"]
    assert service.list_versions(pid)[0]["message"].startswith("IA: 5 cenas ganharam")


def test_scenes_that_repeated_the_old_picture_are_filled_too(pid, monkeypatch):
    FakeStore(monkeypatch)
    doc = service.get_doc(pid)
    for sid in ("scn_text", "scn_ai"):  # repetem a foto de banco da primeira cena
        doc.scene(sid).kind = "image"
        doc.scene(sid).visual = Visual(type="none", reuse_of="scn_stock")
    service.commit(pid, doc, "repetem")
    out = scene_ai.run(pid, fix=True)
    assert out["left"] == 0 and not any("você mudou" in n for n in out["notes"])
    assert {"scn_stock", "scn_text", "scn_ai"} <= set(out["changed"])


def test_summary_names_only_what_really_entered(pid, monkeypatch):
    store = FakeStore(monkeypatch)
    plan = scene_ai.Plan(subjects=[Subject("s1", "Diablo", "game", 1996), Subject("s2", "Rogue", "game", 1980)],
                         wants=[Want("scn_ai", 4, 0.0, 2.0, "fala", "s1"), Want("scn_text", 2, 3.0, 2.0, "fala", "s2")])
    monkeypatch.setattr(scene_ai, "ask_plan", lambda *a, **kw: plan)
    monkeypatch.setattr(scene_media.game_media, "search",
                        lambda name, *, year=None, http=None: store.games if name == "Diablo" else [])
    out = scene_ai.run(pid, fix=True)
    assert out["summary"] == "2 cenas ganharam imagem ou vídeo de Diablo"


def test_undo_is_going_back_to_before(pid, monkeypatch):
    FakeStore(monkeypatch)
    before = service.get_doc(pid)
    out = scene_ai.run(pid, fix=True)
    service.checkout(pid, out["before"])
    assert service.get_doc(pid).scenes == before.scenes


def test_fix_again_finds_nothing_to_do(pid, monkeypatch):
    FakeStore(monkeypatch)
    scene_ai.run(pid, fix=True)
    out = scene_ai.run(pid, fix=True)
    assert out["version"] is None and "Nada para ajustar" in out["summary"]


def test_order_in_words_with_the_scene_chosen(pid, monkeypatch):
    FakeStore(monkeypatch)
    out = scene_ai.run(pid, "põe gameplay do jogo aqui", scene_ids=["scn_ai"])
    assert out["changed"] == ["scn_ai"] and out["filled"] == 1


def test_remove_memes_and_texts(pid):
    doc = service.get_doc(pid)
    doc.scene("scn_ok").fx = [FxEvent(type="meme", at="criador", params={"lib_id": "x"}, origin="planner"),
                              FxEvent(type="sfx", at="criador", params={"kind": "pop", "purpose": "gag"}),
                              FxEvent(type="meme", at="jogo", params={"lib_id": "y"}, origin="user")]
    service.commit(pid, doc, "memes")
    out = scene_ai.run(pid, "tire os memes")
    fx = service.get_doc(pid).scene("scn_ok").fx
    assert out["changed"] == ["scn_ok"] and not [e for e in fx if e.type == "meme" and not e.off]
    assert not [e for e in fx if e.type == "sfx" and not e.off]  # o som do meme sai junto
    out = scene_ai.run(pid, "menos texto na tela")
    assert "scn_quote" in out["changed"] and not service.get_doc(pid).scene("scn_quote").card.headline


def test_ops_still_work(pid):
    out = scene_ai.run(pid, "deixa a cena 4 mais escura")
    assert out["changed"] == ["scn_ai"] and service.get_doc(pid).scene("scn_ai").look.brightness < 0


def test_request_it_does_not_understand_says_so_and_changes_nothing(pid):
    version = service.get_project_row(pid)["current_version"]
    out = scene_ai.run(pid, "blablabla")
    assert out["version"] is None and out["summary"] and service.get_project_row(pid)["current_version"] == version


def test_scene_the_user_changed_meanwhile_is_left_alone(pid, monkeypatch):
    FakeStore(monkeypatch)
    real = scene_media.attach

    def slow(doc, style, plan, **kw):
        media = real(doc, style, plan, **kw)
        now = service.get_doc(pid)
        now.scene("scn_text").kind = "title"  # o usuário mexeu
        now.scene("scn_ai").locked = True  # e travou outra
        service.commit(pid, now, "mudança do usuário")
        return media

    monkeypatch.setattr(scene_media, "attach", slow)
    out = scene_ai.run(pid, fix=True)
    doc = service.get_doc(pid)
    assert out["changed"] == ["scn_stock", "scn_stat", "scn_quote"]
    assert doc.scene("scn_text").kind == "title" and doc.scene("scn_ai").visual.media is None
    assert any("você mudou" in n for n in out["notes"]) and any("sem material novo" in n for n in out["notes"])
    service.checkout(pid, out["before"])
    assert service.get_doc(pid).scene("scn_text").kind == "title"  # desfazer não apaga a mudança do usuário


def test_user_edits_in_other_scenes_survive(pid, monkeypatch):
    FakeStore(monkeypatch)
    doc = service.get_doc(pid)
    doc.scene("scn_ok").shots = [SubShot(origin="user"), SubShot(at="criador", origin="user", motion="push")]
    doc.scene("scn_ok").fx = [FxEvent(type="punch", at="criador", origin="user", params={"scale": 1.4})]
    service.commit(pid, doc, "edição minha")
    scene_ai.run(pid, fix=True)
    assert service.get_doc(pid).scene("scn_ok") == doc.scene("scn_ok")


def test_one_that_does_not_open_gives_way_to_the_next(pid, monkeypatch):
    FakeStore(monkeypatch)
    doc, style = service.get_doc(pid), _style(pid)
    found = scene_media.collect(doc, style, [Subject("s1", "Diablo", "game", 1996)])
    (get_settings().data_dir / found.cands[0].item.path).unlink()
    media = scene_media.attach(doc, style, {"scn_ai": found.cands[:2], "scn_text": found.cands[:1]})
    assert media["scn_ai"].pool_id == found.cands[1].item.id and "scn_text" not in media


def test_cancel_stops_before_changing_anything(pid, monkeypatch):
    FakeStore(monkeypatch)
    version = service.get_project_row(pid)["current_version"]
    with pytest.raises(BuildCancelled):
        scene_ai.run(pid, fix=True, cancelled=lambda: True)
    assert service.get_project_row(pid)["current_version"] == version


def test_review_is_recomputed(pid, monkeypatch):
    FakeStore(monkeypatch)
    service.update_settings(pid, {"storyboard_review": {"counts": {"budget": 4}, "issues": [
        {"code": "tipografico", "severity": "aviso", "message": "Cena 2: ficou cartão tipográfico", "scene_id": None}]}})
    out = scene_ai.run(pid, fix=True)
    review = service.get_project_row(pid)["settings"]["storyboard_review"]
    assert review["version"] == out["version"] and review["counts"]["scenes"] == 7
    assert not any("cartão tipográfico" in i["message"] for i in review["issues"])


def test_progress_tells_what_it_is_doing(pid, monkeypatch):
    FakeStore(monkeypatch)
    said: list[tuple[float, str]] = []
    scene_ai.run(pid, fix=True, say=lambda f, m: said.append((f, m)))
    texts = [m for _f, m in said]
    assert texts[0] == "Vendo o que falta" and texts[-1] == "Pronto"
    assert any("Procurando imagens de Diablo" in m for m in texts) and any("Escolhendo entre 8" in m for m in texts)
    assert all(0 <= f <= 1 for f, _m in said)


def test_worth_fixing_needs_a_quarter_of_the_scenes(pid):
    doc, style = service.get_doc(pid), _style(pid)
    assert scene_ai.worth_fixing(doc, style)
    other = doc.model_copy(deep=True)
    other.art = ArtDirection(genre="curiosidades")
    assert not scene_ai.worth_fixing(other, style)  # nos outros gêneros, só pelo botão
    for sid in ("scn_stock", "scn_text", "scn_stat", "scn_ai"):
        doc.scene(sid).visual.media = doc.scene("scn_ok").visual.media
        doc.scene(sid).kind = "image"
    assert not scene_ai.worth_fixing(doc, style)


# --- rota e job -----------------------------------------------------------------------------------------------------


def test_route_refuses_what_cannot_run(client, pid):
    url = f"/api/projects/{pid}/scene-ai"
    assert client.post(url, json={"instruction": " "}).status_code == 422
    assert client.post("/api/projects/prj_nada/scene-ai", json={"fix": True}).status_code == 404
    assert client.post(url, json={"instruction": "troque", "scene_ids": ["scn_sumiu"]}).status_code == 409
    empty = service.create_project(title="Vazio", style_id="curiosidades-short")
    assert client.post(f"/api/projects/{empty.id}/scene-ai", json={"fix": True}).status_code == 409


def test_route_starts_the_job_and_one_at_a_time(client, pid, monkeypatch):
    from studio.api import routes_scene_ai

    started: list[tuple] = []

    class Runner:
        def submit(self, kind, payload, project_id):
            started.append((kind, payload, project_id))
            return {"id": "job_x", "kind": kind}

    monkeypatch.setattr(routes_scene_ai, "get_runner", lambda: Runner())
    body = {"instruction": "  troque   as fotos ", "scene_ids": ["scn_ai", "scn_sumiu"]}
    assert client.post(f"/api/projects/{pid}/scene-ai", json=body).json()["id"] == "job_x"
    assert started == [("scene_ai", {"instruction": "troque as fotos", "scene_ids": ["scn_ai"], "fix": False}, pid)]
    monkeypatch.setattr(routes_scene_ai, "list_jobs",
                        lambda project_id, limit=100: [{"kind": "storyboard", "status": "running"}])
    assert client.post(f"/api/projects/{pid}/scene-ai", json=body).status_code == 409


def test_job_is_registered_and_runs(pid, monkeypatch):
    from studio.workers import jobs

    FakeStore(monkeypatch)
    ran = jobs.get_runner().submit("scene_ai", {"fix": True}, pid, run_inline=True)
    done = jobs.get_job(ran["id"])
    assert done["status"] == "done", done["error"]
    assert done["result"]["filled"] == 5


def test_storyboard_fixes_itself_only_online(pid, monkeypatch):
    from studio.workers import tasks

    class Ctx:
        job_id = None

        def cancelled(self):
            return False

        def progress(self, fraction, message=""):
            return None

    called: list[dict] = []
    monkeypatch.setattr(scene_ai, "run", lambda project_id, **kw: called.append(kw) or {
        "summary": "ok", "filled": 3, "version": 9, "before": 8, "left": 0, "notes": []})
    doc, style = service.get_doc(pid), _style(pid)
    assert tasks._auto_fix(Ctx(), pid, doc, style) is None and not called  # offline
    monkeypatch.setattr(get_settings(), "offline", False)
    assert tasks._auto_fix(Ctx(), pid, doc, style) == {"summary": "ok", "filled": 3, "version": 9, "before": 8, "left": 0}
    assert called[0]["fix"] is True

    def broken(project_id, **kw):
        raise RuntimeError("sem rede")

    monkeypatch.setattr(scene_ai, "run", broken)
    assert tasks._auto_fix(Ctx(), pid, doc, style) is None  # as cenas do storyboard continuam valendo
