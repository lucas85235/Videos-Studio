/* Cliente do agente (ADR 0006): o laço, a conversa, as aprovações, o diário, os ciclos, os ajustes e o aprendizado. */
import { api } from './api';

export type AgentEventStatus = 'novo' | 'tratado' | 'ignorado' | 'falhou';

/** Algo que acordou o agente (o app abriu, uma tarefa terminou, a manhã rodou...). */
export type AgentEvent = {
  id: string;
  kind: string;
  label: string;
  channel_id: string | null;
  payload: Record<string, unknown>;
  status: AgentEventStatus;
  note: string;
  created_at: string | null;
  handled_at: string | null;
};

/** Saúde do laço neste processo. */
export type AgentHealth = {
  pid: number;
  /** Os workers estão ligados neste processo (os testes e o modo offline de teste desligam). */
  enabled: boolean;
  running: boolean;
  started_at: string | null;
  last_round_at: string | null;
  round_age_s: number | null;
  rounds: number;
  /** Sem volta há mais de 10 min: o laço travou. */
  stale: boolean;
};

export type AgentRunStatus = 'rodando' | 'ok' | 'parcial' | 'falhou' | 'sem_cota';

/** Um ciclo do cérebro. */
export type AgentRun = {
  id: string;
  kind: string;
  kind_label: string;
  channel_id: string | null;
  trigger_event_id: string | null;
  message_id: string | null;
  job_id: string | null;
  status: AgentRunStatus;
  summary: string;
  reply: string;
  questions: string[];
  next_review: string;
  model: string;
  llm_calls: number;
  context_chars: number;
  /** Memórias que estavam no contexto do ciclo. */
  memory_used?: string[];
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  actions?: AgentAction[];
};

export type AgentThinking = { job_id: string; status: string; progress: number; message: string; kind: string | null };

export type AgentBrain = {
  active: boolean;
  thinking: AgentThinking | null;
  pending_approvals: number;
  cycles_today: number;
  cycles_per_day: number;
  last_run: AgentRun | null;
};

export type AgentStatus = {
  runtime: AgentHealth;
  heartbeat: string | null;
  heartbeat_age_s: number | null;
  last_error: string | null;
  last_error_at: string | null;
  events_today: Record<string, number>;
  recent_events: AgentEvent[];
  brain: AgentBrain;
};

export type AgentActionStatus = 'proposta' | 'executada' | 'falhou' | 'recusada' | 'bloqueada' | 'desfeita';

/** Uma ação pedida pelo agente (pelo cérebro ou por uma regra) e o que aconteceu com ela. */
export type AgentAction = {
  id: string;
  run_id: string | null;
  channel_id: string | null;
  kind: string;
  label: string;
  /** Nome legível do alvo (título da ideia ou do projeto, nome do canal...). */
  subject: string;
  category: string;
  category_label: string;
  /** 0 livre, 1 faz e avisa, 2 pede aprovação. */
  level: number;
  read: boolean;
  args: Record<string, unknown>;
  reason: string;
  status: AgentActionStatus;
  status_label: string;
  decision_note: string;
  result: Record<string, unknown>;
  error: string | null;
  job_id: string | null;
  memory_used: string[];
  /** As memórias que sustentaram a ação ("Por quê?"). */
  why: AgentWhy[];
  origin: 'cerebro' | 'regra' | 'voce';
  decided_by: 'agente' | 'voce';
  decided_at: string | null;
  created_at: string | null;
  duplicate?: boolean;
};

export type AgentWhy = { id: string; kind: AgentMemoryKind; kind_label: string; text: string; status: AgentMemoryStatus };

export type AgentMemoryKind = 'preferencia' | 'estrategia' | 'fato';
export type AgentMemoryStatus = 'candidata' | 'ativa' | 'vencida' | 'descartada';

