"""Edições da Timeline no documento (`core.project.timeline_edit`): mover um corte para uma palavra, dividir no cursor,
apagar um corte, levar um efeito para outra cena e mudar os textos da tela. A fala não muda e o efeito acompanha a
palavra dele."""

from __future__ import annotations

import random

import pytest

from studio.core.project.document import (
    FxEvent,
    MediaRef,
    ProjectDoc,
    Scene,
    SceneCard,
    ScenePresenter,
    Segment,
    SubShot,
    Visual,
)
from studio.core.project.ops import OpError
from studio.core.project.pool import Pool, PoolItem
from studio.core.project.timeline_edit import (
    Cuts,
    EditLocked,
    add_fx,
    change_fx,
    companion,
    move_cut,
    move_fx,
    name_word,
    name_words,
    remove_cut,
    remove_fx,
    set_material,
    set_texts,
    split_at,
    word_at,
)
from studio.core.styles.library import get_style
from studio.core.timeline import (
    CUT_LEAD_S,
    NarrationClip,
    build_timeline,
    digit_captions,
    scene_bounds,
    scene_word_ranges,
)
from studio.providers.base import Word

FPS = 30
STEP = 0.5
TEXT = "o gato viu o rato e o rato fugiu para o buraco da parede velha ali"
WORDS = TEXT.split()


def _words(text: str = TEXT) -> list[Word]:
    return [Word(t, 1.0 + i * STEP, 1.0 + i * STEP + 0.4) for i, t in enumerate(text.split())]


def _doc(spans: list[int] | None, scenes: list[Scene] | None = None, text: str = TEXT) -> ProjectDoc:
    scenes = scenes or [Scene(id=f"scn_{i}", segment_id="seg_0", part=i, parts=len(spans or []), visual=Visual(prompt="x"))
                        for i in range(len(spans or []))]
    for scene, span in zip(scenes, spans or [], strict=False):
        scene.span = span
    return ProjectDoc(id="prj_cuts", title="t", style_id="curiosidades-short", languages=["pt-BR"], seed=3,
                      segments=[Segment(id="seg_0", text={"pt-BR": text}), Segment(id="seg_1", text={"pt-BR": "fim"})],
                      scenes=[*scenes, Scene(id="scn_end", segment_id="seg_1", span=1, visual=Visual(prompt="y"))])


def _cuts(doc: ProjectDoc, text: str = TEXT) -> Cuts:
    words = _words(text)
    scenes = doc.scenes_of("seg_0")
    ranges = scene_word_ranges(scenes, words)
    return Cuts("seg_0", words, [s.id for s in scenes], ranges,
                scene_bounds(ranges, words, 0.0, 1.0 + len(words) * STEP + 0.3, FPS))


def _said(doc: ProjectDoc, scene_id: str, text: str = TEXT) -> list[str]:
    cuts = _cuts(doc, text)
    a, b = cuts.ranges[cuts.index(scene_id)]
    return [w.text for w in cuts.words[a:b]]


def _where(doc: ProjectDoc, scene_id: str, at: str, text: str = TEXT) -> int | None:
    """A palavra do trecho (índice) em que o gatilho da cena cai, pela divisão do documento."""
    cuts = _cuts(doc, text)
    k = cuts.index(scene_id)
    if at.startswith("@"):
        t = cuts.bounds[k] + int(at[1:]) / 1000
        return next((i for i, w in enumerate(cuts.words) if abs(w.start - t) < 0.06), None)
    a, b = cuts.ranges[k]
    idx = word_at(cuts.words[a:b], at, "pt-BR")
    return None if idx is None else a + idx


# --- gatilho de cada palavra ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    TEXT, "E a conta: 50% ou R$ 10,00? Não! Não é 3x — é 4x...", "O “gato” (do João) é d'água; e o gato, o gato!",
    "Guarda-chuva guarda chuva guarda-chuva", "-- ... !!! ?", "é e É", "C# c++ #1 a#2",
])
def test_every_word_gets_a_trigger_that_finds_it(text):
    words = _words(text)
    names = name_words(words, 0.5)
    assert names == [name_word(words, i, 0.5) for i in range(len(words))]
    for i, at in enumerate(names):
        found = word_at(words, at, "pt-BR")
        assert at == f"@{round((words[i].start - 0.5) * 1000)}" if at.startswith("@") else found == i


# --- mover o corte --------------------------------------------------------------------------------------------------


def test_move_cut_changes_only_the_two_neighbours():
    doc = _doc([5, 6, 5])
    out = move_cut(doc, _cuts(doc), "scn_1", 7, FPS).doc
    assert [s.span for s in out.scenes_of("seg_0")] == [7, 4, 5]
    assert _said(out, "scn_0") == WORDS[:7] and _said(out, "scn_1") == WORDS[7:11]
    assert [s.span for s in doc.scenes_of("seg_0")] == [5, 6, 5]  # o documento recebido não muda
    cuts = _cuts(out)
    assert cuts.bounds[1] == pytest.approx(cuts.words[7].start - CUT_LEAD_S)


def test_move_cut_leaves_a_word_on_each_side():
    doc = _doc([5, 6, 5])
    assert [s.span for s in move_cut(doc, _cuts(doc), "scn_1", -4, FPS).doc.scenes_of("seg_0")] == [1, 10, 5]
    assert [s.span for s in move_cut(doc, _cuts(doc), "scn_1", 99, FPS).doc.scenes_of("seg_0")] == [10, 1, 5]


