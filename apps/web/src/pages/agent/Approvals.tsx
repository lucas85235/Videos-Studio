import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, CheckCircle2, Pencil, X } from 'lucide-react';
import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { AGENT_ACTIONS_KEY, AGENT_KEY, agentApi, type AgentAction } from '../../apiAgent';
import { Badge, Button, Card, Empty, ErrorBox, Input, Skeleton, Textarea, errorMessage, formatRelative, useToast } from '../../ui';

/** Valor de argumento em texto (lista vira itens separados por vírgula). */
const show = (v: unknown): string => {
  if (v === null || v === undefined) return '';
  if (Array.isArray(v)) return v.map(String).join(', ');
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
};

/** O texto editado de volta ao tipo do valor original. */
const parse = (original: unknown, text: string): unknown => {
  if (Array.isArray(original)) return text.split(',').map((s) => s.trim()).filter(Boolean);
  if (typeof original === 'number') {
    const n = Number(text.replace(',', '.'));
    return Number.isFinite(n) ? n : original;
  }
  if (typeof original === 'boolean') return text === 'true';
  return text;
};

export const ArgsList: React.FC<{ args: Record<string, unknown> }> = ({ args }) => {
  // Campo vazio (opcional não usado) não ajuda a decidir: fica de fora.
  const entries = Object.entries(args).filter(([, v]) => v !== null && v !== undefined && v !== '' && !(Array.isArray(v) && !v.length));
  if (!entries.length) return null;
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-3 gap-y-1 text-[13px]">
      {entries.map(([k, v]) => (
        <React.Fragment key={k}>
          <dt className="text-subtle">{k}</dt>
          <dd className="min-w-0 break-words text-fg">{show(v)}</dd>
        </React.Fragment>
      ))}
    </dl>
  );
};

