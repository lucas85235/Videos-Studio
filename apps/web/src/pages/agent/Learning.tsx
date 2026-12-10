import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Brain, Check, Compass, GraduationCap, Plus, RotateCcw, Target, ThumbsUp, X } from 'lucide-react';
import React, { useState } from 'react';
import { api, type Channel } from '../../api';
import {
  AGENT_KEY,
  AGENT_LEARNING_KEY,
  AGENT_MEMORY_KEY,
  AGENT_SETTINGS_KEY,
  agentApi,
  type AgentMemory,
  type AgentPredictionRow,
} from '../../apiAgent';
import { Badge, type BadgeTone, Button, Empty, ErrorBox, Field, Input, Section, Skeleton, errorMessage, formatRelative, useToast } from '../../ui';

const VERDICT_TONES: Record<NonNullable<AgentPredictionRow['verdict']>, BadgeTone> = {
  dentro: 'good',
  acima: 'info',
  abaixo: 'warn',
  sem_dado: 'neutral',
};

const ORIGINS: Record<AgentMemory['origin'], string> = { voce: 'você ensinou', reflexao: 'tirada das suas decisões', agente: 'nota do agente' };

const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`);
const num = (v: number | null | undefined) => (v == null ? '—' : v.toLocaleString('pt-BR', { maximumFractionDigits: 2 }));

const useChannelNames = () => {
  const channels = useQuery({ queryKey: ['channels'], queryFn: () => api.get<Channel[]>('/api/channels') });
  const names = new Map((channels.data ?? []).map((c) => [c.id, c.name]));
  return (id: string | null | undefined) => (id ? (names.get(id) ?? id) : 'todos os canais');
};

const scopeName = (scope: string, channelName: (id: string) => string) =>
  scope.startsWith('canal:') ? channelName(scope.slice(6)) : 'todos os canais';

/** O placar: quanto as previsões do agente acertaram e para que lado ele erra. */
const Scoreboard: React.FC = () => {
  const learning = useQuery({ queryKey: AGENT_LEARNING_KEY, queryFn: agentApi.learning, refetchInterval: 60_000 });
  const d = learning.data;
  const cal = d?.calibration;
  return (
    <Section
      title="Placar das previsões"
      icon={Target}
      description="Antes de criar ou agendar um vídeo, o agente prevê uma faixa de views. Ela é conferida 72 horas (Short) ou 7 dias (longo) depois de ir ao ar, quando a coleta de métricas lê os números."
    >
      {learning.isLoading ? <Skeleton className="h-24" /> : null}
      <ErrorBox error={learning.error} title="Não foi possível ler o placar" onRetry={() => learning.refetch()} />
      {cal ? (
        <>
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-lg border border-line p-3">
              <dt className="text-xs text-subtle">Dentro da faixa</dt>
              <dd className="font-display text-xl text-fg">{pct(cal.share)}</dd>
            </div>
            <div className="rounded-lg border border-line p-3">
              <dt className="text-xs text-subtle">Previsões conferidas</dt>
              <dd className="font-display text-xl text-fg">{cal.n}</dd>
            </div>
            <div className="rounded-lg border border-line p-3">
              <dt className="text-xs text-subtle">Real ÷ previsto</dt>
              <dd className="font-display text-xl text-fg">{cal.bias == null ? '—' : `${num(cal.bias)}×`}</dd>
            </div>
            <div className="rounded-lg border border-line p-3">
              <dt className="text-xs text-subtle" title="Correlação de Spearman entre a nota da ideia e as views do vídeo">
                Nota da ideia × views
              </dt>
              <dd className="font-display text-xl text-fg">{cal.idea_rho == null ? '—' : num(cal.idea_rho)}</dd>
            </div>
          </dl>
          <p className="text-[13px] text-muted">{d.hint.charAt(0).toUpperCase() + d.hint.slice(1)}.</p>
        </>
      ) : null}
      {d && d.predictions.length ? (
        <ul className="flex flex-col divide-y divide-line rounded-lg border border-line">
          {d.predictions.slice(0, 12).map((p) => (
            <li key={p.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
              <Badge tone={p.verdict ? VERDICT_TONES[p.verdict] : 'neutral'}>{p.verdict_label}</Badge>
              <span className="min-w-0 flex-1 truncate text-fg">{p.title || 'Vídeo ainda sem projeto'}</span>
              <span className="text-xs text-muted">
                {p.metric}: {num(p.low)} a {num(p.high)} (meio {num(p.mid)})
                {p.actual != null ? ` · real ${num(p.actual)}` : ` · confere em ${p.horizon_h} h no ar`}
              </span>
            </li>
          ))}
        </ul>
      ) : d ? (
        <p className="text-sm text-muted">Nenhuma previsão ainda. Elas aparecem quando o agente cria ou agenda vídeos.</p>
      ) : null}
    </Section>
  );
};

const MemoryRow: React.FC<{ m: AgentMemory; channelName: (id: string) => string }> = ({ m, channelName }) => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const set = useMutation({
    mutationFn: (status: 'ativa' | 'descartada') => agentApi.setMemoryStatus(m.id, status, status === 'descartada' ? 'você pediu para esquecer' : 'você confirmou'),
    onSuccess: (_, status) => {
      qc.invalidateQueries({ queryKey: AGENT_MEMORY_KEY });
      toast({ tone: 'good', title: status === 'ativa' ? 'Vale a partir de agora' : 'Esquecida' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não deu para mudar a memória', description: errorMessage(e) }),
  });
  return (
    <li className="flex flex-col gap-1 px-3 py-2.5">
      <div className="flex flex-wrap items-start gap-2">
        <span className="min-w-0 flex-1 text-sm text-fg">{m.text}</span>
        {m.status === 'candidata' ? (
          <Button size="sm" variant="secondary" icon={Check} busy={set.isPending && set.variables === 'ativa'} onClick={() => set.mutate('ativa')}>
            Confirmar
          </Button>
        ) : null}
        <Button size="sm" variant="ghost" icon={X} busy={set.isPending && set.variables === 'descartada'} onClick={() => set.mutate('descartada')}>
          Esquecer
        </Button>
      </div>
      <p className="text-xs text-subtle">
        {m.kind_label} · {scopeName(m.scope, channelName)} · {ORIGINS[m.origin]}
        {m.status === 'candidata' ? ` · ${m.signals} de 3 sinais` : ''}
        {m.uses ? ` · usada em ${m.uses} ${m.uses === 1 ? 'ciclo' : 'ciclos'}` : ''}
        {m.created_at ? ` · ${formatRelative(m.created_at)}` : ''}
      </p>
      {m.evidence ? <p className="text-xs text-muted">{m.evidence}</p> : null}
    </li>
  );
};

/** A memória do agente: o que ele segue (preferências suas, estratégia, fatos) e o que ainda está juntando sinal. */
const MemoryPanel: React.FC = () => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const channelName = useChannelNames();
  const [text, setText] = useState('');
  const memories = useQuery({ queryKey: AGENT_MEMORY_KEY, queryFn: agentApi.memory, refetchInterval: 60_000 });
  const teach = useMutation({
    mutationFn: () => agentApi.teach(text.trim()),
    onSuccess: () => {
      setText('');
      qc.invalidateQueries({ queryKey: AGENT_MEMORY_KEY });
      toast({ tone: 'good', title: 'Anotado', description: 'Vale para o agente e para os próximos roteiros.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não deu para anotar', description: errorMessage(e) }),
  });
  const all = memories.data ?? [];
  const active = all.filter((m) => m.status === 'ativa');
  const candidates = all.filter((m) => m.status === 'candidata');
  const old = all.filter((m) => m.status === 'vencida' || m.status === 'descartada');
  return (
    <Section
      title="Memória"
      icon={Brain}
      description="O que o agente segue. Uma preferência tirada das suas decisões passa a valer com 3 sinais (ou quando você confirma). O que você ensina vale na hora e entra nos próximos roteiros."
    >
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim().length >= 3) teach.mutate();
        }}
      >
        <Field label="Ensinar algo ao agente" className="min-w-[16rem] flex-1">
          <Input value={text} maxLength={1000} placeholder='Ex.: "Nunca use a palavra insano nos títulos"' onChange={(e) => setText(e.target.value)} />
        </Field>
        <Button type="submit" icon={Plus} busy={teach.isPending} disabled={text.trim().length < 3}>
          Ensinar
        </Button>
      </form>
      {memories.isLoading ? <Skeleton className="h-20" /> : null}
      <ErrorBox error={memories.error} title="Não foi possível ler a memória" onRetry={() => memories.refetch()} />
      {memories.data && !active.length && !candidates.length ? (
        <Empty title="Nada guardado ainda">Ensine aqui ou na conversa ("lembre: ..."). As suas aprovações e recusas também viram preferências com o tempo.</Empty>
      ) : null}
      {active.length ? (
        <div className="flex flex-col gap-1.5">
          <h3 className="text-xs font-medium uppercase tracking-wide text-subtle">Valendo</h3>
          <ul className="flex flex-col divide-y divide-line rounded-lg border border-line">
            {active.map((m) => (
              <MemoryRow key={m.id} m={m} channelName={channelName} />
            ))}
          </ul>
        </div>
      ) : null}
      {candidates.length ? (
        <div className="flex flex-col gap-1.5">
          <h3 className="text-xs font-medium uppercase tracking-wide text-subtle">Juntando sinal</h3>
          <ul className="flex flex-col divide-y divide-line rounded-lg border border-line">
            {candidates.map((m) => (
              <MemoryRow key={m.id} m={m} channelName={channelName} />
            ))}
          </ul>
        </div>
      ) : null}
      {old.length ? (
        <details className="text-sm">
          <summary className="cursor-pointer text-muted">
            {old.length} {old.length === 1 ? 'memória antiga' : 'memórias antigas'} (vencidas ou esquecidas)
          </summary>
          <ul className="mt-2 flex flex-col gap-1">
            {old.map((m) => (
              <li key={m.id} className="text-[13px] text-subtle">
                <span className="line-through">{m.text}</span>
                {m.reason ? ` · ${m.reason}` : ''}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </Section>
  );
};

/** Lições aplicadas com a revisão vencida (60 dias): manter ou retirar dos próximos roteiros. */
const LessonsDue: React.FC = () => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const learning = useQuery({ queryKey: AGENT_LEARNING_KEY, queryFn: agentApi.learning, refetchInterval: 60_000 });
  const review = useMutation({
    mutationFn: ({ id, keep }: { id: string; keep: boolean }) => agentApi.reviewLesson(id, keep, keep ? 'você manteve' : 'você retirou'),
    onSuccess: (_, v) => {
      qc.invalidateQueries({ queryKey: AGENT_LEARNING_KEY });
      qc.invalidateQueries({ queryKey: ['analytics-lessons'] });
      toast({ tone: 'good', title: v.keep ? 'Lição mantida' : 'Lição retirada', description: v.keep ? 'Ela é revista de novo em 60 dias.' : 'Ela não entra mais nos próximos roteiros.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não deu para revisar a lição', description: errorMessage(e) }),
  });
  const due = learning.data?.lessons_due ?? [];
  return (
    <Section
      title="Lições para revisar"
      icon={RotateCcw}
      description="Toda lição aplicada é revista 60 dias depois. Na retro da semana o agente decide sozinho as que vieram dos números dele; você pode decidir antes."
    >
      {learning.data && !due.length ? <p className="text-sm text-muted">Nenhuma lição com a revisão vencida.</p> : null}
      {due.length ? (
        <ul className="flex flex-col divide-y divide-line rounded-lg border border-line">
          {due.map((l) => (
            <li key={l.id} className="flex flex-wrap items-start gap-2 px-3 py-2.5">
              <div className="min-w-0 flex-1">
                <p className="text-sm text-fg">{l.texto}</p>
                {l.evidencia ? <p className="text-xs text-muted">{l.evidencia}</p> : null}
              </div>
              <Button size="sm" variant="secondary" icon={Check} busy={review.isPending && review.variables?.id === l.id && review.variables.keep} onClick={() => review.mutate({ id: l.id, keep: true })}>
                Manter
              </Button>
              <Button size="sm" variant="ghost" icon={X} busy={review.isPending && review.variables?.id === l.id && !review.variables.keep} onClick={() => review.mutate({ id: l.id, keep: false })}>
                Retirar
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
    </Section>
  );
};

/** As suas decisões sobre o que o agente propôs, por categoria e canal. */
const Signals: React.FC = () => {
  const channelName = useChannelNames();
  const learning = useQuery({ queryKey: AGENT_LEARNING_KEY, queryFn: agentApi.learning, refetchInterval: 60_000 });
  const settings = useQuery({ queryKey: AGENT_SETTINGS_KEY, queryFn: agentApi.settings });
  const labels = new Map((settings.data?.categories ?? []).map((c) => [c.id, c.label]));
  const rows = learning.data?.feedback ?? [];
  const explore = learning.data?.explore;
  return (
    <Section title="Os seus sinais" icon={ThumbsUp} description="Nos últimos 60 dias: o que você aprovou como veio, editou antes de aprovar ou recusou.">
      {learning.data && !rows.length ? <p className="text-sm text-muted">Você ainda não decidiu nenhuma proposta do agente.</p> : null}
      {rows.length ? (
        <div className="overflow-x-auto rounded-lg border border-line">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-subtle">
              <tr>
                <th className="px-3 py-2 font-medium">Categoria</th>
                <th className="px-3 py-2 font-medium">Canal</th>
                <th className="px-3 py-2 text-right font-medium">Aprovou</th>
                <th className="px-3 py-2 text-right font-medium">Editou</th>
                <th className="px-3 py-2 text-right font-medium">Recusou</th>
                <th className="px-3 py-2 text-right font-medium">Aprovadas como vieram</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((r) => (
                <tr key={`${r.category}-${r.channel_id ?? ''}`}>
                  <td className="px-3 py-2 text-fg">{labels.get(r.category) ?? r.category}</td>
                  <td className="px-3 py-2 text-muted">{channelName(r.channel_id)}</td>
                  <td className="px-3 py-2 text-right">{r.aprovou}</td>
                  <td className="px-3 py-2 text-right">{r.editou}</td>
                  <td className="px-3 py-2 text-right">{r.recusou}</td>
                  <td className="px-3 py-2 text-right">{pct(r.clean_rate)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {explore ? (
        <p className="flex items-start gap-2 text-[13px] text-muted">
          <Compass size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
          {explore.projetos
            ? `${explore.exploracao} de ${explore.projetos} projetos novos dos últimos 7 dias testaram algo novo (${pct(explore.share)}; meta ${pct(explore.target)}).`
            : `Nenhum projeto novo do agente nos últimos 7 dias. A meta é que ${pct(explore.target)} deles testem algo novo.`}
        </p>
      ) : null}
    </Section>
  );
};

/** O que o agente aprendeu (ADR 0006, fase 2). */
export const Learning: React.FC = () => {
  const qc = useQueryClient();
  return (
    <div className="flex flex-col gap-6">
      <p className="flex items-start gap-2 text-[13px] text-muted">
        <GraduationCap size={16} aria-hidden="true" className="mt-0.5 shrink-0" />
        Toda manhã o agente confere as previsões que venceram, relê as suas decisões e marca as lições para revisar. Na segunda-feira ele faz a retro da semana e, no dia 1, a do mês.
        <button type="button" className="ml-auto shrink-0 text-xs text-accent hover:underline" onClick={() => qc.invalidateQueries({ queryKey: AGENT_KEY })}>
          Atualizar
        </button>
      </p>
      <Scoreboard />
      <MemoryPanel />
      <LessonsDue />
      <Signals />
    </div>
  );
};
