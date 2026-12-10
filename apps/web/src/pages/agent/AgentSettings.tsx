import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Gauge, ListChecks, Send, ShieldCheck } from 'lucide-react';
import React, { useEffect, useState } from 'react';
import {
  AGENT_AUTONOMY_KEY,
  AGENT_CATALOG_KEY,
  AGENT_KEY,
  AGENT_SETTINGS_KEY,
  agentApi,
  type AgentMode,
  type AgentSettingsInfo,
  type AgentSettingsValues,
  type AutonomyOverview,
  type ChannelAutonomy,
  type PublishFormat,
  type PublishRule,
} from '../../apiAgent';
import { Badge, Button, Checkbox, Empty, ErrorBox, Field, FieldGroup, Input, Section, Select, Skeleton, errorMessage, useToast } from '../../ui';

const ORDER: AgentMode[] = ['livre', 'avisar', 'aprovar', 'desligado'];
const LEVEL_LABELS = ['livre', 'faz e avisa', 'pede aprovação'];

type Draft = Pick<AgentSettingsValues, 'cycles_per_day' | 'projects_per_day' | 'paid_usd_per_day' | 'youtube_quota_share' | 'explore_share'>;

const draftOf = (s: AgentSettingsValues): Record<keyof Draft, string> => ({
  cycles_per_day: String(s.cycles_per_day),
  projects_per_day: String(s.projects_per_day),
  paid_usd_per_day: String(s.paid_usd_per_day),
  youtube_quota_share: String(Math.round(s.youtube_quota_share * 100)),
  explore_share: String(Math.round(s.explore_share * 100)),
});

const Budget: React.FC<{ info: AgentSettingsInfo }> = ({ info }) => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [draft, setDraft] = useState(() => draftOf(info.settings));
  useEffect(() => setDraft(draftOf(info.settings)), [info.settings]);
  const save = useMutation({
    mutationFn: (changes: Partial<AgentSettingsValues>) => agentApi.saveSettings(changes),
    onSuccess: (out) => {
      qc.setQueryData(AGENT_SETTINGS_KEY, out);
      qc.invalidateQueries({ queryKey: AGENT_KEY });
      toast({ tone: 'good', title: 'Ajustes salvos' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Ajustes não salvos', description: errorMessage(e) }),
  });
  const num = (v: string) => Number(v.replace(',', '.'));
  const submit = () =>
    save.mutate({
      cycles_per_day: num(draft.cycles_per_day),
      projects_per_day: num(draft.projects_per_day),
      paid_usd_per_day: num(draft.paid_usd_per_day),
      youtube_quota_share: num(draft.youtube_quota_share) / 100,
      explore_share: num(draft.explore_share) / 100,
    });
  const field = (key: keyof Draft, label: string, hint: string) => (
    <Field label={label} hint={hint}>
      <Input inputMode="decimal" value={draft[key]} onChange={(e) => setDraft((d) => ({ ...d, [key]: e.target.value }))} />
    </Field>
  );
  return (
    <Section title="Ligado e orçamento" icon={Gauge} description="O cérebro divide o plano do Claude com a produção: os tetos seguram o uso.">
      <div className="flex flex-col gap-4">
        <Checkbox
          label="Agente ligado"
          description="Desligado, ele não pensa sozinho nem cria ações por regra. A conversa continua funcionando."
          checked={info.settings.active}
          disabled={save.isPending}
          onChange={(active) => save.mutate({ active })}
        />
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {field('cycles_per_day', 'Ciclos do cérebro por dia', 'Cada ciclo chama o Claude de 1 a 4 vezes.')}
          {field('projects_per_day', 'Projetos novos por dia', 'Acima disso, ele pede a sua aprovação.')}
          {field('paid_usd_per_day', 'Teto em provedores pagos (US$ por dia)', '0 = só provedores grátis.')}
          {field('youtube_quota_share', 'Cota do YouTube que ele pode usar (%)', 'Acima disso, pede antes de gastar.')}
          {field('explore_share', 'Produção para testar coisas novas (%)', 'O resto repete o que já funcionou.')}
        </div>
        <div>
          <Button variant="primary" size="sm" busy={save.isPending} onClick={submit}>
            Salvar orçamento
          </Button>
        </div>
      </div>
    </Section>
  );
};

const Autonomy: React.FC<{ info: AgentSettingsInfo }> = ({ info }) => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const setMode = useMutation({
    mutationFn: ({ category, mode }: { category: string; mode: AgentMode | null }) => agentApi.setMode(category, mode),
    onSuccess: (out) => {
      qc.setQueryData(AGENT_SETTINGS_KEY, out);
      qc.invalidateQueries({ queryKey: AGENT_KEY });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Autonomia não mudou', description: errorMessage(e) }),
  });
  return (
    <Section
      title="Autonomia por categoria"
      icon={ShieldCheck}
      description="O que ele faz sem perguntar. Publicar, responder comentários, estratégia, canais novos, produtos, dinheiro e pedir mais autonomia sempre pedem a sua aprovação; a publicação automática é por canal, logo abaixo."
    >
      <ul className="flex flex-col divide-y divide-line rounded-lg border border-line">
        {info.categories.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center gap-3 px-3 py-2.5">
            <span className="min-w-0 flex-1 text-sm text-fg">{c.label}</span>
            {c.floor ? <Badge tone="neutral">sempre com aprovação</Badge> : null}
            <Select
              aria-label={`Autonomia: ${c.label}`}
              className="w-56"
              value={c.mode}
              disabled={setMode.isPending}
              onChange={(e) => setMode.mutate({ category: c.id, mode: (e.target.value || null) as AgentMode | null })}
            >
              <option value="">Padrão (pelo nível da ação)</option>
              {ORDER.map((m) => (
                <option key={m} value={m} disabled={Boolean(c.floor) && ORDER.indexOf(m) < ORDER.indexOf(c.floor as AgentMode)}>
                  {info.modes[m]}
                </option>
              ))}
            </Select>
          </li>
        ))}
      </ul>
    </Section>
  );
};

