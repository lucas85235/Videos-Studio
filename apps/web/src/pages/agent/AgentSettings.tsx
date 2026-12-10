import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Gauge, ListChecks, ShieldCheck } from 'lucide-react';
import React, { useEffect, useState } from 'react';
import {
  AGENT_CATALOG_KEY,
  AGENT_KEY,
  AGENT_SETTINGS_KEY,
  agentApi,
  type AgentMode,
  type AgentSettingsInfo,
  type AgentSettingsValues,
} from '../../apiAgent';
import { Badge, Button, Checkbox, ErrorBox, Field, Input, Section, Select, Skeleton, errorMessage, useToast } from '../../ui';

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
      description="O que ele faz sem perguntar. Publicar, responder comentários, estratégia, canais novos, produtos e dinheiro sempre pedem a sua aprovação."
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
      <Catalog />
    </div>
  );
};
