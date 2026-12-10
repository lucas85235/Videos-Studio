import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { MessageSquare, Send } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { AGENT_KEY, AGENT_MESSAGES_KEY, agentApi, type AgentMessage, type AgentThinking } from '../../apiAgent';
import { Button, Empty, ErrorBox, Skeleton, Spinner, Textarea, errorMessage, formatRelative, useToast } from '../../ui';

const SUGGESTIONS = [
  'O que você planeja para hoje?',
  'Como estão os números dos canais?',
  'Quais canais estão abaixo do estoque?',
  'Lembre: nunca use a palavra "insano" nos títulos.',
];

const Bubble: React.FC<{ m: AgentMessage }> = ({ m }) => {
  const mine = m.role === 'voce';
  return (
    <li className={`flex ${mine ? 'justify-end' : 'justify-start'}`}>
      <div
        className={`max-w-[85%] rounded-xl border px-3.5 py-2.5 text-sm leading-relaxed ${
          mine ? 'border-accent/40 bg-accent/10 text-fg' : 'border-line bg-raised/60 text-fg'
        }`}
      >
        <p className="whitespace-pre-wrap break-words">{m.text}</p>
        <p className="mt-1.5 text-xs text-subtle">
          {mine ? 'Você' : m.refs.pergunta ? 'Agente, pergunta' : m.refs.aviso ? 'Agente, aviso' : 'Agente'}
          {m.created_at ? ` · ${formatRelative(m.created_at)}` : ''}
          {m.refs.actions?.length ? ` · ${m.refs.actions.length} ${m.refs.actions.length === 1 ? 'ação' : 'ações'} no diário` : ''}
        </p>
      </div>
    </li>
  );
};

/** A conversa com o agente: a sua mensagem dispara um ciclo; a resposta entra aqui quando ele termina. */
export const Conversation: React.FC<{ thinking: AgentThinking | null }> = ({ thinking }) => {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [text, setText] = useState('');
  const listRef = useRef<HTMLDivElement>(null);
  const messages = useQuery({
    queryKey: AGENT_MESSAGES_KEY,
    queryFn: () => agentApi.messages(80),
    refetchInterval: thinking ? 3000 : 30_000,
  });
  const send = useMutation({
    mutationFn: (value: string) => agentApi.send(value),
    onSuccess: () => {
      setText('');
      qc.invalidateQueries({ queryKey: AGENT_KEY });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Mensagem não enviada', description: errorMessage(e) }),
  });
  const count = messages.data?.length ?? 0;
  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [count, thinking?.job_id]);

  const submit = () => {
    const value = text.trim();
    if (value && !send.isPending) send.mutate(value);
  };

  return (
    <div className="flex flex-col gap-3">
      <div ref={listRef} className="max-h-[60vh] min-h-[240px] overflow-y-auto rounded-xl border border-line bg-canvas/40 p-3">
        {messages.isLoading ? <Skeleton className="h-32" /> : null}
        <ErrorBox error={messages.error} title="Não foi possível ler a conversa" onRetry={() => messages.refetch()} />
        {messages.data && !messages.data.length ? (
          <Empty icon={MessageSquare} title="Converse com o agente">
            Peça um plano, uma pesquisa de nicho ou ideias para um canal, pergunte dos números ou ensine o que você prefere.
          </Empty>
        ) : null}
        <ul className="flex flex-col gap-2.5" aria-live="polite">
          {(messages.data ?? []).map((m) => (
            <Bubble key={m.id} m={m} />
          ))}
          {thinking ? (
            <li className="flex items-center gap-2 text-sm text-muted">
              <Spinner /> {thinking.message && thinking.message !== 'Na fila' ? thinking.message : 'Pensando…'}
            </li>
          ) : null}
        </ul>
      </div>
      <div className="flex flex-wrap gap-2">
        {SUGGESTIONS.map((s) => (
          <button
            key={s}
            type="button"
            onClick={() => setText(s)}
            className="rounded-full border border-line px-3 py-1 text-xs text-muted transition-colors hover:border-line-strong hover:text-fg"
          >
            {s}
          </button>
        ))}
      </div>
      <form
        className="flex items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <Textarea
          aria-label="Mensagem para o agente"
          rows={2}
          value={text}
          maxLength={4000}
          placeholder="Escreva para o agente (Ctrl+Enter envia)"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              submit();
            }
          }}
          className="min-h-[64px] flex-1"
        />
        <Button type="submit" variant="primary" icon={Send} busy={send.isPending} disabled={!text.trim()}>
          Enviar
        </Button>
      </form>
    </div>
  );
};
