/* Estado da Timeline: a tela carregada, a seleção, o relógio do player, as edições (em fila, uma por vez), o desfazer e a
 * atualização automática do som. Os componentes leem tudo por `useEditor()`. */
import type { PlayerRef } from '@remotion/player';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { ApiError, type Job, type ProjectDetail } from '../../api';
import { type EditorView, type EditResult, editorApi, editorKey, type PlanEstimate } from '../../apiEditor';
import { useProject, useStartJob } from '../ProjectPage';
import { langLabel } from '../../labels';
import { awaitingScenes, docJobRunning, isActive } from '../project/core/model';
import { buildToken, TIMELINE_JOB_KINDS } from '../project/delivery/shared';
import { buildIndex, type EditorIndex, findFx, findShot, fxLabel, Moved, plural, sameSelection, sceneAt, type Selection } from './model';

/* ------------------------------------------------------------------ */
/* Relógio do player                                                   */
/* ------------------------------------------------------------------ */

type Listener = () => void;

/** O instante do player, fora do estado do React: a 30 quadros por segundo, só quem assina se redesenha. */
export class Clock {
  t = 0;
  playing = false;
  rate = 1;
  private player: PlayerRef | null = null;
  private fps = 30;
  private frames = 1;
  private listeners = new Set<Listener>();
  /** Instante a mostrar quando o player (re)montar. */
  private pending: number | null = null;

  subscribe = (listener: Listener) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  private emit() {
    this.listeners.forEach((l) => l());
  }

  attach(player: PlayerRef, fps: number, frames: number) {
    this.player = player;
    this.fps = fps;
    this.frames = frames;
    const onFrame = (e: { detail: { frame: number } }) => {
      this.t = e.detail.frame / this.fps;
      this.emit();
    };
    const onState = () => {
      this.playing = player.isPlaying();
      this.emit();
    };
    player.addEventListener('frameupdate', onFrame);
    player.addEventListener('play', onState);
    player.addEventListener('pause', onState);
    player.addEventListener('ended', onState);
    if (this.pending !== null || Math.abs(player.getCurrentFrame() / fps - this.t) > 0.5 / fps) this.seek(this.pending ?? this.t);
    return () => {
      player.removeEventListener('frameupdate', onFrame);
      player.removeEventListener('play', onState);
      player.removeEventListener('pause', onState);
      player.removeEventListener('ended', onState);
      if (this.player === player) this.player = null;
      this.playing = false;
    };
  }

  seek = (t: number) => {
    // Antes de o player montar não se sabe o tamanho do vídeo: guarda o pedido e aplica quando ele chegar.
    if (!this.player) {
      this.t = Math.max(0, t);
      this.pending = this.t;
    } else {
      const frame = Math.min(this.frames - 1, Math.max(0, Math.round(t * this.fps)));
      this.t = frame / this.fps;
      this.pending = null;
      this.player.seekTo(frame);
    }
    this.emit();
  };
  toggle = (event?: React.SyntheticEvent) => {
    if (!this.player) return;
    if (this.player.isPlaying()) this.player.pause();
    else {
      if (this.t >= (this.frames - 2) / this.fps) this.seek(0);
      this.player.play(event);
    }
  };
  pause = () => this.player?.pause();
}

/** Assina o relógio por um valor derivado: só redesenha quando ele muda. */
export const useClock = <T,>(clock: Clock, pick: (t: number, playing: boolean) => T): T =>
  useSyncExternalStore(clock.subscribe, () => pick(clock.t, clock.playing));

/* ------------------------------------------------------------------ */
/* Desfazer                                                            */
/* ------------------------------------------------------------------ */

/** Versões para voltar e refazer. Fica fora do componente: sair da Timeline e voltar não perde o desfazer. `head` é a
 * versão em que a Timeline deixou o projeto: se ele mudou por fora depois disso (outra aba, um job), voltar a uma versão
 * de antes apagaria essa mudança, então o desfazer recomeça do zero. */
