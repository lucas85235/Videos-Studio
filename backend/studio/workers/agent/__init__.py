"""O agente do Offscreen (ADR 0006).

Ele roda dentro do app, enquanto o app está aberto, sem processo à parte no Windows.

- Fase 0, o laço: o laço único do processo (`runtime`), a batida e o tempo que o agente ficou sem rodar (`state`),
  os eventos guardados no banco (`events`) e o despachante com as regras por tipo de evento (`handlers`).
- Fase 1, o cérebro: os ajustes de autonomia e orçamento (`settings`), o catálogo de ações tipadas (`catalog`), o
  governador (`governor`), o diário das ações (`journal`), o contexto e o ciclo do cérebro (`context`, `brain`,
  job `agent_cycle` em `tasks`), a conversa (`chat`) e as regras por evento (`rules`).
- Fase 2, o aprendizado: a memória (preferências suas, estratégia, fatos) e a reflexão sobre as suas decisões
  (`memory`), e as previsões, o placar, a revisão das lições e as contas de sinais e de exploração (`learning`).
- Fase 4, os canais novos: a proposta de canal (job `channel_proposal`), a montagem no app depois da sua aprovação,
  as metas e o critério de parada (`channels`).
- Fase 5, os info produtos: sinais de demanda, hipótese, validação, peças de venda, lançamento e vendas por CSV
  (`products`, jobs `product_proposal` e `product_assets`).
- Fase 6, mais autonomia: a regra de publicação de cada canal, a conferência antes de agendar, a pausa depois de um
  envio que falhou e o pedido de mais autonomia com os seus dados (`autonomy`).
"""
