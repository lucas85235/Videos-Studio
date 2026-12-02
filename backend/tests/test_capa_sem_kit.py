"""Capa de canal sem kit de thumb (QA dos 5 canais novos, 25/11): o degradê do pacote vira a imagem do próprio vídeo
e o pacote automático do Short não trava o título de trabalho sem texto."""

from __future__ import annotations

import pytest

from studio.core.project.document import (
    BgLayer,
    PackageCandidate,
    ProjectDoc,
    Scene,
    Segment,
    TextLayer,
    ThumbLayers,
    Visual,
)
from studio.media import thumb_compose
from studio.workers import tasks
from studio.workers.pipeline import authoring
from studio.workers.visual import thumbs


def _doc(**extra) -> ProjectDoc:
    seg = Segment(id="seg_a", text={"pt-BR": "Qual país tem mais fusos horários?"})
    scenes = [
        Scene(id="scn_card", segment_id="seg_a", part=0, parts=3, kind="stat", visual=Visual(type="none")),
        Scene(id="scn_ilha", segment_id="seg_a", part=1, parts=3, visual=Visual(prompt="ilha vulcânica")),
        Scene(id="scn_mapa", segment_id="seg_a", part=2, parts=3, visual=Visual(prompt="mapa")),
    ]
    return ProjectDoc(**{"id": "prj_capa", "title": "Fusos", "style_id": "curiosidades-short", "segments": [seg],
                         "scenes": scenes, **extra})


def _gradient() -> ThumbLayers:
    return ThumbLayers(background=BgLayer(kind="gradient", ref="vice"),
                       text=TextLayer(words="NÃO É A RÚSSIA", fill="yellow", pos="top", size=0.3))


IMAGES = {"scn_ilha": "cache/image/aa/ilha.jpg", "scn_mapa": "cache/image/bb/mapa.jpg"}


def test_gradient_of_a_channel_without_kit_becomes_the_video_image():
    out = thumbs.video_background(_doc(), _gradient(), IMAGES)
    assert out is not None
    assert out.background.kind == "media" and out.background.ref == "media:scn_ilha"  # 1ª cena com imagem
    assert out.background.darken == thumbs.VIDEO_BG_DARKEN
    assert out.text is not None and out.text.words == "NÃO É A RÚSSIA"  # o resto do desenho fica
    pinned = _doc()
    pinned.thumbnail.scene_id = "scn_mapa"
    assert thumbs.video_background(pinned, _gradient(), IMAGES).background.ref == "media:scn_mapa"


def test_video_background_keeps_what_was_a_choice(monkeypatch):
    doc = _doc()
    frame = _gradient()
    frame.background = BgLayer(kind="frame", ref="capa-casal")
    assert thumbs.video_background(doc, frame, IMAGES) is None  # fundo escolhido no pacote
    assert thumbs.video_background(doc, _gradient(), {}) is None  # vídeo ainda sem imagem: fica a prévia
    monkeypatch.setattr(authoring, "thumbkit_manifest", lambda _channel: [{"id": "f1", "kind": "frame"}])
    assert thumbs.video_background(doc, _gradient(), IMAGES) is None  # canal com quadros: o degradê foi escolha


@pytest.mark.parametrize("canvas", [(1080, 1920), (1280, 720)])
def test_cover_window_never_leaves_the_image(canvas):
    """A janela do recorte não passa da imagem nem por arredondamento: 1 em cada 18 tamanhos dava posição -2e-13 (o
    pôster de clipe depois de tirar a tarja preta, por exemplo) e o Pillow recusava ("box offset can't be negative"),
    derrubando a capa."""
    for w in range(400, 2000, 23):
        for h in range(400, 2400, 29):
            left, top, cw, ch = thumb_compose._cover_box((w, h), canvas, 1.0, (0.5, 0.42), (0.5, 0.42))
            assert left >= 0 and top >= 0 and left + cw <= w + 1e-6 and top + ch <= h + 1e-6, (w, h)
    from PIL import Image

    sizes = [(400, 411), (638, 400)]  # (largura, altura) que quebravam
    for size in sizes:
        out, _ = thumb_compose._cover(Image.new("RGB", size), canvas, 1.0, (0.5, 0.42), (0.5, 0.42))
        assert out.size == canvas


def test_auto_package_does_not_lock_the_working_title_without_thumb_text():
    seeded = PackageCandidate(title="Qual país tem mais fusos horários? Não é a Rússia", thumb_text="")
    generated = PackageCandidate(title="O país com MAIS fusos horários é a França", thumb_text="12 RELÓGIOS")
    assert tasks.auto_pick([seeded, generated]) is generated
    assert tasks.auto_pick([seeded]) is seeded  # sem alternativa com texto, fica o que há


def test_video_without_images_uses_the_background_video_frame():
    """Vídeo de fundo no lugar das imagens (gameplay): sem imagem de cena, a capa sai com um quadro do gameplay."""
    poster = "uploads/prj_capa/clips/bg-0123456789abcdef-capa.jpg"
    out = thumbs.video_background(_doc(), _gradient(), {}, fallback=poster)
    assert out is not None and out.background.kind == "upload" and out.background.ref == f"upload:{poster}"
    assert thumbs.video_background(_doc(), _gradient(), IMAGES, fallback=poster).background.ref == "media:scn_ilha"


def test_background_poster_is_a_full_size_frame(isolated_settings):
    import subprocess

    from studio.config import get_settings
    from studio.media import background_video

    data = isolated_settings.data_dir
    proxy = data / "uploads/prj_capa/clips/bg-0123456789abcdef.mp4"
    proxy.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([get_settings().ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=duration=3:size=360x640:rate=30", "-pix_fmt", "yuv420p", str(proxy)], check=True)
    rel = background_video.poster({"path": "uploads/prj_capa/clips/bg-0123456789abcdef.mp4", "seconds": 3.0})
    assert rel == "uploads/prj_capa/clips/bg-0123456789abcdef-capa.jpg"
    from PIL import Image

    with Image.open(data / rel) as im:
        assert im.size == (360, 640)
