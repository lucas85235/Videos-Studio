/* Cliente da tela Timeline. As rotas ficam em `backend/studio/api/routes_editor.py`; o que a tela mostra, em
 * `backend/studio/workers/pipeline/editor_view.py`. A timeline vem pronta para o player, montada na hora a partir do
 * documento de agora (sem job e sem cota). Cada edição devolve a tela já atualizada. */
import type { FxType, Prov, ShotFraming, TimelineProps } from '@vstudio/renderer';
import { api, type BackgroundOverride, type FxEvent, type Job } from './api';

/** Palavra falada na cena: `i` é o índice no trecho da narração, `t`/`end` segundos no vídeo e `at` o gatilho que a acha. */
export type EditorWord = { i: number; text: string; t: number; end: number; at: string };

export type EditorFx = {
  /** Posição no documento (`scene.fx`). */
  i: number;
  type: FxType;
  at: string;
  /** Início e duração em segundos no vídeo. */
  t: number;
  dur: number;
  dur_ms: number | null;
  params: FxEvent['params'];
  origin: 'planner' | 'llm' | 'user';
  locked: boolean;
  /** A palavra do gatilho não é mais dita na cena: o efeito caiu no começo dela. */
  lost: boolean;
  /** O gatilho passa do fim da cena: não aparece no vídeo. */
  off_screen: boolean;
  /** Aponta para a imagem da cena: não pode ir para outra cena. */
  pinned: boolean;
};

export type EditorShot = {
  i: number;
  t: number;
  at: string | null;
  off: boolean;
  source: 'self' | 'pool' | 'media' | 'reuse' | 'ai';
  pool_id: string | null;
  motion: string | null;
  speed: number;
  clip_in: number | null;
  hold: boolean;
  framing: ShotFraming | null;
  origin: 'planner' | 'user';
  locked: boolean;
  desc?: string;
  prov?: Prov;
  credit?: string;
};

export type EditorMaterial =
  | {
      type: 'media';
      own: boolean;
      kind: string;
      prov: Prov;
      title: string;
      credit: string;
      license: string;
      page_url: string;
      outlet: string;
      published: string;
      editorial: boolean;
      video: string | null;
      asset: string | null;
      start_s: number;
      dur_s: number | null;
      hold: boolean;
      fit: 'auto' | 'cover' | 'contain';
      focus: string | null;
      pool_id: string;
      /** Há imagem de reserva para voltar se a mídia sair. */
      reserve: boolean;
      /** Vídeo da biblioteca "Meus vídeos" de onde o trecho saiu, e onde ele começa. */
      own_video?: { path: string; start_s: number } | null;
    }
  | { type: 'fixed'; own: boolean; title: string; prompt: string }
  | { type: 'ai'; own: boolean; of: string | null; prompt: string; missing: boolean; reason: string | null; title: string }
  | { type: 'none'; own: boolean; title: string };

export type EditorCard = {
  headline?: string;
  stamp?: string;
  value?: string;
  label?: string;
  source?: string;
  items?: { label: string; value: string }[];
};

export type EditorScene = {
  id: string;
  /** Posição no vídeo (base 1). */
  n: number;
  segment_id: string;
  /** Posição no trecho da narração. */
  k: number;
  t: number;
  dur: number;
  kind: string;
  prov: Prov;
  locked: boolean;
  /** Entre que palavras do trecho o começo da cena pode andar (inclusive). null: o corte não se move. */
  start: [number, number] | null;
  range: [number, number];
  words: EditorWord[];
  material: EditorMaterial;
  src: string | null;
  video: string | null;
  bg: boolean;
  transition: string | null;
  motion: string | null;
  sfx: string | null;
  card: EditorCard;
  overlay: string;
  shots: EditorShot[];
  fx: EditorFx[];
  role: string | null;
  presenter: boolean;
  /** Por que a cena ainda não mostra o assunto do vídeo (só texto, foto de banco, imagem de IA); null: mostra. */
  gap: SceneGap | null;
};

