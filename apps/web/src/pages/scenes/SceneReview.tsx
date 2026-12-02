/* As cenas são a única tela de revisão do vídeo: ele toca (com som) de um lado, as cenas ficam do outro, com uma caixa
 * para pedir mudança à IA, um botão que arruma tudo, a voz, a trilha e o "Criar vídeo". O que é técnico (direção de arte,
 * avisos, acervo, cortes, cartão por cartão) vem embaixo, em "Opções avançadas". */
import { ImageOff, Images, Lock, RotateCw, SquareChartGantt, TriangleAlert, Type } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiError, type ProjectDetail } from '../../api';
import { type EditorScene, type EditorView, thumbUrl } from '../../apiEditor';
import { Button, buttonClass, ErrorBox, Loading, Skeleton, useConfirm } from '../../ui';
import { useActions } from '../editor/actions';
import { kindLabel, PROV, secs } from '../editor/model';
import { Stage } from '../editor/Stage';
import { EditorProvider, useCurrentSceneId, useEditor, useEditorState, useEditorView } from '../editor/state';
import { SwapDialogProvider } from '../editor/SwapDialog';
import { useJobStarting, useStartJob } from '../ProjectPage';
import { DOC_BUSY_REASON, docJobRunning, STYLE_MISSING_REASON } from '../project/core/model';
import { LangSwitcher, useDeliveryLang } from '../project/delivery/shared';
import type { ProjectTab } from '../project/types';
import { AskBox, GapBar } from './AskAi';
import { CreateButton, SoundRows } from './Finish';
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
  if (m.type === 'ai') return m.missing ? 'IA (falta gerar)' : 'IA';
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
/* Rodapé: refazer, Timeline e criar o vídeo                           */
/* ------------------------------------------------------------------ */

