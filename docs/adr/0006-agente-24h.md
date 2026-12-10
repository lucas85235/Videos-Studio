# ADR 0006: Agente para canais, conteúdo e dinheiro, que aprende com os resultados e com você

- **Status:** aceita (08/12/2026). Fase 0 feita em 08/12/2026 e simplificada em 09/12/2026: o agente roda dentro
  do app, só enquanto ele está aberto (decisão 1). Fases 1 (cérebro e governador), 2 (aprendizado), 4 (criação de
  canais), 5 (info produtos) e 6 (mais autonomia, na parte que cabe nas suas decisões) feitas em 09/12/2026. Cada fase saiu num ramo próprio, a partir da anterior, e todas entraram no `develop` em 09/12/2026. As suas decisões estão no fim, junto com as que eu tomei sem você.
- **Contexto:** o Offscreen já faz quase tudo que um canal precisa, mas só quando você pede. O que existe (radar,
  ideias, séries, produção, publicação, métricas, experimentos, lições, comentários, afiliados, rotinas) funciona como
  ferramentas soltas, e a única coisa automática é a rotina da manhã. O pedido é transformar o app num **agente
  especializado** em criar canais, produzir conteúdo e monetizar (inclusive com info produtos), que trabalhe sozinho
  e **aprenda sozinho**, revendo os próprios dados e resultados e também com você. O pedido original falava em 24
  horas por dia; em 09/12/2026 você decidiu que basta ele trabalhar enquanto o app está aberto (decisão 1).

## Resumo

- **Para quem usa:** a primeira tela passa a ser **Agente**. Ela mostra uma conversa, o que ele está fazendo agora, o
  que espera a sua aprovação, o que ele previu e o que aconteceu de fato, e o que aprendeu. Por enquanto tudo fica no
  app; o acesso pelo celular ficou para depois.
- **Por baixo:** o agente não substitui o app. Ele é uma camada de decisão em cima das ferramentas que já existem. As
  peças novas são seis:
  1. um laço dentro do app, enquanto ele está aberto;
  2. um laço que acorda por eventos;
  3. um cérebro que propõe **ações tipadas**;
  4. um **governador** que decide o que pode ser feito sem você;
  5. uma memória com previsões e resultados;
  6. ciclos de reflexão que transformam resultado em regra.
- **"Aprender sozinho" não é treinar um modelo.** O Claude continua o mesmo. O que muda com o tempo é a memória: as
  lições, as suas preferências, a calibração das notas e das previsões e o plano de cada canal. Por isso tudo o que ele
  aprende fica visível, tem evidência e pode ser desfeito.
- **Humano no circuito continua sendo o padrão** (README §1 e §16). O agente prepara tudo e só publica, gasta ou lança
  produto com a sua aprovação. Você libera mais autonomia por tipo de ação, conforme ele acerta.

## O que já existe e vira "mão" do agente

| Precisa | Já existe | Como o agente usa |
|---|---|---|
| Achar nicho | Radar (`workers/radar`): veredito Modelar/Observar, EUA → Brasil, vídeos fora da curva | Base da proposta de canal novo (fase 4) |
| Ideias com nota | `Idea` (nota 0–10, ângulo, evidência), Pesquisa de vídeos (`workers/research`) | Gera, dá nota e aprova as próprias ideias (nível 1) |
| Produzir | Pipeline completo, séries com piloto (`workers/series`, para no portão do roteiro) | Mantém o estoque de cada canal |
| Shorts do longo | `workers/shorts` (projeto derivado, sem voz nem imagem nova) | Corta sozinho depois de cada longo |
| Publicar | YouTube nativo, Instagram, Buffer, agenda por canal, conferência final (ADR 0003 H) | Agenda com a sua aprovação; a conferência continua sendo trava |
| Medir | `VideoMetric` (Data API, Analytics, Reporting), marcos de 48 h / 7 / 28 dias | Fecha as próprias previsões |
| Testar | `Experiment` com a regra de 1,3x e 3+ vídeos | Abre e fecha experimentos sozinho |
| Aprender | `Lesson` (proposta/aplicada/descartada); as aplicadas entram no roteiro (`analytics/lessons.py`) | Propõe e aplica lições com evidência |
| Comentários | Caixa com resposta sugerida (`workers/comments`) | Detecta demanda de produto; responde com aprovação |
| Dinheiro | Ofertas de afiliado, receita por loja, receita do YouTube | Escolhe ofertas por vídeo, cobra lançamentos |
| Rotinas | Laço de 5 min (`ops/routines.py`), comando `rotinas` com o app fechado | Vira o "relógio" do agente (fase 0) |

## O que falta

1. **Um laço do agente.** Hoje só as rotinas têm laço, e nada guarda o que acontece para o agente decidir depois.
2. **Um cérebro que decida.** Hoje cada automação é uma regra fixa. Ninguém olha o todo, ou seja, metas, estoque,
   resultados e dinheiro, para decidir o que fazer em seguida.
3. **Previsão antes de agir.** Sem previsão gravada, não há como saber se uma decisão foi boa. Lições hoje são
   escritas à mão ou saem de experimentos.
4. **Aprender com você.** As suas aprovações, recusas e edições não são guardadas como sinal.
5. **Falar com você fora do app.**
6. **Info produtos e funil:** não existe nada.
7. **Criar canal do zero:** o radar diz qual nicho modelar, mas nada transforma isso num canal montado.

## Decisões

### 1. O agente roda dentro do app, enquanto ele está aberto

- **Mudou em 09/12/2026.** A primeira versão da fase 0 (08/12/2026) fazia o app virar serviço: supervisor, vigia a
  cada 5 min, tarefas no Agendador do Windows e energia ajustada para o notebook não dormir. Você achou demais manter
  um processo no Windows só para isso, e tudo isso saiu.
- O agente é o laço do próprio app (`workers/agent/runtime.py`), ligado no `lifespan`. Continua sendo **um processo
  só**, com a fila de jobs dentro dele (ADR 0001).
- **Ao abrir, retoma:** os jobs são retomados (`recover()`), os eventos não tratados continuam na fila e as rotinas
  que não rodaram hoje rodam na primeira olhada, sem duplicar. O evento `app_subiu` diz quanto tempo o agente ficou
  sem rodar.
