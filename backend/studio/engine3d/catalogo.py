"""Catálogo da encenação automática (fase 1 da ADR 0005): tudo o que o diretor (LLM) pode escolher.

Cada item tem nome e uma descrição curta, porque o catálogo vai inteiro no pedido ao LLM. A decupagem que ele devolve
só pode citar nomes daqui; o `compila.py` troca nome por número (posição, ângulo, juntas).

Os lugares ("marcas") de cada cenário saíram do vídeo de teste, onde foram conferidos quadro a quadro: posição dos
pés, para onde a pessoa olha (yaw 0 = de frente para a câmera padrão, que fica em -Y; positivo vira para +X) e a pose
de base. Cenário novo ou marca nova só entra depois de passar por uma prévia.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from studio.engine3d import decals


@dataclass(frozen=True)
class Marca:
    pos: tuple[float, float, float]
    yaw: float
    descr: str
    pose: str = "reto"
    sentado: bool = False  # joelho dobrado (sem ele, a sola do tênis vira uma placa na frente da câmera)
    props: tuple = ()  # objetos na mão (ver cena3d.monta_props)
    rot: tuple[float, float, float] = (0.0, 0.0, 0.0)  # inclinação do corpo em graus (deitado)
    eventos: tuple = ()  # eventos fixos do lugar (boiar na água)


@dataclass(frozen=True)
class Cenario:
    construtor: str  # nome em CENARIOS do Blender (cenarios.py / cenarios2.py)
    descr: str
    marcas: dict[str, Marca]
    opcoes: dict = field(default_factory=dict)  # opções fixas do construtor
    climas: tuple[str, ...] = ()  # valores aceitos em "clima" (o primeiro é o padrão)
    # câmera que já se mostrou boa nos planos do teste: yaw mínimo e máximo e distância máxima (parede atrás)
    cam: tuple[float, float, float] = (-40.0, 40.0, 25.0)
    chuva: tuple[float, float, float, float] | None = None  # área da chuva grossa (x0, x1, y0, y1)
    chove: str = "tempestade"  # clima em que chove; "sempre" = o cenário já é de chuva
    raio: tuple[float, float, float] | None = None  # onde cai o raio da tempestade (x, y, força)


CENARIOS: dict[str, Cenario] = {
    "casa": Cenario("casa", "Quintal na frente de uma casa azul de madeira com varanda branca, flores e gramado; dia de sol.", {
        "quintal_esq": Marca((-1.4, 0.0, 0.0), 6, "no quintal, à esquerda"),
        "quintal_dir": Marca((2.3, 0.9, 0.0), -30, "no quintal, à direita, mais perto da varanda"),
    }, cam=(-30.0, 35.0, 25.0)),
    "salao": Cenario("salao", "Salão de cabeleireiro: cadeira na frente do espelho com moldura iluminada, prateleira de frascos, janela com sol.", {
        "cadeira": Marca((0.0, 0.15, 0.45), 0, "sentado na cadeira do salão, de frente", pose="sentada"),
        "ao_lado_da_cadeira": Marca((2.5, 1.2, 0.0), -18, "em pé ao lado da cadeira (lugar do cabeleireiro)"),
    }, cam=(-20.0, 22.0, 11.0)),
    "patio": Cenario("patio", "Pátio de carros usados no asfalto, com uma lata-velha enferrujada em destaque; dia.", {
        "ao_lado_do_carro": Marca((-1.2, 0.0, 0.0), 14, "em pé ao lado da lata-velha (lugar do vendedor)"),
    }, cam=(-25.0, 25.0, 25.0)),
    "praca_alagada": Cenario("praca", "Praça alagada com palanque de eleição (painel ELEIÇÕES, púlpito com microfone), palácio ao fundo e povo na água de boia e bote; céu fechado.", {
        "palanque_esq": Marca((-2.9, 10.0, 2.6), 8, "no palanque, à esquerda do púlpito", pose="braco_baixo"),
        "palanque_meio": Marca((0.0, 10.4, 2.6), 0, "no palanque, atrás do púlpito", pose="apoia_balcao"),
        "palanque_dir": Marca((2.9, 10.0, 2.6), -8, "no palanque, à direita do púlpito", pose="braco_baixo"),
        "agua_bote_esq": Marca((-4.8, -1.5, -0.5), 160, "na água, sentado num bote, de costas", pose="bote", props=(("bote", "#F2C230"),),
                                eventos=(("boia", 1.0),)),
        "agua_boia_dir": Marca((3.8, -3.0, -1.9), 200, "na água, numa boia, de costas", pose="na_boia", props=(("boia", "#F0607A"),),
                                eventos=(("boia", 1.1),)),
        "agua_boia_meio": Marca((-1.2, 3.2, -1.9), 20, "na água, numa boia, de frente", pose="na_boia", props=(("boia", "#3DB8D8"),),
                                 eventos=(("boia", 0.9),)),
    }, {"agua": 1.0}, cam=(-15.0, 15.0, 30.0), chuva=(-24.0, 24.0, -12.0, 34.0), chove="sempre", raio=(9.0, 26.0, 1.0)),
    "padaria": Cenario("padaria", "Padaria por dentro: balcão-vitrine com bolo, prateleiras de pão no fundo, janelão com sol.", {
        "frente_do_balcao": Marca((-1.7, 0.4, 0.0), 62, "na frente do balcão, virado para quem está atrás dele (lugar do cliente)"),
        "atras_do_balcao": Marca((3.9, 1.5, 0.0), -20, "atrás do balcão, apoiado nele (lugar do padeiro)", pose="apoia_balcao"),
    }, cam=(0.0, 55.0, 15.0)),
    "rua": Cenario("rua", "Calçada de uma rua de casas coloridas atrás de cerca branca com flores, postes; dia de sol ou tempestade.", {
        "calcada": Marca((0.0, 0.0, 0.0), 0, "no meio da calçada, de frente"),
        "calcada_esq": Marca((-1.7, 0.0, 0.0), 24, "na calçada, à esquerda, virado um pouco para a direita (conversa)"),
        "calcada_dir": Marca((1.7, 0.35, 0.0), -26, "na calçada, à direita, virado um pouco para a esquerda (conversa)"),
    }, {"poca": [0.0, 0.0]}, ("dia", "tempestade"), cam=(-30.0, 30.0, 25.0), chuva=(-24.0, 24.0, -12.0, 20.0),
       raio=(5.0, 24.0, 1.0)),
    "rua_loja": Cenario("rua", "Calçada na frente de uma padaria de esquina, casas dos lados; dia.", {
        "calcada_esq": Marca((-1.7, 0.0, 0.0), 24, "na calçada, à esquerda, virado um pouco para a direita (conversa)"),
        "calcada_dir": Marca((1.7, 0.35, 0.0), -26, "na calçada, à direita, virado um pouco para a esquerda (conversa)"),
    }, {"loja": True, "poca": [-1.7, 0.0]}, ("dia",), cam=(-30.0, 30.0, 25.0)),
    "escritorio": Cenario("escritorio", "Escritório com mesas e computadores, janelas; colegas em pé ao fundo.", {
        "mesa": Marca((0.0, 0.0, 0.42), 0, "sentado à mesa, de frente, digitando", pose="digitando"),
        "fundo_esq": Marca((-3.4, 2.4, 0.0), 28, "em pé ao fundo, à esquerda"),
        "fundo_meio": Marca((-0.6, 5.6, 0.0), -6, "em pé bem no fundo"),
        "fundo_dir": Marca((3.6, 2.6, 0.0), -30, "em pé ao fundo, à direita"),
    }, cam=(-5.0, 20.0, 16.0)),
    "cinema": Cenario("cinema", "Sala de cinema escura com poltronas vermelhas; a luz da tela bate no público.", {
        "poltrona_meio": Marca((0.0, 0.0, 0.3), 0, "sentado na poltrona do meio", pose="sentado", sentado=True),
        "poltrona_esq": Marca((-2.7, 0.0, 0.3), 8, "sentado na poltrona à esquerda", pose="sentado", sentado=True),
        "poltrona_dir": Marca((2.7, 0.0, 0.3), -8, "sentado na poltrona à direita", pose="sentado", sentado=True),
        "fileira_de_tras_esq": Marca((-1.35, 3.6, 1.3), 0, "sentado na fileira de trás, à esquerda", pose="sentado", sentado=True),
        "fileira_de_tras_dir": Marca((1.35, 3.6, 1.3), 0, "sentado na fileira de trás, à direita", pose="sentado", sentado=True),
    }, cam=(-8.0, 12.0, 9.5)),
    "dentista": Cenario("dentista", "Consultório de dentista: cadeira reclinada com luminária, armário branco.", {
        "cadeira": Marca((0.0, -1.03, 0.91), 0, "deitado na cadeira do dentista (lugar do paciente)", pose="deitado",
                         rot=(-50.0, 0.0, 0.0)),
        "ao_lado_da_cadeira": Marca((2.6, 2.0, 0.0), -80, "em pé ao lado da cadeira, virado para o paciente (lugar do dentista)"),
    }, cam=(-38.0, 0.0, 14.0)),
    "quarto": Cenario("quarto", "Quarto de criança com cama, ventilador e janela.", {
        "na_cama": Marca((0.0, 0.6, 1.55), 0, "em pé em cima da cama, de frente"),
    }, {"variante": "narrador"}, cam=(-28.0, 8.0, 14.0)),
    "quarto_menina": Cenario("quarto", "Quarto de menina com tapete, cama e roupas para dobrar.", {
        "no_chao": Marca((0.0, -0.1, -0.05), 0, "sentada no chão, de frente", pose="sentado", sentado=True),
    }, {"variante": "bia"}, cam=(-22.0, 14.0, 12.5)),
    "sala_avo": Cenario("sala_avo", "Sala da casa da avó: sofá florido, quadros, oratório.", {
        "no_chao": Marca((0.0, 0.0, -0.6), 0, "sentado no chão da sala, de frente", pose="sentado_baixo"),
        "perto_do_oratorio": Marca((-1.5, 1.6, 0.0), 35, "em pé perto do oratório, virado para a direita"),
    }, cam=(-15.0, 20.0, 13.5)),
    "mudanca": Cenario("mudanca", "Frente de uma casa no dia da mudança: caminhão aberto e caixas de papelão.", {
        "esq": Marca((-1.45, 0.0, 0.0), 24, "em pé à esquerda, virado um pouco para a direita (conversa)"),
        "dir": Marca((1.35, 0.25, 0.0), -26, "em pé à direita, virado um pouco para a esquerda (conversa)"),
    }, cam=(-45.0, 40.0, 25.0)),
    "tv": Cenario("tv", "Estúdio de TV com telão colorido atrás (sol desenhado); quem está ali parece apresentadora.", {
        "apresentadora": Marca((-1.7, 0.0, 0.0), 14, "em pé na frente do telão, apresentando", pose="apresenta"),
    }, cam=(-18.0, 32.0, 14.0)),
    "rodoviaria": Cenario("rodoviaria", "Rodoviária: plataforma coberta com ônibus azul parado e bancos.", {
        "plataforma_esq": Marca((-1.9, -0.9, 0.0), 30, "na plataforma, à esquerda, virado para a direita (conversa)"),
        "plataforma_dir": Marca((1.7, 0.6, 0.0), -42, "na plataforma, à direita, virado para a esquerda (conversa)"),
        "porta_do_onibus": Marca((3.2, 4.35, 0.45), 180, "subindo no ônibus, de costas", pose="sobe_onibus"),
    }, {"arco": False}, ("sol", "tempestade", "tarde"), cam=(-50.0, 50.0, 25.0), chuva=(-26.0, 22.0, -12.0, 24.0),
       raio=(1.6, 22.0, 1.3)),
    "rodoviaria_banco": Cenario("rodoviaria", "Banco de espera na frente da rodoviária, fim de tarde.", {
        "banco_esq": Marca((-1.3, 0.05, -0.05), 8, "sentado no banco, à esquerda", pose="sentado_banco", sentado=True),
        "banco_dir": Marca((1.3, 0.05, -0.05), -8, "sentado no banco, à direita", pose="sentado_banco", sentado=True),
    }, {"banco_frente": True}, ("tarde", "sol"), cam=(-32.0, 12.0, 15.0)),
}

POSES: dict[str, dict] = {  # juntas em graus (x, y, z): ombro_d/e, quadril_d/e, joelho_d/e
    "reto": {},
    "segura_blusa": {"ombro_d": [-75, 0, 8], "ombro_e": [-75, 0, -8]},
    "maos_juntas": {"ombro_d": [-30, 0, 26], "ombro_e": [-30, 0, -26]},
    "bracos_cruzados": {"ombro_d": [-84, 0, 54], "ombro_e": [-72, 0, -52]},
    "sentada": {"quadril_d": [-90, 0, 0], "quadril_e": [-90, 0, 0], "ombro_d": [-16, 0, 2], "ombro_e": [-16, 0, -2]},
    "braco_baixo": {"ombro_e": [-6, -10, 0], "ombro_d": [-6, 10, 0]},
    "apresenta": {"ombro_e": [-24, -74, 0], "ombro_d": [-8, 12, 0]},
    "aponta_e": {"ombro_e": [-88, 0, -8], "ombro_d": [-10, 4, 0]},
    "aponta_camera": {"ombro_d": [-94, 0, 16], "ombro_e": [-6, -10, 0]},
    "sentado": {"quadril_d": [-90, 0, 0], "quadril_e": [-90, 0, 0], "joelho_d": [90, 0, 0], "joelho_e": [90, 0, 0],
                "ombro_d": [-22, 0, 4], "ombro_e": [-22, 0, -4]},
    "digitando": {"quadril_d": [-90, 0, 0], "quadril_e": [-90, 0, 0], "ombro_d": [-72, 0, 14], "ombro_e": [-72, 0, -14]},
    "deitado": {"quadril_d": [-40, 0, 0], "quadril_e": [-40, 0, 0], "ombro_d": [-12, 6, 0], "ombro_e": [-12, -6, 0]},
    "reza": {"ombro_d": [-150, 0, 34], "ombro_e": [-150, 0, -34]},
    "sentado_baixo": {"quadril_d": [-52, 0, 0], "quadril_e": [-52, 0, 0], "ombro_d": [-14, 4, 0], "ombro_e": [-14, -4, 0]},
    "bracos_abertos": {"ombro_d": [-34, 74, 0], "ombro_e": [-34, -74, 0]},
    "segura_frente": {"ombro_d": [-35, 0, 30], "ombro_e": [-35, 0, -30]},
    "apoia_balcao": {"ombro_d": [-58, 0, 16], "ombro_e": [-58, 0, -16]},
    "sobe_onibus": {"quadril_d": [-48, 0, 0], "ombro_d": [-70, 0, 6], "ombro_e": [8, -16, 0]},
    "maos_rosto": {"ombro_d": [-150, 0, 50], "ombro_e": [-150, 0, -50]},
    "sentado_banco": {"quadril_d": [-90, 0, 0], "quadril_e": [-90, 0, 0], "joelho_d": [90, 0, 0], "joelho_e": [90, 0, 0],
                      "ombro_d": [-30, 0, 6], "ombro_e": [-30, 0, -6]},
    "bote": {"quadril_d": [-90, 0, 0], "quadril_e": [-90, 0, 0], "ombro_d": [-40, 30, 0], "ombro_e": [-40, -30, 0]},
    "na_boia": {"ombro_d": [-24, 42, 0], "ombro_e": [-24, -42, 0]},
}

# poses que o diretor pode pedir para quem está em pé (as de sentar/deitar vêm da marca)
POSES_EM_PE: dict[str, str] = {
    "reto": "parado, braços soltos",
    "braco_baixo": "braços um pouco abertos, à vontade",
    "maos_juntas": "mãos juntas na frente (tímido, esperando)",
    "bracos_cruzados": "braços cruzados (bravo, desconfiado)",
    "segura_blusa": "segurando a blusa na frente (sem graça)",
    "apresenta": "braço aberto apresentando algo ao lado",
    "aponta_e": "apontando para a esquerda da tela",
    "aponta_camera": "apontando para quem assiste",
    "bracos_abertos": "braços abertos (alegria, abraço, 'olha só')",
    "segura_frente": "segurando algo na frente do corpo",
    "maos_rosto": "mãos no rosto (vergonha, desespero)",
    "reza": "mãos para o alto (rezando, comemorando)",
}
POSES_SENTADO: dict[str, str] = {
    "sentado": "sentado, mãos no colo",
    "digitando": "sentado com as mãos na frente, digitando",
}

EXPRESSOES: dict[str, str] = {
    "neutro": "rosto parado",
    "sorriso": "sorriso leve",
    "sorrisao": "sorriso grande, feliz",
    "riso": "rindo de olhos fechados",
    "orgulho": "satisfeito, convencido",
    "deboche": "zombando",
    "decidido": "determinado, sério",
    "apaixonado": "olhos de coração",
    "ganso": "bobo, encantado, bochecha corada",
    "sem_graca": "sem graça, envergonhado",
    "nervoso": "nervoso, ansioso",
    "susto": "assustado, surpreso",
    "emburrado": "bravo, emburrado",
    "grito": "gritando de raiva",
    "triste": "triste",
    "triste_fala": "triste falando",
    "choro": "chorando",
    "choro_feliz": "chorando de alegria",
}

# ação: (descrição, forma) — "instante" = um momento (palavra); "trecho" = de uma palavra até outra
ACOES: dict[str, tuple[str, str]] = {
    "pulo": ("pula de alegria ou de susto", "instante"),
    "alivio": ("solta o ar, aliviado (corpo sobe e desce)", "instante"),
    "bufa": ("bufa de raiva (tranco curto)", "instante"),
    "pisa": ("bate o pé no chão", "instante"),
    "nervoso": ("treme de nervoso", "trecho"),
    "balanco": ("balança o corpo de um lado para o outro (dançando, à toa)", "trecho"),
    "quica": ("quica no lugar de alegria", "trecho"),
    "acena": ("acena com a mão", "trecho"),
    "ri": ("gargalhada: sacode o corpo, cabeça para trás", "trecho"),
    "treme": ("treme de frio ou de medo", "trecho"),
    "soluco": ("soluça chorando", "trecho"),
    "digita": ("digita (sentado à mesa)", "trecho"),
}

CABELOS: dict[str, str] = {
    "curto": "curto com franja",
    "topete": "curto com topete",
    "baguncado": "bagunçado, mechas para um lado",
    "longo": "comprido e solto até os ombros",
    "chanel": "chanel (na altura do queixo)",
    "coque": "preso em coque no alto",
    "trancas": "duas tranças compridas na frente dos ombros",
    "trancas_curtas": "duas tranças curtas",
    "careca": "careca",
}

EXTRAS: dict[str, str] = {
    "gola_polo": "camisa polo (gola e botões)",
    "camisa_v": "gola em V",
    "gravata": "gravata",
    "lapela": "paletó (lapela)",
    "avental": "avental",
    "blusa_aberta": "blusa aberta por cima",
    "jaqueta": "jaqueta aberta sobre camiseta branca",
    "moletom": "moletom com capuz caído e bolso",
    "saia": "saia",
    "vestido": "vestido comprido",
    "bermuda": "bermuda (canela de fora)",
    "toalha": "toalha no pescoço",
    "chapeu_palha": "chapelão de palha",
    "chapeu_chef": "chapéu de cozinheiro",
    "galochas": "galochas",
}

PORTES: dict[str, float] = {"adulto": 1.0, "adolescente": 0.86, "idoso": 0.88, "crianca": 0.7}  # escala do boneco

# objeto na mão: (descrição, juntas do braço que segura, item de "props" do cena3d.monta_props)
OBJETOS: dict[str, tuple[str, dict, tuple]] = {
    "guarda_chuva": ("guarda-chuva aberto, braço direito para cima", {"ombro_d": [-164, 0, 12]},
                     ("guarda_chuva", "d", "#2F6FD0")),
    "pipoca": ("balde de pipoca na frente do corpo", {"ombro_d": [-48, 0, 24], "ombro_e": [-48, 0, -24]}, ("pipoca",)),
    "barquinho": ("barquinho de papel nas mãos", {"ombro_d": [-52, 0, 26], "ombro_e": [-52, 0, -26]}, ("barquinho",)),
    "bengala": ("bengala na mão direita", {"ombro_d": [-14, 0, 4]}, ("bengala", "d")),
}
# objetos presos ao corpo (não à mão) que ficam no colo de quem está sentado: uma pose que usa os braços solta o
# objeto, que continua no colo. Guarda-chuva e bengala vão presos ao braço e seguram o braço na pose do objeto.
OBJETOS_NO_COLO = frozenset({"pipoca"})

# nuvenzinha que segue a cabeça de alguém e chove só nele (a piada do vídeo de teste)
NUVENS: dict[str, str] = {
    # Sem sentido de emoção: com "azar, tristeza" o diretor punha nuvem no narrador em todo vídeo (05/12).
    "chuva": "nuvem cinza pequena chovendo só em cima da pessoa",
    "tempestade": "nuvem escura com relâmpagos em cima da pessoa",
}

# tamanho do plano: altura que cabe na tela na distância do alvo (unidades do Blender; o boneco tem ~5,5 de altura)
TIPOS_PLANO: dict[str, str] = {
    "close": "rosto e ombros de uma pessoa",
    "medio": "da cintura para cima; cabe uma pessoa ou duas lado a lado",
    "geral": "corpo inteiro de todos que estão na cena, com um pouco do cenário",
    "aberto": "o cenário inteiro, pessoas pequenas (para abrir uma cena)",
    "ombro": "por cima do ombro de uma pessoa, olhando a outra (conversa)",
}
LADOS = ("frente", "esquerda", "direita")
MOVIMENTOS: dict[str, str] = {
    "aproxima": "a câmera chega um pouco mais perto (padrão)",
    "afasta": "a câmera se afasta um pouco",
    "parado": "quase parada (só a mão do operador)",
    "passa": "a câmera desliza de lado",
}


def expressoes_validas() -> set[str]:
    return set(EXPRESSOES) & set(decals.EXPR)
