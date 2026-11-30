"""Memes virais (ADR 0004 §3.8): a importação da pasta (`meme_stickers --importar`), a licença `fair_comment` com a
etiqueta `viral` que só entra no automático do estilo que liga `grammar.meme_viral`, as regras do planejador para o
meme em corte e as contas do corte no renderer (Node, pula sem Node 22.6+).

Tudo offline: as imagens de teste são geradas aqui (figurinha transparente, WebP animado, foto retangular).
"""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from studio.config import REPO_ROOT
from studio.core.editing import reactions
from studio.core.project.document import ProjectDoc, Scene, Visual
from studio.core.project.document import Segment as Seg
from studio.core.project.pool import Pool
from studio.core.styles.library import get_style
from studio.core.styles.schema import EditGrammar, grammar_for, policy_warnings
from studio.media import meme_library, meme_stickers
from studio.workers.pipeline import edit_plan
from tests.test_renderer_fx import _node

# --- arquivos de teste --------------------------------------------------------------------------------------------------


def _sticker_png(path: Path, size: tuple[int, int] = (600, 400), margin: int = 80) -> Path:
    """Figurinha do WhatsApp: o desenho no meio e borda transparente em volta."""
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([margin, margin, size[0] - margin - 1, size[1] - margin - 1], fill=(240, 200, 60, 255))
    im.save(path, "PNG")
    return path


def _animated_webp(path: Path) -> Path:
    """WebP animado que começa vazio (como muita figurinha animada): o quadro bom é o segundo."""
    empty = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    cat = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    ImageDraw.Draw(cat).rectangle([60, 40, 240, 260], fill=(90, 90, 200, 255))
    late = cat.copy()
    ImageDraw.Draw(late).rectangle([0, 0, 20, 20], fill=(255, 0, 0, 255))
    empty.save(path, "WEBP", save_all=True, append_images=[cat, late], duration=120, loop=0, lossless=True)
    return path


def _photo_jpg(path: Path, size: tuple[int, int] = (2000, 1500)) -> Path:
    """Foto retangular (o meme que é print de foto), sem transparência."""
    im = Image.new("RGB", size, (30, 120, 60))
    ImageDraw.Draw(im).rectangle([size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4], fill=(220, 220, 220))
    im.save(path, "JPEG", quality=90)
    return path


# --- importação -----------------------------------------------------------------------------------------------------------


