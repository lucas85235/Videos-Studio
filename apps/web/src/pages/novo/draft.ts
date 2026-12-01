// Rascunho do vídeo novo. Sem useBlocker (BrowserRouter): qualquer navegação dentro do app desmontaria o formulário.
// O rascunho fica no localStorage e volta quando a página abre de novo.
import type { VoiceChoice } from '../../api';
import { isBoolean, isStringArray, readLocal, writeLocal } from '../../shell/data';
import { formatRelative } from '../../ui';
import { type FormatMemory, isFormatMemory, isObj, isStr, isVoice } from './styleChoice';

const DRAFT_KEY = 'vulto.rascunhoNovoProjeto';

export const DEFAULT_PRIMARY = 'pt-BR';
/** Limite do backend (CreateProject.title). */
export const TITLE_MAX = 200;

/** O que o usuário já escolheu à mão: o canal não sobrescreve. */
export type Touched = { style: boolean; langs: boolean; format: boolean };

export type Draft = {
  title: string;
  topic: string;
  brief: string;
  styleId: string;
  channelId: string;
  primary: string;
  extras: string[];
  autopilot: boolean;
  voice: VoiceChoice | null;
  /** A voz do rascunho veio do padrão do canal. */
  voiceFromChannel: boolean;
  touched: Touched;
  /** O que estava escolhido no outro formato. */
  formats: FormatMemory;
  savedAt: string;
};

/** Como está guardado: os rascunhos antigos não têm `voiceFromChannel`, `touched.format` nem `formats`. */
type StoredDraft = Omit<Draft, 'voiceFromChannel' | 'touched' | 'formats'> & {
  voiceFromChannel?: boolean;
  touched: Omit<Touched, 'format'> & { format?: boolean };
  formats?: unknown;
};

const isDraft = (v: unknown): v is StoredDraft => {
  if (!isObj(v)) return false;
  const touchedOk =
    isObj(v.touched) && isBoolean(v.touched.style) && isBoolean(v.touched.langs) && (v.touched.format === undefined || isBoolean(v.touched.format));
  return (
    isStr(v.title) &&
    isStr(v.topic) &&
    isStr(v.brief) &&
    isStr(v.styleId) &&
    isStr(v.channelId) &&
    isStr(v.primary) &&
    v.primary.length > 0 &&
    isStringArray(v.extras) &&
    isBoolean(v.autopilot) &&
    (v.voice === null || isVoice(v.voice)) &&
    (v.voiceFromChannel === undefined || isBoolean(v.voiceFromChannel)) &&
    touchedOk &&
    isStr(v.savedAt)
  );
};

export const readDraft = (): Draft | null => {
  const draft = readLocal<StoredDraft | null>(DRAFT_KEY, null, (v): v is StoredDraft | null => isDraft(v));
  if (!draft) return null;
  return {
    ...draft,
    voiceFromChannel: draft.voiceFromChannel ?? false,
    touched: { ...draft.touched, format: draft.touched.format ?? false },
    formats: isFormatMemory(draft.formats) ? draft.formats : {},
  };
};

export const writeDraft = (draft: Draft) => writeLocal(DRAFT_KEY, draft);

export const removeDraft = () => {
  try {
    window.localStorage.removeItem(DRAFT_KEY);
  } catch {
    /* sem armazenamento: nada a apagar */
  }
};

/** O rascunho tem algo que o usuário pôs em "Mais opções" (a seção fechada esconderia). */
export const usesExtraOptions = (draft: Draft) =>
  Boolean(draft.title.trim() || draft.brief.trim() || draft.touched.langs || (draft.voice && !draft.voiceFromChannel) || !draft.autopilot);

/** Para completar "salvo …": "agora há pouco", "há 5 min", "ontem", "em 12 nov". */
export const savedWhen = (iso: string) => {
  const rel = formatRelative(iso);
  if (!rel || /^(em |amanhã|agora)/.test(rel)) return 'agora há pouco';
  return /^(há|ontem)/.test(rel) ? rel : `em ${rel}`;
};
