"""Edições da Timeline no documento (funções puras): mover um corte para uma palavra, dividir a cena no cursor, apagar um
corte (a vizinha cobre a fala), levar um efeito para outra cena e mudar os textos da tela.

A narração manda no tempo: as cenas de um trecho repartem as palavras dele (`Scene.span`), então um corte só para em cima
de uma palavra. Estas edições mexem na divisão das palavras e nada mais: a fala não muda, nenhuma imagem é gerada e
nenhuma voz é gravada.

A diferença para as operações de `ops.py` (dividir e juntar da aba Cenas) é o que acontece com os efeitos. Lá, a cena que
mudou de fala perde os planos e eventos automáticos (`stale.drop_stale_edit`), porque o planejador escolheu tudo para a
fala de antes. Aqui quem decide é a pessoa, e o efeito está preso a uma palavra: ele acompanha a palavra dele para a cena
que passou a dizê-la. Só fica para trás o que aponta para a imagem (marca-texto, seta, zoom no trecho), que não faz
sentido sobre outra imagem.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from studio.core.numbers import merge_number_words
from studio.core.project.document import (
    CARD_KINDS,
    DATA_KINDS,
    PRESENTER_AT_RE,
    FxEvent,
    MediaRef,
    ProjectDoc,
    Scene,
    SceneCard,
    SubShot,
    Visual,
    renumber_parts,
)
from studio.core.project.ops import OpError, _next_focus, _remove_scenes, _split_visual
from studio.core.project.pool import Pool
from studio.core.project.presenter import parse_at, trigger_index, word_key
from studio.providers.base import Word

PICTURE_FX = frozenset({"highlight", "zoom_rect", "arrow", "circle", "freeze", "speed"})
"""Efeitos que apontam para a imagem (ou o vídeo) da cena: não acompanham a palavra para uma cena com outra imagem."""
EPS_S = 1e-6
ROLL_S = 0.04
"""Menos que isso (cerca de um quadro) não muda a entrada do vídeo de um plano."""
TEXT_MAX = {"headline": 60, "stamp": 24, "value": 24, "label": 60, "source": 60, "overlay": 400}
"""Textos da tela que a Timeline muda e o tamanho de cada um."""


class EditLocked(OpError):
    """A cena está travada (a rota responde 409)."""


@dataclass(frozen=True)
class Cuts:
    """Um trecho da narração como a timeline o divide agora: as palavras (tempo no vídeo, em segundos), as cenas na
    ordem, a faixa de palavras [início, fim) e o instante em que cada uma começa (mais o fim da última)."""

    segment_id: str
    words: list[Word]
    scene_ids: list[str]
    ranges: list[tuple[int, int]]
    bounds: list[float]

    def index(self, scene_id: str) -> int:
        try:
            return self.scene_ids.index(scene_id)
        except ValueError as exc:
            raise OpError(f"a cena {scene_id} não está neste trecho") from exc


@dataclass
class EditResult:
    doc: ProjectDoc
    scene_id: str
    """A cena que a tela seleciona depois da edição."""
    dropped: list[str] = field(default_factory=list)
    """O que ficou para trás: o tipo de cada efeito que apontava para a imagem da cena de onde saiu, e "shot" por plano
    escolhido ou travado pelo usuário que ficou fora da cena."""
    fx: int | None = None
    """O efeito (posição em `scene.fx`) que a tela seleciona depois da edição."""


def _scene(doc: ProjectDoc, scene_id: str) -> Scene:
    try:
        scene = doc.scene(scene_id)
    except KeyError as exc:
        raise OpError(f"cena não encontrada: {scene_id}") from exc
    if scene.locked:
        raise EditLocked("A cena está travada: destrave para mexer nela.")
    return scene


def _done(result: EditResult) -> EditResult:
    result.doc = ProjectDoc.model_validate(result.doc.model_dump())
    return result


# --- gatilhos -----------------------------------------------------------------------------------------------------


def word_at(words: list[Word], at: str | None, lang: str) -> int | None:
    """O índice (em `words`, as palavras que a cena diz) da palavra do gatilho; também acha o número que a legenda
    mostra com algarismos ("2013" em "dois mil e treze"). None: sem palavra ou palavra que a cena não diz."""
    idx = trigger_index([w.text for w in words], at)
    if idx is not None:
        return idx
    merged = merge_number_words(words, lang)
    j = trigger_index([w.text for w in merged], at)
    if j is None:
        return None
    return next((i for i, w in enumerate(words) if w.start == merged[j].start), None)


def name_words(words: list[Word], scene_start: float) -> list[str]:
    """O gatilho que acha cada palavra da cena que diz `words`: a palavra (com a ocorrência, quando repete) ou, se ela
    não dá um gatilho sem ambiguidade, o instante ("@1200")."""
    seen: dict[str, int] = {}
    out: list[str] = []
    for word in words:
        key = word_key(word.text)
        seen[key] = seen.get(key, 0) + 1
        clean = word.text.strip().strip(".,;:!?…\"'“”«»()[]")
        at = clean if seen[key] == 1 else f"{clean}#{seen[key]}"
        # o gatilho é comparado sem a pontuação: se o que sobrou não é a mesma palavra, vale o instante
        if not key or not PRESENTER_AT_RE.match(at) or parse_at(at)[:2] != (key, seen[key]):
            at = f"@{max(0, round((word.start - scene_start) * 1000))}"
        out.append(at)
    return out


def name_word(words: list[Word], index: int, scene_start: float) -> str:
    """O gatilho que acha a palavra `index` na cena que diz `words` (`name_words`)."""
    return name_words(words[: index + 1], scene_start)[index]


@dataclass(frozen=True)
class _Anchor:
    """Onde um gatilho está no trecho: o instante (s no vídeo) e, quando é uma palavra, o índice dela no trecho."""

    time: float
    word: int | None = None


class _Recut:
    """Um trecho sendo redividido: acha onde cada gatilho está na divisão de agora e o reescreve na nova."""

    def __init__(self, cuts: Cuts, ranges: list[tuple[int, int]], fps: int, lang: str, pool: Pool | None) -> None:
        from studio.core.timeline import scene_bounds

        self.cuts, self.ranges, self.lang, self.pool = cuts, ranges, lang, pool
        self.bounds = scene_bounds(ranges, cuts.words, cuts.bounds[0], cuts.bounds[-1], fps)

    def _spoken(self, bounds: list[float], k: int) -> list[int]:
        """As palavras que a cena `k` diz: as que começam dentro dela (a conta da timeline, pelo instante)."""
        return [i for i, w in enumerate(self.cuts.words) if bounds[k] <= w.start < bounds[k + 1]]

    def anchor(self, k: int, at: str | None) -> _Anchor | None:
        """Onde o gatilho de uma cena da divisão de agora está. None: o começo da cena ou uma palavra que ela não diz."""
        _word, _nth, ms = parse_at(at)
        if ms is not None:
            return _Anchor(self.cuts.bounds[k] + ms / 1000)
        ids = self._spoken(self.cuts.bounds, k)
        idx = word_at([self.cuts.words[i] for i in ids], at, self.lang) if (at or "").strip() else None
        return _Anchor(self.cuts.words[ids[idx]].start, ids[idx]) if idx is not None else None

    def home(self, anchor: _Anchor) -> int:
        """A cena da divisão nova em que o instante cai."""
        last = len(self.bounds) - 2
        return next((j for j in range(last) if anchor.time < self.bounds[j + 1]), last)

    def name(self, anchor: _Anchor, at: str | None, j: int) -> str:
        """O gatilho da âncora na cena `j` da divisão nova: o mesmo texto quando ele ainda acha a mesma palavra."""
        ids = self._spoken(self.bounds, j)
        if anchor.word is None or anchor.word not in ids:
            return f"@{max(0, round((anchor.time - self.bounds[j]) * 1000))}"
        words = [self.cuts.words[i] for i in ids]
        pos = ids.index(anchor.word)
        return at if at and word_at(words, at, self.lang) == pos else name_word(words, pos, self.bounds[j])

    # --- o que muda de cena ---

    def _unchanged(self, k: int, j: int) -> bool:
        """A cena `k` de agora (`j` na divisão nova) continua com a mesma fala e no mesmo lugar do vídeo."""
        return (self.ranges[j] == self.cuts.ranges[k] and abs(self.bounds[j] - self.cuts.bounds[k]) <= EPS_S
                and abs(self.bounds[j + 1] - self.cuts.bounds[k + 1]) <= EPS_S)

    def _beyond(self, k: int, anchor: _Anchor) -> bool:
        """O instante ("@ms") passa do fim da cena de agora: o vídeo não mostra nada ali."""
        return anchor.word is None and anchor.time >= self.cuts.bounds[k + 1] - EPS_S

    def _event(self, k: int, event: FxEvent, own: int | None) -> tuple[int, float, FxEvent] | None:
        """Onde o evento da cena `k` de agora fica: a cena da divisão nova, o instante e o evento com o gatilho dela.
        `own`: a própria cena na divisão nova (None: foi apagada). None: o evento não tem onde ficar."""
        found = self.anchor(k, event.at)
        hidden = found is not None and self._beyond(k, found)
        if own is not None and (found is None or hidden):
            return own, 0.0, event  # palavra que a cena não diz, ou instante depois do fim dela: fica como está
        if hidden:
            return None
        if found is None:
            found = _Anchor(self.cuts.bounds[k])  # era no começo da cena apagada que o vídeo o mostrava
        j = self.home(found)
        at = self.name(found, event.at, j)
        return j, found.time, event if at == event.at else event.model_copy(update={"at": at})

    def _later(self, shot: SubShot, by: float) -> SubShot:
        """O plano entrando `by` segundos depois no vídeo dele (negativo: antes, sem passar do começo do trecho): o que
        está na tela não sai do lugar na fala."""
        entry = None
        if shot.source == "media" and shot.media is not None and shot.media.video:
            entry = shot.media.start_s
        elif shot.source == "pool":
            item = self.pool.item(shot.pool_id) if self.pool is not None and shot.pool_id else None
            entry = item.start_s if item is not None and item.media == "clip" else None
        clip_in = shot.clip_in if shot.clip_in is not None else entry
        if clip_in is None or abs(by) <= ROLL_S:
            return shot
        floor = min(clip_in, entry or 0.0)
        return shot.model_copy(update={"clip_in": round(max(floor, clip_in + by * shot.speed), 3)})

    def _shots(self, old: Scene, k: int, j: int, own: bool) -> list[tuple[int, SubShot]]:
        """Os planos da cena `k` de agora (com a posição de cada um) na cena `j` da divisão nova, que é ela mesma (`own`)
        ou a segunda parte dela. O plano que estava na tela no começo novo abre a cena; os que ficaram fora dela saem.
        Na própria cena, o plano de abertura e os de gatilho solto (palavra que a cena não diz; o vídeo os mostra no
        começo) ficam como estão, e os que passam do fim também."""
        begin, start, end = self.cuts.bounds[k], self.bounds[j], self.bounds[j + 1]
        first: list[tuple[int, SubShot]] = []
        beyond: list[tuple[int, SubShot]] = []
        later: list[tuple[float, int, _Anchor, SubShot]] = []
        for i, shot in enumerate(old.shots):
            found = self.anchor(k, shot.at)
            if found is None or found.time <= begin + EPS_S:
                first.append((i, shot))
            elif self._beyond(k, found):
                beyond.append((i, shot))
            else:
                later.append((found.time, i, found, shot))
        out: list[tuple[int, SubShot]] = []
        passed = [p for p in later if p[0] <= start + EPS_S]
        if passed:
            time, i, _found, shot = max(passed, key=lambda p: (p[0], p[1]))
            out.append((i, self._later(shot, start - time).model_copy(update={"at": None})))
        elif own:
            out += [(i, self._later(s, start - begin) if s.clip_in is not None else s) for i, s in first]
        elif first:
            i, shot = first[-1]
            out.append((i, self._later(shot, start - begin).model_copy(update={"at": None})))
        times = {}
        for time, i, found, shot in later:
            if start + EPS_S < time < end - EPS_S:
                times[i] = time
                out.append((i, shot.model_copy(update={"at": self.name(found, shot.at, j)})))
        media = old.visual.media
        if own:
            return out + beyond
        if old.kind == "image" and media is not None and media.video:
            # O vídeo da própria cena corre no tempo dela: na segunda parte, ele continua de onde estava.
            def clip(shot: SubShot, t: float) -> SubShot:
                return shot.model_copy(update={
                    "source": "media", "media": media.model_copy(deep=True), "hold": media.hold, "speed": 1.0,
                    "clip_in": round(media.start_s + max(0.0, t - begin), 3)})

            out = [(i, clip(s, times.get(i, start)) if s.source == "self" else s) for i, s in out]
            if not out or out[0][1].at is not None:
                out.insert(0, (-1, clip(SubShot(origin="user"), start)))
        return out

    def settle(self, doc: ProjectDoc, sources: dict[str, int], pictures: dict[str, set[int]], old: list[Scene],
               result: EditResult) -> None:
        """Escreve a divisão nova no documento. `sources`: id da cena → a cena de agora (posição) de onde vêm os planos
        dela; `pictures`: as cenas de agora cuja imagem ela mostra; `old`: as cenas de agora, na ordem, como estavam.

        A cena que não mudou de fala nem de lugar fica intocada. Nas outras, o efeito que continua na cena não muda de
        posição na lista (a tela e o sorteio da força do zoom contam por ela) e o que chega entra no fim."""
        from studio.core.timeline import digit_captions

        if not digit_captions(doc):
            doc.captions_digits = False  # projeto antigo: gravar a divisão não troca a legenda dele
        scenes = doc.scenes_of(self.cuts.segment_id)
        place = {s.id: j for j, s in enumerate(scenes)}
        owns = [place.get(s.id) for s in old]
        still = {k for k, j in enumerate(owns) if j is not None and self._unchanged(k, j)}
        stay: list[list[FxEvent]] = [[] for _ in scenes]
        come: list[list[tuple[float, FxEvent]]] = [[] for _ in scenes]
        for k, before in enumerate(old):
            for event in before.fx if k not in still else []:
                placed = self._event(k, event, owns[k])
                if placed is None:
                    continue
                j, time, moved = placed
                if event.type in PICTURE_FX and k not in pictures.get(scenes[j].id, set()):
                    if not event.off:
                        result.dropped.append(event.type)
                elif j == owns[k]:
                    stay[j].append(moved)
                else:
                    come[j].append((time, moved))
        kept: dict[int, set[int]] = {k: set() for k in range(len(old))}
        for j, scene in enumerate(scenes):
            scene.span = self.ranges[j][1] - self.ranges[j][0]
            k = sources[scene.id]
            own = owns[k] == j
            if own and k in still:
                continue
            scene.fx = [*stay[j], *(e for _t, e in sorted(come[j], key=lambda p: p[0]))]
            if old[k].shots or not own:
                shots = self._shots(old[k], k, j, own)
                scene.shots = [s for _i, s in shots]
                kept[k] |= {i for i, _s in shots}
            if scene.presenter is not None and scene.presenter.at:
                found = self.anchor(k, scene.presenter.at)
                at = self.name(found, scene.presenter.at, j) if found is not None and self.home(found) == j else None
                scene.presenter = scene.presenter.model_copy(update={"at": at})
        for k, before in enumerate(old):
            if k not in still:  # o plano que o usuário escolheu ou travou não some sem aviso
                result.dropped += ["shot" for i, s in enumerate(before.shots) if i not in kept[k]
                                   and (s.locked or s.origin == "user") and (owns[k] is not None or s.at is not None)]


# --- edições --------------------------------------------------------------------------------------------------------


def _start(doc: ProjectDoc, cuts: Cuts) -> tuple[ProjectDoc, list[Scene]]:
    new = doc.model_copy(deep=True)
    return new, [s.model_copy(deep=True) for s in new.scenes_of(cuts.segment_id)]


def move_cut(doc: ProjectDoc, cuts: Cuts, scene_id: str, word: int, fps: int, pool: Pool | None = None) -> EditResult:
    """O começo da cena passa para a palavra `word` (índice no trecho): a cena anterior cresce ou encolhe junto. Cada
    uma das duas fica com pelo menos uma palavra (a posição pedida além disso é trazida para o limite)."""
    new, old = _start(doc, cuts)
    k = cuts.index(scene_id)
    if k == 0:
        raise OpError("Esta cena começa junto com a fala do trecho: este corte não se move.")
    _scene(new, scene_id)
    _scene(new, cuts.scene_ids[k - 1])
    low, high = cuts.ranges[k - 1][0] + 1, cuts.ranges[k][1] - 1
    if low > high:
        raise OpError("Não há palavra entre as duas cenas para o corte andar.")
    word = max(low, min(int(word), high))
    ranges = list(cuts.ranges)
    ranges[k - 1], ranges[k] = (ranges[k - 1][0], word), (word, ranges[k][1])
    result = EditResult(new, scene_id)
    _Recut(cuts, ranges, fps, new.primary_language, pool).settle(
        new, {sid: j for j, sid in enumerate(cuts.scene_ids)}, {sid: {j} for j, sid in enumerate(cuts.scene_ids)}, old,
        result)
    return _done(result)


def _second_half(doc: ProjectDoc, scene: Scene) -> Scene:
    """A cena nova de uma divisão: a mesma imagem (sem custo). Os planos dela quem põe é o `_Recut` (o vídeo real
    continua de onde estava)."""
    kind = scene.kind
    if kind in DATA_KINDS:  # os dados ficam na primeira parte (como no "dividir" da aba Cenas)
        kind = "image" if scene.visual.reuse_of or scene.visual.prompt or scene.visual.media else "text"
    elif kind == "video":
        kind = "image"  # o vídeo IA é pago e por cena: a segunda metade mostra a imagem dele
    media = scene.visual.media
    if media is not None and media.video:
        visual = Visual(type=scene.visual.type, prompt=scene.visual.prompt, seed=scene.visual.seed + 7919,
                        media=media.model_copy(deep=True))
    else:
        visual = _split_visual(doc, scene, "")
    return Scene(segment_id=scene.segment_id, part=scene.part + 1, kind=kind, visual=visual,
                 look=scene.look.model_copy(deep=True), transition_in="cut",
                 focus=_next_focus(scene.focus) if visual.reuse_of else None,
                 overlay_text=dict(scene.overlay_text) if kind in CARD_KINDS else {},
                 number=scene.number if kind == "count" else None)


def split_at(doc: ProjectDoc, cuts: Cuts, scene_id: str, word: int, fps: int, pool: Pool | None = None) -> EditResult:
    """Divide a cena na palavra `word` (índice no trecho), que passa a abrir a cena nova. A cena nova mostra a mesma
    imagem (o vídeo continua) e leva os planos e os efeitos que já estavam depois do corte."""
    new, old = _start(doc, cuts)
    k = cuts.index(scene_id)
    scene = _scene(new, scene_id)
    a, b = cuts.ranges[k]
    if not a < word < b:
        raise OpError("O corte precisa cair entre duas palavras da mesma cena.")
    ranges = [*cuts.ranges[:k], (a, word), (word, b), *cuts.ranges[k + 1 :]]
    recut = _Recut(cuts, ranges, fps, new.primary_language, pool)
    created = _second_half(new, scene)
    for other in new.scenes_of(scene.segment_id):
        if other.part > scene.part:
            other.part += 1
    new.scenes.append(created)
    renumber_parts(new, scene.segment_id)
    sources = {sid: j for j, sid in enumerate(cuts.scene_ids)} | {created.id: k}
    pictures = {sid: {j} for j, sid in enumerate(cuts.scene_ids)} | {created.id: {k}}
    result = EditResult(new, created.id)
    recut.settle(new, sources, pictures, old, result)
    return _done(result)


def remove_cut(doc: ProjectDoc, cuts: Cuts, scene_id: str, fps: int, pool: Pool | None = None, *,
               keep: str | None = None) -> EditResult:
    """Apaga a cena da timeline: a vizinha cobre a fala dela (a anterior do mesmo trecho; sem ela, a seguinte). `keep`:
    a vizinha que fica. Os efeitos presos à fala vão junto; os que apontavam para a imagem apagada saem."""
    new, old = _start(doc, cuts)
    k = cuts.index(scene_id)
    _scene(new, scene_id)
    if len(cuts.scene_ids) < 2:
        raise OpError("Esta é a única cena deste trecho da fala: não há vizinha para cobrir.")
    if keep is None:
        keep = cuts.scene_ids[k - 1] if k > 0 else cuts.scene_ids[1]
    n = cuts.index(keep)
    if abs(n - k) != 1:
        raise OpError("Só a cena vizinha pode cobrir a fala da cena apagada.")
    _scene(new, keep)
    lo, hi = min(k, n), max(k, n)
    ranges = [*cuts.ranges[:lo], (cuts.ranges[lo][0], cuts.ranges[hi][1]), *cuts.ranges[hi + 1 :]]
    _remove_scenes(new, {scene_id})
    renumber_parts(new, cuts.segment_id)
    others = {sid: j for j, sid in enumerate(cuts.scene_ids) if sid != scene_id}
    result = EditResult(new, keep)
    _Recut(cuts, ranges, fps, new.primary_language, pool).settle(
        new, others, {sid: {j} for sid, j in others.items()}, old, result)
    return _done(result)


def _fx(scene: Scene, index: int) -> FxEvent:
    if not 0 <= index < len(scene.fx):
        raise OpError("efeito não encontrado")
    return scene.fx[index]


def companion(scene: Scene, index: int) -> int | None:
    """O som que entrou junto com o efeito: um evento `sfx` na mesma palavra, posto por causa dele (`purpose`: "gag" no
    meme e na piada, o próprio tipo nos outros). Anda e some com o efeito: sem isso, apagar o meme deixava o som dele."""
    event = scene.fx[index]
    if event.type == "sfx":
        return None
    purpose = "gag" if event.type in ("meme", "freeze") else event.type
    return next((i for i, e in enumerate(scene.fx) if e.type == "sfx" and not e.off and e.at == event.at
                 and e.params.get("purpose") == purpose), None)


def _mine(event: FxEvent, **update: object) -> FxEvent:
    """O evento mudado, agora do usuário (o "Reeditar" não mexe mais nele)."""
    return FxEvent.model_validate({**event.model_dump(), **update, "origin": "user"})


def move_fx(doc: ProjectDoc, scene_id: str, index: int, to_scene_id: str, at: str) -> EditResult:
    """Leva o evento `index` da cena (e o som que veio com ele) para o gatilho `at`, na mesma cena ou em outra."""
    new = doc.model_copy(deep=True)
    scene, target = _scene(new, scene_id), _scene(new, to_scene_id)
    event = _fx(scene, index)
    if target is not scene and event.type in PICTURE_FX:
        raise OpError("Este efeito aponta para a imagem desta cena: não dá para levar para outra.")
    both = [i for i in (index, companion(scene, index)) if i is not None]
    if target is scene:
        scene.fx = [_mine(e, at=at) if i in both else e for i, e in enumerate(scene.fx)]
        return _done(EditResult(new, to_scene_id, fx=index))
    moved = [_mine(scene.fx[i], at=at) for i in both]
    scene.fx = [e for i, e in enumerate(scene.fx) if i not in both]
    target.fx = [*target.fx, *moved]
    return _done(EditResult(new, to_scene_id, fx=len(target.fx) - len(moved)))


def change_fx(doc: ProjectDoc, scene_id: str, index: int, *, at: str | None = None, dur_ms: int | None = None,
              params: dict[str, object] | None = None, locked: bool | None = None) -> EditResult:
    """Muda um evento: gatilho, duração, trava e parâmetros (None apaga o parâmetro). O som que veio com ele acompanha o
    gatilho e a trava."""
    new = doc.model_copy(deep=True)
    scene = _scene(new, scene_id)
    event = _fx(scene, index)
    pair = companion(scene, index)
    update: dict[str, object] = {}
    if at is not None:
        update["at"] = at
    if locked is not None:
        update["locked"] = locked
    if pair is not None and update:
        scene.fx[pair] = _mine(scene.fx[pair], **update)
    if dur_ms is not None:
        update["dur_ms"] = dur_ms
    if params:
        update["params"] = {k: v for k, v in {**event.params, **params}.items() if v is not None}
    scene.fx[index] = _mine(event, **update)
    return _done(EditResult(new, scene_id, fx=index))


def remove_fx(doc: ProjectDoc, scene_id: str, index: int) -> EditResult:
    """Apaga um evento e o som que veio com ele. O do planejador fica apagado no documento (`off`), para o "Reeditar" não
    pôr outro igual no lugar; o do usuário sai de vez."""
    new = doc.model_copy(deep=True)
    scene = _scene(new, scene_id)
    _fx(scene, index)
    gone = {i for i in (index, companion(scene, index)) if i is not None}
    kept: list[FxEvent] = []
    for i, event in enumerate(scene.fx):
        if i not in gone:
            kept.append(event)
        elif event.origin != "user":
            kept.append(_mine(event, params={**event.params, "off": True}))
    scene.fx = kept
    return _done(EditResult(new, scene_id))


def add_fx(doc: ProjectDoc, scene_id: str, events: list[FxEvent], limit: int) -> EditResult:
    """Põe eventos novos na cena (o primeiro é o que a tela seleciona)."""
    new = doc.model_copy(deep=True)
    scene = _scene(new, scene_id)
    if sum(not e.off for e in scene.fx) + len(events) > limit:
        raise OpError("A cena já tem efeitos demais.")
    at = len(scene.fx)
    scene.fx = [*scene.fx, *events]
    return _done(EditResult(new, scene_id, fx=at))


def _release_picture(doc: ProjectDoc, scene: Scene) -> None:
    """Solta as cenas que mostram a imagem desta: elas continuam como estão quando o material dela troca (a primeira
    herda o visual, com a mesma chave de cache; as outras passam a apontar para ela)."""
    root = doc.reuse_root(scene)
    users = [s for s in doc.ordered_scenes() if s.id != scene.id and s.visual.reuse_of == scene.id]
    shown = [s for s in users if s.visual.media is None]
    if not users:
        return
    if root is not None and root.id != scene.id:  # ela mesma só mostrava a de outra: apontam direto para a dona
        for other in users:
            other.visual.reuse_of = root.id
        return
    heir = (shown or users)[0]
    own = heir.visual.media
    heir.visual = scene.visual.model_copy(deep=True)
    if own is not None:  # a mídia da herdeira continua valendo; o visual herdado é a reserva dela
        heir.visual.media = own
    for other in users:
        if other is not heir:
            other.visual.reuse_of = heir.id


def set_material(doc: ProjectDoc, scene_id: str, media: MediaRef | None, *, background: bool = False,
                 shot: int | None = None) -> EditResult:
    """Troca o que a cena mostra (None: tira a mídia, e volta a imagem que estava de reserva). No cartão, `background`
    mantém o cartão com a mídia atrás; sem ele, a cena vira imagem (os textos ficam guardados). `shot`: troca só esse
    plano.

    Os efeitos presos à fala ficam (texto, meme, som, zoom). Saem os que apontavam para a imagem de antes e os planos
    que a recortavam, menos os travados. As outras cenas que mostravam a mesma imagem continuam com ela."""
    new = doc.model_copy(deep=True)
    scene = _scene(new, scene_id)
    result = EditResult(new, scene_id)
    if shot is not None:
        if media is None or not 0 <= shot < len(scene.shots):
            raise OpError("plano não encontrado")
        old = scene.shots[shot]
        scene.shots[shot] = SubShot(at=old.at, source="media", media=media, hold=media.hold, locked=old.locked,
                                    origin="user")
        return _done(result)
    if media is None and scene.visual.media is None:
        raise OpError("A cena não tem mídia para tirar.")
    _release_picture(new, scene)
    scene.visual.media = media
    if media is not None and not background and (scene.kind in CARD_KINDS or scene.kind == "video"):
        scene.kind = "image"
    scene.shots = [s for s in scene.shots if s.locked]
    if scene.shots and scene.shots[0].at is not None:
        scene.shots.insert(0, SubShot(origin="user"))
    kept = []
    for event in scene.fx:
        if event.type in PICTURE_FX and not event.locked:
            if not event.off:
                result.dropped.append(event.type)
            continue
        kept.append(event)
    scene.fx = kept
    return _done(result)


def set_texts(doc: ProjectDoc, scene_id: str, patch: dict[str, str | None], lang: str) -> EditResult:
    """Muda os textos da tela da cena: `headline` (faixa do topo), `stamp` (carimbo), `value` e `label` (número e
    rótulo do cartão), `source` (fonte) e `overlay` (o texto grande da cena). Texto vazio tira o elemento."""
    new = doc.model_copy(deep=True)
    scene = _scene(new, scene_id)
    card = scene.card.model_copy(deep=True) if scene.card is not None else SceneCard()
    for key, raw in patch.items():
        if key not in TEXT_MAX:
            raise OpError(f"texto desconhecido: {key}")
        text = " ".join(str(raw or "").split())[: TEXT_MAX[key]].strip()
        if key == "source":
            card.source = text or None
            continue
        texts = scene.overlay_text if key == "overlay" else getattr(card, key)
        if text:
            texts[lang] = text
        else:
            texts.pop(lang, None)
    if scene.card is not None or card != SceneCard():
        scene.card = card
    return _done(EditResult(new, scene_id))
