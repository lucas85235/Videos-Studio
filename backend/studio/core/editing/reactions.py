"""Figurinhas de reação (ADR 0004 §3.8): as emoções do pacote de figurinhas e as pistas da fala que chamam cada uma.

Vocabulário único de três lados:

- o gerador do pacote (`media/meme_stickers.py`) etiqueta cada figurinha com as `tags` da emoção (mais
  `STICKER_TAG`, e `GENERIC_TAG` nas emoções genéricas);
- o planejador (`workers/pipeline/edit_plan.py`) acha a emoção da batida pelas pistas (`find_cue`) e pede a figurinha
  pela etiqueta (`meme_library.pick`);
- o humor do estilo diz quais emoções cabem (`palette`): `none` com cota de meme escrita só aceita as sóbrias
  (`SOBER`: pensando, desconfiado, surpreso, medo), nunca riso nem festa; no estilo calmo (`intensity` até 1), só
  pensando (`CALM`).

Pista é palavra da emoção na fala ("inacreditável", "medo", "será que", "kkk"), sem negação logo antes ("sem medo",
"nada estranho"); sem palavra, a pontuação da frase ("?" pede pensando, "!" pede surpreso), mais fraca; sem as duas,
o papel da batida (`ROLE_REACTIONS`: revelação pede surpreso, tensão pede desconfiado), a mais fraca. Puro (sem
banco nem arquivos).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from studio.core.project.presenter import word_key

STICKER_TAG = "figurinha"
"""Etiqueta do PNG que já tem a cara de figurinha (contorno branco e sombra no arquivo): o renderer não põe outro
contorno (`params.baked`)."""
GENERIC_TAG = "reacao"
"""Etiqueta das reações genéricas (surpreso, pensando, desconfiado): a piada que pede meme sem emoção achada."""
STICKER_SFX = "pop"
"""Som da figurinha que pula na tela (efeito procedural da biblioteca embutida)."""


@dataclass(frozen=True)
class Reaction:
    id: str
    label: str
    tags: tuple[str, ...]
    """Etiquetas da figurinha (forma de `slug`): a emoção, sinônimos, as dos templates "meme sem meme" e as emoções
    das poses do avatar que dizem o mesmo."""
    cues: tuple[str, ...]
    """Pistas na fala, já sem acento e em minúsculas: palavra inteira, prefixo ("assust*") ou expressão ("meu deus")."""
    generic: bool = False


REACTIONS: tuple[Reaction, ...] = (
    # A ordem é a prioridade da pista: a emoção específica ganha da genérica ("que medo, será que...?" é medo).
    Reaction("medo", "com medo", ("medo", "assustado", "susto", "terror", "tensao", "drama", "nervoso", "apavorado"), (
        "medo", "medos", "assust*", "susto*", "terror*", "aterroriz*", "pavor*", "apavor*", "sinistr*", "macabr*",
        "arrepi*", "assombrad*", "assombrac*", "fantasma*", "perigo", "perigos*", "panico", "horripil*", "scary",
        "creepy", "afraid", "fear*", "frighten*", "terrif*", "haunted", "miedo", "aterrador*")),
    Reaction("triste", "triste / chorando", ("triste", "tristeza", "chorando", "choro", "decepcao", "decepcionado",
                                             "pena"), (
        "triste*", "tristeza*", "chor*", "lagrim*", "saudade*", "decepc*", "fracass*", "faliu", "falencia", "falid*",
        "infeliz*", "coitad*", "perdeu tudo", "sad", "sadly", "cry*", "tears", "heartbreak*", "llor*")),
    Reaction("bravo", "bravo", ("bravo", "raiva", "irritado", "revolta", "indignado", "absurdo"), (
        "raiva", "irrit*", "revolt*", "absurd*", "indign*", "injust*", "furios*", "odeio", "odio", "abuso*",
        "abusiv*", "palhacada", "vergonhos*", "inaceitavel", "angry", "outrag*", "furious", "rabia", "enfad*")),
    Reaction("tedio", "sono / tédio", ("tedio", "sono", "entediado", "chato", "cansado", "preguica", "demora"), (
        "tedio*", "entedi*", "chato", "chata", "chatice", "sono", "sonolent*", "bocej*", "cansad*", "cansativ*",
        "preguic*", "demor*", "eternidade", "boring", "bored", "sleepy", "yawn*", "aburrid*")),
    Reaction("comemorando", "comemorando", ("comemorando", "comemoracao", "feliz", "alegria", "vitoria", "festa",
                                            "oba"), (
        "finalmente", "comemor*", "celebr*", "vitori*", "venceu", "venceram", "vencedor*", "ganhou", "ganharam",
        "conseguiu", "conseguiram", "conseguimos", "sucesso", "recorde*", "oba", "aprovad*", "conquist*", "parabens",
        "finally", "victory", "won", "por fin")),
    Reaction("rindo", "rindo", ("rindo", "risada", "engracado", "piada", "kkk", "zoeira", "comico"), (
        "piada*", "engracad*", "risada*", "rir", "riu", "rindo", "kkk*", "haha*", "hilari*", "zoeira", "zoar",
        "comico", "comica", "palhaco", "funny", "lol", "joke*", "laugh*", "chiste*")),
    Reaction("desconfiado", "desconfiado / olhar de lado", ("desconfiado", "suspeito", "suspeita", "olhar-de-lado",
                                                            "ironia", "sei-nao", "hmm"), (
        "suspeit*", "desconfi*", "estranh*", "esquisit*", "mentir*", "mentira*", "mentiu", "fake", "falso", "falsa",
        "falsos", "falsas", "boato*", "duvidos*", "sei nao", "sera mesmo", "pegadinha*", "armadilha*", "suspicious",
        "sketchy", "weird", "fishy", "sospech*"), generic=True),
    Reaction("confuso", "confuso (\"Huh?\")", ("confuso", "huh", "ue", "hein", "sem-entender", "aparte"), (
        "confus*", "ue", "hein", "huh", "nao entendi", "nao entendeu", "nao faz sentido", "sem sentido", "nada a ver",
        "what", "confused"), generic=True),
    Reaction("pensando", "pensando", ("pensando", "pensativo", "duvida", "pergunta", "curioso", "pera", "comentario"), (
        "sera que", "duvida", "duvidas", "pergunt*", "misteri*", "enigma*", "intrig*", "hmm*", "talvez", "pensa",
        "pensar", "pensou", "pense", "why", "wonder*", "puzzl*", "mystery", "mysterious", "quizas", "quiza"),
        generic=True),
    Reaction("surpreso", "surpreso / chocado", ("surpreso", "surpresa", "chocado", "choque", "espanto", "uau",
                                                "reveal", "inacreditavel"), (
        "chocant*", "chocad*", "chocou", "choque", "inacredit*", "surpre*", "impression*", "incrive*", "uau",
        "caramba", "meu deus", "como assim", "nao acredit*", "bizarr*", "espant*", "insano", "insana", "loucura",
        "wow", "shock*", "unbeliev*", "insane", "incredible", "amazing", "increibl*", "sorprend*"), generic=True),
)
REACTION_IDS: tuple[str, ...] = tuple(r.id for r in REACTIONS)
SOBER: tuple[str, ...] = ("pensando", "desconfiado", "surpreso", "medo")
"""As reações que cabem em estilo sem humor (mistério, terror): nada de riso, festa, choro nem raiva."""
CALM: tuple[str, ...] = ("pensando",)
"""A do estilo sem humor e calmo (`intensity` até 1, o contemplativo): só o gato pensando."""
QUESTION, EXCLAIM = "pensando", "surpreso"
"""A reação da pista de pontuação: a pergunta pede quem pensa; a exclamação, quem se espanta."""
WORD_CUE, PUNCT_CUE, ROLE_CUE = 2.0, 1.0, 0.8
"""Força da pista: palavra da emoção na fala > pontuação > papel da batida."""
ROLE_REACTIONS: dict[str, tuple[str, ...]] = {
    "reveal": ("surpreso",),
    "tension": ("desconfiado", "pensando"),
    "aside": ("desconfiado", "pensando"),
    "joke": ("rindo", "surpreso"),
}
"""A reação pelo papel da batida (`BeatMark.role`), quando a fala não tem pista: a narração factual quase nunca diz
a emoção ("é a França"), mas a revelação pede o gato surpreso e a tensão, o desconfiado. A primeira da tupla que o
estilo aceita. O número sozinho não pede reação (no mistério ele é nome: "UVB-76")."""

_NEGATORS = frozenset({"sem", "nao", "nem", "nunca", "nenhum", "nenhuma", "ninguem", "nada", "zero", "not", "no",
                       "never", "without", "sin", "ni"})
_FILLERS = frozenset({"e", "foi", "era", "ta", "esta", "tem", "teve", "de", "do", "da", "o", "a", "um", "uma", "mais",
                      "muito", "tao", "is", "was", "the", "so", "very", "es", "fue", "muy"})
"""Palavras puladas entre a negação e a pista ("não é estranho", "sem nenhum medo"), até duas."""
_BY_ID = {r.id: r for r in REACTIONS}


def reaction(reaction_id: str | None) -> Reaction | None:
    return _BY_ID.get(reaction_id or "")


def palette(humor: str, intensity: int = 2) -> tuple[str, ...]:
    """As emoções que o humor do estilo aceita: `none` só as sóbrias (e, no estilo calmo, `intensity` até 1, só a
    de pensar); os outros, todas."""
    if humor == "none":
        return CALM if intensity <= 1 else SOBER
    return REACTION_IDS


@dataclass(frozen=True)
class Cue:
    reaction: str
    index: int
    """A palavra (posição em `words`) onde a reação cai: a última da pista, ou a que fecha a frase."""
    strength: float


def _parts(cue: str) -> tuple[tuple[str, bool], ...]:
    return tuple((p.rstrip("*"), p.endswith("*")) for p in cue.split())


_COMPILED = {r.id: tuple(_parts(c) for c in r.cues) for r in REACTIONS}


def _match(keys: Sequence[str], i: int, parts: tuple[tuple[str, bool], ...]) -> bool:
    if i + len(parts) > len(keys):
        return False
    for k, (stem, prefix) in enumerate(parts):
        key = keys[i + k]
        if not (key == stem or (prefix and len(key) > len(stem) and key.startswith(stem))):
            return False
    return True


def _negated(keys: Sequence[str], i: int) -> bool:
    j, skipped = i - 1, 0
    while j >= 0 and keys[j] in _FILLERS and skipped < 2:
        j, skipped = j - 1, skipped + 1
    return j >= 0 and keys[j] in _NEGATORS


def find_cue(words: Sequence[str], allowed: Iterable[str] | None = None) -> Cue | None:
    """A reação que a fala pede (`words`: as palavras como na legenda, com a pontuação): a primeira emoção de
    `REACTIONS` (na ordem de prioridade, só as de `allowed`; None: todas) com uma pista na fala sem negação logo antes;
    sem pista de palavra, a pergunta ("?": pensando) ou a exclamação ("!": surpreso). None: nada pede reação."""
    ok = set(REACTION_IDS if allowed is None else allowed)
    keys = [word_key(w) for w in words]
    for item in REACTIONS:
        if item.id not in ok:
            continue
        for i in range(len(keys)):
            for parts in _COMPILED[item.id]:
                if _match(keys, i, parts) and not _negated(keys, i):
                    return Cue(item.id, i + len(parts) - 1, WORD_CUE)
    for i, word in enumerate(words):
        tail = word.rstrip("\"'”’»)]} ")
        if tail.endswith("?") and QUESTION in ok:
            return Cue(QUESTION, i, PUNCT_CUE)
        if tail.endswith("!") and EXCLAIM in ok:
            return Cue(EXCLAIM, i, PUNCT_CUE)
    return None


def role_reaction(role: str, allowed: Iterable[str] | None = None) -> str | None:
    """A reação que o papel da batida pede (`ROLE_REACTIONS`), entre as de `allowed` (None: todas)."""
    ok = set(REACTION_IDS if allowed is None else allowed)
    return next((r for r in ROLE_REACTIONS.get(role, ()) if r in ok), None)


def sticker_tags(reaction_id: str) -> list[str]:
    """As etiquetas de uma figurinha da emoção: as dela, a de figurinha e, na genérica, a de reação genérica."""
    item = _BY_ID[reaction_id]
    return [*item.tags, STICKER_TAG, "gato", *([GENERIC_TAG] if item.generic else [])]
