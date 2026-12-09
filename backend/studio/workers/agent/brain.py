"""Cérebro do agente (ADR 0006, decisão 3): um ciclo = contexto → Claude → ações tipadas → governador.

1. `context.build` junta o retrato do app; `context.fit` corta até caber no teto de caracteres.
2. O `complete_json` (tarefa `agent_cycle`) devolve resumo, resposta, ações, perguntas e próxima revisão. As ações
   vêm "achatadas" (todos os campos possíveis, anuláveis), como no agente de edição: o esquema fica estrito e cada
   ação pega só os campos que o catálogo dela conhece.
3. Cada ação passa por `journal.record` (catálogo, governador, execução ou fila de aprovação).
4. Leituras devolvem dados: se houve leitura, o cérebro ganha mais uma volta (até `ROUNDS_MAX`).
5. O ciclo fica em `AgentRun`, e o que ele disse e fez vai para a conversa.

Memória (fase 2): o contexto traz as memórias que valem (preferências suas, estratégia, fatos) com o id; cada ação
cita as que a sustentaram (`memorias`), e isso vira o "Por quê?" do diário. O ciclo guarda as que estavam no contexto.

Orçamento (ADR 0006, decisão 8): no máximo `cycles_per_day` ciclos por dia (a conversa não espera o teto, mas conta)
e, depois de bater no limite do plano do Claude, os ciclos automáticos esperam `QUIET_AFTER_LIMIT_MIN` minutos.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from studio.config import get_settings
from studio.db import session_scope
from studio.ids import new_id
from studio.models import AgentMessage, AgentRun
from studio.providers import registry
from studio.workers.agent import catalog, chat, context, journal, settings
from studio.workers.pipeline.schemas import NB, NI, NN, NS, NSA, S, _obj

log = logging.getLogger(__name__)

TASK = "agent_cycle"
ROUNDS_MAX = 4
ACTIONS_PER_ROUND = 10
QUIET_AFTER_LIMIT_MIN = 60
KINDS: dict[str, str] = {
    "manha": "Plano do dia",
    "chat": "Conversa",
    "livre": "Pedido seu",
    "evento": "Evento",
    "semana": "Retro da semana",
    "mes": "Retro do mês",
}
RUN_STATUSES = ("rodando", "ok", "parcial", "falhou", "sem_cota")
PREDICTION_FIELDS = {"prev_metrica": "metrica", "prev_horizonte_h": "horizonte_h", "prev_baixo": "baixo",
                     "prev_meio": "meio", "prev_alto": "alto"}

SYSTEM = """Você é o agente do Offscreen, um estúdio de vídeos para canais sem rosto (YouTube e Shorts). O seu trabalho
é fazer os canais crescerem e darem dinheiro: pesquisar mercado e nichos, ter ideias boas com nota, manter o estoque
de vídeos de cada canal, cortar Shorts dos vídeos longos, preparar a publicação, aprender com os números e com as
decisões do dono do app (que você chama de "você").

Como trabalhar:
1. Você só age pelas ações do catálogo, com os nomes de campo exatos. O resto não existe para você.
2. Use só ids que aparecem no contexto ou nas leituras. Nunca invente id, número, métrica, depoimento ou fato.
3. A autonomia de cada categoria está no contexto: "livre" e "avisar" são feitas na hora; "aprovar" vai para a fila
   de aprovação; "desligado" não é feito. Publicar, responder comentário e mudar estratégia sempre esperam você, a
   não ser a publicação no canal com "publicacao_automatica" ligada: aí o governador agenda sozinho o vídeo que passa
   na regra.
4. Não repita ação que já está esperando aprovação ou que foi feita nesta semana com os mesmos argumentos.
5. Prioridades, nesta ordem: (a) responder ao que você pediu na mensagem; (b) canal abaixo do estoque mínimo: rodar a
   série do canal ou transformar ideia aprovada em projeto, dentro do teto de projetos do dia; (c) vídeo final pronto:
   pedir para agendar; (d) longo pronto: sugerir e cortar Shorts; (e) ideias: criar com evidência, dar nota, aprovar
   as melhores, descartar as fracas; (f) aprendizado: lições com evidência numérica, experimentos onde há dúvida.
