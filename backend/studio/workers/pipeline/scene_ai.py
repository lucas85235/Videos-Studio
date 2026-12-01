"""Pedir à IA nas cenas: o dono do canal escreve o que quer ("preenche o que falta com gameplay do jogo", "a cena 5 mais
escura", "tira os textos da tela") e o app faz, numa versão só (desfazer é voltar à anterior). E o "Ajustar tudo", o mesmo
trabalho sem pedido: as cenas que ainda não mostram o assunto ganham material real (`core/scene_gaps`).

Antes, a conferência das cenas só tinha "Aprovar", e o pedido em texto da prévia só mudava o que já existia: não sabia
buscar imagem. Aqui o pedido vira um plano (uma chamada ao LLM) com quatro tipos de mudança:

- `fills`: cenas que ganham material novo, com o assunto de cada uma. `scene_media` acha, mostra à IA e distribui;
- `texts`: textos da tela (faixa, carimbo, número, rótulo, fonte, texto grande);
- `remove_fx`: efeitos a tirar (meme, som, texto que pula...);
- `ops`: as operações de sempre do documento (fala, prompt, câmera, luz, estilo, trilha).

O trabalho demora (busca, download, corte): no fim, o documento é relido e as mudanças entram na versão de agora. A cena
que foi travada, apagada ou que o usuário mudou nesse meio tempo fica como ele deixou.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, get_args

from studio.core.agent.editor import flat_to_ops
from studio.core.project import service
from studio.core.project.document import CARD_KINDS, FxType, MediaRef, ProjectDoc, Scene
from studio.core.project.ops import OpError, apply_ops
from studio.core.project.pool import Pool, load_pool
from studio.core.project.timeline_edit import TEXT_MAX, remove_fx, set_material, set_texts
from studio.core.scene_gaps import DRAWN_KINDS, Gap, gaps, has_subject_to_show
from studio.core.sources import prov_of_media
from studio.core.styles.library import get_style
from studio.core.styles.schema import StyleSpec, grammar_for
from studio.workers.pipeline import draft as draft_mod
from studio.workers.pipeline import edit_plan, scene_media, storyboard_check
from studio.workers.pipeline.build import BuildCancelled
from studio.workers.pipeline.scene_media import MAX_SUBJECTS, SUBJECT_KINDS, Subject, Want
from studio.workers.pipeline.schemas import FLAT_OP_FIELDS, NI, NS, STYLE_FIELDS_HELP, S, _obj

log = logging.getLogger(__name__)

TASK = "scene_ai"
MAX_INSTRUCTION = 2000
FX_TYPES: tuple[str, ...] = get_args(FxType)
GAP_TEXT: dict[Gap, str] = {"texto": "só texto, sem imagem", "banco": "foto de banco, não é o assunto",
                            "ia": "imagem de IA"}
AUTO_SHARE = 0.25

SYSTEM = """Você é o editor de um estúdio de vídeos narrados sem rosto (YouTube, TikTok, Reels). O dono do canal, que não
é técnico, pede uma mudança em português. Você responde com o plano da mudança, e o app executa na hora.

Cada cena mostra um material enquanto a narração fala. O jeito certo de melhorar um vídeo é mostrar o assunto de verdade:
o jogo, a pessoa, o lugar, o produto. O app sabe buscar sozinho:
- jogo (kind "game"): imagens oficiais e trechos de vídeo e gameplay das lojas, pelo nome e pelo ano de lançamento;
- pessoa, lugar, produto, evento, filme ou série: fotos livres, arte oficial e imprensa.

Como preencher:
- `subjects`: os assuntos a buscar (no máximo 4; o principal do vídeo primeiro). `name`: o nome exato da obra ou da
  pessoa, sem palavras a mais ("Diablo", "David Brevik"); `year`: o ano de lançamento do jogo ou filme de que o vídeo
  fala (o vídeo do Diablo de 1996 não é do Diablo IV), null nos outros; `search`: a busca em inglês, de 2 a 5 palavras.
