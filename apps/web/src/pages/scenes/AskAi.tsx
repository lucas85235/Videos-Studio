/* "Peça à IA": a caixa em que o usuário escreve o que quer mudar nas cenas, e o "Ajustar tudo" (o mesmo trabalho, sem
 * pedido). O trabalho grava uma versão só; o resultado fica na tela com o Desfazer até ser fechado. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CircleCheck, Info, Sparkles, TriangleAlert, Undo2, Wand2, X } from 'lucide-react';
import React, { useId, useState } from 'react';
import { api, type Job, type ProjectDetail } from '../../api';
import { type EditorView, editorApi, type SceneAiResult } from '../../apiEditor';
import { Button, ErrorBox, IconButton, ProgressBar, Spinner, Textarea } from '../../ui';
import { createKeyedStore, useKeyedStore } from '../project/core/drafts';
import { docJobRunning, isActive } from '../project/core/model';

/** O que está digitado e os resultados já fechados, por projeto (sobrevive à troca de aba). */
const drafts = createKeyedStore<string>();
const closed = createKeyedStore<true>();

const BUSY = 'Espere o trabalho em andamento terminar.';
/** Resultado mais velho que isto não volta a aparecer sozinho ao abrir a tela. */
const FRESH_MS = 20 * 60_000;

const askJob = (detail: ProjectDetail) => detail.jobs.find((j) => j.kind === 'scene_ai');

/** O pedido em andamento (o do servidor, que o SSE mantém vivo), ou null. */
export const useAskRunning = (detail: ProjectDetail): Job | null => {
  const job = askJob(detail);
  const live = useQuery({
    queryKey: ['job', job?.id ?? ''],
    queryFn: () => api.get<Job>(`/api/jobs/${job!.id}`),
    initialData: job,
    enabled: Boolean(job && isActive(job)),
    refetchInterval: 4000,
  });
  const now = live.data ?? job;
  return now && isActive(now) ? now : null;
};

export const useAsk = (detail: ProjectDetail) => {
  const client = useQueryClient();
  const projectId = detail.doc.id;
  const start = useMutation({
    mutationFn: (body: { instruction?: string; scene_ids?: string[]; fix?: boolean }) => editorApi.ask(projectId, body),
    onSuccess: () => client.invalidateQueries({ queryKey: ['project', projectId] }),
  });
  const running = useAskRunning(detail);
  const blocked = running || start.isPending ? null : docJobRunning(detail) ? BUSY : null;
  return { start, running, blocked, busy: Boolean(running) || start.isPending };
};

/** Andamento do pedido, com o Cancelar. */
export const AskProgress: React.FC<{ job: Job }> = ({ job }) => {
  const client = useQueryClient();
  const cancel = useMutation({
    mutationFn: () => api.post(`/api/jobs/${job.id}/cancel`),
    onSuccess: () => client.invalidateQueries({ queryKey: ['project', job.project_id] }),
  });
  const queued = job.status === 'queued';
  return (
    <div className="flex flex-col gap-1.5" role="status">
      <div className="flex items-center gap-2 text-[13px]">
        <Spinner className="text-accent" />
        <span className="min-w-0 flex-1 truncate text-fg">{queued ? 'Na fila…' : job.message || 'Trabalhando…'}</span>
        <span className="tabular-nums text-muted">{queued ? '' : `${Math.round(job.progress * 100)}%`}</span>
        <Button size="sm" variant="ghost" icon={X} busy={cancel.isPending} onClick={() => cancel.mutate()}>
          Cancelar
        </Button>
      </div>
      <ProgressBar value={job.progress} indeterminate={queued || job.progress <= 0} label="Andamento do pedido" />
    </div>
  );
};

