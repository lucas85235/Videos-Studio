"""A tela Timeline: o rascunho montado na hora (só do cache), o que a tela mostra e as rotas de edição."""

from __future__ import annotations

import json
import subprocess

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio.api.app import create_app
from studio.config import get_settings
from studio.core.hashing import hash_obj
from studio.core.project import service
from studio.core.project.document import (
    BackgroundOverride,
    BeatMark,
    FxEvent,
    Scene,
    SceneCard,
    Segment,
    SubShot,
    Visual,
)
from studio.core.project.pool import Pool, PoolItem, save_pool
from studio.media import meme_library
from studio.workers.pipeline import draft as draft_mod
from studio.workers.pipeline.build import Builder

FIRST = "O gato viu o rato e o rato fugiu para o buraco da parede."
SECOND = "Depois disso a casa ficou em silêncio."


def _project() -> str:
    doc = service.create_project(title="Timeline", style_id="curiosidades-short")
    segs = [Segment(id="seg_1", role="hook", text={"pt-BR": FIRST}), Segment(id="seg_2", text={"pt-BR": SECOND})]
    scenes = [Scene(id="scn_a", segment_id="seg_1", part=0, parts=2, span=5, visual=Visual(prompt="a cat", seed=1),
                    mark=BeatMark(role="hook", emphasis=["rato"])),
              Scene(id="scn_b", segment_id="seg_1", part=1, parts=2, span=9, visual=Visual(prompt="a rat", seed=2),
                    fx=[FxEvent(type="punch", at="fugiu"), FxEvent(type="text_pop", at="parede")]),
              Scene(id="scn_c", segment_id="seg_2", part=0, parts=1, span=7, visual=Visual(prompt="a house", seed=3),
                    card=SceneCard(headline={"pt-BR": "Silêncio"}))]
    service.commit(doc.id, doc.model_copy(update={"segments": segs, "scenes": scenes, "storyboard_approved": True}),
                   "roteiro")
    return doc.id


@pytest.fixture()
def built(isolated_settings) -> str:
    """Projeto com a prévia gerada offline (voz e imagens de teste)."""
    pid = _project()
    Builder(pid, mode="preview").run()
    return pid


@pytest.fixture()
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


def _edit(client: TestClient, pid: str, what: str, **body):
    return client.post(f"/api/projects/{pid}/editor/{what}", json=body)


# --- rascunho -------------------------------------------------------------------------------------------------------


def test_draft_is_the_saved_preview_when_nothing_changed(built):
    saved = draft_mod.saved_timeline(built, "pt-BR")
    draft = draft_mod.build_draft(built)
    assert draft.synced and draft.estimated == [] and draft.version == service.get_project_row(built)["current_version"]
    for key in ("from", "durationInFrames", "src", "captions", "words", "fx"):
        assert [s.get(key) for s in draft.timeline["scenes"]] == [s.get(key) for s in saved["scenes"]], key
    assert draft.timeline["narration"] == saved["narration"] and draft.timeline["sfx"] == saved["sfx"]


def test_draft_writes_nothing_to_the_outputs(built):
    folder = get_settings().outputs_dir / built / "pt-BR"
    before = {p.name: p.stat().st_mtime_ns for p in folder.iterdir()}
    draft_mod.build_draft(built)
    assert {p.name: p.stat().st_mtime_ns for p in folder.iterdir()} == before


def test_edited_text_gets_an_estimated_time_and_the_rest_stays_in_sync(built):
    doc = service.get_doc(built).model_copy(deep=True)
    doc.segment("seg_2").text["pt-BR"] = "Depois disso a casa inteira ficou em silêncio por muitos e muitos anos."
    service.commit(built, doc, "texto")
    draft = draft_mod.build_draft(built)
    assert draft.estimated == ["seg_2"] and not draft.synced
    saved = draft_mod.saved_timeline(built, "pt-BR")
    assert draft.timeline["narration"][0] == saved["narration"][0]
    assert draft.segment("seg_2").path == "" and draft.segment("seg_2").duration > 2
    assert [w.text for w in draft.segment("seg_2").words] == doc.segment("seg_2").text["pt-BR"].split()


