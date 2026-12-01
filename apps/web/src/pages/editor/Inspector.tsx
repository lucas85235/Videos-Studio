/* O painel de detalhes, à direita: só os controles do item selecionado. Sem seleção, o resumo do vídeo. */
import { Film, Images, Lock, LockOpen, Repeat2, RotateCcw, Scissors, Sparkles, Trash2, TriangleAlert, X } from 'lucide-react';
import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { type LibraryMusic, MOOD_LABELS, api } from '../../api';
import { type EditorMaterial, type EditorScene, type EditorShot, type TextKey, thumbUrl } from '../../apiEditor';
import { useQuery } from '@tanstack/react-query';
import { CAMERA_LABELS, label, ROLE_LABELS, SCENE_KIND_LABELS, SHOT_SOURCE_LABELS, TRANSITION_LABELS } from '../../labels';
import { useAdvanced } from '../../shell/advanced';
import { Badge, Button, IconButton, SegmentedControl, useConfirm } from '../../ui';
import { GapBar } from '../scenes/AskAi';
import { useActions } from './actions';
import { AreaField, Choice, Fold, Row, Slider, TextField } from './fields';
import {
  CARD_KINDS,
  clock as clockText,
  coverOf,
  fxLabel,
  fxTitle,
  kindLabel,
  plural,
  PROV,
  provShare,
  secs,
  SFX_KIND,
  speechOf,
  TEXT_LABEL,
} from './model';
import { useEditor } from './state';
import { useWarnings } from './Timeline';
import { musicName } from './tracks';
import { TrimDialog } from './TrimDialog';

const Head: React.FC<{ title: string; children?: React.ReactNode }> = ({ title, children }) => {
  const { panel, setPanel } = useEditor();
  return (
    <div className="flex flex-wrap items-center gap-2">
      <h2 className="text-[15px] font-bold">{title}</h2>
      {children}
      <span className="flex-1" />
      {panel === 'inspector' ? <IconButton size="sm" label="Fechar os detalhes" icon={X} onClick={() => setPanel(null)} /> : null}
    </div>
  );
};

const ProvBadge: React.FC<{ prov: EditorScene['prov'] }> = ({ prov }) => (
  <span className="inline-flex items-center gap-1.5 rounded-md border border-line-strong px-1.5 py-0.5 text-xs text-muted">
    <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: PROV[prov].color }} />
    {PROV[prov].label}
  </span>
);

/* ------------------------------------------------------------------ */
/* Sem seleção: o vídeo                                                */
/* ------------------------------------------------------------------ */

const VideoPanel: React.FC = () => {
  const ed = useEditor();
  const { view, ix, select, clock, projectId } = ed;
  const warnings = useWarnings();
  const advanced = useAdvanced();
  const share = provShare(ix);
  const shots = [...ix.shots.values()].reduce((n, list) => n + list.length, 0);
  const own = share.find((s) => s.prov === 'own')?.seconds ?? 0;
  return (
    <>
      <Head title="Vídeo" />
      <p className="text-muted">
        {clockText(view.duration)} · {plural(view.scenes.length, 'cena', 'cenas')} · {plural(shots, 'plano', 'planos')}
        {own >= 0.5 ? (
          <>
            <br />
            {Math.round(own)} s de vídeo seu
          </>
        ) : null}
      </p>
      <p className="text-subtle">Clique num item da timeline: aqui aparecem só os controles dele.</p>
      <section className="flex flex-col gap-1.5" aria-label="De onde vêm as imagens">
        <h3 className="text-xs font-semibold text-muted">De onde vêm as imagens</h3>
        <div className="flex h-2.5 overflow-hidden rounded" role="img" aria-label={share.map((s) => `${PROV[s.prov].label} ${Math.round(s.share * 100)}%`).join(', ')}>
          {share.map((s) => (
            <div key={s.prov} style={{ width: `${s.share * 100}%`, background: PROV[s.prov].color }} />
          ))}
        </div>
        <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">
          {share.map((s) => (
            <span key={s.prov} className="inline-flex items-center gap-1.5">
              <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: PROV[s.prov].color }} />
              {PROV[s.prov].label} {Math.round(s.share * 100)}%
            </span>
          ))}
        </div>
      </section>
      <GapBar detail={ed.detail} view={view} compact />
      {warnings.length ? (
        <section className="flex flex-col gap-1" aria-label="Avisos">
          <h3 className="text-xs font-semibold text-muted">Avisos ({warnings.length})</h3>
          {warnings.map((w, k) => (
            <button
              key={k}
              type="button"
              onClick={() => {
                if (w.t === null) return;
                clock.seek(w.t + 0.05);
                if (w.scene) select({ type: 'scene', id: w.scene }, { seek: false });
              }}
              className="flex items-start gap-2 rounded-md border border-line px-2 py-1.5 text-left hover:bg-raised"
            >
              <TriangleAlert size={14} aria-hidden="true" className="mt-0.5 shrink-0 text-amber-200" />
              <span className="min-w-0 flex-1">
                {w.title}
                {w.detail ? <span className="text-subtle">: {w.detail}</span> : null}
              </span>
              {w.t !== null ? <span className="shrink-0 tabular-nums text-subtle">{clockText(w.t)}</span> : null}
            </button>
          ))}
        </section>
      ) : null}
      {view.warnings.length && advanced ? (
        <Fold title={`Notas da montagem (${view.warnings.length})`}>
          {view.warnings.map((w, k) => (
            <p key={k} className="text-muted">
              {w}
            </p>
          ))}
        </Fold>
      ) : null}
      <Fold title="Outras opções do vídeo">
        <Link className="text-muted underline underline-offset-2 hover:text-fg" to={`/projetos/${projectId}?aba=cenas`}>
          Refazer as cenas, acervo e fontes (aba Cenas)
        </Link>
        <Link className="text-muted underline underline-offset-2 hover:text-fg" to={`/projetos/${projectId}?aba=previa`}>
          Voz, pronúncia e checagem do áudio (aba Prévia)
        </Link>
        <Link className="text-muted underline underline-offset-2 hover:text-fg" to={`/projetos/${projectId}?aba=versoes`}>
          Histórico de versões
        </Link>
      </Fold>
    </>
  );
};