def test_first_cut_of_the_segment_does_not_move():
    doc = _doc([5, 6, 5])
    with pytest.raises(OpError, match="começa junto com a fala"):
        move_cut(doc, _cuts(doc), "scn_0", 2, FPS)


def test_old_document_without_spans_gets_them():
    doc = _doc(None, [Scene(id=f"scn_{i}", segment_id="seg_0", part=i, parts=2, visual=Visual(prompt="x"))
                      for i in range(2)])
    cuts = _cuts(doc)
    out = move_cut(doc, cuts, "scn_1", cuts.ranges[1][0] + 2, FPS).doc
    assert sum(s.span for s in out.scenes_of("seg_0")) == len(WORDS)
    assert out.scenes_of("seg_0")[0].span == cuts.ranges[1][0] + 2


@pytest.mark.parametrize("locked", ["scn_0", "scn_1"])
def test_locked_scene_stops_the_cut(locked):
    doc = _doc([5, 6, 5])
    doc.scene(locked).locked = True
    with pytest.raises(EditLocked):
        move_cut(doc, _cuts(doc), "scn_1", 7, FPS)


def test_event_follows_its_word_across_the_cut():
    doc = _doc([5, 6, 5])
    doc.scene("scn_0").fx = [FxEvent(type="punch", at="gato"), FxEvent(type="text_pop", at="rato")]
    doc.scene("scn_1").fx = [FxEvent(type="sfx", at="rato"), FxEvent(type="punch", at="fugiu", origin="user")]
    out = move_cut(doc, _cuts(doc), "scn_1", 8, FPS).doc  # "e o rato" passa para a primeira cena
    first, second = out.scene("scn_0"), out.scene("scn_1")
    assert [(e.type, e.at) for e in first.fx] == [("punch", "gato"), ("text_pop", "rato"), ("sfx", "rato#2")]
    assert [(e.type, e.at, e.origin) for e in second.fx] == [("punch", "fugiu", "user")]


def test_repeated_word_keeps_pointing_to_the_same_occurrence():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").fx = [FxEvent(type="punch", at="o#2")]  # "e o rato fugiu para o": o 2º "o" da cena
    assert _where(doc, "scn_1", "o#2") == 10
    out = move_cut(doc, _cuts(doc), "scn_1", 7, FPS).doc  # o 1º "o" saiu da cena: o gatilho vira "o"
    assert out.scene("scn_1").fx[0].at == "o"
    assert _where(out, "scn_1", "o") == 10
    back = move_cut(out, _cuts(out), "scn_1", 5, FPS).doc
    assert _where(back, "scn_1", back.scene("scn_1").fx[0].at) == 10


def test_event_by_instant_keeps_the_instant():
    doc = _doc([5, 6, 5])
    cuts = _cuts(doc)
    doc.scene("scn_1").fx = [FxEvent(type="shake", at="@1500")]
    t = cuts.bounds[1] + 1.5
    out = move_cut(doc, cuts, "scn_1", 4, FPS).doc
    new = _cuts(out)
    assert new.bounds[1] + int(out.scene("scn_1").fx[0].at[1:]) / 1000 == pytest.approx(t, abs=0.002)


def test_effect_that_points_to_the_picture_does_not_cross():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").fx = [FxEvent(type="highlight", at="rato", params={"rect": [0.1, 0.1, 0.3, 0.1]}),
                             FxEvent(type="text_pop", at="rato")]
    result = move_cut(doc, _cuts(doc), "scn_1", 8, FPS)
    assert result.dropped == ["highlight"]
    assert [e.type for e in result.doc.scene("scn_0").fx] == ["text_pop"]
    assert result.doc.scene("scn_1").fx == []


def test_number_trigger_survives_the_cut():
    text = "em dois mil e treze o jogo saiu e todo mundo jogou sem parar"
    doc = _doc([7, 6], text=text)
    doc.scene("scn_0").fx = [FxEvent(type="counter", at="2013", params={"text": "2013"})]
    assert _where(doc, "scn_0", "2013", text) == 1
    out = move_cut(doc, _cuts(doc, text), "scn_1", 9, FPS).doc
    assert out.scene("scn_0").fx[0].at == "2013"


def test_shots_are_trimmed_with_the_scene():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").shots = [SubShot(), SubShot(at="rato"), SubShot(at="para", framing={"scale": 1.2, "x": 0.5, "y": 0.4})]
    later = move_cut(doc, _cuts(doc), "scn_1", 8, FPS).doc  # começa depois de "rato": o plano dele abre a cena
    assert [s.at for s in later.scene("scn_1").shots] == [None, "para"]
    shorter = move_cut(doc, _cuts(doc), "scn_2", 8, FPS).doc  # termina antes de "para": o último plano sai
    assert [s.at for s in shorter.scene("scn_1").shots] == [None, "rato"]
    longer = move_cut(doc, _cuts(doc), "scn_1", 3, FPS).doc
    assert [s.at for s in longer.scene("scn_1").shots] == [None, "rato#2", "para"]
    assert _where(longer, "scn_1", "rato#2") == _where(doc, "scn_1", "rato")


