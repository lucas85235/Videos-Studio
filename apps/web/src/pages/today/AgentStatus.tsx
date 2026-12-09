import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CircleAlert, CircleCheck, CircleQuestionMark, HeartPulse, RefreshCw } from 'lucide-react';
import React from 'react';
import { JOB_LABELS } from '../../api';
import { AGENT_STATUS_KEY, agentApi, type AgentEvent, type AgentStatus } from '../../apiAgent';
import { Badge, type BadgeTone, Button, Checkbox, ErrorBox, Section, Skeleton, errorMessage, formatRelative, useToast } from '../../ui';
import { CopyButton } from '../project/delivery/shared';

type CheckState = 'ok' | 'warn' | 'unknown';
type CheckItem = { key: string; state: CheckState; text: string; detail?: string };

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

/** Estado geral do agente: o selo do topo e a frase que explica. */
const overall = (s: AgentStatus): { tone: BadgeTone; label: string; text: string } => {
  const rt = s.runtime;
  const inst = s.install;
  const installed = inst.agent_task && inst.watch_task;
  if (!rt.enabled) {
    return { tone: 'neutral', label: 'Desligado aqui', text: 'Os workers estão desligados neste processo (modo de teste): o laço do agente não roda.' };
  }
  if (rt.stale) {
    return { tone: 'bad', label: 'Laço travado', text: 'O laço do agente não dá uma volta há mais de 10 min. O vigia reinicia o servidor sozinho, se estiver instalado.' };
  }
  if (!rt.running) {
    return { tone: 'bad', label: 'Laço parado', text: 'O laço do agente não está rodando neste processo. Feche e abra o app de novo.' };
  }
  if (inst.paused) {
    return { tone: 'warn', label: 'Pausado por você', text: 'Quando este app fechar, o agente não volta sozinho até você tirar a pausa (comando abaixo).' };
  }
  if (rt.service && installed) {
    return { tone: 'good', label: 'Sempre ligado', text: 'O app roda em segundo plano, sobe sozinho quando você entra no Windows e volta se cair ou travar.' };
  }
  if (rt.service) {
    return { tone: 'warn', label: 'Sem as tarefas', text: 'O app roda em segundo plano, mas sem as tarefas do Agendador ele não volta sozinho depois de reiniciar o Windows.' };
  }
  if (installed) {
    return { tone: 'info', label: 'Aberto à mão', text: 'Este app foi aberto pelo iniciar.cmd. Quando você fechar a janela, o agente assume em segundo plano.' };
  }
  return { tone: 'warn', label: 'Só com o app aberto', text: 'O agente só trabalha enquanto o app está aberto. Para ficar ligado 24 horas, instale com o comando abaixo.' };
};

/** A lista "para ficar ligado 24 horas": tarefas, supervisor e energia. */
const checklist = (s: AgentStatus): CheckItem[] => {
  const inst = s.install;
  const items: CheckItem[] = [];
  if (inst.supported) {
    items.push({
      key: 'agent_task',
      state: inst.agent_task ? 'ok' : 'warn',
      text: inst.agent_task ? 'Tarefa "Offscreen Agente": sobe o app quando você entra no Windows.' : 'Sem a tarefa que sobe o app quando você entra no Windows.',
    });
    items.push({
      key: 'watch_task',
      state: inst.watch_task ? 'ok' : 'warn',
      text: inst.watch_task ? 'Tarefa "Offscreen Vigia": confere a cada 5 min e religa o que caiu.' : 'Sem o vigia que confere a cada 5 min e religa o que caiu.',
    });
    const sup = inst.supervisor;
    items.push({
      key: 'supervisor',
      state: sup.running ? 'ok' : inst.agent_task ? 'warn' : 'unknown',
      text: sup.running
        ? `Supervisor no ar${sup.started_at ? ` desde ${formatRelative(sup.started_at)}` : ''}${sup.restarts ? `, ${plural(sup.restarts, 'reinício', 'reinícios')} do servidor` : ''}.`
        : 'Supervisor parado.',
      detail: sup.message || undefined,
    });
  }
  if (s.power.supported) {
    for (const item of s.power.items) items.push({ key: item.key, state: item.state, text: item.text });
    if (s.power.on_ac === false) {
      items.push({ key: 'ac', state: 'warn', text: 'Na bateria agora: o Windows pode suspender, e o agente para junto. Na tomada, o agente segura.' });
    }
  }
  if (inst.error) items.push({ key: 'error', state: 'unknown', text: inst.error });
  return items;
};