- Com o app fechado, só sai o que já está agendado no YouTube. O comando `rotinas` (tarefa "Vulto Rotinas", ADR 0002)
  continua sendo a reserva das rotinas do dia com o app fechado.

### 2. Laço por eventos, não "pensando sem parar"

Pensar custa uso do plano do Claude, que é o mesmo usado na produção. Por isso o agente **acorda por motivo**:

| Gatilho | Exemplo | Precisa do cérebro? |
|---|---|---|
| Relógio de hora em hora | Estoque, agenda, prazos | Não: regras. Só chama o cérebro se algo saiu do plano |
| Manhã | Plano do dia | Sim |
| Semana | Retro por canal | Sim |
| Mês | Retro do dinheiro | Sim |
| Job terminou | Roteiro pronto, render pronto | Não: avança o pipeline por regra |
| Métrica madura | Short fez 72 h, longo fez 7 dias | Fecha previsões por regra; chama o cérebro se o desvio for grande |
| Comentário novo, venda, erro | | Triagem por regra; cérebro só se precisa decidir |
| Mensagem sua ou aprovação | Chat, Telegram | Sim |

Os eventos ficam em `AgentEvent`, persistidos e com `handled_at`. Nada se perde num reinício.

### 3. Cérebro com ações tipadas e governador

O padrão é o mesmo do agente de edição (`core/agent/editor.py`: operações tipadas, validadas antes de aplicar). O
Claude **não recebe ferramentas livres**:

1. O ciclo monta o contexto dentro de um orçamento de caracteres: metas, estado de cada canal, estoque, agenda,
   resultados recentes, memória relevante, pendências e preferências.
2. O `complete_json` devolve `{resumo, acoes: [{tipo, args, motivo, previsao?}], perguntas, proxima_revisao}`.
3. O **governador** confere cada ação: esquema, nível de autonomia, orçamento e regras duras. Executa o que está
   liberado, põe o resto na fila de aprovação e recusa o proibido, explicando o motivo.
4. Ações de leitura (ver métricas de um vídeo, listar ideias) devolvem o resultado ao cérebro. São até 4 voltas por
   ciclo.
5. Tudo fica gravado em `AgentRun` e `AgentAction`.

O catálogo de ações chama os serviços que já existem (lista em "Catálogo de ações", abaixo). Ação nova = função nova
no catálogo, com nível e teste. O cérebro não consegue fazer o que não está no catálogo.

### 4. Autonomia graduada por tipo de ação

| Nível | Quando | Exemplos |
|---|---|---|
| **0: livre** | Só lê, pesquisa ou rascunha | Coletar radar e métricas, criar e dar nota a ideias, propor lição, rascunhar roteiro, sugerir Shorts, escrever no chat |
| **1: faz e avisa** | Produção reversível, nada público, dentro do orçamento | Aprovar a própria ideia e criar o projeto, rodar a série, gerar prévia, cortar Shorts, abrir e fechar experimento, aplicar lição de experimento vencido, criar pendência |
| **2: pede aprovação** | Público, dinheiro ou estratégia | Publicar ou agendar, responder comentário, lançar ou mudar produto e preço, mudar nicho ou cadência, aplicar lição de estratégia, gastar acima do teto |
| **Nunca** | Bloqueado no código | Criar conta, digitar senha ou cartão, mexer em pagamento, publicar sem o rótulo de IA exigido, prometer ganho, inventar depoimento ou número, comprar anúncio |

- A autonomia é ajustada **por canal e por categoria** na página Agente.
- **O agente pede mais autonomia com dados.** Exemplo: "aprovei 20 títulos seguidos do canal X sem você mudar nada;
  quer liberar os títulos?". Você pode voltar atrás quando quiser.
- Mesmo no nível mais alto, publicar **sempre** passa pela conferência do vídeo final (ADR 0003 H) e pelo verificador
  de novidade.

### 5. Memória em quatro camadas

1. **Diário de decisões** (`AgentAction` + `AgentPrediction`): o que fez, por quê, com qual memória e qual previsão
   numérica. Exemplo: "Short X: de 1,5 mil a 4 mil views em 72 h (faixa p25–p75)". Depois vem o resultado medido.
2. **Lições** (a `Lesson` de hoje, com colunas novas): confiança, número de evidências, origem `agente` e data de
   revisão (`review_at`).
3. **Preferências suas** (`AgentMemory`, tipo `preferencia`): o que você gosta e não gosta, com os sinais que a
   sustentam.
4. **Estratégia por canal** (`AgentMemory`, tipo `estrategia`, e `AgentGoal`): meta, plano de 90 dias, o que está
   funcionando e o que foi abandonado e por quê.

A memória entra no contexto do cérebro e no pedido do roteiro, do mesmo jeito que as lições já entram (com limite de
itens e de caracteres e registro do que foi usado). Em toda ação, "Por quê?" mostra a memória usada.

### 6. Como ele aprende

**Com os próprios resultados:**

1. **Previsão antes, conferência depois.** Toda ação com efeito medível grava uma previsão. Quando a métrica fica
   madura (72 h para Short, 7 dias para longo, as mesmas idades da ADR 0002), a previsão é fechada: abaixo, dentro ou
   acima da faixa.
2. **Calibração.** Um placar de acerto mostra a fração de previsões dentro da faixa, por canal e por tipo. Erro
   sistemático corrige as próximas previsões (viés pela mediana do erro em escala log). A nota das ideias passa a ser
   julgada pelo Spearman entre nota e resultado, que já é calculado.
3. **Retro semanal por canal:**
   - fecha experimentos maduros (a regra de 1,3x que já existe);
   - propõe lições com evidência numérica;
   - abre no máximo 2 experimentos onde há dúvida;
   - refaz o plano da semana.
4. **Aplicação com evidência:**
   - Lição de experimento vencido com escopo de canal ou formato é aplicada sozinha e avisada (nível 1).
   - Lição de estratégia (nicho, cadência, produto) pede aprovação.
   - Toda lição aplicada é revista em 60 dias. Se o efeito sumiu, ela vira "vencida".
5. **Explorar × aproveitar.** Por padrão, 20% da produção da semana testa coisas novas e 80% repete o que já ganhou.
   Você ajusta.
6. **Evidência mínima.** Canal novo tem pouco sinal. As regras de 3+ vídeos por variante e idade mínima seguram
   conclusões precipitadas. Nos primeiros 30 a 60 dias ele aprende mais com você do que com as métricas.