def test_presenter_trigger_is_kept_or_dropped():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").presenter = ScenePresenter(pose="feliz", at="rato")
    kept = move_cut(doc, _cuts(doc), "scn_1", 3, FPS).doc
    assert _where(kept, "scn_1", kept.scene("scn_1").presenter.at) == 7
    gone = move_cut(doc, _cuts(doc), "scn_1", 8, FPS).doc
    assert gone.scene("scn_1").presenter.at is None and gone.scene("scn_1").presenter.pose == "feliz"


def test_random_moves_never_lose_an_event_or_change_its_word():
    rng = random.Random(7)
    for _round in range(60):
        n = rng.randint(2, 5)
        points = sorted(rng.sample(range(1, len(WORDS)), n - 1))
        edges = [0, *points, len(WORDS)]
        doc = _doc([b - a for a, b in zip(edges, edges[1:], strict=False)])
        cuts = _cuts(doc)
        wanted = []
        for k, sid in enumerate(cuts.scene_ids):
            a, b = cuts.ranges[k]
            for i in range(a, b):
                if rng.random() < 0.5:
                    at = name_word(cuts.words[a:b], i - a, cuts.bounds[k])
                    doc.scene(sid).fx.append(FxEvent(type="text_pop", at=at, params={"text": str(i)}))
                    wanted.append(i)
        for _step in range(6):
            cuts = _cuts(doc)
            sid = rng.choice(cuts.scene_ids[1:])
            doc = move_cut(doc, cuts, sid, rng.randint(0, len(WORDS)), FPS).doc
            assert sum(s.span for s in doc.scenes_of("seg_0")) == len(WORDS)
            found = {int(e.params["text"]): _where(doc, s.id, e.at) for s in doc.scenes_of("seg_0") for e in s.fx}
            assert sorted(found) == sorted(wanted)
            assert all(word == where for word, where in found.items()), found


# --- o que a edição não pode mexer ------------------------------------------------------------------------------------


def _messy(scene: Scene) -> Scene:
    """Uma cena com tudo o que já foi desarrumado por uma edição de outra cena."""
    scene.fx = [FxEvent(type="punch", at="viu"), FxEvent(type="text_pop", at="gato", origin="user"),
                FxEvent(type="shake", at="@9000"), FxEvent(type="sfx", at="sumiu")]
    scene.shots = [SubShot(origin="user"), SubShot(at="sumiu", origin="user", locked=True), SubShot(at="@9000")]
    scene.presenter = ScenePresenter(pose="feliz", at="sumiu")
    return scene


@pytest.mark.parametrize("locked", [False, True])
@pytest.mark.parametrize("edit", ["move", "split", "remove"])
def test_the_scene_that_did_not_change_is_not_touched(edit, locked):
    """Mexer num corte lá na frente não muda nada numa cena que continua com a mesma fala: nem a ordem dos efeitos (a tela
    os acha pela posição), nem o plano de gatilho solto, nem a cena travada."""
    doc = _doc([4, 4, 4, 4])
    _messy(doc.scene("scn_0")).locked = locked
    cuts = _cuts(doc)
    result = {"move": lambda: move_cut(doc, cuts, "scn_3", 13, FPS), "split": lambda: split_at(doc, cuts, "scn_2", 10, FPS),
              "remove": lambda: remove_cut(doc, cuts, "scn_3", FPS)}[edit]()
    before, after = doc.scene("scn_0"), result.doc.scene("scn_0")
    assert after.model_dump(exclude={"parts"}) == before.model_dump(exclude={"parts"})
    assert result.dropped == []


def test_effects_that_stay_keep_their_place_in_the_list():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").fx = [FxEvent(type="shake", at="buraco"), FxEvent(type="punch", at="para"),
                             FxEvent(type="sfx", at="sumiu"), FxEvent(type="text_pop", at="rato"),
                             FxEvent(type="punch", at="fugiu", origin="user")]
    doc.scene("scn_1").fx[0].at = "@9000"
    doc.scene("scn_0").fx = [FxEvent(type="text_pop", at="viu")]
    out = move_cut(doc, _cuts(doc), "scn_1", 8, FPS).doc  # "e o rato" passa para a primeira cena
    assert [(e.type, e.at) for e in out.scene("scn_1").fx] == [("shake", "@9000"), ("punch", "para"), ("sfx", "sumiu"),
                                                               ("punch", "fugiu")]
    assert [(e.type, e.at) for e in out.scene("scn_0").fx] == [("text_pop", "viu"), ("text_pop", "rato#2")]


def test_instant_past_the_end_of_the_scene_stays_in_it():
    """"@9000" numa cena de 3 s não aparece no vídeo: mover um corte não pode fazê-lo aparecer em outra cena."""
    doc = _doc([5, 6, 5])
    doc.scene("scn_0").fx = [FxEvent(type="punch", at="@9000")]
    out = move_cut(doc, _cuts(doc), "scn_1", 7, FPS).doc
    assert [(e.type, e.at) for e in out.scene("scn_0").fx] == [("punch", "@9000")]
    assert out.scene("scn_1").fx == out.scene("scn_2").fx == []
    gone = remove_cut(doc, _cuts(doc), "scn_0", FPS).doc  # a cena apagada leva junto o que nem aparecia
    assert [s.fx for s in gone.scenes_of("seg_0")] == [[], []]
    doc.scene("scn_0").fx = [FxEvent(type="punch", at="sumiu")]  # este aparecia, no começo da cena
    moved = remove_cut(doc, _cuts(doc), "scn_0", FPS).doc.scene("scn_1").fx
    assert [(e.type, e.at) for e in moved] == [("punch", "@0")]


