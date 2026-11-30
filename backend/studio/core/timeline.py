"""Timeline: converte documento + estilo + narração em quadros, legendas e blocos de render.

Regras importantes (README §5.4 e §6.5):
- Cenas são contínuas; o tempo vem da narração real (palavras com timestamps).
- Escolhas aleatórias (câmera, transição) usam sementes por cena: mudar uma cena não mexe nas outras.
- Blocos de render são definidos pelo conteúdo (hash do ID da cena), então inserir/remover cenas
  só afeta blocos vizinhos, e mudanças de tempo em outros pontos não invalidam o bloco.
- Elementos que dependem do tempo global (barra de progresso, marca d'água) ficam fora dos blocos.
"""

from __future__ import annotations

import functools
import hashlib
import math
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from studio.core import edit_resolve, verdict
from studio.core.hashing import hash_obj, seed_from
from studio.core.numbers import (
    card_number,
    localize_periods,
    merge_number_words,
    notable_number_runs,
    number_runs,
)
from studio.core.project.document import (
    DATA_KINDS,
    MediaRef,
    Presenter,
    ProjectDoc,
    Scene,
    SceneLook,
    SubShot,
)
from studio.core.project.media_edit import scene_label
from studio.core.project.presenter import parse_at, resolve_pose, trigger_index
from studio.core.regions import region_codes, region_name
from studio.core.sources import (
    CARD_BACKDROP_KINDS,
    KNOWN_OUTLETS,
    REAL_TIERS,
    ai_weight,
    cites_source,
    is_social_post,
    is_presenter_stage,
    outlet_for_url,
    outlet_names,
    prov_of_item,
    prov_of_media,
    prov_of_scene,
    scene_claims_source,
    shows_search_page,
    title_keeps_source,
    visual_prov,
)
from studio.core.styles.library import pick_weighted
from studio.core.styles.schema import GRADE_PRESETS, EditGrammar, StyleSpec, grammar_for, treatment_pool
from studio.core.styles.visual import FOCUS_POINTS, pick, rotate_variant
from studio.core.text import normalize_token, span_ranges, split_word_indices
from studio.media.link_preview import _SEPARATORS as _HEADLINE_SEPARATORS
from studio.media.link_preview import clean_headline, site_label
from studio.providers.base import Word

if TYPE_CHECKING:
    from studio.core.project.pool import Pool, PoolItem

SENTENCE_END = (".", "!", "?", "…", ":", ";")
# Cartões que entram com o som de impacto (quando a cena não escolheu outro).
IMPACT_KINDS = ("title", "count", "stat", "compare", "chart")
REVEAL_SFX_KINDS = ("count", "stat", "compare", "chart")
"""Cartões cujo impacto no corte nunca sai pelo orçamento de SFX (a revelação do número)."""
# Cartões de dado: entram quando o número é dito ("reveal").
REVEAL_KINDS = ("stat", "compare")
# Cartões em painel: o carimbo e a fonte entram no painel, com o cartão (não é carimbo solto, nem tem som próprio).
PANEL_KINDS = ("stat", "compare", "chart")
# Cartão tipográfico (frase do apresentador, título, capítulo, contador): texto puro do vídeo, nunca leva "Fonte:" nem
# carimbo de veredito, nem sobre o fundo desfocado da captura da fonte (QA r4 do prj_gq4krrs11w: "O GOLPE / Então
# vamos ao golpe" com "Fonte: Canaltech", "que PC fica de fora," com CONFIRMADO e "Fonte: Windows Central").
TYPOGRAPHIC_KINDS = frozenset({"text", "title", "count"})
# A primeira linha da legenda do vídeo começa no quadro 0 quando a fala começa até este tempo (s): o primeiro quadro
# (o gancho no feed) nunca fica sem legenda.
FIRST_CAPTION_LEAD_S = 1.0
# Chave interna (sai antes de gravar a timeline): de que subplano da cena veio cada plano resolvido.
SHOT_OWNERS_KEY = "_shot_owners"
# Teto da gradação trocada pela direção de arte (a do estilo pode ser mais forte, a da direção não).
ART_GRADE_MAX = 0.45
SFX_FOR_TRANSITION = {
    "flash": "whoosh",
    "zoom_blur": "whoosh",
    "light_leak": "whoosh",
    "film_burn": "whoosh",
    "glitch": "glitch",
    "static_burst": "static",
}
# Quanto cada efeito começa antes do corte (s): o impacto bate no quadro do corte, o whoosh chega ao pico nele
# (o arquivo cresce por ~0,35 s) e o riser sobe até o corte. É o ponto forte de cada arquivo (`media.audio.SFX_HIT_S`,
# conferido nos testes); só a timeline adianta o efeito, a mixagem põe cada um no `start` que recebe.
SFX_LEAD = {"impact": 0.0, "whoosh": 0.35, "glitch": 0.0, "static": 0.05, "riser": 1.5}
SFX_LEAD_DEFAULT = 0.12
# Carimbo solto: entra depois de STAMP_DELAY quadros (o mesmo `delay` do Stamp no renderer) e pousa ~0,1 s depois.
STAMP_DELAY = 6
STAMP_LAND_S = 0.1
# O cartão de dado e o carimbo com número entram quando ele é dito, mas ficam na tela pelo menos isto.
REVEAL_MIN_VISIBLE_S = 1.2
STAMP_MIN_VISIBLE_S = 0.8
# Número dito até aqui depois do corte: o cartão entra no corte, parado (o SceneView do renderer usa a mesma janela).
REVEAL_POP_S = 0.3
# Composições do catálogo em que o carimbo muda de lugar (sem composição conhecida, fica no padrão: à direita).
# Plano de gente (rosto na altura de 0,2-0,45 da tela): com o sujeito no centro, o carimbo desce.
PERSON_SHOTS = frozenset({"medium", "close", "low_angle", "over_shoulder"})
# Câmera da foto real sem movimento escolhido: só movimentos suaves (a foto não é feita para pan nem soco de zoom).
# Com a camada de edição (ADR 0004) entram também o plano parado e o push-in reto; o projeto sem ela sorteia entre os
# três de sempre (`LEGACY_REAL_MOTIONS`), e a timeline dele não muda.
REAL_MOTIONS = ("ken_burns_in", "ken_burns_out", "drift", "static", "push")
LEGACY_REAL_MOTIONS = ("ken_burns_in", "ken_burns_out", "drift")
# Parallax 2.5D: precisa das camadas do mapa de profundidade; sem elas a cena usa o Ken Burns.
PARALLAX = "parallax"
PARALLAX_FALLBACK = "ken_burns_in"
# Tempo para ler a manchete do cartão de notícia: por palavra, mais a entrada do cartão (abaixo disso, aviso no build).
NEWS_READ_WORD_S = 0.3
NEWS_READ_BASE_S = 0.6
# Meses abreviados da data do cartão de notícia (idioma sem lista usa o inglês).
NEWS_MONTHS: dict[str, tuple[str, ...]] = {
    "pt": ("jan.", "fev.", "mar.", "abr.", "mai.", "jun.", "jul.", "ago.", "set.", "out.", "nov.", "dez."),
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "es": ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic"),
}


@dataclass
class NarrationClip:
    segment_id: str
    path: str
    """Caminho relativo ao diretório de dados."""
    duration: float
    words: list[Word]
    """Timestamps relativos ao início do clipe, um por palavra do roteiro."""


class TimelineError(ValueError):
    pass


def lead_in(style: StyleSpec) -> float:
    return 0.3 if style.format.type == "short" else 0.6


def tail_out(style: StyleSpec) -> float:
    return 0.7 if style.format.type == "short" else 1.5


END_SCREEN_S = 8.0
"""Tela final do vídeo longo (o YouTube aceita de 5 a 20 s de end screen): os dois vídeos sugeridos e o inscrever."""
END_SCREEN_BREATH_S = 0.5
"""Respiro entre a última palavra e a tela final; no vídeo com tela final ele substitui a cauda de `tail_out` (a
última cena parada, sem legenda, até o fim: o "quadro parado" do fechamento no QA r4)."""
END_SCREEN_MIN_S = 25.0
"""O YouTube só aceita tela final em vídeo de 25 s ou mais (conta a fala, sem a tela final)."""
END_SCREEN_SHOTS = 3
"""Planos (no máximo) do material em movimento por baixo da tela final."""
END_SCREEN_PROVS = ("official", "own", "free", "stock")
"""Material do tema que vai por baixo da tela final: o real (trailer, foto, vídeo próprio). Captura, meme, gráfico e
IA não (página de site, piada e ilustração parada não são "o assunto em movimento")."""
END_SCREEN_TEXT: dict[str, tuple[str, str]] = {
    "pt": ("Assista também", "Inscreva-se"),
    "en": ("Watch next", "Subscribe"),
    "es": ("Mira también", "Suscríbete"),
}
"""Chamado da tela final e rótulo do inscrever, pela língua do vídeo (sem a língua, o inglês)."""
END_SCREEN_MIN_ASPECT = 1.2
"""Imagem mais estreita que isto (pôster em pé) vira pilar com laterais desfocadas: fica fora da tela final."""


def normalize_words(words: list[Word], duration: float) -> list[Word]:
    """Mantém os tempos das palavras dentro do clipe.

    Alguns provedores (ex.: a voz do Windows) relatam posições além do fim real do áudio; sem isso, a
    última cena de um segmento poderia começar depois do segmento seguinte.
    """
    if not words:
        return []
    last = max(w.end for w in words)
    scale = duration / last if last > duration + 0.05 and last > 0 else 1.0
    out: list[Word] = []
    prev = 0.0
    for w in words:
        start = min(max(0.0, w.start * scale), duration)
        start = max(start, prev)
        end = min(max(start, w.end * scale), duration)
        out.append(Word(w.text, start, end))
        prev = start
    return out


# --- legendas ---------------------------------------------------------------------------------

# Palavras que não fecham linha de legenda (artigo, preposição, conjunção, pronome, auxiliar), já normalizadas
# como `normalize_token` (minúsculas, sem acento: "é" vira "e", "à" vira "a"). Idioma sem lista: só o tempo na
# tela, a vírgula e o equilíbrio decidem.
FUNCTION_WORDS: dict[str, frozenset[str]] = {
    "pt": frozenset({
        "a", "o", "as", "os", "ao", "aos", "um", "uma", "uns", "umas", "de", "da", "do", "das", "dos", "em", "no",
        "na", "nos", "nas", "num", "numa", "naquele", "naquela", "nesse", "nessa", "neste", "nesta", "pelo", "pela",
        "pelos", "pelas", "por", "para", "pra", "com", "sem", "sob", "sobre", "entre", "ate", "desde", "contra", "e",
        "ou", "mas", "nem", "que", "se", "como", "quando", "onde", "porque", "cujo", "cuja", "ele", "ela", "eles",
        "elas", "eu", "voce", "lhe", "me", "te", "seu", "sua", "seus", "suas", "meu", "minha", "nosso", "nossa",
        "esse", "essa", "este", "esta", "aquele", "aquela", "nao", "ja", "tao", "quase",
    }),
    "en": frozenset({
        "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with", "from", "into", "onto", "and", "or",
        "but", "nor", "as", "if", "that", "than", "so", "its", "his", "their", "our", "your", "my", "is", "are",
        "was", "were", "be", "been", "has", "have", "had", "will", "would", "can", "could", "should", "not", "very",
        "who", "which", "whose", "where", "when", "these", "those", "i", "we", "they", "he", "she",
    }),
    "es": frozenset({
        "a", "al", "el", "la", "los", "las", "lo", "un", "una", "unos", "unas", "de", "del", "en", "con", "por",
        "para", "sin", "sobre", "entre", "hasta", "desde", "y", "e", "o", "u", "ni", "pero", "que", "se", "su",
        "sus", "mi", "mis", "tu", "tus", "es", "son", "fue", "muy", "no", "ya", "como", "cuando", "donde", "porque",
        "le", "les", "me", "te", "nos",
    }),
}  # fmt: skip
# Escalas e unidades que não abrem linha: são o fim de um número ("ninety | million"). No pt os números por
# extenso já são reconhecidos inteiros (`number_runs`); "mil" abre linha ("mil pessoas").
NO_LINE_START: dict[str, frozenset[str]] = {
    "pt": frozenset({"milhao", "milhoes", "bilhao", "bilhoes", "trilhao", "trilhoes", "cento"}),
    "en": frozenset({"hundred", "thousand", "million", "millions", "billion", "billions", "trillion", "percent"}),
    "es": frozenset({"millon", "millones", "billon", "billones", "ciento"}),
}  # fmt: skip
# Linha que fica menos que isto na tela pisca (o "pop" de entrada nem termina).
CAPTION_MIN_S = 0.6
# Rede de segurança depois da divisão: linha abaixo disto entra na vizinha, se couber.
CAPTION_MERGE_S = 0.5
# Linha curta (em maiúsculas) pode ter uma palavra a mais que `max_words_per_line`: "EM MAIO DE 2025,".
CAPTION_EXTRA_CHARS = 18
# Na rede de segurança, a linha que piscaria pode juntar com a vizinha da mesma frase até este tamanho.
CAPTION_FLASH_CHARS = 24
# Pontuação que o renderer tira do fim da linha (karaokê): não conta no tamanho.
_TRAILING_PUNCT = ".,;:!?…\"“”"
# Pesos da divisão (custo de cada linha; vence a divisão de menor custo total).
_LINE_COST = 1.0
_FUNCTION_END = 5.0
_DANGLING = 1.0
_NUMBER_SPLIT = 5.0
_SHORT_LINE = 4.0
_COMMA_BONUS = 2.0
_NEW_PHRASE_BONUS = 1.0
_CLOSERS = "\"'”’»)]}"