/** O que o último pedido fez, com o Desfazer. */
export const AskResult: React.FC<{ detail: ProjectDetail }> = ({ detail }) => {
  const client = useQueryClient();
  const projectId = detail.doc.id;
  const job = askJob(detail);
  const gone = useKeyedStore(closed, projectId);
  const result = job?.status === 'done' ? (job.result as SceneAiResult | null) : null;
  const undo = useMutation({
    mutationFn: () => editorApi.checkout(projectId, result!.before),
    onSuccess: async () => {
      closed.set(projectId, job!.id, true);
      await Promise.all([client.invalidateQueries({ queryKey: ['project', projectId] }), client.invalidateQueries({ queryKey: ['editor', projectId] })]);
    },
  });
  if (!job || isActive(job) || gone[job.id]) return null;
  const finished = Date.parse(job.finished_at ?? '');
  if (Number.isNaN(finished) || Date.now() - finished > FRESH_MS) return null;
  if (job.status === 'canceled') return null;
  const close = <IconButton size="sm" label="Fechar" icon={X} onClick={() => closed.set(projectId, job.id, true)} />;
  if (job.status === 'failed')
    return (
      <div role="alert" className="flex items-start gap-2 rounded-lg border border-red-400/40 bg-red-400/10 p-2.5 text-[13px]">
        <TriangleAlert size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-red-300" />
        <span className="min-w-0 flex-1 text-red-100">{job.error || 'O pedido não deu certo. Tente de novo.'}</span>
        {close}
      </div>
    );
  if (!result) return null;
  const changed = result.version !== null;
  // Depois de outra mudança, voltar à versão de antes desfaria as duas.
  const current = detail.project.current_version === result.version;
  const Icon = changed ? CircleCheck : Info;
  return (
    <div role="status" className="flex flex-col gap-1 rounded-lg border border-line-strong bg-raised p-2.5 text-[13px]">
      <div className="flex items-start gap-2">
        <Icon size={16} aria-hidden="true" className={`mt-0.5 shrink-0 ${changed ? 'text-emerald-300' : 'text-sky-300'}`} />
        <span className="min-w-0 flex-1 text-fg">{result.summary}</span>
        {changed && current ? (
          <Button size="sm" icon={Undo2} busy={undo.isPending} onClick={() => undo.mutate()}>
            Desfazer
          </Button>
        ) : null}
        {close}
      </div>
      {result.notes.length ? (
        <details className="pl-6 text-xs text-muted">
          <summary className="w-fit cursor-pointer rounded-sm hover:text-fg">
            {result.notes.length === 1 ? '1 observação' : `${result.notes.length} observações`}
          </summary>
          <ul className="m-0 mt-1 flex list-disc flex-col gap-0.5 pl-4">
            {result.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </details>
      ) : null}
      <ErrorBox error={undo.error} title="Não deu para desfazer" onClose={() => undo.reset()} />
    </div>
  );
};

/** Quantas cenas ainda não mostram o assunto, e o botão que arruma todas. Some quando não falta nada. */
export const GapBar: React.FC<{ detail: ProjectDetail; view: EditorView; compact?: boolean }> = ({ detail, view, compact = false }) => {
  const { start, blocked, busy } = useAsk(detail);
  const gaps = view.scenes.filter((s) => s.gap).length;
  if (!gaps || busy) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-amber-300/35 bg-amber-300/10 px-3 py-2.5">
      {compact ? null : <TriangleAlert size={18} aria-hidden="true" className="shrink-0 text-amber-200" />}
      <div className={`min-w-0 flex-1 ${compact ? 'basis-full' : 'basis-60'}`}>
        <p className="text-sm font-medium text-fg">
          {gaps === 1 ? '1 cena ainda não mostra o assunto do vídeo' : `${gaps} de ${view.scenes.length} cenas ainda não mostram o assunto do vídeo`}
        </p>
        <p className="text-[13px] text-muted">O app acha imagens e vídeos e preenche sozinho (2 a 5 min). Dá para desfazer.</p>
      </div>
      <Button variant="primary" icon={Sparkles} busy={start.isPending} disabled={Boolean(blocked)} title={blocked ?? undefined} onClick={() => start.mutate({ fix: true })}>
        Ajustar tudo
      </Button>
      <ErrorBox error={start.error} title="Não deu para começar" onClose={() => start.reset()} className="basis-full" />
    </div>
  );
};

