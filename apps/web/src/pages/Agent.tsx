import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, BrainCircuit, CheckCircle2, GraduationCap, MessageSquare, Package, Rocket, SlidersHorizontal } from 'lucide-react';
import React from 'react';
import { useSearchParams } from 'react-router-dom';
import { AGENT_KEY, AGENT_STATUS_KEY, agentApi, type AgentStatus } from '../apiAgent';
import { Badge, type BadgeTone, Button, Page, PageHeader, Tabs, errorMessage, tabPanelProps, useToast } from '../ui';
import { AgentSettings } from './agent/AgentSettings';
import { Approvals } from './agent/Approvals';
import { Conversation } from './agent/Conversation';
import { Journal } from './agent/Journal';
import { Learning } from './agent/Learning';
import { NewChannels } from './agent/NewChannels';
import { Products } from './agent/Products';

const TABS = ['conversa', 'aprovacoes', 'diario', 'aprendizado', 'canais', 'produtos', 'ajustes'] as const;
type Tab = (typeof TABS)[number];

const headBadge = (s: AgentStatus | undefined): { tone: BadgeTone; label: string } | null => {
  if (!s) return null;
  if (s.brain.thinking) return { tone: 'info', label: 'Pensando…' };
  if (!s.brain.active) return { tone: 'neutral', label: 'Desligado' };
  if (!s.runtime.enabled || !s.runtime.running || s.runtime.stale) return { tone: 'warn', label: 'Laço parado' };
  return { tone: 'good', label: 'Ligado' };
};

/** Página do agente (ADR 0006): conversa, fila de aprovação, diário, aprendizado, canais novos, produtos e ajustes. */
export const AgentPage: React.FC = () => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [params, setParams] = useSearchParams();
  const tab: Tab = (TABS as readonly string[]).includes(params.get('aba') ?? '') ? (params.get('aba') as Tab) : 'conversa';
  const status = useQuery({
    queryKey: AGENT_STATUS_KEY,
    queryFn: agentApi.status,
    refetchInterval: (q) => (q.state.data?.brain.thinking ? 3000 : 20_000),
  });
  const s = status.data;
  const pending = s?.brain.pending_approvals ?? 0;
  const think = useMutation({
    mutationFn: () => agentApi.think('livre'),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: AGENT_KEY });
      toast({ tone: 'good', title: 'O agente vai pensar agora', description: 'A resposta aparece na conversa quando ele terminar.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'O agente não vai pensar agora', description: errorMessage(e) }),
  });
  const badge = headBadge(s);
  const setTab = (id: string) => setParams(id === 'conversa' ? {} : { aba: id }, { replace: true });

  return (
    <Page>
      <PageHeader
        title="Agente"
        description="Pesquisa, ideias, produção, Shorts e publicação dos seus canais. Ele faz o que você liberou e pede aprovação para o resto."
        meta={
          s ? (
            <span className="text-xs text-subtle">
              {s.brain.cycles_today} de {s.brain.cycles_per_day} ciclos hoje
            </span>
          ) : null
        }
        actions={
          <div className="flex items-center gap-2">
            {badge ? <Badge tone={badge.tone}>{badge.label}</Badge> : null}
            <Button
              variant="secondary"
              icon={BrainCircuit}
              busy={think.isPending}
              disabled={Boolean(s?.brain.thinking) || s?.brain.active === false}
              onClick={() => think.mutate()}
            >
              Pensar agora
            </Button>
          </div>
        }
      />
      <Tabs
        idPrefix="agente"
        ariaLabel="Partes do agente"
        active={tab}
        onChange={setTab}
        className="mb-4"
        tabs={[
          { id: 'conversa', label: 'Conversa', icon: MessageSquare },
          { id: 'aprovacoes', label: 'Aprovações', icon: CheckCircle2, badge: pending ? <Badge tone="warn">{pending}</Badge> : undefined },
          { id: 'diario', label: 'Diário', icon: BookOpen },
          { id: 'aprendizado', label: 'Aprendizado', icon: GraduationCap },
          { id: 'canais', label: 'Canais novos', icon: Rocket },
          { id: 'produtos', label: 'Produtos', icon: Package },
          { id: 'ajustes', label: 'Ajustes', icon: SlidersHorizontal },
        ]}
      />
      <div {...tabPanelProps(tab, 'agente')}>
        {tab === 'conversa' ? (
          <>
            {pending ? (
              <button
                type="button"
                onClick={() => setTab('aprovacoes')}
                className="mb-3 w-full rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-left text-sm text-amber-200 hover:bg-amber-500/15"
              >
                {pending === 1 ? '1 ação está esperando a sua aprovação.' : `${pending} ações estão esperando a sua aprovação.`} Abrir a fila.
              </button>
            ) : null}
            <Conversation thinking={s?.brain.thinking ?? null} />
          </>
        ) : null}
        {tab === 'aprovacoes' ? <Approvals /> : null}
        {tab === 'diario' ? <Journal /> : null}
        {tab === 'aprendizado' ? <Learning /> : null}
        {tab === 'canais' ? <NewChannels /> : null}
        {tab === 'produtos' ? <Products /> : null}
        {tab === 'ajustes' ? <AgentSettings /> : null}
      </div>
    </Page>
  );
};
