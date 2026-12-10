import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Flag, Rocket, Sparkles, X } from 'lucide-react';
import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { api, type Channel } from '../../api';
import { AGENT_GOALS_KEY, AGENT_KEY, AGENT_PROPOSALS_KEY, agentApi, type AgentGoal, type ChannelProposal } from '../../apiAgent';
import { Badge, type BadgeTone, Button, Empty, ErrorBox, Field, Input, Section, Skeleton, Spinner, Textarea, errorMessage, formatRelative, useToast } from '../../ui';

const STATUS_TONES: Record<ChannelProposal['status'], BadgeTone> = { gerando: 'info', pronta: 'warn', montada: 'good', recusada: 'neutral', falhou: 'bad' };
const GOAL_TONES: Record<AgentGoal['status'], BadgeTone> = { ativa: 'info', batida: 'good', pausada: 'warn', abandonada: 'neutral' };
const WEEKDAYS = ['seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom'];

const num = (v: number | null | undefined) => (v == null ? '—' : v.toLocaleString('pt-BR', { maximumFractionDigits: 1 }));
const date = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString('pt-BR') : '—');
const days = (d: number[]) => (d.length === 7 ? 'todo dia' : d.map((x) => WEEKDAYS[x] ?? x).join(', '));

const Block: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="flex flex-col gap-1">
    <h4 className="text-xs font-medium uppercase tracking-wide text-subtle">{title}</h4>
    <div className="text-[13px] text-muted">{children}</div>
  </div>
);