**Com você:**

1. Toda aprovação, recusa ou edição grava um sinal (`AgentFeedback`): a ação, a sua decisão, a diferença (título dele
   × título que você escreveu) e o motivo, quando você der um.
2. A reflexão diária junta os sinais em **preferências candidatas**. Exemplo: "você troca títulos em pergunta por
   afirmações: 7 de 9 vezes". Com 3 ou mais sinais concordantes, a preferência passa a valer e entra no contexto e no
   roteiro.
3. **Ensinar direto no chat** ("nunca use a palavra 'insano'") cria uma preferência que vale na hora.
4. A taxa de aprovação sem edição, por categoria, é o que justifica pedir mais autonomia (decisão 4).

### 7. Conversa com você

- **Página Agente** (primeiro item da barra lateral), com sete partes:
  1. conversa;
  2. "Agora", o que ele está fazendo;
  3. fila de aprovações (aprovar, editar ou recusar com motivo);
  4. diário com previsão × resultado;
  5. "O que aprendi" (preferências e lições, com desfazer);
  6. metas por canal;
  7. autonomia e orçamento.
- **Hoje** vira o resumo do agente.
- **Celular:** adiado (Decisão sua 3). Quando vier, terá resumo da manhã, aprovação com botões, alertas de erro e
  envio de ideias por texto ou áudio (transcrito pelo Whisper local), e só responderá a você.
- **Horário de silêncio:** avisos só das 8h às 22h, menos os urgentes, como um erro numa publicação agendada para
  logo mais.

### 8. Orçamento

- **Claude:** o cérebro e a produção dividem o mesmo plano.
  - O cérebro tem teto de ciclos por dia (padrão: 24) e cede a vez à produção.
  - Com o limite do plano atingido (`QuotaExceeded`), pausa o que não é urgente e avisa.
  - `VS_AGENT_MODEL` escolhe o modelo do cérebro: opus no planejamento e na retro, sonnet na triagem e na reflexão
    diária.
- **Dinheiro:** teto diário em US$ para provedores pagos (fal.ai, ElevenLabs). O padrão é **0**, ou seja, só grátis,
  como o resto do app (README §15).
- **Cota do YouTube:** o medidor que já existe. O agente não passa de 80% sem avisar.

## Modelo de dados (novo)

```python
class AgentEvent(Base):       # gatilho persistido
    id, kind, channel_id|None, payload: JSON, created_at, handled_at|None, run_id|None

class AgentRun(Base):         # um ciclo do cérebro
    id ("run"), trigger_event_id|None, kind (manha|semana|mes|evento|chat), channel_id|None,
    context_chars, llm_calls, model, summary, status (ok|parcial|falhou|sem_cota), started_at, finished_at

class AgentAction(Base):      # proposta e execução
    id ("act"), run_id, channel_id|None, tipo, args: JSON, motivo, nivel (0|1|2),
    status (proposta|aprovada|recusada|executada|falhou|bloqueada|desfeita),
    memory_used: JSON, result: JSON, job_id|None, decided_by (agente|voce), decided_at, created_at

class AgentPrediction(Base):  # previsão → resultado
    id, action_id, channel_id, target_kind (publication|project|product|idea), target_id,
    metric, horizon_h, low, mid, high, actual|None, verdict (abaixo|dentro|acima)|None, evaluated_at|None

class AgentFeedback(Base):    # sinal seu
    id, action_id|None, kind (aprovou|recusou|editou|ensinou), category, before: JSON, after: JSON,
    reason, channel_id|None, created_at

class AgentMemory(Base):      # preferência, estratégia, fato
    id ("mem"), scope ("global" | "canal:<id>" | ...), kind (preferencia|estrategia|fato), text, evidence,
    signals: int, confidence: float, origin (voce|reflexao), status (candidata|ativa|vencida|descartada),
    uses: int, last_used_at, review_at, created_at

class AgentGoal(Base):        # meta por canal (como ficou na fase 4)
    id ("gol"), channel_id, kind (views|inscritos|videos|receita), target, floor (piso aos 60 dias), description,
    baseline, current, videos, deadline, checkpoint_at, checkpoint_videos,
    status (ativa|batida|pausada|abandonada), plan: JSON (90 dias), proposal_id|None, note, created_at, checked_at

class ChannelProposal(Base):  # proposta de canal novo (fase 4)
    id ("cpr"), niche, note, status (gerando|pronta|montada|recusada|falhou), data: JSON (a proposta),
    evidence: JSON (o radar), chosen_name, channel_id|None, job_id, action_id, error, reason, created_at, decided_at

class AgentMessage(Base):     # conversa
    id, role (voce|agente), via (app|telegram), text, refs: JSON, created_at
```

Colunas novas em `Lesson`: `confidence`, `n_evidence`, `review_at` e o novo valor `origin = "agente"`. A autonomia
por canal e categoria, o orçamento e o estado do laço ficam em `AppSetting["agent"]`. Tabelas novas pelo
`create_all`, colunas novas pelo `add_missing_columns` e migração Alembic se algo mudar de nome (padrão da ADR 0002).

## Catálogo de ações (fase 1, sobre o que já existe)

| Ação | Nível | Chama |
|---|---|---|
| `ler_estado_canal`, `ler_metricas`, `listar_ideias`, `ler_comentarios` | 0 | serviços de leitura de `analytics`, `business.ideas`, `comments` |
| `coletar_metricas`, `rodar_radar`, `pesquisar_videos` | 0 | jobs `metrics_collect`, radar, research |
| `criar_ideia`, `dar_nota` | 0 | `business.ideas.create/update` |
| `propor_licao`, `abrir_experimento` | 0 / 1 | `analytics` |
| `aprovar_ideia`, `ideia_para_projeto`, `rodar_serie` | 1 | `ideas.decide`, `ideas.to_project`, `series.run_series` |
| `gerar_previa`, `cortar_shorts` | 1 | pipeline, `shorts` |
| `aplicar_licao` (de experimento) | 1 | `analytics` |
| `criar_pendencia`, `avisar_voce`, `perguntar` | 0 | `ops.pending`, mensagens |
| `agendar_publicacao`, `responder_comentario` | 2 | `publish`, `comments` |
| `mudar_estrategia`, `aplicar_licao` (de estratégia) | 2 | `AgentGoal`, `Channel` |