def test_project_without_any_narration_is_all_estimated(isolated_settings):
    pid = _project()
    draft = draft_mod.build_draft(pid)
    assert draft.estimated == ["seg_1", "seg_2"] and draft.voice == "estimada" and draft.saved is None
    assert len(draft.timeline["scenes"]) == 3


def test_draft_needs_script_and_scenes(isolated_settings):
    doc = service.create_project(title="Vazio", style_id="curiosidades-short")
    with pytest.raises(draft_mod.DraftUnavailable, match="roteiro"):
        draft_mod.build_draft(doc.id)
    service.commit(doc.id, doc.model_copy(update={"segments": [Segment(id="seg_1", text={"pt-BR": "oi"})]}), "roteiro")
    with pytest.raises(draft_mod.DraftUnavailable, match="cenas"):
        draft_mod.build_draft(doc.id)


def test_project_without_its_style_says_so_instead_of_breaking(built, client):
    doc = service.get_doc(built).model_copy(deep=True)
    doc.style_id = "estilo-que-foi-apagado"
    service.commit(built, doc, "estilo apagado")
    res = client.get(f"/api/projects/{built}/editor")
    assert res.status_code == 409 and "estilo" in res.json()["detail"]


def test_preview_keeps_the_final_voice_only_when_it_is_all_recorded(built, monkeypatch):
    """Timeline de um vídeo já renderizado: atualizar o som não troca a narração final pela voz local."""
    from studio.core.graph.store import ArtifactStore

    monkeypatch.setattr("studio.workers.pipeline.build.kokoro.supports", lambda _lang: True)
    monkeypatch.setattr(get_settings(), "offline", False)
    builder = Builder(built, mode="preview", keep_voice=True)
    assert builder.local_preview("pt-BR")  # nada gravado com a voz final: a prévia segue na voz local
    store = ArtifactStore()
    for seg in builder.doc.segments:
        rel = f"cache/tts/{seg.id}/voice.wav"
        path = get_settings().data_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        store.save("tts", hash_obj(builder.narration_inputs(seg.id, "pt-BR", local=False)),
                   {"path": rel, "duration": 4.0, "provider": "gemini_tts", "commercial": True, "files": [rel]})
        done = Builder(built, mode="preview", keep_voice=True).local_preview("pt-BR")
        assert done is (seg.id != builder.doc.segments[-1].id)
    assert Builder(built, mode="preview").local_preview("pt-BR")  # sem pedir, nada muda


# --- a tela ---------------------------------------------------------------------------------------------------------


def test_view_links_the_screen_to_the_document(built, client):
    view = client.get(f"/api/projects/{built}/editor").json()
    assert [s["id"] for s in view["scenes"]] == ["scn_a", "scn_b", "scn_c"]
    assert view["audio"]["synced"] and view["audio"]["stale"] == [] and view["timeline"]["mix"]
    a, b, c = view["scenes"]
    assert a["start"] is None and c["start"] is None  # a primeira cena de cada trecho começa com a fala
    assert b["start"] == [1, 13] and b["range"] == [5, 14]
    assert [w["text"] for w in b["words"]][:3] == ["e", "o", "rato"]
    assert [(e["i"], e["type"]) for e in b["fx"]] == [(0, "punch"), (1, "text_pop")]
    shown = view["timeline"]["scenes"][1]
    fps = view["fps"]
    assert [round((shown["from"] + e["from"]) / fps, 3) for e in shown["fx"]] == [e["t"] for e in b["fx"]]
    assert c["card"] == {"headline": "Silêncio"} and a["material"]["type"] == "ai"
    peaks = view["segments"][0]["peaks"]
    assert len(peaks) == pytest.approx(view["segments"][0]["dur"] * 20, abs=2) and max(peaks) == 99


def test_every_word_trigger_finds_its_own_word(built, client):
    from studio.core.project.presenter import trigger_index

    for scene in client.get(f"/api/projects/{built}/editor").json()["scenes"]:
        texts = [w["text"] for w in scene["words"]]
        for j, word in enumerate(scene["words"]):
            assert word["at"].startswith("@") or trigger_index(texts, word["at"]) == j


