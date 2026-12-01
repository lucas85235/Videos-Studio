/* Revisão das cenas no modo simples: o vídeo tocando (com som) de um lado, as cenas do outro, uma caixa para pedir
 * mudança à IA e um botão que arruma tudo. O que é técnico (direção de arte, avisos, acervo, cartão por cartão) fica em
 * "Opções avançadas". */
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Check, ImageOff, Images, Lock, MonitorPlay, RotateCw, SquareChartGantt, TriangleAlert, Type } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, ApiError, type ProjectDetail } from '../../api';
import { type EditorScene, type EditorView, thumbUrl } from '../../apiEditor';
import { Button, buttonClass, ErrorBox, Loading, Skeleton, useConfirm, useToast } from '../../ui';
import { useActions } from '../editor/actions';
import { kindLabel, PROV, secs } from '../editor/model';
import { Stage } from '../editor/Stage';
import { EditorProvider, useCurrentSceneId, useEditor, useEditorState, useEditorView } from '../editor/state';
import { SwapDialogProvider } from '../editor/SwapDialog';
import { approveKey, useJobStarting, useStartJob } from '../ProjectPage';
import { useUnsavedCount } from '../project/core/drafts';
import { awaitingScenes, DIRECTION_MISSING_REASON, directionMissing, DOC_BUSY_REASON, docJobRunning, gatesOf, quotaMinutes, STYLE_MISSING_REASON } from '../project/core/model';
import { usePreviewPlan } from '../project/core/usePreviewPlan';
import type { ProjectTab } from '../project/types';
import { AskBox, GapBar } from './AskAi';
import { PickMaterial } from './PickMaterial';

const GAP_TEXT = { texto: 'Sem imagem', banco: 'Foto de banco', ia: 'Imagem de IA' } as const;

const speech = (scene: EditorScene) => scene.words.map((w) => w.text).join(' ');

/* ------------------------------------------------------------------ */
/* Cena na lista                                                       */
/* ------------------------------------------------------------------ */

const Thumb: React.FC<{ scene: EditorScene; tall: boolean }> = ({ scene, tall }) => {
  const box = `relative shrink-0 overflow-hidden rounded-md bg-raised ${tall ? 'h-16 w-11' : 'h-14 w-24'}`;
  const file = scene.video ?? scene.src;
  if (file)
    return (
      <span className={box}>
        <img src={thumbUrl(file, 128, scene.video ? 0.4 : undefined)} alt="" loading="lazy" className="h-full w-full object-cover" />
      </span>
    );
  const text = scene.card.value || scene.overlay || scene.card.headline || '';
  return (
    <span className={`${box} flex items-center justify-center p-1 text-center`}>
      {text ? <span className="line-clamp-3 text-[10px] font-semibold leading-tight text-muted">{text}</span> : scene.material.type === 'ai' ? <ImageOff size={14} aria-hidden="true" className="text-subtle" /> : <Type size={14} aria-hidden="true" className="text-subtle" />}
    </span>
  );
};

/** De onde vem o que a cena mostra, em poucas palavras. */
const origin = (scene: EditorScene): string => {
  const m = scene.material;
  if (m.type === 'media') return m.video ? `${PROV[m.prov].label} · vídeo` : PROV[m.prov].label;
  if (m.type === 'ai') return m.missing ? 'IA (gera ao aprovar)' : 'IA';
  if (m.type === 'fixed') return 'Imagem fixa';
  return kindLabel(scene.kind);
};

const Row: React.FC<{ scene: EditorScene; active: boolean; tall: boolean; onSwap: (scene: EditorScene) => void }> = ({ scene, active, tall, onSwap }) => {
  const { clock, projectId } = useEditor();
  const ref = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (!active) return;
    // Só rola a lista (nunca a página) para a cena que está tocando ficar à vista.
    const el = ref.current;
    const list = el?.parentElement;
    if (!el || !list) return;
    const top = el.offsetTop - list.offsetTop;
    if (top < list.scrollTop || top + el.offsetHeight > list.scrollTop + list.clientHeight) list.scrollTo({ top: Math.max(0, top - list.clientHeight / 3), behavior: 'smooth' });
  }, [active]);
  return (
    <li ref={ref} className={`rounded-lg border transition-colors ${active ? 'border-accent bg-raised' : 'border-transparent hover:bg-raised/60'}`}>
      <button type="button" aria-current={active || undefined} onClick={() => clock.seek(scene.t + 0.02)} className="flex w-full items-center gap-3 p-1.5 text-left">
        <Thumb scene={scene} tall={tall} />
        <span className="min-w-0 flex-1">
          <span className="line-clamp-2 text-[13px] leading-snug text-fg">
            <span className="font-semibold text-muted">{scene.n}.</span> {speech(scene) || 'Sem fala'}
          </span>
          <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-subtle">
            <span className="inline-flex items-center gap-1">
              <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: PROV[scene.prov].color }} />
              {origin(scene)}
            </span>
            <span className="tabular-nums">{secs(scene.dur)}</span>
            {scene.locked ? <Lock size={12} aria-label="Travada" /> : null}
            {scene.gap ? (
              <span className="inline-flex items-center gap-1 text-amber-200">
                <TriangleAlert size={12} aria-hidden="true" />
                {GAP_TEXT[scene.gap]}
              </span>
            ) : null}
          </span>
        </span>
      </button>
      {active ? (
        <div className="flex flex-wrap gap-1.5 px-1.5 pb-1.5">
          <Button size="sm" icon={Images} disabled={scene.locked} title={scene.locked ? 'A cena está travada' : undefined} onClick={() => onSwap(scene)}>
            Trocar imagem
          </Button>
          <Link to={`/projetos/${projectId}/timeline?cena=${scene.id}`} className={buttonClass({ size: 'sm', variant: 'ghost' })}>
            <SquareChartGantt size={14} aria-hidden="true" />
            Editar na Timeline
          </Link>
        </div>
      ) : null}
    </li>
  );
};

