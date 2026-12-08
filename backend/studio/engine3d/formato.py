"""Formato da encenação 3D (o JSON que o motor lê) e a conferência antes de chamar o Blender.

Duas camadas:
1. Pydantic: chaves conhecidas (erro de digitação vira erro) e tipos básicos.
2. Referências cruzadas: plano -> cena, cena -> elenco, poses, expressões, falas e índices de palavra.

Tempo (veja `blender/encenacao.py`): int = palavra; [palavra, dt]; float = segundos; {"corte": palavra}.
O motor usa o JSON cru; os modelos daqui só validam.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from studio.engine3d import decals

EVENTOS = frozenset({
    "pulo", "corta", "nervoso", "alivio", "bufa", "balanco", "quica", "pisa", "corre", "acena", "ri", "boia",
    "treme", "digita", "dobra", "soluco",
})
JUNTAS = frozenset({"ombro_d", "ombro_e", "quadril_d", "quadril_e", "joelho_d", "joelho_e"})


class EncenacaoInvalida(ValueError):
    def __init__(self, erros: list[str]):
        self.erros = erros
        super().__init__("encenação inválida:\n- " + "\n- ".join(erros))


class _Estrito(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Palavra(_Estrito):
    text: str
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    who: str = "narrador"


class Voz(_Estrito):
    dur: float = Field(gt=0)
    audio: str | None = None
    palavras: list[Palavra] = Field(min_length=1)


class Arquivos(_Estrito):
    texturas: dict[str, str] = Field(default_factory=dict)


class Personagem(_Estrito):
    pele: str
    cabelo: tuple[str, str]
    tronco: str
    calca: str
    sapato: str
    sola: str | None = None
    manga: str | None = None
    manga_cor: str | None = None
    extras: list[str] = Field(default_factory=list)
    escala: float | None = None
    listras: tuple[str, str] | None = None
    brilho: bool | None = None
    joelho: bool | None = None


class PersCena(_Estrito):
    pos: tuple[float, float, float]
    yaw: float | None = None
    yaws: list[Any] | None = None
    rot: Any = None
    poses: list[list[Any]] | None = None
    cabeca: list[list[Any]] | None = None
    eventos: list[list[Any]] | None = None
    fala: str | None = None
    fala_de: Any = None
    fala_ate: Any = None
    trajeto: list[list[Any]] | None = None
    pingos: Any = None
    props: list[Any] | None = None
    chapeu: Any = None
    extras_menos: list[str] | None = None
    extras_mais: list[str] | None = None
    joelho: bool | None = None


class Cena(_Estrito):
    pers: dict[str, PersCena]
    nuvens: list[dict[str, Any]] = Field(default_factory=list)
    opcoes: dict[str, Any] = Field(default_factory=dict)
    cenario: str | None = None
    chuva_global: Any = None
    clima: Any = None
    props_cena: list[Any] | None = None
    raios: list[Any] | None = None
    aparece: dict[str, Any] | None = None
    anima: Any = None


class Camera(_Estrito):
    alvo: list[Any]
    alvo1: list[Any] | None = None
    yaw: tuple[float, float]
    pitch: tuple[float, float]
    dist: tuple[float, float]
    lente: tuple[float, float]
    perfil: str | list[Any]
    dof: float | None = None
    socos: list[list[Any]] | None = None
    tremores: list[list[Any]] | None = None
    mao: float | None = None
    segue: list[Any] | None = None
    rol: tuple[float, float] | None = None


class Rosto(_Estrito):
    e: str
    talk: str | None = None
    ev: list[list[Any]] = Field(default_factory=list)
    blink: list[Any] = Field(default_factory=list)


class Plano(_Estrito):
    w: int = Field(ge=0)
    set: str
    cut: Any = None
    cam: Camera
    faces: dict[str, Rosto] = Field(default_factory=dict)
    foco: list[str] | None = None  # quem a câmera precisa mostrar (a conferência com raios olha esses rostos)
    # pós, fora do Blender (no estudo, o final3d; no app, o Remotion): cor do plano e clarões [tipo, duração]
    grade: str | None = None
    fx: list[list[Any]] | None = None


class EncenacaoModelo(_Estrito):
    versao: int = 1
    titulo: str = ""
    tamanho: tuple[int, int] = (1080, 1920)
    voz: Voz
    arquivos: Arquivos = Field(default_factory=Arquivos)
    elenco: dict[str, Personagem]
    poses: dict[str, dict[str, tuple[float, float, float]]] = Field(default_factory=dict)
    cenas: dict[str, Cena]
    planos: list[Plano] = Field(min_length=1)


# ------------------------------------------------------------------------------------------------ conferência
def _tempo_ok(spec: Any, n_palavras: int, onde: str, erros: list[str], corte_ok: bool = True) -> None:
    if isinstance(spec, bool) or spec is None:
        erros.append(f"{onde}: tempo inválido {spec!r}")
    elif isinstance(spec, int):
        if not 0 <= spec < n_palavras:
            erros.append(f"{onde}: palavra {spec} fora da fala (0..{n_palavras - 1})")
    elif isinstance(spec, float):
        if spec < 0:
            erros.append(f"{onde}: tempo negativo {spec}")
    elif isinstance(spec, (list, tuple)):
        if len(spec) != 2 or not isinstance(spec[0], int) or not isinstance(spec[1], (int, float)):
            erros.append(f"{onde}: tempo [palavra, segundos] inválido {spec!r}")
        elif not 0 <= spec[0] < n_palavras:
            erros.append(f"{onde}: palavra {spec[0]} fora da fala (0..{n_palavras - 1})")
    elif isinstance(spec, dict):
        if not corte_ok or set(spec) != {"corte"} or not isinstance(spec["corte"], int):
            erros.append(f"{onde}: tempo {spec!r} não vale aqui")
        elif not 1 <= spec["corte"] < n_palavras:
            erros.append(f"{onde}: palavra {spec['corte']} fora da fala")
    else:
        erros.append(f"{onde}: tempo inválido {spec!r}")


def _cruzadas(m: EncenacaoModelo) -> tuple[list[str], list[str]]:
    erros: list[str] = []
    avisos: list[str] = []
    n = len(m.voz.palavras)
    falantes = {w.who for w in m.voz.palavras} | {"auto"}
    expressoes = set(decals.EXPR)
    anterior = -1.0
    for i, w in enumerate(m.voz.palavras):
        if w.end < w.start:
            erros.append(f"voz.palavras.{i}: termina antes de começar")
        if w.start < anterior:
            erros.append(f"voz.palavras.{i}: fora de ordem")
        anterior = w.start
    if m.voz.palavras[-1].end > m.voz.dur + 0.5:
        erros.append("voz.dur: menor que o fim da última palavra")
    for nome, pose in m.poses.items():
        for junta in pose:
            if junta not in JUNTAS:
                erros.append(f"poses.{nome}: junta desconhecida {junta!r}")
    usadas: set[str] = set()
    for nome_c, c in m.cenas.items():
        for nome_p, pc in c.pers.items():
            onde = f"cenas.{nome_c}.pers.{nome_p}"
            if nome_p not in m.elenco:
                erros.append(f"{onde}: não está no elenco")
            for k, ev in enumerate(pc.poses or []):
                if len(ev) < 2 or ev[1] not in m.poses:
                    erros.append(f"{onde}.poses.{k}: pose desconhecida {ev[1:2]!r}")
                if k > 0 and ev:
                    _tempo_ok(ev[0], n, f"{onde}.poses.{k}", erros)
            for k, ch in enumerate(pc.cabeca or []):
                if k > 0 and ch:
                    _tempo_ok(ch[0], n, f"{onde}.cabeca.{k}", erros)
            for k, ch in enumerate(pc.trajeto or []):
                if k > 0 and ch:
                    _tempo_ok(ch[0], n, f"{onde}.trajeto.{k}", erros)
            for k, ev in enumerate(pc.eventos or []):
                if not ev or ev[0] not in EVENTOS:
                    erros.append(f"{onde}.eventos.{k}: evento desconhecido {ev[:1]!r}")
            if pc.fala is not None and pc.fala not in falantes:
                erros.append(f"{onde}.fala: ninguém fala como {pc.fala!r}")
        for k, nv in enumerate(c.nuvens):
            if nv.get("pessoa") is not None and nv["pessoa"] not in c.pers:
                erros.append(f"cenas.{nome_c}.nuvens.{k}: {nv['pessoa']!r} não está na cena")
    anterior_w = -1
    for i, p in enumerate(m.planos):
        onde = f"planos.{i}"
        if p.set not in m.cenas:
            erros.append(f"{onde}: cena {p.set!r} não existe")
            continue
        usadas.add(p.set)
        if p.w >= n or (i > 0 and p.w < 1):
            erros.append(f"{onde}.w: palavra {p.w} fora da fala")
        if p.w < anterior_w:
            erros.append(f"{onde}.w: volta no tempo (palavra {p.w} depois de {anterior_w})")
        anterior_w = p.w
        if p.cut is not None:
            _tempo_ok(p.cut, n, f"{onde}.cut", erros, corte_ok=False)
        for nome, r in p.faces.items():
            if nome not in m.cenas[p.set].pers:
                erros.append(f"{onde}.faces.{nome}: não está na cena {p.set!r}")
            if r.e not in expressoes:
                erros.append(f"{onde}.faces.{nome}.e: expressão desconhecida {r.e!r}")
            for k, ev in enumerate(r.ev):
                if len(ev) < 2 or ev[1] not in expressoes:
                    erros.append(f"{onde}.faces.{nome}.ev.{k}: expressão desconhecida {ev[1:2]!r}")
                if ev:
                    _tempo_ok(ev[0], n, f"{onde}.faces.{nome}.ev.{k}", erros)
            for k, b in enumerate(r.blink):
                _tempo_ok(b, n, f"{onde}.faces.{nome}.blink.{k}", erros)
            if r.talk is not None and r.talk not in falantes:
                erros.append(f"{onde}.faces.{nome}.talk: ninguém fala como {r.talk!r}")
        for nome in p.foco or []:
            if nome not in m.cenas[p.set].pers:
                erros.append(f"{onde}.foco: {nome!r} não está na cena {p.set!r}")
        for chave in ("socos", "tremores"):
            for k, s in enumerate(getattr(p.cam, chave) or []):
                if s:
                    _tempo_ok(s[0], n, f"{onde}.cam.{chave}.{k}", erros)
        for chave in ("alvo", "alvo1", "segue"):
            alvo = getattr(p.cam, chave)
            if alvo and isinstance(alvo[0], str) and alvo[0] not in m.cenas[p.set].pers:
                erros.append(f"{onde}.cam.{chave}: {alvo[0]!r} não está na cena {p.set!r}")
    for nome_c in m.cenas:
        if nome_c not in usadas:
            avisos.append(f"cenas.{nome_c}: nenhum plano usa")
    return erros, avisos


def valida(dados: dict) -> list[str]:
    """Levanta EncenacaoInvalida com todos os erros; devolve os avisos."""
    try:
        m = EncenacaoModelo.model_validate(dados)
    except ValidationError as exc:
        raise EncenacaoInvalida([f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
                                 for e in exc.errors()]) from None
    erros, avisos = _cruzadas(m)
    if erros:
        raise EncenacaoInvalida(erros)
    return avisos


def valida_arquivo(caminho: Path | str) -> tuple[dict, list[str]]:
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    return dados, valida(dados)