/** O que o agente guardou: preferências suas, estratégia por canal e fatos. */
export type AgentMemory = {
  id: string;
  scope: string;
  kind: AgentMemoryKind;
  kind_label: string;
  text: string;
  evidence: string;
  /** Decisões suas que sustentam a memória (3 fazem uma preferência valer). */
  signals: number;
  confidence: number;
  origin: 'voce' | 'reflexao' | 'agente';
  status: AgentMemoryStatus;
  status_label: string;
  uses: number;
  last_used_at: string | null;
  reason: string;
  created_at: string | null;
  decided_at: string | null;
};

export type AgentScore = { n: number; within: number; share: number | null; bias: number | null };

export type AgentPredictionRow = {
  id: string;
  action_id: string | null;
  channel_id: string | null;
  target_kind: string;
  target_id: string;
  title: string;
  metric: string;
  horizon_h: number;
  low: number;
  mid: number;
  high: number;
  actual: number | null;
  verdict: 'abaixo' | 'dentro' | 'acima' | 'sem_dado' | null;
  verdict_label: string;
  note: string;
  created_at: string;
  evaluated_at: string | null;
};

export type AgentLearning = {
  calibration: AgentScore & {
    by_channel: Record<string, AgentScore>;
    by_kind: Record<string, AgentScore>;
    /** Correlação entre a nota da ideia e as views (Spearman). */
    idea_rho: number | null;
  };
  hint: string;
  predictions: AgentPredictionRow[];
  lessons_due: { id: string; escopo: string; texto: string; evidencia: string; origem: string }[];
  feedback: { category: string; channel_id: string | null; aprovou: number; editou: number; recusou: number; total: number; clean_rate: number | null }[];
  explore: { projetos: number; exploracao: number; share: number | null; target: number };
};

export type ProposalData = {
  nicho: string;
  por_que_agora: string;
  referencias: { id: string; nome: string; url: string; inscritos: number | null; views_por_mes: number | null; veredito: string | null; o_que_modelar: string }[];
  publico: string;
  promessa: string;
  persona: string;
  nomes: string[];
  estilo_id: string;
  formato: 'short' | 'long';
  cadencia: string;
  posts_por_dia: number;
  estoque_minimo: number;
  horarios: { dias: number[]; hora: string }[];
  ideias: { titulo: string; angulo: string; nota: number; formato: string }[];
  plano_90_dias: { periodo: string; objetivo: string; acoes: string[] }[];
  meta: { tipo: string; alvo: number; piso: number; descricao: string };
  dinheiro: { caminho: string; como: string; quando: string }[];
  riscos: string[];
  banner_prompt: string | null;
  avatar_prompt: string | null;
};

/** Proposta de canal novo (fase 4): o agente monta, você aprova, ele cria o canal no app. */
export type ChannelProposal = {
  id: string;
  niche: string;
  note: string;
  status: 'gerando' | 'pronta' | 'montada' | 'recusada' | 'falhou';
  status_label: string;
  data: Partial<ProposalData>;
  evidence: { aviso?: string; coleta?: string; nichos?: { nome: string; mediana_views: number; hits_100k: number; rpm_usd: number }[] };
  chosen_name: string;
  channel_id: string | null;
  job_id: string | null;
  action_id: string | null;
  error: string | null;
  reason: string;
  created_at: string | null;
  decided_at: string | null;
};

export type AgentGoal = {
  id: string;
  channel_id: string;
  kind: string;
  kind_label: string;
  target: number;
  floor: number;
  description: string;
  current: number;
  progress: number | null;
  videos: number;
  deadline: string | null;
  checkpoint_at: string | null;
  checkpoint_videos: number;
  status: 'ativa' | 'batida' | 'pausada' | 'abandonada';
  status_label: string;
  note: string;
  created_at: string | null;
  checked_at: string | null;
};

export type ProductStatus = 'gerando' | 'hipotese' | 'validando' | 'produzindo' | 'pronto' | 'a_venda' | 'pausado' | 'descartado' | 'falhou';

