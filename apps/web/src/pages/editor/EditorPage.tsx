/* A tela Timeline (`/projetos/:id/timeline`): tela cheia, com a mídia à esquerda, o vídeo no meio, os detalhes à direita e
 * as faixas embaixo. A imagem reflete cada edição na hora; o som é o do rascunho e se atualiza sozinho. */
import { ArrowLeft, Clapperboard, Film, Images, LayoutGrid, Redo2, SlidersHorizontal, Undo2, Volume2, Wand2, X } from 'lucide-react';
import React, { useCallback, useEffect, useRef } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ApiError, type ProjectDetail } from '../../api';
import type { AudioStale, EditorView, SceneAiResult } from '../../apiEditor';
import { usePageTitle } from '../../documentTitle';
import { Button, buttonClass, Empty, ErrorBox, IconButton, Loading, Page, Spinner, useConfirm } from '../../ui';
import { useAdvanced } from '../../shell/advanced';
import { useLiveJob } from '../../shell/data';
import { EditPanel } from '../project/delivery/EditPanel';
import { freshness, isActive, renderJobOf } from '../project/core/model';
import { LangSwitcher } from '../project/delivery/shared';
import { PROJECT_TAB_SLUGS } from '../project/types';
import { AskBox, useAskRunning } from '../scenes/AskAi';
import { useActions } from './actions';
import { Bin } from './Bin';
import './editor.css';
import { Inspector } from './Inspector';
import { sceneIndexAt } from './model';
import { Stage } from './Stage';
import { EditorProvider, useCurrentSceneId, useEditor, useEditorState, useEditorView } from './state';
import { SwapDialogProvider } from './SwapDialog';
import { Timeline } from './Timeline';

/* ------------------------------------------------------------------ */
/* Som                                                                 */
/* ------------------------------------------------------------------ */

const STALE: Record<AudioStale, string> = {
  preview: 'o som de rascunho ainda não saiu',
  voice: 'a fala mudou',
  sfx: 'os efeitos sonoros mudaram',
  drops: 'os silêncios da trilha mudaram',
  music: 'a trilha mudou',
};

