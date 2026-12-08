"""Render de uma encenação: valida, prepara rostos e texturas, roda um Blender por cenário (um por vez), codifica
cada plano em clipe assim que ele fica pronto, junta o vídeo e confere.

Saída na pasta de trabalho (a prévia vai para `previa/`, com os mesmos nomes):
  clipes/pNNN.mp4   um clipe por plano (sem som)
  video_3d.mp4      os clipes juntos, com a voz por baixo
  conferencia.txt   piscadas, câmera dentro de objeto, pontas; conferencia.json com os números
  folha.jpg         começo, meio e fim de cada plano
  tempos.json       quanto levou cada etapa
"""
from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from studio.engine3d import VERSAO_MOTOR, blender_exec, clipes, confere, formato, rostos
from studio.engine3d.blender.encenacao import FPS_PADRAO, Encenacao

MB_POR_QUADRO = 6.5  # PNG 1080x1920 sem compressão (temporário: vira clipe e é apagado)


@dataclass
class Opcoes:
    qps: int = FPS_PADRAO
    escala: float = 1.0
    amostras: int = 16
    leve: bool = True  # reflexo, GI e sombra em meia resolução: -46% de tempo sem diferença visível
    passo: int = 1
    cenas: list[str] | None = None
    planos: list[int] | None = None
    crf: int = 12


def opcoes_previa(base: Opcoes) -> Opcoes:
    """Prévia: 25% do tamanho, 1 amostra e um quadro a cada 2 (~0,2 s por quadro)."""
    return Opcoes(qps=base.qps, escala=0.25, amostras=1, leve=True, passo=2, cenas=base.cenas,
                  planos=base.planos, crf=20)


@dataclass
class Resultado:
    pasta: Path
    video: Path | None
    conferencia: dict
    tempos: dict[str, float] = field(default_factory=dict)
    avisos: list[str] = field(default_factory=list)


def _alvo(enc: Encenacao, op: Opcoes) -> list[dict]:
    return [p for p in enc.planos()
            if (not op.cenas or p["set"] in op.cenas) and (not op.planos or p["i"] in op.planos)]


def de_proposito(enc: Encenacao, planos: list[dict]) -> list[tuple[float, float]]:
    """Intervalos em que os cenários desses planos piscam por querer (raio, relâmpago na nuvem)."""
    return sorted(x for c in {p["set"] for p in planos} for x in enc.piscas_de_proposito(c))


