"""Curadoria do acervo por IA (texto), entre a coleta e o storyboard.

A coleta de banco e de foto livre busca por palavra-chave, e a conferência por palavras (`media_pool.fits_scene`)
deixa passar o que só divide uma palavra com a fala. No QA dos 5 canais novos (25/11) entraram, como "material real":

- homônimo: o velório do político Marco Aurélio Garcia (crédito "PT - Partido dos Trabalhadores") no vídeo do imperador
  Marco Aurélio; a reunião da Fiocruz com a prefeitura de Olinda no vídeo de 1904;
- época errada: a foto aérea do Rio de hoje no gancho "Rio de Janeiro, 1904"; carros de 1987 (Audi de rali, VW Jetta)
  num vídeo sobre uma transmissão de TV de 1987, só porque o ano batia;
- lugar errado: o vídeo aéreo de Porto Alegre no lugar do Rio;
- foto genérica que casou por uma palavra: a placa acima de um vaso sanitário numa livraria de Chicago, a reunião de
  ministros do G20 para "fale com o seu banco", o rosto de uma mulher com o título "Brasil".

Um pedido por vídeo, com o tema, o briefing, um resumo do roteiro e uma linha por item de banco ou livre: o LLM diz
quais não servem para este vídeo e por quê. O item recusado sai do acervo antes de o storyboard escolher (e não volta
como reserva). Material do usuário, oficial e captura de página não passam por aqui (são a própria fonte). Sem LLM
(limite do plano, offline) a coleta segue como antes, com um aviso.
"""

from __future__ import annotations

import logging
from typing import Any

from studio.core.project.document import ProjectDoc
from studio.core.project.pool import Pool, PoolItem

log = logging.getLogger(__name__)

CURATE_TIERS = ("stock", "free")
"""Banco de imagens e foto livre (Commons, Openverse, Pexels): os níveis que vêm de busca por palavra-chave."""
MAX_ITEMS = 160
"""Itens por pedido (os de maior nota primeiro); o resto fica como está."""
SCRIPT_CHARS = 2400
"""Quanto do roteiro vai no pedido (o começo de cada segmento): o assunto, a época e os lugares."""

