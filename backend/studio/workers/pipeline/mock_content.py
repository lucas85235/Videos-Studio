"""Respostas do LLM offline (sem chave). Servem para testar o pipeline e o agente de edição.

Não substituem um LLM de verdade: os roteiros são genéricos. O agente offline entende instruções
simples em português ("mais escuro", "legenda maior", "outra imagem na cena 3"...).
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


_FILLERS = [
    "Poucos sabem, mas a explicação por trás disso é bem mais interessante do que parece.",
    "Para entender, vale dar um passo atrás e olhar o contexto.",
    "E foi exatamente aí que tudo começou a mudar.",
    "Os números ajudam a ter ideia do tamanho dessa história.",
    "É um detalhe que quase sempre passa despercebido, mas faz toda a diferença.",
    "E o que veio depois surpreendeu até quem acompanhava de perto.",
]


def mock_script(ctx: dict[str, Any]) -> dict[str, Any]:
    topic = ctx.get("topic") or "uma curiosidade do dia a dia"
    structure: list[str] = ctx.get("structure") or ["hook", "contexto", "desenvolvimento", "cta"]
    target_words = int(ctx.get("target_words") or 130)
    cta = ctx.get("cta") or "Siga para mais histórias como esta."
    is_top = ctx.get("structure_kind") == "top10"
    segments: list[dict[str, Any]] = []
    per_section = max(12, target_words // max(1, len(structure)))
    filler_index = 0
    for index, step in enumerate(structure):
        name = _norm(step)
        if index == 0 or name.startswith("hook"):
            text = f"Você já parou para pensar em {topic}? A resposta é mais surpreendente do que parece."
            segments.append({"role": "hook", "speaker": "narrator", "chapter": None, "number": None, "text": text})
            continue
        if name.startswith("cta") or name.startswith("frase_final") or "final" in name and index == len(structure) - 1:
            segments.append({"role": "cta", "speaker": "narrator", "chapter": None, "number": None, "text": cta})
            continue
        number = None
        role = "body"
        chapter = None
        match = re.search(r"(\d+)", name)
        if is_top and name.startswith("item") and match:
            number = int(match.group(1))
            role = "item"
            lead = f"Número {number}. "
        elif name.startswith("capitulo"):
            role = "chapter"
            chapter = f"Capítulo {match.group(1) if match else index}"
            lead = f"{chapter}. "
        else:
            lead = ""
        sentences = [lead + f"Sobre {topic}, existe um detalhe que muda tudo."]
        words = len(sentences[0].split())
        while True:
            sentence = _FILLERS[filler_index % len(_FILLERS)]
            if words + len(sentence.split()) > per_section * 1.1 and len(sentences) > 1:
                break
            filler_index += 1
            sentences.append(sentence)
            words += len(sentence.split())
            if words >= per_section:
                break
        segments.append({"role": role, "speaker": "narrator", "chapter": chapter, "number": number, "text": " ".join(sentences)})
    return {"title": f"O que pouca gente sabe: {topic}", "segments": segments, "sources": []}


_MOCK_SHOTS = ["wide", "close", "low_angle", "medium", "detail", "aerial"]


def _mock_scene(key: str, kind: str = "image", source: str = "new", **fields: Any) -> dict[str, Any]:
    from studio.workers.pipeline.schemas import STORYBOARD_EDIT_DEFAULTS, STORYBOARD_SCHEMA

    props = STORYBOARD_SCHEMA["properties"]["scenes"]["items"]["properties"]
    base: dict[str, Any] = {k: None for k in props}
    base.update(STORYBOARD_EDIT_DEFAULTS)  # campos que o esquema estrito não deixa nulos (marcas do ADR 0004)
    base.update({"key": key, "kind": kind, "source": source})
    base.update(fields)
    return base


def mock_storyboard(ctx: dict[str, Any]) -> dict[str, Any]:
    """Storyboard v2 por regras: gancho com imagem nova e headline, número vira `stat` (dois ou mais, `compare`)
    sobre imagem reaproveitada, o resto alterna imagem nova e reaproveitada e a chamada final reaproveita o gancho.
    Estilo de dados e geografia: 3 ou mais números viram gráfico (linha quando são anos) e país ou estado citado vira
    mapa.
    Vídeo IA: o gancho sugere um movimento.
    Mídia real: a primeira imagem nova depois do gancho sugere uma foto do tema e, com fonte de link no roteiro, a
    seguinte sugere o cartão de notícia dessa fonte.
    Com acervo (`ctx["pool"]`, ADR 0004): o gancho é o item do nível do gancho que mais fala da batida, as imagens citam
    o `pool_id` do item do assunto (ou o menos usado), uma imagem fica `new` com `ai_reason` e os cartões usam de fundo
    o item real anterior. Marcas: papel da batida e ênfase no número ou na palavra mais longa."""
    if ctx.get("pool"):
        return _mock_pool_storyboard(ctx)
    beats: list[dict[str, Any]] = ctx.get("scenes", [])
    topic = ctx.get("topic") or "o tema"
    data_geo = bool(ctx.get("data_geo"))
    news_ref = next((s.get("n") for s in ctx.get("sources") or [] if str(s.get("url") or "").startswith("http")), None)
    hints: list[dict[str, Any]] = [{"real_kind": "photo", "real_query": topic,
                                    "real_note": f"Foto real de {topic} (Wikimedia Commons)"}]
    if news_ref is not None:
        hints.append({"real_kind": "news", "real_source_ref": news_ref,
                      "real_note": "Cartão de notícia com a fonte do roteiro"})
    direction = {
        "genre": "curiosidades", "approach": "literal", "world": f"everyday places and objects related to {topic}",
        "treatment": "clean contrast, soft texture", "palette": ["teal", "warm orange", "off white"],
        "languages": ["editorial"], "grade": None, "entities": [], "avoid": [], "style_fit": "ok", "style_note": "",
        "suggested_style": None, "hook": " ".join((beats[0].get("text", "") if beats else topic).split()[:12]),
    }  # fmt: skip
    scenes: list[dict[str, Any]] = []
    hook_key: str | None = None
    last_new: str | None = None
    alternate = False
    shots = 0
    for index, item in enumerate(beats):
        key = item["key"]
        text = item.get("text", "")
        focus = " ".join(text.split()[:12])
        hint = item.get("kind_hint") or "image"
        image = {"prompt": f"Cena: {focus}", "language": "editorial", "shot": _MOCK_SHOTS[shots % len(_MOCK_SHOTS)]}
        if index == 0:
            headline = item.get("value") if item.get("has_number") else " ".join(text.split()[:3]).upper()
            scenes.append(_mock_scene(key, headline=headline.strip(" ?!.,") or None, motion="punch_zoom",
                                      video_motion="slow push-in, subtle natural movement", **image))
            hook_key = last_new = key
            shots += 1
        elif hint in ("title", "count"):
            overlay = item.get("overlay_hint") or focus
            scenes.append(_mock_scene(key, hint, "reuse" if last_new else "none", reuse_key=last_new, overlay_text=overlay))
        elif data_geo and len(values := item.get("values") or []) >= 3:
            years = all(v.isdigit() and 1800 <= int(v) <= 2100 for v in values)
            items = [{"label": v if years else f"Item {i + 1}", "value": v, "region": None}
                     for i, v in enumerate(values[:8])]
            scenes.append(_mock_scene(key, "chart", "reuse" if last_new else "none", reuse_key=last_new, items=items,
                                      chart="line" if years else "bar", highlight=len(items) - 1,
                                      label=" ".join(text.split()[:4])))
        elif data_geo and item.get("regions"):
            regions = item["regions"][:6]
            value = item.get("value") if len(regions) == 1 else None
            items = [{"label": "", "value": value or "", "region": code} for code in regions]
            scenes.append(_mock_scene(key, "map", "none", items=items, highlight=0,
                                      label=" ".join(text.split()[:4])))
        elif len(values := item.get("values") or []) >= 2:
            items = [{"label": f"Número {i + 1}", "value": v, "region": None} for i, v in enumerate(values[:3])]
            scenes.append(_mock_scene(key, "compare", "reuse" if last_new else "none", reuse_key=last_new,
                                      items=items, highlight=len(items) - 1, label=" ".join(text.split()[:4])))
        elif item.get("has_number") and item.get("value"):
            scenes.append(_mock_scene(key, "stat", "reuse" if last_new else "none", reuse_key=last_new,
                                      value=item["value"], label=" ".join(text.split()[:4])))
        elif item.get("role") == "cta" and hook_key:
            scenes.append(_mock_scene(key, "image", "reuse", reuse_key=hook_key, focus="center"))
        elif alternate and last_new:
            scenes.append(_mock_scene(key, "image", "reuse", reuse_key=last_new, motion="zoom_to"))
            alternate = False
        else:
            scenes.append(_mock_scene(key, **image, **(hints.pop(0) if hints else {})))
            last_new = key
            alternate = True
            shots += 1
    return {"direction": direction, "scenes": scenes}


def _mock_words(text: str) -> list[str]:
    return [w.strip(".,;:!?…\"'()") for w in text.split() if w.strip(".,;:!?…\"'()")]


def _mock_overlap(text: str, item: dict[str, Any]) -> int:
    def toks(value: str) -> set[str]:
        clean = (_norm(w).strip(".,;:!?…\"'()") for w in value.replace("_", " ").replace("-", " ").split())
        return {w for w in clean if len(w) >= 4}

    words = toks(text)
    return len(words & toks(" ".join([item.get("desc") or "", *(item.get("tags") or []), *(item.get("entities") or [])])))


def _mock_marks(index: int, item: dict[str, Any], kind: str) -> dict[str, Any]:
    """Papel e ênfase da batida: o número falado (quando há) ou a palavra mais longa."""
    words = _mock_words(item.get("text", ""))
    numbers = [w for w in words if any(ch.isdigit() for ch in w)]
    emphasis = numbers[:1] or sorted(words, key=lambda w: (-len(w), words.index(w)))[:1]
    role = "hook" if index == 0 else "cta" if item.get("role") == "cta" else (
        "number" if kind in ("stat", "compare", "chart") else "breath")
    return {"role": role, "emphasis": emphasis, "serious": False}


def _mock_pool_storyboard(ctx: dict[str, Any]) -> dict[str, Any]:
    beats: list[dict[str, Any]] = ctx.get("scenes", [])
    topic = ctx.get("topic") or "o tema"
    pool = [i for i in ctx.get("pool") or [] if i.get("tier") not in ("ai", "graphic", "meme")]
    hook_tiers = ctx.get("hook_tiers") or ["own", "official", "capture", "free"]
    direction = {
        "genre": "curiosidades", "approach": "literal", "world": f"everyday places and objects related to {topic}",
        "treatment": "clean contrast, soft texture", "palette": ["teal", "warm orange", "off white"],
        "languages": ["collage_cutout", "ink_sketch"], "grade": None, "entities": [], "avoid": [], "style_fit": "ok",
        "style_note": "", "suggested_style": None,
        "hook": " ".join((beats[0].get("text", "") if beats else topic).split()[:12]),
    }  # fmt: skip
    used: dict[str, int] = {}

    def best_item(text: str, tiers: list[str] | None = None) -> dict[str, Any] | None:
        candidates = [i for i in pool if tiers is None or i.get("tier") in tiers] or pool
        if not candidates:
            return None
        return min(enumerate(candidates), key=lambda c: (-_mock_overlap(text, c[1]), used.get(c[1]["id"], 0),
                                                         c[0]))[1]

    scenes: list[dict[str, Any]] = []
    last_real: str | None = None
    ai_done = False
    images = 0
    for index, item in enumerate(beats):
        key, text = item["key"], item.get("text", "")
        hint = item.get("kind_hint") or "image"
        if index == 0 or hint not in ("title", "count") and not item.get("has_number") and item.get("role") != "cta":
            images += index > 0
            if index > 0 and images == 2 and not ai_done:
                # Uma batida de conceito fica com a IA declarada (o motivo vai junto).
                scenes.append(_mock_scene(key, prompt=f"Concept of {topic}: {' '.join(text.split()[:10])}",
                                          language="collage_cutout", shot=_MOCK_SHOTS[images % len(_MOCK_SHOTS)],
                                          ai_reason="conceito abstrato, sem material real do assunto",
                                          **_mock_marks(index, item, "image")))
                ai_done = True
                continue
            chosen = best_item(text, hook_tiers if index == 0 else None)
            if chosen is None:
                scenes.append(_mock_scene(key, prompt=f"Cena: {' '.join(text.split()[:12])}", language="ink_sketch",
                                          **_mock_marks(index, item, "image")))
                continue
            used[chosen["id"]] = used.get(chosen["id"], 0) + 1
            extra: dict[str, Any] = {"motion": "punch_zoom"} if index == 0 else {}
            if index == 0:
                headline = item.get("value") if item.get("has_number") else " ".join(text.split()[:3]).upper()
                extra["headline"] = headline.strip(" ?!.,") or None
            scenes.append(_mock_scene(key, "image", "pool", pool_id=chosen["id"], **extra,
                                      **_mock_marks(index, item, "image")))
            last_real = key
        elif hint in ("title", "count"):
            overlay = item.get("overlay_hint") or " ".join(text.split()[:12])
            scenes.append(_mock_scene(key, hint, "reuse" if last_real else "none", reuse_key=last_real,
                                      overlay_text=overlay, **_mock_marks(index, item, hint)))
        elif item.get("has_number") and item.get("value"):
            scenes.append(_mock_scene(key, "stat", "reuse" if last_real else "none", reuse_key=last_real,
                                      value=item["value"], label=" ".join(text.split()[:4]),
                                      **_mock_marks(index, item, "stat")))
        else:  # chamada final: volta ao gancho
            scenes.append(_mock_scene(key, "image", "reuse", reuse_key=beats[0]["key"], focus="center",
                                      **_mock_marks(index, item, "image")))
    return {"direction": direction, "scenes": scenes}


def mock_translate(ctx: dict[str, Any]) -> dict[str, Any]:
    lang = ctx.get("target_lang", "en-US")
    return {
        "title": f"[{lang}] {ctx.get('title', '')}",
        "segments": [{"id": s["id"], "text": f"[{lang}] {s['text']}"} for s in ctx.get("segments", [])],
        "overlays": [{"id": o["id"], "text": f"[{lang}] {o['text']}"} for o in ctx.get("overlays", [])],
    }


def mock_metadata(ctx: dict[str, Any]) -> dict[str, Any]:
    title = ctx.get("title") or "Vídeo"
    topic = ctx.get("topic") or title
    words = [w.strip(".,!?").lower() for w in topic.split() if len(w) > 3][:6]
    chapters = ctx.get("chapters") or []
    description = f"{title}.\n\n" + ctx.get("summary", "")
    if chapters:
        description += "\n\nCapítulos:\n" + "\n".join(chapters)
    return {
        "title": title[:95],
        "description": description.strip(),
        "tags": words or ["curiosidades"],
        "hashtags": ["#" + w.replace(" ", "") for w in (words[:3] or ["curiosidades"])],
        "thumbnail_text": " ".join(title.split()[:4]).upper(),
    }


# --------------------------------------------------------------------------------------------
# Agente de edição offline
# --------------------------------------------------------------------------------------------

_SCENE_REF = re.compile(r"cena\s*(\d+)")
_SEG_REF = re.compile(r"(?:segmento|paragrafo|parágrafo|trecho)\s*(\d+)")


def _op(op: str, **fields: Any) -> dict[str, Any]:
    from studio.workers.pipeline.schemas import FLAT_OP_FIELDS

    base = {k: None for k in FLAT_OP_FIELDS}
    base.update({"op": op, "reason": fields.pop("reason", "")})
    base.update(fields)
    return base


def mock_scene_ai(ctx: dict[str, Any]) -> dict[str, Any]:
    """Pedido à IA nas cenas (offline): preencher material quando o pedido fala em imagem, vídeo ou gameplay (ou no
    "Ajustar tudo"); o resto vira as operações do `mock_edit`."""
    instruction = _norm(ctx.get("instruction", ""))
    scope = set(ctx.get("scope") or [])
    scenes = [s for s in ctx.get("scenes") or [] if not s.get("locked") and (not scope or s["id"] in scope)]
    out: dict[str, Any] = {"summary": "", "answer": None, "subjects": [], "fills": [], "texts": [], "remove_fx": [], "ops": []}
    if ctx.get("fix") or any(k in instruction for k in ("imagens", "gameplay", "video", "preench")):
        targets = [s for s in scenes if s.get("gap")] or (scenes if scope else [])
        out["subjects"] = [{"id": "s1", "name": ctx.get("topic") or ctx.get("title") or "assunto", "kind": "game",
                            "year": None, "search": ctx.get("title") or "assunto"}]
        out["fills"] = [{"scene": s["n"], "subject": "s1", "prefer": "any", "look_for": "",
                         "keep_card": s["kind"] in ("stat", "compare", "chart", "map", "quote")} for s in targets]
        out["summary"] = f"Coloquei imagens do assunto em {len(targets)} cenas."
        return out
    if "meme" in instruction:
        out["remove_fx"] = [{"scene": None, "type": "meme"}]
        out["summary"] = "Tirei os memes."
        return out
    if "texto" in instruction:
        out["texts"] = [{"scene": s["n"], "field": "headline", "text": ""} for s in scenes]
        out["summary"] = "Tirei os textos da faixa."
        return out
    edit = mock_edit({"instruction": ctx.get("instruction", ""), "scene_ids": [s["id"] for s in ctx.get("scenes") or []],
                      "segment_ids": [], "scope_scene_ids": list(scope)})
    return {**out, "summary": edit.get("summary", ""), "ops": edit.get("ops", []),
            "answer": None if edit.get("ops") else "Não entendi o pedido."}


def mock_edit(ctx: dict[str, Any]) -> dict[str, Any]:
    instruction = _norm(ctx.get("instruction", ""))
    scenes: list[str] = ctx.get("scene_ids", [])
    segments: list[str] = ctx.get("segment_ids", [])
    scoped: list[str] = ctx.get("scope_scene_ids") or []
    captions_size = int(ctx.get("captions_size") or 72)
    match = _SCENE_REF.search(instruction)
    if match and scenes:
        idx = int(match.group(1)) - 1
        if 0 <= idx < len(scenes):
            scoped = [scenes[idx]]
    targets = scoped or scenes
    ops: list[dict[str, Any]] = []
    notes: list[str] = []

    if "legenda" in instruction and ("maior" in instruction or "aument" in instruction):
        ops.append(_op("set_style", path="edit.captions.size", value_json=json.dumps(min(240, round(captions_size * 1.25))), reason="legendas maiores"))
        notes.append("aumentar as legendas")
    if "legenda" in instruction and ("menor" in instruction or "diminu" in instruction):
        ops.append(_op("set_style", path="edit.captions.size", value_json=json.dumps(max(12, round(captions_size * 0.8))), reason="legendas menores"))
        notes.append("diminuir as legendas")
    if "escur" in instruction or "sombri" in instruction:
        for sid in targets:
            ops.append(_op("set_scene_look", scene_id=sid, brightness=-0.25, contrast=0.15, reason="mais escuro"))
        notes.append(f"escurecer {len(targets)} cena(s)")
    if "clar" in instruction and "escur" not in instruction:
        for sid in targets:
            ops.append(_op("set_scene_look", scene_id=sid, brightness=0.2, reason="mais claro"))
        notes.append(f"clarear {len(targets)} cena(s)")
    if "quente" in instruction:
        for sid in targets:
            ops.append(_op("set_scene_look", scene_id=sid, warmth=0.35, reason="tons mais quentes"))
        notes.append("esquentar as cores")
    if "frio" in instruction or "fria" in instruction:
        for sid in targets:
            ops.append(_op("set_scene_look", scene_id=sid, warmth=-0.35, reason="tons mais frios"))
        notes.append("esfriar as cores")
    if any(k in instruction for k in ("outra imagem", "regener", "refaz a imagem", "troca a imagem", "nova imagem")):
        for sid in (scoped or targets[:1]):
            ops.append(_op("regenerate_scene", scene_id=sid, reason="nova variação de imagem"))
        notes.append("gerar outra imagem")
    if "zoom" in instruction:
        for sid in (scoped or targets[:1]):
            ops.append(_op("set_scene_motion", scene_id=sid, motion="punch_zoom", reason="zoom de impacto"))
        notes.append("zoom de impacto")
    if "glitch" in instruction:
        for sid in (scoped or targets[:1]):
            ops.append(_op("set_scene_transition", scene_id=sid, transition="glitch", reason="transição glitch"))
        notes.append("transição glitch")
    if "musica" in instruction:
        from studio.media.audio import mood_key

        mood = "tension" if "tens" in instruction else mood_key(instruction)
        if "sem musica" in instruction or "tira a musica" in instruction:
            ops.append(_op("set_music", enabled=False, reason="sem música"))
            notes.append("remover a música")
        elif "baix" in instruction:
            ops.append(_op("set_music", volume_db=-30.0, reason="música mais baixa"))
            notes.append("baixar a música")
        else:
            ops.append(_op("set_music", mood=mood, enabled=True, reason=f"trilha {mood}"))
            notes.append(f"trocar a trilha para '{mood}'")
    seg_match = _SEG_REF.search(instruction)
    if seg_match and "texto:" in ctx.get("instruction", "").lower() and segments:
        idx = int(seg_match.group(1)) - 1
        new_text = ctx["instruction"].split("texto:", 1)[1].strip()
        if 0 <= idx < len(segments) and new_text:
            ops.append(_op("update_segment_text", segment_id=segments[idx], lang=ctx.get("lang", "pt-BR"), text=new_text, reason="novo texto"))
            notes.append(f"reescrever o segmento {idx + 1}")
    if not ops:
        return {
            "summary": "O agente offline não entendeu a instrução. Configure o Gemini ou o Claude para instruções livres; "
            "offline eu entendo: mais escuro/claro, mais quente/frio, legenda maior/menor, outra imagem na cena N, zoom, glitch, música.",
            "ops": [],
        }
    return {"summary": "Vou " + ", ".join(notes) + ".", "ops": ops}


def mock_style(ctx: dict[str, Any]) -> dict[str, Any]:
    text = _norm(ctx.get("description", ""))
    changes: list[dict[str, str]] = []

    def change(path: str, value: Any, reason: str) -> None:
        changes.append({"path": path, "value_json": json.dumps(value, ensure_ascii=False), "reason": reason})

    effects = list(ctx.get("effects") or [])
    if "sepia" in text or "antig" in text or "jornal" in text:
        effects = [e for e in effects if e.get("type") != "grade"] + [{"type": "grade", "preset": "warm-sepia", "amount": 0.7}]
        change("art.bible", "fotografia e gravura antigas, papel envelhecido, tons sépia", "visual de arquivo antigo")
    if "noir" in text or "preto e branco" in text:
        effects = [e for e in effects if e.get("type") != "grade"] + [{"type": "grade", "preset": "noir", "amount": 0.8}]
    if "vhs" in text or "analog" in text:
        effects += [{"type": "vhs", "amount": 0.6}, {"type": "scanlines", "amount": 0.4}]
    if effects != list(ctx.get("effects") or []):
        change("edit.effects", effects, "efeitos de cor e textura")
    if "lento" in text or "calmo" in text:
        change("edit.shot_seconds", {"min": 4.0, "max": 7.0}, "cortes lentos")
        change("edit.transitions", {"cut": 4, "fade_black": 2}, "transições suaves")
    if "rapido" in text or "dinamico" in text:
        change("edit.shot_seconds", {"min": 1.5, "max": 2.5}, "cortes rápidos")
    if "maquina de escrever" in text or "typewriter" in text:
        change("edit.text_cards.animation", "typewriter", "texto de máquina de escrever")
        change("edit.text_cards.font", "Special Elite", "fonte de máquina de escrever")
    if "grande" in text and "legenda" in text:
        change("edit.captions.size", 96, "legendas grandes")
    return {"summary": f"{len(changes)} ajuste(s) a partir da descrição." if changes else "Nada reconhecido na descrição (offline).", "changes": changes}


def mock_factcheck(ctx: dict[str, Any]) -> dict[str, Any]:
    """Checagem offline: cada segmento com algarismo vira um item `ok` com a 1ª fonte do contexto e as 6 primeiras
    palavras do segmento como citação. Sem algarismo, nada."""
    sources = ctx.get("sources") or []
    first = sources[0] if sources else {}
    items: list[dict[str, Any]] = []
    for seg in ctx.get("segments") or []:
        text = str(seg.get("text") or "")
        if not re.search(r"\d", text):
            continue
        sentence = re.split(r"(?<=[.!?])\s+", text.strip())[0]
        items.append({
            "segment_id": seg.get("id", ""),
            "excerpt": sentence,
            "claim": sentence,
            "verdict": "ok",
            "source_title": first.get("title", ""),
            "url": first.get("url", ""),
            "quote": " ".join(text.split()[:6]),
            "correction": "",
            "note": "checagem offline (regras)",
        })
    return {"items": items}


def mock_comment_reply(ctx: dict[str, Any]) -> dict[str, Any]:
    """Resposta offline a um comentário: agradece e, se for pergunta, diz que vai conferir."""
    author = str(ctx.get("author") or "").strip().lstrip("@")
    hello = f"Valeu, {author}!" if author else "Valeu pelo comentário!"
    if ctx.get("question"):
        return {"reply": f"{hello} Boa pergunta: vou conferir direitinho e trago a resposta num próximo vídeo."}
    return {"reply": f"{hello} Que bom que curtiu o vídeo."}


def mock_video_ideas(ctx: dict[str, Any]) -> dict[str, Any]:
    """Síntese offline da pesquisa de vídeos: uma ideia por sinal (concorrentes, buscas e comentários, nessa ordem),
    no formato do sinal quando o canal faz esse formato, citando o `ref` dele; completa até 10 com ideias sem prova.
    Datas: hoje + 7, + 10, + 13... Sem web, não traz notícia nem fonte."""
    from datetime import date, timedelta

    formats = list(ctx.get("formats") or ["long"])
    today = date.fromisoformat(str(ctx.get("today") or date.today().isoformat()))
    picks: list[tuple[str, str, str]] = []  # (ref, título, formato)
    for group in ("competitors", "keywords"):
        for fmt in formats:
            for item in (ctx.get(group) or {}).get(fmt) or []:
                picks.append((item["ref"], f"{item['title']}: o que ninguém contou", fmt))
    for item in ctx.get("comments") or []:
        picks.append((item["ref"], f"Respondendo ao público: {str(item.get('texto') or '')[:60]}", formats[0]))
    niche = (ctx.get("channel") or {}).get("niche") or "o nicho do canal"
    fillers = iter(("os bastidores", "a linha do tempo", "os erros que ninguém viu", "os números",
                    "os personagens esquecidos", "o que mudou", "as perguntas sem resposta", "o mapa", "a origem",
                    "o depois"))
    while len(picks) < 10:  # títulos distintos: a checagem tira do banco os quase iguais
        picks.append(("", f"Ideia {len(picks) + 1}: {next(fillers)} de {niche}", formats[len(picks) % len(formats)]))
    ideas = []
    for n, (ref, title, fmt) in enumerate(picks[:25], start=1):
        ideas.append({
            "rank": n,
            "title": title[:100],
            "format": fmt,
            "angle": "ângulo offline (regras)",
            "why": "sinal coletado na rodada" if ref else "sem sinal: ideia de preenchimento",
            "evidence": [{"kind": "busca", "ref": ref, "url": "", "note": "sinal da rodada"}] if ref else [],
            "when": {"type": "evergreen", "date": (today + timedelta(days=7 + 3 * (n - 1))).isoformat(), "until": "",
                     "note": "data espalhada no calendário (offline)"},
            "needs": ["roteiro"],
            "score": round(max(0.0, 8.0 - 0.2 * n), 1),
            "risk": {"level": "baixo", "note": ""},
        })
    return {"resumo": f"Síntese offline com {len(ideas)} ideias a partir dos sinais coletados.",
            "temas": [niche], "ideas": ideas, "web_sources": [],
            "lacunas": ["síntese offline: sem notícias, datas nem tendências da web"]}


def mock_idea_dupes(ctx: dict[str, Any]) -> dict[str, Any]:
    """Juízo de tema offline: sem modelo não dá para julgar tema; fica só a semelhança de títulos da checagem."""
    return {"matches": []}


def mock_reference_humor(ctx: dict[str, Any]) -> dict[str, Any]:
    """Estrutura, tom e humor da referência offline (ADR 0004 §3.2): blocos proporcionais à duração e padrões
    abstratos fixos. Nunca repete frase da transcrição (a regra da tarefa real)."""
    dur = max(1.0, float(ctx.get("duration_s") or 60.0))
    text = str(ctx.get("transcript") or "")
    roles = [("gancho", 0.0, 0.08), ("contexto", 0.08, 0.3), ("desenvolvimento", 0.3, 0.75),
             ("revelação", 0.75, 0.9), ("conclusão", 0.9, 1.0)]
    fast = len(text.split()) / dur > 2.5
    tags = ["conversado", "irônico" if "?" in text else "didático", "rápido" if fast else "calmo"]
    return {
        "structure": [{"role": r, "start_s": round(a * dur, 1), "end_s": round(b * dur, 1)} for r, a, b in roles],
        "tone_tags": tags,
        "patterns": ["exagero logo depois de um dado sério", "pergunta retórica respondida com reação"],
        "gag_count": max(1, int(dur // 40)),
    }


_MOCK_SCENARIOS = (
    "A person sits at a kitchen table late at night, studying a phone under a single warm lamp.",
    "A quiet home office at dawn, a closed laptop on the desk and cold blue light through the blinds.",
    "Two friends talk on a couch in a small living room in the afternoon, soft daylight from the window.",
    "A padlock rests on a wooden desk beside a coffee mug, lit by the low orange sun of early evening.",
)


def mock_scene_prompts(ctx: dict[str, Any]) -> dict[str, Any]:
    """Cenário de IA offline das cenas sem material (`typographic.write_prompts`): frases fixas em inglês, uma por cena
    e em rodízio (nunca a fala da cena)."""
    scenes = ctx.get("scenes", []) or []
    return {"prompts": [{"id": s["id"], "prompt": _MOCK_SCENARIOS[i % len(_MOCK_SCENARIOS)]}
                        for i, s in enumerate(scenes)]}


def mock_pool_curation(ctx: dict[str, Any]) -> dict[str, Any]:
    """Curadoria do acervo offline (`pool_curation.curate`): não recusa nada (a conferência por palavras segue igual)."""
    return {"reject": []}


def mock_search_queries(ctx: dict[str, Any]) -> dict[str, Any]:
    """Buscas do acervo offline (`pool_curation.english_topics`): o nome como está."""
    return {"queries": [{"label": label, "query": label} for label in ctx.get("labels", []) or []]}


def _mock_plano_3d(palavra: int, tipo: str, foco: list[str], rostos: list[dict[str, Any]]) -> dict[str, Any]:
    return {"palavra": palavra, "cena": "rua", "tipo": tipo, "foco": foco, "de": "", "lado": "frente",
            "movimento": "aproxima", "rostos": rostos, "acoes": [], "poses": []}


def mock_encenacao3d(ctx: dict[str, Any]) -> dict[str, Any]:
    """Decupagem do vídeo 3D offline (`engine3d.diretor`): quem fala (até dois) numa calçada, um plano aberto e um
    close a cada troca de quem fala ou a cada 3 s."""
    palavras = ctx.get("palavras", []) or []
    quem: list[str] = []
    for w in palavras:
        who = w.get("who") or "narrador"
        if who != "narrador" and who not in quem:
            quem.append(who)
    quem = quem[:2] or ["narrador"]
    elenco = [{"nome": n, "pele": "#E9A774", "cabelo": "curto", "cor_cabelo": "#3A2412",
               "tronco": ("#D94F6B", "#3A5DB5")[i % 2], "calca": "#2F3E66", "sapato": "#F2F2F2", "manga": "curta",
               "extras": [], "porte": "adulto"} for i, n in enumerate(quem)]
    marcas = ["calcada_esq", "calcada_dir"] if len(quem) > 1 else ["calcada"]
    lugares = [{"quem": n, "marca": m, "olha": "", "objeto": ""} for n, m in zip(quem, marcas, strict=False)]
    planos = [_mock_plano_3d(0, "aberto", [], [{"quem": n, "expressao": "sorriso", "palavra": -1} for n in quem])]
    ultimo = palavras[0]["start"] if palavras else 0.0
    anterior = palavras[0].get("who") if palavras else None
    fim = palavras[-1]["end"] if palavras else 0.0
    for i, w in enumerate(palavras[1:], 1):
        who = w.get("who") or "narrador"
        troca = who != anterior and w["start"] - ultimo >= 1.5
        if (troca or w["start"] - ultimo >= 3.0) and fim - w["start"] >= 1.2:
            alvo = who if who in quem else quem[len(planos) % len(quem)]
            planos.append(_mock_plano_3d(i, "close" if len(planos) % 2 else "medio", [alvo],
                                         [{"quem": alvo, "expressao": "sorrisao", "palavra": -1}]))
            ultimo = w["start"]
        anterior = who
    return {"titulo": "Vídeo 3D (offline)", "elenco": elenco,
            "cenas": [{"id": "rua", "cenario": "rua", "clima": "", "lugares": lugares, "nuvens": []}],
            "planos": planos}


def _agent_item(tipo: str, motivo: str, **args: Any) -> dict[str, Any]:
    return {"tipo": tipo, "motivo": motivo, **args}


def mock_agent_cycle(ctx: dict[str, Any]) -> dict[str, Any]:
    """Ciclo do agente offline (ADR 0006): o mesmo roteiro de prioridades do pedido, por regras, sobre o contexto.

    - mensagem com "métrica" ou "views": lê as métricas na 1ª volta e responde com o que leu na 2ª;
    - mensagem com "lembre" ou "nunca": anota a preferência;
    - canal abaixo do estoque mínimo: roda a série (ou transforma a melhor ideia aprovada em projeto);
    - longo pronto sem sugestão de Shorts: sugere; com sugestões ainda não cortadas: corta a primeira;
    - vídeo final pronto: pede para agendar (no canal com a publicação automática ligada, sem a conferência do vídeo
      final ainda, pede a conferência antes);
    - ideia nova sem nota: dá nota 6;
    - retro (semana ou mês): mantém as lições com a revisão vencida e guarda a estratégia de cada canal;
    - cada ação cita as memórias ativas do contexto (o "Por quê?" do diário).
    """
    message = str(ctx.get("mensagem_sua") or "")
    low = message.lower()
    volta = int(ctx.get("volta") or 1)
    reads = ctx.get("leituras") or []
    done = {(a.get("tipo"), json.dumps(a.get("args") or {}, sort_keys=True)) for a in ctx.get("acoes_deste_ciclo") or []}
    waiting = {(a.get("tipo"), json.dumps(a.get("args") or {}, sort_keys=True))
               for a in ctx.get("esperando_sua_aprovacao") or []}
    acoes: list[dict[str, Any]] = []

    memorias = [str(m["id"]) for m in ctx.get("memoria") or [] if m.get("id")][:2]

    def add(item: dict[str, Any]) -> None:
        args = {k: v for k, v in item.items() if k not in ("tipo", "motivo")}
        key = (item["tipo"], json.dumps(args, sort_keys=True))
        if key not in done and key not in waiting and len(acoes) < 8:
            acoes.append({**item, "memorias": memorias or None})

    if ("métrica" in low or "metrica" in low or "views" in low) and volta == 1 and not ctx.get("ultima_volta"):
        return {"resumo": "Vou ler as métricas antes de responder.", "resposta": "", "perguntas": [],
                "acoes": [_agent_item("ler_metricas", "você perguntou dos números", limite=5)],
                "proxima_revisao": ""}
    resposta = ""
    if message:
        resposta = f"Recebi: {message[:200]}"
        if reads:
            resposta += f". Li {len(reads)} conjunto(s) de dados."
    if "lembre" in low or "nunca" in low:
        add(_agent_item("anotar_preferencia", "você ensinou na conversa", texto=message[:300]))
    if "canal" in low and "produto" not in low and any(w in low for w in ("novo", "crie", "criar", "monte", "montar")):
        nicho = message.split(":", 1)[1].strip() if ":" in message else message
        add(_agent_item("propor_canal", "você pediu um canal novo", nicho=nicho[:120]))
    canais = ctx.get("canais") or []
    if "produto" in low and canais:
        tema = message.split(":", 1)[1].strip() if ":" in message else ""
        add(_agent_item("propor_produto", "você pediu um info produto", channel_id=canais[0]["id"], tema=tema[:200]))
    for canal in canais:
        estoque = canal.get("estoque") or {}
        if estoque.get("below"):
            serie = next((s for s in canal.get("series") or [] if s.get("ativa")), None)
            ideia = next(iter(canal.get("ideias_aprovadas_sem_projeto") or []), None)
            if serie:
                add(_agent_item("rodar_serie", f"{canal['nome']} está abaixo do estoque mínimo", series_id=serie["id"],
                                quantidade=1))
            elif ideia:
                add(_agent_item("ideia_para_projeto", f"{canal['nome']} está abaixo do estoque mínimo",
                                idea_id=ideia["id"]))
        shorts = canal.get("shorts") or {}
        for item in (shorts.get("sem_sugestao") or [])[:1]:
            add(_agent_item("sugerir_shorts", "longo pronto sem Shorts sugeridos", project_id=item["project_id"]))
        for item in (shorts.get("para_cortar") or [])[:1]:
            add(_agent_item("cortar_short", "Short sugerido ainda não cortado", project_id=item["project_id"],
                            indice=int(item.get("cortados") or 0)))
        for item in (canal.get("prontos_para_agendar") or [])[:2]:
            if item.get("conferido") is False:  # publicação automática ligada: a conferência vem antes
                add(_agent_item("conferir_video", "vídeo final pronto, ainda sem conferência",
                                project_id=item["project_id"]))
            else:
                add(_agent_item("agendar_publicacao", "vídeo final pronto", project_id=item["project_id"]))
        for ideia in (canal.get("ideias_novas") or [])[:2]:
            if ideia.get("nota") is None:
                add(_agent_item("dar_nota", "ideia nova sem nota", idea_id=ideia["id"], nota=6))
    retro = ctx.get("retro") or {}
    if ctx.get("ciclo") in ("semana", "mes"):
        for licao in (retro.get("licoes_para_revisar") or [])[:3]:
            add(_agent_item("revisar_licao", "os vídeos do período não contrariam a lição", lesson_id=licao["id"],
                            manter=True))
        for canal in canais[:3]:
            add(_agent_item("guardar_memoria", "plano da próxima semana", tipo_memoria="estrategia", channel_id=canal["id"],
                            texto=f"Manter o estoque de {canal['nome']} e testar um tema novo por semana."))
    perguntas = [] if canais else ["Qual nicho você quer que eu pesquise primeiro para montar o primeiro canal?"]
    nomes = ", ".join(c["nome"] for c in canais[:3]) or "nenhum canal ainda"
    inicio = "Retro: " if ctx.get("ciclo") in ("semana", "mes") else ""
    return {
        "resumo": f"{inicio}Olhei {len(canais)} canal(is) ({nomes}) e separei {len(acoes)} ação(ões).",
        "resposta": resposta,
        "acoes": acoes,
        "perguntas": perguntas,
        "proxima_revisao": "amanhã de manhã, depois da rotina",
    }


def mock_channel_proposal(ctx: dict[str, Any]) -> dict[str, Any]:
    """Proposta de canal offline (ADR 0006, fase 4): o mesmo formato do pedido, com o nicho e a evidência do radar."""
    nicho = str(ctx.get("nicho") or "curiosidades")
    small = {"de", "do", "da", "dos", "das", "e", "em", "para", "com"}
    base = " ".join(w if w in small and n else w.capitalize()
                    for n, w in enumerate(nicho.split(" · ")[0].strip().lower().split()))
    estilos = ctx.get("estilos") or []
    estilo = next((e for e in estilos if e.get("formato") == "short"), estilos[0] if estilos else {"id": ""})
    refs = (ctx.get("evidencia_radar") or {}).get("referencias") or []
    angulos = ("o que quase ninguém sabe", "o erro mais comum", "em 60 segundos", "o mito que todo mundo repete",
               "o detalhe que muda tudo")
    ideias = [{"titulo": f"{base}: {angulos[n % len(angulos)]} #{n + 1}",
               "angulo": f"Um fato curto e verificável sobre {nicho}, com gancho nos 2 primeiros segundos.",
               "nota": round(9 - (n % 6) * 0.7, 1), "formato": "short"} for n in range(30)]
    return {
        "nicho": nicho,
        "por_que_agora": ("O radar mostra canais novos com hits neste nicho." if refs
                          else "Você pediu este nicho; fatos curtos e verificáveis rendem Shorts constantes."),
        "referencias": [{"id": r["id"], "o_que_modelar": "o ritmo e o gancho, não os vídeos"} for r in refs[:3]],
        "publico": f"Quem gosta de {nicho} e assiste Shorts no celular, de 18 a 34 anos.",
        "promessa": f"Um fato surpreendente de {nicho} por dia, em menos de um minuto.",
        "persona": "Narrador curioso e direto, frases curtas, sem exagero.",
        "nomes": [f"{base} em 1 Minuto", f"Fatos de {base}", f"{base} Explicado"],
        "estilo_id": estilo.get("id") or "",
        "formato": "short",
        "cadencia": "1 Short por dia",
        "posts_por_dia": 1,
        "estoque_minimo": 3,
        "horarios": [{"dias": [0, 1, 2, 3, 4, 5, 6], "hora": "18:00"}],
        "ideias": ideias,
        "plano_90_dias": [
            {"periodo": "Dias 1 a 30", "objetivo": "Publicar 30 Shorts e achar o formato que segura a audiência",
             "acoes": ["1 Short por dia", "testar 3 ganchos diferentes"]},
            {"periodo": "Dias 31 a 60", "objetivo": "Dobrar o que funcionou", "acoes": ["série com o melhor tema"]},
            {"periodo": "Dias 61 a 90", "objetivo": "Primeiro longo com os temas campeões",
             "acoes": ["1 longo por semana", "Shorts apontando para o longo"]},
        ],
        "meta": {"tipo": "views", "alvo": 300000, "piso": 20000,
                 "descricao": "300 mil views em 90 dias; abaixo de 20 mil aos 60 dias, rever"},
        "dinheiro": [
            {"caminho": "Programa de Parcerias do YouTube", "como": "anúncios nos Shorts e nos longos",
             "quando": "depois de 1.000 inscritos e as horas ou views de Shorts exigidas (confira no YouTube Studio)"},
            {"caminho": "Afiliados", "como": "livros e produtos citados nos vídeos", "quando": "a partir do mês 2"},
        ],
        "riscos": ["Conteúdo repetitivo desmonetiza: varie o formato", "Confira cada fato antes de publicar"],
        "banner_prompt": f"Banner de canal do YouTube sobre {nicho}, tipografia grande, fundo escuro, sem rosto.",
        "avatar_prompt": f"Ícone simples e legível em tamanho pequeno representando {nicho}.",
    }


def mock_product_proposal(ctx: dict[str, Any]) -> dict[str, Any]:
    """Hipótese de info produto offline (ADR 0006, fase 5), a partir do tema ou da pergunta que mais se repete."""
    canal = ctx.get("canal") or {}
    perguntas = (ctx.get("sinais_de_demanda") or {}).get("perguntas") or []
    tema = str(ctx.get("tema") or (perguntas[0]["tema"] if perguntas else "") or canal.get("nicho") or "o tema do canal")
    nome = f"Guia prático de {tema}"[:120]
    partes = ("O básico sem enrolação", "Os erros mais comuns", "Passo a passo", "Checklist para consultar")
    return {
        "nome": nome,
        "publico": f"Quem acompanha {canal.get('nome') or 'o canal'} e quer ir além dos vídeos.",
        "dor": f"As dúvidas sobre {tema} aparecem nos comentários e ficam espalhadas.",
        "promessa": f"Tudo o que você precisa saber de {tema} em um só lugar, para consultar quando precisar.",
        "formato": "guia",
        "preco_brl": 47.0,
        "por_que": (f"A pergunta sobre {tema} apareceu {perguntas[0]['vezes']} vezes nos comentários."
                    if perguntas else "Pedido seu; ainda não há perguntas repetidas nos comentários."),
        "conteudo": [{"titulo": p, "entrega": f"{p} de {tema}, com exemplos."} for p in partes],
        "validacao": {"formato": "short", "titulo_video": f"O que ninguém te conta sobre {tema}",
                      "chamada": "Estou montando um guia sobre isso: entre na lista de espera pelo link da descrição.",
                      "meta_inscritos": 50, "dias": 14},
        "riscos": ["O guia ensina; quem aplica é a pessoa: nada de prometer resultado",
                   "Confira cada informação antes de publicar"],
        "perguntas": [{"pergunta": "Para quem é?", "resposta": f"Para quem está começando em {tema}."}],
    }


def mock_product_assets(ctx: dict[str, Any]) -> dict[str, Any]:
    """Peças de venda offline (fase 5): página, 3 e-mails, divulgação e roteiro do conteúdo."""
    produto = ctx.get("produto") or {}
    nome = str(produto.get("nome") or "o guia")
    preco = str(produto.get("preco") or "")
    modulos = produto.get("conteudo") or [{"titulo": "Parte 1", "entrega": ""}]
    link = "{{link}}"
    return {
        "pagina": {
            "titulo": nome,
            "subtitulo": str(produto.get("promessa") or ""),
            "para_quem": [str(produto.get("publico") or "Quem quer aprender o tema do canal.")],
            "nao_e_para": ["Quem procura atalho ou promessa de resultado rápido."],
            "o_que_tem": [{"titulo": m["titulo"], "entrega": m.get("entrega", "")} for m in modulos],
            "como_funciona": "Você recebe o acesso por e-mail logo depois da compra e lê no seu ritmo.",
            "sobre": "Feito pelo canal, com o mesmo cuidado dos vídeos.",
            "chamada": "Quero o guia",
            "faq": [{"pergunta": "Como recebo?", "resposta": "Por e-mail, logo depois da compra."},
                    {"pergunta": "E se não for para mim?", "resposta": "Você tem 7 dias para pedir o reembolso integral."}],
        },
        "emails": [
            {"assunto": f"Você está na lista de {nome}",
             "texto": "Obrigado por entrar na lista. Eu aviso aqui quando o guia sair, com o preço e o que tem dentro.",
             "quando": "logo depois da inscrição"},
            {"assunto": f"{nome} saiu",
             "texto": f"O guia está pronto: {preco}, com 7 dias de garantia. O link: " + link,
             "quando": "no dia do lançamento"},
            {"assunto": "As dúvidas sobre o guia",
             "texto": "Juntei as perguntas que chegaram: como recebo, para quem é e a garantia. O link: " + link,
             "quando": "3 dias depois do lançamento"},
        ],
        "divulgacao": {
            "roteiro": "Se você quer tudo isso organizado num guia, o link está na descrição.",
            "descricao": f"{nome}: " + link,
            "comentario": f"Montei {nome} com tudo isso organizado: " + link,
            "short": "Um Short com a dúvida mais comum e a resposta curta, apontando para o guia.",
        },
        "conteudo": [{"modulo": m["titulo"], "partes": ["Explicação", "Exemplo", "Checklist"],
                      "entrega": m.get("entrega", "")} for m in modulos],
    }