def test_import_folder_registers_viral_memes_with_emotions_credits_and_shapes(isolated_settings, tmp_path):
    folder = tmp_path / "virais"
    folder.mkdir()
    _sticker_png(folder / "gato-chorando__triste.png")
    _animated_webp(folder / "huh__confuso+surpreso.webp")
    _photo_jpg(folder / "gato-julgando__desconfiado.jpg")
    _sticker_png(folder / "sem-emocao.png")
    _sticker_png(folder / "estranho__raivoso.png")
    (folder / "leia-me.txt").write_text("não é imagem", encoding="utf-8")
    (folder / "gato-chorando__triste.png.json").write_text(json.dumps({
        "nome": "Crying cat", "origem": "foto viral, origem desconhecida",
        "url": "https://knowyourmeme.com/memes/crying-cat"}), encoding="utf-8")
    (folder / "memes.json").write_text(json.dumps({
        "huh": {"nome": "Huh cat", "origem": "vídeo viral de 2023", "url": "https://example.org/huh-cat"},
        "gato-julgando": {"nome": "Judging cat", "url": "javascript:alert(1)"}}), encoding="utf-8")

    report = meme_stickers.import_folder(folder, work=tmp_path / "w")
    assert {r.item_id: r.shape for r in report.done} == {"gato-chorando": "figurinha", "huh": "figurinha",
                                                          "gato-julgando": "foto"}
    reasons = {r.file: r.reason for r in report.skipped}
    assert set(reasons) == {"sem-emocao.png", "estranho__raivoso.png"}
    assert "sem emoção" in reasons["sem-emocao.png"] and "raivoso" in reasons["estranho__raivoso.png"]
    assert any("gato-julgando" in n and "sem link" in n for n in report.notes)  # o link `javascript:` não vale

    items = {i.id: i for i in meme_library.user_items()}
    crying = items["gato-chorando"]
    assert crying.license == "fair_comment" and crying.risk == "medium" and crying.viral
    assert {"triste", "viral", "gato"} <= set(crying.tags) and crying.max_ms == meme_stickers.IMPORT_MS
    assert crying.note == "meme viral: Crying cat" and crying.author == "foto viral, origem desconhecida"
    assert crying.source_url == "https://knowyourmeme.com/memes/crying-cat"
    assert not crying.auto() and crying.auto(viral=True)  # só no estilo que liga os memes virais
    assert crying.public()["license_label"] == meme_library.VIRAL_LABEL and crying.public()["viral"] is True
    with Image.open(crying.path()) as im:
        assert im.mode == "RGBA" and im.size == (440, 240)  # sem a borda transparente
        assert im.getchannel("A").getbbox() == (0, 0, 440, 240)
    huh = items["huh"]
    assert {"confuso", "surpreso", "viral"} <= set(huh.tags) and huh.note == "meme viral: Huh cat"
    with Image.open(huh.path()) as im:
        assert im.size == (181, 221)  # o segundo quadro (o primeiro é vazio), aparado
    judging = items["gato-julgando"]
    assert judging.source_url == "" and judging.note == "meme viral: Judging cat"
    with Image.open(judging.path()) as im:
        assert im.mode == "RGB" and im.size == (1024, 768)  # a foto fica retangular, no tamanho máximo

    # de novo, com a emoção trocada no nome: atualiza o mesmo item, sem duplicar
    (folder / "gato-julgando__desconfiado.jpg").rename(folder / "gato-julgando__desconfiado+bravo.jpg")
    again = meme_stickers.import_folder(folder, work=tmp_path / "w")
    assert all(r.updated for r in again.done) and len(meme_library.user_items()) == 3
    assert {"desconfiado", "bravo"} <= set(meme_library.get("gato-julgando").tags)
    assert sorted(p.name for p in meme_library.memes_root().glob("*.png")) == [
        "gato-chorando.png", "gato-julgando.png", "huh.png"]


def test_import_cli_and_license_option(isolated_settings, tmp_path, capsys):
    folder = tmp_path / "meus"
    folder.mkdir()
    _sticker_png(folder / "minha-cara__surpreso.png")
    assert meme_stickers.main(["--importar", str(folder), "--licenca", "own", "--etiquetas", ""]) == 0
    out = capsys.readouterr().out
    assert "importado: minha-cara__surpreso.png -> minha-cara (figurinha)" in out
    item = meme_library.get("minha-cara")
    assert item.license == "own" and not item.viral and item.auto() and "viral" not in item.tags
    assert meme_stickers.main(["--importar", str(folder), "--licenca", "roubada"]) == 2
    assert meme_stickers.main(["--importar", str(tmp_path / "nao-existe")]) == 0  # nada a importar: só o aviso
    assert "pasta não encontrada" in capsys.readouterr().out


def test_name_parsing_and_first_good_frame(tmp_path):
    assert meme_stickers.parse_name("gato-chorando__triste+Medo") == ("gato-chorando", ["triste", "medo"])
    assert meme_stickers.parse_name("sem-emocao") == ("sem-emocao", [])
    assert "confuso" in reactions.REACTION_IDS and reactions.find_cue("Ué, não entendi nada".split()).reaction == "confuso"
    with Image.open(_animated_webp(tmp_path / "a.webp")) as im:
        frame = meme_stickers.first_good_frame(im)
    assert frame.getpixel((150, 150)) == (90, 90, 200, 255) and frame.getpixel((5, 5))[3] == 0