type History = { undo: number[]; redo: number[]; head: number };
const histories = new Map<string, History>();
const historyOf = (projectId: string, version: number): History => {
  const kept = histories.get(projectId);
  if (kept && kept.head === version) return kept;
  const fresh: History = { undo: [], redo: [], head: version };
  histories.set(projectId, fresh);
  return fresh;
};
const MAX_UNDO = 100;

/* ------------------------------------------------------------------ */
/* Contexto                                                            */
/* ------------------------------------------------------------------ */

/** Situação do som: a imagem da Timeline está sempre em dia; o som é o da última prévia. */
export type SoundState =
  | { kind: 'ok' }
  /** As cenas ainda esperam a conferência: é a aprovação delas (aba Cenas) que gera as imagens. `soon`: o som de
   * rascunho ainda vai sair. */
  | { kind: 'gate'; soon: boolean }
  /** `known`: o custo já foi conferido. */
  | { kind: 'stale'; auto: boolean; cost: string | null; known: boolean }
  | { kind: 'running'; job: Job }
  | { kind: 'failed'; error: string };

type Base = { version: number; lang: string };

/** Aviso curto em cima do vídeo (o aviso do app, no canto, cobriria a timeline). */
export type Notice = { tone?: 'good' | 'info' | 'warn' | 'bad'; title: string; description?: string; undo?: boolean; ms?: number };

/** `after`: o que fica selecionado; `done`: o aviso de que deu certo. */
export type EditThen = { after?: (result: EditResult) => Selection | void; done?: (result: EditResult) => Notice | void };

export type Editor = {
  projectId: string;
  lang: string;
  setLang: (lang: string) => void;
  detail: ProjectDetail;
  view: EditorView;
  ix: EditorIndex;
  clock: Clock;
  sel: Selection;
  select: (sel: Selection, opts?: { seek?: boolean }) => void;
  /** Modo da timeline: só as faixas do dia a dia, ou todas. */
  full: boolean;
  setFull: (on: boolean) => void;
  /** Uma edição está sendo gravada. */
  saving: boolean;
  /** Por que não dá para editar agora (um trabalho vai regravar o documento); null: pode. */
  blocked: string | null;
  /** Uma edição da Timeline. `run` recebe a tela do momento em que ela roda (a fila pode ter mudado a que o usuário viu):
   * é nela que se acha de novo o que ele pegou (`wordNow`, `findFx`). */
  edit: (run: (base: Base, view: EditorView) => Promise<EditResult>, then?: EditThen) => Promise<boolean>;
  ops: (ops: Record<string, unknown>[], message: string) => Promise<boolean>;
  /** Edição por outra rota (fundo, trilha): faz, guarda no desfazer e recarrega a tela. */
  other: (run: () => Promise<unknown>) => Promise<boolean>;
  undo: () => void;
  redo: () => void;
  canUndo: boolean;
  canRedo: boolean;
  sound: SoundState;
  refreshSound: () => void;
  /** O que a atualização da prévia gastaria; null: nada. */
  checkCost: () => Promise<string | null>;
  /** O painel "Pedir à IA" está aberto. */
  asking: boolean;
  setAsking: (on: boolean) => void;
  /** Aba da biblioteca de mídia aberta. */
  bin: BinTab;
  setBin: (tab: BinTab) => void;
  /** Painéis no celular e em janela estreita. */
  panel: 'bin' | 'inspector' | null;
  setPanel: (panel: 'bin' | 'inspector' | null) => void;
  reload: () => Promise<void>;
  notice: Notice | null;
  notify: (notice: Notice | null) => void;
};

export type BinTab = 'videos' | 'pool' | 'memes' | 'audio';

const EditorContext = createContext<Editor | null>(null);
export const useEditor = (): Editor => {
  const value = useContext(EditorContext);
  if (!value) throw new Error('useEditor fora da Timeline');
  return value;
};
export const EditorProvider = EditorContext.Provider;