def _function_words(lang: str) -> frozenset[str]:
    return FUNCTION_WORDS.get(lang.lower()[:2], frozenset())


def _number_breaks(texts: list[str], lang: str) -> set[int]:
    """Quebras (índice da primeira palavra da linha seguinte) que cortariam um número no meio ("dois mil | e
    treze", "90 | million")."""
    keys = NO_LINE_START.get(lang.lower()[:2], frozenset())
    out = {j for i0, i1, _ in number_runs(texts, lang) for j in range(i0 + 1, i1)}
    out |= {j for j in range(1, len(texts)) if normalize_token(texts[j]) in keys}
    return out


def _line_fits(texts: list[str], max_words: int, max_chars: int = CAPTION_EXTRA_CHARS) -> bool:
    """Cabe numa linha: até `max_words` palavras, ou uma a mais quando a linha inteira é curta (até `max_chars`
    caracteres em maiúsculas, sem a pontuação do fim, que o renderer tira: "DE TODOS OS TEMPOS?" conta 18)."""
    if len(texts) <= max(1, max_words):
        return True
    chars = len(" ".join(texts).upper().rstrip(_TRAILING_PUNCT))
    return len(texts) == max(1, max_words) + 1 and chars <= max_chars


def _ends_phrase(text: str) -> bool:
    return text.rstrip(_CLOSERS).endswith((",", "—", "–"))


def _split_sentence(sentence: list[Word], max_words: int, lang: str, end: float = math.inf) -> list[list[Word]]:
    """Divide uma frase em linhas por programação dinâmica (menor custo total).

    Custos de cada linha: +1 por linha; +5 se termina em palavra funcional ("de", "que", "a") ou corta um número
    no meio; +1 se termina no meio de um sintagma ("da era | moderna"); +4 se fica menos de CAPTION_MIN_S na
    tela; −2 se termina em vírgula ou travessão; −1 se a próxima começa em palavra funcional (sintagma novo);
    e um termo de equilíbrio (desvio do tamanho médio em caracteres, ao quadrado). A última linha fica até 0,25 s
    depois da última palavra, ou até o fim da cena (`end`, em segundos), se vier antes.
    """
    n = len(sentence)
    if n <= 1:
        return [sentence] if sentence else []
    fn = _function_words(lang)
    texts = [w.text for w in sentence]
    keys = [normalize_token(t) for t in texts]
    number_breaks = _number_breaks(texts, lang)
    ideal = max(1, math.ceil(n / max(1, max_words)))
    target = max(1.0, (sum(len(t) for t in texts) + n - 1) / ideal)

    def cost(i: int, j: int) -> float:
        if not _line_fits(texts[i:j], max_words):
            return math.inf
        c = _LINE_COST
        if j < n:
            if _ends_phrase(texts[j - 1]):
                c -= _COMMA_BONUS
            elif keys[j - 1] in fn:
                c += _FUNCTION_END
            elif j - i >= 2 and keys[j - 2] in fn and keys[j] not in fn:
                c += _DANGLING
            if keys[j] in fn:
                c -= _NEW_PHRASE_BONUS
            if j in number_breaks:
                c += _NUMBER_SPLIT
            shown = sentence[j].start - sentence[i].start
        else:
            shown = min(sentence[-1].end + 0.25, end) - sentence[i].start
        if shown < CAPTION_MIN_S:
            c += _SHORT_LINE
        chars = len(" ".join(texts[i:j]))
        return c + ((chars - target) / target) ** 2

    best = [0.0] + [math.inf] * n
    back = [0] * (n + 1)
    for j in range(1, n + 1):
        for i in range(max(0, j - max(1, max_words) - 1), j):
            total = best[i] + cost(i, j)
            if total < best[j]:
                best[j], back[j] = total, i
    cuts: list[tuple[int, int]] = []
    j = n
    while j > 0:
        cuts.append((back[j], j))
        j = back[j]
    return [sentence[a:b] for a, b in reversed(cuts)]


def _shown(line: list[Word], nxt: list[Word] | None, end: float) -> float:
    """Quanto a linha fica na tela: até a próxima começar; a última, até 0,25 s depois da última palavra (sem
    passar do fim da cena, `end`)."""
    return (nxt[0].start if nxt else min(line[-1].end + 0.25, end)) - line[0].start


def _merge_flashes(lines: list[list[Word]], max_words: int, end: float = math.inf,
                   lang: str = "pt-BR") -> list[list[Word]]:
    """Rede de segurança: linha que ainda fica menos de CAPTION_MERGE_S na tela some. Em ordem de preferência:

    1. junta com a vizinha da mesma frase: no tamanho normal ou, para não piscar, com a palavra a mais até
       CAPTION_FLASH_CHARS caracteres ("FOI AINDA | MAIS VISTO." → "FOI AINDA MAIS VISTO."); de preferência a menor;
    2. pega uma palavra da vizinha da mesma frase ("A PRIMEIRA PROTAGONISTA | MULHER" → "A PRIMEIRA | PROTAGONISTA
       MULHER"), sem a linha da frente terminar em palavra funcional nem partir número, e sem nenhuma das duas piscar;
    3. por último, junta com a vizinha de outra frase, no tamanho normal (o fim da frase fica no meio da linha).

    Só dentro da cena: as linhas são montadas por cena, e a última fica até o fim da cena (`end`), se vier antes."""
    out = [list(line) for line in lines if line]
    fn = _function_words(lang)
    i = 0
    while i < len(out) and len(out) > 1:
        if _shown(out[i], out[i + 1] if i + 1 < len(out) else None, end) >= CAPTION_MERGE_S:
            i += 1
            continue
        options: list[tuple[int, int, int, list[list[Word]]]] = []  # (preferência, tamanho da vizinha, índice, linhas)
        for k in (i - 1, i + 1):
            if not 0 <= k < len(out):
                continue
            low = min(i, k)
            left, right = out[low], out[low + 1]
            pair = left + right
            texts = [w.text for w in pair]
            if left[-1].text.rstrip(_CLOSERS).endswith(SENTENCE_END):
                if _line_fits(texts, max_words):
                    options.append((3, len(out[k]), k, [pair]))
                continue
            if _line_fits(texts, max_words):
                options.append((0, len(out[k]), k, [pair]))
            elif _line_fits(texts, max_words, CAPTION_FLASH_CHARS):
                options.append((1, len(out[k]), k, [pair]))
            if len(out[k]) < 2:
                continue
            cut = len(left) + 1 if k > i else len(left) - 1  # a palavra da vizinha passa para a linha que pisca
            head, tail = pair[:cut], pair[cut:]
            follow = out[low + 2] if low + 2 < len(out) else None
            if (
                _line_fits([w.text for w in (head if k > i else tail)], max_words, CAPTION_FLASH_CHARS)
                and normalize_token(head[-1].text) not in fn
                and cut not in _number_breaks(texts, lang)
                and _shown(head, tail, end) >= CAPTION_MERGE_S
                and _shown(tail, follow, end) >= CAPTION_MERGE_S
            ):
                options.append((2, len(out[k]), k, [head, tail]))
        if not options:
            i += 1
            continue
        _, _, k, replacement = min(options, key=lambda o: (o[0], o[1], o[2]))
        low = min(i, k)
        out[low : low + 2] = replacement
        i = low
    return out


def _caption_lines(words: list[Word], max_words: int, mode: str, lang: str = "pt-BR",
                   end: float = math.inf) -> list[list[Word]]:
    """Linhas de legenda dentro de uma cena: quebra no fim das frases e, dentro delas, pela divisão de menor
    custo (`_split_sentence`); depois junta as linhas que ainda piscariam. `end`: fim da cena em segundos (a
    última linha só fica até ele, mesmo quando a frase continua na cena seguinte)."""
    if mode == "word":
        return [[w] for w in words]
    sentences: list[list[Word]] = []
    current: list[Word] = []
    for w in words:
        current.append(w)
        if w.text.rstrip(_CLOSERS).endswith(SENTENCE_END):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    lines: list[list[Word]] = []
    for sentence in sentences:
        lines.extend(_split_sentence(sentence, max_words, lang, end))
    return _merge_flashes(lines, max_words, end, lang)


def digit_captions(doc: ProjectDoc) -> bool:
    """Legenda e texto cinético com algarismos ('dois mil e treze' → '2013')?

    Só nos documentos do storyboard novo (com direção de arte ou cortes por `span`): os antigos continuam
    com a legenda de antes, e os blocos já renderizados não mudam (nem quando a Timeline grava os cortes deles:
    `captions_digits`).
    """
    return doc.art is not None or (doc.captions_digits is not False and any(s.span is not None for s in doc.scenes))


def scene_word_ranges(scenes: list[Scene], words: list[Word]) -> list[tuple[int, int]]:
    """Faixas [início, fim) das palavras de cada cena: pelos spans do storyboard quando todas as cenas têm
    (proporcionais se a contagem não bate, ex.: tradução), senão a divisão equilibrada antiga."""
    spans = [s.span for s in scenes]
    if spans and all(span is not None for span in spans):
        return span_ranges([int(span) for span in spans], len(words))  # type: ignore[arg-type]
    return split_word_indices(len(words), len(scenes), [w.text for w in words])


CUT_LEAD_S = 0.05
"""Quanto antes da primeira palavra da cena o corte cai."""


def scene_bounds(ranges: list[tuple[int, int]], words: list[Word], begin: float, end: float, fps: int) -> list[float]:
    """Onde cada cena de um trecho começa (s no vídeo), mais o fim da última: `len(ranges) + 1` instantes. O corte cai
    `CUT_LEAD_S` antes da primeira palavra da cena; a primeira começa com o trecho (`begin`) e a última vai até o fim
    dele (`end`). Cena sem palavra divide o que sobra por igual."""
    n_scenes = len(ranges)
    min_step = 1.5 / fps
    bounds: list[float] = [begin]
    for k in range(1, n_scenes):
        a = ranges[k][0]
        if a < len(words):
            candidate = words[a].start - CUT_LEAD_S
        else:
            candidate = bounds[-1] + (end - bounds[-1]) / (n_scenes - k + 1)
        low = bounds[-1] + min_step
        high = end - (n_scenes - k) * min_step
        bounds.append(max(low, min(candidate, high)) if high >= low else low)
    bounds.append(end)
    return bounds


def _same_number(a: float, b: float) -> bool:
    return abs(a - b) <= 0.05 * max(abs(a), abs(b)) if a or b else True


def _spoken_number(words: list[Word], lang: str, targets: list[float], *, fallback: bool) -> Word | None:
    """Palavra em que começa o número dito que vale um dos `targets` (o do cartão); sem ele e com `fallback`,
    o primeiro número que vale cartão ("dois adiamentos" só conta quando bate com o valor)."""
    tokens = [w.text for w in words]
    for i0, _i1, value in number_runs(tokens, lang):
        if any(_same_number(float(value), t) for t in targets):
            return words[i0]
    if fallback:
        notable = notable_number_runs(tokens, lang)
        if notable:
            return words[notable[0][0]]
    return None


def _card_targets(scene: Scene, card: dict[str, Any], lang: str) -> list[float]:
    texts = [card.get("value")] if scene.kind == "stat" else [item.get("value") for item in card.get("items", [])]
    values = [v for v in (card_number(t or "", lang) for t in texts) if v is not None]
    if scene.kind == "stat" and not values and scene.number is not None:
        values.append(float(scene.number))
    return values


