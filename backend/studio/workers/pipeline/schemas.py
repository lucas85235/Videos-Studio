"""Esquemas JSON das tarefas de LLM (compatíveis com saída estruturada estrita).

Regras: todo objeto tem `additionalProperties: false` e todos os campos em `required`;
campos opcionais são anuláveis (`["string", "null"]`).
"""

from __future__ import annotations

from typing import Any

from studio.core.project.document import BEAT_ROLES
from studio.core.styles.schema import (
    AUTO_CAMERA_MOVES,
    GRADE_PRESETS,
    LUT_PRESETS,
    SCENE_KINDS,
    THUMB_TEMPLATES,
    TRANSITIONS,
    TREATMENTS,
)
from studio.core.styles.visual import VISUAL_LANGUAGES
from studio.media.audio import MOODS


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}


S = {"type": "string"}
NS = {"type": ["string", "null"]}
NN = {"type": ["number", "null"]}
NI = {"type": ["integer", "null"]}
NB = {"type": ["boolean", "null"]}
NSA = {"type": ["array", "null"], "items": {"type": "string"}}

SCRIPT_SCHEMA = _obj(
    {
        "title": S,
        "segments": {
            "type": "array",
            "items": _obj(
                {
                    "role": {"type": "string", "enum": ["hook", "body", "chapter", "item", "cta"]},
                    "speaker": S,
                    "chapter": NS,
                    "number": NI,
                    "text": S,
                }
            ),
        },
        "sources": {"type": "array", "items": _obj({"title": S, "url": S, "note": S})},
    }
)

# Ficção (`script.kind: ficcao`): o mesmo roteiro e a voz de cada personagem que fala (um nome de `GEMINI_VOICES`).
FICTION_SCRIPT_SCHEMA = _obj(
    {
        **SCRIPT_SCHEMA["properties"],
        "voices": {"type": "array", "items": _obj({"speaker": S, "voice": S})},
    }
)

# Tipos de cena que o storyboard pode escolher ("count" só no Top 10; "video" e "document" ficam de fora; "chart" e
# "map" só são explicados no pedido quando o estilo é da família de dados e geografia).
STORYBOARD_KINDS = ["image", "stat", "compare", "title", "text", "quote", "count", "chart", "map"]
assert set(STORYBOARD_KINDS) <= set(SCENE_KINDS)
# "pool": item do acervo de material real do projeto (`pool.json`), citado em `pool_id` (ADR 0004).
STORYBOARD_SOURCES = ["new", "reuse", "none", "pool"]

# Campos de edição por cena (ADR 0004 §3.0), achatados e validados no Python. Fazem parte do STORYBOARD_SCHEMA de
# produção: o pedido do storyboard (real primeiro) sempre os explica.
STORYBOARD_EDIT_FIELDS: dict[str, Any] = {
    "pool_id": NS,  # id do item do acervo ("p12") com source "pool"
    "ai_reason": NS,  # por que esta cena é IA (hipótese, futuro, conceito); null fora de "new"
    "role": {"type": "string", "enum": list(BEAT_ROLES)},  # papel da batida na edição
    # até 3 palavras FALADAS na batida (ênfase, texto que pula). Sem maxItems (a saída estrita do CLI não aceita
    # limite de itens): o excesso é cortado em `BeatMark.emphasis`.
    "emphasis": NSA,
    "serious": {"type": "boolean"},  # batida séria: nada cômico
    "gag_payoff": NS,  # meme | freeze | zoom | sfx | text
    "gag_line": NS,  # frase curta do "meme sem meme"
    "gag_at": NS,  # palavra onde a piada cai
}
STORYBOARD_EDIT_DEFAULTS: dict[str, Any] = {"role": "breath", "serious": False}
"""Valores dos campos de edição que o esquema estrito não deixa nulos (para mocks e respostas incompletas)."""


