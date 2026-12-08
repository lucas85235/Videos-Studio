/* Regras da Timeline que não dependem do React: rótulos, itens das faixas, palavras (o corte e o efeito grudam nelas),
 * busca e contas de tempo. */
import type { FxType, Prov } from '@vstudio/renderer';
import type { EditorFx, EditorScene, EditorSegment, EditorShot, EditorView, EditorWord, TextKey } from '../../apiEditor';
import { FX_LABELS, label, type LabelMap, SCENE_KIND_LABELS } from '../../labels';

/* ------------------------------------------------------------------ */
/* Rótulos                                                             */
/* ------------------------------------------------------------------ */

export const PROV: Record<Prov, { label: string; color: string }> = {
  own: { label: 'Vídeo seu', color: '#34d399' },
  official: { label: 'Oficial', color: '#fbbf24' },
  capture: { label: 'Captura', color: '#22d3ee' },
  free: { label: 'Foto livre', color: '#2dd4bf' },
  stock: { label: 'Banco', color: '#8ea2ff' },
  graphic: { label: 'Cartão', color: '#8a8d9e' },
  ai: { label: 'IA', color: '#e879f9' },
  meme: { label: 'Meme', color: '#fb7185' },
};

/** Tipos que desenham um cartão por cima da imagem (trocar o material deles pede escolher: trocar ou pôr atrás). */
export const CARD_KINDS = new Set(['text', 'title', 'count', 'document', 'quote', 'stat', 'compare', 'chart', 'map']);

/** Efeitos que dá para pôr à mão (os que apontam para a imagem precisam de um retângulo: ficam com o planejador). */
export const FX_ADDABLE: FxType[] = ['text_pop', 'punch', 'shake', 'flash', 'whip', 'sfx', 'music_drop'];

/** Sons que o app gera (`audio.SFX_KINDS`), com o nome do que se ouve. */
export const SFX_KIND: LabelMap = {
  swish: 'Passagem',
  whoosh: 'Vento',
  pop: 'Pop',
  click: 'Clique',
  tick: 'Tique',
  thump: 'Batida',
  boom: 'Estrondo',
  impact: 'Impacto',
  bass_drop: 'Grave que cai',
  riser_short: 'Subida curta',
  riser: 'Subida',
  scratch: 'Arranhão',
  shutter: 'Obturador',
  glitch: 'Falha digital',
  static: 'Estática',
};
export const sfxLabel = (kind: string) => SFX_KIND[kind] ?? kind.replace(/[_-]/g, ' ');
export const kindLabel = (kind: string) => label(SCENE_KIND_LABELS, kind);
export const fxLabel = (type: string) => label(FX_LABELS, type);

export const TEXT_LABEL: Record<TextKey, string> = {
  headline: 'Faixa do topo',
  stamp: 'Carimbo',
  value: 'Número',
  label: 'Rótulo',
  source: 'Fonte',
  overlay: 'Texto da tela',
};
/** Cor da etiqueta de cada texto na faixa Textos. */
export const TEXT_COLOR: Record<TextKey, string> = {
  headline: '#fbbf24',
  stamp: '#f87171',
  value: '#60a5fa',
  label: '#93c5fd',
  source: '#9ca3af',
  overlay: '#fde68a',
};

/* ------------------------------------------------------------------ */
/* Contas                                                              */
/* ------------------------------------------------------------------ */

export const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/** "1:05,3" */
export const clock = (t: number) => {
  const s = Math.max(0, t);
  return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')},${Math.floor((s % 1) * 10)}`;
};
export const clockShort = (t: number) => clock(t).split(',')[0];
export const secs = (t: number) => `${t.toFixed(1).replace('.', ',')} s`;

export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

export const norm = (text: string) =>
  text
    .toLowerCase()
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^\p{L}\p{N} ]/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim();

/* ------------------------------------------------------------------ */
/* Seleção                                                             */
/* ------------------------------------------------------------------ */

export type Selection =
  | { type: 'scene'; id: string; shot?: number }
  | { type: 'fx'; scene: string; i: number }
  | { type: 'text'; scene: string; key: TextKey }
  | { type: 'segment'; id: string }
  | { type: 'music' }
  | { type: 'background' }
  | null;

export const sameSelection = (a: Selection, b: Selection) => JSON.stringify(a) === JSON.stringify(b);

/* ------------------------------------------------------------------ */
/* Índice da tela                                                      */
/* ------------------------------------------------------------------ */