export type SceneGap = 'texto' | 'banco' | 'ia';

export type EditorSegment = {
  id: string;
  role: string;
  chapter: string | null;
  speaker: string;
  t: number;
  dur: number;
  begin: number;
  end: number;
  text: string;
  locked: boolean;
  /** A fala ainda não foi gravada: o tempo é estimado pelo texto. */
  estimated: boolean;
  /** Forma de onda (0 a 99), 20 pontos por segundo. */
  peaks: number[];
};

/** Por que a prévia precisa ser refeita para o som ficar certo (a imagem já está). */
export type AudioStale = 'preview' | 'voice' | 'sfx' | 'drops' | 'music';

export type EditorTimeline = TimelineProps & {
  mix: string | null;
  duration: number;
  narration: { segment_id: string; path: string; start: number; duration: number }[];
  sfx: { type: string; start: number; at?: number; scene_id: string; lib_id?: string }[];
  chapters: { title: string; start: number }[];
  music_drops?: { at: number; dur: number }[];
};

export type MusicCue = {
  id: string;
  start_segment: string | null;
  mood: string | null;
  volume_db: number | null;
  enabled: boolean;
  track: string | null;
  loop: boolean;
};

export type EditorView = {
  project_id: string;
  title: string;
  channel_id: string | null;
  version: number;
  lang: string;
  fps: number;
  width: number;
  height: number;
  frames: number;
  duration: number;
  timeline: EditorTimeline;
  scenes: EditorScene[];
  segments: EditorSegment[];
  audio: {
    mix: string | null;
    preview_version: number | null;
    /** A narração da tela é a mesma da mixagem: ela toca por cima sem sair do tempo. */
    synced: boolean;
    voice: 'final' | 'local' | 'estimada';
    estimated: string[];
    stale: AudioStale[];
    /** O áudio é o do som de rascunho (narração local, sem imagem): a prévia ainda não foi feita para ele. */
    sound_only: boolean;
  };
  /** O que só a próxima prévia traz: imagens de IA por gerar e vídeo de fundo por preparar. */
  pending: { images: number; background: number };
  music: { cues: MusicCue[]; used: Record<string, unknown> | null };
  /** O vídeo de fundo que vale (projeto e canal). */
  background: { mode: 'off' | 'cards' | 'all'; files: string[]; dim: number } | null;
  /** O que o próprio projeto escolheu (`mode` null segue o canal). */
  background_own: BackgroundOverride;
  warnings: string[];
  style: { id: string; editor: 'auto' | 'off'; intensity: number; captions: string; max_fx: number };
  endscreen: { t: number; dur: number } | null;
};

export type EditResult = {
  /** Versão nova do projeto; null quando nada mudou. */
  version: number | null;
  /** A cena para a tela selecionar. */
  scene_id: string;
  /** O efeito (posição em `scene.fx`) para a tela selecionar. */
  fx: number | null;
  /** O que saiu: o tipo de cada efeito que apontava para outra imagem, e `shot` por plano seu que ficou fora da cena. */
  dropped: string[];
  view: EditorView;
};

/** `version`: a que a tela mostra. Se o projeto mudou por fora, o servidor responde 409 e nada é feito. */
type Base = { version: number; lang: string; scene_id: string };
/** O que a tela mostrava na posição: se outra edição mudou as posições, o servidor responde 409 em vez de mexer em outro
 * efeito (ou plano). */
type Expect = { type?: FxType; at: string | null };

export type TextKey = 'headline' | 'stamp' | 'value' | 'label' | 'source' | 'overlay';

/** O material que vai para a cena: um item do acervo, um vídeo seu ou a imagem de IA de reserva. */
export type MaterialPick =
  | { via: 'pool'; pool_id: string }
  | { via: 'video'; video: string; start_s?: number }
  | { via: 'none' };

/** O resultado do trabalho `scene_ai`: `before` é a versão para desfazer; `left`, as cenas que ainda não mostram o assunto. */
export type SceneAiResult = {
  version: number | null;
  before: number;
  summary: string;
  answer?: string;
  filled: number;
  changed: string[];
  notes: string[];
  left?: number;
};