const BLOCKED = 'Um trabalho está regravando o roteiro ou as cenas: espere ele terminar para editar (a edição seria desfeita).';
/** Os cortes e os efeitos são presos às palavras do idioma principal; os outros idiomas acompanham. */
const foreignReason = (primary: string) => `Só para ver: edite em ${langLabel(primary)}, e este idioma acompanha.`;
/** Espera sem editar antes de atualizar o som sozinho. */
const SOUND_IDLE_MS = 5000;
/** Espera ao abrir a tela sem som, antes de gravar o de rascunho. */
const SOUND_OPEN_MS = 600;
/** A versão que a IA grava ainda chega um pouco depois de o painel dela fechar. */
const ASK_GRACE_MS = 10_000;

/** A seleção na tela nova. `from` é a tela em que ela foi feita: nesta, o efeito e o plano podem ter outra posição. */
const still = (view: EditorView, from: EditorView, sel: Selection): Selection => {
  if (!sel || view === from) return sel;
  if (sel.type === 'segment') return view.segments.some((s) => s.id === sel.id) ? sel : null;
  if (sel.type === 'text') return view.scenes.some((s) => s.id === sel.scene) ? sel : null;
  if (sel.type === 'fx') {
    const scene = from.scenes.find((s) => s.id === sel.scene);
    const fx = scene?.fx.find((f) => f.i === sel.i);
    const found = scene && fx ? findFx(view, scene, fx) : null;
    return found ? { type: 'fx', scene: found.scene.id, i: found.fx.i } : null;
  }
  if (sel.type === 'scene') {
    const scene = view.scenes.find((s) => s.id === sel.id);
    if (!scene || sel.shot === undefined) return scene ? sel : null;
    const shot = from.scenes.find((s) => s.id === sel.id)?.shots.find((s) => s.i === sel.shot);
    const found = shot ? findShot(scene, shot) : null;
    return found ? { ...sel, shot: found.i } : { type: 'scene', id: sel.id };
  }
  return sel;
};

/** O que a edição deixou para trás, para juntar ao aviso dela. */
const droppedText = (dropped: string[]): { title: string; text: string } | null => {
  if (!dropped.length) return null;
  const shots = dropped.filter((d) => d === 'shot').length;
  const fx = dropped.filter((d) => d !== 'shot');
  const names = [...new Set(fx)].map((t) => fxLabel(t).toLowerCase()).join(', ');
  const what = [fx.length ? plural(fx.length, 'efeito', 'efeitos') : '', shots ? plural(shots, 'plano seu', 'planos seus') : ''].filter(Boolean).join(' e ');
  const why = [fx.length ? `apontava para outra imagem: ${names}` : '', shots ? 'ficou fora da cena' : ''].filter(Boolean).join('; ');
  return { title: `${what} ${dropped.length === 1 ? 'saiu' : 'saíram'}`, text: `(${why})` };
};

const costOf = (p: PlanEstimate): string | null => {
  const parts: string[] = [];
  if (p.images_missing.length) parts.push(plural(p.images_missing.length, 'imagem nova', 'imagens novas'));
  // A voz local (a da prévia) é grátis; o idioma sem voz local grava com a voz do estilo.
  if (p.tts_missing.length && !p.tts_local) parts.push(plural(p.tts_missing.length, 'trecho com a voz paga', 'trechos com a voz paga'));
  return parts.length ? `gasta cota: ${parts.join(' e ')}` : null;
};

/* ------------------------------------------------------------------ */
/* Carregar e editar                                                   */
/* ------------------------------------------------------------------ */

