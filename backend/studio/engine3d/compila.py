"""Compilador da encenação automática (fase 1 da ADR 0005).

O diretor (LLM) devolve uma decupagem: elenco, cenas (cenário do catálogo e quem fica em qual marca) e planos (em que
palavra corta, tipo de plano, quem está em foco, rostos, ações e poses). Aqui ela é conferida contra o catálogo, com
erros em português que voltam para o diretor corrigir, e vira a encenação que o motor renderiza: posições e ângulos das
marcas, poses compostas (pernas da marca + braços pedidos), eventos nas palavras certas, rostos com piscadas e a câmera
de cada plano (`camera.enquadra`).
"""
from __future__ import annotations

import math
import random
import re

from pydantic import BaseModel, ConfigDict

from studio.engine3d import camera, formato
from studio.engine3d import catalogo as K

PLANO_MIN = 0.9  # s; menos que isso o olho não acompanha o corte
PLANO_MAX = 7.0  # s; mais que isso fica parado demais (aviso)
NOME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
COR = re.compile(r"^#[0-9A-Fa-f]{6}$")
CHUVA_NO_TEXTO = re.compile(r"chuv|chov|nuvem|nuvens|tempestade|temporal|trov[ãaoõ]|raio|rel[âa]mpag|garoa|aguaceiro|"
                            r"dil[úu]vio|enchente|alag", re.IGNORECASE)
"""Palavras do roteiro que pedem chuva. Sem nenhuma delas, nuvem em cima de alguém e tempo de tempestade saem da
encenação: o diretor punha nuvem de chuva no narrador triste em todo vídeo (os 3 de 05/12)."""


def fala_de_chuva(palavras: list[dict]) -> bool:
    return bool(CHUVA_NO_TEXTO.search(" ".join(str(w["text"]) for w in palavras)))