## Criação de canais (fase 4)

1. **Do radar à proposta:** a partir de um nicho "Modelar", o agente monta uma **proposta de canal** com:
   - o nicho e por que agora (evidência do radar);
   - canais de referência;
   - público, promessa e persona;
   - 3 opções de nome;
   - estilo base (preset);
   - formato e cadência;
   - 30 ideias com nota;
   - plano de 90 dias;
   - caminhos de dinheiro: Programa de Parcerias (requisitos conferidos na hora), afiliados e produto;
   - riscos de política (nichos a evitar, Content ID).
2. **Aprovou → o agente monta o canal no app:**
   - cria o `Channel`, os estilos, a série inicial, os horários, a meta e um banner e avatar gerados;
   - deixa a pendência "criar o canal no YouTube e vincular". **Você cria a conta**: o agente nunca cria contas.
3. **Critério de parada:** depois de N vídeos ou 60 dias sem tração (abaixo da meta mínima), o agente propõe pivotar
   ou pausar, com aprovação.

## Info produtos e funil (fase 5)

O fluxo tem oito passos:

1. **Sinais de demanda:** perguntas repetidas nos comentários, subtemas com retenção alta e buscas do radar.
2. **Hipótese de produto:** público, dor, promessa honesta, formato (guia em PDF, minicurso em vídeo feito pelo
   próprio pipeline do app, planilhas e modelos, pacote de presets, mentoria) e preço.
3. **Validação barata antes de produzir:** Short ou vídeo com chamada para lista de espera ou material grátis. Mede
   cliques e inscrições.
4. **Produção:** o conteúdo do produto, a página de vendas (HTML estático + texto) e os e-mails (rascunhos).
5. **Cadastro na plataforma:** **você** cria a conta e o produto. O agente deixa tudo pronto para colar.
6. **Divulgação:** chamada no roteiro, na descrição, em comentário do canal e em Shorts próprios. O link tem um
   parâmetro de origem por vídeo (o que a plataforma oferecer; conferir na fase 5).
7. **Vendas:** lidas pela API da plataforma, só leitura, sem endereço público.
8. **Aprendizado:** conversão por vídeo, reembolso e perguntas de compradores alimentam a versão 2 do produto.

Tabelas novas: `Product`, `ProductAsset`, `ProductLaunch` e `ProductSale` (como ficaram: "Fase 5: como ficou").

Regras duras no governador:

- sem promessa de ganho;
- sem depoimento, número ou "vagas acabando" inventados;
- garantia de 7 dias (CDC art. 49);
- `#publi` onde couber;
- lista de e-mails com consentimento (LGPD);
- a página e o preço sempre passam pela sua aprovação.

## Fases

| Fase | Entrega | Tamanho |
|---|---|---|
| **0. O laço** | Laço dentro do app, batida visível em Hoje, `AgentEvent`, manhã movida para o laço. Sem LLM novo. **Feita em 08/12/2026; simplificada em 09/12/2026 (só com o app aberto).** | ~1 semana |
| **1. Cérebro e governador** | Ciclo, catálogo de ações, níveis, orçamento, diário com previsões, página Agente (conversa, aprovações, diário). Pronto quando ele planeja o dia, mantém o estoque, corta Shorts e pede para publicar. **Feita em 09/12/2026.** | ~2 semanas |
| **2. Aprendizado** | Fechamento das previsões, placar de acerto, retro semanal, lições com revisão, preferências a partir do seu feedback, 80/20, "Por quê?". **Feita em 09/12/2026.** | ~2 semanas |
| **3. Celular** | Adiada (Decisão sua 3): por enquanto, só no app. | — |
| **4. Criação de canais** | Proposta de canal a partir do radar, montagem no app, critério de parada. **Feita em 09/12/2026.** | ~1–2 semanas |
| **5. Info produtos** | Produto, validação, página, divulgação, vendas pela API, retro de dinheiro. **Feita em 09/12/2026** (vendas por CSV até você escolher a plataforma). | ~3 semanas |
| **6. Mais autonomia** | Publicação automática dentro de regras por canal, servidor MCP para conversar com o agente pelo Claude, e-mail para lista. **Feita em 09/12/2026** a parte de autonomia (regra de publicação por canal, desligada até você ligar, e o pedido de mais autonomia com dados); MCP e e-mail ficaram no BACKLOG (decisão 34). | contínuo |

Cada fase é um ramo próprio, com testes e o padrão das outras ADRs: fundação primeiro, blocos depois.

### Fase 0: como ficou (09/12/2026)

- **Laço** (`backend/studio/workers/agent/runtime.py`): uma volta por minuto, ligado no `lifespan` do app no lugar do
  laço das rotinas (`ops/routines.py` ficou só com o `tick`). Partes: batida, rotinas (de 5 em 5 min, com a trava
  `rotinas.lock`), relógio (um evento por hora), tarefas terminadas, despacho e limpeza diária.
- **Eventos** (`workers/agent/events.py`, tabela `agent_events`): `app_subiu`, `relogio`, `job_terminou` e `manha`,
  com chave de dedupe. O despachante (`workers/agent/handlers.py`) marca cada um; sem regra, fica `ignorado`.
- **Estado** (`workers/agent/state.py`, `AppSetting["agent"]`): batida, cursor das tarefas, dia da limpeza e último
  erro. A batida diz quanto tempo o agente ficou sem rodar.
- **Tela**: painel **Agente** em Hoje (`GET /api/agent/status`).
- **Saiu em 09/12/2026:** o supervisor e o vigia (`studio/supervisor.py`), o `scripts/agente-sempre-ligado.ps1`, o
  `serve --background`, as rotas de desligar e de energia, as janelas paradas e o "tempo no ar".

### Fase 1: como ficou (09/12/2026)

- **Tabelas novas** (`models.py`): `AgentRun` (ciclo), `AgentAction` (ação e o que aconteceu com ela),
  `AgentPrediction` (previsão; a fase 2 fecha), `AgentMessage` (conversa) e `AgentFeedback` (sinal seu).
- **Ajustes** (`workers/agent/settings.py`, `AppSetting["agent_settings"]`): agente ligado ou desligado, modo por
  categoria (livre, avisar, aprovar, desligado), modo por canal por cima do geral, e o orçamento do dia (24 ciclos,
  3 projetos novos, US$ 0 em provedores pagos, 80% da cota do YouTube, 20% para explorar).