def test_view_without_scenes_says_why(isolated_settings, client):
    doc = service.create_project(title="Vazio", style_id="curiosidades-short")
    res = client.get(f"/api/projects/{doc.id}/editor")
    assert res.status_code == 409 and "roteiro" in res.json()["detail"]
    assert client.get("/api/projects/prj_nada/editor").status_code == 404


# --- rotas de edição ------------------------------------------------------------------------------------------------


def test_cut_moves_at_once_and_undo_brings_it_back(built, client):
    view = client.get(f"/api/projects/{built}/editor").json()
    version = view["version"]
    out = _edit(client, built, "cut", version=version, scene_id="scn_b", word=8).json()
    assert out["version"] == version + 1 and out["view"]["version"] == version + 1
    b = out["view"]["scenes"][1]
    assert b["range"] == [8, 14] and b["t"] > view["scenes"][1]["t"]
    assert [(e["type"], e["at"]) for e in b["fx"]] == [("punch", "fugiu"), ("text_pop", "parede")]
    assert out["view"]["audio"]["synced"]  # a fala não mudou: o áudio da prévia continua valendo
    undo = client.post(f"/api/projects/{built}/checkout", json={"number": version})
    assert undo.status_code == 200
    assert client.get(f"/api/projects/{built}/editor").json()["scenes"][1]["range"] == [5, 14]


def test_edit_over_an_old_screen_is_refused(built, client):
    version = client.get(f"/api/projects/{built}/editor").json()["version"]
    _edit(client, built, "cut", version=version, scene_id="scn_b", word=8)
    late = _edit(client, built, "cut", version=version, scene_id="scn_b", word=4)
    assert late.status_code == 409 and "mudou por fora" in late.json()["detail"]


def test_edit_that_changes_nothing_makes_no_version(built, client):
    version = service.get_project_row(built)["current_version"]
    out = _edit(client, built, "cut", scene_id="scn_b", word=5).json()
    assert out["version"] is None and service.get_project_row(built)["current_version"] == version


def test_split_and_remove(built, client):
    out = _edit(client, built, "split", scene_id="scn_b", word=9).json()
    created = out["scene_id"]
    ids = [s["id"] for s in out["view"]["scenes"]]
    assert ids == ["scn_a", "scn_b", created, "scn_c"]
    by_id = {s["id"]: s for s in out["view"]["scenes"]}
    assert [e["type"] for e in by_id["scn_b"]["fx"]] == ["punch"]  # "fugiu" é a palavra 8: fica antes do corte
    assert [e["type"] for e in by_id[created]["fx"]] == ["text_pop"]
    assert by_id[created]["src"] == by_id["scn_b"]["src"]  # a mesma imagem, sem gerar outra
    back = _edit(client, built, "remove", scene_id=created).json()
    assert [s["id"] for s in back["view"]["scenes"]] == ["scn_a", "scn_b", "scn_c"]
    assert back["scene_id"] == "scn_b" and back["view"]["scenes"][1]["range"] == [5, 14]


def test_locked_scene_answers_409(built, client):
    doc = service.get_doc(built).model_copy(deep=True)
    doc.scene("scn_b").locked = True
    service.commit(built, doc, "trava")
    for what, body in (("cut", {"word": 8}), ("split", {"word": 9}), ("remove", {}), ("fx", {"index": 0, "off": True}),
                       ("fx-add", {"type": "punch", "at": "rato"}), ("texts", {"texts": {"headline": "oi"}})):
        res = _edit(client, built, what, scene_id="scn_b", **body)
        assert res.status_code == 409 and "travada" in res.json()["detail"], what
    assert client.get(f"/api/projects/{built}/editor").json()["scenes"][1]["start"] is None


