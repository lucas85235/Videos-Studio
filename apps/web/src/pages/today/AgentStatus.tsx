import { useQuery } from '@tanstack/react-query';
import { HeartPulse } from 'lucide-react';
import React from 'react';
import { Link } from 'react-router-dom';
import { JOB_LABELS } from '../../api';
import { AGENT_STATUS_KEY, agentApi, type AgentEvent, type AgentStatus } from '../../apiAgent';
import { Badge, type BadgeTone, ErrorBox, Section, Skeleton, formatRelative } from '../../ui';

const formatMinutes = (m: number): string => {
  if (m < 60) return `${m} min`;
  if (m < 48 * 60) {
    const h = Math.floor(m / 60);
    const rest = m % 60;
    return rest ? `${h} h ${rest} min` : `${h} h`;
  }
  return `${Math.round(m / 1440)} dias`;
};

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Estado do laço: o selo do topo e a frase que explica. */
const overall = (s: AgentStatus): { tone: BadgeTone; label: string; text: string } => {
  const rt = s.runtime;
  if (!rt.enabled) {
    return { tone: 'neutral', label: 'Desligado aqui', text: 'Os workers estão desligados neste processo (modo de teste): o laço do agente não roda.' };
  }
  if (rt.stale) {
    return { tone: 'bad', label: 'Laço travado', text: 'O laço do agente não dá uma volta há mais de 10 min. Feche e abra o app de novo.' };
  }
  if (!rt.running) {
    return { tone: 'bad', label: 'Laço parado', text: 'O laço do agente não está rodando. Feche e abra o app de novo.' };
  }
  return { tone: 'good', label: 'Rodando', text: 'Trabalha enquanto o app está aberto. Quando você abre o app de novo, ele retoma o que ficou para trás.' };
};

const COUNT_LABELS: Record<string, [string, string]> = {
  job_terminou: ['tarefa terminou', 'tarefas terminaram'],
  app_subiu: ['abertura do app', 'aberturas do app'],
  manha: ['manhã', 'manhãs'],
};

const JOB_STATUS: Record<string, string> = { done: 'concluída', failed: 'falhou', canceled: 'cancelada' };

/** Uma linha curta sobre o evento, a partir do que ele carrega. */
const eventSummary = (e: AgentEvent): string => {
  const p = e.payload;
  if (e.kind === 'job_terminou') {
    const kind = typeof p.kind === 'string' ? (JOB_LABELS[p.kind] ?? p.kind) : 'Tarefa';
    const status = typeof p.status === 'string' ? (JOB_STATUS[p.status] ?? p.status) : '';
    return `${kind}${status ? `: ${status}` : ''}`;
  }
  if (e.kind === 'app_subiu' && typeof p.away_minutes === 'number') return `depois de ${formatMinutes(p.away_minutes)} sem rodar`;
  if (e.kind === 'manha' && Array.isArray(p.lines)) return plural(p.lines.length, 'item', 'itens');
  return '';
};

/** O agente (ADR 0006): o laço roda dentro do app enquanto ele está aberto. Está rodando? O que aconteceu hoje? */
export const AgentStatusSection: React.FC = () => {
  const status = useQuery({ queryKey: AGENT_STATUS_KEY, queryFn: agentApi.status, refetchInterval: 60_000, refetchOnWindowFocus: true });
  const s = status.data;
  const head = s ? overall(s) : null;

  return (
    <Section
      title="Agente"
      icon={HeartPulse}
      description={head?.text ?? 'Trabalha enquanto o app está aberto: confere as rotinas do dia, acompanha as tarefas e guarda o que aconteceu.'}
      actions={head ? <Badge tone={head.tone}>{head.label}</Badge> : null}
    >
      {status.isLoading ? <Skeleton className="h-24" /> : null}
      <ErrorBox error={status.error} title="Não foi possível ler o agente" onRetry={() => status.refetch()} />
      {s ? <AgentBody s={s} /> : null}
    </Section>
  );
};

const AgentBody: React.FC<{ s: AgentStatus }> = ({ s }) => {
  const rt = s.runtime;
  const counts = Object.entries(s.events_today).filter(([kind]) => kind !== 'relogio');
  const events = s.recent_events.slice(0, 8);

  const brain = s.brain;
  return (
    <>
      {brain.pending_approvals ? (
        <Link
          to="/agente?aba=aprovacoes"
          className="mb-3 block rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-200 hover:bg-amber-500/15"
        >
          {brain.pending_approvals === 1 ? '1 ação esperando a sua aprovação' : `${brain.pending_approvals} ações esperando a sua aprovação`}
        </Link>
      ) : null}
      {brain.last_run?.summary ? (
        <div className="mb-3 rounded-lg border border-line px-3 py-2 text-sm">
          <p className="text-xs text-subtle">
            {brain.last_run.kind_label}
            {brain.last_run.started_at ? ` · ${formatRelative(brain.last_run.started_at)}` : ''} ·{' '}
            <Link to="/agente" className="text-accent hover:underline">
              abrir o Agente
            </Link>
          </p>
          <p className="mt-1 text-fg">{brain.last_run.summary}</p>
        </div>
      ) : null}
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] content-start gap-x-4 gap-y-2 text-sm">
        <dt className="text-muted">Cérebro</dt>
        <dd className="text-fg">
          {brain.thinking ? 'pensando agora' : brain.active ? 'ligado' : 'desligado nos ajustes'}
          <span className="text-subtle">{` · ${brain.cycles_today} de ${brain.cycles_per_day} ciclos hoje`}</span>
        </dd>
        <dt className="text-muted">Última volta</dt>
        <dd className="text-fg">{s.heartbeat ? formatRelative(s.heartbeat) : 'ainda não deu nenhuma'}</dd>
        {rt.started_at ? (
          <>
            <dt className="text-muted">Aberto</dt>
            <dd className="text-fg">
              {formatRelative(rt.started_at)}
              <span className="text-subtle">{` · ${plural(rt.rounds, 'volta', 'voltas')} do laço`}</span>
            </dd>
          </>
        ) : null}
        <dt className="text-muted">Hoje</dt>
        <dd className="text-fg">
          {counts.length ? counts.map(([kind, n]) => (COUNT_LABELS[kind] ? plural(n, ...COUNT_LABELS[kind]) : `${n} ${kind}`)).join(' · ') : 'nenhum evento ainda'}
        </dd>
        {s.last_error ? (
          <>
            <dt className="text-muted">Último erro</dt>
            <dd className="text-amber-200 [overflow-wrap:anywhere]">
              {s.last_error}
              {s.last_error_at ? <span className="text-subtle">{` · ${formatRelative(s.last_error_at)}`}</span> : null}
            </dd>
          </>
        ) : null}
      </dl>

      {events.length ? (
        <div className="flex flex-col gap-1 border-t border-line pt-3 text-[13px]">
          <h3 className="font-medium text-fg">Últimos eventos</h3>
          <ul className="flex flex-col gap-0.5">
            {events.map((e) => {
              const summary = eventSummary(e);
              return (
                <li key={e.id} className="flex flex-wrap items-center gap-x-2 text-fg">
                  <span>
                    {e.label}
                    {summary ? <span className="text-muted">{`: ${summary}`}</span> : null}
                  </span>
                  {e.created_at ? <span className="text-subtle">{formatRelative(e.created_at)}</span> : null}
                  {e.status === 'falhou' ? (
                    <Badge tone="bad" title={e.note}>
                      regra falhou
                    </Badge>
                  ) : null}
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </>
  );
};