# Storyboard v2: direção de arte do vídeo + uma cena por batida. Os ids de catálogo (linguagem, plano,
# composição, foco, câmera, gradação) vão como string anulável e são validados no Python: enum que aceita
# null pode falhar no --json-schema do Claude.
STORYBOARD_SCHEMA = _obj(
    {
        "direction": _obj(
            {
                "genre": S,
                "approach": {"type": "string", "enum": ["literal", "misto", "alegorico"]},
                "world": S,
                "treatment": S,
                "palette": {"type": "array", "items": S},
                "languages": {"type": "array", "items": S},
                "grade": NS,
                "entities": {"type": "array", "items": _obj({"id": S, "name": S, "look": S, "real": {"type": "boolean"}})},
                "avoid": {"type": "array", "items": S},
                "style_fit": {"type": "string", "enum": ["ok", "fraco", "errado"]},
                "style_note": S,
                "suggested_style": NS,
                "hook": S,
            }
        ),
        "scenes": {
            "type": "array",
            "items": _obj(
                {
                    "key": S,
                    "kind": {"type": "string", "enum": STORYBOARD_KINDS},
                    "source": {"type": "string", "enum": STORYBOARD_SOURCES},
                    "reuse_key": NS,
                    "prompt": NS,
                    "language": NS,
                    "shot": NS,
                    "composition": NS,
                    "focus": NS,
                    "motion": NS,
                    "entities": NSA,
                    "overlay_text": NS,
                    "value": NS,
                    "label": NS,
                    # region: só no map (código ISO ou nome do país/estado), null nos outros.
                    "items": {"type": ["array", "null"], "items": _obj({"label": S, "value": S, "region": NS})},
                    "chart": NS,  # bar | line | pie | donut (só no chart), validado no Python
                    "highlight": NI,
                    "headline": NS,
                    "stamp": NS,
                    # Número da fonte na lista "Fontes do roteiro" do pedido (o app escreve o nome curto dela).
                    "source_ref": NI,
                    # Sugestão de mídia real, em campos achatados (objeto anulável aninhado é arriscado no
                    # --json-schema do Claude): "photo" | "news" | "official" | null, validado no Python.
                    # Reserva desde o ADR 0004: o acervo (`pool_id`) é o caminho do material real.
                    "real_kind": NS,
                    "real_query": NS,  # inglês, 2 a 6 palavras
                    "real_note": NS,  # português: o que mostrar e onde achar
                    "real_source_ref": NI,  # número da fonte com o link da notícia em "Fontes do roteiro"
                    # Vídeo IA (pago): o movimento em inglês nas poucas batidas que ganham com o clipe; null nas outras.
                    "video_motion": NS,
                    **STORYBOARD_EDIT_FIELDS,  # ADR 0004 (achatados, validados no Python)
                }
            ),
        },
    }
)

TRANSLATE_SCHEMA = _obj(
    {
        "title": S,
        "segments": {"type": "array", "items": _obj({"id": S, "text": S})},
        "overlays": {"type": "array", "items": _obj({"id": S, "text": S})},
    }
)

METADATA_SCHEMA = _obj(
    {
        "title": S,
        "description": S,
        "tags": {"type": "array", "items": S},
        "hashtags": {"type": "array", "items": S},
        "thumbnail_text": S,
    }
)

# Pacote (título e thumb antes do roteiro): N pares candidatos. Os ativos (fundo, personagens, pose) só podem citar o
# que está na lista de ativos do pedido; o pós-processamento (`_normalize_candidates`) troca o que não existe.
PACKAGE_CANDIDATE_SCHEMA = _obj(
    {
        "title": S,
        "thumb_text": S,
        "promise": S,
        "concept": S,
        "template": {"type": "string", "enum": list(THUMB_TEMPLATES)},
        "background_hint": NS,
        "characters_hint": {"type": "array", "items": S},
        "presenter_pose": NS,
        "pill": NS,
        "cards": {"type": "array", "items": _obj({"asset": NS, "label": S})},
    }
)
PACKAGE_SCHEMA = _obj({"candidates": {"type": "array", "items": PACKAGE_CANDIDATE_SCHEMA}})

# Dica do avatar do apresentador por cena, em campos achatados (objeto anulável aninhado é arriscado no --json-schema
# do Claude): pose (id/apelido/emoção), palavra-gatilho e modo ("reacao" | "explica"), validados no Python; null nas
# cenas sem reação clara. Ainda não entra no STORYBOARD_SCHEMA: quem liga o avatar no pedido do storyboard (Fase 8)
# soma estes campos às cenas (`{**campos_da_cena, **PRESENTER_HINT_FIELDS}`), para não mudar a saída de quem não usa.
PRESENTER_HINT_FIELDS: dict[str, Any] = {"presenter_pose": NS, "presenter_at": NS, "presenter_mode": NS}

EDIT_OPS = [
    "update_segment_text",
    "add_segment",
    "delete_segment",
    "move_segment",
    "update_scene_prompt",
    "regenerate_scene",
    "set_scene_motion",
    "set_scene_transition",
    "set_scene_kind",
    "set_scene_text",
    "set_scene_look",
    "set_ai_reason",
    "split_scene",
    "merge_scene_with_next",
    "set_style",
    "set_style_id",
    "set_music",
    "set_lock",
    "set_title",
    "set_metadata",
    "set_thumbnail",
]