export type Word = EditorWord & { scene: string; segment: string };

/** Plano resolvido (o que aparece) de uma cena: `i` é a posição no documento; null: o visual da própria cena. */
export type ShotBlock = {
  t: number;
  dur: number;
  prov: Prov;
  src: string | null;
  video: string | null;
  clipIn: number;
  speed: number;
  i: number | null;
};

export type FxItem = { scene: EditorScene; fx: EditorFx };
export type TextItem = { scene: EditorScene; key: TextKey; text: string; t: number; dur: number };

export type EditorIndex = {
  view: EditorView;
  byId: Map<string, EditorScene>;
  segments: Map<string, EditorSegment>;
  /** Todas as palavras faladas, na ordem do vídeo. */
  words: Word[];
  segmentWords: Map<string, Word[]>;
  shots: Map<string, ShotBlock[]>;
  memes: FxItem[];
  popTexts: FxItem[];
  effects: FxItem[];
  sounds: FxItem[];
  drops: FxItem[];
  texts: TextItem[];
  captions: { t: number; dur: number; text: string }[];
};

const CARD_TEXTS = ['headline', 'stamp', 'value', 'label', 'source'] as const;

export const buildIndex = (view: EditorView): EditorIndex => {
  const byId = new Map(view.scenes.map((s) => [s.id, s]));
  const words: Word[] = [];
  const segmentWords = new Map<string, Word[]>();
  const shots = new Map<string, ShotBlock[]>();
  const memes: FxItem[] = [];
  const popTexts: FxItem[] = [];
  const effects: FxItem[] = [];
  const sounds: FxItem[] = [];
  const drops: FxItem[] = [];
  const texts: TextItem[] = [];
  const captions: EditorIndex['captions'] = [];
  const fps = view.fps;
  const entries = new Map(view.timeline.scenes.map((s) => [s.id, s]));
  for (const scene of view.scenes) {
    for (const w of scene.words) {
      const word = { ...w, scene: scene.id, segment: scene.segment_id };
      words.push(word);
      const list = segmentWords.get(scene.segment_id);
      if (list) list.push(word);
      else segmentWords.set(scene.segment_id, [word]);
    }
    const entry = entries.get(scene.id);
    const resolved = entry?.shots ?? [];
    shots.set(
      scene.id,
      resolved.length
        ? resolved.map((shot) => ({
            t: scene.t + shot.from / fps,
            dur: shot.dur / fps,
            prov: shot.prov,
            src: shot.src ?? (shot.video ? null : scene.src),
            video: shot.video ?? null,
            clipIn: shot.clipIn ?? 0,
            speed: shot.speed ?? 1,
            i: scene.shots.find((s) => !s.off && Math.abs(s.t - (scene.t + shot.from / fps)) < 0.5 / fps)?.i ?? null,
          }))
        : [{ t: scene.t, dur: scene.dur, prov: scene.prov, src: scene.src, video: scene.video, clipIn: 0, speed: 1, i: null }],
    );
    for (const fx of scene.fx) {
      const item = { scene, fx };
      if (fx.type === 'meme') memes.push(item);
      else if (fx.type === 'text_pop' || fx.type === 'counter') popTexts.push(item);
      else if (fx.type === 'sfx') sounds.push(item);
      else if (fx.type === 'music_drop') drops.push(item);
      else effects.push(item);
    }
    for (const key of CARD_TEXTS) {
      const text = scene.card[key];
      if (text) texts.push({ scene, key, text, t: scene.t, dur: scene.dur });
    }
    if (scene.overlay) texts.push({ scene, key: 'overlay', text: scene.overlay, t: scene.t, dur: scene.dur });
    for (const line of entry?.captions ?? [])
      captions.push({ t: scene.t + line.from / fps, dur: (line.to - line.from) / fps, text: line.words.map((w) => w.text).join(' ') });
  }
  return {
    view,
    byId,
    segments: new Map(view.segments.map((s) => [s.id, s])),
    words,
    segmentWords,
    shots,
    memes,
    popTexts,
    effects,
    sounds,
    drops,
    texts,
    captions,
  };
};

/* ------------------------------------------------------------------ */
/* Achar de novo                                                       */
/* ------------------------------------------------------------------ */

/* As edições rodam uma por vez: quando chega a vez de uma, a anterior pode ter mudado a cena que diz a palavra, o gatilho
 * dela e a posição dos efeitos e dos planos na lista. Cada uma procura de novo o que o usuário pegou. */

