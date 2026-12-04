"""Conferência automática dos clipes (o que deu errado no teste manual e custou refazer planos):

- piscada (flick): quadro que destoa do anterior e do seguinte, com os dois vizinhos parecidos entre si. Mede numa
  cópia pequena (135x240) a média da diferença (piscada no quadro todo) e o percentil 99 (num pedaço: z-fighting,
  pingo colado na lente);
- quadro quase liso: câmera dentro de um boneco ou objeto (sai tudo de uma cor só, borrado);
- pontas do plano: o primeiro ou o último quadro diferente dos vizinhos do mesmo plano (pisca colado no corte).

Também monta a folha de contato: começo, meio e fim de cada plano.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from studio.config import get_settings
from studio.core.subproc import _NO_WINDOW

W, H = 135, 240
LIM_MEDIA, LIM_P99 = 1.0, 12.0  # piscada (medido no teste: quadro bom fica abaixo de 0,3 e 7)
LIM_LISO = 2.5  # gradiente médio; quadro normal fica perto de 9
# Tolerância a deslocamento (px na cópia pequena, ~16 px no quadro cheio): a 30 qps, pulo, soco de câmera e risada
# andam isso entre dois quadros e a diferença simples confundia movimento com piscada. Piscada de verdade (faixa
# que troca de cor, pingo na lente) muda no lugar e não some com o deslocamento.
RAIO = 2


def le_clipe(caminho: Path, w: int = W, h: int = H) -> np.ndarray:
    """Quadros do clipe em (n, h, w, 3) float32, reduzidos por área."""
    cmd = [get_settings().ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(caminho),
           "-vf", f"scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.run(cmd, capture_output=True, creationflags=_NO_WINDOW, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"{caminho.name}: não consegui ler ({proc.stderr.decode('utf-8', 'replace')[-300:]})")
    return np.frombuffer(proc.stdout, np.uint8).reshape(-1, h, w, 3).astype(np.float32)


def _janela(u: np.ndarray, raio: int, op) -> np.ndarray:
    """op (np.minimum ou np.maximum) na janela de ±raio px em volta de cada pixel; u em (..., h, w, canais)."""
    for eixo in (-3, -2):
        n = u.shape[eixo]
        borda = [(0, 0)] * u.ndim
        borda[eixo] = (raio, raio)
        p = np.pad(u, borda, mode="edge")
        fatia = [slice(None)] * u.ndim
        fatia[eixo] = slice(0, n)
        r = p[tuple(fatia)]
        for s in range(1, 2 * raio + 1):
            fatia[eixo] = slice(s, s + n)
            r = op(r, p[tuple(fatia)])
        u = r
    return u


def _fora(a: np.ndarray, mn: np.ndarray, mx: np.ndarray) -> np.ndarray:
    """Quanto cada pixel de a fica fora da faixa [mn, mx] do outro quadro (média dos canais)."""
    return np.maximum(np.maximum(a - mx, mn - a), 0.0).mean(axis=-1)


def comparador(q: np.ndarray, raio: int = RAIO):
    """Função (i, j) -> diferença entre os quadros i e j do clipe: média e percentil 99 por pixel.

    Com raio > 0, um pixel só conta o quanto sai da faixa de cores que o outro quadro tem até `raio` px dali, nos
    dois sentidos (um quadro contra o outro e vice-versa). Assim deslocamento pequeno não conta, mas o que aparece ou
    some no lugar (de um lado ou do outro) conta. A faixa de cada quadro sai uma vez só para o clipe inteiro."""
    if raio <= 0:
        def dif(i: int, j: int) -> tuple[float, float]:
            d = np.abs(q[i] - q[j]).mean(axis=-1)
            return float(d.mean()), float(np.percentile(d, 99))
        return dif
    u = q.clip(0, 255).astype(np.uint8)
    mn, mx = _janela(u, raio, np.minimum), _janela(u, raio, np.maximum)
    miolo = (slice(raio, -raio), slice(raio, -raio))  # na borda, o que entra com a câmera andando não é piscada

    def dif(i: int, j: int) -> tuple[float, float]:
        d = np.maximum(_fora(q[i], mn[j], mx[j]), _fora(q[j], mn[i], mx[i]))[miolo]
        return float(d.mean()), float(np.percentile(d, 99))
    return dif


def piscadas(q: np.ndarray, lim_media: float = LIM_MEDIA, lim_p99: float = LIM_P99,
             raio: int = RAIO) -> tuple[list[int], float, float]:
    """Índices dos quadros que piscam (1 quadro) e a pior nota (média, p99)."""
    ruins: list[int] = []
    pior_m = pior_p = 0.0
    dif = comparador(q, raio)
    viz = [dif(k, k + 1) for k in range(len(q) - 1)]  # quadro e o seguinte
    for k in range(1, len(q) - 1):
        (ma, pa), (mb, pb) = viz[k - 1], viz[k]
        mc, pc = dif(k + 1, k - 1)
        s_m, s_p = min(ma, mb) - mc, min(pa, pb) - pc
        pior_m, pior_p = max(pior_m, s_m), max(pior_p, s_p)
        if s_m > lim_media or s_p > lim_p99:
            ruins.append(k)
    return ruins, pior_m, pior_p


def pontas(q: np.ndarray, raio: int = RAIO) -> tuple[float, float]:
    """Quanto o primeiro e o último quadro destoam do vizinho além do normal (média)."""
    if len(q) < 4:
        return 0.0, 0.0
    dif = comparador(q[[0, 1, 2, -3, -2, -1]], raio)
    return dif(0, 1)[0] - dif(1, 2)[0], dif(5, 4)[0] - dif(4, 3)[0]


def lisos(q: np.ndarray, limite: float = LIM_LISO) -> list[int]:
    g = q.mean(axis=3)
    nota = np.abs(np.diff(g, axis=2)).mean(axis=(1, 2)) + np.abs(np.diff(g, axis=1)).mean(axis=(1, 2))
    return [int(k) for k in np.nonzero(nota < limite)[0]]


def confere(planos: list[dict], pasta_clipes: Path, fps: float, passo: int = 1,
            de_proposito: list[tuple[float, float]] = ()) -> tuple[dict, dict]:
    """Confere cada plano pelo clipe `pNNN.mp4`. Devolve (relatório, quadros pequenos de início/meio/fim).

    `de_proposito`: intervalos (s) em que a cena pisca por querer (clarão de raio, relâmpago dentro da nuvem; ver
    `Encenacao.piscas_de_proposito`). Piscada ali vai para "de_proposito" no relatório e não conta como problema."""
    linhas, miniaturas = [], {}
    folga = passo / fps  # a marca pode cair no quadro de antes ou de depois do clarão

    def querido(t: float) -> bool:
        return any(a - folga <= t <= b + folga for a, b in de_proposito)

    for p in planos:
        clipe = pasta_clipes / f"p{p['i']:03d}.mp4"
        item = {"i": p["i"], "set": p["set"], "t0": p["t0"], "t1": p["t1"]}
        if not clipe.exists():
            linhas.append({**item, "erro": "sem clipe"})
            continue
        q = le_clipe(clipe)
        esperado = len(range(p["f0"], p["f1"], passo))
        rp, pm, pp = piscadas(q) if passo == 1 else ([], 0.0, 0.0)
        ini, fim = pontas(q) if passo == 1 else (0.0, 0.0)
        ls = lisos(q)
        tp = [round(p["t0"] + k * passo / fps, 3) for k in rp]
        pisc = [t for t in tp if not querido(t)]
        item.update(quadros=len(q), esperado=esperado, pior_media=round(pm, 2), pior_p99=round(pp, 2),
                    piscadas=pisc, de_proposito=[t for t in tp if querido(t)],
                    lisos=[round(p["t0"] + k * passo / fps, 3) for k in ls],
                    ponta_ini=round(ini, 2), ponta_fim=round(fim, 2))
        problemas = []
        if len(q) != esperado:
            problemas.append(f"{len(q)} quadros em vez de {esperado}")
        if pisc:
            problemas.append(f"pisca em {len(pisc)} quadro(s)")
        if ls:
            problemas.append(f"{len(ls)} quadro(s) quase liso(s): câmera dentro de algo?")
        if (ini > LIM_MEDIA and not querido(p["t0"])) or (fim > LIM_MEDIA and not querido(p["t1"] - folga)):
            problemas.append("ponta do plano destoa")
        item["problemas"] = problemas
        linhas.append(item)
        if len(q):
            miniaturas[p["i"]] = [q[0], q[len(q) // 2], q[-1]]
    ruins = [x for x in linhas if x.get("problemas") or x.get("erro")]
    return {"planos": linhas, "com_problema": [x["i"] for x in ruins], "total": len(linhas)}, miniaturas


def texto(relatorio: dict) -> str:
    out = [f"{relatorio['total']} planos conferidos, {len(relatorio['com_problema'])} com problema"]
    for x in relatorio["planos"]:
        marca = x.get("erro") or ("; ".join(x["problemas"]) if x.get("problemas") else "ok")
        out.append(f"plano {x['i']:3d} ({x['set']}, {x['t0']:6.2f}-{x['t1']:6.2f}s): {marca}")
    return "\n".join(out)


def folha(planos: list[dict], miniaturas: dict, saida: Path, colunas: int = 4) -> None:
    """Folha de contato: cada plano com o primeiro quadro, o do meio e o último."""
    cw, ch = 3 * W + 8, H + 20
    linhas = (len(planos) + colunas - 1) // colunas
    sheet = Image.new("RGB", (colunas * (cw + 10), max(1, linhas) * (ch + 8)), (18, 18, 18))
    d = ImageDraw.Draw(sheet)
    for k, p in enumerate(planos):
        x0, y0 = (k % colunas) * (cw + 10), (k // colunas) * (ch + 8)
        for j, q in enumerate(miniaturas.get(p["i"], [])):
            sheet.paste(Image.fromarray(q.clip(0, 255).astype(np.uint8)), (x0 + j * (W + 4), y0))
        d.text((x0 + 2, y0 + H + 4), f"p{p['i']} {p['set']} {p['t0']:.2f}-{p['t1']:.2f}s", fill=(230, 230, 230))
    saida.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(saida, quality=86)


def salva(relatorio: dict, pasta: Path) -> Path:
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "conferencia.json").write_text(json.dumps(relatorio, ensure_ascii=False, indent=1), encoding="utf-8")
    p = pasta / "conferencia.txt"
    p.write_text(texto(relatorio) + "\n", encoding="utf-8")
    return p