const isGame = (detail: ProjectDetail) => detail.doc.art?.genre === 'games';

/** Pedidos prontos: um clique escreve na caixa (dá para completar antes de mandar). */
const ideasFor = (detail: ProjectDetail): string[] => {
  return [
    isGame(detail) ? 'Coloque imagens e gameplay do jogo nas cenas sem imagem' : 'Coloque imagens reais do assunto nas cenas sem imagem',
    'Menos texto na tela',
    'Tire os memes',
    'Deixe as cenas mais claras',
  ];
};

export const AskBox: React.FC<{
  detail: ProjectDetail;
  /** Cena escolhida: o pedido pode valer só para ela. */
  scene?: { id: string; n: number } | null;
  ideas?: boolean;
  autoFocus?: boolean;
  onSent?: () => void;
}> = ({ detail, scene = null, ideas = true, autoFocus = false, onSent }) => {
  const projectId = detail.doc.id;
  const bucket = useKeyedStore(drafts, projectId);
  const text = bucket.text ?? '';
  const setText = (value: string) => drafts.set(projectId, 'text', value || null);
  const [only, setOnly] = useState(false);
  const { start, running, blocked, busy } = useAsk(detail);
  const id = useId();
  const clean = text.trim();
  const can = clean.length >= 3 && !busy && !blocked;
  const send = () => {
    if (!can) return;
    start.mutate(
      { instruction: clean, scene_ids: only && scene ? [scene.id] : [] },
      {
        onSuccess: () => {
          setText('');
          setOnly(false);
          onSent?.();
        },
      },
    );
  };
  return (
    <div className="flex flex-col gap-2">
      {running ? (
        <AskProgress job={running} />
      ) : (
        <>
          <label htmlFor={id} className="sr-only">
            Peça uma mudança à IA
          </label>
          <div className="flex items-end gap-2 rounded-xl border border-line-strong bg-canvas p-1.5 focus-within:border-accent">
            <Wand2 size={16} aria-hidden="true" className="mb-2 ml-1.5 shrink-0 text-accent" />
            <Textarea
              id={id}
              rows={1}
              value={text}
              maxLength={2000}
              autoFocus={autoFocus}
              placeholder={scene && only ? `O que mudar na cena ${scene.n}?` : `Peça uma mudança. Ex.: ${isGame(detail) ? 'troque as fotos por gameplay do jogo' : 'troque as imagens de IA por fotos reais'}`}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                e.stopPropagation();
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  send();
                }
              }}
              className="field-sizing-content max-h-32 min-h-9 flex-1 resize-none border-0 bg-transparent px-1 py-1.5 focus:ring-0!"
            />
            <Button variant="primary" disabled={!can} busy={start.isPending} title={blocked ?? undefined} onClick={send}>
              Fazer
            </Button>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {scene ? (
              <button
                type="button"
                aria-pressed={only}
                onClick={() => setOnly(!only)}
                className={`rounded-md border px-2 py-0.5 text-xs transition-colors ${only ? 'border-accent bg-accent/15 text-fg' : 'border-line text-muted hover:border-line-strong hover:text-fg'}`}
              >
                Só na cena {scene.n}
              </button>
            ) : null}
            {ideas
              ? ideasFor(detail).map((idea) => (
                  <button
                    key={idea}
                    type="button"
                    onClick={() => {
                      setText(idea);
                      document.getElementById(id)?.focus();
                    }}
                    className="rounded-md border border-line bg-raised px-2 py-0.5 text-xs text-muted transition-colors hover:border-line-strong hover:text-fg"
                  >
                    {idea}
                  </button>
                ))
              : null}
            {blocked ? <span className="text-xs text-amber-200">{blocked}</span> : null}
          </div>
        </>
      )}
      <AskResult detail={detail} />
      <ErrorBox error={start.error} title="Não deu para começar" onClose={() => start.reset()} />
    </div>
  );
};