/* ------------------------------------------------------------------ */
/* Cena                                                                */
/* ------------------------------------------------------------------ */

const SceneThumb: React.FC<{ scene: EditorScene; shot?: number }> = ({ scene, shot }) => {
  const { ix } = useEditor();
  const blocks = ix.shots.get(scene.id) ?? [];
  const block = (shot !== undefined ? blocks.find((b) => b.i === shot) : undefined) ?? blocks[0];
  const url = block?.video ? thumbUrl(block.video, 240, block.clipIn + 0.2) : block?.src ? thumbUrl(block.src, 240) : null;
  return url ? (
    <img key={url} alt="" src={url} className="max-h-36 min-h-20 w-full rounded-lg bg-black object-contain" />
  ) : (
    <div className="grid h-20 w-full place-items-center rounded-lg border border-dashed border-line-strong text-xs text-subtle">
      {scene.material.type === 'ai' && scene.material.missing ? 'A imagem de IA ainda não foi gerada' : 'Sem imagem: fundo do estilo'}
    </div>
  );
};

const materialText = (m: EditorMaterial): string => {
  if (m.type === 'media') return m.title || (m.kind === 'news' ? 'Notícia' : m.kind === 'clip' ? 'Trecho de vídeo' : 'Foto');
  if (m.type === 'fixed') return 'Imagem fixada';
  if (m.type === 'ai') return m.missing ? 'Imagem de IA (falta gerar)' : 'Imagem de IA';
  return 'Sem imagem (fundo do estilo)';
};

const MaterialBlock: React.FC<{ scene: EditorScene; disabled: boolean }> = ({ scene, disabled }) => {
  const ed = useEditor();
  const actions = useActions();
  const confirm = useConfirm();
  const [trim, setTrim] = useState(false);
  const m = scene.material;
  const pickInBin = () => {
    ed.setBin(m.type === 'media' && m.prov === 'own' ? 'videos' : ed.detail.doc.scenes.length && ed.bin !== 'videos' ? 'pool' : 'videos');
    ed.setPanel('bin');
  };
  const regenerate = async () => {
    const ok = await confirm({ title: 'Gerar outra imagem para esta cena?', description: 'Gasta uma imagem da cota. A imagem de agora continua no desfazer.', confirmLabel: 'Gerar outra' });
    if (ok) void ed.ops([{ op: 'regenerate_scene', scene_id: scene.id }], `Cena ${scene.n}: outra imagem`);
  };
  return (
    <section aria-label="Material" className="flex flex-col gap-2 rounded-lg border border-line p-2.5">
      <div className="flex items-start gap-2">
        <span className="min-w-0 flex-1">
          <span className="line-clamp-3 font-medium">{materialText(m)}</span>
          {m.type === 'media' && (m.credit || m.outlet) ? <span className="block truncate text-xs text-subtle">{[m.outlet, m.credit].filter(Boolean).join(' · ')}</span> : null}
          {m.type === 'ai' && !m.own ? <span className="block text-xs text-subtle">reaproveita a imagem de outra cena</span> : null}
        </span>
        {m.type === 'media' && m.editorial ? (
          <Badge tone="warn" title="Material de terceiros: pode gerar reivindicação">
            direitos
          </Badge>
        ) : null}
      </div>
      <div className="flex flex-wrap gap-1.5">
        <Button size="sm" icon={Images} disabled={disabled} onClick={pickInBin}>
          Trocar material
        </Button>
        {m.type === 'media' && m.own_video ? (
          <Button size="sm" icon={Scissors} disabled={disabled} onClick={() => setTrim(true)}>
            Escolher o trecho
          </Button>
        ) : null}
        {m.type === 'media' && m.own ? (
          <Button
            size="sm"
            variant="ghost"
            icon={RotateCcw}
            disabled={disabled}
            title={m.reserve ? 'A cena volta para a imagem que tinha antes' : 'A cena fica com o fundo do estilo'}
            onClick={() => void actions.material(scene, { via: 'none' })}
          >
            Tirar
          </Button>
        ) : null}
        {m.type === 'ai' ? (
          <Button size="sm" variant="ghost" icon={Repeat2} disabled={disabled} onClick={() => void regenerate()}>
            Outra imagem
          </Button>
        ) : null}
      </div>
      {m.type === 'media' && m.page_url ? (
        <a href={m.page_url} target="_blank" rel="noreferrer" className="truncate text-xs text-subtle underline underline-offset-2 hover:text-fg">
          Abrir a fonte
        </a>
      ) : null}
      {trim && m.type === 'media' && m.own_video ? (
        <TrimDialog
          path={m.own_video.path}
          start={m.own_video.start_s}
          seconds={scene.dur}
          title={m.title}
          onClose={() => setTrim(false)}
          onPick={(start_s) => {
            setTrim(false);
            void actions.material(scene, { via: 'video', video: m.own_video?.path ?? '', start_s }, { place: CARD_KINDS.has(scene.kind) ? 'background' : 'replace' });
          }}
        />
      ) : null}
    </section>
  );
};

