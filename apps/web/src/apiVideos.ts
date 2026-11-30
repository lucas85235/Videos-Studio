/* Cliente de "Meus vídeos": a biblioteca do usuário (gameplay, gravações próprias) por canal. As rotas ficam em
 * `backend/studio/api/routes_videos.py`; os arquivos e o manifesto, em `backend/studio/media/own_videos.py`. A IA usa
 * trechos dos vídeos nas cenas, e qualquer um pode ser o vídeo de fundo, sem enviar de novo. */
import { api, ApiError, NETWORK_ERROR_MESSAGE, type Job } from './api';

/** Coleção que vale para todos os canais (e para o projeto sem canal). */
export const GENERAL_COLLECTION = 'geral';

/** Um vídeo da biblioteca. `path` é relativo à pasta de dados (`library/videos/<coleção>/<arquivo>`; use `videoUrl`) e
 * muda quando o vídeo muda de canal. `dur` 0: o arquivo não abriu. */
export type OwnVideo = {
  collection: string;
  file: string;
  path: string;
  title: string;
  /** O que aparece no vídeo, escrito pelo usuário (a IA lê para escolher). */
  note: string;
  tags: string[];
  /** A IA pode usar trechos dele nas cenas. */
  use_in_scenes: boolean;
  size: number;
  dur: number;
  w: number;
  h: number;
  fps: number;
  thumb: string | null;
  added_at: string;
};

/** Onde o vídeo aparece: no fundo que vale no projeto ou num trecho de alguma cena. */
export type VideoUse = { project_id: string; title: string; how: 'fundo' | 'cena' };

export type VideoItem = OwnVideo & { used_in: VideoUse[] };

/** `id` é o canal, ou `geral`. */
export type VideoCollection = { id: string; name: string; count: number; bytes: number };

/** GET /api/videos */
export type VideoLibrary = { collections: VideoCollection[]; items: VideoItem[] };

/** Vídeos próprios de um projeto apagado que continuam no disco, fora da biblioteca. */
export type VideoOrphans = { project_id: string; files: { name: string; size: number }[]; bytes: number };

export type VideoPatch = Partial<Pick<OwnVideo, 'title' | 'note' | 'tags' | 'use_in_scenes' | 'collection'>>;

/** Extensões aceitas (`own_videos.VIDEO_EXTS`) e o tamanho de cada arquivo (`own_videos.MAX_BYTES`). */
export const VIDEO_ACCEPT = '.mp4,.mov,.mkv,.webm,.m4v';
export const VIDEO_MAX_BYTES = 2 * 1024 ** 3;

/** Chave da lista: sem canal, a biblioteca inteira. `['videos']` sozinho invalida todas. */
export const videosKey = (channelId?: string | null) => ['videos', channelId ?? ''] as const;
export const videoOrphansKey = ['videos-orphans'] as const;

/** Endereço de um arquivo da biblioteca. O vídeo largado à mão na pasta pode ter espaço, "#" ou "%" no nome. */
export const videoUrl = (path: string | null | undefined) => (path ? `/files/${path.split('/').map(encodeURIComponent).join('/')}` : '');

/** Por que o arquivo não vai ser aceito, antes de mandar gigabytes para o servidor; null: pode enviar. */
export const videoRefusal = (file: File): string | null => {
  const ext = file.name.includes('.') ? file.name.slice(file.name.lastIndexOf('.')).toLowerCase() : '';
  if (!VIDEO_ACCEPT.split(',').includes(ext)) return 'Formato não aceito: use MP4, MOV, MKV, WebM ou M4V.';
  if (!file.size) return 'O arquivo está vazio.';
  if (file.size > VIDEO_MAX_BYTES) return 'Passa de 2 GB: corte ou comprima o vídeo antes de enviar.';
  return null;
};

/** O vídeo está no fundo de algum projeto ou canal: apagar precisa de confirmação (`remove(path, true)`). */
export class VideoInUseError extends ApiError {
  usedIn: VideoUse[];
  channels: { id: string; name: string }[];
  constructor(message: string, usedIn: VideoUse[], channels: { id: string; name: string }[]) {
    super(409, message);
    this.usedIn = usedIn;
    this.channels = channels;
  }
}

/** O erro da resposta, com a mensagem em português que o servidor mandou. */
const errorFrom = (status: number, text: string): ApiError => {
  if (status >= 500 && !text.trim()) return new ApiError(status, NETWORK_ERROR_MESSAGE);
  try {
    const detail = (JSON.parse(text) as { detail?: unknown }).detail;
    if (typeof detail === 'string') return new ApiError(status, detail);
    if (Array.isArray(detail)) {
      const lines = detail.map((d: { msg?: string } | string) => (typeof d === 'string' ? d : (d.msg ?? ''))).filter(Boolean);
      if (lines.length) return new ApiError(status, lines.join('\n'));
    }
    if (detail && typeof detail === 'object') {
      const { message, used_in, channels } = detail as { message?: string; used_in?: VideoUse[]; channels?: { id: string; name: string }[] };
      if (status === 409 && message && used_in) return new VideoInUseError(message, used_in, channels ?? []);
      if (message) return new ApiError(status, message);
    }
  } catch {
    /* resposta sem JSON */
  }
  return new ApiError(status, `Erro ${status}`);
};

