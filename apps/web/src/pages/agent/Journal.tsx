import { useQuery } from '@tanstack/react-query';
import { BookOpen } from 'lucide-react';
import React, { useState } from 'react';
import { AGENT_ACTIONS_KEY, AGENT_RUNS_KEY, agentApi, type AgentAction, type AgentActionStatus, type AgentRunStatus } from '../../apiAgent';
import { Badge, type BadgeTone, Empty, ErrorBox, Field, Section, Select, Skeleton, formatRelative } from '../../ui';
import { ArgsList } from './Approvals';

export const ACTION_TONES: Record<AgentActionStatus, BadgeTone> = {
  proposta: 'warn',
  executada: 'good',
  falhou: 'bad',
  recusada: 'neutral',
  bloqueada: 'bad',
  desfeita: 'neutral',
};

const RUN_TONES: Record<AgentRunStatus, BadgeTone> = { rodando: 'info', ok: 'good', parcial: 'warn', falhou: 'bad', sem_cota: 'warn' };
const RUN_LABELS: Record<AgentRunStatus, string> = { rodando: 'Pensando', ok: 'Ok', parcial: 'Parcial', falhou: 'Falhou', sem_cota: 'Sem cota do Claude' };
const ORIGINS: Record<AgentAction['origin'], string> = { cerebro: 'cérebro', regra: 'regra', voce: 'você' };

const FILTERS: { value: string; label: string }[] = [
  { value: '', label: 'Tudo' },
  { value: 'executada', label: 'Feitas' },
  { value: 'falhou', label: 'Falharam' },
  { value: 'bloqueada', label: 'Bloqueadas' },
  { value: 'recusada', label: 'Recusadas por você' },
];

const ActionRow: React.FC<{ a: AgentAction }> = ({ a }) => {
  const [open, setOpen] = useState(false);
  const outcome = (a.result.texto as string | undefined) ?? a.error ?? a.decision_note;
  return (
    <li className="flex flex-col gap-1 px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={ACTION_TONES[a.status]}>{a.status_label}</Badge>
        <button type="button" onClick={() => setOpen((v) => !v)} className="min-w-0 flex-1 truncate text-left text-sm text-fg hover:underline" aria-expanded={open}>
          {a.label}
          {a.subject ? <span className="text-muted">{` · ${a.subject}`}</span> : null}
        </button>
        <span className="text-xs text-subtle">
          {ORIGINS[a.origin]}
          {a.decided_by === 'voce' ? ', decidida por você' : ''}
          {a.created_at ? ` · ${formatRelative(a.created_at)}` : ''}
        </span>
      </div>
      {outcome ? <p className={`text-[13px] ${a.status === 'falhou' || a.status === 'bloqueada' ? 'text-red-300' : 'text-muted'}`}>{outcome}</p> : null}
      {open ? (
        <div className="mt-1 flex flex-col gap-2 rounded-lg border border-line p-3">
          {a.reason ? (
            <p className="text-[13px] text-muted">
              <span className="text-subtle">Por quê: </span>
              {a.reason}
            </p>
          ) : null}
          {a.why?.length ? (
            <div className="text-[13px] text-muted">
              <span className="text-subtle">Com base no que ele guardou:</span>
              <ul className="mt-1 flex list-disc flex-col gap-0.5 pl-5">
                {a.why.map((w) => (
                  <li key={w.id}>
                    {w.text} <span className="text-xs text-subtle">({w.kind_label.toLowerCase()})</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          <ArgsList args={a.args} />
          <p className="text-xs text-subtle">
            {a.category_label} · nível {a.level}
            {a.decision_note ? ` · ${a.decision_note}` : ''}
          </p>
        </div>
      ) : null}
    </li>
  );
};

/** O diário: tudo o que o agente fez, tentou ou propôs, e os ciclos do cérebro. */
export const Journal: React.FC = () => {
  const [status, setStatus] = useState('');
  const actions = useQuery({
    queryKey: [...AGENT_ACTIONS_KEY, 'diario', status],
    queryFn: () => agentApi.actions({ status: status || undefined, limit: 150 }),
    refetchInterval: 30_000,
  });
  const runs = useQuery({ queryKey: AGENT_RUNS_KEY, queryFn: () => agentApi.runs(20), refetchInterval: 30_000 });
  const list = (actions.data ?? []).filter((a) => status || a.status !== 'proposta');
  return (
    <div className="flex flex-col gap-6">
      <Section title="Ações" icon={BookOpen} actions={
        <Field label="Mostrar" className="w-48">
          <Select value={status} onChange={(e) => setStatus(e.target.value)}>
            {FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </Select>
        </Field>
      }>
        {actions.isLoading ? <Skeleton className="h-28" /> : null}
        <ErrorBox error={actions.error} title="Não foi possível ler o diário" onRetry={() => actions.refetch()} />
        {actions.data && !list.length ? <Empty title="Nada por aqui ainda">O que o agente fizer, tentar ou deixar de fazer aparece aqui, com o motivo.</Empty> : null}
        {list.length ? (
          <ul className="flex flex-col divide-y divide-line rounded-lg border border-line">
            {list.map((a) => (
              <ActionRow key={a.id} a={a} />
            ))}
          </ul>
        ) : null}
      </Section>
      <Section title="Ciclos do cérebro" description="Cada ciclo olha o app inteiro, decide e registra as ações acima.">
        {runs.isLoading ? <Skeleton className="h-20" /> : null}
        <ErrorBox error={runs.error} title="Não foi possível ler os ciclos" onRetry={() => runs.refetch()} />
        {runs.data && !runs.data.length ? <p className="text-sm text-muted">Nenhum ciclo ainda. Use Pensar agora ou mande uma mensagem.</p> : null}
        <ul className="flex flex-col divide-y divide-line rounded-lg border border-line empty:hidden">
          {(runs.data ?? []).map((r) => (
            <li key={r.id} className="flex flex-col gap-1 px-3 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={RUN_TONES[r.status]}>{RUN_LABELS[r.status]}</Badge>
                <span className="text-sm text-fg">{r.kind_label}</span>
                <span className="ml-auto text-xs text-subtle">
                  {r.llm_calls} {r.llm_calls === 1 ? 'chamada' : 'chamadas'} ao modelo{r.model ? ` (${r.model})` : ''}
                  {r.started_at ? ` · ${formatRelative(r.started_at)}` : ''}
                </span>
              </div>
              {r.summary ? <p className="text-[13px] text-muted">{r.summary}</p> : null}
              {r.error ? <p className="text-[13px] text-red-300">{r.error}</p> : null}
              {r.next_review ? <p className="text-xs text-subtle">Próxima revisão: {r.next_review}</p> : null}
            </li>
          ))}
        </ul>
      </Section>
    </div>
  );
};