export const useEditorView = (projectId: string, lang: string | null) => {
  const project = useProject(projectId);
  const doc = project.data?.doc;
  const shown = lang && doc?.languages.includes(lang) ? lang : (doc?.primary_language ?? null);
  const token = project.data ? buildToken(project.data.outputs.preview, project.data.jobs, [...TIMELINE_JOB_KINDS, 'sound']) : '';
  const view = useQuery({
    queryKey: editorKey(projectId, shown ?? ''),
    queryFn: () => editorApi.get(projectId, shown as string),
    enabled: shown !== null,
    retry: false,
    staleTime: Infinity,
    // Voltar à Timeline mostra na hora a tela guardada e confere se o projeto mudou nas outras abas.
    refetchOnMount: 'always',
    refetchOnWindowFocus: false,
  });
  // Prévia ou render novos, ou versão nova gravada por fora (outra aba, um job): monta a tela de novo.
  const { refetch } = view;
  const seen = useRef(token);
  const current = project.data?.project.current_version;
  const version = view.data?.version;
  // Uma tentativa por versão nova: se a tela não montar (cenas apagadas, estilo removido), não fica tentando.
  const tried = useRef(0);
  useEffect(() => {
    if (!token || seen.current === token) return;
    const first = !seen.current;
    seen.current = token;
    if (!first) void refetch();
  }, [token, refetch]);
  useEffect(() => {
    if (!current || !version || current <= version || view.isFetching || tried.current === current) return;
    tried.current = current;
    void refetch();
  }, [current, version, view.isFetching, refetch]);
  return { project, view, lang: shown, fresh: view.isFetchedAfterMount };
};