def test_fx_add_change_move_and_delete(built, client):
    out = _edit(client, built, "fx-add", scene_id="scn_a", type="text_pop", at="gato", params={"text": "MIAU"}).json()
    a = out["view"]["scenes"][0]
    assert [(e["type"], e["at"], e["origin"], e["params"]["text"]) for e in a["fx"]] == [
        ("text_pop", "gato", "user", "MIAU")]
    out = _edit(client, built, "fx", scene_id="scn_a", index=0, dur_ms=900, params={"text": "gato!"}, locked=True).json()
    fx = out["view"]["scenes"][0]["fx"][0]
    assert fx["dur_ms"] == 900 and fx["params"]["text"] == "gato!" and fx["locked"]
    out = _edit(client, built, "fx-move", scene_id="scn_a", index=0, to_scene_id="scn_b", at="buraco").json()
    assert out["view"]["scenes"][0]["fx"] == []
    moved = out["view"]["scenes"][1]["fx"][-1]
    assert (moved["type"], moved["at"]) == ("text_pop", "buraco")
    _edit(client, built, "fx", scene_id="scn_b", index=moved["i"], off=True)  # do usuário: sai de vez
    out = _edit(client, built, "fx", scene_id="scn_b", index=0, off=True).json()  # do planejador: fica apagado
    assert [e["type"] for e in out["view"]["scenes"][1]["fx"]] == ["text_pop"]
    stored = service.get_doc(built).scene("scn_b").fx
    assert [(e.type, e.off) for e in stored] == [("punch", True), ("text_pop", False)]


@pytest.mark.parametrize(("what", "body"), [("fx-add", {"type": "punch", "at": "elefante"}),
                                            ("fx-move", {"index": 0, "to_scene_id": "scn_c", "at": "elefante"}),
                                            ("fx", {"index": 0, "at": "elefante"})])
def test_trigger_must_be_a_word_of_the_scene(built, client, what, body):
    res = _edit(client, built, what, scene_id="scn_b", **body)
    assert res.status_code == 422 and "elefante" in res.json()["detail"]


def test_position_that_changed_meanwhile_is_not_touched(built, client):
    """Apagar o 1º efeito e arrastar o 2º logo em seguida: a posição já é de outro, e a edição não mexe nele."""
    doc = service.get_doc(built).model_copy(deep=True)
    doc.scene("scn_b").fx = [FxEvent(type="punch", at="fugiu", origin="user"), FxEvent(type="text_pop", at="parede", origin="user"),
                             FxEvent(type="shake", at="buraco", origin="user")]
    doc.scene("scn_b").shots = [SubShot(), SubShot(at="fugiu")]
    service.commit(built, doc, "efeitos")
    assert _edit(client, built, "fx", scene_id="scn_b", index=0, off=True, expect={"type": "punch", "at": "fugiu"}).status_code == 200
    late = _edit(client, built, "fx", scene_id="scn_b", index=1, off=True, expect={"type": "text_pop", "at": "parede"})
    assert late.status_code == 409 and "mudou por fora" in late.json()["detail"]
    moved = _edit(client, built, "fx-move", scene_id="scn_b", index=1, to_scene_id="scn_b", at="rato",
                  expect={"type": "text_pop", "at": "parede"})
    assert moved.status_code == 409
    assert [e.type for e in service.get_doc(built).scene("scn_b").fx] == ["text_pop", "shake"]
    assert _edit(client, built, "shot", scene_id="scn_b", index=1, remove=True, expect={"at": "rato"}).status_code == 409
    assert _edit(client, built, "shot", scene_id="scn_b", index=1, remove=True, expect={"at": "fugiu"}).status_code == 200


def test_bad_values_are_refused_without_a_version(built, client):
    version = service.get_project_row(built)["current_version"]
    assert _edit(client, built, "cut", scene_id="scn_a", word=2).status_code == 422
    assert _edit(client, built, "split", scene_id="scn_b", word=5).status_code == 422
    assert _edit(client, built, "fx", scene_id="scn_b", index=9, off=True).status_code == 422
    assert _edit(client, built, "cut", scene_id="scn_nada", word=2).status_code == 404
    assert _edit(client, built, "fx-add", scene_id="scn_b", type="explodir", at="rato").status_code == 422
    assert service.get_project_row(built)["current_version"] == version