const SceneList: React.FC<{ tall: boolean }> = ({ tall }) => {
  const { view } = useEditor();
  const actions = useActions();
  const current = useCurrentSceneId();
  const [swap, setSwap] = useState<EditorScene | null>(null);
  return (
    <>
      <ol aria-label="Cenas" className="m-0 flex h-full list-none flex-col gap-1 overflow-y-auto p-0 pr-1">
        {view.scenes.map((scene) => (
          <Row key={scene.id} scene={scene} active={scene.id === current} tall={tall} onSwap={setSwap} />
        ))}
      </ol>
      {swap ? (
        <PickMaterial
          scene={swap}
          onClose={() => setSwap(null)}
          onPick={(payload) => {
            setSwap(null);
            void actions.swap(swap, payload, null);
          }}
        />
      ) : null}
    </>
  );
};

/* ------------------------------------------------------------------ */
/* Rodapé: refazer, Timeline e aprovar                                 */
/* ------------------------------------------------------------------ */

const Footer: React.FC<{ detail: ProjectDetail; busy: boolean; gaps: number; goTo?: (tab: ProjectTab) => void }> = ({ detail, busy, gaps, goTo }) => {
  const { doc, style } = detail;
  const client = useQueryClient();
  const confirm = useConfirm();
  const { toast } = useToast();
  const startJob = useStartJob(doc.id);
  const starting = useJobStarting(doc.id);
  const unsaved = useUnsavedCount(doc.id);
  const awaiting = awaitingScenes(detail);
  const lost = directionMissing(doc);
  const toFinal = !gatesOf(detail).preview;
  const plan = usePreviewPlan(detail);
  const missing = plan.data?.images_missing.length ?? 0;
  const approve = useMutation({
    mutationKey: approveKey(doc.id, 'storyboard'),
    mutationFn: () => api.post(`/api/projects/${doc.id}/approve`, { stage: 'storyboard', continue_pipeline: true }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['project', doc.id] });
      toast({ tone: 'good', title: 'Cenas aprovadas', description: toFinal ? 'Gerando as imagens, a prévia e o vídeo final.' : 'Gerando a prévia.' });
    },
  });
  const blocked = !style ? STYLE_MISSING_REASON : docJobRunning(detail) ? DOC_BUSY_REASON : busy || starting ? 'Espere o trabalho em andamento terminar.' : null;
  const approveBlocked = blocked ?? (lost ? DIRECTION_MISSING_REASON : unsaved.prompts ? 'Há um prompt não salvo nas opções avançadas.' : null);
  const redo = async () => {
    const ok = await confirm({
      title: 'Refazer todas as cenas?',
      description: 'A IA cria as cenas de novo a partir do roteiro. As de agora saem (as travadas ficam). Dá para voltar em Versões.',
      confirmLabel: 'Refazer',
    });
    if (ok) startJob.mutate({ kind: 'storyboard' });
  };
  // Um botão principal por vez: com cena sem imagem, é o "Ajustar tudo".
  const main = gaps ? 'secondary' : 'primary';
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="ghost" icon={RotateCw} disabled={Boolean(blocked)} title={blocked ?? undefined} busy={startJob.isPending} onClick={() => void redo()}>
          Refazer as cenas
        </Button>
        <Link to={`/projetos/${doc.id}/timeline`} className={buttonClass({ variant: 'ghost' })}>
          <SquareChartGantt size={16} aria-hidden="true" />
          Abrir na Timeline
        </Link>
        <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
          {awaiting ? (
            <>
              {missing ? <span className="text-[13px] text-subtle">{`Gera ${missing === 1 ? '1 imagem' : `${missing} imagens`} de IA (~${quotaMinutes(missing)} min)`}</span> : null}
              <Button variant={main} icon={Check} busy={approve.isPending} disabled={Boolean(approveBlocked)} title={approveBlocked ?? undefined} onClick={() => approve.mutate()}>
                Aprovar e gerar a prévia
              </Button>
            </>
          ) : detail.outputs.preview ? (
            <Button icon={MonitorPlay} onClick={() => goTo?.('preview')}>
              Ver a prévia
            </Button>
          ) : (
            <Button variant={main} icon={MonitorPlay} busy={startJob.isPending} disabled={Boolean(blocked)} title={blocked ?? undefined} onClick={() => startJob.mutate({ kind: 'preview' })}>
              Gerar a prévia
            </Button>
          )}
        </div>
      </div>
      {approveBlocked && approveBlocked !== blocked ? <p className="text-right text-[13px] text-amber-200">{approveBlocked}</p> : null}
      <ErrorBox
        error={approve.error ?? startJob.error}
        title={approve.error ? 'Não foi possível aprovar as cenas' : 'Não foi possível começar'}
        onClose={() => {
          approve.reset();
          startJob.reset();
        }}
      />
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Tela                                                                */
/* ------------------------------------------------------------------ */

