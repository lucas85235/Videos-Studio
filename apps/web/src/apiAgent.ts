/* Cliente do agente (ADR 0006): o laço dentro do app, a batida e os eventos que acordaram o agente. */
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

export type AgentStatus = {
  runtime: AgentHealth;
  heartbeat: string | null;
  heartbeat_age_s: number | null;
  last_error: string | null;
  last_error_at: string | null;
  events_today: Record<string, number>;
  recent_events: AgentEvent[];
};

export const AGENT_STATUS_KEY = ['agent', 'status'] as const;

export const agentApi = {
  status: () => api.get<AgentStatus>('/api/agent/status'),
};
