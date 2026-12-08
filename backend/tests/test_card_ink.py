"""Tinta do cartão de frase sobre imagem: a escura do estilo de papel vira clara.

O ep. 3 do Money Rerun (prj_k33vgrokbi) saiu com 10 cartões ilegíveis: título, tipográfico e citação em #1E1B18 (tinta
feita para o papel #F3EBDD do estilo) sobre a imagem escurecida ("CHAPTER 1: THE MANIA" sobre o Parlamento, "Jay
Cooke's banana belt" sobre a estação). Sobre imagem, a tinta escura vira o papel do estilo (ou branco); sobre o fundo do
próprio estilo, fica.

As contas de `fx/math.ts` rodam no Node (pula sem Node 22.6+); o resto confere o contrato do `SceneView`.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from studio.config import REPO_ROOT
from tests.test_renderer_fx import _node

COMP = REPO_ROOT / "renderer" / "src" / "components"
MATH = COMP / "fx" / "math.ts"

INK_HARNESS = r"""
import { pathToFileURL } from 'node:url';
const m = await import(pathToFileURL(process.argv[2]).href);
const out = {};
out.money = m.inkOnImage('#1E1B18', '#F3EBDD');
out.whiteboard = m.inkOnImage('#111111', '#F7F5EF');
out.darkOnDark = m.inkOnImage('#1E1B18', '#07080B');
out.lightInk = m.inkOnImage('#F2F2F2', '#07080B');
out.white = m.inkOnImage('#FFFFFF', '#0F2744');
out.yellow = m.inkOnImage('#FFD400', '#000000');
out.short = m.inkOnImage('#111', '#fff');
out.rgb = m.inkOnImage('rgb(30, 27, 24)', '#F3EBDD');
out.named = m.inkOnImage('black', '#F3EBDD');
out.lum = {
  black: m.colorLuminance('#000000'),
  white: m.colorLuminance('#FFFFFF'),
  gray: m.colorLuminance('#808080'),
  money: m.colorLuminance('#1E1B18'),
  paper: m.colorLuminance('#F3EBDD'),
  bad: m.colorLuminance('#12345'),
};
out.darkMax = m.INK_DARK_MAX;
out.paperMin = m.INK_PAPER_MIN;
// Quanto o título escurece a imagem: a escura do Tacoma (0,26), a do Parlamento (0,5) e uma clara (0,9).
out.titleDim = Object.fromEntries([0.26, 0.5, 0.9].map((luma) => [String(luma), m.cardDim(0.55, luma)]));
console.log(JSON.stringify(out));
"""


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def ink_math(tmp_path_factory: pytest.TempPathFactory) -> dict:
    node = _node()
    if node is None:
        pytest.skip("Node 22.6+ (remoção de tipos) indisponível")
    script = tmp_path_factory.mktemp("ink") / "harness.mjs"
    script.write_text(INK_HARNESS, encoding="utf-8")
    proc = subprocess.run([*node, "--no-warnings", str(script), str(MATH)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _linear(srgb: float) -> float:
    return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4


def _contrast(a: float, b: float) -> float:
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def test_dark_ink_becomes_the_style_paper_over_an_image(ink_math: dict) -> None:
    assert ink_math["money"] == "#F3EBDD"  # Money Rerun: o papel do próprio estilo
    assert ink_math["whiteboard"] == "#F7F5EF"
    assert ink_math["short"] == "#fff"
    # Estilo com tinta escura e fundo escuro: não há papel claro para usar, vira branco.
    assert ink_math["darkOnDark"] == "#FFFFFF"


def test_light_and_unknown_inks_stay(ink_math: dict) -> None:
    assert ink_math["lightInk"] == "#F2F2F2"
    assert ink_math["white"] == "#FFFFFF"
    assert ink_math["yellow"] == "#FFD400"
    # Formato que a conta não lê: fica como o estilo mandou (nada de trocar às cegas).
    assert ink_math["rgb"] == "rgb(30, 27, 24)"
    assert ink_math["named"] == "black"


def test_luminance_is_wcag(ink_math: dict) -> None:
    lum = ink_math["lum"]
    assert lum["black"] == 0 and lum["white"] == pytest.approx(1)
    assert lum["gray"] == pytest.approx(0.2159, abs=1e-3)
    assert lum["money"] < 0.02 and lum["paper"] > ink_math["paperMin"]
    assert lum["bad"] is None


def test_swapped_ink_reads_over_the_darkened_image(ink_math: dict) -> None:
    """Brilho médio do fundo depois do escurecimento do título: a tinta trocada passa de 3:1 (texto grande) em qualquer
    imagem; a antiga ficava perto de 1:1 nas imagens escuras e médias (o Tacoma de 0,26 e o Parlamento de 0,5 do ep. 3),
    e mesmo na clara o pouco contraste dela sumia na sombra escura que o cartão põe em volta da letra."""
    for luma, dim in ink_math["titleDim"].items():
        backdrop = _linear(float(luma) * (1 - dim))
        assert _contrast(ink_math["lum"]["paper"], backdrop) >= 3, luma
        assert _contrast(1.0, backdrop) >= 3, luma
        if float(luma) <= 0.5:
            assert _contrast(ink_math["lum"]["money"], backdrop) < 1.6, luma
    # O limite de tinta escura fica perto do que chega a 3:1 sobre a imagem clara escurecida.
    light = _linear(0.9 * (1 - ink_math["titleDim"]["0.9"]))
    assert _contrast(ink_math["darkMax"], light) == pytest.approx(3, abs=0.2)


def test_sceneview_gives_phrase_cards_the_light_ink_only_over_an_image() -> None:
    src = _read(COMP / "SceneView.tsx")
    assert "const overImage = Boolean(url || clipUrl || bgUrl);" in src
    assert ("overImage && SOLID_WITHOUT_IMAGE.has(kind) ? { ...cards, color: inkOnImage(cards.color, cards.background) }"
            " : cards;") in src
    assert "style={cardStyle}" in src
    # A fonte solta tem chip próprio: continua com as cores do estilo.
    assert "<SourceChip source={source} style={cards}" in src
    # Os cartões de frase são os que ficam sobre o fundo (sem painel): título, tipográfico, citação e contagem.
    assert "const SOLID_WITHOUT_IMAGE = new Set<SceneKind>(['text', 'title', 'quote', 'count']);" in src
    for card in ("TitleCard", "CountCard", "QuoteCard", "KineticText"):
        assert f"export const {card}" in _read(COMP / "TextCards.tsx"), card