def test_meme_goes_in_the_way_the_style_shows_it(built, client):
    root = meme_library.memes_root()
    root.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (120, 90), "red").save(root / "teste.png")
    (root / "manifest.json").write_text(json.dumps({"version": 1, "items": [{
        "id": "teste", "file": "library/memes/teste.png", "media": "png", "tags": ["choque", "viral"],
        "license": "fair_comment"}]}), encoding="utf-8")
    out = _edit(client, built, "meme", scene_id="scn_b", at="buraco", lib_id="teste").json()
    fx = [e for e in out["view"]["scenes"][1]["fx"] if e["at"] == "buraco"]
    assert [e["type"] for e in fx] == ["meme", "sfx"] and all(e["origin"] == "user" for e in fx)
    assert fx[0]["params"]["src"] == "library/memes/teste.png" and fx[0]["params"]["aspect"] == pytest.approx(1.333)
    assert out["view"]["audio"]["stale"] == ["sfx"]  # o som novo só se ouve depois de atualizar a prévia
    shown = out["view"]["timeline"]["scenes"][1]["fx"]
    assert any(e["type"] == "meme" for e in shown)
    assert out["fx"] == 2 and out["view"]["scenes"][1]["fx"][2]["type"] == "meme"
    back = _edit(client, built, "fx", scene_id="scn_b", index=2, off=True).json()
    assert [e["type"] for e in back["view"]["scenes"][1]["fx"]] == ["punch", "text_pop"]
    assert back["view"]["audio"]["stale"] == []  # o som saiu junto: a mixagem salva volta a valer
    assert _edit(client, built, "meme", scene_id="scn_b", at="buraco", lib_id="nada").status_code == 404


def test_texts_change_on_the_screen(built, client):
    out = _edit(client, built, "texts", scene_id="scn_c", texts={"headline": "Fim", "stamp": "CASO ENCERRADO"}).json()
    assert out["view"]["scenes"][2]["card"] == {"headline": "Fim", "stamp": "CASO ENCERRADO"}
    out = _edit(client, built, "texts", scene_id="scn_c", texts={"headline": ""}).json()
    assert out["view"]["scenes"][2]["card"] == {"stamp": "CASO ENCERRADO"}


def test_shot_swaps_material_and_is_removed(built, client):
    data = get_settings().data_dir
    (data / "uploads" / built).mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), "blue").save(data / "uploads" / built / "foto.jpg")
    save_pool(built, Pool(items=[PoolItem(id="p1", tier="own", desc="foto azul", w=64, h=64,
                                          path=f"uploads/{built}/foto.jpg")]))
    doc = service.get_doc(built).model_copy(deep=True)
    doc.scene("scn_b").shots = [SubShot(), SubShot(at="fugiu")]
    service.commit(built, doc, "planos")
    out = _edit(client, built, "shot", scene_id="scn_b", index=1, pool_id="p1").json()
    shot = out["view"]["scenes"][1]["shots"][1]
    assert (shot["source"], shot["pool_id"], shot["desc"], shot["origin"]) == ("pool", "p1", "foto azul", "user")
    assert out["view"]["timeline"]["scenes"][1]["shots"][1]["prov"] == "own"
    out = _edit(client, built, "shot", scene_id="scn_b", index=0, remove=True).json()
    assert [(s["source"], s["at"]) for s in out["view"]["scenes"][1]["shots"]] == [("pool", None)]
    assert _edit(client, built, "shot", scene_id="scn_b", index=0, pool_id="p9").status_code == 422


