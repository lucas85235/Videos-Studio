/* "Peça uma mudança no roteiro": a IA reescreve só o que foi pedido e já grava (uma versão nova). O Desfazer volta à de
 * antes. */
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { CircleCheck, Info, Undo2, Wand2, X } from 'lucide-react';
import React, { useId, useState } from 'react';
import { api, type EditProposal, type ProjectDetail } from '../../api';
import { editorApi } from '../../apiEditor';
import { Button, ErrorBox, IconButton, Spinner, Textarea } from '../../ui';

/** Pedido pronto, num botão (ex.: encurtar um roteiro que passou do tempo). */
export type ScriptIdea = { label: string; instruction: string; strong?: boolean };

const IDEAS: ScriptIdea[] = [
  { label: 'Gancho mais forte', instruction: 'Deixe a primeira frase mais forte e curta, sem inventar nada.' },
  { label: 'Linguagem mais simples', instruction: 'Deixe a linguagem mais simples e direta, sem perder os fatos.' },
];

type Done = { summary: string; before: number; version: number | null };

export const ScriptAsk: React.FC<{
  detail: ProjectDetail;
  lang: string;
  /** Por que não dá para pedir agora (alteração não salva, trabalho em andamento). */
  blocked: string | null;
  ideas?: ScriptIdea[];
}> = ({ detail, lang, blocked, ideas = [] }) => {
  const client = useQueryClient();
  const projectId = detail.doc.id;
  const id = useId();
  const [text, setText] = useState('');
  const [done, setDone] = useState<Done | null>(null);
  const reload = () => client.invalidateQueries({ queryKey: ['project', projectId] });
  const ask = useMutation({
    mutationFn: async (instruction: string): Promise<Done> => {
      const proposal = await api.post<EditProposal>(`/api/projects/${projectId}/edit/propose`, {
        instruction: `Mude só o texto da narração (update_segment_text), no idioma ${lang}. ${instruction}`,
        scope_scene_ids: null,
        lang,
      });
      const ops = proposal.ops.filter((op) => (op as { op?: string }).op === 'update_segment_text');
      if (!ops.length) return { summary: proposal.summary || 'Não achei o que mudar com esse pedido.', before: proposal.base_version, version: null };
      const saved = await api.post<{ version: number }>(`/api/projects/${projectId}/edit/apply`, { ops, summary: proposal.summary || instruction, rebuild: false });
      return { summary: proposal.summary || 'Roteiro mudado.', before: proposal.base_version, version: saved.version };
    },
    onSuccess: async (result) => {
      setText('');
      await reload();
      setDone(result);
    },
  });
  const undo = useMutation({
    mutationFn: () => editorApi.checkout(projectId, done!.before),
    onSuccess: async () => {
      await reload();
      setDone(null);
    },
  });
  const send = (instruction: string) => {
    if (!instruction.trim() || ask.isPending || blocked) return;
    setDone(null);
    ask.mutate(instruction.trim());
  };
  const all = [...ideas, ...IDEAS];
  return (
    <div className="flex flex-col gap-2">
      {ask.isPending ? (
        <div role="status" className="flex items-center gap-2 rounded-xl border border-line-strong bg-canvas px-3 py-2.5 text-[13px] text-fg">
          <Spinner className="text-accent" />
          Reescrevendo… leva uns 20 segundos.
        </div>
      ) : (
        <>
          <label htmlFor={id} className="sr-only">
            Peça uma mudança no roteiro
          </label>
          <div className="flex items-end gap-2 rounded-xl border border-line-strong bg-canvas p-1.5 focus-within:border-accent">
            <Wand2 size={16} aria-hidden="true" className="mb-2 ml-1.5 shrink-0 text-accent" />
            <Textarea
              id={id}
              rows={1}
              value={text}
              maxLength={2000}
              placeholder="Peça uma mudança no roteiro. Ex.: conte primeiro o que aconteceu no fim"
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  send(text);
                }
              }}
              className="field-sizing-content max-h-32 min-h-9 flex-1 resize-none border-0 bg-transparent px-1 py-1.5 focus:ring-0!"
            />
            <Button variant="secondary" disabled={text.trim().length < 3 || Boolean(blocked)} title={blocked ?? undefined} onClick={() => send(text)}>
              Fazer
            </Button>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {all.map((idea) => (
              <button
                key={idea.label}
                type="button"
                disabled={Boolean(blocked)}
                title={blocked ?? undefined}
                onClick={() => send(idea.instruction)}
                className={`rounded-md border px-2 py-0.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
                  idea.strong ? 'border-amber-300/45 bg-amber-300/10 text-amber-100 hover:border-amber-300/70' : 'border-line bg-raised text-muted hover:border-line-strong hover:text-fg'
                }`}
              >
                {idea.label}
              </button>
            ))}
            {blocked ? <span className="text-xs text-subtle">{blocked}</span> : null}
          </div>
        </>
      )}
      {done ? (
        <div role="status" className="flex items-start gap-2 rounded-lg border border-line-strong bg-raised p-2.5 text-[13px]">
          {done.version !== null ? <CircleCheck size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-emerald-300" /> : <Info size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-sky-300" />}
          <span className="min-w-0 flex-1 text-fg">{done.summary}</span>
          {done.version !== null && detail.project.current_version === done.version ? (
            <Button size="sm" icon={Undo2} busy={undo.isPending} onClick={() => undo.mutate()}>
              Desfazer
            </Button>
          ) : null}
          <IconButton size="sm" label="Fechar" icon={X} onClick={() => setDone(null)} />
        </div>
      ) : null}
      <ErrorBox
        error={ask.error ?? undo.error}
        title={ask.error ? 'O pedido não deu certo' : 'Não deu para desfazer'}
        onClose={() => {
          ask.reset();
          undo.reset();
        }}
      />
    </div>
  );
};