# --- licença e escolha ----------------------------------------------------------------------------------------------------


def _png_bytes(transparent: bool = True) -> bytes:
    buf = io.BytesIO()
    if transparent:
        im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse([20, 20, 236, 236], fill=(200, 160, 40, 255))
    else:
        im = Image.new("RGB", (320, 240), (40, 90, 160))
    im.save(buf, "PNG")
    return buf.getvalue()


def _add(tmp_path: Path, lib_id: str, tags: list[str], *, license: str = "fair_comment", viral: bool = True,
         transparent: bool = True, risk: str | None = None) -> meme_library.MemeItem:
    src = tmp_path / f"{lib_id}.png"
    src.write_bytes(_png_bytes(transparent))
    return meme_library.add(src, license=license, tags=[*tags, *(["viral", "gato"] if viral else [])], risk=risk,
                            max_ms=1400, lib_id=lib_id, note=f"meme viral: {lib_id}", author="viral",
                            source_url=f"https://example.org/{lib_id}")


def test_viral_memes_enter_auto_only_with_the_style_opt_in(isolated_settings, tmp_path):
    huh = _add(tmp_path, "huh", ["surpreso"])
    _add(tmp_path, "cena-filme", ["surpreso"], viral=False)  # terceiro, mas não viral: nunca no automático
    own = _add(tmp_path, "meu-susto", ["surpreso"], license="own", viral=False)
    _add(tmp_path, "arriscado", ["medo"], risk="high")
    assert meme_library.pick("surpreso", 1).id == own.id  # sem o estilo ligar: só o próprio
    assert meme_library.pick("surpreso", 1, viral=True).id == huh.id  # ligado: o viral primeiro
    assert meme_library.pick("surpreso", 1, exclude={"huh"}, viral=True).id == own.id
    assert meme_library.pick("medo", 1, viral=True) is None  # risco alto nunca
    viral_notes = [w for w in meme_library.warnings() if "viral" in w]
    assert len(viral_notes) == 1 and viral_notes[0].startswith("2 meme(s) viral(is)")  # um aviso só, não um por meme


def test_grammar_opt_in_fields_and_policy_warning():
    plain = EditGrammar()
    assert (plain.meme_viral, plain.meme_display, plain.meme_emotions) == (False, "auto", [])
    viral = EditGrammar(meme_viral=True)
    assert viral.meme_per_min == pytest.approx(0.5)  # a cota padrão das piadas, não o 0
    assert EditGrammar(meme_emotions=["Medo", "medo", "surpreso"]).meme_emotions == ["medo", "surpreso"]
    with pytest.raises(ValueError):
        EditGrammar(meme_emotions=["raivoso"])
    with pytest.raises(ValueError):
        EditGrammar(meme_display="tela-cheia")
    style = get_style("curiosidades-short", {"edit": {"grammar": {"meme_viral": True}}})
    assert any("Memes virais" in w for w in policy_warnings(style))
    assert not any("Memes virais" in w for w in policy_warnings(get_style("curiosidades-short", PLAIN_SHORT)))


# --- planejador -------------------------------------------------------------------------------------------------------------

VIRAL_SHORT = {"edit": {"grammar": {"meme_viral": True}}}
PLAIN_SHORT = {"edit": {"grammar": {"meme_viral": False}}}
"""O preset de curiosidades liga os memes virais desde 27/11: o teste sem eles desliga de propósito."""
TEXTS = [
    "Isso parece inacreditável, mas tem uma explicação simples que pouca gente conhece hoje.",  # gancho
    "O primeiro detalhe é estranho: o sinal aparece sempre na mesma hora, todos os dias do ano.",  # desconfiado
    "E o registro mais antigo é inacreditável, porque vem de um aparelho que nem existia na época.",  # seguida
    "Os técnicos mediram a frequência várias vezes e anotaram tudo num caderno de capa azul.",
    "O resultado foi inacreditável para todos eles, e ninguém repetiu a medição nos anos seguintes.",  # surpreso
    "Mesmo assim, a estação continuou transmitindo sem parar pelos anos seguintes, noite após noite.",
    "Muitos ouvintes choraram de emoção quando ouviram a gravação completa pela primeira vez.",  # triste
    "São cinquenta anos de sinal no ar, inacreditável, segundo o levantamento mais completo.",  # cartão
    "Até hoje ninguém sabe dizer quem opera aquele transmissor perdido no meio do nada.",
    "Siga o canal para ver a próxima parte dessa história esquisita.",  # chamada final
]