const ShotList: React.FC<{ scene: EditorScene; selected: number | undefined }> = ({ scene, selected }) => {
  const { ix, select, clock } = useEditor();
  const blocks = ix.shots.get(scene.id) ?? [];
  if (blocks.length < 2) return null;
  return (
    <section aria-label="Planos" className="flex flex-col gap-1.5">
      <h3 className="text-xs font-semibold text-muted">Planos ({blocks.length})</h3>
      <div className="flex gap-1.5 overflow-x-auto pb-1">
        {blocks.map((b, k) => {
          const url = b.video ? thumbUrl(b.video, 64, b.clipIn + 0.2) : b.src ? thumbUrl(b.src, 64) : null;
          const on = b.i !== null && b.i === selected;
          return (
            <button
              key={k}
              type="button"
              aria-pressed={on}
              title={`Plano ${k + 1} · ${PROV[b.prov].label} · ${secs(b.dur)}`}
              aria-label={`Plano ${k + 1}, ${PROV[b.prov].label}, ${secs(b.dur)}`}
              onClick={() => {
                clock.seek(b.t + 0.05);
                select({ type: 'scene', id: scene.id, ...(b.i !== null ? { shot: b.i } : {}) }, { seek: false });
              }}
              className={`shrink-0 overflow-hidden rounded-md border-2 ${on ? 'border-accent' : 'border-transparent'}`}
              style={{ borderBottomColor: on ? undefined : PROV[b.prov].color }}
            >
              {url ? <img alt="" src={url} className="h-14 w-auto max-w-24 object-cover" /> : <span className="grid h-14 w-14 place-items-center bg-raised text-[11px] text-subtle">cartão</span>}
            </button>
          );
        })}
      </div>
    </section>
  );
};

const ShotPanel: React.FC<{ scene: EditorScene; shot: EditorShot; disabled: boolean }> = ({ scene, shot, disabled }) => {
  const actions = useActions();
  const { ix, setBin, setPanel } = useEditor();
  const block = (ix.shots.get(scene.id) ?? []).find((b) => b.i === shot.i);
  return (
    <section aria-label="Plano selecionado" className="flex flex-col gap-2 rounded-lg border border-accent/40 p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-[13px] font-semibold">Plano selecionado</h3>
        {block ? <ProvBadge prov={block.prov} /> : null}
        <span className="text-xs tabular-nums text-subtle">{block ? secs(block.dur) : 'fora da cena'}</span>
      </div>
      <p className="line-clamp-2 text-muted">{shot.desc || label(SHOT_SOURCE_LABELS, shot.source)}</p>
      {shot.at !== null ? (
        <Choice
          label="Entra na palavra"
          value={shot.at}
          disabled={disabled}
          options={scene.words.map((w) => [w.at, `${w.text} · ${clockText(w.t)}`])}
          onChange={(at) => {
            const word = ix.words.find((w) => w.scene === scene.id && w.at === at);
            if (word) void actions.patchShot(scene.id, shot.i, { word });
          }}
        />
      ) : (
        <p className="text-xs text-subtle">É o plano que abre a cena.</p>
      )}
      <div className="flex flex-wrap gap-1.5">
        <Button
          size="sm"
          icon={Images}
          disabled={disabled}
          onClick={() => {
            setBin('pool');
            setPanel('bin');
          }}
          title="Arraste da biblioteca para cima deste plano"
        >
          Trocar
        </Button>
        <Button size="sm" variant="ghost" icon={shot.locked ? LockOpen : Lock} disabled={disabled} onClick={() => void actions.patchShot(scene.id, shot.i, { locked: !shot.locked })}>
          {shot.locked ? 'Destravar' : 'Travar'}
        </Button>
        <Button size="sm" variant="ghost" icon={Trash2} disabled={disabled || scene.shots.length < 2} onClick={() => void actions.patchShot(scene.id, shot.i, { remove: true })}>
          Apagar plano
        </Button>
      </div>
    </section>
  );
};