def _spoken_timing(
    resolved: dict[str, Any],
    scene: Scene,
    words: list[Word],
    lang: str,
    f0: int,
    frame: Callable[[float], int],
    fps: int,
    *,
    bare_at_cut: bool = False,
) -> None:
    """Quando o número é dito (quadro relativo à cena), só nas cenas que têm o que esperar.

    - `reveal` (stat/compare): o cartão entra quando o número do cartão é dito, não no corte.
    - `card.stamp_from`: carimbo com número ("2013") entra quando o número é dito, não 6 quadros depois do corte.
    Os números vêm das palavras da narração antes de virar algarismo ("dois" de "dois adiamentos" também
    conta quando bate com o cartão). Sem número dito, a chave não aparece (e o renderer faz como antes).
    `bare_at_cut` (camada de edição): o cartão de dado sem fundo para ler (`bare_data_card`) entra no corte com o
    número, sem `reveal`.
    """
    duration = resolved["durationInFrames"]
    card = resolved.get("card") or {}
    waits = not (bare_at_cut and bare_data_card(scene, resolved))
    if scene.kind in REVEAL_KINDS and (card or scene.number is not None) and waits:
        hit = _spoken_number(words, lang, _card_targets(scene, card, lang), fallback=True)
        if hit is not None:
            latest = duration - round(REVEAL_MIN_VISIBLE_S * fps)
            resolved["reveal"] = max(0, min(frame(hit.start) - f0, latest))
    stamp = card.get("stamp")
    if stamp and scene.kind not in PANEL_KINDS and re.search(r"\d", stamp):
        value = card_number(stamp, lang)
        hit = _spoken_number(words, lang, [value], fallback=False) if value is not None else None
        if hit is not None:
            at = min(frame(hit.start) - f0, duration - round(STAMP_MIN_VISIBLE_S * fps))
            if at > STAMP_DELAY:
                card["stamp_from"] = at


def bare_data_card(scene: Scene, resolved: dict[str, Any]) -> bool:
    """Cartão de dado sem fundo para ler (só o fundo do estilo: sem imagem, clipe nem subplano com material). Ele entra
    no corte (esperar o número deixaria a tela vazia) e o número entra JUNTO com ele: o painel com o rótulo e sem o
    número ("PC SEGUNDO A GAMESBEAT" por 2,7 s, QA r4 do prj_gq4krrs11w, 6:24) lê como cartão quebrado."""
    if resolved.get("src") or resolved.get("video"):
        return False
    return not any(shot.source in ("pool", "media", "reuse") for shot in scene.shots)


def _sfx_event(kind: str, at: float, scene_id: str) -> dict[str, Any]:
    lead = SFX_LEAD.get(kind, SFX_LEAD_DEFAULT)
    return {"type": kind, "start": round(max(0.0, at - lead), 3), "scene_id": scene_id}


def _scene_sfx(style: StyleSpec, scene: Scene, resolved: dict[str, Any], s0: float, fps: int, *, first: bool) -> list[dict[str, Any]]:
    """Efeitos sonoros da cena.

    - No corte: o som escolhido na cena, o da transição ou, nos cartões, o impacto (a primeira cena só tem o
      escolhido). No cartão de dado com `reveal`, o impacto vai para quando o número é dito e o corte fica com o
      som da transição, se houver.
    - Faixa do topo sem outro som: impacto no corte (ela desce no quadro 0).
    - Carimbo solto: impacto quando ele pousa (o do painel entra com o cartão).
    """
    if not style.audio.sfx.auto:
        return [_sfx_event(scene.sfx, s0, scene.id)] if scene.sfx else []
    card = resolved.get("card") or {}
    transition_sfx = None if first else SFX_FOR_TRANSITION.get(resolved["transition"])
    kind = scene.sfx or transition_sfx
    if scene.kind in IMPACT_KINDS and not scene.sfx and not first:
        kind = "impact"
    events: list[dict[str, Any]] = []
    at = s0
    reveal = resolved.get("reveal")
    if kind == "impact" and reveal and reveal > round(REVEAL_POP_S * fps):
        at = s0 + reveal / fps
        if transition_sfx and not scene.sfx:
            events.append(_sfx_event(transition_sfx, s0, scene.id))
    if not kind and card.get("headline"):
        kind = "impact"
    if kind:
        events.append(_sfx_event(kind, at, scene.id))
    if card.get("stamp") and scene.kind not in PANEL_KINDS:
        land = s0 + card.get("stamp_from", STAMP_DELAY) / fps + STAMP_LAND_S
        events.append(_sfx_event("impact", land, scene.id))
    return sorted(events, key=lambda e: e["start"])


def edit_pool(doc: ProjectDoc) -> Pool | None:
    """O acervo do projeto (`pool.json`) quando algum subplano vem dele; None sem subplano do acervo (ou id de projeto
    que não vira pasta, documento de teste). A timeline, os créditos e o build leem por aqui."""
    if not edit_resolve.uses_pool(doc):
        return None
    from studio.core.project.pool import load_pool

    try:
        return load_pool(doc.id)
    except ValueError:
        return None


def script_words(doc: ProjectDoc, seg: Any, scenes: list[Scene], lang: str) -> list[list[str]] | None:
    """As palavras de cada cena no idioma principal (o gatilho da edição é escrito nele): no vídeo de outro idioma,
    a palavra-gatilho vira a posição proporcional na fala traduzida. None: o vídeo já é do idioma principal."""
    if lang == doc.primary_language:
        return None
    tokens = seg.text_for(doc.primary_language).split()
    if not tokens:
        return None
    ranges = scene_word_ranges(scenes, [Word(t, 0.0, 0.0) for t in tokens])
    return [tokens[a:b] for a, b in ranges]


def _edit_layer(
    doc: ProjectDoc,
    style: StyleSpec,
    grammar: EditGrammar,
    scene: Scene,
    resolved: dict[str, Any],
    raw_words: list[Word],
    scene_words: list[Word],
    f0: int,
    frame: Callable[[float], int],
    fps: int,
    images: dict[str, str | None],
    pool: Pool | None,
    script: list[str] | None,
    music_drops: list[dict[str, Any]],
    warnings: list[str],
    shot_files: dict[str, str | None] | None = None,
) -> list[dict[str, Any]]:
    """Subplanos, eventos e ênfase da legenda da cena (`edit_resolve`), gravados em `resolved` só quando há. Devolve
    os SFX de evento; as quedas da trilha e os avisos entram nas listas recebidas."""
    length = resolved["durationInFrames"]
    words = [{"text": w.text, "from": frame(w.start) - f0, "to": frame(w.end) - f0} for w in raw_words]
    merged = resolved["words"] if scene_words is not raw_words else None
    media = doc.shown_media(scene)
    edit = edit_resolve.resolve(scene, words, fps, length=length, f0=f0, doc=doc, pool=pool, images=images,
                                camera=style.edit.camera, real_camera=real_motion_pool(style, edit=True),
                                grammar=grammar, alt_words=merged, script=script, sfx_lead=SFX_LEAD,
                                scene_is_video=bool(resolved.get("video")) or bool(media is not None and media.video),
                                files=shot_files, official_max_clip_s=style.art.sources.official_max_clip_s,
                                auto_sfx=style.audio.sfx.auto)
    if edit["shots"]:
        resolved["shots"] = edit["shots"]
        resolved[edit_resolve.CAPS_KEY] = edit["caps"]  # sai no acerto final (`fit_to_length`)
        resolved[SHOT_OWNERS_KEY] = edit["owners"]  # sai em `time_scam_headline`, logo depois
    if edit["fx"]:
        resolved["fx"] = edit["fx"]
    label = scene_label(doc, scene.id)
    if scene.mark is not None and scene.mark.emphasis:
        lost = edit_resolve.emphasize_captions(resolved["captions"], scene.mark.emphasis, grammar.caption_emphasis,
                                               edit["fx"], script=script)
        if lost:
            quoted = ", ".join(f'"{p}"' for p in lost)
            warnings.append(f"{label}: a ênfase em {quoted} não foi achada na legenda traduzida.")
    music_drops.extend(edit["music_drops"])
    warnings.extend(f"{label}: {w}." for w in edit["warnings"])
    return edit["sfx"]