const ApprovalCard: React.FC<{ a: AgentAction }> = ({ a }) => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [editing, setEditing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const refresh = () => qc.invalidateQueries({ queryKey: AGENT_KEY });
  const approve = useMutation({
    mutationFn: (args: Record<string, unknown> | null) => agentApi.approve(a.id, { args, reason }),
    onSuccess: (out) => {
      refresh();
      toast(
        out.status === 'executada'
          ? { tone: 'good', title: 'Feito', description: String(out.result.texto ?? out.label) }
          : { tone: 'bad', title: 'Aprovada, mas não deu', description: out.error ?? '' },
      );
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível aprovar', description: errorMessage(e) }),
  });
  const reject = useMutation({
    mutationFn: () => agentApi.reject(a.id, reason),
    onSuccess: () => {
      refresh();
      toast({ title: 'Recusada', description: 'O agente guarda o motivo para aprender com ele.' });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível recusar', description: errorMessage(e) }),
  });
  const startEdit = () => {
    setDraft(Object.fromEntries(Object.entries(a.args).map(([k, v]) => [k, show(v)])));
    setEditing(true);
  };
  const edited = () => Object.fromEntries(Object.entries(a.args).map(([k, v]) => [k, parse(v, draft[k] ?? show(v))]));
  const busy = approve.isPending || reject.isPending;

  return (
    <Card className="flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold text-fg">{a.label}</h3>
        <Badge tone="info">{a.category_label}</Badge>
        {a.origin === 'regra' ? <Badge tone="neutral">regra</Badge> : null}
        <span className="ml-auto text-xs text-subtle">{a.created_at ? formatRelative(a.created_at) : ''}</span>
      </div>
      {a.subject ? <p className="text-sm text-fg">{a.subject}</p> : null}
      {a.kind === 'montar_canal' ? (
        <Link className="text-xs text-accent hover:underline" to="/agente?aba=canais">
          Ver a proposta completa e escolher o nome em Canais novos
        </Link>
      ) : null}
      {a.kind === 'revisar_canal' ? (
        <p className="text-xs text-subtle">Em Editar, troque a decisão para pivotar (com o novo_nicho) ou continuar (mais 30 dias).</p>
      ) : null}
      {a.kind === 'liberar_autonomia' ? (
        <p className="text-xs text-subtle">
          {a.args.categoria === 'publicacao'
            ? 'Em Editar: formatos (short, long), por_dia (1 a 10) e aceitar_avisos (true ou false). '
            : ''}
          Você desfaz em Agente → Ajustes quando quiser.
        </p>
      ) : null}
      {a.reason ? <p className="text-sm text-muted">{a.reason}</p> : null}
      {a.decision_note && a.decision_note !== 'espera a sua aprovação' ? <p className="text-xs text-amber-300">{a.decision_note}</p> : null}
      {editing ? (
        <div className="flex flex-col gap-2">
          {Object.entries(a.args).map(([k, v]) => {
            const long = typeof v === 'string' && v.length > 60;
            const props = {
              'aria-label': k,
              value: draft[k] ?? '',
              onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setDraft((d) => ({ ...d, [k]: e.target.value })),
            };
            return (
              <label key={k} className="flex flex-col gap-1 text-[13px] text-subtle">
                {k}
                {long ? <Textarea rows={3} {...props} /> : <Input {...props} />}
              </label>
            );
          })}
        </div>
      ) : (
        <ArgsList args={a.args} />
      )}
      {rejecting || editing ? (
        <Input
          aria-label="Motivo (opcional)"
          placeholder={rejecting ? 'Por que não? (ajuda o agente a aprender)' : 'O que você mudou e por quê (opcional)'}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      ) : null}
      <div className="flex flex-wrap gap-2">
        {editing ? (
          <>
            <Button variant="primary" size="sm" icon={Check} busy={approve.isPending} disabled={busy} onClick={() => approve.mutate(edited())}>
              Aprovar com as mudanças
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setEditing(false)} disabled={busy}>
              Cancelar
            </Button>
          </>
        ) : rejecting ? (
          <>
            <Button variant="danger" size="sm" icon={X} busy={reject.isPending} disabled={busy} onClick={() => reject.mutate()}>
              Recusar
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setRejecting(false)} disabled={busy}>
              Cancelar
            </Button>
          </>
        ) : (
          <>
            <Button variant="primary" size="sm" icon={Check} busy={approve.isPending} disabled={busy} onClick={() => approve.mutate(null)}>
              Aprovar
            </Button>
            {Object.keys(a.args).length ? (
              <Button variant="secondary" size="sm" icon={Pencil} disabled={busy} onClick={startEdit}>
                Editar
              </Button>
            ) : null}
            <Button variant="ghost" size="sm" icon={X} disabled={busy} onClick={() => setRejecting(true)}>
              Recusar
            </Button>
          </>
        )}
      </div>
    </Card>
  );
};

/** A fila de aprovação: o que é público, mexe com dinheiro ou estratégia, ou passou de um teto, espera você aqui. */
export const Approvals: React.FC = () => {
  const list = useQuery({
    queryKey: [...AGENT_ACTIONS_KEY, 'proposta'],
    queryFn: () => agentApi.actions({ status: 'proposta', limit: 100 }),
    refetchInterval: 20_000,
  });
  return (
    <div className="flex flex-col gap-3">
      {list.isLoading ? <Skeleton className="h-28" /> : null}
      <ErrorBox error={list.error} title="Não foi possível ler a fila de aprovação" onRetry={() => list.refetch()} />
      {list.data && !list.data.length ? (
        <Empty icon={CheckCircle2} title="Nada esperando você">
          Publicar, responder comentários, mudar a estratégia e o que passar dos tetos do dia aparecem aqui para você aprovar, editar ou recusar.
        </Empty>
      ) : null}
      {(list.data ?? []).map((a) => (
        <ApprovalCard key={a.id} a={a} />
      ))}
    </div>
  );
};
