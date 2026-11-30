// Fila de envio dos Meus vídeos. Mora fora da página: um gameplay de 2 GB leva minutos, e trocar de tela no meio não
// pode cancelar o envio. Um arquivo por vez; a página (e quem mais quiser) só assina a lista.
import type { QueryClient } from '@tanstack/react-query';
import { useSyncExternalStore } from 'react';
import { isAbort, videoRefusal, videosApi } from '../../apiVideos';
import { errorMessage, type ToastOptions } from '../../ui';

export type UploadState = 'queued' | 'sending' | 'checking' | 'done' | 'error';

export type UploadEntry = {
  id: number;
  name: string;
  size: number;
  /** "" = todos os canais. */
  channelId: string;
  channelName: string;
  state: UploadState;
  /** Parte já enviada (0 a 1). */
  fraction: number;
  /** Por que falhou. */
  error: string | null;
  /** A recusa é do próprio arquivo (formato, tamanho): tentar de novo não muda nada. */
  final: boolean;
};

type Deps = { client: QueryClient; toast: (opts: ToastOptions) => void };

let entries: UploadEntry[] = [];
let deps: Deps | null = null;
let running = false;
let nextId = 1;
/** Como terminou cada arquivo desde que a fila começou a andar (vira um aviso só no fim). */
let batch = { done: 0, failed: 0 };
const files = new Map<number, File>();
const aborts = new Map<number, AbortController>();
const listeners = new Set<() => void>();

const isPending = (e: UploadEntry) => e.state === 'queued' || e.state === 'sending' || e.state === 'checking';

// Fechar a aba no meio perde o envio: o navegador pergunta antes.
const guard = (e: BeforeUnloadEvent) => {
  e.preventDefault();
  e.returnValue = '';
};

const publish = (next: UploadEntry[]) => {
  entries = next;
  if (entries.some(isPending)) window.addEventListener('beforeunload', guard);
  else window.removeEventListener('beforeunload', guard);
  listeners.forEach((l) => l());
};

const patch = (id: number, change: Partial<UploadEntry>) => publish(entries.map((e) => (e.id === id ? { ...e, ...change } : e)));

const drop = (id: number) => {
  files.delete(id);
  aborts.delete(id);
  publish(entries.filter((e) => e.id !== id));
};

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

const pump = async () => {
  if (running) return;
  running = true;
  try {
    for (let entry = entries.find((e) => e.state === 'queued'); entry; entry = entries.find((e) => e.state === 'queued')) {
      const { id, channelId } = entry;
      const file = files.get(id);
      if (!file) {
        drop(id);
        continue;
      }
      const abort = new AbortController();
      aborts.set(id, abort);
      patch(id, { state: 'sending', fraction: 0, error: null });
      try {
        await videosApi.upload([file], channelId, (_all, p) => patch(id, { fraction: p.fraction, state: p.phase }), { signal: abort.signal });
        files.delete(id);
        aborts.delete(id);
        batch.done += 1;
        patch(id, { state: 'done', fraction: 1 });
        void deps?.client.invalidateQueries({ queryKey: ['videos'] });
        void deps?.client.invalidateQueries({ queryKey: ['jobs'] });
      } catch (error) {
        if (isAbort(error)) drop(id);
        else {
          batch.failed += 1;
          patch(id, { state: 'error', error: errorMessage(error) });
        }
      }
    }
  } finally {
    running = false;
  }
  const { done, failed } = batch;
  batch = { done: 0, failed: 0 };
  if (done) {
    deps?.toast({
      tone: failed ? 'warn' : 'good',
      title: plural(done, 'vídeo enviado', 'vídeos enviados'),
      description: failed ? `${plural(failed, 'não entrou', 'não entraram')}: veja o motivo em Meus vídeos.` : 'A IA já vai poder usar nas cenas.',
      action: window.location.pathname === '/videos' ? undefined : { label: 'Ver meus vídeos', to: '/videos' },
    });
  }
};

/** Põe os arquivos na fila. O que não é vídeo, está vazio ou passa de 2 GB nem sai do computador: entra com o motivo. */
export const enqueueUploads = (picked: File[], channel: { id: string; name: string }, ready: Deps) => {
  deps = ready;
  const added = picked.map((file): UploadEntry => {
    const refusal = videoRefusal(file);
    const id = nextId++;
    if (!refusal) files.set(id, file);
    return {
      id,
      name: file.name,
      size: file.size,
      channelId: channel.id,
      channelName: channel.name,
      state: refusal ? 'error' : 'queued',
      fraction: 0,
      error: refusal,
      final: Boolean(refusal),
    };
  });
  publish([...entries, ...added]);
  void pump();
};

/** Na fila, sai dela; no meio do envio, o envio para. (Depois que o arquivo chegou inteiro, o servidor já está com ele.) */
export const cancelUpload = (id: number) => {
  const entry = entries.find((e) => e.id === id);
  if (entry?.state === 'queued') drop(id);
  else if (entry?.state === 'sending') aborts.get(id)?.abort();
};

export const retryUpload = (id: number) => {
  if (!files.has(id)) return;
  patch(id, { state: 'queued', fraction: 0, error: null });
  void pump();
};

/** Tira da lista o que já terminou (com ou sem erro). */
export const dismissUpload = (id: number) => {
  const entry = entries.find((e) => e.id === id);
  if (entry && !isPending(entry)) drop(id);
};

export const clearFinishedUploads = () => {
  const gone = entries.filter((e) => e.state === 'done' || e.state === 'error');
  gone.forEach((e) => files.delete(e.id));
  publish(entries.filter(isPending));
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};
const snapshot = () => entries;

/** A fila de envio, viva em qualquer página. */
export const useUploads = () => useSyncExternalStore(subscribe, snapshot, snapshot);