const SoundChip: React.FC = () => {
  const { sound, view, refreshSound, checkCost, projectId } = useEditor();
  const job = useLiveJob(sound.kind === 'running' ? sound.job : null);
  const confirm = useConfirm();
  const why = [
    ...view.audio.stale.map((s) => STALE[s]),
    ...(view.pending.images ? [`${view.pending.images} imagem(ns) de IA por gerar`] : []),
    ...(view.pending.background ? ['vídeo de fundo por preparar'] : []),
  ].join('; ');
  const chip = 'inline-flex min-h-7 shrink-0 items-center gap-1.5 rounded-lg border px-2 text-xs whitespace-nowrap';
  if (sound.kind === 'running') {
    const now = job ?? sound.job;
    return (
      <span className={`${chip} border-line-strong text-muted`} title={now.message}>
        <Spinner />
        {now.kind === 'sound' ? 'Gravando o som' : now.kind === 'preview' ? 'Atualizando' : 'Trabalhando'} {Math.round(now.progress * 100)}%
      </span>
    );
  }
  if (sound.kind === 'ok')
    return (
      <span className={`${chip} border-line text-muted max-md:hidden`} title="A imagem e o som da tela são os do vídeo de agora">
        <span aria-hidden="true" className="h-2 w-2 rounded-full bg-emerald-400" />
        Tudo em dia
      </span>
    );
  if (sound.kind === 'gate' && sound.soon)
    return (
      <span className={`${chip} border-line text-muted max-md:hidden`} title="A narração de rascunho (voz local, grátis) está para sair">
        <Spinner />O som sai em instantes
      </span>
    );
  if (sound.kind === 'gate')
    return (
      <Link to={`/projetos/${projectId}?aba=cenas`} className={`${buttonClass({ size: 'sm' })} shrink-0`} title={`Falta: ${why || 'conferir as cenas'}. Na aba Cenas você gera as imagens e cria o vídeo.`}>
        {view.pending.images ? 'Gerar as imagens' : 'Conferir as cenas'}
      </Link>
    );
  const refresh = async () => {
    // O custo é conferido no clique: a tela pode ainda não ter a conta, e nada pago sai sem perguntar.
    const cost = await checkCost().catch(() => 'pode gastar cota: não deu para conferir');
    if (cost && !(await confirm({ title: 'Atualizar o som e as imagens?', description: `A atualização ${cost}.`, confirmLabel: 'Atualizar' }))) return;
    refreshSound();
  };
  const auto = sound.kind === 'stale' && sound.auto;
  // O que falta: o som, uma imagem de IA ou o vídeo de fundo (o resto da tela já está em dia).
  const what = view.audio.stale.length ? 'som' : view.pending.images ? 'imagem' : 'fundo';
  const idle = { som: 'Som desatualizado', imagem: 'Falta gerar imagem', fundo: 'Falta preparar o fundo' }[what];
  const soon = { som: 'O som atualiza em instantes', imagem: 'A imagem sai em instantes', fundo: 'O fundo aparece em instantes' }[what];
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5">
      <span className={`${chip} ${sound.kind === 'failed' ? 'border-red-400/40 text-red-300' : 'border-line text-muted'} max-lg:hidden`} title={sound.kind === 'failed' ? sound.error : why}>
        <span aria-hidden="true" className={`h-2 w-2 rounded-full ${sound.kind === 'failed' ? 'bg-red-400' : 'bg-amber-300'}`} />
        {sound.kind === 'failed' ? 'A atualização falhou' : auto ? soon : idle}
      </span>
      <Button
        size="sm"
        icon={Volume2}
        onClick={() => void refresh()}
        title={`Atualiza: ${why || 'som e imagens'}.${sound.kind !== 'stale' || !sound.known ? '' : sound.cost ? ` ${sound.cost[0].toUpperCase()}${sound.cost.slice(1)}.` : ' Não gasta cota.'}`}
      >
        Atualizar
      </Button>
    </span>
  );
};

/* ------------------------------------------------------------------ */
/* Pedir à IA                                                          */
/* ------------------------------------------------------------------ */

