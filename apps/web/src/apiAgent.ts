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
export const AGENT_CATALOG_KEY = ['agent', 'catalog'] as const;
export const AGENT_MEMORY_KEY = ['agent', 'memory'] as const;
export const AGENT_LEARNING_KEY = ['agent', 'learning'] as const;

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
  catalog: () => api.get<AgentCatalogItem[]>('/api/agent/catalog'),
  memory: () => api.get<AgentMemory[]>('/api/agent/memory'),
  teach: (text: string, kind: AgentMemoryKind = 'preferencia', channelId?: string | null) =>
    api.post<AgentMemory>('/api/agent/memory', { text, kind, channel_id: channelId || null }),
  setMemoryStatus: (id: string, status: 'ativa' | 'descartada', reason = '') =>
    api.post<AgentMemory>(`/api/agent/memory/${id}/status`, { status, reason }),
  learning: () => api.get<AgentLearning>('/api/agent/learning'),
  reviewLesson: (id: string, keep: boolean, reason = '') =>
    api.post<{ id: string; status: string }>(`/api/agent/lessons/${id}/review`, { keep, reason }),
};
