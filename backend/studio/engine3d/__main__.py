"""Linha de comando do motor 3D.

    python -m studio.engine3d valida encenacao.json
    python -m studio.engine3d previa encenacao.json [--trabalho PASTA] [--cenas a,b] [--planos 3,4]
    python -m studio.engine3d render encenacao.json [--trabalho PASTA] [--com-previa] [--qps 30] [--amostras 16]
                                                    [--escala 1] [--sem-leve] [--cenas a,b] [--planos 3,4]
    python -m studio.engine3d confere encenacao.json [--trabalho PASTA] [--previa]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from studio.engine3d import confere, formato, motor
from studio.engine3d.blender.encenacao import Encenacao


def _lista(s: str | None, tipo=str):
    return [tipo(x) for x in s.split(",") if x.strip()] if s else None


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _mostra(res: motor.Resultado, rotulo: str) -> None:
    t = res.tempos
    cenas = sum(v for k, v in t.items() if k.startswith("cena:"))
    _log(f"{rotulo}: total {t['total'] / 60:.1f} min (rostos {t['rostos']:.0f}s, Blender {cenas / 60:.1f} min, "
         f"juntar {t['juntar']:.0f}s, conferir {t['conferir']:.0f}s)")
    if res.video:
        _log(f"vídeo: {res.video}")
    _log(f"conferência: {len(res.conferencia['com_problema'])} de {res.conferencia['total']} planos com problema "
         f"-> {res.pasta / 'conferencia.txt'}")
    for a in res.avisos:
        _log(f"aviso: {a}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m studio.engine3d", description="Motor 3D de bonecos de blocos")
    ap.add_argument("acao", choices=["valida", "mira", "previa", "render", "confere"])
    ap.add_argument("encenacao", type=Path)
    ap.add_argument("--trabalho", type=Path, help="pasta de trabalho (padrão: trabalho3d ao lado do JSON)")
    ap.add_argument("--qps", type=int, default=30)
    ap.add_argument("--amostras", type=int, default=16)
    ap.add_argument("--escala", type=float, default=1.0)
    ap.add_argument("--sem-leve", action="store_true", help="reflexo, GI e sombra em resolução cheia")
    ap.add_argument("--cenas", help="só estes cenários (vírgula)")
    ap.add_argument("--planos", help="só estes planos (vírgula)")
    ap.add_argument("--com-previa", action="store_true", help="render: faz a prévia antes")
    ap.add_argument("--previa", action="store_true", help="confere: a prévia em vez do final")
    a = ap.parse_args(argv)

    if a.acao == "valida":
        try:
            _, avisos = formato.valida_arquivo(a.encenacao)
        except formato.EncenacaoInvalida as exc:
            print(exc, file=sys.stderr)
            return 1
        enc = Encenacao.de_arquivo(a.encenacao, fps=a.qps)
        ps = enc.planos()
        print(f"ok: {len(ps)} planos, {len(enc.cenas)} cenários, {enc.n_quadros()} quadros a {a.qps} qps")
        for av in avisos:
            print("aviso:", av)
        return 0

    if a.acao == "mira":  # câmeras conferidas com raios no Blender, sem render
        res = motor.mira(a.encenacao, a.trabalho, _lista(a.planos, int), log=_log)
        ruins = {i: p for i, p in sorted(res.items()) if p}
        for i, probs in ruins.items():
            print(f"plano {i}: {'; '.join(probs)}")
        print(f"{len(ruins)} de {len(res)} planos com a câmera tampada")
        return 1 if ruins else 0

    op = motor.Opcoes(qps=a.qps, escala=a.escala, amostras=a.amostras, leve=not a.sem_leve,
                      cenas=_lista(a.cenas), planos=_lista(a.planos, int))
    if a.acao == "confere":
        enc = Encenacao.de_arquivo(a.encenacao, fps=a.qps, trabalho=a.trabalho)
        raiz = enc.trabalho / "previa" if a.previa else enc.trabalho
        passo = motor.opcoes_previa(op).passo if a.previa else 1
        alvo = motor._alvo(enc, op)
        rel, mini = confere.confere(alvo, raiz / "clipes", a.qps, passo, motor.de_proposito(enc, alvo))
        print(confere.texto(rel))
        confere.salva(rel, raiz)
        confere.folha(alvo, mini, raiz / "folha.jpg")
        return 0

    if a.acao == "previa" or a.com_previa:
        res = motor.render(a.encenacao, a.trabalho, motor.opcoes_previa(op), previa=True, log=_log)
        _mostra(res, "prévia")
        if a.acao == "previa":
            return 0
    res = motor.render(a.encenacao, a.trabalho, op, log=_log)
    _mostra(res, "render")
    return 0


if __name__ == "__main__":
    sys.exit(main())