const AskPanel: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const { detail, lang, view, clock } = useEditor();
  const navigate = useNavigate();
  const id = useCurrentSceneId();
  const index = view.scenes.findIndex((s) => s.id === id);
  const current = index >= 0 ? { index, id: view.scenes[index].id, total: view.scenes.length } : null;
  const box = useRef<HTMLDivElement>(null);
  const advanced = useAdvanced();
  useEffect(() => {
    box.current?.querySelector('textarea')?.focus();
  }, []);
  return (
    <div
      ref={box}
      role="dialog"
      aria-label="Pedir uma mudança à IA"
      onKeyDown={(e) => {
        if (e.key === 'Escape') onClose();
        e.stopPropagation();
      }}
      className="absolute right-2 top-12 z-40 flex max-h-[70vh] w-[min(420px,calc(100vw-1rem))] flex-col gap-2 overflow-y-auto rounded-xl border border-line-strong bg-card p-3 shadow-2xl shadow-black/60"
    >
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-bold">Pedir à IA</h2>
        <IconButton size="sm" label="Fechar" icon={X} onClick={onClose} />
      </div>
      <AskBox detail={detail} scene={current ? { id: current.id, n: current.index + 1 } : null} />
      {advanced ? (
        <details>
          <summary className="cursor-pointer text-xs text-muted hover:text-fg">Ver a proposta antes de aplicar</summary>
      <EditPanel
        detail={detail}
        lang={lang}
        currentScene={current}
        getCurrentScene={() => {
          const k = sceneIndexAt(view, clock.t);
          const scene = view.scenes[k];
          return scene ? { index: k, id: scene.id, total: view.scenes.length } : null;
        }}
        sceneIndex={(sceneId) => view.scenes.findIndex((s) => s.id === sceneId)}
        onSeekScene={(k) => view.scenes[k] && clock.seek(view.scenes[k].t)}
        goTo={(tab) => navigate(`/projetos/${view.project_id}?aba=${PROJECT_TAB_SLUGS[tab]}`)}
      />
        </details>
      ) : null}
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Barra de cima                                                       */
/* ------------------------------------------------------------------ */

const TopBar: React.FC = () => {
  const ed = useEditor();
  const { asking, setAsking } = ed;
  const running = useAskRunning(ed.detail);
  // O pedido terminou com o painel fechado: o que ele fez aparece em cima do vídeo, com o Desfazer.
  const asked = useRef<string | null>(null);
  const { jobs } = ed.detail;
  const { notify } = ed;
  useEffect(() => {
    if (running) {
      asked.current = running.id;
      return;
    }
    const job = asked.current ? jobs.find((j) => j.id === asked.current) : undefined;
    if (!job || isActive(job)) return;
    asked.current = null;
    if (asking) return;
    const result = job.result as SceneAiResult | null;
    if (job.status === 'failed') notify({ tone: 'bad', title: 'O pedido à IA não deu certo', description: job.error ?? undefined });
    else if (job.status === 'done' && result?.summary) notify({ tone: result.version ? 'good' : 'info', title: result.summary, undo: Boolean(result.version), ms: 12_000 });
  }, [running, jobs, asking, notify]);
  const back = `/projetos/${ed.projectId}`;
  // Pronto (ou saindo): o botão mostra o vídeo. Senão, leva às cenas, onde ficam a voz, a trilha e o "Criar vídeo".
  const done = freshness(ed.detail).finalFresh || renderJobOf(ed.detail) !== null;
  return (
    <header className="ed-top relative flex items-center gap-2 border-b border-line bg-panel px-2.5">
      <Link to={`${back}?aba=cenas`} className={`${buttonClass({ variant: 'ghost', size: 'sm' })} shrink-0`} title="Voltar ao projeto">
        <ArrowLeft size={14} aria-hidden="true" />
        <span className="max-sm:sr-only">Projeto</span>
      </Link>
      <h1 className="min-w-0 truncate text-sm font-semibold">{ed.view.title}</h1>
      <LangSwitcher languages={ed.detail.doc.languages} value={ed.lang} onChange={ed.setLang} />
      <span className="flex-1" />
      {ed.saving ? (
        <span role="status" className="inline-flex items-center gap-1.5 text-xs text-subtle max-md:sr-only">
          <Spinner />
          Salvando
        </span>
      ) : null}
      <IconButton size="sm" label="Desfazer (Ctrl+Z)" icon={Undo2} disabled={!ed.canUndo || Boolean(ed.blocked)} onClick={ed.undo} />
      <IconButton size="sm" label="Refazer (Ctrl+Y)" icon={Redo2} disabled={!ed.canRedo || Boolean(ed.blocked)} onClick={ed.redo} />
      <SoundChip />
      <Button size="sm" icon={running ? undefined : Wand2} aria-expanded={asking} onClick={() => setAsking(!asking)} className="shrink-0 tabular-nums max-md:hidden">
        {running ? (
          <span className="inline-flex items-center gap-1.5">
            <Spinner />
            IA {Math.round(running.progress * 100)}%
          </span>
        ) : (
          'Pedir à IA'
        )}
      </Button>
      <Link to={`${back}?aba=${done ? 'video' : 'cenas'}`} className={`${buttonClass({ variant: 'primary', size: 'sm' })} shrink-0 max-sm:hidden`}>
        <Film size={14} aria-hidden="true" />
        {done ? 'Ver o vídeo' : 'Criar vídeo'}
      </Link>
      <span className="hidden gap-1 max-[1120px]:inline-flex">
        <IconButton size="sm" label="Mídia" icon={Images} aria-expanded={ed.panel === 'bin'} onClick={() => ed.setPanel(ed.panel === 'bin' ? null : 'bin')} />
        <IconButton size="sm" label="Detalhes" icon={SlidersHorizontal} aria-expanded={ed.panel === 'inspector'} onClick={() => ed.setPanel(ed.panel === 'inspector' ? null : 'inspector')} />
      </span>
      {asking ? <AskPanel onClose={() => setAsking(false)} /> : null}
    </header>
  );
};

/* ------------------------------------------------------------------ */
/* Atalhos                                                             */
/* ------------------------------------------------------------------ */

const typing = (el: EventTarget | null) =>
  el instanceof HTMLElement && (el.isContentEditable || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement || (el instanceof HTMLInputElement && el.type !== 'range' && el.type !== 'checkbox'));

const useShortcuts = (fit: React.RefObject<(() => void) | null>, reveal: React.RefObject<((t: number, close?: boolean) => void) | null>) => {
  const ed = useEditor();
  const actions = useActions();
  const latest = useRef({ ed, actions });
  latest.current = { ed, actions };
  useEffect(() => {
    // Quem usa o mouse espera que o espaço toque o vídeo, mesmo com o último botão clicado ainda em foco. Quem navega
    // pelo Tab espera que ele acione o botão.
    let tabbing = false;
    const onPointer = () => {
      tabbing = false;
    };
    const onKey = (e: KeyboardEvent) => {
      const { ed, actions } = latest.current;
      if (e.key === 'Tab') tabbing = true;
      const { clock, view } = ed;
      if (document.querySelector('dialog[open]')) return;
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();
      if (mod && key === 'f') {
        const box = document.querySelector<HTMLInputElement>('[data-search]');
        if (box) {
          e.preventDefault();
          box.focus();
          box.select();
        }
        return;
      }
      if (typing(e.target)) return;
      if (mod && key === 'z') {
        e.preventDefault();
        if (e.shiftKey) ed.redo();
        else ed.undo();
        return;
      }
      if (mod && key === 'y') {
        e.preventDefault();
        ed.redo();
        return;
      }
      if (mod || e.altKey) return;
      const range = e.target instanceof HTMLInputElement && e.target.type === 'range';
      const go = (t: number) => {
        e.preventDefault();
        clock.seek(t);
        reveal.current?.(clock.t);
      };
      const step = (by: number) => {
        const k = sceneIndexAt(view, clock.t);
        const scene = view.scenes[Math.min(view.scenes.length - 1, Math.max(0, k + by))];
        if (scene) go(scene.t + 0.001);
      };
      switch (e.key) {
        case ' ': {
          const el = document.activeElement;
          if (tabbing && el instanceof HTMLElement && el.matches('button, summary, a, [role=tab], [role=button]') && !el.closest('.ed-inner')) return;
          e.preventDefault();
          if (el instanceof HTMLButtonElement) el.blur();
          clock.toggle();
          break;
        }
        case 'ArrowRight':
        case 'ArrowLeft':
          if (range) return;
          go(clock.t + (e.key === 'ArrowRight' ? 1 : -1) * (e.shiftKey ? 1 : 1 / view.fps));
          break;
        case 'ArrowDown':
        case 'ArrowUp':
          if (range) return;
          step(e.key === 'ArrowDown' ? 1 : -1);
          break;
        case 'Home':
          if (range) return;
          go(0);
          break;
        case 'End':
          if (range) return;
          go(view.duration);
          break;
        case 'Delete':
        case 'Backspace':
          // Num controle deslizante ou numa caixa de marcar, apagar não é apagar a cena.
          if (e.target instanceof HTMLInputElement) return;
          e.preventDefault();
          actions.removeSelected();
          break;
        case 'Escape':
          ed.select(null);
          ed.setPanel(null);
          break;
        default:
          if (key === 's') actions.split();
          else if (key === 'f') fit.current?.();
      }
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('pointerdown', onPointer, true);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('pointerdown', onPointer, true);
    };
  }, [fit, reveal]);
};

/* ------------------------------------------------------------------ */
/* Tela                                                                */
/* ------------------------------------------------------------------ */

const Shell: React.FC = () => {
  const ed = useEditor();
  const fit = useRef<(() => void) | null>(null);
  const reveal = useRef<((t: number, close?: boolean) => void) | null>(null);
  useShortcuts(fit, reveal);
  const registerReveal = useCallback((fn: (t: number, close?: boolean) => void) => {
    reveal.current = fn;
  }, []);
  const registerZoom = useCallback((fns: { fit: () => void }) => {
    fit.current = fns.fit;
  }, []);
  // Escolheu um item fora da parte visível: a timeline vai até ele.
  const { sel, view, clock } = ed;
  useEffect(() => {
    if (!sel || clock.playing) return;
    const span =
      sel.type === 'scene'
        ? view.scenes.find((s) => s.id === sel.id)
        : sel.type === 'fx'
          ? view.scenes.find((s) => s.id === sel.scene)?.fx.find((f) => f.i === sel.i)
          : sel.type === 'text'
            ? view.scenes.find((s) => s.id === sel.scene)
            : sel.type === 'segment'
              ? view.segments.find((s) => s.id === sel.id)
              : undefined;
    if (span && clock.t >= span.t - 0.1 && clock.t <= span.t + span.dur + 0.1) reveal.current?.(clock.t);
    // Só ao trocar de seleção (a tela refeita por uma edição não deve rolar sozinha).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sel]);
  return (
    <div className="ed relative">
      <TopBar />
      <Bin />
      <Stage />
      <Inspector />
      <Timeline registerReveal={registerReveal} onZoomKey={registerZoom} />
    </div>
  );
};

type LoadedProps = { projectId: string; lang: string; setLang: (lang: string) => void; detail: ProjectDetail; view: EditorView; fresh: boolean };

const Loaded: React.FC<LoadedProps> = ({ projectId, lang, setLang, detail, view, fresh }) => {
  const editor = useEditorState(projectId, lang, setLang, detail, view, fresh);
  usePageTitle(`Timeline · ${view.title}`);
  // Abrir com ?cena=<id> (link das outras abas): começa nela.
  const [params] = useSearchParams();
  const wanted = params.get('cena');
  const { select, clock } = editor;
  const done = useRef(false);
  useEffect(() => {
    if (done.current) return;
    done.current = true;
    const scene = wanted ? view.scenes.find((s) => s.id === wanted) : undefined;
    if (!scene) return;
    clock.seek(scene.t + 0.05);
    select({ type: 'scene', id: scene.id }, { seek: false });
  }, [clock, select, view.scenes, wanted]);
  return (
    <EditorProvider value={editor}>
      <SwapDialogProvider>
        <Shell />
      </SwapDialogProvider>
    </EditorProvider>
  );
};

export const EditorPage: React.FC = () => {
  const { projectId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const { project, view, lang, fresh } = useEditorView(projectId, params.get('idioma'));
  const setLang = (next: string) =>
    setParams(
      (prev) => {
        const p = new URLSearchParams(prev);
        if (project.data && next === project.data.doc.primary_language) p.delete('idioma');
        else p.set('idioma', next);
        return p;
      },
      { replace: true },
    );
  if (project.data && view.data && lang)
    return <Loaded key={`${projectId}-${lang}`} projectId={projectId} lang={lang} setLang={setLang} detail={project.data} view={view.data} fresh={fresh} />;
  const error = project.error ?? view.error;
  if (!error) return <Loading label="Abrindo a timeline…" className="px-6 py-8" />;
  const missing = project.error instanceof ApiError && project.error.status === 404;
  const empty = view.error instanceof ApiError && view.error.status === 409;
  return (
    <Page width="narrow">
      {missing ? (
        <Empty
          icon={Clapperboard}
          title="Este projeto não existe mais"
          action={
            <Link to="/" className={buttonClass({ variant: 'primary' })}>
              Ver projetos
            </Link>
          }
        >
          Ele pode ter sido apagado.
        </Empty>
      ) : empty ? (
        <Empty
          icon={LayoutGrid}
          title="Ainda não há o que editar na timeline"
          action={
            <Link to={`/projetos/${projectId}`} className={buttonClass({ variant: 'primary' })}>
              Voltar ao projeto
            </Link>
          }
        >
          {(view.error as ApiError).message}
        </Empty>
      ) : (
        <ErrorBox error={error} title="Não foi possível abrir a timeline" onRetry={() => void (project.error ? project.refetch() : view.refetch())} />
      )}
    </Page>
  );
};