def test_loose_shot_and_opening_stay_when_the_start_moves():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").shots = [SubShot(origin="user"), SubShot(at="sumiu", origin="user"), SubShot(at="buraco"),
                                SubShot(at="@9000")]
    doc.scene("scn_1").shots[2].at = "para"
    for word in (3, 7):
        result = move_cut(doc, _cuts(doc), "scn_1", word, FPS)
        assert [s.at for s in result.doc.scene("scn_1").shots] == [None, "sumiu", "para", "@9000"]
        assert result.dropped == []


def test_first_shot_with_a_trigger_keeps_it():
    """Sem plano de abertura, a cena começa no próprio visual: mover o corte não pode abrir a cena com o 1º plano."""
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").shots = [SubShot(at="fugiu"), SubShot(at="para")]
    out = move_cut(doc, _cuts(doc), "scn_1", 7, FPS).doc
    assert [s.at for s in out.scene("scn_1").shots] == ["fugiu", "para"]


def test_the_users_shot_does_not_vanish_silently():
    doc = _doc([5, 6, 5])
    scene = doc.scene("scn_1")
    scene.shots = [SubShot(), SubShot(at="rato", origin="user"), SubShot(at="fugiu"), SubShot(at="para", locked=True)]
    result = move_cut(doc, _cuts(doc), "scn_1", 9, FPS)  # passa do plano do usuário e do plano do planejador
    assert [s.at for s in result.doc.scene("scn_1").shots] == [None, "para"]
    assert result.dropped == ["shot"]  # o do usuário; o do planejador que saiu não conta
    shorter = move_cut(doc, _cuts(doc), "scn_2", 9, FPS)
    assert [s.at for s in shorter.doc.scene("scn_1").shots] == [None, "rato", "fugiu"] and shorter.dropped == ["shot"]
    assert split_at(doc, _cuts(doc), "scn_1", 8, FPS).dropped == []  # na divisão, vai para a segunda parte
    scene.shots[0].origin = "user"
    assert remove_cut(doc, _cuts(doc), "scn_1", FPS).dropped == ["shot", "shot"]  # a abertura some com a cena, sem aviso


def test_moving_the_cut_back_gives_the_video_back():
    """O plano de vídeo que abre a cena acompanha o corte (a imagem não sai do lugar na fala) e volta ao que era."""
    doc = _doc([5, 6, 5])
    media = MediaRef(kind="clip", source="library", asset="a/p.jpg", video="a/v.mp4", dur_s=30.0, tier="own", start_s=1.0)
    doc.scene("scn_1").shots = [SubShot(source="media", media=media, clip_in=2.0, speed=1.5), SubShot(at="para")]
    later = move_cut(doc, _cuts(doc), "scn_1", 7, FPS).doc
    assert later.scene("scn_1").shots[0].clip_in == pytest.approx(2.0 + 2 * STEP * 1.5, abs=0.002)
    back = move_cut(later, _cuts(later), "scn_1", 5, FPS).doc
    assert back.scene("scn_1").shots[0].clip_in == pytest.approx(2.0, abs=0.002)
    early = move_cut(doc, _cuts(doc), "scn_1", 1, FPS).doc
    assert early.scene("scn_1").shots[0].clip_in == pytest.approx(1.0)  # não passa do começo do trecho
    same = move_cut(doc, _cuts(doc), "scn_2", 10, FPS).doc  # o começo da cena não mudou
    assert same.scene("scn_1").shots[0].clip_in == 2.0
    doc.scene("scn_1").shots[0].clip_in = None  # sem entrada escolhida, o vídeo começa com a cena
    assert move_cut(doc, _cuts(doc), "scn_1", 7, FPS).doc.scene("scn_1").shots[0].clip_in is None


def test_old_project_keeps_its_captions():
    """Projeto de antes do storyboard novo: gravar a divisão da fala não troca a legenda dele para algarismos."""
    doc = _doc(None, [Scene(id=f"scn_{i}", segment_id="seg_0", part=i, parts=2, visual=Visual(prompt="x"))
                      for i in range(2)])
    doc.scene("scn_end").span = None
    assert not digit_captions(doc)
    cuts = _cuts(doc)
    out = move_cut(doc, cuts, "scn_1", cuts.ranges[1][0] + 1, FPS).doc
    assert out.scene("scn_0").span is not None and not digit_captions(out)
    assert digit_captions(move_cut(_doc([5, 6, 5]), _cuts(_doc([5, 6, 5])), "scn_1", 7, FPS).doc)


# --- dividir --------------------------------------------------------------------------------------------------------


