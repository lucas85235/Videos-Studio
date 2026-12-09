/* Cliente do agente sempre ligado (ADR 0006, fase 0): o laço, a batida, o tempo no ar, a energia e a instalação. */
import { api } from './api';

export type AgentEventStatus = 'novo' | 'tratado' | 'ignorado' | 'falhou';

/** Algo que acordou o agente (o app subiu, uma tarefa terminou, a manhã rodou...). */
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

/** Janela em que o agente ficou parado: `parado` (o app estava fechado) ou `suspenso` (o computador dormiu). */
export type AgentGap = { start: string; end: string; minutes: number; kind: 'parado' | 'suspenso' };

/** Saúde do laço neste processo (`GET /api/agent/health`). */
export type AgentHealth = {
  ok: boolean;
  pid: number;
  instance: string | null;
  /** O servidor roda em segundo plano, pelo supervisor (e não pela janela do iniciar.cmd). */
  service: boolean;
  /** Os workers estão ligados neste processo (os testes e o modo offline de teste desligam). */
  enabled: boolean;
  running: boolean;
  started_at: string | null;
  last_round_at: string | null;
  round_age_s: number | null;
  rounds: number;
  /** Sem volta há mais de 10 min: o laço travou. */
  stale: boolean;
  /** Pediu ao Windows para não suspender (na tomada). */
  awake: boolean;
};

export type AgentUptime = { since: string | null; window_h: number; down_min: number; pct: number | null; gaps: number };

export type PowerItem = { key: 'lid' | 'sleep' | 'hibernate'; state: 'ok' | 'warn' | 'unknown'; text: string };

export type AgentPower = {
  supported: boolean;
  on_ac: boolean | null;
  sleep_ac_s: number | null;
  hibernate_ac_s: number | null;
  lid_ac: number | null;
  items: PowerItem[];
};

export type AgentSupervisor = {
  running: boolean;
  pid: number | null;
  started_at: string | null;
  restarts: number;
  last_exit_code: number | null;
  last_exit_at: string | null;
  message: string;
};

export type AgentInstall = {
  supported: boolean;
  agent_task: boolean;
  watch_task: boolean;
  error: string | null;
  supervisor: AgentSupervisor;
  /** Você pausou (`-Parar`): o supervisor e o vigia não sobem nada. */
  paused: boolean;
  commands: { install: string; status: string; stop: string; start: string; remove: string };
};

export type AgentStatus = {
  runtime: AgentHealth;
  heartbeat: string | null;
  heartbeat_age_s: number | null;
  first_beat: string | null;
  uptime: AgentUptime;
  gaps: AgentGap[];
  last_error: string | null;
  last_error_at: string | null;
  keep_awake: boolean;
  events_today: Record<string, number>;
  recent_events: AgentEvent[];
  power: AgentPower;
  install: AgentInstall;
};

export type AgentSettingsPatch = { keep_awake?: boolean };

export const AGENT_STATUS_KEY = ['agent', 'status'] as const;

export const agentApi = {
  /** `refresh`: pula o cache do Agendador (1 min) e do plano de energia (5 min). */
  status: (refresh = false) => api.get<AgentStatus>(`/api/agent/status${refresh ? '?refresh=true' : ''}`),
  events: (limit = 50, kind?: string) =>
    api.get<AgentEvent[]>(`/api/agent/events?limit=${limit}${kind ? `&kind=${encodeURIComponent(kind)}` : ''}`),
  updateSettings: (body: AgentSettingsPatch) => api.put<AgentStatus>('/api/agent/settings', body),
};