/** Os caminhos que saem da revisão: refazer tudo ou a edição completa. */
const SideActions: React.FC<{ detail: ProjectDetail; busy: boolean }> = ({ detail, busy }) => {
  const { doc, style } = detail;
  const confirm = useConfirm();
  const startJob = useStartJob(doc.id);
  const starting = useJobStarting(doc.id);
  const blocked = !style ? STYLE_MISSING_REASON : docJobRunning(detail) ? DOC_BUSY_REASON : busy || starting ? 'Espere o trabalho em andamento terminar.' : null;
  const redo = async () => {
    const ok = await confirm({
      title: 'Refazer todas as cenas?',
      description: 'A IA cria as cenas de novo a partir do roteiro. As de agora saem (as travadas ficam). Dá para voltar em Versões.',
      confirmLabel: 'Refazer',
    });
    if (ok) startJob.mutate({ kind: 'storyboard' });
  };
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="ghost" icon={RotateCw} disabled={Boolean(blocked)} title={blocked ?? undefined} busy={startJob.isPending} onClick={() => void redo()}>
          Refazer as cenas
        </Button>
        <Link to={`/projetos/${doc.id}/timeline`} className={buttonClass({ variant: 'ghost' })}>
          <SquareChartGantt size={16} aria-hidden="true" />
          Abrir na Timeline
        </Link>
      </div>
      <ErrorBox className="basis-full" error={startJob.error} title="Não foi possível começar" onClose={() => startJob.reset()} />
    </>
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

const Body: React.FC<{ detail: ProjectDetail; busy: boolean; lang: string; goTo?: (tab: ProjectTab) => void }> = ({ detail, busy, lang, goTo }) => {
  const { view } = useEditor();
  const tall = view.height > view.width;
  // A escolha do idioma ocupa uma linha em cima: a revisão cede a altura dela.
  const height = detail.doc.languages.length > 1 ? 'lg:h-[calc(100dvh-15.75rem)]' : 'lg:h-[calc(100dvh-12.5rem)]';
  return (
    // Numa tela de computador cabe tudo sem rolar a página: o vídeo de um lado, as cenas e o criar do outro. No vídeo
    // deitado sobra espaço embaixo do player: o pedido fica lá e a lista de cenas ganha a altura toda.
    <section
      aria-label="Revisão das cenas"
      className={`grid grid-cols-1 gap-4 ${height} lg:min-h-[540px] ${tall ? 'lg:grid-cols-[minmax(300px,400px)_minmax(0,1fr)]' : 'lg:grid-cols-[minmax(0,1.3fr)_minmax(380px,1fr)]'}`}
    >
      <div className={`flex min-h-0 flex-col gap-3 ${tall ? '' : 'lg:overflow-y-auto'}`}>
        <div className={`flex min-h-0 flex-col overflow-hidden rounded-xl border border-line bg-black [&>section]:flex-1 ${tall ? 'flex-1 max-lg:h-[64vh] max-lg:flex-none' : 'shrink-0 max-lg:aspect-video max-lg:min-h-72 lg:aspect-[16/10.4] lg:w-full'}`}>
          <Stage />
        </div>
        {tall ? null : (
          <>
            <Ask detail={detail} />
            <SideActions detail={detail} busy={busy} />
          </>
        )}
      </div>
      <div className="flex min-h-0 flex-col gap-3">
        {tall ? <Ask detail={detail} /> : null}
        <GapBar detail={detail} view={view} />
        <div className="min-h-0 flex-1 rounded-xl border border-line bg-card p-1.5 max-lg:h-[60vh]">
          <SceneList tall={tall} />
        </div>
        <SoundRows detail={detail} busy={busy} lang={lang} />
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {tall ? <SideActions detail={detail} busy={busy} /> : null}
          <div className="ml-auto flex min-w-0 flex-1 flex-wrap items-center justify-end gap-x-3 gap-y-2 max-sm:basis-full">
            {/* Um botão principal por vez: com cena sem imagem, é o "Ajustar tudo". */}
            <CreateButton detail={detail} busy={busy} lang={lang} quiet={view.scenes.some((s) => s.gap)} goTo={goTo} />
          </div>
        </div>
      </div>
    </section>
  );
};

type Props = {
  detail: ProjectDetail;
  busy: boolean;
  goTo?: (tab: ProjectTab) => void;
  /** O que vem embaixo da revisão. `ready`: o vídeo está na tela (as ferramentas que andam junto com ele funcionam). */
  more?: (ready: boolean, lang: string) => React.ReactNode;
};

const Loaded: React.FC<Props & { view: EditorView; lang: string; setLang: (lang: string) => void; fresh: boolean }> = ({ detail, view, lang, setLang, fresh, busy, goTo, more }) => {
  const editor = useEditorState(detail.doc.id, lang, setLang, detail, view, fresh);
  return (
    <EditorProvider value={editor}>
      <SwapDialogProvider>
        <Body detail={detail} busy={busy} lang={lang} goTo={goTo} />
        {more?.(true, lang)}
      </SwapDialogProvider>
    </EditorProvider>
  );
};

export const SceneReview: React.FC<Props> = (props) => {
  const { detail, more } = props;
  const [wanted, setLang] = useDeliveryLang(detail.doc);
  const { view, lang, fresh } = useEditorView(detail.doc.id, wanted);
  // Fica fora da tela carregada: um idioma que não abre (tradução por fazer) não pode prender o usuário nele.
  const switcher =
    detail.doc.languages.length > 1 ? (
      <div className="flex">
        <LangSwitcher languages={detail.doc.languages} value={wanted} onChange={setLang} />
      </div>
    ) : null;
  return (
    <div className="flex flex-col gap-4">
      {switcher}
      {view.data && lang ? (
        <Loaded key={`${detail.doc.id}-${lang}`} {...props} view={view.data} lang={lang} setLang={setLang} fresh={fresh} />
      ) : view.error ? (
        <>
          <ErrorBox error={view.error} title={view.error instanceof ApiError && view.error.status === 409 ? 'Ainda não dá para mostrar as cenas' : 'Não foi possível abrir as cenas'} onRetry={() => void view.refetch()} />
          {more?.(false, wanted)}
        </>
      ) : (
        <>
          <Loading label="Abrindo as cenas…" className="sr-only" />
          <Skeleton className="h-12 rounded-xl" />
          <Skeleton className="h-96 rounded-xl" />
        </>
      )}
    </div>
  );
};
