/* Cliente do vídeo de fundo (gameplay, clipe próprio) que toca mudo e contínuo atrás do texto, da legenda e da
 * narração: o do projeto (`ProjectDoc.background`, que pode seguir o canal) e a biblioteca do canal
 * (`style_bible.background`). As rotas ficam em `backend/studio/api/routes_background.py`; os modelos em
 * `backend/studio/core/project/document.py` (`BackgroundVideo`, `BackgroundOverride`, `effective_background`). */
import { api, type BackgroundMode, type BackgroundOverride, type Job } from './api';

export type { BackgroundMode, BackgroundOverride };

/** Fundo do canal (e o que vale no projeto), sem nulls. `files`: caminhos relativos à pasta de dados (use `fileUrl`);
 * com vários, um segue o outro. `dim`: escurecimento de 0 a 0,8. */
export type BackgroundVideo = { mode: BackgroundMode; files: string[]; dim: number };

/** Vídeo guardado pelo app: na pasta do projeto (`uploads/<projeto>/background/`) ou na biblioteca do canal
 * (`library/background/<canal>/`). */
export type BackgroundFile = { name: string; size: number; path: string };

/** GET /api/projects/:id/background */
export type ProjectBackground = {
  override: BackgroundOverride;
  channel_id: string | null;
  /** Fundo do canal do projeto (null: projeto sem canal). */
  channel: BackgroundVideo | null;
  /** O que vale no vídeo (o projeto vence o canal); null: desligado ou sem arquivo. */
  effective: BackgroundVideo | null;
  /** Vídeos na pasta do projeto. */
  files: BackgroundFile[];
  /** Vídeos na biblioteca do canal. */
  channel_files: BackgroundFile[];
};

/** Resposta das gravações no projeto: cada uma é uma versão nova do documento (a prévia não é refeita sozinha). */
export type ProjectBackgroundSaved = ProjectBackground & { version: number; job: Job | null; notice: string | null };

/** GET /api/channels/:id/background */
export type ChannelBackground = { background: BackgroundVideo; files: BackgroundFile[] };

/** Escurecimento padrão (`BackgroundVideo.dim`) e o máximo aceito. */
export const BACKGROUND_DIM_DEFAULT = 0.25;
export const BACKGROUND_DIM_MAX = 0.8;
/** Extensões aceitas (`background_video.VIDEO_EXTS`), até 2 GB cada. */
export const BACKGROUND_ACCEPT = '.mp4,.mov,.mkv,.webm,.m4v';
/** Vídeos que entram no fundo (`BACKGROUND_MAX_FILES`; os demais ficam guardados, fora da lista). */
export const BACKGROUND_MAX_FILES = 12;
/** Vídeos por pedido de envio (`FILES_PER_REQUEST`): mais que isso vai em lotes. */
export const BACKGROUND_FILES_PER_UPLOAD = 6;

export const projectBackgroundKey = (projectId: string) => ['project', projectId, 'background'] as const;
export const channelBackgroundKey = (channelId: string) => ['channel-background', channelId] as const;

/** Envia os vídeos em lotes (campo multipart `files`) e devolve a última resposta, com os nomes salvos de todos os
 * lotes. Os nomes podem mudar no servidor (saneados, sem pisar num arquivo que já existe). */
const sendInBatches = async <T extends { saved: string[] }>(path: string, files: File[]): Promise<T> => {
  if (!files.length) throw new Error('Nenhum arquivo escolhido.');
  let last: T | null = null;
  const saved: string[] = [];
  for (let i = 0; i < files.length; i += BACKGROUND_FILES_PER_UPLOAD) {
    const form = new FormData();
    for (const file of files.slice(i, i + BACKGROUND_FILES_PER_UPLOAD)) form.append('files', file);
    last = await api.upload<T>(path, form);
    saved.push(...last.saved);
  }
  return { ...(last as T), saved };
};

export const backgroundApi = {
  /** GET /api/projects/:id/background */
  get: (projectId: string) => api.get<ProjectBackground>(`/api/projects/${projectId}/background`),
  /** PUT /api/projects/:id/background — o fundo do projeto inteiro (modo, arquivos e escurecimento), sem refazer a
   * prévia. */
  save: (projectId: string, override: BackgroundOverride) =>
    api.put<ProjectBackgroundSaved>(`/api/projects/${projectId}/background?rebuild=false`, override),
  /** POST /api/projects/:id/background/files — os vídeos entram na lista do projeto; com o fundo desligado, ele liga
   * no vídeo todo. */
  addFiles: (projectId: string, files: File[]) =>
    sendInBatches<ProjectBackgroundSaved & { saved: string[] }>(`/api/projects/${projectId}/background/files`, files),
  /** DELETE /api/projects/:id/background/files/:name — apaga o arquivo e tira da lista. */
  removeFile: (projectId: string, name: string) =>
    api.del<ProjectBackgroundSaved>(`/api/projects/${projectId}/background/files/${encodeURIComponent(name)}`),
};

export const channelBackgroundApi = {
  /** GET /api/channels/:id/background */
  get: (channelId: string) => api.get<ChannelBackground>(`/api/channels/${channelId}/background`),
  /** PUT /api/channels/:id/background — vale para todos os vídeos do canal (o projeto pode trocar ou desligar). */
  save: (channelId: string, background: BackgroundVideo) =>
    api.put<ChannelBackground>(`/api/channels/${channelId}/background`, background),
  /** POST /api/channels/:id/background/files — os vídeos entram na lista do canal; com o fundo do canal desligado,
   * ele liga no vídeo todo. */
  addFiles: (channelId: string, files: File[]) =>
    sendInBatches<ChannelBackground & { saved: string[] }>(`/api/channels/${channelId}/background/files`, files),
  /** DELETE /api/channels/:id/background/files/:name */
  removeFile: (channelId: string, name: string) =>
    api.del<ChannelBackground>(`/api/channels/${channelId}/background/files/${encodeURIComponent(name)}`),
};