const CARD_FIELDS: Record<string, TextKey[]> = {
  stat: ['value', 'label', 'headline', 'stamp', 'source'],
  compare: ['headline', 'stamp', 'source'],
  chart: ['headline', 'label', 'source'],
  map: ['headline', 'source'],
  text: ['overlay', 'headline', 'stamp'],
  title: ['overlay', 'headline'],
  quote: ['overlay', 'source'],
  count: ['overlay', 'headline'],
  document: ['overlay', 'source'],
};
const TEXT_LIMIT: Record<TextKey, number> = { headline: 60, stamp: 24, value: 24, label: 60, source: 60, overlay: 400 };

const ScreenTexts: React.FC<{ scene: EditorScene; disabled: boolean; only?: TextKey }> = ({ scene, disabled, only }) => {
  const actions = useActions();
  const base = CARD_FIELDS[scene.kind] ?? ['headline', 'stamp', 'source'];
  const filled = (['headline', 'stamp', 'value', 'label', 'source', 'overlay'] as TextKey[]).filter((k) => (k === 'overlay' ? scene.overlay : scene.card[k]));
  const keys = only ? [only] : [...base, ...filled.filter((k) => !base.includes(k))];
  return (
    <>
      {keys.map((key) => (
        <TextField
          key={key}
          label={TEXT_LABEL[key]}
          value={(key === 'overlay' ? scene.overlay : scene.card[key]) ?? ''}
          maxLength={TEXT_LIMIT[key]}
          disabled={disabled}
          placeholder="vazio: não aparece"
          onCommit={(text) => void actions.setText(scene, key, text)}
        />
      ))}
    </>
  );
};