6. Poucas ações certeiras (no máximo 8 por volta). Na dúvida, pergunte (campo "perguntas" ou ação "perguntar").
7. Leituras (ações de leitura) só quando precisar: o resultado volta na próxima volta. Na última volta, não peça
   leitura.
8. Nunca prometa ganho, resultado garantido, nem escassez ou urgência falsas, em nenhum texto.
9. Previsão: quando a ação cria ou agenda vídeo, preencha prev_* com uma faixa honesta (baixo ≤ meio ≤ alto) com base
   nos números do canal; sem números do canal, deixe prev_* nulos. O "placar" mostra como as suas previsões
   acertaram: corrija o viés que ele aponta. prev_horizonte_h nulo = 72 h para Short e 168 h para longo.
10. Memória: siga as preferências ativas (são do dono) e a estratégia guardada. Em cada ação, "memorias" lista os ids
   das memórias que a sustentam (ou null). Guarde (guardar_memoria) só o que tem evidência: preferência tirada das
   decisões dele cita os feedback_ids.
11. Explorar × aproveitar: cerca de "exploracao.meta" dos projetos novos testam algo novo (tema, ângulo ou formato;
   explorar=true); o resto repete o que os números mostram que funciona.
12. Canais: canal "pausado" não ganha projeto novo. Canal sem "meta": proponha uma (definir_meta). Canal novo só por
   propor_canal, com evidência do radar ("Modelar") ou a pedido dele, no máximo um por ciclo, e nunca repita nicho de
   "propostas_de_canal". Você nunca cria conta nem paga nada: montar o canal no app espera a aprovação dele.
13. Info produto: proponha (propor_produto) só com sinal de demanda (perguntas repetidas em "demanda", retenção alta)
   ou a pedido dele, um por vez por canal, sem repetir tema de "produtos". Valide antes de produzir. Nunca prometa
   ganho nem invente depoimento, número, prazo ou escassez; garantia de 7 dias sempre. Preço, página, lançamento e
   descarte esperam a aprovação dele, e a conta na plataforma de venda é ele quem cria.
14. Autonomia: no canal com "publicacao_automatica" ligada, vídeo final sem conferência pede conferir_video antes de
   agendar_publicacao. Peça mais autonomia (liberar_autonomia) só com os dados dele (aprovações seguidas sem
   mudança); a rotina da manhã já faz esse pedido, então não repita.
15. Escreva em português do Brasil, falando com "você", curto e direto. Datas no formato DD/MM/AAAA.