type RuleChanges = Partial<Pick<PublishRule, 'ligada' | 'formatos' | 'por_dia' | 'aceitar_avisos'>>;

const ChannelRule: React.FC<{
  c: ChannelAutonomy;
  info: AutonomyOverview;
  busy: boolean;
  onChange: (changes: RuleChanges) => void;
  onRevert: (category: string) => void;
}> = ({ c, info, busy, onChange, onRevert }) => {
  const r = c.regra;
  const [perDay, setPerDay] = useState(String(r.por_dia));
  useEffect(() => setPerDay(String(r.por_dia)), [r.por_dia]);
  const formats = Object.entries(info.formatos) as [PublishFormat, string][];
  const toggleFormat = (f: PublishFormat, on: boolean) => {
    const next = on ? [...r.formatos, f] : r.formatos.filter((x) => x !== f);
    if (next.length) onChange({ formatos: next });
  };
  const commitPerDay = () => {
    const n = Math.round(Number(perDay));
    if (Number.isFinite(n) && n !== r.por_dia) onChange({ por_dia: n });
  };
  const status = r.pausada ? (
    <Badge tone="warn">pausada</Badge>
  ) : r.ligada ? (
    <Badge tone="good">ligada</Badge>
  ) : (
    <Badge tone="neutral">desligada</Badge>
  );
  return (
    <li className="flex flex-col gap-3 rounded-lg border border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-fg">{c.channel_name}</span>
        {status}
        {c.canal_pausado ? <Badge tone="neutral">canal pausado</Badge> : null}
        {r.ligada && !r.pausada ? (
          <span className="ml-auto text-xs text-subtle">
            {c.hoje} de {r.por_dia} hoje
          </span>
        ) : null}
      </div>
      <Checkbox
        label="Agendar sozinho o que passar na regra"
        description={
          r.ligada && r.desde
            ? `Ligada em ${new Date(r.desde).toLocaleDateString('pt-BR')}${r.origem ? ` (${r.origem})` : ''}.`
            : 'Desligada: todo agendamento deste canal espera você.'
        }
        checked={r.ligada}
        disabled={busy}
        onChange={(ligada) => onChange({ ligada })}
      />
      {r.pausada ? (
        <div className="flex flex-wrap items-center gap-2">
          <p className="min-w-0 flex-1 text-xs text-amber-300">Pausada: {r.pausada}</p>
          <Button size="sm" busy={busy} onClick={() => onChange({ ligada: true })}>
            Ligar de novo
          </Button>
        </div>
      ) : null}
      <div className="flex flex-wrap items-start gap-6">
        <FieldGroup legend="Formatos" hint="Pelo menos um.">
          <div className="flex gap-4">
            {formats.map(([f, label]) => (
              <Checkbox key={f} label={label} checked={r.formatos.includes(f)} disabled={busy} onChange={(on) => toggleFormat(f, on)} />
            ))}
          </div>
        </FieldGroup>
        <Field label="Por dia, sozinho" hint={`De 1 a ${info.por_dia_max}.`} className="w-36">
          <Input inputMode="numeric" value={perDay} disabled={busy} onChange={(e) => setPerDay(e.target.value)} onBlur={commitPerDay} />
        </Field>
      </div>
      <Checkbox
        label="Aceitar avisos da conferência"
        description="Nunca com erro, nem com vídeo parecido com um recente do canal."
        checked={r.aceitar_avisos}
        disabled={busy}
        onChange={(aceitar_avisos) => onChange({ aceitar_avisos })}
      />
      <p className="text-xs text-subtle">
        {c.agendar_seguidas
          ? `Você aprovou ${c.agendar_seguidas} agendamento(s) seguido(s) deste canal sem mudar nada. Com ${info.limiares.agendar}, o agente pede para ligar.`
          : `Com ${info.limiares.agendar} agendamentos seguidos aprovados sem mudança, o agente pede para ligar.`}
      </p>
      {c.liberado.length ? (
        <div className="flex flex-col gap-1.5">
          <span className="text-xs text-subtle">Liberado só neste canal:</span>
          <ul className="flex flex-wrap gap-2">
            {c.liberado.map((l) => (
              <li key={l.categoria} className="flex items-center gap-2 rounded-md border border-line px-2 py-1 text-xs text-fg">
                {l.label}: {l.modo_label}
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => onRevert(l.categoria)}>
                  Voltar ao geral
                </Button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </li>
  );
};

const PublishRules: React.FC = () => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const data = useQuery({ queryKey: AGENT_AUTONOMY_KEY, queryFn: agentApi.autonomy });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: AGENT_AUTONOMY_KEY });
    qc.invalidateQueries({ queryKey: AGENT_SETTINGS_KEY });
  };
  const save = useMutation({
    mutationFn: ({ channelId, changes }: { channelId: string; changes: RuleChanges }) => agentApi.setPublishRule(channelId, changes),
    onSuccess: (out) => {
      qc.setQueryData(AGENT_AUTONOMY_KEY, out);
      qc.invalidateQueries({ queryKey: AGENT_KEY });
    },
    onError: (e) => toast({ tone: 'bad', title: 'A regra não mudou', description: errorMessage(e) }),
  });
  const revert = useMutation({
    mutationFn: ({ channelId, category }: { channelId: string; category: string }) => agentApi.setMode(category, null, channelId),
    onSuccess: refresh,
    onError: (e) => toast({ tone: 'bad', title: 'Não voltou ao geral', description: errorMessage(e) }),
  });
  const busy = save.isPending || revert.isPending;
  return (
    <Section
      title="Publicação automática por canal"
      icon={Send}
      description="Desligada em todos os canais até você ligar (ou aprovar o pedido do agente). Ligada, ele agenda sozinho, no próximo horário livre do canal, só o vídeo com a conferência do vídeo final feita e limpa, no formato liberado e dentro do limite do dia. O resto continua esperando você, com o motivo, e toda manhã ele confere de novo (o que passou do limite do dia sai no dia seguinte). Vídeo que você recusou agendar sempre espera você. Um envio que falha pausa a regra."
    >
      {data.isLoading ? <Skeleton className="h-24" /> : null}
      <ErrorBox error={data.error} title="Não foi possível ler a autonomia por canal" onRetry={() => data.refetch()} />
      {data.data && !data.data.canais.length ? <Empty title="Nenhum canal ainda">Cadastre um canal em Canais.</Empty> : null}
      {data.data ? (
        <ul className="flex flex-col gap-3">
          {data.data.canais.map((c) => (
            <ChannelRule
              key={c.channel_id}
              c={c}
              info={data.data}
              busy={busy}
              onChange={(changes) => save.mutate({ channelId: c.channel_id, changes })}
              onRevert={(category) => revert.mutate({ channelId: c.channel_id, category })}
            />
          ))}
        </ul>
      ) : null}
    </Section>
  );
};