const CHECK_ICONS: Record<CheckState, { icon: typeof CircleCheck; className: string; label: string }> = {
  ok: { icon: CircleCheck, className: 'text-emerald-300', label: 'ok' },
  warn: { icon: CircleAlert, className: 'text-amber-200', label: 'atenção' },
  unknown: { icon: CircleQuestionMark, className: 'text-muted', label: 'sem informação' },
};

const COUNT_LABELS: Record<string, [string, string]> = {
  job_terminou: ['tarefa terminou', 'tarefas terminaram'],
  app_subiu: ['subida do app', 'subidas do app'],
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
  if (e.kind === 'app_subiu') {
    const where = p.service ? 'em segundo plano' : 'aberto à mão';
    if (typeof p.down_minutes === 'number') {
      return `${where}, depois de ${formatMinutes(p.down_minutes)} ${p.gap_kind === 'suspenso' ? 'com o computador suspenso' : 'parado'}`;
    }
    return where;
  }
  if (e.kind === 'manha' && Array.isArray(p.lines)) return plural(p.lines.length, 'item', 'itens');
  return '';
};

const CommandLine: React.FC<{ label: string; command: string; ariaLabel: string }> = ({ label, command, ariaLabel }) => (
  <div className="flex flex-col gap-1">
    <span className="text-[13px] text-muted">{label}</span>
    <div className="flex items-center gap-2">
      <code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap rounded bg-raised px-2 py-1 font-mono text-[12px] text-fg">{command}</code>
      <CopyButton text={command} ariaLabel={ariaLabel} />
    </div>
  </div>
);

/** Agente sempre ligado (ADR 0006, fase 0): está no ar? há quanto tempo? o que falta para ficar ligado 24 horas? */
export const AgentStatusSection: React.FC = () => {
  const client = useQueryClient();
  const { toast } = useToast();
  const status = useQuery({ queryKey: AGENT_STATUS_KEY, queryFn: () => agentApi.status(), refetchInterval: 60_000, refetchOnWindowFocus: true });
  // "Conferir de novo" pula o cache do Agendador e do plano de energia (acabou de instalar, por exemplo).
  const refresh = useMutation({
    mutationFn: () => agentApi.status(true),
    onSuccess: (data) => client.setQueryData(AGENT_STATUS_KEY, data),
  });
  const save = useMutation({
    mutationFn: agentApi.updateSettings,
    onSuccess: (data) => client.setQueryData(AGENT_STATUS_KEY, data),
    onError: (err) => toast({ tone: 'bad', title: 'Não foi possível salvar', description: errorMessage(err) }),
  });
  const s = status.data;
  const head = s ? overall(s) : null;

  return (
    <Section
      title="Agente sempre ligado"
      icon={HeartPulse}
      description={head?.text ?? 'O app no ar 24 horas: sobe sozinho, volta se cair e o notebook não suspende na tomada.'}
      actions={
        <>
          {head ? <Badge tone={head.tone}>{head.label}</Badge> : null}
          <Button size="sm" variant="ghost" icon={RefreshCw} busy={refresh.isPending} onClick={() => refresh.mutate()}>
            Conferir de novo
          </Button>
        </>
      }
    >
      {status.isLoading ? <Skeleton className="h-32" /> : null}
      <ErrorBox error={status.error ?? refresh.error} title="Não foi possível ler o agente" onRetry={() => status.refetch()} />
      {s ? <AgentBody s={s} saving={save.isPending} onKeepAwake={(v) => save.mutate({ keep_awake: v })} /> : null}
    </Section>
  );
};