def render(encenacao: Path, trabalho: Path | None = None, op: Opcoes | None = None, previa: bool = False,
           log: Callable[[str], None] = print, cancelado: Callable[[], bool] | None = None,
           ao_plano: Callable[[int, int], None] | None = None) -> Resultado:
    """Renderiza os planos pedidos (todos, por padrão). `ao_plano(feitos, total)` a cada clipe pronto."""
    op = op or Opcoes()
    t_ini = time.time()
    encenacao = Path(encenacao).resolve()
    _, avisos = formato.valida_arquivo(encenacao)
    enc = Encenacao.de_arquivo(encenacao, fps=op.qps, trabalho=trabalho)
    raiz = enc.trabalho / "previa" if previa else enc.trabalho
    pasta_q, pasta_c = raiz / "quadros", raiz / "clipes"
    alvo = _alvo(enc, op)
    if not alvo:
        raise ValueError("nenhum plano para renderizar com esse filtro")
    por_i = {p["i"]: p for p in alvo}
    blender = blender_exec.acha_blender()
    tempos: dict[str, float] = {}
    _aviso_disco(enc.trabalho, max(p["f1"] - p["f0"] for p in alvo) / op.passo * MB_POR_QUADRO * op.escala ** 2,
                 avisos, log)
    with blender_exec.Trava():
        cenas_alvo = [c for c in enc.ordem_cenas() if any(p["set"] == c for p in alvo)]
        so_cenas = cenas_alvo if (op.cenas or op.planos) else None
        tempos["rostos"] = rostos.prepara(enc, cenas=so_cenas, log=log)
        pool = ThreadPoolExecutor(1, thread_name_prefix="clipe3d")
        futuros: list[Future] = []
        feitos = [0]

        def codifica(i: int) -> None:
            p = por_i[i]
            pasta = pasta_q / f"p{i:03d}"
            pngs = [pasta / f"q_{f + 1:05d}.png" for f in range(p["f0"], p["f1"], op.passo)]
            clipes.codifica(pngs, op.qps / op.passo, pasta_c / f"p{i:03d}.mp4", op.crf)
            shutil.rmtree(pasta, ignore_errors=True)
            feitos[0] += 1
            if ao_plano:
                ao_plano(feitos[0], len(alvo))

        def pronto(i: int, n: int, spq: float) -> None:
            if i in por_i:
                futuros.append(pool.submit(codifica, i))

        t_r = time.time()
        try:
            for k, nome in enumerate(cenas_alvo, 1):
                meus = [p["i"] for p in alvo if p["set"] == nome]
                todos = [p["i"] for p in enc.planos() if p["set"] == nome]
                log(f"cena {nome} ({k}/{len(cenas_alvo)}): {len(meus)} plano(s)")
                cmd = blender_exec.comando(blender, nome, encenacao, enc.trabalho, op.qps, op.escala, op.amostras,
                                           op.leve, op.passo, None if meus == todos else meus, saida=pasta_q)
                t = time.time()
                blender_exec.roda(cmd, pronto, log, cancelado)
                tempos[f"cena:{nome}"] = round(time.time() - t, 1)
            for fu in futuros:
                fu.result()
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        tempos["render"] = time.time() - t_r
    video = None
    t = time.time()
    todos_clipes = [pasta_c / f"p{p['i']:03d}.mp4" for p in enc.planos()]
    if all(c.exists() for c in todos_clipes):
        rel = enc.dados["voz"].get("audio")
        video = raiz / ("video_previa.mp4" if previa else "video_3d.mp4")
        clipes.junta(todos_clipes, video, enc.caminho(rel) if rel else None)
    else:
        avisos.append("faltam clipes de outros planos: o vídeo inteiro não foi montado")
    tempos["juntar"] = time.time() - t
    t = time.time()
    rel, mini = confere.confere(alvo, pasta_c, op.qps, op.passo, de_proposito(enc, alvo))
    confere.salva(rel, raiz)
    confere.folha(alvo, mini, raiz / "folha.jpg")
    tempos["conferir"] = time.time() - t
    tempos["total"] = time.time() - t_ini
    (raiz / "tempos.json").write_text(json.dumps(
        {"motor": VERSAO_MOTOR, "opcoes": asdict(op), "previa": previa, "planos": len(alvo),
         "quadros": sum(len(range(p["f0"], p["f1"], op.passo)) for p in alvo),
         "tempos_s": {k: round(v, 1) for k, v in tempos.items()}}, ensure_ascii=False, indent=1), encoding="utf-8")
    return Resultado(raiz, video, rel, tempos, avisos)


def mira(encenacao: Path, trabalho: Path | None = None, planos: list[int] | None = None,
         log: Callable[[str], None] = print) -> dict[int, list[str]]:
    """Conferência das câmeras com raios no Blender, sem render: {plano: problemas} (lista vazia = câmera livre)."""
    encenacao = Path(encenacao).resolve()
    formato.valida_arquivo(encenacao)
    enc = Encenacao.de_arquivo(encenacao, fps=Opcoes().qps, trabalho=trabalho)
    alvo = [p for p in enc.planos() if planos is None or p["i"] in planos]
    out: dict[int, list[str]] = {}
    if not alvo:
        return out
    blender = blender_exec.acha_blender()
    with blender_exec.Trava():
        cenas = [c for c in enc.ordem_cenas() if any(p["set"] == c for p in alvo)]
        rostos.prepara(enc, cenas=cenas, log=log)
        for nome in cenas:
            meus = [p["i"] for p in alvo if p["set"] == nome]
            arq = enc.trabalho / "mira" / f"{nome}.json"
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.unlink(missing_ok=True)
            cmd = blender_exec.comando(blender, nome, encenacao, enc.trabalho, Opcoes().qps, 0.25, 1, True, 1, meus,
                                       extra=["--mira", str(arq)])
            blender_exec.roda(cmd, None, log)
            out.update({int(k): v for k, v in json.loads(arq.read_text(encoding="utf-8")).items()})
    return out


def _aviso_disco(pasta: Path, mb_pico: float, avisos: list[str], log: Callable[[str], None]) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    livre_mb = shutil.disk_usage(pasta).free / 2**20
    if livre_mb < mb_pico * 2 + 1024:
        msg = f"pouco disco: {livre_mb / 1024:.1f} GB livres (o maior plano em PNG ocupa ~{mb_pico / 1024:.1f} GB)"
        avisos.append(msg)
        log(msg)