def test_shot_without_an_opening_keeps_its_trigger(built, client):
    """Cena que abre no próprio visual e corta depois: travar um plano ou apagar outro não faz o 1º abrir a cena."""
    doc = service.get_doc(built).model_copy(deep=True)
    doc.scene("scn_b").shots = [SubShot(at="fugiu"), SubShot(at="buraco")]
    service.commit(built, doc, "planos")
    out = _edit(client, built, "shot", scene_id="scn_b", index=0, locked=True).json()
    assert [s["at"] for s in out["view"]["scenes"][1]["shots"]] == ["fugiu", "buraco"]
    out = _edit(client, built, "shot", scene_id="scn_b", index=0, at="rato").json()
    assert [s["at"] for s in out["view"]["scenes"][1]["shots"]] == ["rato", "buraco"]
    out = _edit(client, built, "shot", scene_id="scn_b", index=0, remove=True).json()
    assert [s["at"] for s in out["view"]["scenes"][1]["shots"]] == ["buraco"]
    doc = service.get_doc(built).model_copy(deep=True)
    doc.scene("scn_b").shots = [SubShot(), SubShot(at="buraco")]
    service.commit(built, doc, "planos")
    res = _edit(client, built, "shot", scene_id="scn_b", index=0, at="fugiu")
    assert res.status_code == 422 and "abertura" in res.json()["detail"]


def test_translated_timeline_is_only_for_looking(built, client):
    """Os cortes e os gatilhos são das palavras do idioma principal: editar pela tradução desalinharia as cenas."""
    doc = service.get_doc(built).model_copy(deep=True)
    doc.languages = ["pt-BR", "en-US"]
    for seg, text in zip(doc.segments, ("The cat saw the rat and the rat fled into the hole in the wall.",
                                        "After that the house fell silent."), strict=True):
        seg.text["en-US"] = text
    service.commit(built, doc, "tradução")
    view = client.get(f"/api/projects/{built}/editor", params={"lang": "en-US"}).json()
    assert view["lang"] == "en-US" and view["scenes"][0]["words"][0]["text"] == "The"
    version = service.get_project_row(built)["current_version"]
    for what, body in (("cut", {"word": 3}), ("texts", {"texts": {"headline": "x"}}), ("fx-add", {"type": "punch", "at": "cat"})):
        res = _edit(client, built, what, lang="en-US", scene_id="scn_b", **body)
        assert res.status_code == 409 and "idioma principal" in res.json()["detail"], what
    assert service.get_project_row(built)["current_version"] == version


def test_translated_timeline_places_the_triggers_where_the_video_does(built, client):
    """O gatilho é escrito no idioma principal: na tradução ele vale pela posição na fala, como no vídeo, e não pela
    palavra parecida que a tradução tenha."""
    doc = service.get_doc(built).model_copy(deep=True)
    doc.languages = ["pt-BR", "en-US"]
    for seg, text in zip(doc.segments, ("The cat saw the rat and the rat fled into the hole in the wall.",
                                        "After that the house fell silent."), strict=True):
        seg.text["en-US"] = text
    doc.scene("scn_b").fx = [FxEvent(type="punch", at="rato"), FxEvent(type="punch", at="buraco")]
    doc.scene("scn_b").shots = [SubShot(), SubShot(at="fugiu", framing={"scale": 1.3, "x": 0.5, "y": 0.4})]
    service.commit(built, doc, "tradução")
    view = client.get(f"/api/projects/{built}/editor", params={"lang": "en-US"}).json()
    scene, shown = view["scenes"][1], view["timeline"]["scenes"][1]
    assert [round((shown["from"] + e["from"]) / view["fps"], 3) for e in shown["fx"]] == [e["t"] for e in scene["fx"]]
    assert not any(e["lost"] for e in scene["fx"])
    assert round((shown["from"] + shown["shots"][1]["from"]) / view["fps"], 3) == scene["shots"][1]["t"]


@pytest.mark.parametrize("lang", ["xx", "en-US", "../../../etc", "pt-BR/../en"])
def test_language_the_project_does_not_have_is_refused(built, client, lang):
    version = service.get_project_row(built)["current_version"]
    assert client.get(f"/api/projects/{built}/editor", params={"lang": lang}).status_code == 422
    assert _edit(client, built, "cut", lang=lang, scene_id="scn_b", word=8).status_code == 422
    assert service.get_project_row(built)["current_version"] == version


