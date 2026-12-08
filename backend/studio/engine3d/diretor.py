"""Diretor da encenação automática (fase 1 da ADR 0005).

Roteiro com o tempo de cada palavra + catálogo -> decupagem (pelo LLM do app, tarefa "encenacao3d") -> encenação.
O LLM só escolhe nomes do catálogo e palavras de corte; números (posição, ângulo, câmera) são do `compila`. Se a
decupagem vier com erro, o pedido volta com a lista de erros para ele corrigir (uma vez, por padrão).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from studio.engine3d import catalogo as K
from studio.engine3d import compila as CP

TAREFA = "encenacao3d"

SISTEMA = """Você é diretor de animação 3D de bonecos de blocos (estilo brinquedo, cabeça grande, rosto desenhado) para
vídeos curtos verticais (9:16) de humor. Você recebe o roteiro já narrado, palavra por palavra e numerado, e decide a
decupagem: quem é quem, onde cada cena acontece, onde cada um fica, onde a câmera corta e o que cada rosto e corpo faz.

Regras:
- Use só nomes do catálogo (cenários, marcas, poses, expressões, ações, cabelos, extras, objetos). Nome fora do
  catálogo é erro.
- Quem fala no roteiro (o nome entre colchetes) e aparece em cena entra no elenco com esse mesmo nome. "narrador" só
  entra no elenco se o roteiro fizer dele um personagem; senão é voz de fora e não aparece.
- Cada cena é um cenário com as pessoas nas marcas (cada pessoa uma vez, cada marca uma pessoa). A mesma pessoa pode
  estar em várias cenas. Marca "(sentado)" só aceita as poses de sentado e as de braços.
- Planos: o primeiro começa na palavra 0; cada um começa na palavra do corte, em ordem crescente, e dura pelo menos
  1 segundo (o melhor é entre 1,2 e 2,8 s: um plano novo a cada frase ou ideia). Corte quando muda quem fala, quando
  chega a piada ou a revelação e quando muda de lugar.
- Tipos de plano: "aberto" para abrir um lugar novo; "geral" para mostrar todo mundo; "medio" para uma ou duas
  pessoas; "close" para a fala importante e a reação; "ombro" na conversa, por cima do ombro de "de" olhando quem está
  em "foco". Quem fala fica em foco na maior parte do tempo; mostre a reação de quem ouve num close.
- Rostos: a expressão acompanha a emoção da fala. Para trocar no meio do plano (a reação na palavra da piada), ponha
  outro item com a palavra da troca; -1 vale desde o começo do plano. A expressão continua até você trocar.
- Ações: comédia física na palavra certa. Ação de "instante" usa de = ate; ação de "trecho" vai de uma palavra até
  outra (pode passar do corte).
- Poses: a pose pedida fica até outra troca. Objetos na mão ficam a cena toda.
- Elenco: cores em #RRGGBB, bem diferentes entre as pessoas e do cenário; roupa e cabelo que contam quem é a pessoa.
- Mostre a ideia absurda ao pé da letra sempre que der: é isso que faz rir.
- Clima, nuvem e chuva: só quando o roteiro fala de chuva, nuvem, tempestade ou raio. Tristeza, azar, medo e raiva
  aparecem no rosto, no corpo e na câmera, nunca numa nuvem nem em tempo fechado.
- Variedade: cada cena no lugar que a história pede (a rua só quando a história passa por ela); a mesma ação no
  máximo duas vezes no vídeo todo; alterne os tipos de plano.
