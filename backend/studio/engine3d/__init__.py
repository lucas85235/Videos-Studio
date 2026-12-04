"""Motor 3D de bonecos de blocos (ADR 0005): encenação em JSON -> Blender (Eevee) -> um clipe por plano.

Lado do app (este pacote): formato da encenação, rostos de cada quadro, chamada do Blender com trava, clipes e
conferência. Lado do Blender (`blender/`): monta, anima e renderiza um cenário por processo.

    python -m studio.engine3d render encenacao.json --trabalho PASTA
"""

VERSAO_MOTOR = "0.1"