def test_split_shares_words_effects_and_the_picture():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").fx = [FxEvent(type="punch", at="rato"),
                             FxEvent(type="highlight", at="buraco", params={"rect": [0.1, 0.1, 0.3, 0.1]}),
                             FxEvent(type="text_pop", at="para")]
    doc.scene("scn_1").fx[1].at = "fugiu"
    result = split_at(doc, _cuts(doc), "scn_1", 8, FPS)
    scenes = result.doc.scenes_of("seg_0")
    assert [s.span for s in scenes] == [5, 3, 3, 5] and [s.part for s in scenes] == [0, 1, 2, 3]
    created = result.doc.scene(result.scene_id)
    assert created is scenes[2] or created.id == scenes[2].id
    assert created.visual.reuse_of == "scn_1" and created.transition_in == "cut"
    assert [e.type for e in scenes[1].fx] == ["punch"]
    assert [e.type for e in created.fx] == ["highlight", "text_pop"]  # a mesma imagem: o marca-texto acompanha
    assert result.dropped == []


@pytest.mark.parametrize("word", [5, 11, 0, 15])
def test_split_needs_a_word_on_each_side(word):
    doc = _doc([5, 6, 5])
    with pytest.raises(OpError, match="entre duas palavras"):
        split_at(doc, _cuts(doc), "scn_1", word, FPS)


def test_split_of_a_real_clip_continues_the_video():
    doc = _doc([5, 6, 5])
    media = MediaRef(kind="clip", source="library", asset="a/p.jpg", video="a/v.mp4", dur_s=30.0, tier="own")
    doc.scene("scn_1").visual = Visual(prompt="x", media=media)
    cuts = _cuts(doc)
    result = split_at(doc, cuts, "scn_1", 8, FPS)
    created = result.doc.scene(result.scene_id)
    offset = cuts.words[8].start - CUT_LEAD_S - cuts.bounds[1]
    assert created.visual.media.video == "a/v.mp4" and created.visual.reuse_of is None
    assert [s.source for s in created.shots] == ["media"]
    assert created.shots[0].clip_in == pytest.approx(offset, abs=0.002)
    again = split_at(result.doc, _cuts(result.doc), created.id, 10, FPS)
    third = again.doc.scene(again.scene_id)
    assert third.shots[0].clip_in == pytest.approx(offset + 2 * STEP, abs=0.002)
    assert again.doc.scene(created.id).shots[0].clip_in == pytest.approx(offset, abs=0.002)


def test_split_of_a_clip_scene_with_shots_continues_its_own_video():
    """Os planos "da própria cena" mostram o vídeo no tempo dela: na segunda parte eles continuam de onde estavam."""
    media = MediaRef(kind="clip", source="library", asset="a/p.jpg", video="a/v.mp4", dur_s=30.0, tier="own", hold=True)
    doc = _doc([5, 6, 5])
    scene = doc.scene("scn_1")
    scene.visual = Visual(prompt="x", media=media)
    scene.shots = [SubShot(), SubShot(at="fugiu", framing={"scale": 1.3, "x": 0.5, "y": 0.4})]
    cuts = _cuts(doc)
    result = split_at(doc, cuts, "scn_1", 7, FPS)
    created = result.doc.scene(result.scene_id)
    assert [(s.at, s.source, s.hold) for s in created.shots] == [(None, "media", True), ("fugiu", "media", True)]
    assert created.shots[0].clip_in == pytest.approx(cuts.words[7].start - CUT_LEAD_S - cuts.bounds[1], abs=0.002)
    assert created.shots[1].clip_in == pytest.approx(cuts.words[8].start - cuts.bounds[1], abs=0.002)
    assert created.shots[1].framing.scale == 1.3
    assert [(s.at, s.source) for s in result.doc.scene("scn_1").shots] == [(None, "self")]
    # sem plano de abertura, o vídeo da cena também continua
    scene.shots = [SubShot(at="para", framing={"scale": 1.3, "x": 0.5, "y": 0.4})]
    result = split_at(doc, cuts, "scn_1", 7, FPS)
    shots = result.doc.scene(result.scene_id).shots
    assert [(s.at, s.source) for s in shots] == [(None, "media"), ("para", "media")]


def test_split_of_a_card_over_a_clip_does_not_start_the_video():
    """Atrás do cartão fica o quadro parado do clipe: a segunda parte continua igual, sem o vídeo tocando."""
    media = MediaRef(kind="clip", source="library", asset="a/p.jpg", video="a/v.mp4", dur_s=30.0, tier="own")
    scenes = [Scene(id="scn_0", segment_id="seg_0", kind="quote", visual=Visual(type="none", media=media),
                    overlay_text={"pt-BR": "Foi ele"})]
    result = split_at(_doc([16], scenes), _cuts(_doc([16], scenes)), "scn_0", 6, FPS)
    created = result.doc.scene(result.scene_id)
    assert created.shots == [] and created.visual.media == media and created.kind == "quote"


@pytest.mark.parametrize(("kind", "number"), [("quote", None), ("text", None), ("count", 3)])
def test_split_of_a_card_keeps_its_text(kind, number):
    scenes = [Scene(id="scn_0", segment_id="seg_0", kind=kind, number=number, visual=Visual(type="none"),
                    overlay_text={"pt-BR": "Foi ele"})]
    result = split_at(_doc([16], scenes), _cuts(_doc([16], scenes)), "scn_0", 6, FPS)
    created = result.doc.scene(result.scene_id)
    assert (created.kind, created.overlay_text, created.number) == (kind, {"pt-BR": "Foi ele"}, number)