def test_edit_does_not_write_over_a_version_saved_meanwhile(built, client, monkeypatch):
    """Um job grava o documento com a edição correndo: a edição para, em vez de apagar o que ele gravou."""
    from studio.api import routes_editor

    real = routes_editor.move_cut

    def slow(*args, **kwargs):
        doc = service.get_doc(built).model_copy(deep=True)
        doc.topic = "gravado por um job"
        service.commit(built, doc, "job", author="system")
        return real(*args, **kwargs)

    monkeypatch.setattr(routes_editor, "move_cut", slow)
    res = _edit(client, built, "cut", scene_id="scn_b", word=8)
    assert res.status_code == 409 and "mudou por fora" in res.json()["detail"]
    assert service.get_doc(built).topic == "gravado por um job" and service.get_doc(built).scene("scn_b").span == 9


def test_two_edits_at_the_same_time_run_one_after_the_other(built, client):
    """Dois pedidos juntos (duas abas): nenhum apaga o outro."""
    from concurrent.futures import ThreadPoolExecutor

    version = service.get_project_row(built)["current_version"]
    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(lambda i: _edit(client, built, "fx-add", scene_id="scn_a", type="text_pop", at="gato",
                                             params={"text": f"t{i}"}), range(4)))
    assert [r.status_code for r in done] == [200] * 4
    assert service.get_project_row(built)["current_version"] == version + 4
    assert {e.params["text"] for e in service.get_doc(built).scene("scn_a").fx} == {"t0", "t1", "t2", "t3"}


# --- o que falta ------------------------------------------------------------------------------------------------------


def test_pending_images_are_the_ones_the_preview_makes(built, client, monkeypatch):
    doc = service.get_doc(built).model_copy(deep=True)
    doc.scene("scn_c").visual = Visual(prompt="another house", seed=77)
    service.commit(built, doc, "imagem nova")
    view = client.get(f"/api/projects/{built}/editor").json()
    assert view["pending"]["images"] == 1 and view["scenes"][2]["material"]["missing"]
    # com o gameplay no vídeo todo, a prévia não gera imagem nenhuma: nada fica pendente para sempre
    path = _own_video()
    doc = service.get_doc(built).model_copy(deep=True)
    doc.background = BackgroundOverride(mode="all", files=[path])
    service.commit(built, doc, "fundo")
    view = client.get(f"/api/projects/{built}/editor").json()
    assert view["pending"]["images"] == 0 and not view["scenes"][2]["material"]["missing"]


def test_preview_is_stamped_with_the_version_it_was_built_from(built, monkeypatch):
    """Editar com a prévia correndo: a prévia que sai é a da versão de antes (a tela sabe que falta atualizar)."""
    from studio.workers import tasks

    version = service.get_project_row(built)["current_version"]
    real = Builder.run

    def run(self):
        doc = service.get_doc(built).model_copy(deep=True)
        doc.topic = "editado com a prévia correndo"
        service.commit(built, doc, "edição")
        return real(self)

    class Ctx:
        project_id = built

        def __getattr__(self, _name):
            return lambda *a, **k: None

    monkeypatch.setattr(Builder, "run", run)
    out = tasks._build(Ctx(), {}, "preview")
    assert out["version"] == version and service.get_project_row(built)["current_version"] == version + 1
    assert draft_mod.saved_timeline(built, "pt-BR")["version"] == version


# --- material -------------------------------------------------------------------------------------------------------


def _own_video(seconds: float = 12.0) -> str:
    folder = get_settings().data_dir / "library/videos/geral"
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run([get_settings().ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"testsrc=duration={seconds}:size=320x180:rate=30", "-pix_fmt", "yuv420p",
                    str(folder / "jogo.mp4")], check=True)
    return "library/videos/geral/jogo.mp4"