export type UploadProgress = {
  file: File;
  /** Posição do arquivo no envio, a partir de 0, e quantos são. */
  index: number;
  count: number;
  /** Fração deste arquivo já enviada (0 a 1). */
  fraction: number;
  /** `sending`: indo para o servidor; `checking`: chegou inteiro, e o servidor confere se o vídeo abre. */
  phase: 'sending' | 'checking';
};

export type VideosSaved = { saved: OwnVideo[]; job: Job | null };

/** Um vídeo por pedido, por XHR: o `fetch` não diz quanto já foi enviado, e os arquivos chegam a 2 GB. */
const send = (file: File, channelId: string, onProgress: (fraction: number, phase: UploadProgress['phase']) => void, signal?: AbortSignal) =>
  new Promise<VideosSaved>((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException('Envio cancelado', 'AbortError'));
    const xhr = new XMLHttpRequest();
    const abort = () => xhr.abort();
    const finish = (settle: () => void) => {
      signal?.removeEventListener('abort', abort);
      settle();
    };
    signal?.addEventListener('abort', abort);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.min(1, e.loaded / e.total), 'sending');
    };
    xhr.upload.onload = () => onProgress(1, 'checking');
    xhr.onload = () =>
      finish(() => {
        if (xhr.status < 200 || xhr.status >= 300) return reject(errorFrom(xhr.status, xhr.responseText));
        try {
          resolve(JSON.parse(xhr.responseText) as VideosSaved);
        } catch {
          reject(new ApiError(xhr.status, 'O servidor mandou uma resposta que não deu para ler.'));
        }
      });
    xhr.onerror = () => finish(() => reject(new ApiError(0, NETWORK_ERROR_MESSAGE)));
    xhr.onabort = () => finish(() => reject(new DOMException('Envio cancelado', 'AbortError')));
    xhr.open('POST', '/api/videos');
    const form = new FormData();
    form.append('channel_id', channelId);
    form.append('files', file);
    xhr.send(form);
  });

export const isAbort = (error: unknown) => error instanceof DOMException && error.name === 'AbortError';

export const videosApi = {
  /** GET /api/videos — sem canal, a biblioteca inteira; com ele, os vídeos do canal e os de todos os canais. */
  list: (channelId?: string | null) =>
    api.get<VideoLibrary>(channelId ? `/api/videos?channel_id=${encodeURIComponent(channelId)}` : '/api/videos'),

  /**
   * POST /api/videos — envia um por vez (cada um até 2 GB) para o canal ("" = todos os canais) e dispara a análise
   * (`job`). `onProgress` recebe a fração de tudo (0 a 1) e o detalhe do arquivo. Se algum for recusado, os outros
   * seguem; sem nenhum aceito, o erro é o do primeiro.
   */
  upload: async (
    files: File[],
    channelId: string,
    onProgress?: (fraction: number, detail: UploadProgress) => void,
    options: { signal?: AbortSignal } = {},
  ): Promise<VideosSaved> => {
    if (!files.length) throw new Error('Nenhum vídeo escolhido.');
    const total = files.reduce((sum, f) => sum + f.size, 0) || 1;
    const out: VideosSaved = { saved: [], job: null };
    let before = 0;
    let first: unknown = null;
    for (const [index, file] of files.entries()) {
      try {
        const got = await send(
          file,
          channelId,
          (fraction, phase) => onProgress?.((before + file.size * fraction) / total, { file, index, count: files.length, fraction, phase }),
          options.signal,
        );
        out.saved.push(...got.saved);
        out.job = got.job ?? out.job;
      } catch (error) {
        if (isAbort(error)) throw error;
        first ??= error;
      }
      before += file.size;
    }
    if (!out.saved.length && first) throw first;
    return out;
  },

  /** PATCH /api/videos — só os campos enviados mudam; `collection` leva o arquivo para outro canal (o `path` muda). */
  update: (path: string, patch: VideoPatch) => api.patch<OwnVideo>('/api/videos', { path, ...patch }),

  /** DELETE /api/videos — no fundo de algum projeto ou canal, `VideoInUseError`, a não ser com `force` (sai das listas).
   * As cenas que mostram um trecho têm a cópia delas e não mudam. */
  remove: async (path: string, force = false): Promise<void> => {
    let res: Response;
    try {
      res = await fetch(`/api/videos?path=${encodeURIComponent(path)}${force ? '&force=true' : ''}`, { method: 'DELETE' });
    } catch {
      throw new ApiError(0, NETWORK_ERROR_MESSAGE);
    }
    if (!res.ok) throw errorFrom(res.status, await res.text().catch(() => ''));
  },

  /** GET /api/videos/orphans */
  orphans: () => api.get<VideoOrphans[]>('/api/videos/orphans'),

  /** POST /api/videos/import — copia para a biblioteca os vídeos do projeto apagado (os originais ficam onde estão). */
  importOrphans: (projectId: string, channelId: string) =>
    api.post<VideosSaved & { skipped: number; warnings: string[] }>('/api/videos/import', { project_id: projectId, channel_id: channelId }),
};