def test_split_of_a_scene_with_shots_continues_the_one_on_screen():
    doc = _doc([5, 6, 5])
    pool = Pool(items=[PoolItem(id="p1", tier="own", media="clip", path="a/x.mp4", start_s=4.0, dur_s=20.0)])
    doc.scene("scn_1").shots = [SubShot(), SubShot(at="rato", source="pool", pool_id="p1"), SubShot(at="o#2")]
    cuts = _cuts(doc)
    result = split_at(doc, cuts, "scn_1", 9, FPS, pool)
    created = result.doc.scene(result.scene_id)
    assert [(s.at, s.source) for s in result.doc.scene("scn_1").shots] == [(None, "self"), ("rato", "pool")]
    assert [(s.at, s.source) for s in created.shots] == [(None, "pool"), ("o", "self")]
    assert created.shots[0].clip_in == pytest.approx(4.0 + (cuts.words[9].start - CUT_LEAD_S - cuts.words[7].start),
                                                     abs=0.002)


def test_split_of_a_data_card_leaves_the_data_on_the_first_half():
    scenes = [Scene(id="scn_0", segment_id="seg_0", kind="stat", visual=Visual(type="none"),
                    card=SceneCard(value={"pt-BR": "10%"}))]
    doc = _doc([16], scenes)
    result = split_at(doc, _cuts(doc), "scn_0", 6, FPS)
    created = result.doc.scene(result.scene_id)
    assert created.kind == "text" and created.card is None
    assert result.doc.scene("scn_0").card.value == {"pt-BR": "10%"}


# --- apagar ---------------------------------------------------------------------------------------------------------


def test_remove_lets_the_previous_scene_cover_the_speech():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").fx = [FxEvent(type="punch", at="fugiu"),
                             FxEvent(type="arrow", at="rato", params={"rect": [0, 0, 1, 1]})]
    result = remove_cut(doc, _cuts(doc), "scn_1", FPS)
    assert result.scene_id == "scn_0" and result.dropped == ["arrow"]
    scenes = result.doc.scenes_of("seg_0")
    assert [(s.id, s.span, s.part) for s in scenes] == [("scn_0", 11, 0), ("scn_2", 5, 1)]
    assert [(e.type, e.at) for e in scenes[0].fx] == [("punch", "fugiu")]


def test_remove_the_first_scene_lets_the_next_cover():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").fx = [FxEvent(type="punch", at="rato")]
    doc.scene("scn_0").fx = [FxEvent(type="text_pop", at="rato")]
    result = remove_cut(doc, _cuts(doc), "scn_0", FPS)
    assert result.scene_id == "scn_1"
    scene = result.doc.scene("scn_1")
    # o que já era da cena não muda de posição; o que chega entra no fim
    assert scene.span == 11 and [(e.type, e.at) for e in scene.fx] == [("punch", "rato#2"), ("text_pop", "rato")]


def test_remove_keeps_the_picture_another_scene_borrowed():
    doc = _doc([5, 6, 5])
    doc.scene("scn_2").visual = Visual(reuse_of="scn_1")
    out = remove_cut(doc, _cuts(doc), "scn_1", FPS).doc
    assert out.scene("scn_2").visual.prompt == "x" and out.scene("scn_2").visual.reuse_of is None


def test_remove_of_the_only_scene_is_refused():
    doc = _doc([16])
    with pytest.raises(OpError, match="única cena"):
        remove_cut(doc, _cuts(doc), "scn_0", FPS)


def test_split_then_remove_gives_the_same_division_back():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").fx = [FxEvent(type="punch", at="rato"), FxEvent(type="text_pop", at="para")]
    split = split_at(doc, _cuts(doc), "scn_1", 8, FPS)
    back = remove_cut(split.doc, _cuts(split.doc), split.scene_id, FPS)
    assert [s.span for s in back.doc.scenes_of("seg_0")] == [5, 6, 5]
    assert [(e.type, e.at) for e in back.doc.scene("scn_1").fx] == [("punch", "rato"), ("text_pop", "para")]


# --- efeitos e textos -----------------------------------------------------------------------------------------------


def test_move_fx_to_another_scene_becomes_the_users():
    doc = _doc([5, 6, 5])
    doc.scene("scn_0").fx = [FxEvent(type="meme", at="gato", params={"lib_id": "m1"}), FxEvent(type="punch", at="viu")]
    out = move_fx(doc, "scn_0", 0, "scn_1", "fugiu").doc
    assert [e.type for e in out.scene("scn_0").fx] == ["punch"]
    assert [(e.type, e.at, e.origin, e.params["lib_id"]) for e in out.scene("scn_1").fx] == [
        ("meme", "fugiu", "user", "m1")]
    same = move_fx(doc, "scn_0", 1, "scn_0", "rato").doc
    assert [(e.type, e.at) for e in same.scene("scn_0").fx] == [("meme", "gato"), ("punch", "rato")]


def test_move_fx_refuses_the_one_that_points_to_the_picture():
    doc = _doc([5, 6, 5])
    doc.scene("scn_0").fx = [FxEvent(type="circle", at="gato", params={"rect": [0, 0, 1, 1]})]
    with pytest.raises(OpError, match="aponta para a imagem"):
        move_fx(doc, "scn_0", 0, "scn_1", "fugiu")
    with pytest.raises(OpError, match="não encontrado"):
        move_fx(doc, "scn_0", 3, "scn_1", "fugiu")