const ScenePanel: React.FC<{ scene: EditorScene; shot: number | undefined }> = ({ scene, shot }) => {
  const ed = useEditor();
  const actions = useActions();
  const { view, select, clock } = ed;
  const disabled = scene.locked || Boolean(ed.blocked);
  const cover = coverOf(view, scene);
  const chosen = shot !== undefined ? scene.shots.find((s) => s.i === shot) : undefined;
  const op = (data: Record<string, unknown>, message: string) => void ed.ops([{ scene_id: scene.id, ...data }], `Cena ${scene.n}: ${message}`);
  const kinds: [string, string][] = Object.entries(SCENE_KIND_LABELS).filter(([k]) => k !== 'video' || scene.kind === 'video');
  return (
    <>
      <Head title={`Cena ${scene.n}`}>
        <ProvBadge prov={scene.prov} />
        <span className="rounded-md border border-line-strong px-1.5 py-0.5 text-xs tabular-nums text-muted">{secs(scene.dur)}</span>
        <IconButton
          size="sm"
          label={scene.locked ? 'Destravar a cena' : 'Travar a cena (nada mexe nela)'}
          icon={scene.locked ? Lock : LockOpen}
          className={scene.locked ? 'text-accent' : undefined}
          disabled={Boolean(ed.blocked)}
          onClick={() => void ed.ops([{ op: 'set_lock', ids: [scene.id], locked: !scene.locked }], `Cena ${scene.n}: ${scene.locked ? 'destravada' : 'travada'}`)}
        />
      </Head>
      {scene.locked ? <p className="rounded-md border border-line bg-raised px-2 py-1 text-xs text-muted">Cena travada: destrave para mexer nela.</p> : null}
      <SceneThumb scene={scene} shot={shot} />
      <p className="text-muted">“{speechOf(scene)}”</p>
      <MaterialBlock scene={scene} disabled={disabled} />
      <ShotList scene={scene} selected={shot} />
      {chosen ? <ShotPanel scene={scene} shot={chosen} disabled={disabled} /> : null}
      <div className="grid grid-cols-2 gap-2">
        <Choice
          label="Tipo"
          value={scene.kind}
          disabled={disabled}
          options={kinds}
          onChange={(kind) => op({ op: 'set_scene_kind', kind }, `tipo → ${kindLabel(kind)}`)}
        />
        <Choice
          label="Câmera"
          value={scene.motion ?? ''}
          disabled={disabled}
          options={[['', 'Automática'], ...Object.entries(CAMERA_LABELS)]}
          onChange={(motion) => op({ op: 'set_scene_motion', motion: motion || null }, `câmera → ${motion ? label(CAMERA_LABELS, motion) : 'automática'}`)}
        />
      </div>
      <Choice
        label="Transição de entrada"
        value={scene.transition ?? ''}
        disabled={disabled}
        options={[['', 'Automática'], ...Object.entries(TRANSITION_LABELS)]}
        onChange={(transition) => op({ op: 'set_scene_transition', transition: transition || null }, `transição → ${transition ? label(TRANSITION_LABELS, transition) : 'automática'}`)}
      />
      <Fold title="Textos da tela" open={CARD_KINDS.has(scene.kind)}>
        <ScreenTexts scene={scene} disabled={disabled} />
      </Fold>
      {scene.fx.length ? (
        <section aria-label="Efeitos da cena" className="flex flex-col gap-1">
          <h3 className="text-xs font-semibold text-muted">Efeitos nesta cena ({scene.fx.length})</h3>
          {scene.fx.map((fx) => (
            <button
              key={fx.i}
              type="button"
              onClick={() => {
                clock.seek(fx.t + 0.05);
                select({ type: 'fx', scene: scene.id, i: fx.i }, { seek: false });
              }}
              className="flex items-baseline gap-2 rounded-md px-1.5 py-1 text-left text-muted hover:bg-raised"
            >
              <span className="shrink-0 tabular-nums text-subtle">{clockText(fx.t)}</span>
              <span className="min-w-0 flex-1 truncate">
                {fxLabel(fx.type)}
                {fxTitle(fx) !== fxLabel(fx.type) ? ` · ${fxTitle(fx)}` : ''}
              </span>
              {fx.locked ? <Lock size={12} aria-label="travado" className="shrink-0 self-center" /> : null}
            </button>
          ))}
        </section>
      ) : null}
      <AddEffect scene={scene} disabled={disabled} />
      <Fold title="Mais opções">
        {scene.material.type === 'ai' && scene.material.own ? (
          <AreaField
            label="Prompt da imagem (em inglês)"
            value={scene.material.prompt}
            rows={6}
            disabled={disabled}
            hint="Mudar o prompt pede uma imagem nova: gasta cota quando a prévia for atualizada."
            action={(draft, changed, reset) =>
              changed ? (
                <div className="flex gap-1.5">
                  <Button size="sm" disabled={disabled || !draft.trim()} onClick={() => op({ op: 'update_scene_prompt', prompt: draft.trim() }, 'prompt editado')}>
                    Salvar prompt
                  </Button>
                  <Button size="sm" variant="ghost" onClick={reset}>
                    Desfazer
                  </Button>
                </div>
              ) : null
            }
          />
        ) : null}
        {cover ? (
          <Button size="sm" variant="ghost" icon={Trash2} disabled={disabled} onClick={() => actions.removeScene(scene)}>
            Apagar a cena (a {cover.n} cobre a fala)
          </Button>
        ) : null}
        <Link className="text-xs text-muted underline underline-offset-2 hover:text-fg" to={`/projetos/${ed.projectId}?aba=cenas#${scene.id}`}>
          Avatar, vídeo IA, busca de foto e link: aba Cenas
        </Link>
      </Fold>
    </>
  );
};

/* ------------------------------------------------------------------ */
/* Efeitos                                                             */
/* ------------------------------------------------------------------ */

const ADDABLE: { type: 'text_pop' | 'punch' | 'shake' | 'flash' | 'whip' | 'music_drop'; title: string }[] = [
  { type: 'text_pop', title: 'Texto que pula' },
  { type: 'punch', title: 'Zoom seco' },
  { type: 'shake', title: 'Tremida' },
  { type: 'flash', title: 'Flash' },
  { type: 'whip', title: 'Chicote' },
  { type: 'music_drop', title: 'Silêncio na trilha' },
];

