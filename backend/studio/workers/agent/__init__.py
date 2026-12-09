"""O agente do Offscreen (ADR 0006).

Fase 0, sempre ligado: o laço único do processo (`runtime`), a batida e as janelas em que o app ficou parado
(`state`), os eventos guardados no banco (`events`) e o despachante com as regras por tipo de evento (`handlers`),
a energia do Windows (`power`), os arquivos que o supervisor e o vigia leem (`files`) e o que está instalado para
ficar ligado 24 horas (`install`). O supervisor e o vigia ficam fora deste pacote, em `studio/supervisor.py`, porque
só podem usar a biblioteca padrão.
"""
