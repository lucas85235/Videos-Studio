"""O agente do Offscreen (ADR 0006).

Ele roda dentro do app, enquanto o app está aberto, sem processo à parte no Windows.

- Fase 0, o laço: o laço único do processo (`runtime`), a batida e o tempo que o agente ficou sem rodar (`state`),
  os eventos guardados no banco (`events`) e o despachante com as regras por tipo de evento (`handlers`).
- Fase 1, o cérebro: os ajustes de autonomia e orçamento (`settings`), o catálogo de ações tipadas (`catalog`), o
  governador (`governor`), o diário das ações (`journal`), o contexto e o ciclo do cérebro (`context`, `brain`,
  job `agent_cycle` em `tasks`), a conversa (`chat`) e as regras por evento (`rules`).
"""