export type ProductStats = {
  vendas: number;
  receita: number;
  reembolsos: number;
  reembolso_pct: number | null;
  pendentes: number;
  por_origem: { source: string; video: string | null; vendas: number; receita: number; views: number | null; conversao_pct: number | null }[];
};

export type ProductSignals = {
  perguntas: { tema: string; vezes: number; exemplos: string[]; videos: string[] }[];
  perguntas_lidas: number;
  retencao: { titulo: string; retencao_pct: number | null; views: number | null }[];
  ideias: { titulo: string; nota: number }[];
};

export type ProductAsset = {
  id: string;
  product_id: string;
  kind: 'pagina' | 'email' | 'divulgacao' | 'conteudo';
  kind_label: string;
  title: string;
  body: string;
  /** O texto com o link do checkout no lugar de {{link}}. */
  filled?: string;
  data: Record<string, unknown>;
  status: 'rascunho' | 'aprovado' | 'descartado';
  order: number;
  created_at: string | null;
  approved_at: string | null;
};

export type ProductLaunch = {
  id: string;
  product_id: string;
  kind: 'validacao' | 'lancamento';
  status: 'ativo' | 'passou' | 'nao_passou' | 'encerrado';
  goal: number;
  signups: number;
  clicks: number;
  idea_id: string | null;
  starts_at: string | null;
  ends_at: string | null;
  reported_at: string | null;
  closed_at: string | null;
  note: string;
};

export type ProductHypothesis = {
  nome: string;
  publico: string;
  dor: string;
  promessa: string;
  formato: string;
  preco_brl: number;
  por_que: string;
  conteudo: { titulo: string; entrega: string }[];
  validacao: { formato: string; titulo_video: string; chamada: string; meta_inscritos: number; dias: number };
  riscos: string[];
  perguntas: { pergunta: string; resposta: string }[];
};

/** Info produto (fase 5): hipótese, validação, peças de venda e vendas. */
export type InfoProduct = {
  id: string;
  channel_id: string | null;
  name: string;
  theme: string;
  note: string;
  status: ProductStatus;
  status_label: string;
  format: string;
  format_label: string;
  price_brl: number | null;
  price_label: string;
  guarantee_days: number;
  data: Partial<ProductHypothesis>;
  evidence: Partial<ProductSignals>;
  platform: string;
  checkout_url: string;
  waitlist_url: string;
  job_id: string | null;
  error: string | null;
  reason: string;
  created_at: string | null;
  decided_at: string | null;
  /** A ação do agente sobre o produto que espera você, se houver. */
  waiting: { id: string; kind: string; label: string; args: Record<string, unknown>; reason: string } | null;
  stats?: ProductStats;
  assets?: ProductAsset[];
  launches?: ProductLaunch[];
  links?: { youtube_id: string; title: string; url: string | null }[];
};

export type SalesImport = { novas: number; atualizadas: number; ignoradas: number; colunas: string[]; stats: ProductStats };

export type AgentMessage = {
  id: string;
  role: 'voce' | 'agente';
  text: string;
  channel_id: string | null;
  run_id: string | null;
  refs: { job_id?: string; actions?: string[]; run_id?: string; pergunta?: boolean; aviso?: boolean };
  created_at: string | null;
};

export type AgentMode = 'livre' | 'avisar' | 'aprovar' | 'desligado';

export type AgentSettingsValues = {
  active: boolean;
  autonomy: Record<string, AgentMode>;
  channel_autonomy: Record<string, Record<string, AgentMode>>;
  cycles_per_day: number;
  projects_per_day: number;
  paid_usd_per_day: number;
  youtube_quota_share: number;
  explore_share: number;
};

export type AgentSettingsInfo = {
  settings: AgentSettingsValues;
  modes: Record<AgentMode, string>;
  floor: Record<string, AgentMode>;
  limits: Record<string, [number, number]>;
  categories: { id: string; label: string; mode: AgentMode | ''; floor: AgentMode | '' }[];
};