def build_timeline(
    doc: ProjectDoc,
    style: StyleSpec,
    lang: str,
    narration: dict[str, NarrationClip],
    images: dict[str, str | None],
    parallax: dict[str, list[str]] | None = None,
    clips: dict[str, dict[str, Any]] | None = None,
    presenter: Presenter | None = None,
    pool: Pool | None = None,
    shot_files: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Monta a timeline completa de um idioma (em quadros). `parallax`: camadas por cena (fundo → frente) para o
    movimento "parallax"; cena com parallax sem camadas (ou sem imagem) cai no Ken Burns. `clips`: vídeo IA pronto
    por cena ({"path", "seconds"}). `presenter`: o avatar efetivo do projeto (`core.project.presenter.effective`);
    None: nenhuma cena ganha avatar (a timeline fica igual à de antes). `pool`: o acervo do projeto, para os subplanos
    que vêm dele (None: lido de `pool.json` quando algum subplano pede). `shot_files`: arquivo de cada subplano de
    mídia ou do acervo → a versão que o renderer recebe (recortada e gradada pelo build; None: o arquivo sumiu e o
    plano fica com o visual da cena); None: os caminhos vão como estão.

    Camada de edição (ADR 0004 §3.7), só no projeto que a tem (`edit_resolve.edit_active`): cada cena ganha `prov`,
    `clean` (efeitos por nível), `shots` e `fx` resolvidos em quadros, a legenda marca a ênfase da batida, os SFX de
    evento entram em `sfx` e as quedas da trilha em `music_drops`. Sem ela, a timeline é a de antes (mesmo hash)."""
    fps = style.format.fps
    if not doc.segments:
        raise TimelineError("o projeto não tem roteiro")
    gap = style.voice.gap_s
    t = lead_in(style)
    placements: list[tuple[Any, float, NarrationClip]] = []
    for seg in doc.segments:
        clip = narration.get(seg.id)
        if clip is None:
            raise TimelineError(f"falta a narração do segmento {seg.id} ({lang})")
        placements.append((seg, t, clip))
        t += clip.duration + gap
    speech_end = t - gap
    end_screen = has_end_screen(style, speech_end)
    # Com tela final, a última cena acaba logo depois da fala (o respiro) e a tela final entra no lugar da cauda.
    total = speech_end + (END_SCREEN_BREATH_S if end_screen else tail_out(style))

    def frame(seconds: float) -> int:
        return int(math.floor(seconds * fps + 0.5))

    scenes_out: list[dict[str, Any]] = []
    sfx: list[dict[str, Any]] = []
    chapters: list[dict[str, Any]] = []
    caption_style = style.edit.captions
    digits = digit_captions(doc)
    grammar = grammar_for(style) if edit_resolve.edit_active(doc) else None
    if grammar is not None and pool is None:
        pool = edit_pool(doc)
    music_drops: list[dict[str, Any]] = []
    edit_warnings: list[str] = []
    # Sem camada de edição o acervo não é lido; o veredito negativo sobre material oficial precisa da descrição do item
    # (o site falso do golpe é "official" com descrição que diz isso): lido uma vez, só quando um carimbo pede.
    pool_memo: list[Pool | None] = []

    def verdict_pool() -> Pool | None:
        if not pool_memo:
            pool_memo.append(project_pool(doc))
        return pool_memo[0]

    for index, (seg, start, clip) in enumerate(placements):
        scenes = doc.scenes_of(seg.id)
        if not scenes:
            raise TimelineError(f"o segmento {seg.id} não tem cenas (rode o storyboard)")
        if seg.role == "chapter" or (seg.chapter and seg.role in ("chapter", "item")):
            chapters.append({"title": seg.chapter or seg.text_for(lang, doc.primary_language)[:40], "start": round(start, 2)})
        words_rel = normalize_words(clip.words, clip.duration)
        abs_words = [Word(w.text, start + w.start, start + w.end) for w in words_rel]
        seg_begin = 0.0 if index == 0 else start
        seg_end = placements[index + 1][1] if index + 1 < len(placements) else total
        ranges = scene_word_ranges(scenes, abs_words)
        ranges += [(len(abs_words), len(abs_words))] * (len(scenes) - len(ranges))
        script = script_words(doc, seg, scenes, lang) if grammar is not None else None
        bounds = scene_bounds(ranges, abs_words, seg_begin, seg_end, fps)
        for k, scene in enumerate(scenes):
            s0, s1 = bounds[k], bounds[k + 1]
            f0, f1 = frame(s0), max(frame(s0) + 1, frame(s1))
            raw_words = [w for w in abs_words if s0 <= w.start < s1]
            scene_words = merge_number_words(raw_words, lang) if digits else raw_words
            scene_lines = []
            if caption_style.style != "none":
                for part in _caption_lines(scene_words, caption_style.max_words_per_line, caption_style.style, lang,
                                           s1):
                    l_start = frame(part[0].start) - f0
                    l_end = min(f1 - f0, frame(part[-1].end + 0.25) - f0)
                    scene_lines.append(
                        {
                            "from": max(0, l_start),
                            "to": max(l_start + 1, l_end),
                            "words": [
                                {"text": w.text, "from": max(0, frame(w.start) - f0), "to": max(1, frame(w.end) - f0)}
                                for w in part
                            ],
                        }
                    )
                # Cada linha some quando a próxima começa
                for i in range(len(scene_lines) - 1):
                    scene_lines[i]["to"] = min(scene_lines[i]["to"], scene_lines[i + 1]["from"]) or scene_lines[i]["to"]
            # Com a camada de edição (o projeto antigo gera a mesma timeline de antes, ADR 0004 §3.0): o primeiro quadro
            # do vídeo (o gancho no feed) já tem legenda.
            if (grammar is not None and index == 0 and k == 0 and scene_lines
                    and scene_lines[0]["from"] <= round(FIRST_CAPTION_LEAD_S * fps)):
                scene_lines[0]["from"] = 0
            resolved = resolve_scene(doc, style, scene, lang, is_first=(index == 0 and k == 0), grammar=grammar,
                                     pool=pool)
            if grammar is not None:
                drop_typographic_credit(scene, resolved)
                drop_foreign_source(doc, scene, resolved, pool)
            drop_false_verdict(doc, scene, resolved, pool if pool is not None else verdict_pool)
            drop_ambiguous_verdict(scene, resolved, lang)
            if grammar is not None:
                headline_outlet(doc, scene, resolved, pool)
            if resolved["motion"] == PARALLAX:
                layers = (parallax or {}).get(scene.id) if images.get(scene.id) else None
                if layers and len(layers) > 1:  # uma camada só (mapa plano) não tem o que separar
                    resolved["parallax"] = {"layers": list(layers)}
                else:
                    resolved["motion"] = PARALLAX_FALLBACK
            resolved.update(
                {
                    "from": f0,
                    "durationInFrames": f1 - f0,
                    "src": images.get(scene.id),
                    "captions": scene_lines,
                    "words": [{"text": w.text, "from": frame(w.start) - f0, "to": frame(w.end) - f0} for w in scene_words],
                }
            )
            clip = (clips or {}).get(scene.id)
            if clip:
                # Só na cena com clipe pronto: as outras geram o mesmo dict (e o mesmo hash de bloco) de antes.
                resolved["video"] = clip["path"]
                if clip.get("seconds"):
                    resolved["video_seconds"] = round(float(clip["seconds"]), 3)
                if clip.get("prov"):
                    # Clipe real do acervo (ADR 0004) na cena de imagem: o nível do material vai sempre, com ou sem a
                    # camada de edição, e o renderer toca o vídeo na cena de nível real (não só na cena-chave de IA).
                    resolved["prov"] = clip["prov"]
            card_backdrop(resolved)
            _spoken_timing(resolved, scene, raw_words, lang, f0, frame, fps, bare_at_cut=grammar is not None)
            layer = presenter_layer(presenter, scene, resolved, raw_words, f0, f1, frame, fps,
                                    vertical=style.format.height > style.format.width,
                                    merged_words=scene_words if scene_words is not raw_words else None)
            if layer is not None:
                # Só na cena com avatar: as outras geram o mesmo dict (e o mesmo hash de bloco) de antes.
                resolved["presenter"] = layer
            scenes_out.append(resolved)
            cut_sfx = _scene_sfx(style, scene, resolved, s0, fps, first=(index == 0 and k == 0))
            if grammar is not None:
                event_sfx = _edit_layer(doc, style, grammar, scene, resolved, raw_words, scene_words, f0, frame, fps,
                                        images, pool, script[k] if script else None, music_drops, edit_warnings,
                                        shot_files)
                drop_false_verdict_fx(doc, scene, resolved, pool if pool is not None else verdict_pool)
                time_scam_headline(doc, scene, resolved, pool if pool is not None else verdict_pool)
                if style.audio.sfx.auto:
                    cut_sfx = edit_resolve.drop_stacked_sfx(cut_sfx, event_sfx, scene, SFX_LEAD, SFX_LEAD_DEFAULT)
                cut_sfx = sorted(cut_sfx + event_sfx, key=lambda e: e["start"])
            sfx.extend(cut_sfx)

    mark_treatment_continuations(scenes_out)

    # Garante inícios estritamente crescentes (arredondamento) e cenas contínuas: cada uma termina onde a
    # próxima começa. Sem isso, blocos de render poderiam ter quadros a mais e o vídeo sairia deslocado.
    for i in range(1, len(scenes_out)):
        if scenes_out[i]["from"] <= scenes_out[i - 1]["from"]:
            scenes_out[i]["from"] = scenes_out[i - 1]["from"] + 1
    for i in range(len(scenes_out) - 1):
        scenes_out[i]["durationInFrames"] = scenes_out[i + 1]["from"] - scenes_out[i]["from"]
    total_frames = max(frame(total), scenes_out[-1]["from"] + scenes_out[-1]["durationInFrames"])
    scenes_out[-1]["durationInFrames"] = total_frames - scenes_out[-1]["from"]
    if grammar is not None:
        for scene_out in scenes_out:
            edit_resolve.fit_to_length(scene_out, fps)
        if style.audio.sfx.auto:
            # O som escolhido na cena e o impacto da revelação do cartão de dado ficam sempre (é o acento mais forte
            # da edição); o resto do corte entra só no que sobra do orçamento.
            keep = {s.id for s in doc.scenes if s.sfx or s.kind in REVEAL_SFX_KINDS}
            sfx = edit_resolve.cap_cut_sfx(sfx, grammar.sfx_per_min, nominal_seconds(doc, style, lang), keep)
    if end_screen:
        end = end_screen_scene(doc, style, lang, scenes_out, total_frames, frame(END_SCREEN_S), presenter)
        scenes_out.append(end)
        total_frames += end["durationInFrames"]

    out: dict[str, Any] = {
        "version": 1,
        "lang": lang,
        "fps": fps,
        "width": style.format.width,
        "height": style.format.height,
        "durationInFrames": total_frames,
        "duration": round(total_frames / fps, 3),
        "style": render_style(style, doc),
        "scenes": scenes_out,
        "narration": [
            {"segment_id": seg.id, "path": clip.path, "start": round(start, 3), "duration": round(clip.duration, 3)}
            for seg, start, clip in placements
        ],
        "sfx": sfx,
        "chapters": chapters,
    }
    if music_drops:
        out["music_drops"] = sorted(music_drops, key=lambda d: d["at"])
    # Avisos para o usuário (o build junta aos do job e tira da timeline); só quando há.
    warnings = news_reading_warnings(doc, lang, scenes_out, fps) + edit_warnings
    if warnings:
        out["warnings"] = warnings
    return out


def nominal_seconds(doc: ProjectDoc, style: StyleSpec, lang: str) -> float:
    """Duração do vídeo pelo roteiro, na velocidade nominal do estilo (`script.words_per_minute`), com a entrada, os
    respiros e a cauda: não depende da voz. O orçamento dos sons do corte (`cap_cut_sfx`) sai daqui: pela duração da
    narração, a prévia (voz local, ~15% mais rápida) cortava um som de transição que o final (voz da API) deixava
    passar (QA dos testadores, 26/11: "a estática alta que a prévia não tinha")."""
    from studio.core.text import estimate_seconds

    rates = style.script.words_per_minute
    wpm = rates.get(lang) or rates.get(doc.primary_language) or 150
    speech = sum(estimate_seconds(seg.text_for(lang, doc.primary_language), wpm) for seg in doc.segments)
    return lead_in(style) + speech + style.voice.gap_s * max(0, len(doc.segments) - 1) + tail_out(style)


def has_end_screen(style: StyleSpec, speech_s: float) -> bool:
    """O vídeo ganha tela final: longo, horizontal (o layout do end screen é o do player 16:9) e com fala de pelo menos
    `END_SCREEN_MIN_S`. Short não tem tela final."""
    fmt = style.format
    return fmt.type == "long" and fmt.width > fmt.height and speech_s >= END_SCREEN_MIN_S


def end_screen_texts(lang: str) -> tuple[str, str]:
    """(chamado, inscrever) da tela final na língua do vídeo."""
    return END_SCREEN_TEXT.get(lang.split("-")[0].lower(), END_SCREEN_TEXT["en"])


def _image_aspect(rel: str | None) -> float | None:
    """Largura / altura da imagem (relativa à pasta de dados); None quando não dá para ler."""
    if not rel:
        return None
    try:
        from PIL import Image

        from studio.config import get_settings

        with Image.open(get_settings().data_dir / rel) as im:
            w, h = im.size
    except (OSError, ValueError):
        return None
    return w / h if h else None


def end_screen_material(scenes: list[dict[str, Any]], *, wide: bool = True) -> list[dict[str, Any]]:
    """O material do tema que passa em movimento por baixo da tela final, tirado do próprio vídeo: os trechos de vídeo
    real (`END_SCREEN_PROVS`), dos mais longos para os mais curtos (empate: o que aparece mais perto do fim), sem
    repetir trecho; sem vídeo real, as imagens reais largas (o pôster em pé viraria pilar com laterais desfocadas); sem
    elas, qualquer imagem larga do vídeo. Cada item: {"video", "clipIn", "seconds", "src", "prov"} ou {"src", "prov"}."""
    clips: list[tuple[float, int, dict[str, Any]]] = []
    images: list[tuple[bool, int, dict[str, Any]]] = []
    seen: set[tuple[str, float]] = set()
    seen_src: set[str] = set()
    order = 0

    def add_image(src: Any, prov: Any) -> None:
        nonlocal order
        if not isinstance(src, str) or not src or src in seen_src:
            return
        seen_src.add(src)
        aspect = _image_aspect(src)
        if wide and aspect is not None and aspect < END_SCREEN_MIN_ASPECT:
            return
        order += 1
        images.append((prov in END_SCREEN_PROVS, order, {"src": src, "prov": prov or "ai"}))

    def add_clip(video: str, clip_in: float, seconds: float, src: Any, prov: Any) -> None:
        nonlocal order
        key = (video, round(clip_in, 2))
        if key in seen or seconds <= 0 or prov not in END_SCREEN_PROVS:
            return
        seen.add(key)
        order += 1
        item: dict[str, Any] = {"video": video, "seconds": seconds, "src": src, "prov": prov}
        if clip_in > 0:
            item["clipIn"] = clip_in
        clips.append((seconds, order, item))

    for scene in scenes:
        prov = scene.get("prov")
        video = scene.get("video")
        shots = scene.get("shots") or []
        if isinstance(video, str) and video:
            # Clipe da cena (o proxy já cortado na entrada): toca no plano da própria cena.
            add_clip(video, 0.0, float(scene.get("video_seconds") or 0.0), scene.get("src"), prov)
        elif not shots and scene.get("kind") in ("image", "video"):
            add_image(scene.get("src"), prov)
        for shot in shots:
            sp = shot.get("prov") or prov
            sv = shot.get("video")
            if isinstance(sv, str) and sv:
                add_clip(sv, float(shot.get("clipIn") or 0.0), float(shot.get("seconds") or 0.0), shot.get("src"), sp)
            elif scene.get("kind") in ("image", "video") and not (shot.get("src") is None and video):
                add_image(shot.get("src") or scene.get("src"), sp)
    if clips:
        clips.sort(key=lambda c: (-round(c[0], 1), -c[1]))
        return [c[2] for c in clips[:END_SCREEN_SHOTS]]
    real = [i for i in images if i[0]]
    pick = real or images
    pick.sort(key=lambda i: -i[1])
    return [i[2] for i in pick[:END_SCREEN_SHOTS]]


def end_screen_scene(doc: ProjectDoc, style: StyleSpec, lang: str, scenes: list[dict[str, Any]], start: int,
                     length: int, presenter: Presenter | None) -> dict[str, Any]:
    """A tela final do vídeo longo (`kind` "endscreen", depois da última cena): o material do tema em movimento e nítido
    por baixo (`end_screen_material`, um plano por trecho), o chamado, os lugares dos dois vídeos sugeridos e do
    inscrever (o renderer desenha) e o avatar do lado, até o último quadro, quando o projeto tem um. Sem material, o
    fundo animado do estilo."""
    fps = style.format.fps
    title, subscribe = end_screen_texts(lang)
    material = end_screen_material(scenes, wide=style.format.width > style.format.height)
    shots: list[dict[str, Any]] = []
    if material:
        n = len(material)
        cuts = [round(length * i / n) for i in range(n + 1)]
        for i, item in enumerate(material):
            shot: dict[str, Any] = {
                "from": cuts[i],
                "dur": cuts[i + 1] - cuts[i],
                "prov": item["prov"],
                "framing": {"scale": 1.0, "x": 0.5, "y": 0.5},
            }
            if item.get("video"):
                shot.update({"video": item["video"], "seconds": round(item["seconds"], 3), "motion": "none"})
                if item.get("clipIn"):
                    shot["clipIn"] = round(item["clipIn"], 3)
                if item.get("src"):
                    shot["src"] = item["src"]
            else:
                # Imagem com câmera que anda: o fundo nunca fica parado.
                shot.update({"src": item["src"], "motion": "push" if i % 2 == 0 else "ken_burns_in"})
            shots.append(shot)
    out: dict[str, Any] = {
        "id": "endscreen",
        "kind": "endscreen",
        "motion": "static",
        "transition": "cut",
        "seed": seed_from(doc.seed, "endscreen"),
        "look": SceneLook().model_dump(),
        "text": title,
        "number": None,
        "prov": "graphic",
        "from": start,
        "durationInFrames": length,
        "src": None,
        "captions": [],
        "words": [],
        "end": {"title": title, "subscribe": subscribe},
    }
    if shots:
        out["shots"] = shots
    pose = resolve_pose(presenter, "feliz") if presenter is not None else None
    vertical = style.format.height > style.format.width
    if presenter is not None and pose is not None and not (vertical and presenter.video.hide_on_vertical):
        src = pose.render_file or pose.file
        lead = min(PRESENTER_DEFAULT_FROM, max(0, length - PRESENTER_MIN_FRAMES))
        out["presenter"] = {
            "src": src,
            "rev": _file_rev(src),
            "from": lead,
            # Passa do fim da cena: o avatar fica até o último quadro, sem a saída descendo.
            "dur": length - lead + int(round(fps * 0.5)),
            "mode": "explica",
            "side": "right",
            "height": round(presenter.video.height_reacao, 4),
            "outline": presenter.video.outline_px,
        }
    return out


def news_reading_warnings(doc: ProjectDoc, lang: str, scenes: list[dict[str, Any]], fps: int) -> list[str]:
    """Cenas com cartão de notícia que somem antes de dar para ler a manchete (NEWS_READ_WORD_S por palavra mais
    NEWS_READ_BASE_S), com o tamanho que caberia no tempo da cena."""
    tag = f" ({lang})" if len(doc.languages) > 1 else ""
    out: list[str] = []
    for scene in scenes:
        n = len(((scene.get("news") or {}).get("headline") or "").split())
        shown = scene["durationInFrames"] / fps
        if not n or shown >= NEWS_READ_BASE_S + NEWS_READ_WORD_S * n - 1e-9:
            continue
        limit = int((shown - NEWS_READ_BASE_S) / NEWS_READ_WORD_S + 1e-9)
        tip = f"encurte para até {limit} palavras" if limit >= 2 else "deixe a cena mais longa"
        words = f"{n} palavra{'s' if n > 1 else ''}"
        seconds = f"{shown:.1f}".replace(".", ",")
        out.append(f"{scene_label(doc, scene['id'])}{tag}: a manchete da notícia ({words}) fica {seconds} s na tela; {tip}.")
    return out


def real_motion_pool(style: StyleSpec, *, edit: bool = False) -> dict[str, float]:
    """Câmeras da foto real (movimento suave): os pesos do estilo nestes movimentos, ou peso igual sem nenhum. `edit`:
    projeto com a camada de edição (entram o plano parado e o push-in, `REAL_MOTIONS`)."""
    moves = REAL_MOTIONS if edit else LEGACY_REAL_MOTIONS
    pool = {move: style.edit.camera.get(move, 0.0) for move in moves}
    return pool if any(w > 0 for w in pool.values()) else dict.fromkeys(moves, 1.0)


def news_date(published: str, lang: str) -> str:
    """Data da notícia como aparece no cartão: "14 nov. 2026" (pt), "Nov 14, 2026" (en), "14 nov 2026" (es).
    Mês e ano: "nov. 2026"; só o ano: "2026"; vazio ou inválido: ""."""
    found = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", (published or "").strip())
    if not found:
        return ""
    year, month, day = found.group(1), found.group(2), found.group(3)
    if month is None:
        return year
    if not 1 <= int(month) <= 12 or (day is not None and not 1 <= int(day) <= 31):
        return ""
    code = lang.lower()[:2]
    code = code if code in NEWS_MONTHS else "en"
    name = NEWS_MONTHS[code][int(month) - 1]
    if day is None:
        return f"{name} {year}"
    if code == "en":
        return f"{name} {int(day)}, {year}"
    return f"{int(day)} {name} {year}"


def _fold_headline(text: str) -> str:
    return " ".join(text.split()).strip(' "“”«»').casefold()


def verbatim_headline(media: MediaRef, headline: str) -> bool:
    """A manchete mostrada é a do veículo, palavra por palavra? Compara (sem diferença de espaços e maiúsculas) com o
    título da página, cru e limpo como na importação (`clean_headline`, sem o nome do site). Só então o cartão põe
    aspas: a tradução ou a manchete reescrita pelo usuário não é citação."""
    title = " ".join(media.title.split())
    shown = _fold_headline(headline)
    if not title or not shown:
        return False
    # O nome do site saiu na importação pelo og:site_name ou pelo host; o veículo pode ter sido editado depois
    # ("IGN Brasil" → "IGN"). Vale também o título sem a primeira ou a última parte separada por " | ", " - " etc.
    options = [title, clean_headline(title, media.outlet), clean_headline(title, site_label(media.page_url))]
    for sep in _HEADLINE_SEPARATORS:
        head, found, tail = title.rpartition(sep)
        if found:
            options += [head, title.partition(sep)[2]]
    return shown in {_fold_headline(clean_headline(o)) for o in options if o.strip()} | {_fold_headline(title)}


def _real_media_keys(doc: ProjectDoc, scene: Scene, lang: str, out: dict[str, Any]) -> None:
    """Cartão de notícia da cena de imagem dona da notícia. O crédito da mídia real não vai para a tela: fica na
    descrição da publicação ("Créditos das imagens")."""
    own = scene.visual.media
    if own is not None and own.kind == "news" and scene.kind == "image":
        outlet = own.outlet.strip()
        headline = own.headline_for(lang, doc.primary_language).strip(' "“”«»')
        if outlet or headline:
            news: dict[str, Any] = {"outlet": outlet, "headline": headline,
                                    "quoted": verbatim_headline(own, headline)}
            date = news_date(own.published, lang)
            if date:
                news["date"] = date
            if own.asset:
                news["image"] = own.asset  # original (miniatura do cartão); o `src` da cena é a versão enquadrada
            out["news"] = news


def _compact(text: str) -> str:
    """Só letras e números, sem acento e sem caixa ("WeLiveSecurity (ESET)" → "welivesecurityeset")."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in folded if ch.isalnum() and not unicodedata.combining(ch))


def _owner_names(material: MediaRef | PoolItem) -> list[str]:
    """Quem fez o material: o veículo, cada parte do crédito ("Autor / Pexels") e o site da página e do arquivo."""
    names = [getattr(material, "outlet", "") or "", *(material.credit or "").split("/")]
    names += [site_label(url) for url in (material.page_url, material.url) if url]
    return [name.strip() for name in names if name.strip()]


def _names_source(source: str, names: list[str]) -> bool:
    """A fonte do cartão é quem fez o material? "WeLiveSecurity (ESET)" ~ "welivesecurity.com", "Rockstar Games" ~
    "rockstargames.com". Compara o nome inteiro e cada parte (fora e dentro do parêntese); o host vale também por
    rótulo ("canaltech" de "canaltech.com.br")."""
    wanted = {_compact(part) for part in (source, *re.split(r"[()\[\]·|,/]", source))}
    wanted = {w for w in wanted if len(w) >= 3}
    for name in names:
        parts = {_compact(name)}
        if "." in name and " " not in name:
            parts |= {_compact(label) for label in name.split(".")}
        parts = {p for p in parts if len(p) >= 3}
        if wanted & parts or any(min(len(w), len(p)) >= 5 and (w in p or p in w) for w in wanted for p in parts):
            return True
    return False


def _credits_source(prov: str, material: MediaRef | PoolItem | None, source: str) -> bool:
    """O "Fonte: X" solto pode ficar sobre este material? Sobre fundo desenhado pelo app (`graphic`) e material do
    próprio usuário (`own`: só ele sabe de onde veio), sim; sobre IA e meme, nunca; sobre material real de terceiros
    (captura, oficial, foto livre, banco), só quando a fonte é quem fez o material (a captura daquela matéria, a arte
    daquele estúdio). Sem isso, a fonte da matéria parece crédito da imagem."""
    if prov in ("graphic", "own"):
        return True
    if material is None or prov not in REAL_TIERS:
        return False
    return _names_source(source, _owner_names(material))


def _shot_owner(doc: ProjectDoc, scene: Scene, shot: SubShot, pool: Pool | None,
                own: tuple[str, MediaRef | PoolItem | None]) -> tuple[str, MediaRef | PoolItem | None]:
    """Nível e material de um subplano (a mesma origem de `edit_resolve._shot_material`; o que falta cai no visual
    da cena)."""
    if shot.source == "media" and shot.media is not None:
        return prov_of_media(shot.media), shot.media
    if shot.source == "pool":
        item = pool.item(shot.pool_id) if pool is not None and shot.pool_id else None
        return (prov_of_item(item), item) if item is not None else own
    if shot.source == "reuse":
        # O subplano mostra só a imagem da outra cena (sem o painel do cartão de dado): o nível da imagem.
        target = next((s for s in doc.scenes if s.id == shot.reuse_of), None)
        return (visual_prov(target, doc), doc.shown_media(target)) if target is not None else own
    if shot.source == "ai" and scene.visual.type in ("ai_image", "ai_video"):
        return "ai", None
    return own


def scene_owners(doc: ProjectDoc, scene: Scene, pool: Pool | None) -> list[tuple[str, MediaRef | PoolItem | None]]:
    """Nível e material de tudo o que a cena mostra: o visual dela e cada subplano."""
    own = (prov_of_scene(scene, doc), doc.shown_media(scene))
    return [own, *(_shot_owner(doc, scene, shot, pool, own) for shot in scene.shots)]


def _pool_item_of(material: MediaRef | PoolItem | None, pool: Pool | None) -> PoolItem | None:
    pool_id = getattr(material, "pool_id", "") if material is not None else ""
    return pool.item(pool_id) if pool is not None and isinstance(pool_id, str) and pool_id else None


def _pool_desc(material: MediaRef | PoolItem | None, pool: Pool | None) -> str:
    """Descrição do item do acervo de onde a mídia veio (a `MediaRef` não guarda a descrição)."""
    item = _pool_item_of(material, pool)
    return item.desc if item is not None else ""


def _pool_topic(material: MediaRef | PoolItem | None, pool: Pool | None) -> str:
    """Assunto da busca que achou o item do acervo de onde a mídia veio ("Xbox" na foto de banco dos controles)."""
    item = _pool_item_of(material, pool)
    return item.topic if item is not None else ""


def false_verdict_on_true_material(doc: ProjectDoc, scene: Scene, stamp: str | None,
                                   pool: Pool | Callable[[], Pool | None] | None) -> bool:
    """O carimbo é veredito negativo (FALSO, GOLPE) e a cena mostra material oficial ou de imprensa que não é o
    artefato do golpe (`core.verdict`): o carimbo acusaria o trailer, a arte ou a matéria. Vale também para o cartão de
    texto sobre o fundo desfocado desse material ("FALSO" com "Fonte: Rockstar Games" sobre o letreiro do trailer);
    o cartão de dado (painel que cobre o fundo) e o cartão sobre fundo liso ou ilustração ficam com o veredito.
    `pool`: o acervo, ou quem o lê só quando precisa (a descrição do item diz se o material oficial é o do golpe)."""
    if not verdict.is_negative(stamp):
        return False
    owners = scene_owners(doc, scene, None if callable(pool) else pool)
    from_pool = any(shot.source == "pool" for shot in scene.shots)
    if all(prov not in verdict.CHECKED_TIERS for prov, _ in owners) and not (callable(pool) and from_pool):
        return False
    if callable(pool):
        pool = pool()
        owners = scene_owners(doc, scene, pool)
    return not all(verdict.allows_negative(prov, material, _pool_desc(material, pool), _pool_topic(material, pool))
                   for prov, material in owners)


def project_pool(doc: ProjectDoc) -> Pool | None:
    """O acervo gravado do projeto (`pool.json`), mesmo sem camada de edição; None quando o id não vira pasta
    (documento de teste)."""
    from studio.core.project.pool import load_pool

    try:
        return load_pool(doc.id)
    except (ValueError, OSError):
        return None


def drop_false_verdict(doc: ProjectDoc, scene: Scene, resolved: dict[str, Any],
                       pool: Pool | Callable[[], Pool | None] | None) -> None:
    """Tira da tela o veredito negativo sobre material verdadeiro (`false_verdict_on_true_material`). O documento
    não muda: a revisão do storyboard (`storyboard_check.fix_verdict_stamps`) é quem tira do documento."""
    card = resolved.get("card")
    if not card or not false_verdict_on_true_material(doc, scene, card.get("stamp"), pool):
        return
    for key in ("stamp", "stamp_at", "stamp_from"):
        card.pop(key, None)
    if not card:
        resolved.pop("card")


def _own_material(scene: Scene, prov: str, material: MediaRef | PoolItem | None, source: str,
                  pool: Pool | None) -> bool:
    """O material é da própria fonte, e o "Fonte: X" é o crédito dele mesmo sem a cena dizer nada da fonte: a captura
    da página dela, ou a figura oficial publicada no site dela (o print do site falso que a Malwarebytes pôs na
    matéria, em malwarebytes.com) mostrada como imagem. A figura que só reproduz uma página de busca
    ("gta-6-leak-google-results.png") não conta: o que está na tela é a busca. Nem a figura de fundo do cartão
    (tipográfico, título, citação): lá ela vai desfocada e o "Fonte:" fica sob o texto, que é a fala do apresentador."""
    if material is None or prov not in ("capture", "official"):
        return False
    if prov == "capture":
        return _names_source(source, _owner_names(material))
    if scene.kind in CARD_BACKDROP_KINDS:
        return False
    sites = [site_label(url) for url in (material.page_url, material.url) if url]
    if not sites or not _names_source(source, sites):
        return False
    file_name = (material.url or "").split("?", 1)[0].rsplit("/", 1)[-1]
    return not shows_search_page(file_name, _pool_desc(material, pool), getattr(material, "desc", "") or "")


def screen_texts(scene: Scene, resolved: dict[str, Any], lang: str) -> list[str]:
    """As frases da própria cena na tela: o texto grande, a faixa do topo, o valor e o rótulo do cartão."""
    card = resolved.get("card") or {}
    texts = [str(resolved.get("text") or scene.overlay_text.get(lang) or "")]
    texts += [str(card.get(key) or "") for key in ("headline", "value", "label")]
    return [t for t in texts if t.strip()]


def drop_ambiguous_verdict(scene: Scene, resolved: dict[str, Any], lang: str) -> None:
    """Tira da tela o veredito positivo ao lado de frase negativa ("CONFIRMADO" com "PC: NÃO ANUNCIADO",
    `verdict.ambiguous_positive`). O documento não muda: a revisão do storyboard (`fix_ambiguous_stamps`) tira dele."""
    card = resolved.get("card")
    if not card or not verdict.ambiguous_positive(card.get("stamp"), screen_texts(scene, resolved, lang), lang):
        return
    for key in ("stamp", "stamp_at", "stamp_from"):
        card.pop(key, None)
    if not card:
        resolved.pop("card")


def drop_false_verdict_fx(doc: ProjectDoc, scene: Scene, resolved: dict[str, Any],
                          pool: Pool | Callable[[], Pool | None] | None) -> None:
    """O texto que pula (`text_pop`) com o veredito ("golpe" amarelo gigante sobre a foto de um console) acusa o que
    está na tela do mesmo jeito que o carimbo: sai da tela pela mesma regra (`false_verdict_on_true_material`). Roda
    depois da camada de edição, que é quem resolve os eventos da cena."""
    fx = resolved.get("fx")
    if isinstance(fx, list) and fx:
        kept = [e for e in fx if not (isinstance(e, dict) and e.get("type") == "text_pop"
                                      and false_verdict_on_true_material(doc, scene, str((e.get("params") or {})
                                                                                          .get("text") or ""), pool))]
        if len(kept) != len(fx):
            if kept:
                resolved["fx"] = kept
            else:
                resolved.pop("fx")


def drop_foreign_source(doc: ProjectDoc, scene: Scene, resolved: dict[str, Any], pool: Pool | None) -> None:
    """Tira da cena resolvida a fonte do cartão que ficaria solta sobre material que não é dela (camada de edição).

    A fonte cita a matéria do dado; sozinha sobre uma imagem, ela vira o crédito da imagem ("Fonte: ESET" sobre arte
    de IA, "Fonte: Canaltech" sobre foto de banco, "Fonte: Rockstar Games" sobre a captura da GamesBeat). Fica no
    cartão de dado (o painel mostra a fonte, o fundo vai desfocado atrás), no cartão de notícia e sobre a captura (ou o
    material) daquela fonte. Um subplano de outro material na cena também tira a fonte: ela ficaria na tela durante
    ele. O documento não muda (a fonte continua no cartão, na checagem e na descrição).

    A captura de página leva o crédito de quem assina a página, pelo site dela (`outlet_for_url`): a captura da
    WeLiveSecurity com "Fonte: Malwarebytes" passa a "Fonte: WeLiveSecurity (ESET)", e a página de busca não credita
    ninguém. Fora o material da própria fonte (`_own_material`: a captura da página dela, a figura do site dela), a
    fonte só fica quando a cena diz algo dela (`scene_claims_source`): o cartão tipográfico com o conselho do
    apresentador, a busca e o b-roll sem dado da fonte ficam sem crédito."""
    card = resolved.get("card")
    source = str((card or {}).get("source") or "").strip()
    if not source or scene.kind in DATA_KINDS or "news" in resolved:
        return
    owners = scene_owners(doc, scene, pool)
    if owners and all(prov == "capture" and material is not None for prov, material in owners):
        pages = {outlet_for_url(material.page_url or material.url or "", doc.sources)
                 for _prov, material in owners if material is not None}
        page = pages.pop() if len(pages) == 1 else None
        if page == "":
            source = ""  # página de busca: não é de veículo nenhum
        elif page and not all(_names_source(source, _owner_names(material)) for _p, material in owners if material):
            source = card["source"] = page
    captured = bool(source) and bool(owners) and all(
        _own_material(scene, prov, material, source, pool) for prov, material in owners)
    # Título que só tem a fonte para apoiar (sem faixa nem carimbo) e não diz nada dela ("2. TAMANHO QUE NÃO BATE"):
    # a fonte sai também sobre fundo do app, senão credita a uma fonte só a conclusão que junta fatos de várias. A
    # conta usa o título no idioma principal (o das fontes): a dublagem mantém o mesmo crédito.
    backed = bool(source) and title_keeps_source(doc, scene, source) and (
        captured or scene_claims_source(doc, scene, source))
    if backed and all(_credits_source(prov, material, source) for prov, material in owners):
        return
    card.pop("source", None)
    if not card:
        resolved.pop("card")


def localize_card_periods(card: dict[str, Any], lang: str) -> None:
    """Período do cartão na língua do vídeo ("T1 2027" → "1º TRI 2027" em português, `localize_periods`): o valor, o
    rótulo, a faixa do topo e os itens. O documento não muda."""
    for key in ("value", "label", "headline"):
        if isinstance(card.get(key), str):
            card[key] = localize_periods(card[key], lang)
    for item in card.get("items") or []:
        if isinstance(item, dict):
            for key in ("label", "value"):
                if isinstance(item.get(key), str):
                    item[key] = localize_periods(item[key], lang)


def drop_typographic_credit(scene: Scene, resolved: dict[str, Any]) -> None:
    """Tira da tela o "Fonte: X" e o carimbo do cartão tipográfico (`TYPOGRAPHIC_KINDS`): ele é texto puro do vídeo
    (a fala do apresentador, o capítulo, o título), e o crédito ou o veredito sobre ele credita ou confirma a frase do
    vídeo como se fosse da fonte ("O GOLPE / Então vamos ao golpe" com "Fonte: Canaltech"; "só cita os consoles Xbox."
    com CONFIRMADO). "Fonte:" e carimbo ficam na mídia que É da fonte (captura, imagem dela) e no cartão de dado. O
    documento não muda."""
    card = resolved.get("card")
    if not card or scene.kind not in TYPOGRAPHIC_KINDS:
        return
    for key in ("source", "stamp", "stamp_at", "stamp_from"):
        card.pop(key, None)
    if not card:
        resolved.pop("card")


# Separador da faixa "VEÍCULO · DATA" e o que separa os nomes dentro do veículo ("ESET + HUNTRESS").
_CHIP_SEP_RE = re.compile(r"\s+·\s+")
_NAME_SPLIT_RE = re.compile(r"\s+(?:e|and|y|et)\s+|[^0-9A-Za-zÀ-ÿ]+")


def _name_tokens(text: str) -> set[str]:
    return {t for t in (_compact(p) for p in _NAME_SPLIT_RE.split(text or "")) if len(t) >= 3}


def _same_outlet(a: set[str], b: set[str]) -> bool:
    return bool(a & b) or any(min(len(x), len(y)) >= 5 and (x in y or y in x) for x in a for y in b)


# Fim do nome que diz o tipo da empresa, não quem ela é: o primeiro nome sozinho já é a empresa ("ROCKSTAR" de
# "Rockstar Games"). Sem ele, o primeiro nome pode ser assunto ("WINDOWS" de "Windows Central" não é o veículo).
_ORG_SUFFIXES = frozenset({
    "games", "game", "studios", "studio", "entertainment", "interactive", "software", "labs", "inc", "corp", "group",
    "media", "news", "noticias", "brasil", "brazil", "online", "digital", "company", "co", "ltd", "llc", "sa",
})  # fmt: skip
_PAREN_RE = re.compile(r"\(([^()]*)\)")
# Partes da faixa com mais de um nome ("ESET + HUNTRESS", "ESET E HUNTRESS").
_CHIP_NAMES_RE = re.compile(r"\s*[+&/,]\s*|\s+(?:e|and|y|et)\s+", re.IGNORECASE)


def _outlet_aliases(outlet: str) -> set[str]:
    """Os jeitos de escrever o veículo na faixa, inteiros: o nome ("windowscentral"), o nome sem o parêntese
    ("welivesecurity") e o de dentro dele ("eset"), e o primeiro nome quando o resto só diz o tipo da empresa
    ("rockstar" de "Rockstar Games")."""
    names = [_PAREN_RE.sub(" ", outlet).strip(), *_PAREN_RE.findall(outlet)]
    out = {_compact(outlet)}
    for name in names:
        out.add(_compact(name))
        words = name.split()
        if len(words) >= 2 and all(_compact(w) in _ORG_SUFFIXES for w in words[1:]) and len(_compact(words[0])) >= 4:
            out.add(_compact(words[0]))
    return {a for a in out if len(a) >= 3}


def _names_known_outlet(doc: ProjectDoc, name: str) -> bool:
    """O pedaço da faixa nomeia um veículo ou uma empresa do roteiro ("ROCKSTAR", "GAMESBEAT", "ESET"), e não um
    assunto ("GTA 6", "XBOX", "GOLPE", "SITE FALSO"). Só nome inteiro de veículo vale (`outlet_names`: o nome da fonte
    que bate com o site dela, o domínio, `KNOWN_OUTLETS`); pedaço do título da matéria nunca, porque toda matéria do
    assunto tem o assunto no título ("GTA 6 · 10/11/2026" não é veículo por estar em "Dexerto – GTA 6 confirms...").
    Com mais de um nome ("ESET + HUNTRESS"), todos precisam ser veículos."""
    aliases: set[str] = set()
    for outlet in outlet_names(doc.sources):
        aliases |= _outlet_aliases(outlet)
    parts = [_compact(p) for p in _CHIP_NAMES_RE.split(name)]
    return bool(parts) and all(p and p in aliases for p in parts)


def _chip_outlet(outlet: str) -> str:
    """Nome curto do veículo para a faixa: "WeLiveSecurity (ESET)" vira "ESET" (o mais curto entre o nome e o de
    dentro do parêntese), sem parêntese na faixa."""
    names = [n.strip() for n in (_PAREN_RE.sub(" ", outlet), *_PAREN_RE.findall(outlet)) if n.strip()]
    return " ".join(min(names, key=len).split()) if names else outlet.strip()


def headline_outlet(doc: ProjectDoc, scene: Scene, resolved: dict[str, Any],
                    pool: Pool | Callable[[], Pool | None] | None) -> None:
    """A faixa do topo no formato "VEÍCULO · DATA" diz o veículo da mídia mostrada, não o de quem fez a afirmação:
    "ROCKSTAR · 10/11/2026" sobre a captura da Dexerto (QA r4 do prj_gq4krrs11w, 1:42) vira "DEXERTO · 10/11/2026". Só
    troca quando o primeiro pedaço da faixa nomeia um veículo ou empresa do roteiro, a cena mostra só material real de
    uma página só (a captura, a figura da matéria) e o veículo dessa página (`outlet_for_url`) não é o do nome. O
    documento não muda."""
    card = resolved.get("card")
    headline = str((card or {}).get("headline") or "").strip()
    parts = _CHIP_SEP_RE.split(headline, maxsplit=1)
    if len(parts) < 2 or not parts[0].strip() or not parts[1].strip():
        return
    name = parts[0].strip()
    if not _names_known_outlet(doc, name):
        return
    if callable(pool):
        pool = pool() if any(shot.source == "pool" for shot in scene.shots) else None
    owners = scene_owners(doc, scene, pool)
    if any(prov not in REAL_TIERS or material is None for prov, material in owners):
        return
    pages = {material.page_url or material.url or "" for _prov, material in owners if material is not None}
    if len(pages) != 1:
        return
    page = pages.pop()
    outlet = outlet_for_url(page, doc.sources) if page else None
    if not outlet:
        return
    shown = _name_tokens(outlet) | _name_tokens(site_label(page))
    for _prov, material in owners:
        if material is not None:
            for owner_name in _owner_names(material):
                shown |= _name_tokens(owner_name)
    if _same_outlet(_name_tokens(name), shown):
        return
    short = _chip_outlet(outlet)
    label = short.upper() if name == name.upper() else short
    card["headline"] = f"{label} · {parts[1].strip()}"


def time_scam_headline(doc: ProjectDoc, scene: Scene, resolved: dict[str, Any],
                       pool: Pool | Callable[[], Pool | None] | None) -> None:
    """A faixa do topo que acusa ("SITE FALSO · DEMO PC", "GOLPE EM CRIPTO": `verdict.is_negative`) só fica na tela
    enquanto o plano mostra o material do golpe. Na cena que abre com a arte oficial do Jason e corta para o print do
    site falso (gancho do prj_gq4krrs11w), a faixa sobre a arte dizia que a arte oficial era o golpe. Com planos de
    material verdadeiro e do golpe (`verdict.allows_negative`), a faixa entra no primeiro plano do golpe
    (`card.headline_from`) e sai quando ele acaba (`card.headline_to`), em quadros da cena. Cena só de um ou de outro:
    nada muda (o carimbo segue `drop_false_verdict`). Tira a chave interna dos planos (`SHOT_OWNERS_KEY`)."""
    owners = resolved.pop(SHOT_OWNERS_KEY, None)
    card = resolved.get("card")
    shots = resolved.get("shots")
    if (not card or not verdict.is_negative(card.get("headline")) or not shots or not owners
            or len(owners) != len(shots)):
        return
    if callable(pool):
        pool = pool()
    own = (prov_of_scene(scene, doc), doc.shown_media(scene))

    def allows(owner: int | None) -> bool:
        if owner is None or owner >= len(scene.shots):
            prov, material = own
        else:
            prov, material = _shot_owner(doc, scene, scene.shots[owner], pool, own)
        return verdict.allows_negative(prov, material, _pool_desc(material, pool), _pool_topic(material, pool))

    ok = [allows(owner) for owner in owners]
    if all(ok) or not any(ok):
        return
    first = ok.index(True)
    last = first
    while last + 1 < len(ok) and ok[last + 1]:
        last += 1
    if first > 0:
        card["headline_from"] = int(shots[first]["from"])
    if last + 1 < len(shots):
        card["headline_to"] = int(shots[last + 1]["from"])


def scene_motion(doc: ProjectDoc, style: StyleSpec, scene: Scene) -> str:
    """Movimento de câmera da cena: o escolhido nela ou sorteado (semente da cena) entre os pesos do estilo. Mídia
    real sorteia só entre os movimentos calmos (REAL_MOTIONS).

    Com a camada de edição: a captura (página, notícia) fica parada, e a cena sem subplanos segue a cota da gramática
    no vídeo inteiro (`_grammar_motions`): pelo menos `static_share_min` paradas e no máximo `slow_zoom_share` de zoom
    lento (Ken Burns em tudo é a cara de slideshow). O movimento gravado na cena (`scene.motion`) sempre vale: o
    documento não diz se foi o usuário ou o LLM que escolheu, e quem limpa a escolha do LLM é o planejador."""
    if scene.motion:
        return scene.motion
    edit = edit_resolve.edit_active(doc)
    if edit and prov_of_scene(scene, doc) == "capture":
        return "static"  # a página capturada não anda: o retângulo do marca-texto fica no lugar (ADR 0004 §3.6.3)
    if edit and not scene.shots:
        return _grammar_motions(doc, style).get(scene.id, "static")
    camera = real_motion_pool(style, edit=edit) if doc.shown_media(scene) is not None else style.edit.camera
    return pick_weighted(camera, seed_from(doc.seed, scene.id, "motion"))


def _grammar_units(doc: ProjectDoc) -> list[tuple[str, bool]]:
    """As cenas cuja câmera a gramática sorteia (sem movimento escolhido, sem subplanos e fora a captura), cada uma com
    a marca de mídia real (câmeras calmas)."""
    return [(scene.id, doc.shown_media(scene) is not None) for scene in doc.scenes
            if not scene.motion and not scene.shots and prov_of_scene(scene, doc) != "capture"]


def _grammar_motions(doc: ProjectDoc, style: StyleSpec) -> dict[str, str]:
    """A câmera de cada cena sorteada pela gramática, com a cota garantida no vídeo inteiro (`allocate_motions`):
    pelo menos `static_share_min` das cenas paradas e no máximo `slow_zoom_share` delas em zoom lento."""
    grammar = grammar_for(style)
    return dict(_allocate_scene_motions(
        doc.seed, tuple(_grammar_units(doc)), tuple(sorted(style.edit.camera.items())),
        tuple(sorted(real_motion_pool(style, edit=True).items())), grammar.static_share_min, grammar.slow_zoom_share))


@functools.lru_cache(maxsize=64)
def _allocate_scene_motions(
    seed: int,
    units: tuple[tuple[str, bool], ...],
    camera: tuple[tuple[str, float], ...],
    calm: tuple[tuple[str, float], ...],
    static_share_min: float,
    slow_zoom_share: float,
) -> tuple[tuple[str, str], ...]:
    # Em cache: `scene_motion` é chamada por cena (e mais de uma vez no build), e a cota olha o vídeo inteiro.
    grammar = EditGrammar(static_share_min=static_share_min, slow_zoom_share=slow_zoom_share)
    style_camera, calm_camera = dict(camera), dict(calm)
    motions = edit_resolve.allocate_motions(
        [((scene_id, "motion"), calm_camera if real else style_camera) for scene_id, real in units], grammar, seed)
    return tuple((scene_id, motion) for (scene_id, _real), motion in zip(units, motions, strict=True))


PRESENTER_LEAD_FRAMES = 2
"""O avatar entra 2 quadros antes da palavra-gatilho."""
PRESENTER_DEFAULT_FROM = 6
"""Sem gatilho (ou palavra ausente): entra no 6º quadro da cena."""
PRESENTER_REACAO_S = (1.5, 2.2, 2.5)
"""Reação: mínimo, padrão e máximo em segundos."""
PRESENTER_EXPLICA_MAX_S = 8.0
PRESENTER_MIN_FRAMES = 8
PRESENTER_STAGE_HEIGHT = 0.8
"""Altura do avatar no palco (`sources.is_presenter_stage`): a figura é o assunto da tela, não um canto."""
"""Menos que isto na cena (8 quadros: a própria saída) e o avatar não entra."""


def _presenter_side(scene_side: str, facing: str, resolved: dict[str, Any]) -> str:
    """Lado do avatar. "auto": a pose que aponta/olha para um lado fica do lado oposto (aponta para o assunto);
    senão, oposto ao foco da câmera e ao carimbo; sem pista, à direita."""
    if scene_side in ("left", "right"):
        return scene_side
    if facing == "right":
        return "left"
    if facing == "left":
        return "right"
    focus = str(resolved.get("focus") or "")
    stamp = str((resolved.get("card") or {}).get("stamp_at") or "")
    if focus.endswith("right") or stamp == "right":
        return "left"
    return "right"


CARD_BG_MIN_LUMA = 0.05
"""Brilho médio (0 a 1) abaixo do qual a imagem de fundo de um cartão (`sources.CARD_BACKDROP_KINDS`) é preta: o
cartão fica com o fundo do estilo (cartão tipográfico). Espelho de `CARD_BG_MIN_LUMA` em `fx/math.ts`."""
CARD_BG_MIN_DETAIL = 0.09
"""Detalhe mínimo (média das bordas da imagem reduzida a 64x36, 0 a 1) do fundo do cartão. O cartão escurece e desfoca
o fundo (`DIM`/`BLUR` no renderer): a imagem lisa vira uma mancha sem nada. A página da Rockstar quase toda preta
(detalhe 0,056) virava preto liso atrás do texto, com a palavra em fade de fantasma sobre o nada; a foto do canto de um
Xbox One (0,074) virava cinza liso com o logo apagado. A arte em neon do VI, escura (brilho 0,095) mas cheia de forma
(0,107), fica: o renderer só escurece menos (`cardDim`). Abaixo disto, o fundo do estilo (`cardBackdropOff`, pelo
`bg_detail` que vai na cena). Espelho de `CARD_BG_MIN_DETAIL` em `fx/math.ts` (o teste confere os dois)."""


@functools.lru_cache(maxsize=512)
def _backdrop_of(path: str, rev: str) -> tuple[float, float] | None:
    from PIL import Image, ImageFilter, ImageStat

    try:
        with Image.open(path) as image:
            small = image.convert("L").resize((64, 36), Image.Resampling.BILINEAR)
    except (OSError, ValueError):
        return None
    luma = ImageStat.Stat(small).mean[0] / 255
    detail = ImageStat.Stat(small.filter(ImageFilter.FIND_EDGES)).mean[0] / 255
    return round(luma, 3), round(detail, 3)


def image_backdrop(rel: str | None) -> tuple[float, float] | None:
    """Brilho médio e detalhe (bordas) da imagem, de 0 a 1 (caminho relativo à pasta de dados); None quando o arquivo
    não abre. Em cache pelo tamanho e pela data do arquivo."""
    rev = _file_rev(rel)
    if not rev or not rel:
        return None
    from studio.config import get_settings

    return _backdrop_of(str(get_settings().data_dir / rel), rev)


def card_backdrop(resolved: dict[str, Any]) -> None:
    """O fundo do cartão nunca vira preto liso nem mancha lisa: a cena leva o brilho (`bg_luma`) e o detalhe
    (`bg_detail`) da imagem, e o renderer desenha o fundo do estilo no lugar da imagem preta ou lisa demais (abaixo de
    `CARD_BG_MIN_LUMA` ou de `CARD_BG_MIN_DETAIL`, `cardBackdropOff`) e só escurece as outras até o brilho mínimo
    (`cardDim`). O `src` fica (o derivado do Short e a conferência leem a imagem da cena). Fora dos cartões de fundo
    (`CARD_BACKDROP_KINDS`), com clipe, ou sem arquivo que abra: nada muda (o mesmo dict de antes)."""
    if resolved.get("kind") not in CARD_BACKDROP_KINDS or not resolved.get("src") or resolved.get("video"):
        return
    stats = image_backdrop(resolved["src"])
    if stats is None:
        return
    resolved["bg_luma"], resolved["bg_detail"] = stats


def _file_rev(rel: str | None) -> str:
    """Tamanho e data do arquivo (relativo à pasta de dados), em base 36; vazio se não existir."""
    if not rel:
        return ""
    try:
        from studio.config import get_settings

        st = (get_settings().data_dir / rel).stat()
    except (OSError, ValueError):
        return ""
    return f"{st.st_size:x}-{st.st_mtime_ns // 1_000_000:x}"


def presenter_layer(
    presenter: Presenter | None,
    scene: Scene,
    resolved: dict[str, Any],
    words: list[Word],
    f0: int,
    f1: int,
    frame: Callable[[float], int],
    fps: int,
    *,
    vertical: bool = False,
    merged_words: list[Any] | None = None,
) -> dict[str, Any] | None:
    """O avatar da cena pronto para o renderer ({src, from, dur, mode, side, height, outline, punch}), em quadros
    relativos à cena. None: sem avatar efetivo, cena sem avatar (ou "sem avatar"), vertical com `hide_on_vertical`,
    pose sem arquivo ou cena curta demais. `words`: as palavras da cena, com tempo absoluto em segundos."""
    spec = scene.presenter
    if presenter is None or spec is None or spec.off or not presenter.poses:
        return None
    if vertical and presenter.video.hide_on_vertical:
        return None
    pose = resolve_pose(presenter, spec.pose)
    if pose is None:
        return None
    length = f1 - f0
    if length < PRESENTER_MIN_FRAMES:
        return None
    _word, _nth, ms = parse_at(spec.at)
    if ms is not None:
        start = int(math.floor(ms / 1000 * fps + 0.5))
    else:
        idx = trigger_index([w.text for w in words], spec.at)
        if idx is None and merged_words:
            # Legenda com algarismos: o gatilho validado pode ser o número fundido ("2026" de "dois mil e vinte e seis")
            j = trigger_index([w.text for w in merged_words], spec.at)
            if j is not None:
                words, idx = merged_words, j
        start = frame(words[idx].start) - f0 - PRESENTER_LEAD_FRAMES if idx is not None else PRESENTER_DEFAULT_FROM
    start = max(0, start)
    low, default, high = PRESENTER_REACAO_S
    if spec.mode == "explica":
        wanted = int(PRESENTER_EXPLICA_MAX_S * fps)
        minimum = PRESENTER_MIN_FRAMES
    else:
        wanted = int(round(max(low, min(high, default)) * fps))
        minimum = int(round(low * fps))
    # Gatilho perto do fim: recua para caber o mínimo (sem passar do começo da cena).
    if length - start < minimum:
        start = max(0, length - minimum)
    height = presenter.video.height_explica if spec.mode == "explica" else presenter.video.height_reacao
    if is_presenter_stage(scene):
        # O palco do avatar (o cartão tipográfico que virou o apresentador explicando, `typographic`): ele é a cena,
        # do começo ao fim, grande; sem ele, a tela fica só com o fundo.
        start = 0
        wanted = max(wanted, length)
        height = max(height, PRESENTER_STAGE_HEIGHT)
    dur = min(wanted, length - start)
    if dur < PRESENTER_MIN_FRAMES:
        return None
    src = pose.render_file or pose.file
    out: dict[str, Any] = {
        "src": src,
        # O arquivo da pose tem nome fixo: a impressão do conteúdo muda o bloco (e a URL) quando o PNG é trocado.
        "rev": _file_rev(src),
        "from": start,
        "dur": dur,
        "mode": spec.mode,
        "side": _presenter_side(spec.side, pose.facing, resolved),
        "height": round(height, 4),
        "outline": presenter.video.outline_px,
    }
    if pose.id == "surpreso":
        out["punch"] = True
    return out


def resolve_scene(doc: ProjectDoc, style: StyleSpec, scene: Scene, lang: str, *, is_first: bool,
                  grammar: EditGrammar | None = None, pool: Pool | None = None) -> dict[str, Any]:
    """Escolhas visuais da cena (determinísticas pela semente da cena). `grammar`: a gramática efetiva no projeto com
    a camada de edição (a cena ganha `prov` e, nos efeitos por nível, `clean`); None: como antes. `pool`: o acervo,
    para saber o nível dos subplanos do acervo (a moldura de tela não vai sobre IA)."""
    media = doc.shown_media(scene)
    motion = scene_motion(doc, style, scene)
    if is_first:
        transition = "cut"
    else:
        transition = scene.transition_in or pick_weighted(style.edit.transitions, seed_from(doc.seed, scene.id, "transition"))
    text = localize_periods(scene.overlay_text.get(lang) or scene.overlay_text.get(doc.primary_language) or "", lang)
    out: dict[str, Any] = {
        "id": scene.id,
        "kind": scene.kind,
        "motion": motion,
        "transition": transition,
        "seed": seed_from(doc.seed, scene.id, scene.visual.variation),
        "look": scene.look.model_dump(),
        "text": text,
        "number": scene.number,
    }
    # Chaves novas só quando preenchidas: a cena antiga gera o mesmo dict (e o mesmo hash de bloco) de antes.
    card = scene.card.resolved(lang, doc.primary_language) if scene.card is not None else {}
    localize_card_periods(card, lang)
    if card.get("stamp") and scene.kind not in PANEL_KINDS:
        place = stamp_place(*image_framing(doc, scene))
        if place:
            card["stamp_at"] = place
    if scene.kind in ("chart", "map") and card.get("items"):
        _data_items(scene.kind, card, lang)
    if card:
        out["card"] = card
    focus = pick(scene.focus, FOCUS_POINTS)
    if focus:
        out["focus"] = focus
    elif media is not None and media.asset and pick(media.focus, FOCUS_POINTS) not in (None, "center"):
        # O recorte da foto centra no sujeito: a câmera também (ele fica na mesma posição relativa).
        out["focus"] = pick(media.focus, FOCUS_POINTS)
    frame = scene_frame(doc, style, scene)
    if frame:
        out["frame"] = frame
    keep = edit_resolve.keep_rect(media.rects) if media is not None and not media.video else None
    if keep:
        # A manchete da captura: zoom, pan, punch e zoom no retângulo nunca cortam a primeira letra (renderer).
        out["keep"] = keep
    _real_media_keys(doc, scene, lang, out)
    treatment = scene_treatment(doc, style, scene, has_news="news" in out, pool=pool)
    if treatment != "plain":
        out["treatment"] = treatment
        if treatment == "screen" and is_social_post(media):
            # Só o post de rede social vai na moldura de post (celular com coração e comentário): a foto do trailer
            # ou da matéria ali vira post que não existe (QA r4 do prj_gq4krrs11w, 1:06).
            out["post"] = True
        if is_first and treatment == "whiteboard":
            # Primeira cena (o gancho no feed): a lousa já começa com parte do desenho e desenha rápido.
            out["treatment_quick"] = True
    if grammar is not None:
        prov = prov_of_scene(scene, doc)
        out["prov"] = prov
        if prov != "ai" and ai_weight(scene, doc) > 0:
            out["bg_prov"] = "ai"  # cartão de dado sobre imagem de IA: o fundo desfocado conta no tempo de IA
        if grammar.effects_policy == "per_tier" and prov in edit_resolve.CLEAN_TIERS:
            out["clean"] = True
    return out


def scene_frame(doc: ProjectDoc, style: StyleSpec, scene: Scene) -> dict[str, Any] | None:
    """Reenquadramento da imagem fixada (Short com imagem 16:9 do longo): modo, foco (0 a 1), proporção da imagem e,
    no modo desfocado, a altura do centro da imagem inteira. None: sem reenquadramento, sem imagem fixada (a gerada
    já sai na proporção do vídeo), mídia real (o build já enquadra) ou imagem já na proporção do vídeo."""
    frame = scene.frame
    if frame is None or frame.vertical or not scene.visual.asset or doc.shown_media(scene) is not None:
        return None
    width, height = style.format.width, style.format.height
    video = width / height
    if abs(frame.aspect - video) / video < 0.02:
        return None
    mode = frame.mode or doc.frame_mode
    out: dict[str, Any] = {"mode": mode, "x": round(frame.x, 4), "y": round(frame.y, 4),
                           "aspect": round(frame.aspect, 4)}
    if mode == "blur":
        # A mesma altura da mídia real "contain" (`real_media.anchor_for`): longe da legenda no vídeo em pé.
        top = style.edit.captions.position == "top"
        out["anchor"] = 0.5 if height <= width else (0.60 if top else 0.40)
    return out


def _data_items(kind: str, card: dict[str, Any], lang: str) -> None:
    """Itens do gráfico e do mapa prontos para o renderer. No gráfico, os valores vão como texto: o renderer lê o
    número com a unidade e o separador de cada idioma ("1,200" em inglês, "1.200" em português). No mapa, só regiões
    que o renderer sabe desenhar (código normalizado, lido junto com as outras: "CA" ao lado de "US-TX" é a
    Califórnia), sem repetir e, sem rótulo, com o nome da região no idioma do vídeo; o destaque acompanha o item
    quando outro sai."""
    out: list[dict[str, Any]] = []
    highlight = card.pop("highlight", None)
    items = card["items"]
    codes = region_codes([(it.get("region"), it.get("label")) for it in items]) if kind == "map" else []
    seen: dict[str, int] = {}
    for index, item in enumerate(items):
        entry = dict(item)
        entry.pop("amount", None)
        if kind == "map":
            code = codes[index]
            if code is None or code in seen:
                if code is not None and index == highlight:
                    card["highlight"] = seen[code]
                continue
            seen[code] = len(out)
            entry["region"] = code
            entry["label"] = entry.get("label") or region_name(code, lang)
        else:
            entry.pop("region", None)
        if index == highlight:
            card["highlight"] = len(out)
        out.append(entry)
    if out:
        card["items"] = out
    else:
        card.pop("items")


def mark_treatment_continuations(scenes: list[dict[str, Any]]) -> None:
    """Cena que mostra a mesma imagem da anterior com o mesmo tratamento (em geral a que a reaproveita logo
    depois) continua o tratamento: `treatment_continue` leva a semente da cena que começou, e o renderer entra com
    o desenho pronto, o recorte já na mesa ou o aparelho já em cena (mesma moldura), só com o zoom no foco."""
    for prev, cur in zip(scenes, scenes[1:], strict=False):
        treatment = cur.get("treatment")
        if treatment and treatment == prev.get("treatment") and cur.get("src") and cur.get("src") == prev.get("src"):
            cur["treatment_continue"] = prev.get("treatment_continue", prev["seed"])


def scene_treatment(doc: ProjectDoc, style: StyleSpec, scene: Scene, *, has_news: bool = False,
                    pool: Pool | None = None) -> str:
    """Variação de família da cena de imagem (whiteboard, colagem, tela), sorteada pelos pesos do estilo.
    "plain" (imagem com câmera, sem chave na timeline) para os outros tipos de cena, para a cena com cartão
    de notícia (o cartão já é o desenho dela) e para os estilos sem variação.

    A tela (janela de navegador, celular ou post de feed com cursor que clica) nunca emoldura imagem de IA: ela
    simularia uma captura ou um post de verdade que não existe (ADR 0004). A IA sorteia entre os outros tratamentos
    (o mesmo sorteio, sem a tela)."""
    if scene.kind != "image" or has_news:
        return "plain"
    weights = treatment_pool(style)
    if weights and "screen" in weights and _shows_ai(doc, scene, pool):
        weights = {k: v for k, v in weights.items() if k != "screen"}
    if not weights or set(weights) == {"plain"}:
        return "plain"
    return pick_weighted(weights, seed_from(doc.seed, scene.id, "treatment"))


def _shows_ai(doc: ProjectDoc, scene: Scene, pool: Pool | None = None) -> bool:
    """A cena mostra imagem de IA: a dela ou a de qualquer subplano (o de IA, o item do acervo de IA ou arte de fã, a
    mídia de IA, o reaproveitamento de uma cena de IA), pela mesma origem do crédito (`_shot_owner`)."""
    own = (prov_of_scene(scene, doc), doc.shown_media(scene))
    if own[0] == "ai":
        return True
    return any(_shot_owner(doc, scene, shot, pool, own)[0] == "ai" for shot in scene.shots)


def image_framing(doc: ProjectDoc, scene: Scene) -> tuple[str | None, str | None]:
    """Plano e composição da imagem que a cena mostra (a própria ou a reaproveitada), já com a variação de
    "Outra imagem" (a mesma conta do prompt dirigido). (None, None) quando não se sabe: cena antiga (sem
    linguagem visual), sem direção de arte, foto de banco, upload, referência solta, mídia real."""
    root = doc.reuse_root(scene)
    if root is None or doc.art is None or root.visual.media is not None:
        return None, None
    visual = root.visual
    if visual.type != "ai_image" or not visual.language:
        return None, None
    shot, composition, _ = rotate_variant(visual.shot, visual.composition, visual.language, doc.art.languages, visual.variation)
    return shot, composition


def stamp_place(shot: str | None, composition: str | None) -> str | None:
    """Onde o carimbo solto fica para não cobrir o sujeito: do lado oposto a ele, na altura de 0,3 da tela
    ("left"/"right"), ou embaixo ("low") quando o sujeito ocupa o meio ou a metade de cima, para nunca cair num
    rosto na altura da cabeça. None: composição desconhecida, o renderer usa o padrão (à direita)."""
    if not composition:
        return None
    if composition == "right_third":
        return "left"
    if composition == "upper_half" or (composition == "center" and shot in PERSON_SHOTS):
        return "low"
    return "right"


def render_effects(style: StyleSpec, doc: ProjectDoc | None = None) -> list[dict[str, Any]]:
    """Efeitos do estilo; a gradação da direção de arte (`doc.art.grade`) troca o preset do efeito `grade`
    do estilo, com intensidade até `ART_GRADE_MAX`. Estilo sem efeito de cor continua sem."""
    effects = [e.model_dump() for e in style.edit.effects]
    grade = doc.art.grade if doc is not None and doc.art is not None else None
    if grade in GRADE_PRESETS:
        for effect in effects:
            if effect["type"] == "grade":
                effect["preset"] = grade
                effect["amount"] = min(effect["amount"], ART_GRADE_MAX)
                break
    return effects


def render_style(style: StyleSpec, doc: ProjectDoc | None = None) -> dict[str, Any]:
    """Subconjunto do estilo que o renderer usa (entra no hash dos blocos)."""
    return {
        "family": style.family.value,
        "families": [f.value for f in style.all_families()],
        "effects": render_effects(style, doc),
        "captions": style.edit.captions.model_dump(),
        "textCards": style.edit.text_cards.model_dump(),
        "zoomStrength": style.edit.zoom_strength,
        "transitionFrames": max(1, int(round(style.edit.transition_seconds * style.format.fps))),
        "progressBar": style.edit.progress_bar,
        "progressColor": style.edit.progress_color,
    }


# --------------------------------------------------------------------------------------------
# Blocos de render
# --------------------------------------------------------------------------------------------

CHUNK_AVG_SCENES = 6
CHUNK_MAX_SCENES = 12


def _is_boundary(scene_id: str) -> bool:
    value = int(hashlib.sha256(scene_id.encode("utf-8")).hexdigest()[:8], 16)
    return value % CHUNK_AVG_SCENES == 0


def chunk_timeline(timeline: dict[str, Any], renderer_version: str) -> list[dict[str, Any]]:
    """Divide a timeline em blocos definidos pelo conteúdo. Cada bloco tem props e um hash próprio."""
    scenes = timeline["scenes"]
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for scene in scenes:
        current.append(scene)
        if _is_boundary(scene["id"]) or len(current) >= CHUNK_MAX_SCENES:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    chunks = []
    for group in groups:
        start = group[0]["from"]
        duration = sum(s["durationInFrames"] for s in group)
        rel_scenes = [{**s, "from": s["from"] - start} for s in group]
        props = {
            "fps": timeline["fps"],
            "width": timeline["width"],
            "height": timeline["height"],
            "durationInFrames": duration,
            "style": timeline["style"],
            "scenes": rel_scenes,
            "isChunk": True,
            "lang": timeline["lang"],
        }
        key = hash_obj({"props": props, "renderer": renderer_version})
        chunks.append({"key": key, "from": start, "durationInFrames": duration, "scene_ids": [s["id"] for s in group], "props": props})
    return chunks