- `fills`: uma entrada por cena que ganha material novo: `scene` (o número), `subject` (o id de um dos subjects),
  `prefer` (video quando o pedido fala em gameplay ou vídeo, ou a fala tem ação; image para lugar, pessoa e objeto; any),
  `look_for` (o que a imagem deve mostrar, em poucas palavras em português), `keep_card` (true mantém o número, o gráfico
  ou a citação na tela com a imagem atrás; false troca o cartão pela imagem).
- Cena marcada como travada nunca entra. Cena que já mostra o assunto só entra se o pedido falar dela.
- `keep_card` é true nos cartões de número, comparação, gráfico, mapa e citação, salvo se o pedido disser para tirar.
- `texts`: muda um texto da tela (campo headline, stamp, value, label, source ou overlay). Texto vazio apaga.
- `remove_fx`: tira efeitos por tipo (meme, sfx, text_pop...) de uma cena, ou do vídeo todo com scene null.
- `ops`: o resto (fala, câmera, luz, transição, estilo, trilha). Use o menor conjunto que atende o pedido e null nos
  campos que não se aplicam. Nunca use regenerate_scene numa cena que está em fills.
- Não mexa no que não foi pedido. Não invente números nem fatos nos textos.
- `summary`: uma frase curta em português dizendo o que foi feito, no passado, sem termos técnicos ("Coloquei imagens e
  vídeo do Diablo em 14 cenas").
- `answer`: só quando o pedido não dá para atender (diga por quê e o que a pessoa pode fazer); senão null.

Operações de `ops`: update_segment_text (texto completo do trecho), update_scene_prompt, regenerate_scene,
set_scene_motion, set_scene_transition, set_scene_kind, set_scene_look (valores de -1 a 1), set_style (path e value_json),
set_music (mood, volume_db, enabled), set_lock, split_scene, merge_scene_with_next.
""" + STYLE_FIELDS_HELP

FIX = """Ajuste o vídeo sozinho: toda cena marcada com [falta imagem] ganha material real do assunto (imagem ou vídeo).
Use keep_card nos cartões de número, gráfico, mapa e citação; nos cartões de texto, troque o texto pela imagem. Não mexa
na fala, no estilo, na trilha nem nas cenas sem a marca: `texts`, `remove_fx` e `ops` ficam vazios."""

SCHEMA: dict[str, Any] = _obj({
    "summary": S,
    "answer": NS,
    "subjects": {"type": "array", "items": _obj({
        "id": S, "name": S, "kind": {"type": "string", "enum": list(SUBJECT_KINDS)}, "year": NI, "search": S})},
    "fills": {"type": "array", "items": _obj({
        "scene": {"type": "integer"}, "subject": S, "prefer": {"type": "string", "enum": ["video", "image", "any"]},
        "look_for": S, "keep_card": {"type": "boolean"}})},
    "texts": {"type": "array", "items": _obj({
        "scene": {"type": "integer"}, "field": {"type": "string", "enum": list(TEXT_MAX)}, "text": S})},
    "remove_fx": {"type": "array", "items": _obj({"scene": NI, "type": {"type": "string", "enum": list(FX_TYPES)}})},
    "ops": {"type": "array", "items": _obj(FLAT_OP_FIELDS)},
})


class SceneAiError(RuntimeError):
    """O pedido não rodou (mensagem em português)."""


@dataclass(frozen=True)
class Shown:
    """Uma cena como o pedido a vê."""

    id: str
    n: int
    start: float
    seconds: float
    text: str
    kind: str
    what: str
    gap: Gap | None
    locked: bool


@dataclass
class Plan:
    summary: str = ""
    answer: str = ""
    subjects: list[Subject] = field(default_factory=list)
    wants: list[Want] = field(default_factory=list)
    texts: list[tuple[str, str, str]] = field(default_factory=list)
    """(cena, campo, texto)."""
    remove_fx: list[tuple[str | None, str]] = field(default_factory=list)
    """(cena ou None no vídeo todo, tipo)."""
    ops: list[Any] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.wants or self.texts or self.remove_fx or self.ops)


# --------------------------------------------------------------------------------------------
# O que o pedido vê
# --------------------------------------------------------------------------------------------

KIND_TEXT = {"text": "cartão de texto", "title": "título", "quote": "citação", "stat": "número", "compare": "comparação",
             "chart": "gráfico", "map": "mapa", "count": "contador", "document": "documento"}
TIER_TEXT = {"own": "vídeo ou foto do usuário", "official": "material oficial", "capture": "captura de página",
             "free": "foto livre", "stock": "banco de imagens", "meme": "meme", "ai": "imagem de IA"}


def _what(doc: ProjectDoc, scene: Scene, numbers: dict[str, int]) -> str:
    """O que a cena mostra, em palavras."""
    parts = [KIND_TEXT[scene.kind]] if scene.kind in KIND_TEXT else []
    card = scene.card.resolved(doc.primary_language, doc.primary_language) if scene.card else {}
    shown = " / ".join(str(card[k]) for k in ("headline", "value", "label", "stamp") if card.get(k))
    if shown:
        parts.append(f"textos: {shown}")
    overlay = scene.overlay_text.get(doc.primary_language) or ""
    if overlay and scene.kind in CARD_KINDS:
        parts.append(f"texto grande: {overlay[:60]}")
    media = doc.shown_media(scene)
    root = doc.reuse_root(scene)
    again = f" (repete a cena {numbers.get(root.id, '?')})" if root is not None and root.id != scene.id else ""
    if media is not None and (media.asset or media.video):
        own = "" if scene.visual.media is not None else again
        parts.append(f"{TIER_TEXT.get(prov_of_media(media), 'mídia')}: {media.title[:70] or media.kind}{own}")
    elif root is not None and root.visual.type != "none" and (root.visual.prompt or root.visual.query):
        parts.append("imagem de IA" + again)
    else:
        parts.append("sem imagem")
    if any(f.type == "meme" and not f.off for f in scene.fx):
        parts.append("com meme")
    return "; ".join(parts)


def scenes_of(draft: draft_mod.Draft) -> list[Shown]:
    """As cenas na ordem do vídeo, com o tempo e a fala de cada uma (do rascunho: vale sem narração gravada)."""
    doc = draft.doc
    marks = gaps(doc, draft.style)
    numbers = {s.id: i for i, s in enumerate(doc.ordered_scenes(), 1)}
    out: list[Shown] = []
    for seg in draft.segments:
        for k, scene_id in enumerate(seg.scene_ids):
            scene = doc.scene(scene_id)
            a, b = seg.ranges[k]
            out.append(Shown(scene_id, numbers[scene_id], round(seg.bounds[k], 2),
                             round(max(0.0, seg.bounds[k + 1] - seg.bounds[k]), 2),
                             " ".join(w.text for w in seg.words[a:b]), scene.kind, _what(doc, scene, numbers),
                             marks.get(scene_id), scene.locked))
    return out


def build_prompt(doc: ProjectDoc, style: StyleSpec, scenes: Sequence[Shown], instruction: str,
                 scope: Sequence[str]) -> str:
    fmt = style.format
    lines = [f"Vídeo: {doc.title}", f"Tema: {doc.topic or doc.title}",
             f"Formato: {'vertical' if fmt.height > fmt.width else 'horizontal'} · estilo {style.name}"]
    if doc.sources:
        lines.append("Fontes: " + "; ".join(s.title for s in doc.sources[:6] if s.title))
    lines += ["", "Trechos da narração (para update_segment_text):"]
    lines += [f"S{i} id={s.id}: {s.text_for(doc.primary_language)[:160]}" for i, s in enumerate(doc.segments, 1)]
    lines += ["", "Cenas (número · id · segundos · o que mostra · fala):"]
    for s in scenes:
        marks = (f" [falta imagem: {GAP_TEXT[s.gap]}]" if s.gap else "") + (" [travada]" if s.locked else "")
        lines.append(f"{s.n} · {s.id} · {s.seconds:.1f}s{marks} · {s.what} · “{s.text}”")
    wanted = [str(s.n) for s in scenes if s.id in set(scope)]
    lines += ["", f"Idioma: {doc.primary_language}",
              "Só estas cenas: " + ", ".join(wanted) if wanted else "Vale para o vídeo inteiro.",
              "", f"Pedido: {instruction}"]
    return "\n".join(lines)


def _line(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def parse_plan(scenes: Sequence[Shown], data: Any, scope: Sequence[str] = ()) -> Plan:
    """A resposta do LLM conferida: só cenas que existem, destravadas e dentro do escopo, e assuntos declarados."""
    data = data if isinstance(data, dict) else {}
    allowed = set(scope)
    by_n = {s.n: s for s in scenes}
    plan = Plan(summary=_line(data.get("summary"), 300), answer=_line(data.get("answer"), 600))

    def rows(key: str) -> list[dict[str, Any]]:
        return [r for r in data.get(key) or [] if isinstance(r, dict)]

    def scene(value: Any) -> Shown | None:
        found = by_n.get(value) if isinstance(value, int) else None
        return found if found is not None and not found.locked and (not allowed or found.id in allowed) else None

    seen: set[str] = set()
    for raw in rows("subjects"):
        sid, name = str(raw.get("id") or "").strip(), _line(raw.get("name"), 80)
        if not sid or not name or sid in seen or len(plan.subjects) >= MAX_SUBJECTS:
            continue
        seen.add(sid)
        year, kind = raw.get("year"), raw.get("kind")
        plan.subjects.append(Subject(sid, name, kind if kind in SUBJECT_KINDS else "other",
                                     year if isinstance(year, int) and 1900 < year < 2100 else None,
                                     _line(raw.get("search") or name, 120)))
    filled: set[str] = set()
    for raw in rows("fills"):
        found = scene(raw.get("scene"))
        if found is None or found.id in filled or not plan.subjects:
            continue
        filled.add(found.id)
        subject, prefer = str(raw.get("subject") or ""), raw.get("prefer")
        plan.wants.append(Want(found.id, found.n, found.start, found.seconds, found.text,
                               subject if subject in seen else plan.subjects[0].id,
                               prefer if prefer in ("video", "image") else "any", _line(raw.get("look_for"), 160),
                               bool(raw.get("keep_card")) and found.kind in CARD_KINDS))
    for raw in rows("texts"):
        found = scene(raw.get("scene"))
        if found is not None and raw.get("field") in TEXT_MAX:
            plan.texts.append((found.id, str(raw["field"]), str(raw.get("text") or "")))
    for raw in rows("remove_fx"):
        kind = str(raw.get("type"))
        if kind not in FX_TYPES:
            continue
        if raw.get("scene") is None:
            plan.remove_fx += [(sid, kind) for sid in scope] if allowed else [(None, kind)]
        elif (found := scene(raw.get("scene"))) is not None:
            plan.remove_fx.append((found.id, kind))
    rejected: list[dict[str, str]] = []
    for op in flat_to_ops(rows("ops"), rejected):
        target = getattr(op, "scene_id", None)
        if (target is not None and allowed and target not in allowed) or (
                getattr(op, "op", "") == "regenerate_scene" and target in filled):
            continue
        plan.ops.append(op)
    plan.rejected = [r["error"] for r in rejected]
    return plan


def ask_plan(doc: ProjectDoc, style: StyleSpec, scenes: Sequence[Shown], instruction: str, scope: Sequence[str], *,
             fix: bool = False, job_id: str | None = None) -> Plan:
    from studio.workers.pipeline.authoring import _llm

    context = {"instruction": instruction, "fix": fix, "title": doc.title, "topic": doc.topic,
               "scenes": [{"n": s.n, "id": s.id, "kind": s.kind, "gap": s.gap, "locked": s.locked} for s in scenes],
               "scope": list(scope)}
    result, _provider = _llm(TASK, SYSTEM, build_prompt(doc, style, scenes, instruction, scope), SCHEMA, context, doc.id,
                             job_id)
    return parse_plan(scenes, result.data, scope)


# --------------------------------------------------------------------------------------------
# Aplicar
# --------------------------------------------------------------------------------------------


@dataclass
class Outcome:
    doc: ProjectDoc
    filled: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _same_picture(before: Scene | None, now: Scene) -> bool:
    """O usuário não trocou o material da cena enquanto a IA trabalhava."""
    return before is not None and before.visual == now.visual and before.kind == now.kind


def _without_fx(doc: ProjectDoc, scene_id: str, kind: str) -> ProjectDoc:
    """A cena sem os efeitos do tipo. O efeito do usuário sai de vez (a lista encolhe, e o som que veio junto sai com
    ele), o do planejador fica apagado no lugar: a cada um, procura de novo."""
    for _ in range(len(doc.scene(scene_id).fx)):
        at = next((i for i, e in enumerate(doc.scene(scene_id).fx) if e.type == kind and not e.off), None)
        if at is None:
            break
        doc = remove_fx(doc, scene_id, at).doc
    return doc


def apply(doc: ProjectDoc, before: ProjectDoc, style: StyleSpec, plan: Plan, media: dict[str, MediaRef],
          pool: Pool) -> Outcome:
    """O documento de agora (`doc`) com as mudanças do plano. `before` é o que a IA viu."""
    out = Outcome(doc.model_copy(deep=True))
    old = {s.id: s for s in before.scenes}
    # Comparado antes de começar: trocar uma cena muda o visual das que repetiam a imagem dela (`set_material` passa a
    # imagem antiga para elas), e isso não é o usuário mexendo.
    mine = {s.id for s in doc.scenes if s.locked or not _same_picture(old.get(s.id), s)}
    touched: set[str] = set()
    for want in plan.wants:
        ref = media.get(want.scene_id)
        if ref is None or all(s.id != want.scene_id for s in out.doc.scenes):
            continue
        if want.scene_id in mine:
            out.notes.append("Uma cena que você mudou enquanto a IA trabalhava ficou como está.")
            continue
        out.doc = set_material(out.doc, want.scene_id, ref, background=want.keep_card).doc
        out.filled.append(want.scene_id)
        touched.add(want.scene_id)
    for scene_id, name, text in plan.texts:
        try:
            out.doc = set_texts(out.doc, scene_id, {name: text}, out.doc.primary_language).doc
            touched.add(scene_id)
        except (OpError, KeyError):
            out.notes.append("Um texto da tela não deu para mudar: a cena está travada ou foi apagada.")
    for scene_id, kind in plan.remove_fx:
        for sid in [s.id for s in out.doc.scenes if not s.locked and scene_id in (None, s.id)]:
            if any(e.type == kind and not e.off for e in out.doc.scene(sid).fx):
                out.doc = _without_fx(out.doc, sid, kind)
                touched.add(sid)
    base = get_style(out.doc.style_id)
    for op in plan.ops:
        try:
            out.doc = apply_ops(out.doc, [op], base)
        except (OpError, ValueError) as exc:
            out.notes.append(f"Uma mudança não valeu: {exc}")
            continue
        if getattr(op, "scene_id", None):
            touched.add(op.scene_id)
    if out.filled:
        _replan(out.doc, style, pool, set(out.filled))
    out.doc = ProjectDoc.model_validate(out.doc.model_dump())
    out.changed = [s.id for s in out.doc.ordered_scenes() if s.id in touched]
    return out


def _replan(doc: ProjectDoc, style: StyleSpec, pool: Pool, scene_ids: set[str]) -> None:
    """Planos e efeitos automáticos só das cenas que trocaram de material (o planejador olha o vídeo inteiro, mas o resto
    fica como o usuário deixou)."""
    if grammar_for(style).editor == "off":
        return
    work = doc.model_copy(deep=True)
    try:
        edit_plan.plan(work, style, pool)
        work = ProjectDoc.model_validate(work.model_dump())
    except Exception:  # noqa: BLE001 - sem os efeitos, a troca de material continua valendo
        log.warning("o planejador falhou depois da troca de material", exc_info=True)
        return
    for scene in doc.scenes:
        if scene.id in scene_ids:
            fresh = work.scene(scene.id)
            scene.shots, scene.fx = fresh.shots, fresh.fx


def refresh_review(project_id: str, doc: ProjectDoc, style: StyleSpec, pool: Pool, version: int) -> None:
    """Os avisos da revisão das cenas recalculados sobre o documento novo: os de antes falavam das cenas de antes."""
    from studio.workers.pipeline import authoring

    try:
        review = dict(service.get_project_row(project_id)["settings"].get("storyboard_review") or {})
        budget = int((review.get("counts") or {}).get("budget") or 0)
        found = storyboard_check.check(doc.model_copy(deep=True), style, authoring.plan_beats(doc, style), budget or None,
                                       pool=pool)
        issues = [i.as_dict() for i in storyboard_check.sort_issues(found) if i.severity != storyboard_check.CORRIGIDO]
        counts = storyboard_check.review_counts(doc, budget, style=style, pool=pool)
        service.update_settings(project_id, {"storyboard_review": {**review, "counts": counts, "issues": issues,
                                                                   "version": version}})
    except Exception:  # noqa: BLE001 - a revisão é só informação
        log.warning("a revisão das cenas não foi recalculada", exc_info=True)


# --------------------------------------------------------------------------------------------
# O trabalho
# --------------------------------------------------------------------------------------------


def _plural(n: int, one: str, many: str) -> str:
    return f"1 {one}" if n == 1 else f"{n} {many}"


def _names(plan: Plan, outcome: Outcome, pool: Pool) -> str:
    """De que assuntos é o material que entrou (o que cada cena ganhou, não o que foi pedido para ela)."""
    got = {item.topic for sid in outcome.filled if (media := outcome.doc.scene(sid).visual.media) is not None
           and (item := pool.item(media.pool_id)) is not None}
    names = [s.name for s in plan.subjects if s.name in got]
    return " e ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else (names[0] if names else "material real")


def _pool(project_id: str) -> Pool:
    try:
        return load_pool(project_id)
    except ValueError:
        return Pool()


def run(project_id: str, instruction: str = "", *, scene_ids: Sequence[str] = (), fix: bool = False,
        job_id: str | None = None, say: Callable[[float, str], None] | None = None,
        cancelled: Callable[[], bool] | None = None, http: Any = None, runner: Any = None) -> dict[str, Any]:
    """Faz o pedido (ou, com `fix`, o "Ajustar tudo") e grava uma versão. Devolve o que mudou e a versão de antes
    (`before`: desfazer é voltar a ela)."""
    tell = say or (lambda f, m: None)
    stop = cancelled or (lambda: False)

    def check() -> None:
        if stop():
            raise BuildCancelled("cancelado pelo usuário")

    instruction = _line(instruction, MAX_INSTRUCTION)
    if not fix and len(instruction) < 3:
        raise SceneAiError("Escreva o que você quer mudar.")
    version = service.get_project_row(project_id)["current_version"]
    try:
        draft = draft_mod.build_draft(project_id, version=version)
    except draft_mod.DraftUnavailable as exc:
        raise SceneAiError(str(exc)) from exc
    # O rascunho solta a mídia pendente das cenas; o documento gravado é o que as mudanças recebem.
    doc, style, scenes = service.get_doc(project_id, version), draft.style, scenes_of(draft)
    result: dict[str, Any] = {"version": None, "before": version, "filled": 0, "changed": [], "notes": []}
    weak = [s.id for s in scenes if s.gap and not s.locked and (not scene_ids or s.id in scene_ids)]
    if fix and not weak:
        return {**result, "summary": "Nada para ajustar: todas as cenas já mostram o assunto."}
    tell(0.03, "Vendo o que falta" if fix else "Entendendo o pedido")
    scope = weak if fix else list(scene_ids)
    plan = ask_plan(doc, style, scenes, f"{FIX} {instruction}".strip() if fix else instruction, scope, fix=fix,
                    job_id=job_id)
    if fix:
        plan.texts, plan.remove_fx, plan.ops, plan.rejected = [], [], [], []
    check()
    if plan.empty:
        return {**result, "summary": plan.answer or "Não achei o que mudar com esse pedido. Tente dizer de outro jeito.",
                "answer": plan.answer, "notes": plan.rejected}
    media: dict[str, MediaRef] = {}
    pool, notes = _pool(project_id), []
    if plan.wants:
        used = {w.subject for w in plan.wants}
        subjects = [s for s in plan.subjects if s.id in used]
        found = scene_media.collect(doc, style, subjects, need=len(plan.wants), job_id=job_id, http=http, runner=runner,
                                    cancelled=stop, say=lambda f, m: tell(0.12 + 0.48 * f, m))
        pool, notes = found.pool, found.notes
        check()
        tell(0.62, f"Escolhendo entre {len(found.cands)} imagens e vídeos")
        picks, drop = scene_media.look(doc, plan.wants, found.cands, subjects, job_id=job_id, notes=notes)
        check()
        spread = scene_media.distribute(plan.wants, found.cands, picks, drop)
        media = scene_media.attach(doc, style, spread, http=http, cancelled=stop,
                                   say=lambda f, m: tell(0.75 + 0.17 * f, m))
        check()
    tell(0.94, "Montando as cenas")
    now = service.get_doc(project_id)
    outcome = apply(now, doc, style, plan, media, pool)
    filled = set(outcome.filled)
    missing = sum(1 for w in plan.wants if w.scene_id not in filled)
    if missing:
        notes.append(f"{_plural(missing, 'cena ficou', 'cenas ficaram')} sem material novo: não achei imagem que "
                     "servisse. Arraste um vídeo seu na Timeline ou peça com outras palavras.")
    notes = list(dict.fromkeys([*notes, *outcome.notes, *plan.rejected]))
    if outcome.doc == now:
        return {**result, "summary": plan.answer or "Não consegui mudar nada com o que achei.", "notes": notes}
    summary = plan.summary or "Mudança feita"
    if fix:
        summary = (f"{_plural(len(filled), 'cena ganhou', 'cenas ganharam')} imagem ou vídeo de "
                   f"{_names(plan, outcome, pool)}")
    before = service.get_project_row(project_id)["current_version"]
    current = service.commit(project_id, outcome.doc, f"IA: {summary}"[:200], author="ai-edit")
    refresh_review(project_id, outcome.doc, style, pool, current)
    tell(1.0, "Pronto")
    return {**result, "version": current, "before": before, "summary": summary, "filled": len(filled),
            "changed": outcome.changed, "notes": notes, "left": len(gaps(outcome.doc, style))}


def worth_fixing(doc: ProjectDoc, style: StyleSpec, share: float = AUTO_SHARE) -> bool:
    """Vale rodar o "Ajustar tudo" sozinho depois do storyboard: o vídeo é sobre um jogo e um quarto das cenas (ou mais)
    não o mostra. Nos outros gêneros o cartão de texto e a foto de banco podem ser a linguagem do estilo, e a busca web
    gasta do plano: fica para o botão."""
    if not has_subject_to_show(doc):
        return False
    scenes = [s for s in doc.scenes if not s.locked and s.kind not in DRAWN_KINDS]
    return bool(scenes) and len(gaps(doc, style)) >= max(2.0, share * len(scenes))