FLAT_OP_FIELDS: dict[str, Any] = {
    "op": {"type": "string", "enum": EDIT_OPS},
    "reason": S,
    "segment_id": NS,
    "scene_id": NS,
    "after_segment_id": NS,
    "cue_id": NS,
    "start_segment": NS,
    "lang": NS,
    "text": NS,
    "prompt": NS,
    "role": NS,
    "speaker": NS,
    "motion": NS,
    "transition": NS,
    "kind": NS,
    "number": NI,
    "brightness": NN,
    "contrast": NN,
    "saturation": NN,
    "warmth": NN,
    "blur": NN,
    "grade": NS,
    "path": NS,
    "value_json": NS,
    "style_id": NS,
    "mood": NS,
    "volume_db": NN,
    "enabled": NB,
    "ids": NSA,
    "locked": NB,
    "title": NS,
    "description": NS,
    "tags": NSA,
    "hashtags": NSA,
    "regenerate": NB,
}

EDIT_SCHEMA = _obj({"summary": S, "ops": {"type": "array", "items": _obj(FLAT_OP_FIELDS)}})

STYLE_PATCH_SCHEMA = _obj(
    {
        "summary": S,
        "changes": {"type": "array", "items": _obj({"path": S, "value_json": S, "reason": S})},
    }
)

STYLE_FIELDS_HELP = f"""
Campos editáveis do StyleSpec (use caminhos com pontos):
- name, description
- family: still_cinema | motion_graphics | analog | ai_video | illustrated_2d (lousa) | handmade (colagem) | screen_ui
  (interface de tela) (data_geo e three_d ainda não renderizam)
- structure: none | top10 | iceberg | tierlist | quiz | timeline | history_in_n | pov | series | would_you_rather
- format.type: short | long ; format.aspect: "9:16" | "16:9" | "1:1" | "4:5" ; format.resolution: "1080x1920" | "1920x1080"
- format.duration.target_s / min_s / max_s (segundos)
- script.tone (texto), script.structure (lista de etapas), script.cta, script.hook_max_s
- voice.voice (voz do Gemini, ex.: Charon, Algenib, Orus, Puck, Kore), voice.style_prompt, voice.speed (0.5–2), voice.gap_s
- art.bible (tratamento de referência: cor, contraste e textura; sem hora do dia, clima nem luz fixa, que cada
  imagem diz a sua), art.banned (lista), art.photoreal (bool)
- art.languages: linguagens visuais preferidas, a primeira dominante (vazio = livre); ids: {", ".join(VISUAL_LANGUAGES)}
  (photo só com art.photoreal)
- edit.shot_seconds.min / max (duração de cada cena; o storyboard corta a narração por frase nessa faixa)
- edit.new_image_ratio (0.1–1): fração das cenas com imagem nova de IA quando o projeto não tem acervo real (mínimo
  3 por vídeo); o resto reaproveita imagem ou vira cartão. Com acervo, vale o menor entre ela e art.sources.ai_max_share
- edit.camera: pesos por movimento ({", ".join(AUTO_CAMERA_MOVES)}); parallax (2.5D, baixa um modelo de 99 MB) só
  quando o pedido falar nele
- edit.transitions: pesos por transição ({", ".join(TRANSITIONS)})
- edit.treatments: pesos do tratamento das cenas de imagem ({", ".join(TREATMENTS)}); vazio = automático pela família;
  no projeto o mapa é trocado por inteiro (não mescla com o do estilo): {{}} volta ao automático, {{"plain": 1}} tira as
  variações; um peso solto (edit.treatments.collage) parte dos pesos atuais
- edit.transition_seconds, edit.zoom_strength (0–0.6)
- edit.effects: lista de {{type, amount 0–1, preset?}}; tipos: grain, vignette, grade, scanlines, chromatic, vhs, light_leak,
  film_scratches, halftone, duotone, sepia, blur_edges, flicker, dust, lut; presets de grade: {", ".join(GRADE_PRESETS)};
  presets de lut (LUT de cor .cube aplicado nas imagens): {", ".join(LUT_PRESETS)}
- edit.captions.style: karaoke | word | line | none ; edit.captions.font, size (12–240), color, highlight, stroke,
  position: top | center | bottom ; max_words_per_line ; uppercase
- edit.text_cards.font, color, accent, background, animation: fade_up | typewriter | pop | slide | flicker
- edit.progress_bar (bool), edit.progress_color
- audio.music.mood (um destes climas: {", ".join(MOODS)}), audio.music.volume_db (-60–0)
- audio.music.source: procedural | library | none ; audio.sfx.auto (bool) ; audio.loudness_lufs
Fontes disponíveis: Montserrat, Bebas Neue, Cinzel, Special Elite, VT323, Oswald, Anton, Noto Sans, IBM Plex Sans.
"""