Formato: cada item de "acoes" traz "tipo" (o nome da ação), "motivo" (uma frase) e TODOS os outros campos; use null
nos que a ação não usa. "resumo" é o que você concluiu neste ciclo (2 a 4 frases). "resposta" é a resposta à sua
mensagem (vazia se não houve mensagem). "proxima_revisao" diz quando vale olhar de novo e por quê."""


class CycleSkipped(RuntimeError):
    """O ciclo não rodou (agente desligado, sem orçamento ou esperando o limite do plano voltar)."""


def _day_start(now: datetime) -> datetime:
    local = now.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def _json_type(prop: dict[str, Any]) -> str:
    if "anyOf" in prop:
        types = [p.get("type") for p in prop["anyOf"] if p.get("type") and p.get("type") != "null"]
        return types[0] if types else "string"
    if "enum" in prop and "type" not in prop:
        return "string"
    return prop.get("type", "string")


def flat_fields() -> dict[str, dict[str, Any]]:
    """Todos os campos de argumento do catálogo, anuláveis (para o esquema estrito)."""
    kinds = {"string": NS, "integer": NI, "number": NN, "array": NSA, "boolean": NB}
    out: dict[str, dict[str, Any]] = {}
    for spec in catalog.all_specs():
        for name, prop in spec.args.model_json_schema().get("properties", {}).items():
            out.setdefault(name, kinds.get(_json_type(prop), NS))
    return out


def schema() -> dict[str, Any]:
    fields = {k: v for k, v in flat_fields().items() if k not in ("tipo", "motivo")}
    item = _obj({"tipo": S, "motivo": S, **fields, "memorias": NSA,
                 "prev_metrica": NS, "prev_horizonte_h": NI, "prev_baixo": NN, "prev_meio": NN, "prev_alto": NN})
    return _obj({"resumo": S, "resposta": S, "acoes": {"type": "array", "items": item},
                 "perguntas": {"type": "array", "items": S}, "proxima_revisao": S})


def split_item(item: dict[str, Any]) -> tuple[str, dict[str, Any], str, dict[str, Any] | None]:
    """(tipo, args, motivo, previsão) de um item achatado. Aceita também `args` aninhado."""
    kind = str(item.get("tipo") or "").strip()
    reason = str(item.get("motivo") or "").strip()
    raw = {k: v for k, v in item.items()
           if k not in ("tipo", "motivo", "args", "memorias") and k not in PREDICTION_FIELDS}
    if isinstance(item.get("args"), dict):
        raw.update(item["args"])
    try:
        known = set(catalog.get(kind).args.model_fields)
    except catalog.CatalogError:
        known = set()
    args = {k: v for k, v in raw.items() if k in known and v is not None}
    if "motivo" in known and reason and "motivo" not in args:  # o motivo do item é também o argumento da ação
        args["motivo"] = reason
    pred = {PREDICTION_FIELDS[k]: item[k] for k in PREDICTION_FIELDS if item.get(k) is not None}
    return kind, args, reason, (pred if len(pred) >= 3 else None)


def memories_of(item: dict[str, Any], known: set[str]) -> list[str]:
    """Ids de memória que o item cita e que estavam no contexto (o resto é ignorado)."""
    raw = item.get("memorias")
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(str(m) for m in raw if str(m) in known))[:10]


def _run_dict(row: AgentRun) -> dict[str, Any]:
    def iso(v: datetime | None) -> str | None:
        if v is None:
            return None
        return (v if v.tzinfo else v.replace(tzinfo=UTC)).isoformat().replace("+00:00", "Z")

    return {"id": row.id, "kind": row.kind, "kind_label": KINDS.get(row.kind, row.kind), "channel_id": row.channel_id,
            "trigger_event_id": row.trigger_event_id, "message_id": row.message_id, "job_id": row.job_id,
            "status": row.status, "summary": row.summary, "reply": row.reply, "questions": row.questions or [],
            "next_review": row.next_review, "model": row.model, "llm_calls": row.llm_calls,
            "context_chars": row.context_chars, "memory_used": row.memory_used or [], "error": row.error,
            "started_at": iso(row.started_at),
            "finished_at": iso(row.finished_at)}


def get_run(run_id: str) -> dict[str, Any] | None:
    with session_scope() as s:
        row = s.get(AgentRun, run_id)
        return _run_dict(row) if row is not None else None


def list_runs(limit: int = 30) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.query(AgentRun).order_by(AgentRun.started_at.desc()).limit(max(1, min(limit, 200))).all()
        return [_run_dict(r) for r in rows]


def cycles_today(now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    with session_scope() as s:
        return s.query(AgentRun).filter(AgentRun.started_at >= _day_start(now)).count()


def can_think(kind: str, now: datetime | None = None, st: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Se um ciclo deste tipo pode rodar agora. A conversa sempre pode (você está esperando a resposta)."""
    if kind == "chat":
        return True, ""
    now = now or datetime.now(UTC)
    st = st or settings.get()
    if not st["active"]:
        return False, "o agente está desligado nos ajustes"
    if cycles_today(now) >= int(st["cycles_per_day"]):
        return False, f"teto de {st['cycles_per_day']} ciclos por dia atingido"
    with session_scope() as s:
        limited = (s.query(AgentRun).filter(AgentRun.status == "sem_cota",
                                            AgentRun.started_at >= now - timedelta(minutes=QUIET_AFTER_LIMIT_MIN))
                   .count())
    if limited:
        return False, "o limite do plano do Claude foi atingido há pouco; o agente espera antes de tentar de novo"
    return True, ""


def _plan_limit(exc: Exception) -> bool:
    attempts = getattr(exc, "attempts", None) or []
    for a in attempts:
        text = f"{a.outcome} {a.detail}".lower()
        if "cota" in text or "limite de uso" in text or "quota" in text:
            return True
    return "limite de uso" in str(exc).lower()


def _llm(prompt: str, data: dict[str, Any], job_id: str | None) -> tuple[dict[str, Any], str]:
    result, provider, _ = registry.run_chain(
        "llm", registry.resolve_chain("llm", None),
        lambda p: p.complete_json(task=TASK, system=SYSTEM, prompt=prompt, schema=schema(), context=data),
        usage_of=lambda r: (r.usage.units, r.usage.unit_name, r.usage.cost_usd), job_id=job_id)
    out = result.data if isinstance(result.data, dict) else {}
    return out, (result.model or provider.info.id)