const ProposalCard: React.FC<{ p: ChannelProposal }> = ({ p }) => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const d = p.data;
  const [name, setName] = useState(d.nomes?.[0] ?? '');
  const [allIdeas, setAllIdeas] = useState(false);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: AGENT_PROPOSALS_KEY });
    qc.invalidateQueries({ queryKey: AGENT_GOALS_KEY });
    qc.invalidateQueries({ queryKey: AGENT_KEY });
    qc.invalidateQueries({ queryKey: ['channels'] });
  };
  const assemble = useMutation({
    mutationFn: () => agentApi.assembleProposal(p.id, name.trim()),
    onSuccess: (a) => {
      refresh();
      if (a.status === 'executada') toast({ tone: 'good', title: 'Canal montado no app', description: 'Agora crie o canal no YouTube com a sua conta e vincule em Canais.' });
      else toast({ tone: 'bad', title: 'O canal não foi montado', description: a.error ?? a.decision_note });
    },
    onError: (e) => toast({ tone: 'bad', title: 'O canal não foi montado', description: errorMessage(e) }),
  });
  const reject = useMutation({
    mutationFn: () => agentApi.rejectProposal(p.id),
    onSuccess: () => {
      refresh();
      toast({ title: 'Proposta recusada', description: 'O agente guarda a sua decisão para as próximas.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não deu para recusar', description: errorMessage(e) }),
  });
  const ideas = d.ideias ?? [];
  return (
    <li className="flex flex-col gap-3 rounded-lg border border-line p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={STATUS_TONES[p.status]}>{p.status_label}</Badge>
        <span className="font-display text-[15px] text-fg">{p.chosen_name || p.niche}</span>
        {p.chosen_name ? <span className="text-xs text-subtle">{p.niche}</span> : null}
        <span className="ml-auto text-xs text-subtle">{p.created_at ? formatRelative(p.created_at) : ''}</span>
      </div>
      {p.status === 'gerando' ? (
        <p className="flex items-center gap-2 text-sm text-muted">
          <Spinner /> O agente está montando a proposta (uma chamada ao Claude).
        </p>
      ) : null}
      {p.status === 'falhou' ? <p className="text-sm text-red-300">{p.error}</p> : null}
      {p.status === 'recusada' && p.reason ? <p className="text-sm text-muted">Recusada: {p.reason}</p> : null}
      {p.status === 'montada' && p.channel_id ? (
        <p className="text-sm text-muted">
          Montado no app. Falta você criar o canal no YouTube e vincular em <Link className="text-accent hover:underline" to="/canais">Canais</Link>; as pendências estão em Hoje.
        </p>
      ) : null}
      {p.status === 'pronta' ? (
        <>
          {!d.referencias?.length && p.evidence.aviso ? <p className="text-xs text-amber-200">Atenção: {p.evidence.aviso}.</p> : null}
          {d.por_que_agora ? <p className="text-sm text-fg">{d.por_que_agora}</p> : null}
          <div className="grid gap-3 sm:grid-cols-2">
            <Block title="Público e promessa">
              <p>{d.publico}</p>
              <p className="mt-1 text-fg">{d.promessa}</p>
            </Block>
            <Block title="Persona">{d.persona}</Block>
            <Block title="Formato e ritmo">
              {d.formato === 'long' ? 'Longos' : 'Shorts'} · {d.cadencia} · estoque mínimo {d.estoque_minimo}
              {d.estilo_id ? ` · estilo ${d.estilo_id}` : ''}
              {d.horarios?.length ? <p>Horários: {d.horarios.map((h) => `${days(h.dias)} às ${h.hora}`).join('; ')}</p> : null}
            </Block>
            <Block title="Meta de 90 dias">
              {d.meta ? (
                <>
                  {num(d.meta.alvo)} {d.meta.tipo}; aos 60 dias, pelo menos {num(d.meta.piso)}. {d.meta.descricao}
                </>
              ) : null}
            </Block>
          </div>
          {d.referencias?.length ? (
            <Block title="Canais para modelar (do radar)">
              <ul className="flex flex-col gap-1">
                {d.referencias.map((r) => (
                  <li key={r.id}>
                    {r.url ? (
                      <a className="text-accent hover:underline" href={r.url} target="_blank" rel="noreferrer">
                        {r.nome}
                      </a>
                    ) : (
                      r.nome
                    )}{' '}
                    ({num(r.views_por_mes)} views/mês): {r.o_que_modelar}
                  </li>
                ))}
              </ul>
            </Block>
          ) : null}
          <Block title={`Ideias (${ideas.length})`}>
            <ol className="flex list-decimal flex-col gap-0.5 pl-5">
              {(allIdeas ? ideas : ideas.slice(0, 8)).map((i, n) => (
                <li key={n}>
                  <span className="text-fg">{i.titulo}</span> <span className="text-xs text-subtle">nota {num(i.nota)}</span>
                </li>
              ))}
            </ol>
            {ideas.length > 8 ? (
              <button type="button" className="mt-1 text-xs text-accent hover:underline" onClick={() => setAllIdeas((v) => !v)}>
                {allIdeas ? 'Mostrar menos' : `Ver as ${ideas.length}`}
              </button>
            ) : null}
          </Block>
          {d.plano_90_dias?.length ? (
            <Block title="Plano de 90 dias">
              <ul className="flex flex-col gap-1">
                {d.plano_90_dias.map((s, n) => (
                  <li key={n}>
                    <span className="text-fg">{s.periodo}:</span> {s.objetivo}
                    {s.acoes.length ? ` (${s.acoes.join('; ')})` : ''}
                  </li>
                ))}
              </ul>
            </Block>
          ) : null}
          <div className="grid gap-3 sm:grid-cols-2">
            {d.dinheiro?.length ? (
              <Block title="Caminhos de dinheiro">
                <ul className="flex flex-col gap-1">
                  {d.dinheiro.map((m, n) => (
                    <li key={n}>
                      <span className="text-fg">{m.caminho}:</span> {m.como} {m.quando ? `(${m.quando})` : ''}
                    </li>
                  ))}
                </ul>
              </Block>
            ) : null}
            {d.riscos?.length ? (
              <Block title="Riscos">
                <ul className="flex list-disc flex-col gap-0.5 pl-5">
                  {d.riscos.map((r, n) => (
                    <li key={n}>{r}</li>
                  ))}
                </ul>
              </Block>
            ) : null}
          </div>
          <div className="flex flex-col gap-2 rounded-lg border border-line p-3">
            <Field label="Nome do canal" hint="Escolha uma das opções do agente ou escreva outro.">
              <Input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
            </Field>
            <div className="flex flex-wrap gap-1.5">
              {(d.nomes ?? []).map((n) => (
                <button
                  key={n}
                  type="button"
                  onClick={() => setName(n)}
                  className={`rounded-full border px-2.5 py-1 text-xs ${n === name ? 'border-accent text-fg' : 'border-line text-muted hover:text-fg'}`}
                >
                  {n}
                </button>
              ))}
            </div>
            <p className="text-xs text-subtle">
              Montar cria no app o canal, as ideias (as melhores já aprovadas), a série inicial com o piloto desligado, a meta e as pendências. A conta no YouTube quem cria é você; nada é publicado.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button icon={Rocket} busy={assemble.isPending} disabled={name.trim().length < 2} onClick={() => assemble.mutate()}>
                Montar o canal
              </Button>
              <Button variant="ghost" icon={X} busy={reject.isPending} onClick={() => reject.mutate()}>
                Recusar
              </Button>
            </div>
          </div>
        </>
      ) : null}
    </li>
  );
};