/** Fase 6: a regra de publicação automática de um canal (desligada por padrão). */
export type PublishFormat = 'short' | 'long';

export type PublishRule = {
  ligada: boolean;
  formatos: PublishFormat[];
  por_dia: number;
  aceitar_avisos: boolean;
  desde: string;
  origem: string;
  pausada: string;
};

export type ChannelAutonomy = {
  channel_id: string;
  channel_name: string;
  canal_pausado: boolean;
  regra: PublishRule;
  hoje: number;
  agendar_seguidas: number;
  categorias: { categoria: string; label: string; seguidas: number; total: number }[];
  liberado: { categoria: string; label: string; modo: AgentMode; modo_label: string }[];
};

export type AutonomyOverview = {
  canais: ChannelAutonomy[];
  formatos: Record<PublishFormat, string>;
  por_dia_max: number;
  limiares: { agendar: number; categoria: number; espera_dias: number };
};

export type AgentCatalogItem = {
  name: string;
  label: string;
  category: string;
  level: number;
  read: boolean;
  description: string;
  signature: string;
};

export const AGENT_KEY = ['agent'] as const;
export const AGENT_STATUS_KEY = ['agent', 'status'] as const;
export const AGENT_MESSAGES_KEY = ['agent', 'messages'] as const;
export const AGENT_ACTIONS_KEY = ['agent', 'actions'] as const;
export const AGENT_RUNS_KEY = ['agent', 'runs'] as const;
export const AGENT_SETTINGS_KEY = ['agent', 'settings'] as const;
export const AGENT_AUTONOMY_KEY = ['agent', 'autonomy'] as const;
export const AGENT_CATALOG_KEY = ['agent', 'catalog'] as const;
export const AGENT_MEMORY_KEY = ['agent', 'memory'] as const;
export const AGENT_LEARNING_KEY = ['agent', 'learning'] as const;
export const AGENT_PROPOSALS_KEY = ['agent', 'proposals'] as const;
export const AGENT_GOALS_KEY = ['agent', 'goals'] as const;
export const AGENT_PRODUCTS_KEY = ['agent', 'products'] as const;

/** A página de vendas em HTML (prévia num iframe sem script, ou o arquivo para baixar). */
export const productPageUrl = (assetId: string, download = false) =>
  `/api/agent/products/assets/${encodeURIComponent(assetId)}/page.html${download ? '?download=1' : ''}`;