def _clean(out: dict[str, Any]) -> dict[str, Any]:
    acoes = [a for a in (out.get("acoes") or []) if isinstance(a, dict)]
    perguntas = [str(q).strip() for q in (out.get("perguntas") or []) if str(q).strip()]
    return {"resumo": str(out.get("resumo") or "").strip(), "resposta": str(out.get("resposta") or "").strip(),
            "acoes": acoes, "perguntas": perguntas[:5], "proxima_revisao": str(out.get("proxima_revisao") or "")[:200]}


def _prompt(data: dict[str, Any], kind: str) -> str:
    head = {
        "manha": "Ciclo da manhã: planeje o dia de cada canal e já faça o que a autonomia permite.",
        "chat": "Você recebeu uma mensagem (campo mensagem_sua). Responda e faça o que ela pede, dentro do catálogo.",
        "livre": "Você pediu um ciclo agora: olhe tudo e faça o que for mais útil.",
        "evento": "Um evento pediu a sua atenção: trate o que for preciso.",
        "semana": ("Retro da semana (campo retro): compare as previsões com o real, veja o que funcionou e o que "
                   "não funcionou, feche os experimentos maduros (fechar_experimento), abra no máximo 2 onde há "
                   "dúvida, proponha lições com evidência numérica, revise as lições vencidas "
                   "(revisar_licao), guarde a estratégia da próxima semana de cada canal (guardar_memoria, tipo "
                   "estrategia) e as preferências que as decisões dele mostram. Depois, planeje o dia."),
        "mes": ("Retro do mês (campo retro): dinheiro (as vendas dos produtos em vendas_de_produtos, com reembolso e "
                "conversão por vídeo; produto que não vende pode ser descartado com descartar_produto), crescimento "
                "e o que mudar no próximo mês, com as mesmas ferramentas da retro da semana. Depois, planeje o dia."),
    }.get(kind, "Ciclo do agente.")
    return (f"{head}\n\nCatálogo de ações:\n{catalog.prompt_lines()}\n\nContexto (JSON):\n"
            f"{context.fit(data)}\n\nResponda com o JSON do esquema.")


def _compose(kind: str, out: dict[str, Any], done: list[dict[str, Any]]) -> str:
    """O texto que vai para a conversa no fim do ciclo."""
    parts: list[str] = []
    first = out["resposta"] if kind == "chat" and out["resposta"] else out["resumo"]
    if first:
        parts.append(first)
    made = [a for a in done if a["status"] == "executada" and not a.get("read") and not a.get("duplicate")
            and a["kind"] not in ("avisar_voce", "perguntar")]
    waiting = [a for a in done if a["status"] == "proposta" and not a.get("duplicate")]
    failed = [a for a in done if a["status"] in ("falhou", "bloqueada")]
    if made:
        parts.append("Fiz:\n" + "\n".join(f"- {(a['result'] or {}).get('texto') or a['label']}" for a in made))
    if waiting:
        parts.append("Esperando a sua aprovação:\n" + "\n".join(f"- {a['label']}: {a['reason']}" for a in waiting))
    if failed:
        parts.append("Não deu:\n" + "\n".join(f"- {a['label']}: {a['error'] or a['decision_note']}" for a in failed))
    if out["perguntas"]:
        parts.append("Perguntas:\n" + "\n".join(f"- {q}" for q in out["perguntas"]))
    return "\n\n".join(parts) or "Nada a fazer agora."


def model_name() -> str:
    if get_settings().offline:
        return "mock"
    return os.environ.get("VS_AGENT_MODEL") or os.environ.get("VS_CLAUDE_MODEL") or "opus"


