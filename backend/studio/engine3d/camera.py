"""Câmera automática (fase 1 da ADR 0005): do pedido do diretor aos números da câmera.

O diretor (LLM) pede o plano em palavras: tipo (close, medio, geral, aberto, ombro), quem está em foco, de que lado e
como a câmera se mexe. Aqui isso vira o "cam" da encenação (alvo, yaw, pitch, dist, lente), na convenção do
`cena3d.anima_camera`:

    pos = alvo + dist * (sin(yaw) cos(pitch), -cos(yaw) cos(pitch), sin(pitch))

yaw 0 põe a câmera em -Y olhando para +Y; a pessoa com yaw 0 olha para -Y, de frente para essa câmera. O sensor tem
36 mm no lado maior: no retrato 1080x1920, a lente L mostra 36*d/L de altura a d unidades do alvo.

A conferência daqui não abre o Blender. Ela projeta as cabeças (esferas) e os corpos (cilindros) e vê se o rosto em
foco cabe na tela, fica acima da faixa da legenda, está virado para a câmera e não está tampado por outra pessoa, se
quem está fora de foco e mais perto da câmera não enche o quadro (a nuca de alguém na beira de um close), e se a
câmera não está dentro de ninguém. Parede e balcão ficam para a conferência com raios no Blender.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

SENSOR = 36.0
ASPECTO = 1080 / 1920
ALTURA_CABECA = 4.66  # centro da cabeça acima dos pés (r6.altura_cabeca)
ALTURA_OMBRO = 4.0  # r6.PESCOCO_Z
CAB_R = 0.62  # r6.CAB_R
CAB_H = 1.22  # r6.CAB_H
CAB_SILHUETA = 0.85  # raio do contorno da cabeça com cabelo visto de qualquer lado (caixa de 1,24 de cantos redondos)
CORPO_R = 0.9  # raio do cilindro do tronco, para ver quem tampa quem
LARGURA = 2.6  # largura do boneco com os braços
FAIXA_LEGENDA = (0.64, 0.80)  # fração da altura, de cima para baixo, onde passa a legenda
VIRADA_MAX = 75.0  # rosto em foco virado mais que isso para longe da câmera = de costas
INVASAO_MAX = 0.04  # fração do quadro que alguém fora de foco, entre a câmera e o foco, pode tampar
PERFIL = ("hermite", 1.3, 0.8)  # sai rápido e assenta, como nos planos do teste


@dataclass(frozen=True)
class Tamanho:
    altura: float  # altura de mundo que cabe na tela na distância do alvo
    lente: float
    pitch: float
    cabeca_y: float  # centro da cabeça mais alta, em fração da altura da tela (de cima)
    dof: float | None


TAMANHOS: dict[str, Tamanho] = {  # medidos nos planos do teste
    "close": Tamanho(4.2, 48, 2, 0.40, 4.0),
    "medio": Tamanho(6.4, 42, 3, 0.40, 4.0),
    "geral": Tamanho(12.0, 34, 7, 0.36, None),
    "aberto": Tamanho(17.0, 30, 8, 0.45, None),
    "ombro": Tamanho(5.2, 45, 3, 0.40, 4.0),
}
LADO_YAW = {"frente": 0.0, "esquerda": -30.0, "direita": 30.0}
DESVIOS = (0.0, 18.0, 34.0, 50.0)  # giro da nova tentativa quando a conferência no Blender recusou a câmera
SOBE_TENTATIVA = 10.0
"""Graus a mais de pitch a cada nova tentativa: a câmera sobe e olha por cima de quem está no caminho. Quem está sentado
na frente (o narrador na mesa do escritório, com os braços para a frente) fica fora da conta daqui; chegar mais perto
pela frente punha a câmera dentro da manga dele (05/12/2026: 2,5 s de quadro liso no vídeo da firma)."""
DE_CIMA = (0.7, 35.0)  # rosto apontando para cima (deitado): a câmera sobe 70% do ângulo dele, até 35 graus


# ---------------------------------------------------------------------------------------------------- pessoas
def _gira(v, rot_graus, yaw: float) -> np.ndarray:
    """Euler XYZ do Blender (primeiro X, depois Y, depois Z), com o yaw somado ao Z."""
    ax, ay = math.radians(rot_graus[0]), math.radians(rot_graus[1])
    az = math.radians(rot_graus[2] + yaw)
    x, y, z = v
    y, z = y * math.cos(ax) - z * math.sin(ax), y * math.sin(ax) + z * math.cos(ax)
    x, z = x * math.cos(ay) + z * math.sin(ay), -x * math.sin(ay) + z * math.cos(ay)
    x, y = x * math.cos(az) - y * math.sin(az), x * math.sin(az) + y * math.cos(az)
    return np.array([x, y, z])


@dataclass(frozen=True)
class Pessoa:
    nome: str
    pos: tuple[float, float, float]
    yaw: float = 0.0
    escala: float = 1.0
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0)
    giro: float = 0.0  # cabeça virada em relação ao corpo (graus, como o yaw): gira em volta do eixo do corpo

    def ponto(self, altura: float) -> np.ndarray:
        """Ponto do eixo do corpo a `altura` (do boneco em escala 1) acima dos pés."""
        return np.asarray(self.pos, float) + _gira((0.0, 0.0, altura * self.escala), self.rot, self.yaw)

    def cabeca(self) -> np.ndarray:
        return self.ponto(ALTURA_CABECA)

    def rosto(self) -> np.ndarray:
        """Para onde o rosto aponta (unitário): o giro da cabeça vem antes da inclinação e do yaw do corpo, como na
        cadeia de pais do boneco no Blender (raiz > corpo > pescoço > cabeça)."""
        g = math.radians(self.giro)
        return _gira((math.sin(g), -math.cos(g), 0.0), self.rot, self.yaw)


# ---------------------------------------------------------------------------------------------------- geometria
def posicao(alvo, yaw: float, pitch: float, dist: float) -> np.ndarray:
    y, p = math.radians(yaw), math.radians(pitch)
    return np.asarray(alvo, float) + dist * np.array([math.sin(y) * math.cos(p), -math.cos(y) * math.cos(p), math.sin(p)])


def projeta(ponto, cam, alvo, lente: float) -> tuple[float, float, float]:
    """(x, y, profundidade): x de -1 (borda esquerda) a 1 (direita); y em fração da altura, 0 em cima e 1 embaixo."""
    cam = np.asarray(cam, float)
    f = np.asarray(alvo, float) - cam
    f /= np.linalg.norm(f)
    r = np.cross(f, (0.0, 0.0, 1.0))
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    v = np.asarray(ponto, float) - cam
    z = float(v @ f)
    if z <= 1e-6:
        return 0.0, 0.5, z
    th = SENSOR / 2 / lente
    return float(v @ r) / z / (th * ASPECTO), 0.5 - float(v @ u) / z / th / 2, z


def _seg_seg(p1, q1, p2, q2) -> tuple[float, float]:
    """Menor distância entre os segmentos p1-q1 e p2-q2 e onde ela cai no primeiro (0..1).
    Ericson, Real-Time Collision Detection, 5.1.9."""
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e, f = float(d1 @ d1), float(d2 @ d2), float(d2 @ r)
    if e <= 1e-12:
        s = min(1.0, max(0.0, -float(d1 @ r) / a)) if a > 1e-12 else 0.0
        return float(np.linalg.norm(p1 + d1 * s - p2)), s
    if a <= 1e-12:
        t = min(1.0, max(0.0, f / e))
        return float(np.linalg.norm(p1 - p2 - d2 * t)), 0.0
    c, b = float(d1 @ r), float(d1 @ d2)
    den = a * e - b * b
    s = min(1.0, max(0.0, (b * f - c * e) / den)) if den > 1e-12 else 0.0
    t = (b * s + f) / e
    if t < 0.0:
        t, s = 0.0, min(1.0, max(0.0, -c / a))
    elif t > 1.0:
        t, s = 1.0, min(1.0, max(0.0, (b - c) / a))
    return float(np.linalg.norm(p1 + d1 * s - (p2 + d2 * t))), s


def tampa(cam, alvo, outro: Pessoa) -> bool:
    """A cabeça ou o tronco de `outro` fica na frente de `alvo`, vistos de `cam`."""
    cam, alvo = np.asarray(cam, float), np.asarray(alvo, float)
    d, s = _seg_seg(cam, alvo, outro.cabeca(), outro.cabeca())
    if d < CAB_R * outro.escala * 1.05 and s < 0.97:
        return True
    # tronco: eixo dos quadris até meio raio abaixo do ombro, para a tampa arredondada não sobrar acima do ombro
    d, s = _seg_seg(cam, alvo, outro.ponto(0.3), outro.ponto(ALTURA_OMBRO - CORPO_R / 2))
    return d < CORPO_R * outro.escala and s < 0.97


_GRADE = np.stack(np.meshgrid((np.arange(18) + 0.5) / 18 * 2 - 1, (np.arange(32) + 0.5) / 32 * 2 - 1), -1).reshape(-1, 2)


def ocupa(cam, alvo, lente: float, p: Pessoa, z_max: float) -> float:
    """Fração do quadro que a cabeça (disco) e o tronco (cápsula do quadril ao ombro) de `p` tampam, contando só o
    que está a menos de `z_max` da câmera na direção do olhar. Conta numa grade de 18x32 pontos da tela."""
    cam = np.asarray(cam, float)
    f = np.asarray(alvo, float) - cam
    f /= np.linalg.norm(f)
    r = np.cross(f, (0.0, 0.0, 1.0))
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    th = SENSOR / 2 / lente
    grade = _GRADE * (th * ASPECTO, th)  # em tangente: o disco de raio R/z fica redondo

    def tela(pt) -> tuple[np.ndarray, float]:
        v = np.asarray(pt, float) - cam
        z = float(v @ f)
        return (np.array([float(v @ r), float(v @ u)]) / z if z > 0.05 else np.zeros(2)), z

    tampado = np.zeros(len(grade), bool)
    c, z = tela(p.cabeca())
    if 0.05 < z < z_max:
        raio = CAB_SILHUETA * p.escala / z
        tampado |= ((grade - c) ** 2).sum(1) < raio * raio
    (a, za), (b, zb) = tela(p.ponto(2.6)), tela(p.ponto(3.4))
    if za > 0.05 and zb > 0.05 and tela(p.ponto(3.0))[1] < z_max:
        ra, rb = 0.95 * p.escala / za, 0.95 * p.escala / zb
        ab = b - a
        t = np.clip(((grade - a) @ ab) / max(float(ab @ ab), 1e-12), 0.0, 1.0)
        perto = a + t[:, None] * ab
        tampado |= ((grade - perto) ** 2).sum(1) < (ra + t * (rb - ra)) ** 2
    return float(tampado.mean())


def _media_angulos(angulos) -> float:
    rad = [math.radians(a) for a in angulos]
    return math.degrees(math.atan2(sum(map(math.sin, rad)), sum(map(math.cos, rad))))


# ---------------------------------------------------------------------------------------------------- tomada
@dataclass
class Tomada:
    tipo: str
    alvo: list  # formato da encenação: [nome, dz, [dx, dy, 0]] (cabeça no início do plano) ou [x, y, z]
    alvo_pt: np.ndarray  # o mesmo alvo em coordenadas, estimado aqui
    yaw: tuple[float, float]
    pitch: tuple[float, float]
    dist: tuple[float, float]
    lente: float
    dof: float | None = None
    perfil: tuple = PERFIL
    problemas: list[str] = field(default_factory=list)
    foco: list[str] = field(default_factory=list)  # quem a tomada mostra de fato (o close fica só com o primeiro)

    def pontas(self) -> list[tuple[float, float, float]]:
        return [(self.yaw[i], self.pitch[i], self.dist[i]) for i in (0, 1)]

    def posicoes(self) -> list[np.ndarray]:
        return [posicao(self.alvo_pt, *q) for q in self.pontas()]

    def altura(self) -> float:
        """Altura de mundo na tela, na distância do alvo, no começo do plano."""
        return SENSOR * self.dist[0] / self.lente

    def cam(self) -> dict:
        r2 = lambda v: round(float(v), 2)  # noqa: E731
        alvo = [r2(v) for v in self.alvo] if not isinstance(self.alvo[0], str) else \
            [self.alvo[0], r2(self.alvo[1]), [r2(v) for v in self.alvo[2]]]
        c = {"alvo": alvo, "yaw": [r2(v) for v in self.yaw], "pitch": [r2(v) for v in self.pitch],
             "dist": [r2(v) for v in self.dist], "lente": [r2(self.lente)] * 2, "perfil": list(self.perfil)}
        if self.dof:
            c["dof"] = self.dof
        return c


def confere(t: Tomada, foco: list[Pessoa], pessoas: list[Pessoa], ignora: frozenset[str] = frozenset()) -> list[str]:
    """Problemas de enquadramento no começo e no fim do movimento (sem o cenário). `ignora` = quem pode encher a
    beira do quadro de propósito (o ombro do plano por cima do ombro)."""
    probs: list[str] = []
    tw = SENSOR / 2 / t.lente * ASPECTO
    em_foco = {p.nome for p in foco}
    for cam in t.posicoes():
        if foco:  # quem está fora de foco e mais perto que o rosto em foco não pode encher o quadro
            z_foco = min(projeta(p.cabeca(), cam, t.alvo_pt, t.lente)[2] for p in foco)
            for o in pessoas:
                if o.nome not in em_foco and o.nome not in ignora:
                    frac = ocupa(cam, t.alvo_pt, t.lente, o, z_foco - 0.8)
                    if frac > INVASAO_MAX:
                        probs.append(f"{o.nome} na frente da câmera ({round(frac * 100)}% do quadro)")
        for p in pessoas:
            perto_cabeca = np.linalg.norm(cam - p.cabeca()) < CAB_R * p.escala * 1.8
            perto_corpo = _seg_seg(cam, cam, p.ponto(0.3), p.ponto(ALTURA_OMBRO))[0] < (CORPO_R + 0.4) * p.escala
            if perto_cabeca or perto_corpo:
                probs.append(f"câmera dentro de {p.nome}")
        for p in foco:
            h = p.cabeca()
            x, y, z = projeta(h, cam, t.alvo_pt, t.lente)
            if z <= 0:
                probs.append(f"{p.nome} atrás da câmera")
                continue
            raio = CAB_R * p.escala / z / tw
            if abs(x) + raio * 0.5 > 1.0:
                probs.append(f"rosto de {p.nome} cortado na lateral")
            if y < 0.08:
                probs.append(f"rosto de {p.nome} cortado em cima")
            elif y > FAIXA_LEGENDA[0]:
                probs.append(f"rosto de {p.nome} na faixa da legenda")
            para_cam = (cam - h) / np.linalg.norm(cam - h)
            if float(p.rosto() @ para_cam) < math.cos(math.radians(VIRADA_MAX)):
                probs.append(f"{p.nome} de costas para a câmera")
            for o in pessoas:
                if o.nome != p.nome and tampa(cam, h, o):
                    probs.append(f"{o.nome} tampa o rosto de {p.nome}")
    return list(dict.fromkeys(probs))


def _movimento(movimento: str, yaw0: float, pitch: float, d: float, sinal: int):
    if movimento == "afasta":
        return (yaw0, yaw0 + 3 * sinal), (pitch, pitch + 1.0), (0.93 * d, 1.07 * d)
    if movimento == "parado":
        return (yaw0, yaw0 + 1 * sinal), (pitch, pitch), (d, 0.985 * d)
    if movimento == "passa":
        return (yaw0 - 7 * sinal, yaw0 + 7 * sinal), (pitch, pitch), (d, 0.97 * d)
    return (yaw0, yaw0 + 3 * sinal), (pitch + 1.2, pitch), (1.07 * d, 0.93 * d)  # aproxima


def _monta(tipo: str, foco: list[Pessoa], yaw0: float, movimento: str, sinal: int,
           dist_max: float, sobe: float = 0.0) -> Tomada:
    tam = TAMANHOS[tipo]
    esc = max(p.escala for p in foco)
    cabecas = np.array([p.cabeca() for p in foco])
    topo = float(cabecas[:, 2].max())
    alt = tam.altura * (max(esc, 0.75) if tipo in ("close", "medio") else 1.0)
    if tipo != "close":  # todo mundo em foco cabe na largura
        direita = np.array([math.cos(math.radians(yaw0)), math.sin(math.radians(yaw0)), 0.0])
        proj = cabecas @ direita
        alt = max(alt, (float(proj.max() - proj.min()) + LARGURA * esc) * 1.15 / ASPECTO)
    if tipo == "medio":  # a cabeça mais baixa acima da legenda
        alt = max(alt, (topo - float(cabecas[:, 2].min())) / (FAIXA_LEGENDA[0] - 0.06 - tam.cabeca_y))
    if tipo in ("geral", "aberto"):  # os pés de todos na tela
        pes = min(p.pos[2] for p in foco)
        alt = max(alt, (topo - pes) / (0.94 - tam.cabeca_y))
    centro = cabecas.mean(axis=0)
    alvo_pt = np.array([centro[0], centro[1], topo - (0.5 - tam.cabeca_y) * alt])
    lente = tam.lente
    d = alt * lente / SENSOR
    if d * 1.07 > dist_max:  # parede atrás: chega mais perto com lente mais aberta
        d = dist_max / 1.07
        lente = max(22.0, SENSOR * d / alt)
    yaw, pitch, dist = _movimento(movimento, yaw0, _pitch(tipo, tam, foco) + sobe, d, sinal)
    if tipo == "aberto":
        alvo = [float(v) for v in alvo_pt]
    else:
        h0 = foco[0].cabeca()
        alvo = [foco[0].nome, float(alvo_pt[2] - h0[2]), [float(alvo_pt[0] - h0[0]), float(alvo_pt[1] - h0[1]), 0.0]]
    return Tomada(tipo, alvo, alvo_pt, yaw, pitch, dist, lente, tam.dof)


def _pitch(tipo: str, tam: Tamanho, foco: list[Pessoa]) -> float:
    """No plano fechado de quem está deitado, a câmera na altura da cabeça vê o queixo de baixo e o próprio peito
    tampa o rosto: ela sobe e olha para baixo, na direção do rosto."""
    if tipo not in ("close", "medio") or not foco:
        return tam.pitch
    sobe = max(math.degrees(math.asin(min(1.0, max(-1.0, float(p.rosto()[2]))))) for p in foco)
    return max(tam.pitch, min(DE_CIMA[1], DE_CIMA[0] * sobe))


def _nota(t: Tomada, yaw0: float, alt_tipo: float) -> float:
    return 100.0 * len(t.problemas) + 0.6 * abs(t.yaw[0] - yaw0) + 25.0 * max(0.0, t.altura() / alt_tipo - 1.0)


def _ombro(alvo_p: Pessoa, de: Pessoa, pessoas: list[Pessoa], lado: str, limites,
           outro_lado: bool = False) -> Tomada | None:
    """Câmera atrás e ao lado da cabeça de `de`, olhando `alvo_p`; o raio até o rosto passa longe da cabeça de `de`."""
    a, b = de.cabeca(), alvo_p.cabeca()
    u = (b - a)[:2]
    dab = float(np.linalg.norm(u))
    if dab < 1.0:
        return None
    u /= dab
    s = np.array([-u[1], u[0]])  # à esquerda de quem olha de `de` para `alvo_p`
    atras, folga = 3.0, 0.95 * max(de.escala, 1.0)
    lateral = folga * (dab + atras) / dab
    tam = TAMANHOS["ombro"]
    alt = tam.altura * max(alvo_p.escala, 0.75)
    opcoes = []
    for sinal in (1, -1):
        xy = a[:2] - u * atras + s * sinal * lateral
        opcoes.append((sinal, np.array([xy[0], xy[1], a[2] + 0.35])))
    if lado == "esquerda":
        opcoes.sort(key=lambda o: o[1][0])
    elif lado == "direita":
        opcoes.sort(key=lambda o: -o[1][0])
    else:  # o lado aberto do cenário fica em -Y
        opcoes.sort(key=lambda o: o[1][1])
    if outro_lado:
        opcoes.reverse()
    melhor = None
    for sinal, cam in opcoes:
        fwd = b - cam
        db = float(np.linalg.norm(fwd))
        fwd /= db
        dir_ = np.cross(fwd, (0.0, 0.0, 1.0))
        dir_ /= np.linalg.norm(dir_)
        lente = min(60.0, max(28.0, SENSOR * db / alt))
        tw = SENSOR / 2 / lente * ASPECTO
        # sinal 1: câmera à esquerda da linha, `de` aparece à direita; quem está em foco vai para a esquerda
        x_b = -0.3 * sinal
        alvo_pt = b - dir_ * (x_b * tw * db)
        alvo_pt[2] = b[2] - (0.5 - tam.cabeca_y) * alt
        v = cam - alvo_pt
        dist = float(np.linalg.norm(v))
        yaw = math.degrees(math.atan2(v[0], -v[1]))
        pitch = math.degrees(math.asin(v[2] / dist))
        alvo = [alvo_p.nome, float(alvo_pt[2] - b[2]), [float(alvo_pt[0] - b[0]), float(alvo_pt[1] - b[1]), 0.0]]
        t = Tomada("ombro", alvo, alvo_pt, (yaw, yaw), (pitch, pitch), (1.03 * dist, 0.97 * dist),
                   SENSOR * dist / alt, tam.dof)
        t.problemas = confere(t, [alvo_p], pessoas, frozenset({de.nome}))
        t.foco = [alvo_p.nome]
        # conversa lado a lado pede câmera bem de lado; parede no caminho é a conferência no Blender que acha
        if not limites[0] - 35 <= yaw <= limites[1] + 35:
            t.problemas.append("câmera fora do lado aberto do cenário")
        if 1.03 * dist > limites[2]:
            t.problemas.append("câmera além da parede do cenário")
        if melhor is None or len(t.problemas) < len(melhor.problemas):
            melhor = t
        if not t.problemas:
            break
    return melhor


def enquadra(tipo: str, foco: list[Pessoa], pessoas: list[Pessoa], *, lado: str = "frente",
             movimento: str = "aproxima", de: Pessoa | None = None, vez: int = 0,
             limites: tuple[float, float, float] = (-40.0, 40.0, 25.0), tentativa: int = 0) -> Tomada:
    """Escolhe a câmera do plano. `limites` = (yaw mínimo, yaw máximo, distância máxima) do cenário. Tenta o lado
    pedido e, se a conferência reclamar, ângulos vizinhos; devolve a melhor tomada com os problemas que sobraram.
    `tentativa` > 0 = a conferência no Blender recusou as anteriores (parede, balcão, alguém no caminho): muda o
    ângulo de partida, chega mais perto, sobe a câmera (`SOBE_TENTATIVA`) e, no ombro, troca de lado e depois desiste
    dele."""
    sinal = 1 if vez % 2 == 0 else -1
    if tentativa:
        limites = (limites[0], limites[1], limites[2] * 0.85 ** tentativa)
    if tipo == "ombro":
        if de is not None and foco and de.nome != foco[0].nome and tentativa < 2:
            t = _ombro(foco[0], de, pessoas, lado, limites, outro_lado=tentativa == 1)
            if t is not None and not t.problemas:
                return t
        tipo = "medio"
        foco = foco[:1] or list(pessoas[:1])
    if tipo == "aberto" or not foco:
        foco = list(pessoas)
    if tipo == "close":
        foco = foco[:1]
    base = _media_angulos([p.yaw for p in foco])
    if tipo in ("geral", "aberto"):
        base *= 0.5  # cenário montado para a câmera em -Y: o plano largo fica mais de frente
    def limita(y: float) -> float:
        return min(limites[1], max(limites[0], y))

    y0 = y_base = limita(base + LADO_YAW.get(lado, 0.0))
    if tentativa:  # gira para um lado e, se o limite do cenário segurar, para o outro
        desvio = DESVIOS[min(tentativa, len(DESVIOS) - 1)]
        s0 = sinal if tentativa % 2 else -sinal
        for s in (s0, -s0):
            if abs(limita(y_base + desvio * s) - y_base) >= 5:
                y0 = limita(y_base + desvio * s)
                break
    alt_tipo = TAMANHOS[tipo].altura
    melhor: Tomada | None = None
    vistos = set()
    for k in (0, 8, -8, 16, -16, 26, -26, 38, -38):
        y = round(limita(y0 + k * sinal), 1)
        if y in vistos:
            continue
        vistos.add(y)
        t = _monta(tipo, foco, y, movimento, sinal, limites[2], sobe=SOBE_TENTATIVA * tentativa)
        t.problemas = confere(t, foco, pessoas)
        t.foco = [p.nome for p in foco]
        if melhor is None or _nota(t, y0, alt_tipo) < _nota(melhor, y0, alt_tipo):
            melhor = t
        if not t.problemas and abs(y - y0) < 1e-6:
            break
    assert melhor is not None
    return melhor