const Catalog: React.FC = () => {
  const catalog = useQuery({ queryKey: AGENT_CATALOG_KEY, queryFn: agentApi.catalog, staleTime: 5 * 60_000 });
  return (
    <Section title="O que ele sabe fazer" icon={ListChecks} description="O cérebro só age por estas ações. Criar conta, digitar senha ou cartão, pagar e comprar anúncio não existem aqui.">
      {catalog.isLoading ? <Skeleton className="h-24" /> : null}
      <ErrorBox error={catalog.error} title="Não foi possível ler o catálogo" onRetry={() => catalog.refetch()} />
      <ul className="grid gap-2 sm:grid-cols-2">
        {(catalog.data ?? []).map((a) => (
          <li key={a.name} className="rounded-lg border border-line px-3 py-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm text-fg">{a.label}</span>
              <Badge tone={a.read ? 'neutral' : a.level === 2 ? 'warn' : a.level === 1 ? 'info' : 'good'}>{a.read ? 'leitura' : LEVEL_LABELS[a.level]}</Badge>
            </div>
            <p className="mt-0.5 text-[13px] text-muted">{a.description}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
};

/** Autonomia, orçamento e o catálogo de ações do agente. */
export const AgentSettings: React.FC = () => {
  const info = useQuery({ queryKey: AGENT_SETTINGS_KEY, queryFn: agentApi.settings });
  return (
    <div className="flex flex-col gap-6">
      {info.isLoading ? <Skeleton className="h-40" /> : null}
      <ErrorBox error={info.error} title="Não foi possível ler os ajustes do agente" onRetry={() => info.refetch()} />
      {info.data ? (
        <>
          <Budget info={info.data} />
          <Autonomy info={info.data} />
        </>
      ) : null}
      <PublishRules />
      <Catalog />
    </div>
  );
};