export const agentApi = {
  status: () => api.get<AgentStatus>('/api/agent/status'),
  messages: (limit = 80) => api.get<AgentMessage[]>(`/api/agent/messages?limit=${limit}`),
  send: (text: string, channelId?: string | null) =>
    api.post<{ message: AgentMessage; job: { id: string } }>('/api/agent/messages', { text, channel_id: channelId || null }),
  actions: (params: { status?: string; includeReads?: boolean; limit?: number } = {}) => {
    const q = new URLSearchParams();
    if (params.status) q.set('status', params.status);
    if (params.includeReads) q.set('include_reads', 'true');
    q.set('limit', String(params.limit ?? 80));
    return api.get<AgentAction[]>(`/api/agent/actions?${q.toString()}`);
  },
  approve: (id: string, body: { args?: Record<string, unknown> | null; reason?: string } = {}) =>
    api.post<AgentAction>(`/api/agent/actions/${id}/approve`, body),
  reject: (id: string, reason = '') => api.post<AgentAction>(`/api/agent/actions/${id}/reject`, { reason }),
  runs: (limit = 20) => api.get<AgentRun[]>(`/api/agent/runs?limit=${limit}`),
  run: (id: string) => api.get<AgentRun>(`/api/agent/runs/${id}`),
  think: (kind: 'livre' | 'manha' | 'semana' | 'mes' = 'livre') => api.post<{ id: string }>('/api/agent/think', { kind }),
  settings: () => api.get<AgentSettingsInfo>('/api/agent/settings'),
  saveSettings: (changes: Partial<AgentSettingsValues>) => api.put<AgentSettingsInfo>('/api/agent/settings', changes),
  setMode: (category: string, mode: AgentMode | null, channelId?: string | null) =>
    api.put<AgentSettingsInfo>('/api/agent/settings/mode', { category, mode, channel_id: channelId || null }),
  autonomy: () => api.get<AutonomyOverview>('/api/agent/autonomy'),
  setPublishRule: (channelId: string, changes: Partial<Pick<PublishRule, 'ligada' | 'formatos' | 'por_dia' | 'aceitar_avisos'>>) =>
    api.put<AutonomyOverview>(`/api/agent/autonomy/publish/${encodeURIComponent(channelId)}`, changes),
  catalog: () => api.get<AgentCatalogItem[]>('/api/agent/catalog'),
  memory: () => api.get<AgentMemory[]>('/api/agent/memory'),
  teach: (text: string, kind: AgentMemoryKind = 'preferencia', channelId?: string | null) =>
    api.post<AgentMemory>('/api/agent/memory', { text, kind, channel_id: channelId || null }),
  setMemoryStatus: (id: string, status: 'ativa' | 'descartada', reason = '') =>
    api.post<AgentMemory>(`/api/agent/memory/${id}/status`, { status, reason }),
  learning: () => api.get<AgentLearning>('/api/agent/learning'),
  reviewLesson: (id: string, keep: boolean, reason = '') =>
    api.post<{ id: string; status: string }>(`/api/agent/lessons/${id}/review`, { keep, reason }),
  proposals: () => api.get<ChannelProposal[]>('/api/agent/proposals'),
  proposalSuggestions: () => api.get<{ name: string; channels: number; median: number | null; rpm: number | null }[]>('/api/agent/proposals/suggestions'),
  startProposal: (niche: string, note = '') => api.post<ChannelProposal>('/api/agent/proposals', { niche, note }),
  assembleProposal: (id: string, name: string) => api.post<AgentAction>(`/api/agent/proposals/${id}/assemble`, { name }),
  rejectProposal: (id: string, reason = '') => api.post<AgentAction>(`/api/agent/proposals/${id}/reject`, { reason }),
  goals: () => api.get<AgentGoal[]>('/api/agent/goals'),
  products: () => api.get<InfoProduct[]>('/api/agent/products'),
  product: (id: string) => api.get<InfoProduct>(`/api/agent/products/${encodeURIComponent(id)}`),
  productSignals: (channelId: string) => api.get<ProductSignals>(`/api/agent/products/signals?channel_id=${encodeURIComponent(channelId)}`),
  startProduct: (channel_id: string, theme = '', note = '') => api.post<InfoProduct>('/api/agent/products', { channel_id, theme, note }),
  setProductPlatform: (id: string, body: { platform?: string; checkout_url?: string; waitlist_url?: string }) =>
    api.post<InfoProduct>(`/api/agent/products/${encodeURIComponent(id)}/platform`, body),
  recordLaunch: (id: string, body: { signups?: number; clicks?: number }) =>
    api.post<ProductLaunch>(`/api/agent/products/launches/${encodeURIComponent(id)}/result`, body),
  editAsset: (id: string, body: { title?: string; body?: string; data?: Record<string, string> }) =>
    api.put<ProductAsset>(`/api/agent/products/assets/${encodeURIComponent(id)}`, body),
  decideAsset: (id: string, approve: boolean) =>
    api.post<ProductAsset>(`/api/agent/products/assets/${encodeURIComponent(id)}/${approve ? 'approve' : 'discard'}`),
  importSales: (id: string, csv: string, platform = '') =>
    api.post<SalesImport>(`/api/agent/products/${encodeURIComponent(id)}/sales`, { csv, platform }),
};