export type PlanEstimate = {
  tts_missing: { segment_id: string; lang: string; chars: number }[];
  tts_chars: number;
  tts_local: boolean;
  /** A voz que falta não custa nada (local, de teste ou já gravada). */
  tts_free: boolean;
  images_missing: string[];
  direction_missing: string[];
  image_provider: string | null;
};

const path = (projectId: string, what: string) => `/api/projects/${projectId}/editor/${what}`;

export const editorKey = (projectId: string, lang: string) => ['editor', projectId, lang] as const;

export const editorApi = {
  get: (projectId: string, lang: string) => api.get<EditorView>(`/api/projects/${projectId}/editor?lang=${encodeURIComponent(lang)}`),
  cut: (projectId: string, body: Base & { word: number }) => api.post<EditResult>(path(projectId, 'cut'), body),
  split: (projectId: string, body: Base & { word: number }) => api.post<EditResult>(path(projectId, 'split'), body),
  remove: (projectId: string, body: Base & { keep?: string }) => api.post<EditResult>(path(projectId, 'remove'), body),
  fxMove: (projectId: string, body: Base & { index: number; expect: Expect; to_scene_id: string; at: string }) =>
    api.post<EditResult>(path(projectId, 'fx-move'), body),
  fx: (
    projectId: string,
    body: Base & { index: number; expect: Expect; dur_ms?: number; params?: Record<string, unknown>; locked?: boolean; off?: boolean },
  ) => api.post<EditResult>(path(projectId, 'fx'), body),
  fxAdd: (projectId: string, body: Base & { type: FxType; at: string; dur_ms?: number; params?: Record<string, unknown> }) =>
    api.post<EditResult>(path(projectId, 'fx-add'), body),
  meme: (projectId: string, body: Base & { at: string; lib_id: string }) => api.post<EditResult>(path(projectId, 'meme'), body),
  texts: (projectId: string, body: Base & { texts: Partial<Record<TextKey, string>> }) =>
    api.post<EditResult>(path(projectId, 'texts'), body),
  shot: (projectId: string, body: Base & { index: number; expect: Expect; remove?: boolean; at?: string; pool_id?: string; locked?: boolean }) =>
    api.post<EditResult>(path(projectId, 'shot'), body),
  /** Troca o material da cena (ou de um plano). `place: 'background'` mantém o cartão e põe o material atrás dele. */
  material: (projectId: string, body: Base & { pick: MaterialPick; place?: 'replace' | 'background'; shot?: number; expect?: Expect }) =>
    api.post<EditResult>(path(projectId, 'material'), body),
  /** Operações do documento (tipo, câmera, transição, prompt, trava, fala, trilha) numa versão só. */
  ops: (projectId: string, ops: Record<string, unknown>[], message: string) =>
    api.post<{ version: number }>(`/api/projects/${projectId}/ops`, { ops, message }),
  checkout: (projectId: string, number: number) => api.post<{ version: number }>(`/api/projects/${projectId}/checkout`, { number }),
  /** Pedir à IA em texto, ou (`fix`) o "Ajustar tudo": começa o trabalho, que grava uma versão só. */
  ask: (projectId: string, body: { instruction?: string; scene_ids?: string[]; fix?: boolean }) =>
    api.post<Job>(`/api/projects/${projectId}/scene-ai`, body),
  /** O que a próxima prévia geraria: só roda sozinha quando não gasta cota. */
  plan: (projectId: string) => api.get<PlanEstimate>(`/api/projects/${projectId}/plan?mode=preview`),
};

/** Miniatura de uma imagem, ou do quadro `t` (s) de um vídeo, da pasta de dados. */
export const thumbUrl = (file: string, h = 96, t?: number) =>
  `/api/thumb?path=${encodeURIComponent(file)}&h=${h}${t !== undefined ? `&t=${t.toFixed(2)}` : ''}`;