def _doc(texts: list[str], style_id: str, *, cards: dict[int, str] | None = None, overlay: set[int] = frozenset()
         ) -> ProjectDoc:
    roles = ["hook", *(["body"] * (len(texts) - 2)), "cta"]
    segments = [Seg(id=f"seg{i}", role=roles[i], text={"pt-BR": t}) for i, t in enumerate(texts)]
    scenes = [Scene(id=f"scn{i}", segment_id=f"seg{i}", kind=(cards or {}).get(i, "image"),
                    visual=Visual(prompt=f"cena {i}"), overlay_text={"pt-BR": "TEXTO NA TELA"} if i in overlay else {})
              for i in range(len(texts))]
    return ProjectDoc(id="prj_viral", title="Sinal", style_id=style_id, seed=5, segments=segments, scenes=scenes)


def _memes(doc: ProjectDoc) -> list[tuple[str, object]]:
    return [(s.id, e) for s in doc.ordered_scenes() for e in s.fx if e.type == "meme"]


def _times(doc: ProjectDoc, style) -> dict[str, float]:
    planner = edit_plan._Planner(doc, style, grammar_for(style), Pool(), set())
    return {b.scene.id: planner._time_of(b, e.at) for b in planner.beats for e in b.scene.fx if e.type == "meme"}


def _library(tmp_path: Path) -> dict[str, meme_library.MemeItem]:
    return {
        "julgando": _add(tmp_path, "gato-julgando", ["desconfiado"], transparent=False),  # foto retangular
        "huh": _add(tmp_path, "huh", ["confuso", "surpreso"]),  # figurinha transparente
        "chorando": _add(tmp_path, "gato-chorando", ["triste"]),
    }


def test_style_meme_tags_keep_only_that_family(isolated_settings, tmp_path):
    """QA de 27/11 (UVB-76): "esses memes de gatinho não encaixam" no terror; o estilo pede só os bizarros em preto e
    branco (`meme_tags: [bizarro]`). O meme sem a etiqueta não entra, mesmo sendo da emoção."""
    lib = _library(tmp_path)
    weird = _add(tmp_path, "incrivel-perturbado", ["surpreso", "bizarro"])
    assert meme_library.pick("surpreso", 1, viral=True, tags=("bizarro",)).id == weird.id
    assert meme_library.pick("desconfiado", 1, viral=True, tags=("bizarro",)) is None  # só o gato julgando: fora
    assert meme_library.pick("desconfiado", 1, viral=True).id == lib["julgando"].id  # sem o filtro, o gato
    assert EditGrammar(meme_tags=["Bizarro", "bizarro", " "]).meme_tags == ["bizarro"]
    style = get_style("curiosidades-short", {"edit": {"grammar": {"meme_viral": True, "meme_tags": ["bizarro"]}}})
    doc = _doc(TEXTS, "curiosidades-short", cards={7: "stat"})
    edit_plan.plan(doc, style, Pool(), recent=set())
    used = [e.params["lib_id"] for _s, e in _memes(doc)]
    assert used and set(used) <= {weird.id}