def test_own_video_goes_into_the_scene_and_another_part_can_be_chosen(built, client):
    path = _own_video()
    version = service.get_project_row(built)["current_version"]
    out = _edit(client, built, "material", version=version, scene_id="scn_b",
                pick={"via": "video", "video": path, "start_s": 2.0}).json()
    scene = out["view"]["scenes"][1]
    assert out["version"] == version + 1 and scene["prov"] == "own" and scene["material"]["kind"] == "clip"
    assert scene["material"]["own_video"] == {"path": path, "start_s": 2.0}
    assert scene["material"]["dur_s"] == pytest.approx(min(10.0, scene["dur"] * 1.25 + 4.0), abs=0.05)
    assert [e["type"] for e in scene["fx"]] == ["punch", "text_pop"]  # os efeitos da fala ficam
    shown = out["view"]["timeline"]["scenes"][1]
    assert shown["video"] == scene["material"]["video"] and (get_settings().data_dir / shown["video"]).is_file()
    again = _edit(client, built, "material", scene_id="scn_b", pick={"via": "video", "video": path, "start_s": 5.5}).json()
    assert again["view"]["scenes"][1]["material"]["own_video"]["start_s"] == 5.5
    back = _edit(client, built, "material", scene_id="scn_b", pick={"via": "none"}).json()
    assert back["view"]["scenes"][1]["material"]["type"] == "ai" and back["view"]["scenes"][1]["prov"] == "ai"


def test_pool_item_goes_into_the_scene(built, client):
    data = get_settings().data_dir
    (data / "uploads" / built).mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (640, 640), "blue").save(data / "uploads" / built / "foto.jpg")
    save_pool(built, Pool(items=[PoolItem(id="p1", tier="own", desc="foto azul", w=640, h=640, source_id="acervo:foto.jpg",
                                          path=f"uploads/{built}/foto.jpg")]))
    out = _edit(client, built, "material", scene_id="scn_b", pick={"via": "pool", "pool_id": "p1"}).json()
    material = out["view"]["scenes"][1]["material"]
    assert material["type"] == "media" and material["pool_id"] == "p1" and material["prov"] == "own"


@pytest.mark.parametrize("pick", [{"via": "video", "video": "library/videos/geral/nada.mp4"}, {"via": "pool", "pool_id": "p9"},
                                  {"via": "video", "video": "../fora.mp4"}, {"via": "none"}])
def test_material_that_does_not_exist_is_refused(built, client, pick):
    version = service.get_project_row(built)["current_version"]
    res = _edit(client, built, "material", scene_id="scn_b", pick=pick)
    assert res.status_code in (404, 422) and isinstance(res.json()["detail"], str)
    assert service.get_project_row(built)["current_version"] == version


# --- miniaturas -----------------------------------------------------------------------------------------------------


def test_thumb_of_image_and_video(isolated_settings, client):
    data = isolated_settings.data_dir
    (data / "uploads/x").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (640, 360), "green").save(data / "uploads/x/a.jpg")
    res = client.get("/api/thumb", params={"path": "uploads/x/a.jpg", "h": 90})
    assert res.status_code == 200 and res.headers["content-type"] == "image/webp"
    subprocess.run([get_settings().ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=duration=2:size=320x180:rate=30", "-pix_fmt", "yuv420p", str(data / "uploads/x/v.mp4")],
                   check=True)
    first = client.get("/api/thumb", params={"path": "uploads/x/v.mp4", "h": 96, "t": 0.2})
    later = client.get("/api/thumb", params={"path": "uploads/x/v.mp4", "h": 96, "t": 1.5})
    assert first.status_code == later.status_code == 200 and first.content != later.content
    assert client.get("/api/thumb", params={"path": "uploads/x/v.mp4", "h": 96, "t": 99}).status_code == 404


def test_thumb_of_a_huge_image_is_refused_without_breaking(isolated_settings, client, monkeypatch):
    data = isolated_settings.data_dir
    (data / "uploads/x").mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (400, 400), "green").save(data / "uploads/x/bomba.png")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    assert client.get("/api/thumb", params={"path": "uploads/x/bomba.png"}).status_code == 404


@pytest.mark.parametrize("path", ["../fora.jpg", "studio.db", "uploads/x/nada.jpg", ".secrets/a.jpg", "C:/Windows/a.png"])
def test_thumb_stays_inside_the_data_folder(isolated_settings, client, path):
    (isolated_settings.data_dir.parent / "fora.jpg").write_bytes(b"x")
    assert client.get("/api/thumb", params={"path": path}).status_code == 404