/** `fresh`: a tela já foi conferida com o servidor desde que abriu (a guardada pode ser de antes de uma mudança de fora). */
export const useEditorState = (projectId: string, lang: string, setLang: (lang: string) => void, detail: ProjectDetail, view: EditorView, fresh: boolean): Editor => {
  const client = useQueryClient();
  const startJob = useStartJob(projectId);
  const [clock] = useState(() => new Clock());
  const [sel, setSel] = useState<Selection>(null);
  const [full, setFull] = useState(() => localStorage.getItem('vulto.timeline.completo') === '1');
  const [bin, setBin] = useState<BinTab>('videos');
  const [panel, setPanel] = useState<'bin' | 'inspector' | null>(null);
  const [saving, setSaving] = useState(0);
  const [, bump] = useState(0);
  const [notice, notify] = useState<Notice | null>(null);
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => notify(null), notice.ms ?? (notice.tone === 'bad' ? 9000 : 4500));
    return () => window.clearTimeout(timer);
  }, [notice]);
  const [history] = useState(() => historyOf(projectId, view.version));
  const ix = useMemo(() => buildIndex(view), [view]);

  // A tela mais nova (a edição que acabou de voltar já conta) e a que está desenhada, onde o usuário clica.
  const viewRef = useRef(view);
  viewRef.current = view;
  const drawn = useRef(view);
  drawn.current = view;
  /** A tela em que a seleção foi feita. */
  const basis = useRef(view);
  const foreign = lang !== detail.doc.primary_language;
  const blocked = foreign ? foreignReason(detail.doc.primary_language) : docJobRunning(detail) ? BLOCKED : null;
  const blockedRef = useRef(blocked);
  blockedRef.current = blocked;
  const jobsRef = useRef(detail.jobs);
  jobsRef.current = detail.jobs;

  useEffect(() => {
    const from = basis.current;
    basis.current = view;
    setSel((s) => {
      const next = still(view, from, s);
      return sameSelection(s, next) ? s : next;
    });
  }, [view]);

  const [asking, openAsking] = useState(false);
  const askedUntil = useRef(0);
  const setAsking = useCallback((on: boolean) => {
    askedUntil.current = on ? Infinity : Date.now() + ASK_GRACE_MS;
    openAsking(on);
  }, []);

  // Versão gravada por fora das edições daqui. A da IA (pedida nesta tela) entra no desfazer; a de outra aba ou de um job,
  // não: desfazer voltaria a uma versão de antes dela e a apagaria sem avisar.
  const mine = useRef(new Set<number>());
  const lastVersion = useRef(view.version);
  useEffect(() => {
    const before = lastVersion.current;
    if (view.version === before) return;
    lastVersion.current = view.version;
    history.head = view.version;
    if (mine.current.delete(view.version)) return;
    // O pedido à IA leva minutos: a versão dele entra no desfazer mesmo com o painel já fechado.
    const byAi = jobsRef.current.some((j) => j.kind === 'scene_ai' && j.result?.version === view.version);
    history.undo = (byAi || Date.now() < askedUntil.current) && view.version > before ? [...history.undo.slice(1 - MAX_UNDO), before] : [];
    history.redo = [];
    bump((n) => n + 1);
  }, [view.version, history]);

  const select = useCallback(
    (next: Selection, opts?: { seek?: boolean }) => {
      basis.current = drawn.current;
      setSel((prev) => (sameSelection(prev, next) ? prev : next));
      if (!next || opts?.seek === false || clock.playing) return;
      const v = viewRef.current;
      const span =
        next.type === 'scene'
          ? v.scenes.find((s) => s.id === next.id)
          : next.type === 'segment'
            ? v.segments.find((s) => s.id === next.id)
            : next.type === 'fx'
              ? v.scenes.find((s) => s.id === next.scene)?.fx.find((f) => f.i === next.i)
              : next.type === 'text'
                ? v.scenes.find((s) => s.id === next.scene)
                : undefined;
      if (span && (clock.t < span.t - 0.03 || clock.t >= span.t + span.dur)) clock.seek(span.t + Math.min(0.35, span.dur / 2));
    },
    [clock],
  );

  const setCompleto = useCallback((on: boolean) => {
    localStorage.setItem('vulto.timeline.completo', on ? '1' : '0');
    setFull(on);
  }, []);

  const reload = useCallback(async () => {
    await client.fetchQuery({ queryKey: editorKey(projectId, lang), queryFn: () => editorApi.get(projectId, lang), staleTime: 0 });
  }, [client, projectId, lang]);

  // O documento do projeto (as outras abas) é recarregado um pouco depois da última edição.
  const touched = useRef<number | undefined>(undefined);
  const touch = useCallback(() => {
    window.clearTimeout(touched.current);
    touched.current = window.setTimeout(() => void client.invalidateQueries({ queryKey: ['project', projectId] }), 1200);
  }, [client, projectId]);
  useEffect(
    () => () => {
      window.clearTimeout(touched.current);
      void client.invalidateQueries({ queryKey: ['project', projectId] });
    },
    [client, projectId],
  );

  // Última edição feita aqui: é ela que dispara a atualização automática do som.
  const [editedAt, setEditedAt] = useState(0);

  const fail = useCallback(
    async (error: unknown) => {
      if (error instanceof Moved) {
        notify({ tone: 'warn', title: 'Isso mudou enquanto a edição anterior gravava', description: 'Faça de novo.' });
        return;
      }
      if (error instanceof ApiError && error.status === 409 && error.message.includes('mudou por fora')) {
        await reload();
        notify({ tone: 'warn', title: 'O projeto mudou por fora desta tela', description: 'Recarreguei a Timeline. Faça a edição de novo.' });
        return;
      }
      notify({ tone: 'bad', title: 'Não deu para editar', description: error instanceof Error ? error.message : String(error) });
    },
    [reload],
  );

  // Uma edição por vez, na ordem em que foram feitas: cada uma parte da versão que a anterior gravou.
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const queue = useCallback(
    (work: () => Promise<boolean>): Promise<boolean> => {
      const next = chain.current.then(async () => {
        if (blockedRef.current) {
          notify({ tone: 'warn', title: 'Edição pausada', description: blockedRef.current });
          return false;
        }
        setSaving((n) => n + 1);
        try {
          return await work();
        } catch (error) {
          // O servidor pode cair bem na hora de recarregar: a fila continua, e a próxima edição tenta de novo.
          await fail(error).catch(() => notify({ tone: 'bad', title: 'Não deu para editar', description: 'O app não respondeu. Tente de novo.' }));
          return false;
        } finally {
          setSaving((n) => n - 1);
        }
      });
      chain.current = next.catch(() => false);
      return next;
    },
    [fail],
  );

  const commit = useCallback(
    (before: number, after: number) => {
      history.undo = [...history.undo.slice(1 - MAX_UNDO), before];
      history.redo = [];
      history.head = after;
      setEditedAt(Date.now());
      touch();
      bump((n) => n + 1);
    },
    [history, touch],
  );

  const edit = useCallback<Editor['edit']>(
    (run, then) =>
      queue(async () => {
        const shown = viewRef.current;
        const before = shown.version;
        const result = await run({ version: before, lang }, shown);
        if (result.version !== null) mine.current.add(result.version);
        client.setQueryData(editorKey(projectId, lang), result.view);
        viewRef.current = result.view;
        if (result.version !== null) {
          commit(before, result.version);
          const chosen = then?.after?.(result);
          if (chosen !== undefined) {
            basis.current = result.view;
            setSel(chosen as Selection);
          }
        }
        const done = then?.done?.(result);
        const lost = droppedText(result.dropped);
        if (lost) notify({ tone: 'info', undo: true, ...done, title: done?.title ?? lost.title, description: done ? [done.description, `${lost.title} ${lost.text}.`].filter(Boolean).join(' ') : lost.text, ms: 7000 });
        else if (done) notify(done);
        return true;
      }),
    [client, commit, lang, projectId, queue],
  );

  const other = useCallback<Editor['other']>(
    (run) =>
      queue(async () => {
        const before = viewRef.current.version;
        const saved = await run();
        if (saved && typeof saved === 'object' && 'version' in saved && typeof saved.version === 'number') mine.current.add(saved.version);
        await reload();
        const now = client.getQueryData<EditorView>(editorKey(projectId, lang));
        if (now) viewRef.current = now;
        if (now && now.version !== before) commit(before, now.version);
        return true;
      }),
    [client, commit, lang, projectId, queue, reload],
  );

  const ops = useCallback<Editor['ops']>((list, message) => other(() => editorApi.ops(projectId, list, message)), [other, projectId]);

  const travel = useCallback(
    (from: 'undo' | 'redo', to: 'undo' | 'redo') => {
      if (!fresh || !history[from].length) return;
      void queue(async () => {
        const target = history[from].pop();
        if (target === undefined) return false;
        const before = viewRef.current.version;
        try {
          const { version } = await editorApi.checkout(projectId, target);
          mine.current.add(version);
          history.head = version;
        } catch (error) {
          history[from].push(target);
          throw error;
        }
        history[to].push(before);
        await reload();
        const now = client.getQueryData<EditorView>(editorKey(projectId, lang));
        if (now) viewRef.current = now;
        setEditedAt(Date.now());
        touch();
        bump((n) => n + 1);
        return true;
      });
    },
    [client, fresh, history, lang, projectId, queue, reload, touch],
  );
  const undo = useCallback(() => travel('undo', 'redo'), [travel]);
  const redo = useCallback(() => travel('redo', 'undo'), [travel]);

  /* ---------------------------------------------------------------- */
  /* Som                                                               */
  /* ---------------------------------------------------------------- */

  const job = detail.jobs.find((j) => isActive(j) && ['preview', 'render', 'autopilot', 'sound'].includes(j.kind));
  const needs = view.audio.stale.length > 0 || view.pending.images > 0 || view.pending.background > 0;
  // A tela já está certa, mas a prévia salva (a que a aba Prévia mostra e o vídeo final pede em dia) é de antes da
  // última edição daqui: refaz por baixo, sem chamar a atenção.
  const behind = editedAt > 0 && (view.audio.sound_only || view.audio.preview_version !== view.version);
  // Quanto a prévia gastaria: só roda sozinha quando não gasta cota nenhuma.
  const planQuery = {
    queryKey: ['editor-plan', projectId, view.version, needs || behind],
    queryFn: () => editorApi.plan(projectId),
    staleTime: 30_000,
    retry: false,
  };
  const plan = useQuery({ ...planQuery, enabled: (needs || behind) && !job });
  const keepVoice = view.audio.voice === 'final';
  const cost = plan.data ? costOf(plan.data) : null;
  const checkCost = async () => costOf(await client.fetchQuery(planQuery));
  const free = Boolean(plan.data) && cost === null && !(plan.data?.direction_missing.length ?? 0);
  const voiceFree = plan.data?.tts_free === true;

  const [failedAt, setFailedAt] = useState<{ version: number; error: string } | null>(null);
  const lastJob = detail.jobs.filter((j) => j.kind === 'preview' && j.finished_at).sort((a, b) => (a.finished_at! < b.finished_at! ? 1 : -1))[0];
  const refreshSound = useCallback(() => {
    setFailedAt(null);
    startJob.mutate(
      // `quiet`: o aviso "Prévia pronta" a cada edição só atrapalharia (o andamento aparece na barra de cima).
      { kind: 'preview', payload: { quiet: true, ...(keepVoice ? { keep_voice: true } : {}) } },
      { onError: (error) => setFailedAt({ version: viewRef.current.version, error: error instanceof Error ? error.message : String(error) }) },
    );
  }, [keepVoice, startJob]);

  const jobFailed = lastJob?.status === 'failed' ? lastJob : null;
  // Depois de uma edição daqui, se a prévia não gasta cota (o plano ainda carregando conta como provável).
  const likely = needs && editedAt > 0 && (free || plan.isFetching);
  const gate = awaitingScenes(detail);
  // Uma vez por versão: se a prévia terminou e ainda falta algo, repetir não resolve (fica o botão Atualizar).
  const ran = useRef(0);
  const auto = ran.current !== view.version && (needs || behind) && free && !gate && editedAt > 0 && !job && !startJob.isPending && !failedAt && !(jobFailed && Date.parse(jobFailed.finished_at ?? '') > editedAt);
  useEffect(() => {
    if (!auto || saving) return;
    const wait = Math.max(0, SOUND_IDLE_MS - (Date.now() - editedAt));
    const timer = window.setTimeout(() => {
      ran.current = view.version;
      refreshSound();
    }, wait);
    return () => window.clearTimeout(timer);
    // `refreshSound` muda a cada render do startJob: o que importa é a edição e se pode.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auto, saving, editedAt, view.version]);

  // Som de rascunho: a narração local, a trilha e os efeitos, de graça e sem imagem. É o que faz a tela tocar antes de a
  // prévia existir (cenas por aprovar), ao abrir um projeto com o som velho e quando a prévia gastaria cota.
  const soundRan = useRef(0);
  const autoSound =
    view.audio.stale.length > 0 && voiceFree && (gate || !free || editedAt === 0) && soundRan.current !== view.version && !job && !startJob.isPending && !docJobRunning(detail);
  useEffect(() => {
    if (!autoSound || saving) return;
    const wait = editedAt ? Math.max(0, SOUND_IDLE_MS - (Date.now() - editedAt)) : SOUND_OPEN_MS;
    const timer = window.setTimeout(() => {
      soundRan.current = view.version;
      startJob.mutate({ kind: 'sound', payload: { quiet: true, lang } });
    }, wait);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoSound, saving, editedAt, view.version, lang]);

  const sound: SoundState = job
    ? { kind: 'running', job }
    : !needs
      ? { kind: 'ok' }
      : gate
        ? { kind: 'gate', soon: autoSound }
      : failedAt
        ? { kind: 'failed', error: failedAt.error }
        : { kind: 'stale', auto: likely && !jobFailed && ran.current !== view.version, cost, known: Boolean(plan.data) };

  return {
    projectId,
    lang,
    setLang,
    detail,
    view,
    ix,
    clock,
    sel,
    select,
    full,
    setFull: setCompleto,
    saving: saving > 0,
    blocked,
    edit,
    ops,
    other,
    undo,
    redo,
    canUndo: fresh && history.undo.length > 0,
    canRedo: fresh && history.redo.length > 0,
    sound,
    refreshSound,
    checkCost,
    asking,
    setAsking,
    bin,
    setBin,
    panel,
    setPanel,
    reload,
    notice,
    notify,
  };
};

/** A cena que está na tela agora (redesenha só quando ela muda). */
export const useCurrentSceneId = () => {
  const { clock, view } = useEditor();
  return useClock(clock, (t) => sceneAt(view, t)?.id ?? null);
};
