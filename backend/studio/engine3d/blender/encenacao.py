"""Encenação 3D lida de um JSON (formato validado em `studio/engine3d/formato.py`). Roda no Blender e no app.

Só usa a biblioteca padrão: o Python do Blender não tem as dependências do app.

Tempo nos campos (eventos, poses, chaves de cabeça, socos...):
  int        início da palavra i
  [i, dt]    início da palavra i + dt segundos
  float      segundos
  {"corte": i}  um instante antes do corte que abre o plano da palavra i (troca de pose escondida pelo corte)

No Blender, `import encenacao as PL` já carrega o arquivo de `--encenacao CAMINHO` (com `--qps N` e
`--trabalho PASTA`) e expõe os nomes que os scripts usam: FPS, WORDS, FIM, PERS, POSES, SETS, SHOTS, SAIDA, PROJ,
wt, at, corte_antes, no_corte, planos, faixa, n_quadros, spec_pers e piscas_nuvem.
No app: `Encenacao.de_arquivo(caminho, fps=30, trabalho=pasta)`.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

FPS_PADRAO = 30
FOLGA_CORTE = 0.008  # s antes do corte: a troca de pose cai no último quadro do plano anterior
INTERVALO_MIN = 0.3  # s entre dois cortes
CLARAO_S = 0.3  # clarão do raio (tabela CLARAO do cena3d: 18 quadros a 60 qps)
PISCA_NUVEM_S = 0.12  # cada relâmpago dentro da nuvem de tempestade


class Encenacao:
    def __init__(self, dados: dict, fps: int = FPS_PADRAO, base: Path | str | None = None,
                 trabalho: Path | str | None = None):
        self.dados = dados
        self.fps = int(fps)
        self.base = Path(base) if base else Path.cwd()  # pasta do JSON: caminhos relativos partem dela
        self.trabalho = Path(trabalho) if trabalho else self.base / "trabalho3d"
        voz = dados["voz"]
        self.palavras: list[dict] = [dict(w) for w in voz["palavras"]]
        self.fim = float(voz["dur"])
        self.elenco: dict = dados.get("elenco", {})
        self.poses: dict = dados.get("poses", {})
        self.cenas: dict = dados["cenas"]
        self.planos_spec: list[dict] = dados["planos"]
        self._planos: list[dict] | None = None

    @classmethod
    def de_arquivo(cls, caminho: Path | str, fps: int = FPS_PADRAO,
                   trabalho: Path | str | None = None) -> Encenacao:
        p = Path(caminho).resolve()
        return cls(json.loads(p.read_text(encoding="utf-8")), fps=fps, base=p.parent, trabalho=trabalho)

    # ------------------------------------------------------------------------------------------- tempo
    def wt(self, i: int) -> float:
        return self.palavras[i]["start"]

    def corte_antes(self, w: int) -> float:
        """O corte cai no meio da última palavra antes de w (35% antes do fim dela)."""
        prev = self.palavras[w - 1]
        return prev["end"] - 0.35 * (prev["end"] - prev["start"])

    def no_corte(self, w: int) -> float:
        """Instante logo antes do corte que abre o plano da palavra w."""
        for p in self.planos():
            if p.get("w") == w and p["i"] > 0:
                return p["t0"] - FOLGA_CORTE
        return round(self.corte_antes(w) * self.fps) / self.fps - FOLGA_CORTE

    def at(self, spec) -> float:
        if isinstance(spec, dict):
            return self.no_corte(spec["corte"])
        if isinstance(spec, (tuple, list)):
            return self.wt(spec[0]) + spec[1]
        if isinstance(spec, int) and not isinstance(spec, bool):
            return self.wt(spec)
        return float(spec)

    # ------------------------------------------------------------------------------------------- planos
    def planos(self) -> list[dict]:
        """Planos com i, t0/t1 (s) e f0/f1 (quadros da linha do tempo, f1 exclusivo)."""
        if self._planos is None:
            fps = self.fps
            cuts = [0.0]
            for s in self.planos_spec[1:]:
                c = self.at(s["cut"]) if "cut" in s else self.corte_antes(s["w"])
                c = max(c, cuts[-1] + INTERVALO_MIN)
                cuts.append(round(c * fps) / fps)
            cuts.append(round(self.fim * fps) / fps)
            out = []
            for i, s in enumerate(self.planos_spec):
                d = dict(s)
                d.update(i=i, t0=cuts[i], t1=cuts[i + 1], f0=round(cuts[i] * fps), f1=round(cuts[i + 1] * fps))
                out.append(d)
            self._planos = out
        return [dict(p) for p in self._planos]

    def faixa(self, nome_set: str) -> tuple[int, int]:
        """Quadros (início, fim exclusivo) do cenário."""
        ps = [p for p in self.planos() if p["set"] == nome_set]
        return ps[0]["f0"], ps[-1]["f1"]

    def n_quadros(self) -> int:
        return round(self.fim * self.fps)

    def ordem_cenas(self) -> list[str]:
        """Cenários na ordem em que aparecem no vídeo."""
        vistos: list[str] = []
        for p in self.planos_spec:
            if p["set"] not in vistos:
                vistos.append(p["set"])
        return vistos

    # ------------------------------------------------------------------------------------------- elenco
    def spec_pers(self, nome: str, cfg: dict) -> dict:
        """Ficha do boneco nesta cena: extras_mais / extras_menos (toalha só na rua, chapéu fora...)."""
        sp = dict(self.elenco[nome])
        ex = [e for e in sp.get("extras", []) if e.split(":")[0] not in cfg.get("extras_menos", [])]
        sp["extras"] = ex + list(cfg.get("extras_mais", []))
        if cfg.get("joelho"):
            sp["joelho"] = True
        return sp

    def caminho(self, rel: str) -> Path:
        """Arquivo citado na encenação (relativo à pasta do JSON)."""
        p = Path(rel)
        return p if p.is_absolute() else self.base / p

    # ------------------------------------------------------------------------------------------- piscas de propósito
    @staticmethod
    def piscas_nuvem(tt: float, i: int, fim: float) -> list[float]:
        """Relâmpagos dentro da nuvem de tempestade i (posição na lista da cena): o 1º 0,35 s depois de ela virar
        tempestade (tt), os outros a cada 0,45-1,1 s (sorteio fixo por nuvem), até `fim` (s)."""
        rnd = random.Random(90 + i)
        out, tp = [], tt + 0.35
        while tp < fim:
            out.append(tp)
            tp += rnd.uniform(0.45, 1.1)
        return out

    def piscas_de_proposito(self, nome_set: str) -> list[tuple[float, float]]:
        """Intervalos (s) em que o cenário pisca de propósito: clarão de raio e relâmpago dentro de nuvem. A
        conferência não conta piscada aí."""
        cena = self.cenas[nome_set]
        fa, fb = self.faixa(nome_set)
        out = [(self.at(r[0]), self.at(r[0]) + CLARAO_S) for r in cena.get("raios") or []]
        for i, ns in enumerate(cena.get("nuvens", [])):
            tt = self.at(ns["tempestade"]) if ns.get("tempestade") is not None else None
            if ns.get("tipo", "chuva") == "tempestade" and tt is None:  # já nasce tempestade
                tt = fa / self.fps - 0.35
            if tt is not None:
                out += [(tp, tp + PISCA_NUVEM_S) for tp in self.piscas_nuvem(tt, i, fb / self.fps)]
        return sorted(out)


# ----------------------------------------------------------------------------------- API dos scripts do Blender
ATUAL: Encenacao | None = None


def carrega(caminho: Path | str, fps: int = FPS_PADRAO, trabalho: Path | str | None = None) -> Encenacao:
    global ATUAL
    ATUAL = Encenacao.de_arquivo(caminho, fps=fps, trabalho=trabalho)
    _expoe(ATUAL)
    return ATUAL


def _expoe(e: Encenacao) -> None:
    g = globals()
    g.update(FPS=e.fps, WORDS=e.palavras, FIM=e.fim, PERS=e.elenco, POSES=e.poses, SETS=e.cenas,
             SHOTS=e.planos_spec, SAIDA=e.trabalho, PROJ=e.base)


def _atual() -> Encenacao:
    if ATUAL is None:
        raise RuntimeError("encenação não carregada: passe --encenacao CAMINHO ou chame carrega()")
    return ATUAL


def wt(i: int) -> float:
    return _atual().wt(i)


def at(spec) -> float:
    return _atual().at(spec)


def corte_antes(w: int) -> float:
    return _atual().corte_antes(w)


def no_corte(w: int) -> float:
    return _atual().no_corte(w)


def planos() -> list[dict]:
    return _atual().planos()


def faixa(nome_set: str) -> tuple[int, int]:
    return _atual().faixa(nome_set)


def n_quadros() -> int:
    return _atual().n_quadros()


def spec_pers(nome: str, cfg: dict) -> dict:
    return _atual().spec_pers(nome, cfg)


piscas_nuvem = Encenacao.piscas_nuvem


def _opt(argv: list[str], nome: str, padrao=None):
    return argv[argv.index(nome) + 1] if nome in argv and argv.index(nome) + 1 < len(argv) else padrao


if "--encenacao" in sys.argv:
    carrega(_opt(sys.argv, "--encenacao"), fps=int(_opt(sys.argv, "--qps", FPS_PADRAO)),
            trabalho=_opt(sys.argv, "--trabalho"))