- **Catálogo** (`workers/agent/catalog.py`): 30 ações tipadas sobre os serviços que já existiam, em 9 das 12 categorias (canais novos, produtos e dinheiro chegam nas fases 4 e 5).
  Leituras: estado do canal, métricas, ideias, comentários, radar, projeto, lições. Pesquisa: métricas, radar,
  pesquisa de vídeos. Ideias: criar, dar nota, aprovar, descartar. Produção: ideia → projeto (para no primeiro
  portão), rodar série, sugerir e cortar Shorts, vídeo final de Short cortado, prévia de projeto já aprovado.
  Aprendizado: propor e aplicar lição, abrir experimento, anotar preferência. Conversa: pendência, aviso, pergunta.
  Nível 2: agendar no YouTube (pelo mesmo caminho do botão Agendar), responder comentário, mudar a estratégia.
- **Governador** (`workers/agent/governor.py`): regras duras no texto das ações (promessa de ganho, resultado
  garantido, escassez inventada), modo da categoria e orçamento (projetos do dia, custo estimado em provedores
  pagos, cota do YouTube). Passou de um teto: em vez de fazer, pede a sua aprovação.
- **Diário** (`workers/agent/journal.py`): toda ação passa por ele. Ação fora do catálogo ou com argumento inválido
  fica bloqueada com o motivo; a mesma proposta não se repete; aprovar, editar e recusar viram `AgentFeedback`.
- **Cérebro** (`workers/agent/brain.py` e `context.py`): job `agent_cycle`, tarefa `agent_cycle` no Claude
  (`VS_AGENT_MODEL` escolhe o modelo; padrão, o de `VS_CLAUDE_MODEL`). O contexto (24 mil caracteres no máximo) tem
  o retrato de cada canal (estoque, ideias, séries, projetos esperando você, vídeos prontos para agendar, Shorts a
  sugerir e a cortar, vídeos mais vistos), o que espera você, as aprovações pendentes, as ações da semana, a
  conversa, as lições aplicadas, a autonomia e o orçamento. Até 4 voltas quando ele pede leitura.
- **Regras** (`workers/agent/rules.py`): a manhã põe o plano do dia na fila; vídeo final de um longo pronto →
  sugerir Shorts e pedir para agendar; sugestões prontas → cortar as 2 melhores e gerar o vídeo final de cada uma;
  vídeo final de um Short cortado → pedir para agendar.
- **Tela:** página **Agente** (primeiro item da barra, também no modo simples) com Conversa, Aprovações, Diário e
  Ajustes, e o número de aprovações pendentes na barra. Em Hoje, o painel mostra o cérebro, a fila e o último ciclo.
- **Offline:** `mock_agent_cycle` segue as mesmas prioridades por regras, para os testes e para usar sem internet.

### Decisões que tomei sem você (09/12/2026)

Você pediu para eu seguir todas as fases enquanto dormia. Estas escolhas não estavam na ADR; dá para mudar qualquer
uma:

1. **O que é público, mexe com dinheiro ou muda a estratégia sempre pede aprovação**, mesmo que você tente soltar a
   categoria nos ajustes: publicação, comentários, estratégia, canais novos, produtos e dinheiro têm piso "Pede
   aprovação". A fase 6 abre a publicação automática por regras de cada canal, não por este ajuste.
2. **O agente nunca aprova uma etapa de projeto no seu lugar** (título e thumb, roteiro, cenas, prévia). Ideia →
   projeto para no primeiro portão; "gerar prévia" só roda com roteiro e cenas já aprovados por você; "vídeo final"
   só para Short cortado de um longo que você já revisou.
3. **As ações vêm achatadas** no esquema do Claude (todos os campos possíveis, anuláveis), como no agente de edição,
   para o esquema estrito funcionar. Cada ação pega só os campos que o catálogo dela conhece.
4. **A conversa não espera o teto de ciclos do dia** (você está esperando a resposta), mas conta nele. Depois de
   bater no limite do plano do Claude, os ciclos automáticos esperam 60 min.
5. **Os ajustes ficam em `AppSetting["agent_settings"]`**, separados do estado do laço (`AppSetting["agent"]`).
6. **Lição criada pelo agente** tem a origem nova `agente`, e você aplica ou descarta em Desempenho, como as outras.
   Lição de experimento com escopo de canal ou formato ele aplica sozinho (nível 1); as outras são estratégia e pedem
   a sua aprovação.

### Fase 2: como ficou (09/12/2026)

- **Memória** (`workers/agent/memory.py`, tabela `AgentMemory`): preferências suas, estratégia por canal e fatos, com
  escopo (global ou canal), evidência, sinais (as suas decisões que sustentam a memória) e status (candidata,
  valendo, vencida, descartada). O que você ensina (na conversa, "lembre: …", ou na aba Aprendizado) vale na hora.
- **Reflexão diária** (rotina da manhã, sem LLM): recusas do mesmo tipo de ação no mesmo canal, mais numerosas que as
  aprovações, viram "você costuma recusar X"; edições do mesmo campo viram "em X, você costuma trocar o campo Y
  (para Z)". Com 3 sinais a preferência passa a valer; se você voltar a aprovar mais do que recusa, ela vence.
- **No cérebro:** o contexto traz a memória que vale (com o id), o placar das previsões com a dica de viés e a conta
  de exploração. Cada ação cita as memórias que a sustentaram (`memorias`), e o diário mostra isso no "Por quê?".
  Ações novas: `guardar_memoria`, `esquecer_memoria`, `revisar_licao`, `ler_experimentos` e `fechar_experimento`;
  `ideia_para_projeto` e `rodar_serie` ganharam `explorar`, e `propor_licao`, confiança e número de evidências.
- **Previsões** (`workers/agent/learning.py`): fecham na primeira leitura de métrica com a idade do horizonte
  (72 h para Short e 168 h para longo, quando o cérebro não diz), na rotina da manhã e quando a coleta de métricas
  termina. Sem métrica 30 dias depois do horizonte, fecham como "sem dado". O placar dá a fração dentro da faixa, o
  viés (real ÷ meio previsto, pela mediana em escala log), por canal e por tipo de ação, e o Spearman da nota da ideia.