def _with_meme(origin: str) -> ProjectDoc:
    doc = _doc([5, 6, 5])
    doc.scene("scn_0").fx = [FxEvent(type="punch", at="gato"),
                             FxEvent(type="meme", at="viu", params={"lib_id": "m1"}, origin=origin),
                             FxEvent(type="sfx", at="viu", params={"purpose": "accent", "kind": "pop"}),
                             FxEvent(type="sfx", at="viu", params={"purpose": "gag", "kind": "swish"}, origin=origin),
                             FxEvent(type="sfx", at="rato", params={"purpose": "gag", "kind": "pop"})]
    return doc


def test_the_sound_of_the_meme_goes_wherever_the_meme_goes():
    doc = _with_meme("planner")
    assert companion(doc.scene("scn_0"), 1) == 3 and companion(doc.scene("scn_0"), 0) is None
    result = move_fx(doc, "scn_0", 1, "scn_1", "fugiu")
    assert [(e.type, e.at) for e in result.doc.scene("scn_0").fx] == [("punch", "gato"), ("sfx", "viu"), ("sfx", "rato")]
    moved = result.doc.scene("scn_1").fx
    assert [(e.type, e.at, e.origin) for e in moved] == [("meme", "fugiu", "user"), ("sfx", "fugiu", "user")]
    assert result.fx == 0
    same = change_fx(doc, "scn_0", 1, at="rato", locked=True).doc.scene("scn_0").fx
    assert [(e.type, e.at, e.locked) for e in same] == [("punch", "gato", False), ("meme", "rato", True),
                                                        ("sfx", "viu", False), ("sfx", "rato", True),
                                                        ("sfx", "rato", False)]


@pytest.mark.parametrize(("origin", "left"), [("user", [("punch", False), ("sfx", False), ("sfx", False)]),
                                              ("planner", [("punch", False), ("meme", True), ("sfx", False),
                                                           ("sfx", True), ("sfx", False)])])
def test_deleting_the_meme_takes_its_sound(origin, left):
    out = remove_fx(_with_meme(origin), "scn_0", 1).doc.scene("scn_0").fx
    assert [(e.type, e.off) for e in out] == left


def test_deleted_effects_do_not_fill_the_scene():
    """O efeito apagado do planejador fica no documento (`off`), mas não ocupa a vaga de um novo."""
    doc = _doc([5, 6, 5])
    doc.scene("scn_0").fx = [FxEvent(type="punch", at="gato", params={"off": True}, origin="user"),
                             FxEvent(type="punch", at="viu")]
    out = add_fx(doc, "scn_0", [FxEvent(type="text_pop", at="rato", origin="user")], 2)
    assert [e.type for e in out.doc.scene("scn_0").fx] == ["punch", "punch", "text_pop"] and out.fx == 2
    with pytest.raises(OpError, match="efeitos demais"):
        add_fx(out.doc, "scn_0", [FxEvent(type="shake", at="rato", origin="user")], 2)


def test_change_fx_sets_and_clears_params():
    doc = _with_meme("planner")
    out = change_fx(doc, "scn_0", 0, dur_ms=900, params={"scale": 1.3}).doc.scene("scn_0").fx[0]
    assert (out.dur_ms, out.params, out.origin) == (900, {"scale": 1.3}, "user")
    doc.scene("scn_0").fx[0].params["scale"] = 1.2
    assert change_fx(doc, "scn_0", 0, params={"scale": None}).doc.scene("scn_0").fx[0].params == {}
    with pytest.raises(OpError, match="não encontrado"):
        change_fx(doc, "scn_0", 9)


def test_set_texts_writes_and_clears():
    doc = _doc([5, 6, 5])
    out = set_texts(doc, "scn_0", {"headline": "  Olha   isso ", "stamp": "BOATO", "source": "IGN"}, "pt-BR").doc
    card = out.scene("scn_0").card
    assert card.headline == {"pt-BR": "Olha isso"} and card.stamp == {"pt-BR": "BOATO"} and card.source == "IGN"
    cleared = set_texts(out, "scn_0", {"headline": "", "source": None}, "pt-BR").doc.scene("scn_0").card
    assert cleared.headline == {} and cleared.source is None and cleared.stamp == {"pt-BR": "BOATO"}
    assert set_texts(doc, "scn_1", {"overlay": "GTA 6"}, "pt-BR").doc.scene("scn_1").overlay_text == {"pt-BR": "GTA 6"}
    assert set_texts(doc, "scn_1", {"headline": ""}, "pt-BR").doc.scene("scn_1").card is None
    with pytest.raises(OpError, match="desconhecido"):
        set_texts(doc, "scn_0", {"prompt": "x"}, "pt-BR")


# --- material -------------------------------------------------------------------------------------------------------

CLIP = MediaRef(kind="clip", source="library", asset="a/p.jpg", video="a/v.mp4", dur_s=20.0, hold=True, tier="own",
                title="Meu gameplay")


