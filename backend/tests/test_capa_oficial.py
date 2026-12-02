"""Capa de vídeo em que toda imagem é material oficial (Short do Diablo, 01/12/2026): a capa saía um degradê liso, sem
imagem do jogo e sem aviso. Sem liberar, ela continua lisa, mas avisa; liberada (no projeto, no canal ou no estilo),
sai com um quadro oficial do próprio vídeo. O estilo Games já vem liberado (decisão do usuário, 01/12)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from studio.config import get_settings
from studio.core.project import service
from studio.core.project.document import (
    CHANNEL_THUMBS_KEY,
    BgLayer,
    MediaRef,
    PackageCandidate,
    PackageDoc,
    ProjectDoc,
    Scene,
    Segment,
    TextLayer,
    ThumbLayers,
    Visual,
    effective_allow_editorial,
)
from studio.core.styles.library import get_style, load_presets
from studio.core.styles.schema import policy_warnings
from studio.db import session_scope
from studio.models import Channel
from studio.workers import tasks
from studio.workers.pipeline import build
from studio.workers.pipeline.build import _bare_builder
from studio.workers.visual import thumbs

LANG = "pt-BR"
STYLE = "curiosidades-short"  # não libera material oficial na capa
GAMES = "games-cultura-pop-short"  # libera
GREEN, BLUE = (30, 200, 60), (20, 40, 230)


def _img(name: str, size: tuple[int, int], color: tuple[int, int, int], *, flat: bool = False) -> str:
    """Imagem com contraste (metade de baixo preta), para contar como quadro que se lê; `flat`: cor lisa."""
    rel = f"uploads/prj_fontes/media/{name}.jpg"
    path = get_settings().data_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    if not flat:
        ImageDraw.Draw(im).rectangle((0, size[1] * 2 // 3, size[0], size[1]), fill=(0, 0, 0))
    im.save(path, quality=95)
    return rel


def _official(rel: str, kind: str = "official") -> Visual:
    return Visual(type="none", media=MediaRef(kind=kind, source="link", asset=rel, credit="Blizzard Entertainment, Inc.",
                                              page_url="https://www.gog.com/game/diablo", tier="official"))


def _candidate(cid: str = "pkc_a", words: str = "UMA TARDE") -> PackageCandidate:
    return PackageCandidate(id=cid, title="Diablo quase foi um jogo POR TURNOS", thumb_text=words,
                            layers=ThumbLayers(template="livre", background=BgLayer(kind="gradient", ref="vice"),
                                               text=TextLayer(words=words, pos="center"), logo="none"))


def _project(visuals: list[Visual], *, style: str = STYLE, channel_id: str | None = None, locked: bool = True) -> str:
    doc = service.create_project(title="Diablo", style_id=style, topic="Diablo", channel_id=channel_id,
                                 languages=[LANG])
    doc = service.get_doc(doc.id)
    doc.segments = [Segment(id="seg_a", text={LANG: "Diablo quase foi por turnos."})]
    doc.scenes = [Scene(id=f"scn_{i}", segment_id="seg_a", part=i, parts=len(visuals), visual=v)
                  for i, v in enumerate(visuals)]
    doc.package = PackageDoc(candidates=[_candidate()], chosen_id="pkc_a", locked=locked)
    service.commit(doc.id, doc, "pronto")
    return doc.id


def _only_official() -> list[Visual]:
    """Como no Diablo: a 1ª cena é um quadro escuro; a 2ª enche a tela em pé; a 3ª é deitada."""
    return [_official(_img("escuro", (960, 1706), (6, 6, 6), flat=True)),
            _official(_img("espada", (960, 1706), GREEN), kind="clip"),
            _official(_img("tela", (1440, 1080), BLUE))]


def _cover(pid: str, doc: ProjectDoc | None = None) -> tuple[tuple[int, int, int], list[str]]:
    """(cor do alto da capa do render, avisos do build)."""
    doc = doc or service.get_doc(pid)
    builder = _bare_builder(pid, "final", doc)
    rel = builder.thumbnail(LANG, {s.id: s.visual.media.asset for s in doc.scenes if s.visual.media})
    with Image.open(get_settings().data_dir / rel) as im:
        assert im.size == (1080, 1920)
        return im.convert("RGB").getpixel((540, 120)), builder.warnings


def _is_green(px: tuple[int, int, int]) -> bool:
    return px[1] > 100 and px[1] > px[0] * 2 and px[1] > px[2] * 2


def _is_gradient(px: tuple[int, int, int]) -> bool:
    return px[2] > px[1] + 20 and px[0] < 160 and px[1] < 60  # o alto do degradê "vice": roxo


def _allow(pid: str, value: bool | None) -> ProjectDoc:
    doc = service.get_doc(pid)
    doc.thumbnail.allow_editorial = value
    service.commit(pid, doc, "Pacote: teste")
    return service.get_doc(pid)


# --- o caso real ----------------------------------------------------------------------------------------------------
def test_only_official_material_without_permission_is_plain_but_says_so():
    pid = _project(_only_official())
    px, warnings = _cover(pid)
    assert _is_gradient(px)
    assert thumbs.COVER_BLOCKED in warnings  # antes: nenhum aviso
    state = thumbs.get_state(pid, LANG)["cover"]
    assert state == {"state": "blocked", "by": "style", "credit": "Blizzard Entertainment, Inc.", "what": "game"}


def test_allowed_in_the_project_the_cover_shows_the_game():
    pid = _project(_only_official())
    _allow(pid, True)
    px, warnings = _cover(pid)
    assert _is_green(px) and thumbs.COVER_BLOCKED not in warnings
    state = thumbs.get_state(pid, LANG)["cover"]
    assert state["state"] == "official" and state["by"] == "project"


def test_games_style_puts_the_game_on_the_cover_of_every_video():
    pid = _project(_only_official(), style=GAMES)
    px, warnings = _cover(pid)
    assert _is_green(px) and thumbs.COVER_BLOCKED not in warnings
    assert thumbs.get_state(pid, LANG)["cover"] == {"state": "official", "by": "style", "what": "game",
                                                    "credit": "Blizzard Entertainment, Inc."}
    # dá para tirar só deste vídeo, e o canal que proíbe vale mais que o estilo
    px, warnings = _cover(pid, _allow(pid, False))
    assert _is_gradient(px) and thumbs.COVER_BLOCKED in warnings
    with session_scope() as s:
        s.add(Channel(id="chn_nao", name="Sem oficial", settings={},
                      style_bible={CHANNEL_THUMBS_KEY: {"allow_editorial": False}}))
    pid = _project(_only_official(), style=GAMES, channel_id="chn_nao")
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "blocked"
    # imagem livre continua na frente
    free = Visual(media=MediaRef(kind="photo", source="commons", license="CC0", asset=_img("f", (960, 1706), BLUE)))
    pid = _project([*_only_official(), free], style=GAMES)
    assert not _is_green(_cover(pid)[0]) and thumbs.get_state(pid, LANG)["cover"]["state"] == "ok"


def test_only_the_games_preset_is_released_and_it_tells_the_risk():
    released = sorted(sid for sid, style in load_presets().items() if style.thumbnail.allow_editorial)
    assert released == [GAMES]
    assert any("Material oficial na capa" in w for w in policy_warnings(get_style(GAMES)))
    assert not any("Material oficial na capa" in w for w in policy_warnings(get_style(STYLE)))


def test_project_choice_wins_over_channel_and_channel_over_style():
    on, off = {CHANNEL_THUMBS_KEY: {"allow_editorial": True}}, {CHANNEL_THUMBS_KEY: {"allow_editorial": False}}
    assert effective_allow_editorial(False, off, True) is True
    assert effective_allow_editorial(True, on, False) is False
    assert effective_allow_editorial(True, off) is False and effective_allow_editorial(False, on, None) is True
    doc = ProjectDoc(id="prj_x", title="t", style_id=STYLE)
    style = get_style(STYLE)
    assert thumbs.allow_editorial(doc, style, {}) is False
    doc.thumbnail.allow_editorial = True
    assert thumbs.allow_editorial(doc, style, off) is True


# --- que quadro ------------------------------------------------------------------------------------------------------
def test_cover_frame_is_the_first_readable_one_that_fills_the_screen():
    pid = _project(_only_official())
    doc = service.get_doc(pid)
    images = thumbs.scene_images(service.get_project_row(pid), doc, LANG)
    assert thumbs.cover_scene(doc, images) is None  # nada liberado
    assert thumbs.cover_scene(doc, images, allow=True) == "scn_1"  # a 0 é escura; a 1 enche a tela em pé
    doc.scenes = [doc.scenes[0], doc.scenes[2]]
    assert thumbs.cover_scene(doc, images, allow=True) == "scn_2"  # sem quadro em pé: o 1º que se lê
    doc.scenes = [doc.scenes[0]]
    assert thumbs.cover_scene(doc, images, allow=True) == "scn_0"  # só o escuro: melhor que o degradê
    doc.thumbnail.scene_id = "scn_0"
    doc.scenes = service.get_doc(pid).scenes
    assert thumbs.cover_scene(doc, images, allow=True) == "scn_0"  # a fixada pelo usuário vale


def test_free_image_comes_before_official_even_when_allowed():
    free = Visual(type="stock", media=MediaRef(kind="photo", source="commons", license="CC0",
                                               asset=_img("livre", (960, 1706), BLUE)))
    pid = _project([*_only_official(), free])
    doc = _allow(pid, True)
    images = thumbs.scene_images(service.get_project_row(pid), doc, LANG)
    assert thumbs.cover_scene(doc, images, allow=True) == "scn_3"
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "ok"  # nada a avisar: a capa não usa material oficial
    # a fixada é oficial e não está liberada: fica a imagem livre, nunca a capa lisa. E sem aviso: a capa tem imagem, e
    # o botão só trocaria a livre pela oficial
    doc.thumbnail.scene_id, doc.thumbnail.allow_editorial = "scn_1", None
    service.commit(pid, doc, "cena fixada")
    assert thumbs.cover_scene(doc, images) == "scn_3"
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "ok"
    assert thumbs.COVER_BLOCKED not in _cover(pid)[1]
    # liberada, a fixada pelo usuário vale (como sempre valeu no canal que libera)
    _allow(pid, True)
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "official"


def _press(name: str, color: tuple[int, int, int] = GREEN) -> Visual:
    return Visual(type="none", media=MediaRef(kind="news", source="link", asset=_img(name, (960, 1706), color),
                                              credit="IGN Brasil", editorial=True, page_url="https://br.ign.com/x"))


def test_press_photo_only_goes_on_the_cover_when_the_user_asks_in_this_video():
    """Vídeo só com foto de imprensa: também saía liso e calado. O estilo e o canal liberam só o material oficial; a
    foto de imprensa, só o botão deste vídeo."""
    pid = _project([_press("jornal")])
    state = thumbs.get_state(pid, LANG)["cover"]
    assert (state["state"], state["what"], state["credit"]) == ("blocked", "other", "IGN Brasil")
    assert thumbs.COVER_BLOCKED in _cover(pid)[1]
    doc = service.get_doc(pid)
    doc.style_overrides = {"thumbnail": {"allow_editorial": True}}
    service.commit(pid, doc, "estilo libera o oficial")
    px, warnings = _cover(pid)
    assert _is_gradient(px) and thumbs.COVER_BLOCKED in warnings
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "blocked"
    px, warnings = _cover(pid, _allow(pid, True))
    assert _is_green(px) and thumbs.COVER_BLOCKED not in warnings
    # com material oficial no vídeo, a foto de imprensa nunca passa na frente
    pid = _project([_press("jornal2", BLUE), *_only_official()])
    assert _is_green(_cover(pid, _allow(pid, True))[0])


def test_taking_the_image_off_holds_on_the_old_cover_too():
    """"Tirar da capa" vale também com o pacote destravado, em que a capa sai pela cena (ela caía na 1ª oficial)."""
    pid = _project(_only_official(), locked=False)
    doc = service.get_doc(pid)
    images = thumbs.scene_images(service.get_project_row(pid), doc, LANG)
    assert _bare_builder(pid, "final", doc).default_thumbnail_scene(images) == "scn_0"  # como antes
    assert thumbs.default_specs(doc, "sem-texto", LANG, images, 1)[0]["scene_id"] == "scn_0"
    doc.thumbnail.allow_editorial = False
    assert _bare_builder(pid, "final", doc).default_thumbnail_scene(images) is None
    assert thumbs.default_specs(doc, "sem-texto", LANG, images, 1)[0]["scene_id"] is None


def test_background_chosen_by_hand_that_is_official_also_warns():
    pid = _project(_only_official())
    doc = service.get_doc(pid)
    doc.package.candidates[0].layers.background = BgLayer(kind="media", ref="media:scn_2")
    service.commit(pid, doc, "fundo: cena 3")
    _, warnings = _cover(pid)
    assert thumbs.COVER_BLOCKED in warnings
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "blocked"
    assert thumbs.get_state(_project([_official(_img("x", (64, 64), GREEN))], locked=False), LANG)["cover"] is None


def test_kit_with_only_blocked_frames_does_not_hold_the_gradient(isolated_settings):
    with session_scope() as s:
        s.add(Channel(id="chn_kit", name="Kit", settings={}, style_bible={}))
    kit = isolated_settings.library_dir / "thumbkit" / "chn_kit"
    kit.mkdir(parents=True)
    (kit / "thumbkit.json").write_text('{"items": [{"id": "of", "kind": "frame", "file": "of.jpg", "editorial": true}]}',
                                       encoding="utf-8")
    free = Visual(media=MediaRef(kind="photo", source="commons", license="CC0", asset=_img("l", (960, 1706), GREEN)))
    pid = _project([free], channel_id="chn_kit")
    assert _is_green(_cover(pid)[0])  # o degradê não foi escolha: o kit não tinha quadro para o pacote usar
    # só com material oficial, o botão do vídeo resolve também neste canal
    pid = _project(_only_official(), channel_id="chn_kit")
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "blocked"
    assert _is_green(_cover(pid, _allow(pid, True))[0])
    # o canal que libera tinha o quadro oficial para escolher: aí o degradê foi escolha e fica
    with session_scope() as s:
        s.get(Channel, "chn_kit").style_bible = {CHANNEL_THUMBS_KEY: {"allow_editorial": True}}
    assert _is_gradient(_cover(_project(_only_official(), channel_id="chn_kit"))[0])


# --- prévias e miniaturas do A/B -------------------------------------------------------------------------------------
def test_package_preview_follows_the_permission_with_a_new_file_name():
    pid = _project(_only_official())
    tasks.render_package_thumbs(pid)
    before = service.get_doc(pid).package.candidates[0].image
    _allow(pid, True)
    tasks.render_package_thumbs(pid)
    cand = service.get_doc(pid).package.candidates[0]
    assert cand.image != before  # o endereço muda, senão o navegador mostra a prévia velha
    with Image.open(get_settings().data_dir / cand.image) as im:
        assert _is_green(im.convert("RGB").getpixel((540, 120)))
    assert cand.layers.background.kind == "gradient"  # as camadas guardadas do candidato não mudam


def test_package_says_which_previews_are_from_before_the_images(client, jobs):
    """No estilo Games o pacote nasce antes das imagens: a prévia é o degradê e a capa já sai com o jogo. A tela pede as
    prévias de novo sozinha, só as que mudaram."""
    pid = _project([Visual(type="none")], style=GAMES)
    tasks.render_package_thumbs(pid)  # antes das imagens
    assert client.get(f"/api/projects/{pid}/package").json()["outdated"] == []
    doc = service.get_doc(pid)
    doc.scenes[0].visual = _official(_img("espada", (960, 1706), GREEN))
    service.commit(pid, doc, "imagens chegaram")
    body = client.get(f"/api/projects/{pid}/package").json()
    assert body["cover"]["state"] == "official" and [o["id"] for o in body["outdated"]] == ["pkc_a"]
    r = client.post(f"/api/projects/{pid}/package/thumbs", json={"candidate_ids": ["pkc_a"], "quiet": True})
    assert r.status_code == 200 and jobs == [("package_thumbs", {"candidate_ids": ["pkc_a"], "quiet": True}, pid)]
    tasks.render_package_thumbs(pid, ["pkc_a"])
    cand = service.get_doc(pid).package.candidates[0]
    assert cand.image.endswith("/" + body["outdated"][0]["name"])
    assert client.get(f"/api/projects/{pid}/package").json()["outdated"] == []
    # fora do material oficial, nada muda: a prévia de antes das imagens livres continua como sempre foi
    free = Visual(media=MediaRef(kind="photo", source="commons", license="CC0", asset=_img("f", (960, 1706), BLUE)))
    pid = _project([Visual(type="none")])
    tasks.render_package_thumbs(pid)
    doc = service.get_doc(pid)
    doc.scenes[0].visual = free
    service.commit(pid, doc, "imagem livre")
    assert client.get(f"/api/projects/{pid}/package").json()["outdated"] == []


def test_ab_thumbnails_use_the_same_background_as_the_cover():
    pid = _project(_only_official())
    plain = thumbs.make_variants(pid, LANG)
    assert plain["stale"] is False
    _allow(pid, True)
    assert thumbs.get_state(pid, LANG)["stale"] is True  # até gerar de novo, o envio usa a capa do vídeo
    done = thumbs.make_variants(pid, LANG)
    assert done["stale"] is False
    with Image.open(get_settings().data_dir / done["variants"][0]["path"]) as im:
        assert _is_green(im.convert("RGB").getpixel((540, 120)))


def test_ab_thumbnail_with_a_background_chosen_by_hand_also_goes_stale_with_the_permission():
    pid = _project(_only_official())
    doc = service.get_doc(pid)
    doc.package.candidates[0].layers.background = BgLayer(kind="media", ref="media:scn_1")
    service.commit(pid, doc, "fundo: cena 2")
    assert thumbs.make_variants(pid, LANG)["stale"] is False  # lisa: o fundo escolhido foi recusado
    _allow(pid, True)
    assert thumbs.get_state(pid, LANG)["stale"] is True  # senão a lisa iria no envio
    done = thumbs.make_variants(pid, LANG)
    with Image.open(get_settings().data_dir / done["variants"][0]["path"]) as im:
        assert done["stale"] is False and _is_green(im.convert("RGB").getpixel((540, 120)))


def test_ab_base_of_projects_outside_this_rule_does_not_change():
    """Pacote sem imagem no vídeo, ou com fundo escolhido: a base guardada das miniaturas continua igual à de antes
    (nada fica "desatualizado" à toa)."""
    pid = _project([Visual(type="none")])
    doc, style = service.get_doc(pid), get_style(STYLE)
    assert "cover" not in thumbs._base(doc, style, LANG, {})
    free = Visual(media=MediaRef(kind="photo", source="commons", license="CC0", asset=_img("l", (960, 1706), BLUE)))
    pid = _project([free])
    doc = service.get_doc(pid)
    doc.package.candidates[0].layers.background = BgLayer(kind="media", ref="media:scn_0")
    assert "cover" not in thumbs._base(doc, style, LANG, {"scn_0": free.media.asset})


# --- refazer só a capa de um vídeo pronto ----------------------------------------------------------------------------
def _rendered(pid: str) -> str:
    """Finge o vídeo final pronto com a capa lisa e devolve o caminho dela."""
    doc = service.get_doc(pid)
    builder = _bare_builder(pid, "final", doc)
    rel = builder.thumbnail(LANG, {s.id: s.visual.media.asset for s in doc.scenes})
    out = get_settings().outputs_dir / pid / LANG
    out.mkdir(parents=True, exist_ok=True)
    (out / "thumbnail.jpg").write_bytes((get_settings().data_dir / rel).read_bytes())
    (out / "video.mp4").write_bytes(b"mp4")
    thumb = f"outputs/{pid}/{LANG}/thumbnail.jpg"
    service.update_settings(pid, {"last_final": {
        "mode": "final", "version": 2, "warnings": ["Outro aviso.", *builder.warnings],
        "artifacts": ["tts:aaa", *sorted(f"{k}:{h}" for k, h in builder.store.touched)],
        "langs": {LANG: {"video": f"outputs/{pid}/{LANG}/video.mp4", "thumbnail": thumb, "duration": 60.2,
                         "cover": builder.covers[LANG]},
                  "en-US": {"dub_of": LANG, "mix": "x"}}}})
    return thumb


def test_refresh_changes_only_the_cover_of_the_finished_video():
    pid = _project(_only_official())
    thumb = _rendered(pid)
    before = service.get_project_row(pid)["settings"]["last_final"]
    assert thumbs.COVER_BLOCKED in before["warnings"]
    doc = service.get_doc(pid)
    doc.thumbnail.allow_editorial = True
    assert build.refresh_cover(pid, doc) == [LANG]
    with Image.open(get_settings().data_dir / thumb) as im:
        assert _is_green(im.convert("RGB").getpixel((540, 120)))
    after = service.get_project_row(pid)["settings"]["last_final"]
    assert after["warnings"] == ["Outro aviso."]
    assert after["artifacts"] != before["artifacts"]  # a tela troca o endereço da capa por este manifesto
    assert "tts:aaa" in after["artifacts"] and sum(a.startswith("thumbnail:") for a in after["artifacts"]) == 1
    assert after["langs"]["en-US"] == before["langs"]["en-US"] and after["version"] == 2
    # tirar a imagem volta à capa lisa, com o aviso
    doc.thumbnail.allow_editorial = False
    assert build.refresh_cover(pid, doc) == [LANG]
    assert thumbs.COVER_BLOCKED in service.get_project_row(pid)["settings"]["last_final"]["warnings"]


def test_permission_given_after_the_render_still_warns_until_the_cover_is_remade():
    """Liberado no canal ou no estilo com o vídeo já pronto: a capa que está no vídeo continua lisa. O aviso fica, e o
    botão dele refaz a capa."""
    with session_scope() as s:
        s.add(Channel(id="chn_g", name="Games", settings={}, style_bible={}))
    pid = _project(_only_official(), channel_id="chn_g")
    _rendered(pid)
    with session_scope() as s:
        s.get(Channel, "chn_g").style_bible = {CHANNEL_THUMBS_KEY: {"allow_editorial": True}}
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "blocked"
    assert build.refresh_cover(pid) == [LANG]
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "official"
    # vídeo de antes deste registro: com o canal liberando, a capa já tinha saído com a imagem
    settings = service.get_project_row(pid)["settings"]["last_final"]
    settings["langs"][LANG].pop("cover")
    service.update_settings(pid, {"last_final": settings})
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "official"
    # e com o estilo (ou este vídeo) passando a liberar agora, ela saiu lisa
    with session_scope() as s:
        s.get(Channel, "chn_g").style_bible = {}
    doc = service.get_doc(pid)
    doc.style_overrides = {"thumbnail": {"allow_editorial": True}}
    service.commit(pid, doc, "estilo")
    assert thumbs.get_state(pid, LANG)["cover"]["state"] == "blocked"


def test_refresh_leaves_alone_a_cover_that_does_not_depend_on_official_material():
    free = Visual(media=MediaRef(kind="photo", source="commons", license="CC0", asset=_img("l", (960, 1706), BLUE)))
    pid = _project([free, *_only_official()])
    thumb = _rendered(pid)
    before = (get_settings().data_dir / thumb).stat().st_mtime_ns, service.get_project_row(pid)["settings"]
    doc = service.get_doc(pid)
    doc.thumbnail.allow_editorial = True
    assert build.refresh_cover(pid, doc) == []
    assert ((get_settings().data_dir / thumb).stat().st_mtime_ns, service.get_project_row(pid)["settings"]) == before


def test_refresh_does_nothing_without_a_finished_video_or_a_locked_package():
    assert build.refresh_cover(_project(_only_official())) == []
    pid = _project(_only_official())
    _rendered(pid)
    doc = service.get_doc(pid)
    doc.package.locked = False  # sem pacote travado a capa é a antiga, pela cena
    assert build.refresh_cover(pid, doc) == []


def test_refresh_that_fails_keeps_everything(monkeypatch):
    from studio.media import thumb_compose

    pid = _project(_only_official())
    thumb = _rendered(pid)
    before = (get_settings().data_dir / thumb).read_bytes(), service.get_project_row(pid)["settings"]
    monkeypatch.setattr(thumb_compose, "render", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sem memória")))
    doc = service.get_doc(pid)
    doc.thumbnail.allow_editorial = True
    with pytest.raises(build.BuildError, match="sem memória"):
        build.refresh_cover(pid, doc)
    assert ((get_settings().data_dir / thumb).read_bytes(), service.get_project_row(pid)["settings"]) == before


# --- rota do botão ---------------------------------------------------------------------------------------------------
@pytest.fixture
def jobs(monkeypatch):
    from studio.api import routes_package

    sent: list[tuple] = []

    class Runner:
        def submit(self, kind, payload=None, project_id=None):
            sent.append((kind, payload, project_id))
            return {"id": "job_x"}

    monkeypatch.setattr(routes_package, "get_runner", Runner)
    return sent


@pytest.fixture
def client(jobs):
    from studio.api.app import create_app

    with TestClient(create_app()) as c:
        yield c


def test_button_releases_the_game_image_and_remakes_the_cover(client, jobs):
    pid = _project(_only_official())
    thumb = _rendered(pid)
    assert client.get(f"/api/projects/{pid}/package").json()["cover"]["state"] == "blocked"
    r = client.put(f"/api/projects/{pid}/package/cover", json={"official": True})
    assert r.status_code == 200, r.text
    assert r.json()["langs"] == [LANG] and r.json()["cover"]["state"] == "official"
    assert service.get_doc(pid).thumbnail.allow_editorial is True
    # mensagem que a tela não conta como mudança de imagem ou som (o vídeo não fica "desatualizado")
    assert service.list_versions(pid)[0]["message"].startswith("Pacote")
    assert jobs == [("package_thumbs", {"cover": True, "quiet": True}, pid)]
    with Image.open(get_settings().data_dir / thumb) as im:
        assert _is_green(im.convert("RGB").getpixel((540, 120)))
    body = client.get(f"/api/projects/{pid}/package").json()
    assert body["cover"] == {"state": "official", "by": "project", "credit": "Blizzard Entertainment, Inc.", "what": "game"}
    assert body["allow_editorial"] is True
    r = client.put(f"/api/projects/{pid}/package/cover", json={"official": False})
    assert r.json()["cover"]["state"] == "blocked"


def test_button_keeps_an_edit_saved_while_the_cover_is_drawn(client, monkeypatch):
    pid = _project(_only_official())
    real = build.refresh_cover

    def slow(project_id, doc):
        other = service.get_doc(project_id)
        other.brief = "editado no meio"
        service.commit(project_id, other, "outra edição")
        return real(project_id, doc)

    monkeypatch.setattr(build, "refresh_cover", slow)
    assert client.put(f"/api/projects/{pid}/package/cover", json={"official": True}).status_code == 200
    doc = service.get_doc(pid)
    assert doc.brief == "editado no meio" and doc.thumbnail.allow_editorial is True


def test_button_works_before_the_video_is_made(client, jobs):
    pid = _project(_only_official())
    r = client.put(f"/api/projects/{pid}/package/cover", json={"official": True})
    assert r.status_code == 200 and r.json()["langs"] == []
    assert jobs == [("package_thumbs", {"cover": True, "quiet": True}, pid)]


def test_button_refuses_while_the_video_is_being_made(client, jobs):
    from studio.models import Job

    pid = _project(_only_official())
    with session_scope() as s:
        s.add(Job(id="job_r", kind="render", project_id=pid, status="running", payload={}))
    r = client.put(f"/api/projects/{pid}/package/cover", json={"official": True})
    assert r.status_code == 409 and "espere" in r.json()["detail"].lower()
    assert service.get_doc(pid).thumbnail.allow_editorial is None and jobs == []
    with session_scope() as s:
        s.get(Job, "job_r").status = "done"
        s.add(Job(id="job_s", kind="sound", project_id=pid, status="running", payload={}))  # o som não trava a capa
    assert client.put(f"/api/projects/{pid}/package/cover", json={"official": True}).status_code == 200
    assert client.put("/api/projects/prj_nada/package/cover", json={"official": True}).status_code == 404


def test_package_job_with_cover_updates_the_novelty_fingerprint(monkeypatch):
    from studio.workers import novelty

    pid = _project(_only_official())
    seen: list[str] = []
    monkeypatch.setattr(novelty, "refresh", seen.append)
    ctx = type("Ctx", (), {"project_id": pid, "job_id": "job_x", "progress": lambda self, *a: None,
                           "cancelled": lambda self: False})()
    tasks.run_package_thumbs(ctx, {})
    assert seen == []
    tasks.run_package_thumbs(ctx, {"cover": True})
    assert seen == [pid]