- **Lições com revisão:** colunas `confidence`, `n_evidence` e `review_at` na `Lesson`. Lição aplicada é revista 60 dias
  depois; a retro decide manter (mais 60 dias) ou retirar.
- **Retros:** na segunda-feira o ciclo da manhã é a retro da semana e, no dia 1, a do mês. O contexto ganha o
  período: ações, as suas decisões (com o id, para virar preferência), previsões fechadas, lições a revisar e
  experimentos abertos com a leitura de cada um.
- **Tela:** aba **Aprendizado** na página Agente (placar, previsões, memória com "Ensinar", lições para revisar, os seus
  sinais por categoria e a conta de exploração); "Por quê?" no diário; data de revisão nas lições em Desempenho.

Mais decisões que tomei sem você (fase 2):

7. **Só o que você ensinou entra no pedido do roteiro** ("Preferência do dono do canal: …", antes das lições, no mesmo
   orçamento). As preferências tiradas das suas decisões guiam o cérebro, não o texto do vídeo.
8. **Lição que perde a revisão fica descartada** (com o motivo "Revisão: …"), em vez de um status novo "vencida": ela
   sai dos próximos roteiros do mesmo jeito que "Retirar lição" em Desempenho. Retirar uma lição sua (manual ou de
   métricas) pede a sua aprovação; lição de experimento com escopo de canal ou formato ele retira sozinho e avisa.
9. **Preferência só com prova:** `guardar_memoria` do tipo preferência exige os ids das suas decisões; ids inventados
   são ignorados. Esquecer o que você ensinou pede a sua aprovação.
10. **Explorar é uma marca, não uma trava:** o agente marca o projeto que testa algo novo e a tela mostra a conta da
    semana contra a meta (20%). Nada bloqueia quando a conta foge da meta.
11. **Nenhum argumento de ação pode se chamar `tipo`** (é o nome da ação no item achatado); o motivo do item vale
    também como argumento `motivo` das ações que têm um.

### Fase 4: como ficou (09/12/2026)

- **Proposta** (`workers/agent/channels.py`, tabela `ChannelProposal`, job `channel_proposal`): você pede na aba
  **Canais novos** ou na conversa ("crie um canal novo: …"), ou o cérebro propõe (`propor_canal`) quando o radar mostra
  um nicho com canal para modelar. A evidência do radar vai junto (nichos parecidos com mediana, hits e RPM; canais
  "Modelar" e "Observar" do nicho). Uma chamada ao Claude devolve a proposta inteira:
  - por que agora e os canais de referência, com o que modelar;
  - público, promessa, persona, 3 nomes, estilo, formato, cadência, estoque mínimo e horários;
  - 30 ideias com nota, plano de 90 dias, meta com piso, caminhos de dinheiro e riscos;
  - textos para gerar banner e avatar.
  O app confere a resposta: referência só do radar, estilo só da lista e do formato certo, regras duras.
- **Montagem** (`montar_canal`, sempre com a sua aprovação; a aba mostra a proposta e deixa escolher o nome):
  - cria o canal no app (nicho, persona, público, cadência, estoque, estilo e horários) e as 30 ideias;
  - aprova as 10 melhores (nota 7 ou mais);
  - cria a série inicial (fonte: ideias aprovadas, piloto desligado), a meta e o plano de 90 dias na memória do canal;
  - deixa as pendências em Hoje: criar o canal no YouTube e vincular, e o banner e o avatar.
  Recusar a montagem marca a proposta como recusada.
- **Metas e parada** (tabela `AgentGoal`; `definir_meta` e `revisar_canal`, as duas com a sua aprovação):
  - toda manhã a meta é medida pelos números dos vídeos do canal: a última leitura de cada vídeo, menos a linha de
    base do dia da meta; para "vídeos", as publicações desde então;
  - meta batida vira "batida";
  - no ponto de checagem (60 dias ou 30 vídeos, o que vier primeiro), abaixo do piso, o agente propõe pausar. Em
    Editar dá para trocar por pivotar (com o nicho novo) ou continuar (mais 30 dias ou 15 vídeos);
  - canal pausado: a série desliga e o governador bloqueia projeto novo do agente nele.
- **No cérebro:** o contexto traz a meta e o "pausado" de cada canal e as propostas abertas; a regra 12 diz quando
  propor canal (com evidência ou a pedido, um por ciclo, sem repetir nicho).

Mais decisões que tomei sem você (fase 4):

12. **Nichos que o agente não propõe:** apostas e cassino, e conteúdo adulto. Ele recusa propor ou pivotar para eles.
    A lista é curta de propósito; a regra 2 do pedido ao Claude cobre o resto (promessa de ganho, Content ID).
13. **Banner e avatar viram texto, não imagem:** a proposta traz o texto para gerar cada um, e a montagem deixa a
    pendência. Gerar imagem pode custar (provedor pago), e a cara do canal é decisão sua.
14. **Requisitos do Programa de Parcerias** vêm dos fatos do radar (1.000 inscritos e 4.000 horas em 12 meses, ou
    10 milhões de views em Shorts em 90 dias), sempre com "confira no YouTube Studio". O plano dizia "conferidos na
    hora", mas não há API oficial para isso.
15. **Montar aprova as 10 melhores ideias** (nota 7 ou mais): aprovar a montagem vale como aprovar essas ideias. As
    outras ficam como sugestão na página Ideias.
16. **A série inicial nasce com o piloto desligado:** produzir em volume para um canal que ainda não existe no
    YouTube não faz sentido. Você liga quando vincular.
17. **Critério de parada:**
    - checagem aos 60 dias ou 30 vídeos;
    - abaixo do piso, a proposta é sempre "pausar", e você troca na edição;
    - no máximo uma proposta de revisão por canal a cada 30 dias;
    - pausar desliga a série e bloqueia projeto novo do agente, mas não mexe no que já está agendado.
18. **No máximo 3 propostas abertas** (gerando ou esperando você), e o mesmo nicho não abre duas.

### Fase 5: como ficou (09/12/2026)

- **Sinais de demanda** (`workers/agent/products.py`, sem LLM): as perguntas dos comentários agrupadas pela palavra
  que mais se repete, os vídeos com retenção mais alta e as ideias com nota alta. O cérebro vê as 3 perguntas mais
  repetidas de cada canal ("demanda").