const AskProposal: React.FC = () => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [niche, setNiche] = useState('');
  const [note, setNote] = useState('');
  const suggestions = useQuery({ queryKey: [...AGENT_PROPOSALS_KEY, 'sugestoes'], queryFn: agentApi.proposalSuggestions, staleTime: 5 * 60_000 });
  const start = useMutation({
    mutationFn: () => agentApi.startProposal(niche.trim(), note.trim()),
    onSuccess: (p) => {
      setNiche('');
      setNote('');
      qc.invalidateQueries({ queryKey: AGENT_PROPOSALS_KEY });
      toast({ tone: 'good', title: p.status === 'gerando' ? 'O agente está montando a proposta' : 'Já existe proposta para esse nicho', description: 'Ela aparece aqui quando ficar pronta.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não deu para pedir a proposta', description: errorMessage(e) }),
  });
  return (
    <Section title="Pedir a proposta de um canal" icon={Sparkles} description="Diga o nicho. O agente junta o que o radar sabe e monta a proposta completa para você decidir.">
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (niche.trim().length >= 2) start.mutate();
        }}
      >
        <Field label="Nicho">
          <Input value={niche} maxLength={200} placeholder="Ex.: curiosidades do espaço" onChange={(e) => setNiche(e.target.value)} />
        </Field>
        {suggestions.data?.length ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-xs text-subtle">Do radar (com canais para modelar):</span>
            {suggestions.data.map((sg) => (
              <button
                key={sg.name}
                type="button"
                onClick={() => setNiche(sg.name)}
                className="rounded-full border border-line px-2.5 py-1 text-xs text-muted hover:text-fg"
                title={`${sg.channels} canal(is) para modelar; mediana ${num(sg.median)} views`}
              >
                {sg.name}
              </button>
            ))}
          </div>
        ) : null}
        <Field label="O que você tem em mente (opcional)">
          <Textarea value={note} rows={2} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
        </Field>
        <div>
          <Button type="submit" icon={Sparkles} busy={start.isPending} disabled={niche.trim().length < 2}>
            Pedir proposta
          </Button>
        </div>
      </form>
    </Section>
  );
};

const Goals: React.FC = () => {
  const goals = useQuery({ queryKey: AGENT_GOALS_KEY, queryFn: agentApi.goals, refetchInterval: 60_000 });
  const channels = useQuery({ queryKey: ['channels'], queryFn: () => api.get<Channel[]>('/api/channels') });
  const names = new Map((channels.data ?? []).map((c) => [c.id, c.name]));
  const list = (goals.data ?? []).filter((g) => g.status !== 'abandonada');
  return (
    <Section
      title="Metas dos canais"
      icon={Flag}
      description="Medidas toda manhã pelos números dos vídeos. Aos 60 dias (ou 30 vídeos), abaixo do piso, o agente propõe pausar, pivotar ou continuar, sempre com a sua aprovação."
    >
      {goals.isLoading ? <Skeleton className="h-16" /> : null}
      <ErrorBox error={goals.error} title="Não foi possível ler as metas" onRetry={() => goals.refetch()} />
      {goals.data && !list.length ? <p className="text-sm text-muted">Nenhuma meta ainda. Canal montado pelo agente já sai com uma; para os outros, ele propõe.</p> : null}
      {list.length ? (
        <ul className="flex flex-col divide-y divide-line rounded-lg border border-line">
          {list.map((g) => (
            <li key={g.id} className="flex flex-col gap-1.5 px-3 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={GOAL_TONES[g.status]}>{g.status_label}</Badge>
                <span className="text-sm text-fg">{names.get(g.channel_id) ?? g.channel_id}</span>
                <span className="text-xs text-muted">
                  {num(g.current)} de {num(g.target)} {g.kind_label} · piso {num(g.floor)} · {g.videos} vídeo(s)
                </span>
                <span className="ml-auto text-xs text-subtle">checagem {date(g.checkpoint_at)} · prazo {date(g.deadline)}</span>
              </div>
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-line" aria-hidden="true">
                <div className="h-full rounded-full bg-accent" style={{ width: `${Math.min(100, Math.round((g.progress ?? 0) * 100))}%` }} />
              </div>
              {g.description || g.note ? <p className="text-xs text-muted">{[g.description, g.note].filter(Boolean).join(' · ')}</p> : null}
            </li>
          ))}
        </ul>
      ) : null}
    </Section>
  );
};

/** Canais novos (ADR 0006, fase 4): pedir proposta, decidir as prontas e acompanhar as metas. */
export const NewChannels: React.FC = () => {
  const proposals = useQuery({
    queryKey: AGENT_PROPOSALS_KEY,
    queryFn: agentApi.proposals,
    refetchInterval: (q) => (q.state.data?.some((p) => p.status === 'gerando') ? 4000 : 60_000),
  });
  const list = proposals.data ?? [];
  return (
    <div className="flex flex-col gap-6">
      <AskProposal />
      <Section title="Propostas" icon={Check}>
        {proposals.isLoading ? <Skeleton className="h-24" /> : null}
        <ErrorBox error={proposals.error} title="Não foi possível ler as propostas" onRetry={() => proposals.refetch()} />
        {proposals.data && !list.length ? (
          <Empty title="Nenhuma proposta ainda">Peça acima, ou na conversa ("crie um canal novo: ..."). Com o radar rodando, o agente também propõe quando acha um nicho bom.</Empty>
        ) : null}
        {list.length ? (
          <ul className="flex flex-col gap-3">
            {list.map((p) => (
              <ProposalCard key={p.id} p={p} />
            ))}
          </ul>
        ) : null}
      </Section>
      <Goals />
    </div>
  );
};