/** O que a edição apontava não está mais na tela. */
export class Moved extends Error {}

/** A palavra, com a cena que a diz agora e o gatilho que a acha nela. */
export const wordNow = (view: EditorView, word: Word): Word => {
  for (const scene of view.scenes) {
    const found = scene.segment_id === word.segment ? scene.words.find((w) => w.i === word.i) : undefined;
    if (found && found.text === word.text) return { ...found, scene: scene.id, segment: scene.segment_id };
  }
  throw new Moved();
};

const sameTime = (a: number, b: number) => Math.abs(a - b) < 0.02;

/** O efeito na tela `view`: na mesma posição da mesma cena ou, se ele mudou, o do mesmo tipo no mesmo instante. */
export const findFx = (view: EditorView, scene: EditorScene, fx: EditorFx): FxItem | null => {
  const here = view.scenes.find((s) => s.id === scene.id);
  const same = here?.fx.find((f) => f.i === fx.i && f.type === fx.type && f.at === fx.at);
  if (here && same) return { scene: here, fx: same };
  for (const s of [...(here ? [here] : []), ...view.scenes.filter((x) => x.segment_id === scene.segment_id && x !== here)]) {
    const moved = s.fx.find((f) => f.type === fx.type && sameTime(f.t, fx.t));
    if (moved) return { scene: s, fx: moved };
  }
  return null;
};

/** O plano na cena como ela está agora: na mesma posição ou, se ela mudou, o da mesma origem no mesmo instante. */
export const findShot = (scene: EditorScene, shot: EditorShot): EditorShot | null =>
  scene.shots.find((s) => s.i === shot.i && s.at === shot.at && s.source === shot.source) ??
  scene.shots.find((s) => s.source === shot.source && s.at !== null && shot.at !== null && sameTime(s.t, shot.t)) ??
  null;

/** Posição (na lista de cenas) da cena que está na tela no instante `t`. */
export const sceneIndexAt = (view: EditorView, t: number) => {
  const { scenes } = view;
  let lo = 0;
  let hi = scenes.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (scenes[mid].t <= t + 1e-3) lo = mid;
    else hi = mid - 1;
  }
  return lo;
};
export const sceneAt = (view: EditorView, t: number): EditorScene | undefined => view.scenes[sceneIndexAt(view, t)];

/** A palavra mais perto de `t` numa lista ordenada. */
export const nearestWord = (words: Word[], t: number): Word | null => {
  if (!words.length) return null;
  let lo = 0;
  let hi = words.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (words[mid].t < t) lo = mid + 1;
    else hi = mid;
  }
  const a = words[lo];
  const b = words[lo - 1];
  return b && Math.abs(b.t - t) <= Math.abs(a.t - t) ? b : a;
};

/** As palavras em que o começo da cena pode cair (o corte gruda nelas). */
export const cutWords = (ix: EditorIndex, scene: EditorScene): Word[] => {
  if (!scene.start) return [];
  const [lo, hi] = scene.start;
  return (ix.segmentWords.get(scene.segment_id) ?? []).filter((w) => w.i >= lo && w.i <= hi);
};

/** A palavra da cena em que dá para dividir mais perto de `t` (as duas metades ficam com pelo menos uma palavra). */
export const splitWord = (ix: EditorIndex, scene: EditorScene, t: number): Word | null => {
  const inside = (ix.segmentWords.get(scene.segment_id) ?? []).filter((w) => w.scene === scene.id && w.i > scene.range[0] && w.i < scene.range[1]);
  return nearestWord(inside, t);
};

/** Com que cena a fala fica se esta for apagada (a anterior do mesmo trecho; sem ela, a seguinte). */
export const coverOf = (view: EditorView, scene: EditorScene): EditorScene | null => {
  const siblings = view.scenes.filter((s) => s.segment_id === scene.segment_id);
  const k = siblings.findIndex((s) => s.id === scene.id);
  return siblings[k - 1] ?? siblings[k + 1] ?? null;
};

export const speechOf = (scene: EditorScene) => scene.words.map((w) => w.text).join(' ');