const AgentBody: React.FC<{ s: AgentStatus; saving: boolean; onKeepAwake: (v: boolean) => void }> = ({ s, saving, onKeepAwake }) => {
  const rt = s.runtime;
  const inst = s.install;
  const up = s.uptime;
  const items = checklist(s);
  const counts = Object.entries(s.events_today).filter(([kind]) => kind !== 'relogio');
  const installed = inst.agent_task && inst.watch_task;
  const events = s.recent_events.slice(0, 8);

  return (
    <>
      <div className="grid gap-4 md:grid-cols-2">
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] content-start gap-x-4 gap-y-2 text-sm">
          <dt className="text-muted">Última batida</dt>
          <dd className="text-fg">{s.heartbeat ? formatRelative(s.heartbeat) : 'ainda não bateu'}</dd>
          <dt className="text-muted">No ar</dt>
          <dd className="text-fg">
            {up.pct === null ? (
              'sem dados ainda'
            ) : (
              <>
                <span className="tabular-nums">{`${up.pct.toLocaleString('pt-BR', { maximumFractionDigits: 1 })}%`}</span>
                <span className="text-subtle">
                  {` · ${up.window_h >= 168 ? 'nos últimos 7 dias' : up.since ? `desde ${formatRelative(up.since)}` : ''}`}
                  {up.down_min ? ` · ${formatMinutes(up.down_min)} parado, ${plural(up.gaps, 'vez', 'vezes')}` : ' · sem paradas'}
                </span>
              </>
            )}
          </dd>
          <dt className="text-muted">Este processo</dt>
          <dd className="text-fg">
            {rt.service ? 'em segundo plano' : 'aberto à mão'}
            {rt.started_at ? <span className="text-subtle">{` · subiu ${formatRelative(rt.started_at)}, ${plural(rt.rounds, 'volta', 'voltas')} do laço`}</span> : null}
          </dd>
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
        <div className="flex flex-col gap-2">
          <h3 className="text-[13px] font-medium text-fg">Para ficar ligado 24 horas</h3>
          <ul className="flex flex-col gap-1.5 text-[13px]">
            {items.map((item) => {
              const icon = CHECK_ICONS[item.state];
              const Icon = icon.icon;
              return (
                <li key={item.key} className="flex items-start gap-2">
                  <Icon size={16} strokeWidth={2} className={`mt-px shrink-0 ${icon.className}`} aria-label={icon.label} role="img" />
                  <span className="min-w-0 text-fg">
                    {item.text}
                    {item.detail ? <span className="block text-subtle">{item.detail}</span> : null}
                  </span>
                </li>
              );
            })}
          </ul>
          <Checkbox
            className="mt-1"
            label="Na tomada, não deixar o Windows suspender por inatividade"
            description="Só enquanto o agente está no ar. Na bateria, quem decide é o Windows."
            checked={s.keep_awake}
            disabled={saving}
            onChange={onKeepAwake}
          />
        </div>
      </div>

      <div className="flex flex-col gap-3 border-t border-line pt-3">
        {!inst.supported ? (
          <p className="text-[13px] text-muted">O agente sempre ligado usa o Agendador de Tarefas do Windows. Em outro sistema, rode "python -m studio.supervisor run" no serviço de inicialização dele.</p>
        ) : !installed ? (
          <>
            <CommandLine label="Para instalar, cole no PowerShell (uma vez só):" command={inst.commands.install} ariaLabel="Copiar o comando que instala o agente sempre ligado" />
            <p className="text-[12px] text-subtle">
              Cria as duas tarefas, ajusta a energia na tomada (fechar a tampa não faz nada; sem suspender nem hibernar) e liga o agente. Os valores de energia de antes ficam guardados e voltam com -Remover. Para não mexer na energia, acrescente -SemEnergia.
            </p>
          </>
        ) : (
          <div className="grid gap-3 md:grid-cols-2">
            {inst.paused ? (
              <CommandLine label="Tirar a pausa:" command={inst.commands.start} ariaLabel="Copiar o comando que tira a pausa do agente" />
            ) : (
              <CommandLine label="Pausar (o app fecha e não volta sozinho):" command={inst.commands.stop} ariaLabel="Copiar o comando que pausa o agente" />
            )}
            <CommandLine label="Desinstalar (e devolver a energia como era):" command={inst.commands.remove} ariaLabel="Copiar o comando que desinstala o agente" />
          </div>
        )}
      </div>

      {s.gaps.length ? (
        <div className="flex flex-col gap-1 border-t border-line pt-3 text-[13px]">
          <h3 className="font-medium text-fg">Paradas recentes</h3>
          <ul className="flex flex-col gap-0.5">
            {s.gaps.slice(0, 5).map((gap) => (
              <li key={`${gap.start}-${gap.end}`} className="text-fg">
                {gap.kind === 'suspenso' ? 'Computador suspenso' : 'App fechado ou desligado'}
                <span className="text-subtle">{` · ${formatMinutes(gap.minutes)}, voltou ${formatRelative(gap.end)}`}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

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