SYSTEM = """Você é o curador de imagens de um estúdio de vídeos narrados (canais sem rosto). Recebe o tema e o roteiro
de UM vídeo e uma lista de fotos e vídeos de banco/livres achados por busca de palavra-chave. A busca por palavra
traz muito lixo: o seu trabalho é dizer quais itens NÃO podem aparecer neste vídeo.

Recuse o item quando:
1. Homônimo: pessoa, lugar, empresa ou obra com o mesmo nome do assunto, mas que é outra coisa (o velório de um político
   chamado Marco Aurélio num vídeo do imperador romano; uma reunião de prefeitura que cita a Fiocruz num vídeo de 1904).
2. Época errada: o vídeo é sobre um tempo e o item claramente é de outro (foto aérea moderna num vídeo sobre 1904; um
   carro de 1987 num vídeo sobre uma transmissão de TV de 1987 só porque o ano bate). Paisagem natural, objeto atemporal
   e mapa podem servir se não mostram nada fora da época.
3. Lugar errado: outra cidade, outro país ou outro lugar do que a fala trata (Porto Alegre num vídeo do Rio).
4. Genérico que casou por uma palavra: o item não mostra o assunto do vídeo (placa de banheiro, evento corporativo,
   reunião de autoridades, foto de pessoa qualquer) e só divide uma palavra solta (o ano, a cidade, um nome) com a fala.
5. Título vago que não prova nada: uma palavra só ("Brasil", "1987"), nome de arquivo ("phone pix 075", "IMG_1234"),
   sem descrição do que aparece. Na dúvida, recuse: o vídeo tem outras saídas (mapa, cartão, imagem gerada).
6. Pessoa real identificável que não é o assunto do vídeo (retrato, close de rosto de desconhecido).
7. Animação, infográfico, explicativo ou tela de banco de imagens ("animation of bank", "how transactions work",
   "infographic", interface de app) quando o vídeo não é em inglês: eles trazem texto em inglês na tela (o espectador
   lê "DEPOSIT" num vídeo em português). Foto sem texto do mesmo assunto serve.

Aceite (não liste) o que mostra o assunto, o lugar, a época ou o objeto citados: o país e a cidade certos (paisagem,
monumento, rua), o objeto da fala, documento e mapa de época, e foto genérica coerente com a fala e a época (um rádio
antigo para um vídeo de rádio). Responda só com os ids recusados e um motivo curto em português. Não invente ids."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reject": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "reason": {"type": "string"}},
                "required": ["id", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["reject"],
    "additionalProperties": False,
}


QUERY_SYSTEM = """Você prepara buscas de FOTOS para um banco de imagens (Pexels, Openverse, Wikimedia), que só entende
bem inglês. Recebe o tema de um vídeo e os nomes que o roteiro cita (países, cidades, lugares, pessoas, obras, objetos).
Para cada nome, devolva a busca em inglês que acha uma foto do que é citado, com 1 a 5 palavras:
- lugar, país e pessoa: o nome em inglês ("Rússia" → "Russia"; "Pequim" → "Beijing"; "Terra Adélia" → "Adelie Land
  Antarctica"); se o nome sozinho for ambíguo, acrescente o contexto do vídeo ("Marco Aurélio" → "Marcus Aurelius
  statue"; "Max Headroom" → "Max Headroom 1987 broadcast");
- nunca troque o assunto e não invente nomes; o que já está em inglês fica igual."""

QUERY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "queries": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"label": {"type": "string"}, "query": {"type": "string"}},
                "required": ["label", "query"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["queries"],
    "additionalProperties": False,
}
QUERY_CACHE_KIND = "search_queries"


def english_topics(doc: ProjectDoc, topics: list[Any], *, job_id: str | None = None) -> list[Any]:
    """Os tópicos da coleta com a busca (`query`) em inglês: o banco de fotos acha "Russia" e "Beijing", não "Rússia" e
    "Pequim" (QA de 25/11: o Short dos fusos não tinha uma foto da França, da Rússia nem da China). O rótulo (`label`)
    fica no idioma do vídeo (é o que o storyboard lê). Vídeo em inglês, sem tópico ou sem LLM: os tópicos como vieram.
    A tradução fica em cache (os mesmos nomes no mesmo vídeo não pedem de novo)."""
    if not topics or (doc.primary_language or "").lower().startswith("en"):
        return topics
    from studio.core.graph.store import ArtifactStore
    from studio.core.hashing import hash_obj

    labels = [str(t.label) for t in topics]
    key = hash_obj({"labels": labels, "title": doc.title, "topic": doc.topic, "v": 1})
    store = ArtifactStore()
    cached = store.lookup(QUERY_CACHE_KIND, key)
    mapping: dict[str, str] = dict(cached.get("queries") or {}) if cached else {}
    if not cached:
        from studio.workers.pipeline.authoring import _llm

        prompt = (f"Vídeo: {doc.title}\nTema: {doc.topic or doc.title}\n\nNomes citados no roteiro:\n"
                  + "\n".join(f"- {label}" for label in labels))
        try:
            result, _provider = _llm("search_queries", QUERY_SYSTEM, prompt, QUERY_SCHEMA, {"labels": labels}, doc.id,
                                     job_id)
        except Exception as exc:  # noqa: BLE001 - sem tradução, a busca vai com o nome como está
            log.warning("tradução das buscas do acervo não rodou: %s", exc)
            return topics
        for entry in result.data.get("queries") or []:
            label, query = str(entry.get("label") or ""), " ".join(str(entry.get("query") or "").split())[:120]
            if label in labels and query:
                mapping[label] = query
        store.save(QUERY_CACHE_KIND, key, {"queries": mapping, "files": []}, "llm")
    return [type(t)(id=t.id, label=t.label, query=mapping.get(t.label) or t.query) for t in topics]


def candidates(pool: Pool) -> list[PoolItem]:
    """Os itens que a curadoria confere: banco e livre, os de maior nota primeiro, até `MAX_ITEMS`."""
    items = [i for i in pool.items if i.tier in CURATE_TIERS]
    return sorted(items, key=lambda i: -i.score)[:MAX_ITEMS]


def _line(item: PoolItem) -> str:
    desc = " ".join((item.desc or "").split())[:160] or "(sem descrição)"
    credit = " ".join((item.credit or "").split())[:70]
    size = f"{item.w}x{item.h}" if item.w and item.h else "?"
    tail = f" | crédito: {credit}" if credit else ""
    return f"{item.id} | {item.media} | {size} | busca: {item.topic or '-'} | {desc}{tail}"


def _script_digest(doc: ProjectDoc) -> str:
    """O começo de cada segmento, até `SCRIPT_CHARS`: o que o vídeo fala, quando e onde."""
    parts: list[str] = []
    budget = SCRIPT_CHARS
    for seg in doc.segments:
        text = " ".join(seg.text_for(doc.primary_language).split())
        if not text or budget <= 0:
            continue
        piece = text[: min(len(text), max(120, budget // max(1, len(doc.segments))))]
        parts.append(piece)
        budget -= len(piece)
    return "\n".join(parts)


def build_prompt(doc: ProjectDoc, items: list[PoolItem]) -> str:
    return (f"Vídeo: {doc.title}\nTema: {doc.topic or doc.title}\nBriefing: {' '.join((doc.brief or '').split())[:700]}\n\n"
            f"Roteiro (começo de cada trecho):\n{_script_digest(doc)}\n\n"
            "Itens (id | tipo | tamanho | busca que trouxe | descrição | crédito):\n" + "\n".join(_line(i) for i in items))


def apply_rejections(pool: Pool, rejected: list[dict[str, Any]], allowed: set[str]) -> tuple[Pool, list[str]]:
    """O acervo sem os itens recusados (só ids que foram pedidos) e o aviso com o que saiu, em português."""
    reasons: dict[str, str] = {}
    for entry in rejected:
        item_id = str(entry.get("id") or "").strip()
        if item_id in allowed and item_id not in reasons:
            reasons[item_id] = " ".join(str(entry.get("reason") or "sem relação com o vídeo").split())[:120]
    by_id = {i.id: i for i in pool.items}
    # O que a curadoria viu e aceitou fica marcado (`curated`): na cena que cita o tópico, vale sem prova por palavra.
    kept = [i.model_copy(update={"curated": True}) if i.id in allowed else i
            for i in pool.items if i.id not in reasons]
    if not reasons:
        return pool.model_copy(update={"items": kept}), []
    examples = "; ".join(f"\"{' '.join((by_id[i].desc or i).split())[:50]}\" ({why})"
                         for i, why in list(reasons.items())[:4])
    note = (f"Curadoria por IA: {len(reasons)} foto(s) e vídeo(s) de banco ficaram fora do acervo por não serem do "
            f"assunto, da época ou do lugar do vídeo. Ex.: {examples}.")
    return pool.model_copy(update={"items": kept}), [note]


def rejected_ids(doc: ProjectDoc, items: list[PoolItem], *, job_id: str | None = None) -> dict[str, str] | None:
    """Os itens que a curadoria recusa neste vídeo ({id: motivo}); None quando o LLM não rodou (limite do plano,
    sem conexão). Só ids da lista contam."""
    if not items:
        return {}
    from studio.workers.pipeline.authoring import _llm

    try:
        result, _provider = _llm("pool_curation", SYSTEM, build_prompt(doc, items), SCHEMA,
                                 {"items": len(items)}, doc.id, job_id)
    except Exception as exc:  # noqa: BLE001 - quem chama decide o que fazer sem a curadoria
        log.warning("curadoria por IA não rodou: %s", exc)
        return None
    allowed = {i.id for i in items}
    out: dict[str, str] = {}
    for entry in result.data.get("reject") or []:
        item_id = str(entry.get("id") or "").strip()
        if item_id in allowed and item_id not in out:
            out[item_id] = " ".join(str(entry.get("reason") or "sem relação com o vídeo").split())[:120]
    return out


def curate(doc: ProjectDoc, pool: Pool, *, job_id: str | None = None) -> tuple[Pool, list[str]]:
    """O acervo curado e os avisos. Falha do LLM não derruba a coleta: o acervo fica como veio, com aviso."""
    items = candidates(pool)
    if not items:
        return pool, []
    rejected = rejected_ids(doc, items, job_id=job_id)
    if rejected is None:
        return pool, ["A curadoria por IA do acervo não rodou nesta rodada (o limite do plano do Claude ou falta de "
                      "conexão): as fotos de banco passaram só pela conferência por palavras."]
    return apply_rejections(pool, [{"id": k, "reason": v} for k, v in rejected.items()], {i.id for i in items})