/** O nome do que a cena mostra, para o bloco da faixa Vídeo. */
export const sceneTitle = (scene: EditorScene): string => {
  const { card, material } = scene;
  if (CARD_KINDS.has(scene.kind)) {
    const text = card.value ?? scene.overlay ?? card.headline ?? card.label;
    return text ? `${kindLabel(scene.kind)}: ${text}` : kindLabel(scene.kind);
  }
  if (material.type === 'media' && material.title) return material.title;
  return card.headline || speechOf(scene);
};

export const fxTitle = (fx: EditorFx): string => {
  const text = fx.params.text;
  if (fx.type === 'meme') return String(fx.params.lib_id ?? 'meme').replace(/[-_]/g, ' ');
  if (fx.type === 'sfx') return sfxLabel(String(fx.params.lib_id ?? fx.params.kind ?? 'impacto'));
  if (typeof text === 'string' && text) return text;
  // Sem texto próprio, o que pula é a palavra dita.
  if (fx.type === 'text_pop' && !fx.at.startsWith('@')) return fx.at.split('#')[0];
  return fxLabel(fx.type);
};

/* ------------------------------------------------------------------ */
/* Faixas com linhas (itens que se sobrepõem no tempo)                  */
/* ------------------------------------------------------------------ */

export type Laned<T> = { item: T; lane: number };

/** Distribui os itens em até `max` linhas sem sobrepor (o que não cabe vai para a que acaba primeiro). */
export const layLanes = <T,>(items: T[], span: (item: T) => [number, number], max: number): { rows: Laned<T>[]; lanes: number } => {
  const ends: number[] = [];
  const rows = [...items]
    .sort((a, b) => span(a)[0] - span(b)[0])
    .map((item) => {
      const [from, to] = span(item);
      let lane = ends.findIndex((end) => end <= from);
      if (lane < 0) lane = ends.length < max ? ends.length : ends.indexOf(Math.min(...ends));
      ends[lane] = to;
      return { item, lane };
    });
  return { rows, lanes: Math.max(1, ends.length) };
};

/* ------------------------------------------------------------------ */
/* Busca                                                               */
/* ------------------------------------------------------------------ */

export type Hit = { t: number; kind: 'fala' | 'tela' | 'material'; scene: string; before: string; match: string; after: string };

/** Procura na fala, nos textos da tela e no material. */
export const search = (ix: EditorIndex, query: string, limit = 60): Hit[] => {
  const q = norm(query);
  if (q.length < 2) return [];
  const hits: Hit[] = [];
  const keys = ix.words.map((w) => norm(w.text));
  const size = q.split(' ').length;
  for (let i = 0; i < keys.length && hits.length < limit; i++) {
    if (!keys.slice(i, i + size).join(' ').startsWith(q)) continue;
    const text = (a: number, b: number) => ix.words.slice(Math.max(0, a), b).map((w) => w.text).join(' ');
    hits.push({ t: ix.words[i].t, kind: 'fala', scene: ix.words[i].scene, before: text(i - 4, i), match: text(i, i + size), after: text(i + size, i + size + 5) });
  }
  const push = (kind: Hit['kind'], scene: EditorScene, t: number, text: string) => {
    if (hits.length < limit && norm(text).includes(q)) hits.push({ t, kind, scene: scene.id, before: '', match: text, after: '' });
  };
  for (const x of ix.texts) push('tela', x.scene, x.t, x.text);
  for (const x of ix.popTexts) push('tela', x.scene, x.fx.t, fxTitle(x.fx));
  for (const x of ix.memes) push('tela', x.scene, x.fx.t, fxTitle(x.fx));
  for (const scene of ix.view.scenes) {
    if (scene.material.type === 'media') push('material', scene, scene.t, scene.material.title);
    else if (scene.material.type === 'ai') push('material', scene, scene.t, scene.material.prompt);
    for (const shot of scene.shots) if (shot.desc) push('material', scene, shot.t, shot.desc);
  }
  return hits;
};

/* ------------------------------------------------------------------ */
/* De onde vêm as imagens                                              */
/* ------------------------------------------------------------------ */

export const provShare = (ix: EditorIndex): { prov: Prov; seconds: number; share: number }[] => {
  const by = new Map<Prov, number>();
  let total = 0;
  for (const list of ix.shots.values())
    for (const shot of list) {
      by.set(shot.prov, (by.get(shot.prov) ?? 0) + shot.dur);
      total += shot.dur;
    }
  return [...by.entries()]
    .map(([prov, seconds]) => ({ prov, seconds, share: total ? seconds / total : 0 }))
    .sort((a, b) => b.seconds - a.seconds);
};