Devolva só o JSON no formato pedido."""


def texto_catalogo() -> str:
    """O catálogo inteiro, em texto, para o pedido ao LLM."""
    linhas = ["CENÁRIOS (id: descrição | climas | marcas)"]
    for nome, cen in K.CENARIOS.items():
        climas = ", ".join(cen.climas) if cen.climas else "deixe vazio"
        marcas = "; ".join(f"{m} = {mk.descr}{' (sentado)' if CP._pernas_fixas(mk.pose) else ''}"
                           for m, mk in cen.marcas.items())
        linhas.append(f"- {nome}: {cen.descr} | climas: {climas} | marcas: {marcas}")

    def bloco(titulo: str, itens: dict) -> None:
        linhas.append("")
        linhas.append(titulo)
        for k, v in itens.items():
            linhas.append(f"- {k}: {v if isinstance(v, str) else v[0]}")

    bloco("POSES (em pé)", K.POSES_EM_PE)
    bloco("POSES DE SENTADO (só em marca sentada; as de braços também valem sentado)", K.POSES_SENTADO)
    bloco("EXPRESSÕES", {k: v for k, v in K.EXPRESSOES.items() if k in K.expressoes_validas()})
    linhas.append("")
    linhas.append("AÇÕES")
    for k, (descr, forma) in K.ACOES.items():
        linhas.append(f"- {k}: {descr} ({'instante: de = ate' if forma == 'instante' else 'trecho: de..ate'})")
    bloco("OBJETOS NA MÃO (\"objeto\" do lugar)", K.OBJETOS)
    bloco("NUVEM EM CIMA DE ALGUÉM (\"nuvens\" da cena; só se o roteiro falar de nuvem, chuva ou tempestade)", K.NUVENS)
    bloco("CABELOS", K.CABELOS)
    bloco("EXTRAS DE ROUPA", K.EXTRAS)
    bloco("PORTES", {k: f"escala {v}" for k, v in K.PORTES.items()})
    bloco("TIPOS DE PLANO", K.TIPOS_PLANO)
    bloco("MOVIMENTOS DE CÂMERA", K.MOVIMENTOS)
    linhas.append("")
    linhas.append('LADOS: "frente" (de frente para quem está em foco), "esquerda", "direita" (a câmera vai para esse '
                  'lado de quem está em foco)')
    return "\n".join(linhas)


def texto_fala(palavras: list[dict]) -> str:
    """Uma linha por fala: [quem] (início-fim s): 0:palavra 1:palavra ..."""
    linhas: list[str] = []
    atual: list[str] = []
    quem, ini, fim = None, 0.0, 0.0
    for i, w in enumerate(palavras):
        who = w.get("who") or "narrador"
        if who != quem and atual:
            linhas.append(f"[{quem}] ({ini:.1f}-{fim:.1f} s): {' '.join(atual)}")
            atual = []
        if not atual:
            quem, ini = who, float(w["start"])
        atual.append(f"{i}:{w['text']}")
        fim = float(w["end"])
    if atual:
        linhas.append(f"[{quem}] ({ini:.1f}-{fim:.1f} s): {' '.join(atual)}")
    return "\n".join(linhas)


def pedido(palavras: list[dict], dur: float, ideia: str = "") -> str:
    partes = [f"IDEIA DO VÍDEO: {ideia}" if ideia else "", f"DURAÇÃO: {dur:.1f} s, {len(palavras)} palavras",
              "ROTEIRO (palavras numeradas; o número é o que vai em 'palavra', 'de' e 'ate'):", texto_fala(palavras),
              "", "CATÁLOGO:", texto_catalogo()]
    return "\n".join(p for p in partes if p is not None)


def esquema() -> dict[str, Any]:
    """JSON Schema da decupagem nas regras do CLI do Claude: tudo obrigatório, nada além, sem nulo."""

    def obj(props: dict[str, Any]) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}

    def lista(item: dict[str, Any]) -> dict[str, Any]:
        return {"type": "array", "items": item}

    def enum(valores) -> dict[str, Any]:
        return {"type": "string", "enum": list(valores)}

    texto = {"type": "string"}
    inteiro = {"type": "integer"}
    climas = sorted({c for cen in K.CENARIOS.values() for c in cen.climas} | {""})
    poses = [*K.POSES_EM_PE, *K.POSES_SENTADO]
    return obj({
        "titulo": texto,
        "elenco": lista(obj({
            "nome": texto, "pele": texto, "cabelo": enum(K.CABELOS), "cor_cabelo": texto, "tronco": texto,
            "calca": texto, "sapato": texto, "manga": enum(("curta", "longa")), "extras": lista(enum(K.EXTRAS)),
            "porte": enum(K.PORTES),
        })),
        "cenas": lista(obj({
            "id": texto, "cenario": enum(K.CENARIOS), "clima": enum(climas),
            "lugares": lista(obj({"quem": texto, "marca": texto, "olha": texto, "objeto": enum(["", *K.OBJETOS])})),
            "nuvens": lista(obj({"quem": texto, "tipo": enum(K.NUVENS)})),
        })),
        "planos": lista(obj({
            "palavra": inteiro, "cena": texto, "tipo": enum(K.TIPOS_PLANO), "foco": lista(texto), "de": texto,
            "lado": enum(K.LADOS), "movimento": enum(K.MOVIMENTOS),
            "rostos": lista(obj({"quem": texto, "expressao": enum(sorted(K.expressoes_validas())),
                                 "palavra": inteiro})),
            "acoes": lista(obj({"quem": texto, "acao": enum(K.ACOES), "de": inteiro, "ate": inteiro})),
            "poses": lista(obj({"quem": texto, "pose": enum(poses)})),
        })),
    })


Chamada = Callable[[str, str, dict[str, Any], dict[str, Any]], dict[str, Any]]


def chamada_do_app(project_id: str | None = None, job_id: str | None = None) -> Chamada:
    """O LLM configurado no app (o mesmo dos roteiros), com custo registrado no projeto."""
    from studio.workers.pipeline import authoring

    def chama(sistema: str, texto: str, schema: dict[str, Any], contexto: dict[str, Any]) -> dict[str, Any]:
        res, _ = authoring._llm(TAREFA, sistema, texto, schema, contexto, project_id, job_id)
        return res.data

    return chama


def dirige(palavras: list[dict], dur: float, *, ideia: str = "", audio: str | None = None,
           chama: Chamada | None = None, correcoes: int = 1) -> tuple[dict, dict, list[str]]:
    """Pede a decupagem, corrige com o LLM se precisar e compila. Devolve (encenação, decupagem, avisos)."""
    chama = chama or chamada_do_app()
    contexto = {"palavras": palavras, "dur": dur, "ideia": ideia}
    texto = pedido(palavras, dur, ideia)
    schema = esquema()
    dados = chama(SISTEMA, texto, schema, contexto)
    for tentativa in range(correcoes + 1):
        try:
            dec = CP.Decupagem.model_validate(dados)
            erros = CP.valida(dec, palavras, dur)
        except ValueError as exc:  # fora do formato: vira erro para o LLM também
            dec, erros = None, [str(exc)]
        if not erros and dec is not None:
            break
        if tentativa == correcoes:
            if dec is None:
                raise CP.DecupagemInvalida(erros)
            break  # o compilador junta planos curtos e levanta o resto
        dados = chama(SISTEMA, texto + "\n\nSUA DECUPAGEM ANTERIOR:\n" + json.dumps(dados, ensure_ascii=False)
                      + "\n\nELA TEM ESTES ERROS; devolva a decupagem inteira corrigida:\n- " + "\n- ".join(erros),
                      schema, {**contexto, "erros": erros})
    enc, avisos = CP.compila(dec, palavras, dur, audio=audio)
    return enc, dados, avisos


Mira = Callable[[Path, "list[int] | None"], "dict[int, list[str]]"]


def ajusta_cameras(dec: CP.Decupagem, palavras: list[dict], dur: float, caminho: Path, *, audio: str | None = None,
                   rodadas: int = 3, mira: Mira | None = None,
                   log: Callable[[str], None] = print) -> tuple[dict, list[str]]:
    """Compila, confere as câmeras com raios no Blender e recalcula as que bateram em parede ou balcão (até
    `rodadas` vezes, só nos planos recusados). Grava a encenação em `caminho` e devolve (encenação, avisos), com o
    que não teve jeito nos avisos."""
    if mira is None:
        from studio.engine3d import motor

        def mira(arq: Path, planos: list[int] | None) -> dict[int, list[str]]:
            return motor.mira(arq, planos=planos, log=log)

    tentativas: dict[int, int] = {}
    checar: list[int] | None = None
    ultimo: dict[int, list[str]] = {}
    for rodada in range(rodadas + 1):
        enc, avisos = CP.compila(dec, palavras, dur, audio=audio, tentativas=tentativas)
        caminho.write_text(json.dumps(enc, ensure_ascii=False, indent=1), encoding="utf-8")
        res = mira(caminho, checar)
        ultimo.update(res)
        ruins = sorted(i for i, p in res.items() if p)
        if not ruins or rodada == rodadas:
            break
        log(f"câmera recusada em {len(ruins)} plano(s), recalculando: "
            + "; ".join(f"plano {i} ({', '.join(res[i])})" for i in ruins))
        for i in ruins:
            tentativas[i] = tentativas.get(i, 0) + 1
        checar = ruins
    sobra = [f"plano {i}: {'; '.join(p)}" for i, p in sorted(ultimo.items()) if p]
    return enc, avisos + sobra