/** A caixa de pedido com a cena que está no vídeo agora ("Só na cena 5"). */
const Ask: React.FC<{ detail: ProjectDetail }> = ({ detail }) => {
  const { view } = useEditor();
  const id = useCurrentSceneId();
  const scene = view.scenes.find((s) => s.id === id);
  return <AskBox detail={detail} scene={scene ? { id: scene.id, n: scene.n } : null} />;
};

const Body: React.FC<{ detail: ProjectDetail; busy: boolean; goTo?: (tab: ProjectTab) => void }> = ({ detail, busy, goTo }) => {
  const { view } = useEditor();
  const tall = view.height > view.width;
  return (
    // Numa tela de computador cabe tudo sem rolar a página: o vídeo de um lado, as cenas e o aprovar do outro. No vídeo
    // deitado sobra espaço embaixo do player: o pedido fica lá e a lista de cenas ganha a altura toda.
    <section
      aria-label="Revisão das cenas"
      className={`grid gap-4 lg:h-[calc(100dvh-12.5rem)] lg:min-h-[540px] ${tall ? 'lg:grid-cols-[minmax(300px,400px)_minmax(0,1fr)]' : 'lg:grid-cols-[minmax(0,1.3fr)_minmax(380px,1fr)]'}`}
    >
      <div className={`flex min-h-0 flex-col gap-3 ${tall ? '' : 'lg:overflow-y-auto'}`}>
        <div className={`flex min-h-0 flex-col overflow-hidden rounded-xl border border-line bg-black [&>section]:flex-1 ${tall ? 'flex-1 max-lg:h-[64vh]' : 'shrink-0 max-lg:aspect-video max-lg:min-h-72 lg:aspect-[16/10.4] lg:w-full'}`}>
          <Stage />
        </div>
        {tall ? null : <Ask detail={detail} />}
      </div>
      <div className="flex min-h-0 flex-col gap-3">
        {tall ? <Ask detail={detail} /> : null}
        <GapBar detail={detail} view={view} />
        <div className="min-h-0 flex-1 rounded-xl border border-line bg-card p-1.5 max-lg:h-[60vh]">
          <SceneList tall={tall} />
        </div>
        <Footer detail={detail} busy={busy} gaps={view.scenes.filter((s) => s.gap).length} goTo={goTo} />
      </div>
    </section>
  );
};

const Loaded: React.FC<{ detail: ProjectDetail; view: EditorView; lang: string; fresh: boolean; busy: boolean; goTo?: (tab: ProjectTab) => void }> = ({ detail, view, lang, fresh, busy, goTo }) => {
  const editor = useEditorState(detail.doc.id, lang, () => undefined, detail, view, fresh);
  return (
    <EditorProvider value={editor}>
      <SwapDialogProvider>
        <Body detail={detail} busy={busy} goTo={goTo} />
      </SwapDialogProvider>
    </EditorProvider>
  );
};

export const SceneReview: React.FC<{ detail: ProjectDetail; busy: boolean; goTo?: (tab: ProjectTab) => void }> = ({ detail, busy, goTo }) => {
  const { view, lang, fresh } = useEditorView(detail.doc.id, null);
  if (view.data && lang) return <Loaded key={`${detail.doc.id}-${lang}`} detail={detail} view={view.data} lang={lang} fresh={fresh} busy={busy} goTo={goTo} />;
  if (view.error)
    return <ErrorBox error={view.error} title={view.error instanceof ApiError && view.error.status === 409 ? 'Ainda não dá para mostrar as cenas' : 'Não foi possível abrir as cenas'} onRetry={() => void view.refetch()} />;
  return (
    <div className="flex flex-col gap-3">
      <Loading label="Abrindo as cenas…" className="sr-only" />
      <Skeleton className="h-12 rounded-xl" />
      <Skeleton className="h-96 rounded-xl" />
    </div>
  );
};