def test_new_material_keeps_what_belongs_to_the_speech():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").fx = [FxEvent(type="text_pop", at="rato"), FxEvent(type="meme", at="fugiu"),
                             FxEvent(type="highlight", at="para", params={"rect": [0, 0, 1, 1]}),
                             FxEvent(type="arrow", at="para", params={"rect": [0, 0, 1, 1]}, locked=True)]
    doc.scene("scn_1").shots = [SubShot(), SubShot(at="rato", framing={"scale": 1.2, "x": 0.5, "y": 0.5})]
    result = set_material(doc, "scn_1", CLIP)
    scene = result.doc.scene("scn_1")
    assert scene.visual.media.video == "a/v.mp4" and scene.visual.prompt == "x"  # a imagem de IA fica de reserva
    assert [e.type for e in scene.fx] == ["text_pop", "meme", "arrow"] and result.dropped == ["highlight"]
    assert scene.shots == [] and doc.scene("scn_1").visual.media is None
    back = set_material(result.doc, "scn_1", None).doc.scene("scn_1")
    assert back.visual.media is None and back.visual.prompt == "x"
    with pytest.raises(OpError, match="não tem mídia"):
        set_material(doc, "scn_1", None)


def test_locked_shot_survives_the_new_material():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").shots = [SubShot(), SubShot(at="rato", locked=True), SubShot(at="para")]
    shots = set_material(doc, "scn_1", CLIP).doc.scene("scn_1").shots
    assert [(s.at, s.locked) for s in shots] == [(None, False), ("rato", True)]


@pytest.mark.parametrize(("background", "kind"), [(False, "image"), (True, "stat")])
def test_card_becomes_an_image_or_gets_the_material_behind(background, kind):
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").kind, doc.scene("scn_1").card = "stat", SceneCard(value={"pt-BR": "10%"})
    scene = set_material(doc, "scn_1", CLIP, background=background).doc.scene("scn_1")
    assert scene.kind == kind and scene.card.value == {"pt-BR": "10%"}


def test_only_one_shot_changes():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").shots = [SubShot(), SubShot(at="rato", framing={"scale": 1.2, "x": 0.5, "y": 0.5}, locked=True)]
    scene = set_material(doc, "scn_1", CLIP, shot=1).doc.scene("scn_1")
    assert scene.visual.media is None and [s.source for s in scene.shots] == ["self", "media"]
    assert (scene.shots[1].at, scene.shots[1].locked, scene.shots[1].origin) == ("rato", True, "user")
    assert scene.shots[1].media.video == "a/v.mp4"
    with pytest.raises(OpError, match="plano"):
        set_material(doc, "scn_1", CLIP, shot=7)


def test_other_scenes_keep_the_picture_they_borrowed():
    """Trocar o material da cena não muda as outras que mostravam a imagem dela."""
    doc = _doc([5, 6, 5])
    doc.scene("scn_0").visual = Visual(prompt="o gato", seed=9)
    doc.scene("scn_1").visual = Visual(reuse_of="scn_0")
    doc.scene("scn_2").visual = Visual(reuse_of="scn_0")
    out = set_material(doc, "scn_0", CLIP).doc
    assert out.shown_media(out.scene("scn_1")) is None and out.shown_media(out.scene("scn_2")) is None
    assert out.scene("scn_1").visual.prompt == "o gato" and out.scene("scn_1").visual.seed == 9
    assert out.scene("scn_2").visual.reuse_of == "scn_1"
    assert out.scene("scn_0").visual.prompt == "o gato"  # a reserva dela também fica


def test_borrower_of_a_borrower_points_to_the_owner():
    doc = _doc([5, 6, 5])
    doc.scene("scn_0").visual = Visual(prompt="o gato", seed=9)
    doc.scene("scn_1").visual = Visual(reuse_of="scn_0")
    doc.scene("scn_2").visual = Visual(reuse_of="scn_1")
    out = set_material(doc, "scn_1", CLIP).doc
    assert out.scene("scn_2").visual.reuse_of == "scn_0" and out.shown_media(out.scene("scn_2")) is None


def test_locked_scene_refuses_the_material():
    doc = _doc([5, 6, 5])
    doc.scene("scn_1").locked = True
    with pytest.raises(EditLocked):
        set_material(doc, "scn_1", CLIP)


# --- com a timeline de verdade --------------------------------------------------------------------------------------


def test_the_cut_lands_on_the_same_frame_the_timeline_builds():
    """A divisão que a tela mostra é a que o vídeo tem: o mesmo `scene_bounds` nas duas contas."""
    style = get_style("curiosidades-short")
    doc = _doc([5, 6, 5])
    rel = [Word(w.text, w.start - 1.0, w.end - 1.0) for w in _words()]
    clips = {"seg_0": NarrationClip("seg_0", "a.wav", len(WORDS) * STEP + 0.2, rel),
             "seg_1": NarrationClip("seg_1", "b.wav", 1.0, [Word("fim", 0.0, 0.4)])}
    images = {s.id: f"cache/{s.id}.jpg" for s in doc.scenes}

    def cut_of(d: ProjectDoc) -> int:
        tl = build_timeline(d, style, "pt-BR", clips, images)
        return next(s["from"] for s in tl["scenes"] if s["id"] == "scn_1")

    before = cut_of(doc)
    out = move_cut(doc, _cuts(doc), "scn_1", 7, FPS).doc
    assert cut_of(out) - before == round(2 * STEP * style.format.fps)