def test_viral_style_puts_meme_cuts_after_the_line_with_spacing_and_limits(isolated_settings, tmp_path):
    lib = _library(tmp_path)
    style = get_style("curiosidades-short", VIRAL_SHORT)
    doc = _doc(TEXTS, "curiosidades-short", cards={7: "stat"})
    edit_plan.plan(doc, style, Pool(), recent=set())
    memes = _memes(doc)
    # 1 a 2 por Short; nunca no gancho, em cartão, na chamada final nem em duas batidas seguidas (scn2 fica de fora)
    assert [(s, e.params["lib_id"]) for s, e in memes] == [("scn1", lib["julgando"].id), ("scn4", lib["huh"].id)]
    times = _times(doc, style)
    assert times["scn1"] >= edit_plan.CUT_HOOK_S and times["scn4"] - times["scn1"] >= edit_plan.CUT_GAP_S["short"]
    rect, sticker = memes[0][1], memes[1][1]
    assert rect.params["variant"] == "cut" and rect.params["box"] is True and rect.params["aspect"] == pytest.approx(4 / 3, abs=1e-3)
    assert sticker.params["variant"] == "cut" and "box" not in sticker.params and sticker.params["tag"] == "surpreso"
    assert all(1100 <= (e.dur_ms or 0) <= 1500 and "side" not in e.params for _s, e in memes)
    for scene_id, event in memes:  # o som discreto da passagem, no mesmo gatilho
        scene = next(s for s in doc.scenes if s.id == scene_id)
        assert any(e.type == "sfx" and e.at == event.at and e.params["kind"] == edit_plan.CUT_SFX for e in scene.fx)
    # depois da palavra da pista ("estranho"), com tempo de entrar, segurar e sair dentro da cena
    planner = edit_plan._Planner(doc, style, grammar_for(style), Pool(), set())
    beat = next(b for b in planner.beats if b.scene.id == "scn1")
    assert planner._time_of(beat, rect.at) >= planner._time_of(beat, "estranho")
    assert planner._time_of(beat, rect.at) <= beat.end - edit_plan.CUT_MIN_S + 1e-6


def test_no_viral_meme_without_the_opt_in_and_no_repeat_from_the_channel(isolated_settings, tmp_path):
    lib = _library(tmp_path)
    plain = get_style("curiosidades-short", PLAIN_SHORT)
    doc = _doc(TEXTS, "curiosidades-short", cards={7: "stat"})
    edit_plan.plan(doc, plain, Pool(), recent=set())
    assert not _memes(doc)  # o estilo não ligou os memes virais
    style = get_style("curiosidades-short", VIRAL_SHORT)
    recent = _doc(TEXTS, "curiosidades-short", cards={7: "stat"})
    edit_plan.plan(recent, style, Pool(), recent={lib["julgando"].id})  # usado num vídeo recente do canal
    used = [e.params["lib_id"] for _s, e in _memes(recent)]
    assert lib["julgando"].id not in used and used == [lib["huh"].id, lib["chorando"].id]
    # texto na tela e captura não recebem o corte
    covered = _doc(TEXTS, "curiosidades-short", cards={7: "stat"}, overlay={1, 4})
    edit_plan.plan(covered, style, Pool(), recent=set())
    assert all(s not in {"scn1", "scn4"} for s, _e in _memes(covered))


def test_calm_style_gets_one_sober_meme_cut_with_the_listed_emotions(isolated_settings, tmp_path):
    _add(tmp_path, "medroso", ["medo"])
    pensando = _add(tmp_path, "gato-pensando", ["pensando"])
    style = get_style("estoico-short", {"edit": {"grammar": {"meme_viral": True,
                                                             "meme_emotions": ["pensando", "desconfiado"]}}})
    texts = [
        "Epicteto escreveu que algumas coisas dependem de nós e outras não, e isso muda tudo.",
        "O medo do futuro nasce quando tentamos controlar o que nunca esteve nas nossas mãos de verdade.",
        "Será que você está gastando energia com aquilo que não pode mudar, todos os dias, sem perceber?",
        "Separe o que é seu do que não é, e a calma aparece no meio do caos do dia a dia.",
        "Salve para lembrar amanhã cedo, antes de começar o seu dia de trabalho.",
    ]
    doc = _doc(texts, "estoico-short")
    edit_plan.plan(doc, style, Pool(), recent=set())
    memes = _memes(doc)
    assert [(s, e.params["lib_id"]) for s, e in memes] == [("scn2", pensando.id)]  # o medo não está na lista
    assert memes[0][1].params["variant"] == "cut" and memes[0][1].params["calm"] is True