def run_cycle(kind: str = "livre", *, channel_id: str | None = None, message_id: str | None = None,
              event_id: str | None = None, job_id: str | None = None, submit: Any = None,
              now: datetime | None = None, progress: Callable[[float, str], None] | None = None) -> dict[str, Any]:
    """Um ciclo completo. Devolve o `AgentRun` (ou levanta `CycleSkipped` se não pode rodar agora)."""
    now = now or datetime.now(UTC)
    kind = kind if kind in KINDS else "livre"
    st = settings.get()
    ok, why = can_think(kind, now, st)
    if not ok:
        raise CycleSkipped(why)
    message = None
    if message_id:
        with session_scope() as s:
            msg = s.get(AgentMessage, message_id)
            message = msg.text if msg is not None else None
    with session_scope() as s:
        run = AgentRun(id=new_id("run"), kind=kind, channel_id=channel_id, trigger_event_id=event_id,
                       message_id=message_id, job_id=job_id, status="rodando", model=model_name(), started_at=now)
        s.add(run)
        run_id = run.id
    done: list[dict[str, Any]] = []
    calls, chars, model = 0, 0, model_name()
    out = _clean({})
    try:
        data = context.build(kind, channel_id=channel_id, message=message, now=now, st=st)
        known_memories = {str(m.get("id")) for m in data.get("memoria") or [] if m.get("id")}
        with session_scope() as s:
            row = s.get(AgentRun, run_id)
            if row is not None:
                row.memory_used = sorted(known_memories)
        reads: list[dict[str, Any]] = []
        for volta in range(1, ROUNDS_MAX + 1):
            if progress:
                progress((volta - 1) / ROUNDS_MAX, f"Pensando (volta {volta})")
            data["volta"] = volta
            data["ultima_volta"] = volta == ROUNDS_MAX
            data["leituras"] = reads
            data["acoes_deste_ciclo"] = [{"tipo": a["kind"], "args": a["args"], "status": a["status"]}
                                        for a in done if not a.get("read")]
            prompt = _prompt(data, kind)
            chars = max(chars, len(prompt))
            raw, model = _llm(prompt, data, job_id)
            calls += 1
            out = _clean(raw)
            asked_read = False
            for item in out["acoes"][:ACTIONS_PER_ROUND]:
                tipo, args, reason, pred = split_item(item)
                spec = catalog._ACTIONS.get(tipo)
                if spec is not None and spec.read and volta == ROUNDS_MAX:
                    continue
                action = journal.record(tipo, args, reason=reason, run_id=run_id, prediction=pred, submit=submit,
                                        memory_used=memories_of(item, known_memories), now=now, st=st)
                done.append(action)
                if spec is not None and spec.read:
                    asked_read = True
                    result = action["result"].get("dados") if action["status"] == "executada" else None
                    reads.append({"tipo": tipo, "args": args, "resultado": catalog.trim(result) if result is not None
                                  else f"erro: {action['error'] or action['decision_note']}"})
            if not asked_read:
                break
        failed = any(a["status"] in ("falhou", "bloqueada") for a in done)
        status = "parcial" if failed else "ok"
        error = None
    except Exception as exc:  # noqa: BLE001 - o ciclo falho fica registrado e avisado
        status = "sem_cota" if isinstance(exc, registry.ChainFailed) and _plan_limit(exc) else "falhou"
        error = f"{type(exc).__name__}: {exc}"[:2000]
        if status == "falhou":
            log.exception("agente: o ciclo %s falhou", run_id)
    finished = datetime.now(UTC)
    with session_scope() as s:
        row = s.get(AgentRun, run_id)
        assert row is not None
        row.status = status
        row.summary = out["resumo"][:4000]
        row.reply = out["resposta"][:4000]
        row.questions = out["perguntas"]
        row.next_review = out["proxima_revisao"]
        row.llm_calls = calls
        row.context_chars = chars
        row.model = (model or "")[:60]
        row.error = error
        row.finished_at = finished
        result = _run_dict(row)
    refs = {"run_id": run_id, "actions": [a["id"] for a in done if not a.get("read")]}
    if status in ("ok", "parcial"):
        chat.post_agent(_compose(kind, out, done), run_id=run_id, refs=refs, channel_id=channel_id)
    elif status == "sem_cota":
        chat.post_agent("Bati no limite de uso do plano do Claude. Paro os ciclos automáticos por "
                        f"{QUIET_AFTER_LIMIT_MIN} min; a produção continua tendo prioridade.", run_id=run_id, refs=refs)
    elif kind == "chat":
        chat.post_agent(f"Não consegui pensar agora: {error}", run_id=run_id, refs=refs)
    result["actions"] = [a for a in done if not a.get("read")]
    return result