class _D(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Figura(_D):
    nome: str
    pele: str
    cabelo: str
    cor_cabelo: str
    tronco: str
    calca: str
    sapato: str
    manga: str
    extras: list[str]
    porte: str


class Lugar(_D):
    quem: str
    marca: str
    olha: str  # "" = para onde a marca olha; "camera"; ou o nome de outra pessoa da cena
    objeto: str  # "" ou um de catalogo.OBJETOS


class NuvemD(_D):
    quem: str
    tipo: str


class CenaD(_D):
    id: str
    cenario: str
    clima: str  # "" = o primeiro do cenário
    lugares: list[Lugar]
    nuvens: list[NuvemD]


class RostoD(_D):
    quem: str
    expressao: str
    palavra: int  # -1 = desde o começo do plano


class AcaoD(_D):
    quem: str
    acao: str
    de: int
    ate: int  # = de, nas ações de um instante


class PoseD(_D):
    quem: str
    pose: str


class PlanoD(_D):
    palavra: int
    cena: str
    tipo: str
    foco: list[str]
    de: str  # no "ombro": por cima do ombro de quem
    lado: str
    movimento: str
    rostos: list[RostoD]
    acoes: list[AcaoD]
    poses: list[PoseD]


class Decupagem(_D):
    titulo: str
    elenco: list[Figura]
    cenas: list[CenaD]
    planos: list[PlanoD]


class DecupagemInvalida(ValueError):
    def __init__(self, erros: list[str]):
        super().__init__("\n".join(erros))
        self.erros = erros


# ---------------------------------------------------------------------------------------------------- conferência
def _lista(nomes) -> str:
    return ", ".join(nomes)


def _pernas_fixas(pose: str) -> bool:
    return any(j.startswith(("quadril", "joelho")) for j in K.POSES[pose])


def _duracoes(planos: list[PlanoD], palavras: list[dict], dur: float) -> list[float]:
    n = len(palavras)
    out = []
    for i, p in enumerate(planos):
        ini = 0.0 if i == 0 else palavras[min(p.palavra, n - 1)]["start"]
        prox = planos[i + 1].palavra if i + 1 < len(planos) else n
        fim = palavras[prox]["start"] if prox < n else dur
        out.append(fim - ini)
    return out


def valida(dec: Decupagem, palavras: list[dict], dur: float, curtos: bool = True) -> list[str]:
    """Erros da decupagem contra o catálogo e a fala, um por linha, para o diretor corrigir."""
    e: list[str] = []
    n = len(palavras)
    nomes: set[str] = set()
    for i, f in enumerate(dec.elenco):
        onde = f"elenco[{i}] ({f.nome})"
        if not NOME.match(f.nome):
            e.append(f"{onde}: nome em minúsculas, sem acento nem espaço (ex.: 'ana', 'seu_jorge')")
        if f.nome in nomes:
            e.append(f"{onde}: nome repetido")
        nomes.add(f.nome)
        for campo in ("pele", "cor_cabelo", "tronco", "calca", "sapato"):
            if not COR.match(getattr(f, campo)):
                e.append(f"{onde}.{campo}: cor no formato #RRGGBB")
        if f.cabelo not in K.CABELOS:
            e.append(f"{onde}.cabelo: {f.cabelo!r} não existe; use um de: {_lista(K.CABELOS)}")
        if f.manga not in ("curta", "longa"):
            e.append(f"{onde}.manga: 'curta' ou 'longa'")
        for x in f.extras:
            if x not in K.EXTRAS:
                e.append(f"{onde}.extras: {x!r} não existe; use só: {_lista(K.EXTRAS)}")
        if f.porte not in K.PORTES:
            e.append(f"{onde}.porte: use um de: {_lista(K.PORTES)}")
    for who in dict.fromkeys(w.get("who") or "narrador" for w in palavras):
        if who != "narrador" and who not in nomes:
            e.append(f"elenco: {who!r} fala no roteiro e tem de estar no elenco com esse mesmo nome")
    cenas: dict[str, CenaD] = {}
    marca_de: dict[tuple[str, str], K.Marca] = {}
    for i, c in enumerate(dec.cenas):
        onde = f"cenas[{i}] ({c.id})"
        if not NOME.match(c.id):
            e.append(f"{onde}: id em minúsculas, sem acento nem espaço")
        if c.id in cenas:
            e.append(f"{onde}: id repetido")
        cenas[c.id] = c
        cen = K.CENARIOS.get(c.cenario)
        if cen is None:
            e.append(f"{onde}.cenario: {c.cenario!r} não existe; use um de: {_lista(K.CENARIOS)}")
            continue
        if c.clima and c.clima not in cen.climas:
            e.append(f"{onde}.clima: {c.clima!r} não vale em {c.cenario}; "
                     + (f"use um de: {_lista(cen.climas)}" if cen.climas else "deixe vazio"))
        if not c.lugares:
            e.append(f"{onde}: ninguém em cena")
        presentes: set[str] = set()
        ocupadas: set[str] = set()
        for j, lg in enumerate(c.lugares):
            o2 = f"{onde}.lugares[{j}]"
            if lg.quem not in nomes:
                e.append(f"{o2}: {lg.quem!r} não está no elenco")
            if lg.quem in presentes:
                e.append(f"{o2}: {lg.quem!r} já está nesta cena")
            if lg.marca not in cen.marcas:
                e.append(f"{o2}.marca: {lg.marca!r} não existe em {c.cenario}; use uma de: {_lista(cen.marcas)}")
            elif lg.marca in ocupadas:
                e.append(f"{o2}.marca: {lg.marca!r} já está ocupada nesta cena")
            else:
                marca_de[(c.id, lg.quem)] = cen.marcas[lg.marca]
            presentes.add(lg.quem)
            ocupadas.add(lg.marca)
            if lg.objeto and lg.objeto not in K.OBJETOS:
                e.append(f"{o2}.objeto: {lg.objeto!r} não existe; use '' ou um de: {_lista(K.OBJETOS)}")
        for j, lg in enumerate(c.lugares):
            if lg.olha not in ("", "camera") and (lg.olha not in presentes or lg.olha == lg.quem):
                e.append(f"{onde}.lugares[{j}].olha: use '', 'camera' ou o nome de outra pessoa desta cena")
        for j, nv in enumerate(c.nuvens):
            if nv.quem not in presentes:
                e.append(f"{onde}.nuvens[{j}]: {nv.quem!r} não está nesta cena")
            if nv.tipo not in K.NUVENS:
                e.append(f"{onde}.nuvens[{j}].tipo: use um de: {_lista(K.NUVENS)}")
    if not dec.planos:
        e.append("planos: nenhum plano")
        return e
    expressoes = K.expressoes_validas()
    usadas: set[str] = set()
    anterior = -1
    for i, p in enumerate(dec.planos):
        onde = f"planos[{i}] (palavra {p.palavra})"
        if i == 0 and p.palavra != 0:
            e.append(f"{onde}: o primeiro plano começa na palavra 0")
        if not 0 <= p.palavra < n:
            e.append(f"{onde}: palavra fora da fala (0..{n - 1})")
            continue
        if p.palavra <= anterior:
            e.append(f"{onde}: a palavra tem de ser maior que a do plano anterior ({anterior})")
        anterior = max(anterior, p.palavra)
        c = cenas.get(p.cena)
        if c is None:
            e.append(f"{onde}.cena: {p.cena!r} não existe; use uma de: {_lista(cenas)}")
            continue
        usadas.add(p.cena)
        presentes = {lg.quem for lg in c.lugares}
        if p.tipo not in K.TIPOS_PLANO:
            e.append(f"{onde}.tipo: use um de: {_lista(K.TIPOS_PLANO)}")
        if p.lado not in K.LADOS:
            e.append(f"{onde}.lado: use um de: {_lista(K.LADOS)}")
        if p.movimento not in K.MOVIMENTOS:
            e.append(f"{onde}.movimento: use um de: {_lista(K.MOVIMENTOS)}")
        for x in p.foco:
            if x not in presentes:
                e.append(f"{onde}.foco: {x!r} não está na cena {p.cena}")
        if p.tipo != "aberto" and not p.foco:
            e.append(f"{onde}.foco: diga quem está em foco")
        if p.tipo == "ombro":
            if p.de not in presentes or p.de in p.foco[:1]:
                e.append(f"{onde}.de: no plano 'ombro', diga por cima do ombro de quem (outra pessoa da cena)")
        elif p.de:
            e.append(f"{onde}.de: só vale no plano 'ombro'; deixe vazio")
        fim = dec.planos[i + 1].palavra if i + 1 < len(dec.planos) else n
        for r in p.rostos:
            if r.quem not in presentes:
                e.append(f"{onde}.rostos: {r.quem!r} não está na cena {p.cena}")
            if r.expressao not in expressoes:
                e.append(f"{onde}.rostos ({r.quem}): expressão {r.expressao!r} não existe; use uma de: "
                         f"{_lista(sorted(expressoes))}")
            if r.palavra != -1 and not p.palavra <= r.palavra < fim:
                e.append(f"{onde}.rostos ({r.quem}): palavra {r.palavra} fora do plano ({p.palavra}..{fim - 1}); "
                         "use -1 para desde o começo do plano")
        for a in p.acoes:
            if a.quem not in presentes:
                e.append(f"{onde}.acoes: {a.quem!r} não está na cena {p.cena}")
            if a.acao not in K.ACOES:
                e.append(f"{onde}.acoes ({a.quem}): ação {a.acao!r} não existe; use uma de: {_lista(K.ACOES)}")
            if not p.palavra <= a.de < fim:
                e.append(f"{onde}.acoes ({a.quem}, {a.acao}): 'de' ({a.de}) fora do plano ({p.palavra}..{fim - 1})")
            if not a.de <= a.ate < n:
                e.append(f"{onde}.acoes ({a.quem}, {a.acao}): 'ate' ({a.ate}) tem de ficar entre 'de' e {n - 1}")
            m = marca_de.get((p.cena, a.quem))
            if a.acao == "digita" and (m is None or m.pose != "digitando"):
                e.append(f"{onde}.acoes ({a.quem}): 'digita' só para quem está sentado à mesa")
        for po in p.poses:
            m = marca_de.get((p.cena, po.quem))
            if po.quem not in presentes:
                e.append(f"{onde}.poses: {po.quem!r} não está na cena {p.cena}")
            elif m is not None and _pernas_fixas(m.pose):
                if po.pose not in K.POSES_EM_PE and po.pose not in K.POSES_SENTADO:
                    e.append(f"{onde}.poses ({po.quem}): {po.pose!r} não existe; use uma de: "
                             f"{_lista([*K.POSES_SENTADO, *K.POSES_EM_PE])}")
            elif po.pose not in K.POSES_EM_PE:
                e.append(f"{onde}.poses ({po.quem}): {po.pose!r} não vale para quem está em pé; use uma de: "
                         f"{_lista(K.POSES_EM_PE)}")
    if curtos:
        for i, d in enumerate(_duracoes(dec.planos, palavras, dur)):
            if d < PLANO_MIN:
                e.append(f"planos[{i}] (palavra {dec.planos[i].palavra}): dura {d:.1f} s; o mínimo é "
                         f"{PLANO_MIN} s, junte com o plano vizinho")
    for c in dec.cenas:
        if c.id not in usadas:
            e.append(f"cenas ({c.id}): nenhum plano usa; tire a cena ou use num plano")
    return e


# ---------------------------------------------------------------------------------------------------- compilação
def _junta_curtos(dec: Decupagem, palavras: list[dict], dur: float) -> tuple[list[PlanoD], list[str]]:
    """Plano curto demais vira parte do anterior (o primeiro, do seguinte)."""
    planos = [p.model_copy(deep=True) for p in dec.planos]
    avisos: list[str] = []
    i = 0
    while len(planos) > 1 and i < len(planos):
        d = _duracoes(planos, palavras, dur)[i]
        if d >= PLANO_MIN:
            i += 1
            continue
        cur = planos[i]
        avisos.append(f"plano da palavra {cur.palavra} ({d:.1f} s) juntado com o vizinho")
        if i == 0:
            planos[1].palavra = 0
            del planos[0]
            continue
        ant = planos[i - 1]
        if cur.cena == ant.cena:
            ant.rostos += [RostoD(quem=r.quem, expressao=r.expressao, palavra=max(r.palavra, cur.palavra))
                           for r in cur.rostos]
            ant.acoes += cur.acoes
            ant.poses += cur.poses
        del planos[i]
    return planos, avisos


def _personagem(f: Figura) -> dict:
    p = {"pele": f.pele, "cabelo": [f.cabelo, f.cor_cabelo], "tronco": f.tronco, "calca": f.calca,
         "sapato": f.sapato, "manga": f.manga, "extras": list(f.extras)}
    if K.PORTES[f.porte] != 1.0:
        p["escala"] = K.PORTES[f.porte]
    return p


def _angulo(de_pos, para_pos) -> float:
    return math.degrees(math.atan2(para_pos[0] - de_pos[0], -(para_pos[1] - de_pos[1])))


def _olhar(lg: Lugar, m: K.Marca, marcas: dict[str, K.Marca]) -> tuple[float, float]:
    """(yaw do corpo, giro extra da cabeça). Olhando alguém, o corpo vira só uns 45% ("rouba" para a câmera, como
    no teatro) e a cabeça completa um pouco; a marca de conversa do catálogo já vem virada e é mantida. Deitado, o
    corpo é da marca (a cadeira do dentista não gira com o paciente, que sairia atravessado nela): só a cabeça vira."""
    deitado = any(m.rot)
    if lg.olha == "" or (lg.olha == "camera" and deitado):
        return m.yaw, 0.0
    if lg.olha == "camera":
        return 0.0, 0.0
    ang = _angulo(m.pos, marcas[lg.olha].pos)
    if deitado:
        corpo = m.yaw
    else:
        corpo = m.yaw if (m.yaw * ang > 0 and abs(m.yaw) >= 15) else max(-50.0, min(50.0, 0.45 * ang))
    cabeca = max(-25.0, min(25.0, 0.4 * ((ang - corpo + 180.0) % 360.0 - 180.0)))
    return corpo, cabeca


def _piscadas(semente: str, t0: float, t1: float) -> list[float]:
    rnd = random.Random(semente)
    out, t = [], t0 + rnd.uniform(0.3, 1.2)
    while t < t1 - 0.25:
        out.append(round(t, 2))
        t += rnd.uniform(2.2, 3.4)
    return out


def compila(dec: Decupagem, palavras: list[dict], dur: float, audio: str | None = None,
            titulo: str | None = None, tentativas: dict[int, int] | None = None) -> tuple[dict, list[str]]:
    """Decupagem conferida -> encenação (dict no formato de `formato.EncenacaoModelo`) e avisos.
    `tentativas` = {plano: n} pede outra câmera para os planos que a conferência no Blender recusou.
    Levanta DecupagemInvalida com os erros que o diretor precisa corrigir."""
    tentativas = tentativas or {}
    palavras = [{"text": w["text"], "start": float(w["start"]), "end": float(w["end"]),
                 "who": w.get("who") or "narrador"} for w in palavras]
    erros = valida(dec, palavras, dur, curtos=False)
    if erros:
        raise DecupagemInvalida(erros)
    planos, avisos = _junta_curtos(dec, palavras, dur)
    n = len(palavras)
    falantes = {w["who"] for w in palavras}
    chove = fala_de_chuva(palavras)
    elenco = {f.nome: _personagem(f) for f in dec.elenco}
    poses: dict[str, dict] = {k: dict(v) for k, v in K.POSES.items()}
    cenas: dict[str, dict] = {}
    pessoas: dict[str, dict[str, camera.Pessoa]] = {}
    lugares: dict[str, dict[str, tuple[Lugar, K.Marca]]] = {}
    por_id = {c.id: c for c in dec.cenas}

    def pose_de(cena_id: str, quem: str, pedida: str | None) -> str:
        lg, m = lugares[cena_id][quem]
        nome = m.pose if pedida is None else pedida
        juntas = dict(K.POSES[nome])
        if _pernas_fixas(m.pose) and nome != m.pose:  # sentado ou deitado: as pernas são da marca
            juntas = {**K.POSES[m.pose], **{j: v for j, v in juntas.items() if j.startswith("ombro")}}
            nome = f"{m.pose}+{nome}"
        pede_bracos = pedida not in (None, m.pose) and any(j.startswith("ombro") for j in K.POSES[pedida])
        if lg.objeto and not (lg.objeto in K.OBJETOS_NO_COLO and m.sentado and pede_bracos):
            juntas = {**juntas, **K.OBJETOS[lg.objeto][1]}
            nome = f"{nome}+{lg.objeto}"
        poses.setdefault(nome, juntas)
        return nome

    for c in dec.cenas:
        cen = K.CENARIOS[c.cenario]
        marcas = {lg.quem: cen.marcas[lg.marca] for lg in c.lugares}
        pers: dict[str, dict] = {}
        lugares[c.id] = {lg.quem: (lg, marcas[lg.quem]) for lg in c.lugares}
        pessoas[c.id] = {}
        for lg in c.lugares:
            m = marcas[lg.quem]
            yaw, giro = _olhar(lg, m, marcas)
            pc: dict = {"pos": list(m.pos), "yaw": round(yaw, 1), "poses": [[0, pose_de(c.id, lg.quem, None)]]}
            if giro:
                pc["cabeca"] = [[0, [round(giro, 1), 0, 0]]]
            if any(m.rot):
                pc["rot"] = list(m.rot)
            if m.sentado:
                pc["joelho"] = True
            props = [list(x) for x in m.props]
            if lg.objeto:
                props.append(list(K.OBJETOS[lg.objeto][2]))
            if props:
                pc["props"] = props
            if m.eventos:
                pc["eventos"] = [list(x) for x in m.eventos]
            if lg.quem in falantes:  # cabeça acompanha a própria fala
                pc.update(fala=lg.quem, fala_de=0.0, fala_ate=round(dur, 3))
            pers[lg.quem] = pc
            pessoas[c.id][lg.quem] = camera.Pessoa(lg.quem, m.pos, yaw, K.PORTES[_figura(dec, lg.quem).porte], m.rot,
                                                   giro)
        opcoes = dict(cen.opcoes)
        clima = c.clima or (cen.climas[0] if cen.climas else "")
        if not chove and cen.chuva and clima == cen.chove:
            seco = next((x for x in cen.climas if x != cen.chove), "")
            avisos.append(f"cena {c.id}: clima {clima!r} trocado por {seco!r} (o roteiro não fala de chuva)")
            clima = seco
        if clima:
            opcoes["clima"] = clima
        cena: dict = {"cenario": cen.construtor, "opcoes": opcoes, "pers": pers, "nuvens": []}
        if c.nuvens and not chove:
            avisos.append(f"cena {c.id}: nuvem tirada de {', '.join(nv.quem for nv in c.nuvens)} "
                          "(o roteiro não fala de chuva nem de nuvem)")
        for nv in (c.nuvens if chove else []):
            m = marcas[nv.quem]
            spec = {"pessoa": nv.quem, "tipo": nv.tipo, "k": 0.62 if nv.tipo == "chuva" else 1.0}
            chao = m.pos[2] + (1.5 if m.sentado else 0.0)
            if chao:
                spec["chao"] = round(chao, 2)
            cena["nuvens"].append(spec)
        if cen.chuva and chove and (cen.chove == "sempre" or clima == cen.chove):
            cena["chuva_global"] = {"dens": 0.85 if cen.chove == "sempre" else 1.0, "area": list(cen.chuva)}
        cenas[c.id] = cena

    expr: dict[str, str] = {}
    vistas: set[str] = set()
    saida: list[dict] = []
    for i, p in enumerate(planos):
        prox = planos[i + 1].palavra if i + 1 < len(planos) else n
        t0 = 0.0 if i == 0 else palavras[p.palavra]["start"]
        t1 = palavras[prox]["start"] if prox < n else dur
        c = por_id[p.cena]
        cen = K.CENARIOS[c.cenario]
        pers = cenas[p.cena]["pers"]
        primeira = p.cena not in vistas
        vistas.add(p.cena)
        if primeira and cen.raio and "chuva_global" in cenas[p.cena]:  # um raio logo que a cena de chuva abre
            x, y, forca = cen.raio
            cenas[p.cena]["raios"] = [[round(t0 + min(0.8, (t1 - t0) / 2), 2), [x, y], forca]]
        for po in p.poses:
            nome = pose_de(p.cena, po.quem, po.pose)
            if primeira:
                pers[po.quem]["poses"][0][1] = nome
            else:
                pers[po.quem]["poses"].append([[p.palavra, 0.1], nome, "out_back", 0.35])
        for a in p.acoes:
            if K.ACOES[a.acao][1] == "instante":
                ev = [a.acao, a.de]
            else:
                ev = [a.acao, a.de, round(palavras[a.ate]["end"], 3)]
                if a.acao == "acena":
                    ev.append("d")
            pers[a.quem].setdefault("eventos", []).append(ev)
        faces = {}
        for quem in pers:
            base = expr.get(quem, "neutro")
            ev = []
            for r in sorted((r for r in p.rostos if r.quem == quem), key=lambda r: r.palavra):
                if r.palavra <= p.palavra:
                    base = r.expressao
                else:
                    ev.append([[r.palavra, -0.1], r.expressao])
            expr[quem] = ev[-1][1] if ev else base
            faces[quem] = {"e": base, "talk": quem if quem in falantes else None, "ev": ev,
                           "blink": _piscadas(f"{quem}/{i}", t0, t1)}
        ps = pessoas[p.cena]
        t = camera.enquadra(p.tipo, [ps[x] for x in p.foco], list(ps.values()), lado=p.lado,
                            movimento=p.movimento, de=ps.get(p.de) if p.de else None, vez=i, limites=cen.cam,
                            tentativa=tentativas.get(i, 0))
        if t.problemas:
            avisos.append(f"plano {i} (palavra {p.palavra}, {p.tipo}): {'; '.join(t.problemas)}")
        if t1 - t0 > PLANO_MAX:
            avisos.append(f"plano {i} (palavra {p.palavra}) dura {t1 - t0:.1f} s")
        saida.append({"w": p.palavra, "set": p.cena, "cam": t.cam(), "faces": faces, "foco": t.foco})

    enc = {"versao": 1, "titulo": titulo or dec.titulo, "tamanho": [1080, 1920],
           "voz": {"dur": round(dur, 3), "audio": audio, "palavras": palavras},
           "arquivos": {"texturas": {}}, "elenco": elenco, "poses": poses, "cenas": cenas, "planos": saida}
    avisos += formato.valida(enc)
    return enc, avisos


def _figura(dec: Decupagem, nome: str) -> Figura:
    return next(f for f in dec.elenco if f.nome == nome)