def test_long_video_keeps_meme_cuts_45s_apart(isolated_settings, tmp_path):
    _library(tmp_path)
    for i in range(6):
        _add(tmp_path, f"surpreso-{i}", ["surpreso"])
    style = get_style("curiosidades-longo", {"edit": {"grammar": {"meme_viral": True, "meme_per_min": 3.0}}})
    body = [f"O dado número {i} da série é inacreditável para quem acompanha o assunto há muitos anos seguidos."
            if i % 2 else f"Na parte {i} a gente olha os registros com calma e compara com os anos anteriores."
            for i in range(1, 29)]
    doc = _doc(["Hoje a gente vai olhar uma série de dados curiosos sobre o sinal.", *body,
                "Se inscreva para ver o resto."], "curiosidades-longo")
    edit_plan.plan(doc, style, Pool(), recent=set())
    times = sorted(_times(doc, style).values())
    assert len(times) >= 2
    assert all(b - a >= edit_plan.CUT_GAP_S["long"] for a, b in zip(times, times[1:], strict=False))


# --- renderer -------------------------------------------------------------------------------------------------------------

HARNESS = r"""
import { pathToFileURL } from 'node:url';
const m = await import(pathToFileURL(process.argv[2]).href);
const out = {};
out.env = [-1, 0, 1, 2, 3, 4, 5, 10, 30, 37, 38, 39, 40, 41, 42].map((f) => m.cutEnvelope(f, 42, 30));
out.motion = Array.from({ length: 42 }, (_, f) => m.cutMotion(f, 42, 30));
out.calm = Array.from({ length: 8 }, (_, f) => m.cutMotion(f, 42, 30, true));
const head = [0.1, 0.05, 0.8, 0.09];
out.head = head;
out.vertical = m.cutSpot(true, [0.6, 0.72], 1, 1080 / 1920, [head]);
out.verticalWide = m.cutSpot(true, [0.6, 0.72], 16 / 9, 1080 / 1920, [head]);
const avatar = [0.74, 0.38, 0.26, 0.62];
out.avatar = avatar;
out.landscape = m.cutSpot(false, [0.78, 0.92], 1, 1920 / 1080, [avatar]);
out.none = m.cutSpot(true, [0.04, 0.96], 1, 1080 / 1920, []);
const fx = [{ type: 'meme', from: 10, dur: 42, params: { variant: 'cut' } }];
const ctx = { fps: 30, frames: 120, cuts: [], width: 1080, height: 1920, seed: 1 };
out.focus = [9, 10, 14, 30, 51, 52].map((f) => m.cutFocusAt(f, fx, ctx));
out.cam = m.cameraAt(30, fx, ctx);
out.camBefore = m.cameraAt(5, fx, ctx);
out.isCut = [m.isCutMeme(fx[0]), m.isCutMeme({ type: 'meme', from: 0, dur: 10, params: { display: 'cut' } }),
             m.isCutMeme({ type: 'meme', from: 0, dur: 10, params: { variant: 'corner' } })];
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def cut(tmp_path_factory: pytest.TempPathFactory) -> dict:
    node = _node()
    if node is None:
        pytest.skip("Node 22.6+ (remoção de tipos) indisponível")
    script = tmp_path_factory.mktemp("cut") / "harness.mjs"
    script.write_text(HARNESS, encoding="utf-8")
    math_ts = REPO_ROOT / "renderer" / "src" / "components" / "fx" / "math.ts"
    proc = subprocess.run([*node, "--no-warnings", str(script), str(math_ts)], capture_output=True, text=True,
                          timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _overlap(a: list[float], b: list[float]) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 1e-6 and h > 1e-6 else 0.0


def _box(spot: dict) -> list[float]:
    return [spot["x"] - spot["w"] / 2, spot["y"] - spot["h"] / 2, spot["w"], spot["h"]]


def test_cut_timing_enters_fast_holds_with_a_slow_push_and_leaves_fast(cut: dict):
    env = cut["env"]
    assert env[0] == 0 and env[-1] == 0  # fora do meme
    assert 0 < env[1] < env[2] < env[4] and env[6] == pytest.approx(1)  # sobe em ~150 ms (5 quadros a 30 fps)
    assert env[8] == pytest.approx(1) and env[13] == 0 and 0 < env[11] < 1  # desce nos últimos ~130 ms
    motion = cut["motion"]
    assert motion[0]["scale"] == pytest.approx(0.85, abs=0.08) and motion[0]["opacity"] < 0.5
    peak = max(m["scale"] for m in motion[:8])
    assert 1.0 < peak <= 1.04  # o pulinho da entrada fica em até 4%
    hold = [m["scale"] for m in motion[8:36]]
    assert all(b >= a - 1e-9 for a, b in zip(hold, hold[1:], strict=False))  # aproxima devagar enquanto segura
    assert 1.0 <= hold[0] and hold[-1] <= 1.025
    assert motion[-1]["opacity"] == 0 and motion[-1]["scale"] < hold[-1]  # sai encolhendo e sumindo
    assert all(m["scale"] <= 1.0 + 1e-9 for m in cut["calm"][:5])  # estilo calmo: sem pulinho


def test_cut_spot_is_centered_and_never_covers_captions_headline_or_avatar(cut: dict):
    caption = [0, 0.6, 1, 0.12]
    vertical = cut["vertical"]
    assert abs(vertical["x"] - 0.5) <= 0.12 + 1e-9 and 0.45 <= vertical["w"] <= 0.76 + 1e-9
    assert vertical["h"] <= 0.45 + 1e-9
    assert _overlap(_box(vertical), caption) == 0 and _overlap(_box(vertical), cut["head"]) == 0
    wide = cut["verticalWide"]
    assert wide["w"] == pytest.approx(0.76) and _overlap(_box(wide), caption) == 0  # largura cheia no vertical
    landscape = cut["landscape"]
    assert landscape["w"] <= 0.5 + 1e-9 and _overlap(_box(landscape), cut["avatar"]) == 0
    assert _overlap(_box(landscape), [0, 0.78, 1, 0.14]) == 0
    assert cut["none"] is None  # legenda em toda a altura: o meme não entra


def test_cut_dims_blurs_and_pushes_the_scene_behind(cut: dict):
    focus = cut["focus"]
    assert focus[0] == 0 and 0 < focus[1] < focus[2] and focus[3] == pytest.approx(1) and focus[5] == 0
    assert cut["cam"]["scale"] == pytest.approx(1.03, abs=1e-6) and cut["camBefore"]["scale"] == pytest.approx(1)
    assert cut["isCut"] == [True, True, False]
    rig = (REPO_ROOT / "renderer" / "src" / "components" / "CameraRig.tsx").read_text(encoding="utf-8")
    assert "cutFocusAt(frame, fx" in rig and "brightness(" in rig and "CUT_BLUR * width" in rig
    assert "isCutMeme(e)" in rig  # o meme em corte liga a câmera do fundo
    fx = (REPO_ROOT / "renderer" / "src" / "components" / "fx" / "FxLayer.tsx").read_text(encoding="utf-8")
    assert "variant === 'cut'" in fx and "cutSpot(height > width, caption" in fx and "cutMotion(f, len, fps" in fx
    assert "borderRadius: box ? w * 0.03" in fx  # foto retangular: cantos arredondados (~3% da largura)