/** Põe um efeito na palavra do cursor. */
const AddEffect: React.FC<{ scene: EditorScene; disabled: boolean }> = ({ scene, disabled }) => {
  const ed = useEditor();
  const actions = useActions();
  const add = (type: (typeof ADDABLE)[number]['type']) => {
    const inside = ed.ix.words.filter((w) => w.scene === scene.id);
    if (!inside.length) return;
    const t = ed.clock.t;
    const word = inside.reduce((a, b) => (Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a));
    void actions.addFx(type, word, type === 'text_pop' ? { text: word.text.replace(/[.,;:!?…"“”]/g, '') } : undefined);
  };
  return (
    <Fold title="Pôr um efeito no cursor">
      <div className="flex flex-wrap gap-1.5">
        {ADDABLE.map((a) => (
          <Button key={a.type} size="sm" icon={Sparkles} disabled={disabled} onClick={() => add(a.type)}>
            {a.title}
          </Button>
        ))}
      </div>
      <p className="text-xs text-subtle">Entra na palavra mais perto do cursor. Memes e sons: arraste da biblioteca.</p>
    </Fold>
  );
};

const DEFAULT_MS: Record<string, number> = { punch: 600, shake: 400, text_pop: 1100, meme: 1000, flash: 150, counter: 1500, whip: 250, pip: 2000, highlight: 1400, zoom_rect: 1500, freeze: 700, music_drop: 450, circle: 1400, arrow: 1400, speed: 1000 };

const FxPanel: React.FC<{ scene: EditorScene; i: number }> = ({ scene, i }) => {
  const ed = useEditor();
  const actions = useActions();
  const fx = scene.fx.find((f) => f.i === i);
  if (!fx) return null;
  const disabled = scene.locked || Boolean(ed.blocked);
  const patch = (p: Parameters<typeof actions.patchFx>[2]) => void actions.patchFx(scene.id, i, p);
  const src = fx.params.src ?? fx.params.video;
  const ms = fx.dur_ms ?? DEFAULT_MS[fx.type] ?? 800;
  const scale = typeof fx.params.scale === 'number' ? fx.params.scale : null;
  return (
    <>
      <Head title={fxLabel(fx.type)}>
        <span className="rounded-md border border-line-strong px-1.5 py-0.5 text-xs tabular-nums text-muted">{clockText(fx.t)}</span>
        {fx.origin === 'user' ? <Badge tone="info">seu</Badge> : <Badge>automático</Badge>}
      </Head>
      {fx.lost ? <p className="text-xs text-amber-200">A palavra deste efeito não é mais dita nesta cena: ele caiu no começo dela. Escolha outra palavra.</p> : null}
      {fx.off_screen ? <p className="text-xs text-amber-200">Passa do fim da cena: não aparece no vídeo.</p> : null}
      {fx.type === 'meme' && typeof src === 'string' ? (
        <img alt="" src={thumbUrl(src, 240, src.endsWith('.webm') ? 0.2 : undefined)} className="max-h-40 w-full rounded-lg bg-black object-contain" />
      ) : null}
      {fx.type === 'text_pop' || fx.type === 'counter' ? (
        <TextField label="Texto" value={String(fx.params.text ?? '')} maxLength={60} disabled={disabled} placeholder="a palavra dita" onCommit={(text) => patch({ params: { text: text.trim() || null } })} />
      ) : null}
      {fx.type === 'sfx' ? (
        <Choice
          label="Som"
          value={typeof fx.params.lib_id === 'string' ? fx.params.lib_id : String(fx.params.kind ?? 'impact')}
          disabled={disabled}
          options={Object.entries(SFX_KIND)}
          onChange={(kind) => patch({ params: { kind, lib_id: null } })}
        />
      ) : null}
      <Choice
        label="Entra na palavra"
        value={fx.at}
        disabled={disabled}
        options={scene.words.map((w) => [w.at, `${w.text} · ${clockText(w.t)}`])}
        onChange={(at) => {
          const word = ed.ix.words.find((w) => w.scene === scene.id && w.at === at);
          if (word) void actions.moveFx(scene.id, i, word);
        }}
        hint={fx.pinned ? 'Aponta para a imagem desta cena: não vai para outra.' : 'Na timeline, arraste para qualquer palavra do vídeo.'}
      />
      {fx.type !== 'sfx' ? (
        <Slider label="Duração" value={ms} min={80} max={4000} step={20} disabled={disabled} format={(v) => secs(v / 1000)} onCommit={(v) => patch({ dur_ms: Math.round(v) })} />
      ) : null}
      {scale !== null && fx.type === 'punch' ? (
        <Slider label="Força do zoom" value={scale} min={1.02} max={1.6} step={0.01} disabled={disabled} format={(v) => `${Math.round((v - 1) * 100)}%`} onCommit={(v) => patch({ params: { scale: Math.round(v * 100) / 100 } })} />
      ) : null}
      {fx.type === 'meme' ? (
        <Row label="Como aparece">
          <SegmentedControl
            size="sm"
            label="Como o meme aparece"
            disabled={disabled}
            options={[
              { id: 'cut', label: 'Corte no meio' },
              { id: 'corner', label: 'No canto' },
            ]}
            value={fx.params.variant === 'cut' ? 'cut' : 'corner'}
            onChange={(variant) => patch({ params: { variant, side: variant === 'corner' ? (fx.params.side ?? 'right') : null } })}
          />
        </Row>
      ) : null}
      <div className="flex flex-wrap gap-1.5">
        <Button size="sm" icon={fx.locked ? LockOpen : Lock} disabled={disabled} title="Travado, o Reeditar não mexe" onClick={() => patch({ locked: !fx.locked })}>
          {fx.locked ? 'Destravar' : 'Travar'}
        </Button>
        {fx.type === 'meme' ? (
          <Button
            size="sm"
            icon={Images}
            onClick={() => {
              ed.setBin('memes');
              ed.setPanel('bin');
            }}
          >
            Ver memes
          </Button>
        ) : null}
        <Button size="sm" variant="ghost" icon={Trash2} disabled={disabled} onClick={() => actions.removeFx(scene.id, i)}>
          Apagar
        </Button>
      </div>
      <Button size="sm" variant="ghost" icon={Film} onClick={() => ed.select({ type: 'scene', id: scene.id }, { seek: false })}>
        Ver a cena {scene.n}
      </Button>
    </>
  );
};

const TextPanel: React.FC<{ scene: EditorScene; text: TextKey }> = ({ scene, text }) => {
  const ed = useEditor();
  const actions = useActions();
  const disabled = scene.locked || Boolean(ed.blocked);
  return (
    <>
      <Head title={TEXT_LABEL[text]}>
        <span className="rounded-md border border-line-strong px-1.5 py-0.5 text-xs tabular-nums text-muted">cena {scene.n}</span>
      </Head>
      <ScreenTexts scene={scene} disabled={disabled} only={text} />
      <p className="text-xs text-subtle">Fica na tela durante a cena. O carimbo entra quando o número dele é dito.</p>
      <div className="flex flex-wrap gap-1.5">
        <Button size="sm" variant="ghost" icon={Trash2} disabled={disabled} onClick={() => actions.removeText(scene, text)}>
          Apagar
        </Button>
        <Button size="sm" variant="ghost" icon={Film} onClick={() => ed.select({ type: 'scene', id: scene.id }, { seek: false })}>
          Ver a cena {scene.n}
        </Button>
      </div>
    </>
  );
};

/* ------------------------------------------------------------------ */
/* Narração, trilha e fundo                                            */
/* ------------------------------------------------------------------ */

const SegmentPanel: React.FC<{ id: string }> = ({ id }) => {
  const ed = useEditor();
  const k = ed.view.segments.findIndex((s) => s.id === id);
  const seg = ed.view.segments[k];
  if (!seg) return null;
  const disabled = seg.locked || Boolean(ed.blocked);
  const local = ed.detail.style?.voice.preview?.local ?? true;
  return (
    <>
      <Head title={`Trecho ${k + 1}`}>
        <span className="rounded-md border border-line-strong px-1.5 py-0.5 text-xs tabular-nums text-muted">{secs(seg.dur)}</span>
        <Badge>{label(ROLE_LABELS, seg.role)}</Badge>
        {seg.estimated ? <Badge tone="warn">não gravado</Badge> : null}
      </Head>
      <AreaField
        label="Fala"
        value={seg.text}
        rows={9}
        disabled={disabled}
        hint={
          local
            ? 'Só este trecho é regravado. A voz da prévia é local e grátis; a voz final usa a cota na hora de gerar o vídeo.'
            : 'Só este trecho é regravado, com a voz do estilo (usa a cota).'
        }
        action={(draft, changed, reset) =>
          changed ? (
            <div className="flex gap-1.5">
              <Button
                size="sm"
                variant="primary"
                disabled={disabled || !draft.trim()}
                onClick={() => void ed.ops([{ op: 'update_segment_text', segment_id: seg.id, lang: ed.lang, text: draft.trim() }], `Trecho ${k + 1}: fala editada`)}
              >
                Salvar a fala
              </Button>
              <Button size="sm" variant="ghost" onClick={reset}>
                Desfazer
              </Button>
            </div>
          ) : null
        }
      />
      {seg.locked ? <p className="text-xs text-subtle">Trecho travado na aba Roteiro.</p> : null}
      <p className="text-xs text-subtle">Mudar a fala refaz os efeitos automáticos das cenas deste trecho. Os seus e os travados ficam.</p>
    </>
  );
};

const MusicPanel: React.FC = () => {
  const ed = useEditor();
  const { view } = ed;
  const library = useQuery({ queryKey: ['library-music'], queryFn: () => api.get<LibraryMusic>('/api/library/music') });
  const cue = view.music.cues.find((c) => c.enabled) ?? view.music.cues[0];
  const on = !cue || cue.enabled;
  const styleDb = ed.detail.style?.audio.music.volume_db;
  const volume = cue?.volume_db ?? styleDb ?? -22;
  const disabled = Boolean(ed.blocked);
  const set = (data: Record<string, unknown>, message: string) => void ed.ops([{ op: 'set_music', ...(cue ? { cue_id: cue.id } : {}), ...data }], message);
  const tracks = library.data?.tracks ?? [];
  return (
    <>
      <Head title="Trilha">{on ? null : <Badge>desligada</Badge>}</Head>
      <p className="text-muted">{on ? `Tocando: ${musicName(view)}` : 'O vídeo está sem música.'}</p>
      <SegmentedControl
        size="sm"
        label="Música"
        disabled={disabled}
        options={[
          { id: 'on', label: 'Com música' },
          { id: 'off', label: 'Sem música' },
        ]}
        value={on ? 'on' : 'off'}
        onChange={(v) => set({ enabled: v === 'on' }, v === 'on' ? 'Música ligada' : 'Música desligada')}
      />
      <Choice
        label="Faixa"
        value={cue?.track ?? ''}
        disabled={disabled || !on}
        options={[['', 'Automática (pelo clima)'], ...tracks.map((t): [string, string] => [t.path, `${t.name} · ${label(MOOD_LABELS, t.mood)}`])]}
        onChange={(track) => set({ track }, track ? `Trilha fixada: ${track.split('/').pop()}` : 'Trilha automática')}
        hint="Para ouvir antes, use a aba Áudio da biblioteca."
      />
      <Slider label="Volume" value={volume} min={-40} max={-8} step={1} disabled={disabled || !on} format={(v) => `${Math.round(v)} dB`} onCommit={(v) => set({ volume_db: Math.round(v) }, `Volume da trilha: ${Math.round(v)} dB`)} />
      {view.music.cues.length > 1 ? <p className="text-xs text-subtle">Este vídeo troca de faixa: as outras ficam na aba Prévia, em Trilha.</p> : null}
      {view.timeline.music_drops?.length ? <p className="text-xs text-subtle">{plural(view.timeline.music_drops.length, 'silêncio', 'silêncios')} antes de revelações: são os vãos escuros da faixa.</p> : null}
    </>
  );
};

const BackgroundPanel: React.FC = () => {
  const ed = useEditor();
  const actions = useActions();
  const bg = ed.view.background;
  if (!bg) return <VideoPanel />;
  const shown = ed.view.scenes.filter((s) => s.bg).length;
  const disabled = Boolean(ed.blocked);
  return (
    <>
      <Head title="Vídeo de fundo" />
      {bg.files[0] ? <img alt="" src={thumbUrl(bg.files[0], 240, 5)} className="max-h-36 w-full rounded-lg bg-black object-contain" /> : null}
      <p className="text-muted">
        {bg.files.map((f) => f.split('/').pop()).join(' → ')}
        <br />
        <span className="text-subtle">
          Toca mudo, {shown ? `em ${plural(shown, 'cena', 'cenas')}` : 'e aparece depois de atualizar a prévia'}.
        </span>
      </p>
      <Row label="Onde aparece">
        <SegmentedControl
          size="sm"
          label="Onde o fundo aparece"
          disabled={disabled}
          options={[
            { id: 'cards', label: 'Atrás dos textos' },
            { id: 'all', label: 'No vídeo todo' },
          ]}
          value={bg.mode === 'all' ? 'all' : 'cards'}
          onChange={(mode) => void actions.setBackground({ mode })}
        />
      </Row>
      <Slider label="Escurecer" value={bg.dim} min={0} max={0.8} step={0.05} disabled={disabled} format={(v) => `${Math.round(v * 100)}%`} onCommit={(dim) => void actions.setBackground({ dim })} />
      <p className="text-xs text-subtle">Nos cartões com texto grande ele escurece pelo menos 50%, para dar leitura.</p>
      <Button size="sm" variant="ghost" icon={Trash2} disabled={disabled} onClick={() => void actions.setBackground({ mode: 'off' }).then((ok) => ok && ed.select(null))}>
        Tirar o fundo deste vídeo
      </Button>
    </>
  );
};

/* ------------------------------------------------------------------ */

export const Inspector: React.FC = () => {
  const ed = useEditor();
  const { sel, view, panel, setPanel, blocked } = ed;
  // Em janela estreita, escolher um item abre a gaveta dos detalhes.
  useEffect(() => {
    if (sel && window.matchMedia('(max-width: 1120px)').matches && panel !== 'bin') setPanel('inspector');
    // Só quando a seleção muda: fechar a gaveta não pode abri-la de novo.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sel]);
  const scene = sel && (sel.type === 'scene' ? sel.id : sel.type === 'fx' || sel.type === 'text' ? sel.scene : null);
  const found = scene ? view.scenes.find((s) => s.id === scene) : undefined;
  let body: React.ReactNode;
  if (sel?.type === 'scene' && found) body = <ScenePanel key={found.id} scene={found} shot={sel.shot} />;
  else if (sel?.type === 'fx' && found) body = <FxPanel key={`${found.id}-${sel.i}`} scene={found} i={sel.i} />;
  else if (sel?.type === 'text' && found) body = <TextPanel key={`${found.id}-${sel.key}`} scene={found} text={sel.key} />;
  else if (sel?.type === 'segment') body = <SegmentPanel key={sel.id} id={sel.id} />;
  else if (sel?.type === 'music') body = <MusicPanel />;
  else if (sel?.type === 'background') body = <BackgroundPanel />;
  else body = <VideoPanel />;
  return (
    <aside className="ed-insp flex flex-col gap-3 overflow-y-auto border-l border-line bg-panel p-3" aria-label="Detalhes" data-open={panel === 'inspector' || undefined}>
      {blocked ? <p className="rounded-md border border-amber-300/40 bg-amber-300/10 px-2 py-1.5 text-xs text-amber-100">{blocked}</p> : null}
      {body}
    </aside>
  );
};