- **Hipótese** (job `product_proposal`, tabela `Product`): você pede na aba **Produtos** ou na conversa ("quero um
  produto: …"), ou o cérebro propõe (`propor_produto`) com sinal de demanda. O Claude devolve:
  - nome, público, dor, promessa honesta, formato (guia, minicurso, planilhas, presets ou mentoria) e preço;
  - por que (citando os sinais), o conteúdo em módulos e os riscos;
  - o plano de validação: o vídeo, a chamada, a meta de inscritos e os dias.
  Pronta, vira `validar_produto`, que espera você (dá para mudar o preço ali). No máximo 2 produtos em andamento
  por canal.
- **Validação** (tabela `ProductLaunch`): aprovar abre a validação.
  - O vídeo entra como ideia aprovada.
  - A pendência pede a lista de espera (o formulário é seu, com consentimento).
  - Você anota inscritos e cliques; bater a meta fecha na hora e propõe `produzir_produto`.
  - No prazo sem números, o agente pede e espera 3 dias; depois propõe `descartar_produto`.
- **Peças de venda** (job `product_assets`, tabela `ProductAsset`):
  - a página de vendas, montada pelo app;
  - 3 e-mails para a lista: agradecimento, lançamento e dúvidas, com "para sair, responda SAIR";
  - a divulgação: chamada no vídeo, linha da descrição, comentário fixado e ideia de Short;
  - o roteiro do conteúdo.
  Você aprova, edita ou descarta cada uma. Página e e-mails aprovados deixam o produto "pronto para cadastrar".
- **Cadastro e lançamento:** você cria o produto na plataforma que preferir e cola o link do checkout. Com isso, o
  lançamento (`lancar_produto`) vai para a fila sozinho. À venda, o produto:
  - entra nas frentes de dinheiro do canal;
  - ganha os links por vídeo (`?src=<id do vídeo>`);
  - deixa a pendência de divulgar.
- **Vendas** (tabela `ProductSale`): CSV exportado da plataforma, com colunas reconhecidas pelo nome (transação, data,
  valor, status, src). A mesma transação importada de novo só atualiza o status (reembolso). O app mostra vendas,
  receita, reembolso e conversão por vídeo (vendas ÷ views), que voltam para o cérebro e para a retro do mês
  ("vendas_de_produtos").

Mais decisões que tomei sem você (fase 5):

19. **A plataforma de venda continua decisão sua** (decisão 5 em aberto): nada de integração por API por enquanto. O
    produto guarda o nome que você escrever e os links, e as vendas entram pelo CSV que Hotmart, Kiwify, Eduzz e
    Stripe exportam. Quando você escolher, a leitura pela API (só leitura) entra no lugar do CSV.
20. **Venda sem dado de quem comprou (LGPD):** do CSV, o app lê só transação, data, valor, status e origem; nome,
    e-mail, CPF e telefone nem chegam ao banco. A lista de e-mails é sua (formulário com consentimento); o agente
    só escreve os rascunhos.
21. **A página de vendas é montada pelo app**, a partir das seções que o Claude escreve:
    - HTML estático, todo texto escapado, sem script e com CSP;
    - a seção de garantia de 7 dias é fixa;
    - não há seção de depoimentos.
    A prévia abre num quadro sem script; o HTML baixado é para você hospedar onde quiser.
22. **Regras de venda além das regras duras:** bloqueiam a peça a urgência e a escassez ("só hoje", "últimas horas",
    "restam 3", "o preço sobe"), o prazo de oferta e o número de alunos ou de vendas sem prova.
    - Valem só para os textos de venda, para não travar títulos de vídeo.
    - O que você edita não passa por elas: se o prazo for real, você escreve.
    - As regras duras passaram a aceitar a negação honesta ("não garantimos que você vai ganhar").
23. **Validação sem número anotado:** no prazo, o agente pede os números e espera mais 3 dias. Sem eles, propõe
    descartar.
24. **Links por vídeo com `?src=<id do vídeo>`:** é o parâmetro de origem que Hotmart e Kiwify leem; se a sua
    plataforma usar outro, troque no link.
25. **Aprovar a hipótese vale como aprovar o vídeo de validação** (ele entra como ideia aprovada). O lançamento vai
    para a fila sozinho quando o produto está pronto e o link do checkout foi colado.
26. **O conteúdo do produto sai como roteiro** (módulos, partes e o que cada um entrega), não como o produto pronto.
    O guia ou as aulas você escreve ou grava a partir dele, ou pede ao agente na conversa, módulo a módulo. Gerar o
    produto inteiro ficou no BACKLOG.
27. **Ajuste na fase 4:** a regra dura da proposta de canal passou a olhar só o que vira texto público (nomes,
    promessa e ideias). Riscos e plano são notas internas e podem citar a regra.

### Fase 6: como ficou (09/12/2026)

- **Regra de publicação por canal** (`workers/agent/autonomy.py`, `AppSetting["agent_settings"]["publish_rules"]`):
  desligada em todos os canais. Ligada, o governador agenda sozinho, com aviso na conversa, o vídeo que passa nela.
  O que não passa espera você, e o cartão de aprovação diz por quê. O agendamento segue o mesmo caminho do botão
  Agendar: próximo horário livre do canal, cota de envios, conferência e rótulo de IA.
- **Conferência antes:** com a regra ligada, o vídeo final pronto vira `conferir_video` (nível 1, produção), que roda
  a mesma conferência da tela, com o verificador de novidade. Conferência pronta → agendar. Um pedido de agendar
  que já esperava você é reavaliado nessa hora (`journal.regovern`).
- **Toda manhã**, os pedidos de agendar que esperam você num canal com a regra ligada voltam ao governador
  (`autonomy.retry_waiting`): o que passou do limite do dia sai no dia seguinte, com aviso. Um vídeo que você recusou
  agendar nunca sai sozinho.
- **Pausa sozinha:** se o envio de um agendamento automático falha, a regra do canal fica pausada, com o motivo, e o
  agente avisa na conversa. Você liga de novo em Ajustes.
- **Pedido de mais autonomia** (rotina da manhã, sem LLM): a sequência das suas aprovações sem mudança, por canal,
  vira `liberar_autonomia`. O pedido espera você: é da categoria nova "Pedir mais autonomia", com piso "Pede
  aprovação".
  - Com 10 agendamentos seguidos, ele pede para ligar a publicação automática do canal, com os formatos que você
    aprovou e 1 por dia (em Editar dá para mudar).
  - Com 20 ações seguidas numa categoria que você deixou em "Pede aprovação", pede "Faz e avisa" naquele canal.
- **No cérebro:** cada canal mostra a regra ("publicacao_automatica") e, com ela ligada, se cada vídeo pronto já
  foi conferido. O cérebro pede a conferência antes de agendar e não repete o pedido de autonomia da manhã.
- **Tela:** em Agente → Ajustes, a seção "Publicação automática por canal" tem:
  - ligar e desligar, os formatos, o limite por dia e "aceitar avisos";
  - a pausa com o motivo e o botão "Ligar de novo";
  - a sua sequência de aprovações;
  - o que foi liberado só naquele canal, com "Voltar ao geral".

Mais decisões que tomei sem você (fase 6):

28. **A publicação automática é uma regra de cada canal, desligada até você ligar** em Ajustes ou aprovar o pedido
    do agente. Assim fica valendo a sua decisão 2 ("nada sem aprovação no começo"): o piso da categoria Publicação
    continua "Pede aprovação", e a regra é a única porta.
29. **O que a regra exige**, além das travas do botão Agendar:
    - a conferência do vídeo final feita neste vídeo, sem erro e sem "parecido com vídeo recente do canal";
    - nenhum aviso da conferência, a não ser que você marque "aceitar avisos";
    - o formato liberado (Shorts, por padrão) e no máximo N agendamentos sozinho por dia (1, por padrão);
    - o canal sem pausa e nenhum provedor só de prévia;
    - o rótulo de IA: estilo que pede para nunca declarar, com imagem realista ou vídeo de IA, sempre espera você;
    - um vídeo que você recusou agendar sempre espera você (o pedido novo diz quando você recusou).
30. **Com a regra ligada, o agente roda a conferência sozinho** (nível 1): ela não publica nada e é o que a regra
    exige. E toda manhã ele leva de novo ao governador, do mais velho para o mais novo, os pedidos de agendar que
    esperam você nesse canal, inclusive os de antes de você ligar a regra: o que passa (o limite do dia virou, por
    exemplo) sai sozinho, com aviso; o resto continua esperando, com o motivo do dia.
31. **Envio que falhou pausa a regra do canal**, com o motivo na conversa e em Ajustes. A regra só volta quando você
    liga.
32. **Os números do pedido:**
    - 10 agendamentos seguidos aprovados sem mudança, para a publicação;
    - 20 ações seguidas, para uma categoria.
    Contam os últimos 120 dias, da decisão mais recente para trás, até a primeira edição ou recusa. Se você recusou,
    ou aprovou e depois desfez, o mesmo pedido espera 30 dias. O que você libera por um pedido vale só naquele canal.
33. **Nunca entram no pedido** as categorias com piso: respostas a comentários, estratégia, canais novos, produtos e
    dinheiro. Deixe "Pedir mais autonomia" em "Não faz" para ele parar de pedir.
34. **Servidor MCP e e-mail para a lista ficaram no BACKLOG.** O MCP serve para conversar com o agente fora do app,
    e a sua decisão 3 diz "só no app, por enquanto". Mandar e-mail precisa de uma ferramenta de e-mail sua (conta e
    chave), que o agente nunca cria. Também ficaram no BACKLOG as respostas automáticas a comentários por regra; hoje
    elas esperam você.

## Riscos e limites

1. **Política do YouTube** (conteúdo inautêntico e produzido em massa, README §2.2 item 8). Publicar em volume sem
   revisão é o caminho mais rápido para perder a monetização do **canal inteiro**. Publicar começa no nível 2, e a
   conferência final continua obrigatória. Desde a fase 6, a regra de publicação de um canal (desligada até você
   ligar) só agenda sozinho o vídeo com a conferência limpa, sem "parecido com vídeo recente do canal", até o limite
   do dia (1 por padrão); o resto espera você.
2. **Só com o app aberto:**
   - o que já está agendado no YouTube sai mesmo com o app fechado;
   - o que **não** sai: produção, respostas e o próprio agente. Ao abrir, ele retoma o que ficou para trás.
3. **Limites do plano do Claude:** produção e cérebro dividem o mesmo plano. Com uso pesado o limite chega. O
   orçamento de ciclos e a prioridade da produção seguram isso, mas o volume de vídeos por dia tem teto real.
4. **Pouco dado no começo:** um canal novo leva semanas para dar sinal estatístico. Lições precipitadas são piores
   que nenhuma lição, por isso a regra de evidência mínima.
5. **Info produtos:** produto fraco gera reembolso e pode queimar o canal. A validação antes de produzir e a leitura
   de reembolso existem para isso.
6. **Segurança:** o agente nunca lida com senha, cartão ou criação de conta. Os tokens ficam no cofre, e o bot só
   obedece ao seu chat.

## Decisões suas

Respondidas em 08/12/2026:

1. **Onde o agente roda:** **no notebook**, custo zero, nada de servidor na nuvem por enquanto. Em 09/12/2026 você
   ajustou: só com o app aberto, sem processo no Windows (decisão 1).
2. **Quanto ele publica sozinho no começo:** **nada sem aprovação.** Ele prepara tudo e pede aprovação. A autonomia
   sobe por canal e por categoria quando você liberar (decisão 4). Desde a fase 6, a publicação automática é uma regra
   de cada canal, desligada até você ligar (decisões 28 a 31).
3. **Falar com ele fora do app:** **só no app, por enquanto.** A fase 3 (celular) sai da sequência.
   - A página Agente roda no navegador do notebook.
   - O app só atende em `127.0.0.1`. Abrir pelo celular exigiria expor o servidor na rede local com login, e isso fica
     para uma decisão futura junto com a fase 3.
4. **Por onde começar:** **base primeiro**, ou seja, fases 0 → 1 → 2 na ordem. Depois vêm a 4 (canais) e a 5 (info
   produtos), em ordem a decidir quando a fase 2 terminar.

Ainda em aberto:

5. Plataforma de info produto (Hotmart, Kiwify, Eduzz, Stripe): continua aberta. Até você decidir, as vendas entram
   por CSV (decisão 19); a escolha só muda como as vendas chegam ao app.
6. Cérebro no plano do Claude (padrão, sem custo extra) ou pela API paga (sem disputar o limite com a produção):
   decidir depois da fase 1, medindo o consumo real.
