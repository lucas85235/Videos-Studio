/* As faixas da timeline. Cada uma desenha só o que está na janela visível (o vídeo longo tem centenas de itens) e recebe
 * a escala (`pps`, pixels por segundo) pronta. O arrasto fica no `Timeline`: aqui só se avisa o que foi pego. */
import { Lock, Sparkles } from 'lucide-react';
import React, { memo, useMemo } from 'react';
import type { EditorScene, EditorView, TextKey } from '../../apiEditor';
import { thumbUrl } from '../../apiEditor';
import {
  CARD_KINDS,
  clock,
  type EditorIndex,
  fxLabel,
  type FxItem,
  fxTitle,
  layLanes,
  plural,
  PROV,
  sameSelection,
  sceneTitle,
  type Selection,
  secs,
  sfxLabel,
  type ShotBlock,
  TEXT_COLOR,
  TEXT_LABEL,
  type TextItem,
} from './model';

/** Janela visível, em segundos (com folga dos dois lados). */
export type Span = { from: number; to: number };

export type TrackProps = {
  ix: EditorIndex;
  pps: number;
  span: Span;
  sel: Selection;
  onSelect: (sel: Selection) => void;
};

/** De longe, um texto vira um traço: não dá para ler e um em cima do outro só atrapalha. */
export const FAR_PPS = 14;
export const VIDEO_H = 84;
const FILM_H = VIDEO_H - 6;

const visible = (t: number, dur: number, span: Span) => t + dur >= span.from && t <= span.to;
const box = (t: number, dur: number, pps: number, min = 3): React.CSSProperties => ({ left: t * pps, width: Math.max(min, dur * pps) });

/** Faixa vazia: diz o que cabe nela. O texto fica à vista com a timeline rolada. */
const Hint: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="ed-hint">
    <span className="sticky left-3">{children}</span>
  </div>
);

/* ------------------------------------------------------------------ */
/* Vídeo                                                               */
/* ------------------------------------------------------------------ */

/** Quadros do vídeo ao longo do plano (um a cada `tile` pixels), só os visíveis. */
const Film: React.FC<{ shot: ShotBlock; pps: number; span: Span; ratio: number }> = ({ shot, pps, span, ratio }) => {
  const tile = Math.max(24, Math.round(FILM_H * ratio));
  const width = shot.dur * pps;
  const count = Math.min(400, Math.ceil(width / tile));
  const tiles: React.ReactNode[] = [];
  for (let k = 0; k < count; k++) {
    const at = shot.t + (k * tile) / pps;
    if (!visible(at, tile / pps, span)) continue;
    // Meio segundo de passo: as miniaturas se repetem entre zooms e vêm do cache.
    const second = Math.round((shot.clipIn + ((k * tile) / pps) * shot.speed + 0.1) * 2) / 2;
    tiles.push(<img key={k} alt="" loading="lazy" decoding="async" draggable={false} src={thumbUrl(shot.video as string, 96, second)} style={{ left: k * tile, width: tile }} />);
  }
  return <>{tiles}</>;
};

const Shot: React.FC<{
  scene: EditorScene;
  shot: ShotBlock;
  first: boolean;
  pps: number;
  span: Span;
  ratio: number;
  selected: boolean;
  base: number;
}> = ({ scene, shot, first, pps, span, ratio, selected, base }) => {
  const card = CARD_KINDS.has(scene.kind);
  const style: React.CSSProperties = { left: (shot.t - base) * pps, width: shot.dur * pps };
  if (shot.src && !shot.video) style.backgroundImage = `url("${thumbUrl(shot.src, 96)}")`;
  return (
    <div
      className="ed-shot"
      style={style}
      data-first={first || undefined}
      data-card={!shot.src && !shot.video ? '' : undefined}
      data-dim={card && (shot.src || shot.video) ? '' : undefined}
      data-selected={selected || undefined}
      data-shot={shot.i ?? undefined}
    >
      {shot.video ? <Film shot={shot} pps={pps} span={span} ratio={ratio} /> : null}
    </div>
  );
};

export type CutDrag = { id: string; t: number } | null;

const SceneBlock: React.FC<{
  scene: EditorScene;
  shots: ShotBlock[];
  t: number;
  dur: number;
  pps: number;
  span: Span;
  ratio: number;
  selected: boolean;
  selectedShot: number | undefined;
  full: boolean;
  over: boolean;
  onPick: (scene: EditorScene, shot: number | undefined) => void;
  onZoom: (scene: EditorScene) => void;
}> = ({ scene, shots, t, dur, pps, span, ratio, selected, selectedShot, full, over, onPick, onZoom }) => {
  const width = dur * pps;
  const title = sceneTitle(scene);
  const effects = scene.fx.filter((f) => !['meme', 'text_pop', 'counter', 'sfx', 'music_drop'].includes(f.type)).length;
  return (
    <div
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      aria-label={`Cena ${scene.n}: ${title}. ${PROV[scene.prov].label}, ${secs(scene.dur)}`}
      title={`Cena ${scene.n} · ${PROV[scene.prov].label} · ${secs(scene.dur)}\n${title}`}
      className="ed-scene"
      style={box(t, dur, pps)}
      data-scene={scene.id}
      data-selected={selected || undefined}
      data-over={over || undefined}
      onClick={(e) => {
        e.stopPropagation();
        const hit = (e.target as HTMLElement).closest<HTMLElement>('[data-shot]');
        onPick(scene, selected && shots.length > 1 && hit?.dataset.shot !== undefined ? Number(hit.dataset.shot) : undefined);
      }}
      onDoubleClick={(e) => {
        e.stopPropagation();
        onZoom(scene);
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          onPick(scene, undefined);
        }
      }}
    >
      {shots.map((shot, k) =>
        visible(shot.t, shot.dur, span) ? (
          <React.Fragment key={`${shot.t}-${k}`}>
            <Shot scene={scene} shot={shot} first={k === 0} pps={pps} span={span} ratio={ratio} base={t} selected={selected && selectedShot !== undefined && shot.i === selectedShot} />
            <div className="ed-prov" style={{ left: (shot.t - t) * pps, width: shot.dur * pps, background: PROV[shot.prov].color }} />
          </React.Fragment>
        ) : null,
      )}
      {width > 46 ? (
        <div className="ed-label">
          {scene.n} · {title}
        </div>
      ) : width > 22 ? (
        <div className="ed-label">{scene.n}</div>
      ) : null}
      {scene.locked && width > 30 ? (
        <span className="ed-badge" data-left="">
          <Lock size={10} aria-hidden="true" />
        </span>
      ) : null}
      {!full && effects && width > 76 ? (
        <span className="ed-badge" title={`${plural(effects, 'efeito automático', 'efeitos automáticos')}: veja no modo Completo`}>
          <Sparkles size={10} aria-hidden="true" />
          {effects}
        </span>
      ) : null}
    </div>
  );
};

export const VideoTrack = memo(function VideoTrack({
  ix,
  pps,
  span,
  sel,
  onSelect,
  full,
  drag,
  overScene,
  onCutDown,
  onCutKey,
  onZoom,
}: TrackProps & {
  full: boolean;
  drag: CutDrag;
  overScene: string | null;
  onCutDown: (e: React.PointerEvent, scene: EditorScene) => void;
  onCutKey: (e: React.KeyboardEvent, scene: EditorScene) => void;
  onZoom: (scene: EditorScene) => void;
}) {
  const { view } = ix;
  const ratio = view.width / view.height;
  const dragged = drag ? view.scenes.findIndex((s) => s.id === drag.id) : -1;
  const pick = (scene: EditorScene, shot: number | undefined) => onSelect({ type: 'scene', id: scene.id, ...(shot !== undefined ? { shot } : {}) });
  return (
    <>
      {view.scenes.map((scene, i) => {
        let { t, dur } = scene;
        // Enquanto a borda é arrastada, as duas cenas já mostram o tamanho novo.
        if (drag && i === dragged) {
          dur = t + dur - drag.t;
          t = drag.t;
        } else if (drag && i === dragged - 1) dur = drag.t - t;
        if (!visible(t, dur, span)) return null;
        // De longe a cena fica estreita: a borda de pegar encolhe junto, para não cobrir a cena inteira.
        const grab = Math.min(13, Math.min(dur, view.scenes[i - 1]?.dur ?? dur) * pps * 0.4);
        return (
          <React.Fragment key={scene.id}>
            <SceneBlock
              scene={scene}
              shots={ix.shots.get(scene.id) ?? []}
              t={t}
              dur={dur}
              pps={pps}
              span={span}
              ratio={ratio}
              full={full}
              selected={sel?.type === 'scene' && sel.id === scene.id}
              selectedShot={sel?.type === 'scene' && sel.id === scene.id ? sel.shot : undefined}
              over={overScene === scene.id}
              onPick={pick}
              onZoom={onZoom}
            />
            {scene.start && grab >= 3 ? (
              <button
                type="button"
                className="ed-cut"
                style={{ left: t * pps, width: grab, marginLeft: -grab / 2 }}
                data-dragging={drag?.id === scene.id || undefined}
                aria-label={`Corte entre as cenas ${scene.n - 1} e ${scene.n}: arraste ou use as setas (gruda na palavra)`}
                title="Arraste: o corte gruda na palavra"
                onPointerDown={(e) => onCutDown(e, scene)}
                onKeyDown={(e) => onCutKey(e, scene)}
                onClick={(e) => e.stopPropagation()}
              />
            ) : null}
          </React.Fragment>
        );
      })}
      {view.endscreen && visible(view.endscreen.t, view.endscreen.dur, span) ? (
        <div className="ed-scene" style={{ ...box(view.endscreen.t, view.endscreen.dur, pps), cursor: 'default' }} title="Tela final do YouTube (automática no vídeo longo)">
          <div className="ed-shot" data-card="" data-first="" style={{ inset: 0 }} />
          {view.endscreen.dur * pps > 46 ? <div className="ed-label">Tela final</div> : null}
        </div>
      ) : null}
    </>
  );
});

/* ------------------------------------------------------------------ */
/* Etiquetas (textos, reações, efeitos)                                */
/* ------------------------------------------------------------------ */

export type FxDrag = { scene: string; i: number; t: number } | null;

const FX_COLOR = '#c4b5fd';
const MEME_COLOR = '#fb7185';
const POP_COLOR = '#fde68a';

const isSelected = (sel: Selection, item: FxItem) => sel?.type === 'fx' && sel.scene === item.scene.id && sel.i === item.fx.i;

const FxPill: React.FC<{
  item: FxItem;
  top: number;
  color: string;
  pps: number;
  sel: Selection;
  drag: FxDrag;
  height?: number;
  thumb?: string | null;
  onDown: (e: React.PointerEvent, item: FxItem) => void;
  onSelect: (sel: Selection) => void;
}> = ({ item, top, color, pps, sel, drag, height, thumb, onDown, onSelect }) => {
  const { fx, scene } = item;
  const far = pps < FAR_PPS && !thumb;
  const dragging = drag?.scene === scene.id && drag.i === fx.i;
  const t = dragging ? drag.t : fx.t;
  const width = far ? 5 : Math.max(fx.dur * pps, thumb ? 28 : 24);
  const title = fxTitle(fx);
  const problem = fx.off_screen ? ' · passa do fim da cena: não aparece' : fx.lost ? ' · a palavra dele não é mais dita nesta cena' : '';
  return (
    <button
      type="button"
      className="ed-item"
      style={{ left: t * pps, width, top, height, background: color }}
      data-selected={isSelected(sel, item) || undefined}
      data-dragging={dragging || undefined}
      data-far={far || undefined}
      data-off={fx.off_screen || undefined}
      aria-label={`${fxLabel(fx.type)}: ${title}, aos ${clock(fx.t)}${problem}`}
      title={`${fxLabel(fx.type)}: ${title} · ${clock(fx.t)}${problem}\nArraste para outra palavra`}
      onPointerDown={(e) => onDown(e, item)}
      onClick={(e) => {
        e.stopPropagation();
        // Clique do teclado (Enter): o do mouse já foi tratado ao soltar.
        if (e.detail === 0) onSelect({ type: 'fx', scene: scene.id, i: fx.i });
      }}
    >
      {thumb ? <img alt="" src={thumb} draggable={false} /> : null}
      {!far && fx.dur * pps > 34 ? title : null}
    </button>
  );
};

const memeThumb = (item: FxItem): string | null => {
  const { src, video } = item.fx.params;
  if (typeof src === 'string') return thumbUrl(src, 48);
  return typeof video === 'string' ? thumbUrl(video, 48, 0.3) : null;
};

export const ReactionTrack = memo(function ReactionTrack({
  ix,
  pps,
  span,
  sel,
  onSelect,
  drag,
  onDown,
}: TrackProps & { drag: FxDrag; onDown: (e: React.PointerEvent, item: FxItem) => void }) {
  if (!ix.memes.length) return <Hint>Arraste um meme para cá: ele entra na palavra em que você soltar</Hint>;
  return (
    <>
      {ix.memes
        .filter((m) => visible(m.fx.t, m.fx.dur, span))
        .map((m) => (
          <FxPill key={`${m.scene.id}-${m.fx.i}`} item={m} top={4} height={24} color={MEME_COLOR} pps={pps} sel={sel} drag={drag} thumb={memeThumb(m)} onDown={onDown} onSelect={onSelect} />
        ))}
    </>
  );
});

type TextEntry = { kind: 'text'; item: TextItem } | { kind: 'fx'; item: FxItem };
const entrySpan = (e: TextEntry, pps: number): [number, number] => {
  const t = e.kind === 'text' ? e.item.t : e.item.fx.t;
  const dur = e.kind === 'text' ? e.item.dur : e.item.fx.dur;
  const px = pps < FAR_PPS ? (e.kind === 'text' ? Math.max(3, dur * pps - 2) : 6) : Math.max(dur * pps, 26);
  return [t, t + px / pps];
};

/** Os textos da tela distribuídos em linhas. Fora do componente: a altura da faixa depende disso. */
export const useTextRows = (ix: EditorIndex, pps: number, full: boolean) =>
  useMemo(() => {
    const hidden: TextKey[] = full ? [] : ['source'];
    const entries: TextEntry[] = [
      ...ix.texts.filter((x) => !hidden.includes(x.key)).map((item): TextEntry => ({ kind: 'text', item })),
      ...ix.popTexts.map((item): TextEntry => ({ kind: 'fx', item })),
    ];
    return layLanes(entries, (e) => entrySpan(e, pps), pps < FAR_PPS ? 2 : 4);
  }, [ix, pps, full]);

export const TextTrack = memo(function TextTrack({
  pps,
  span,
  sel,
  onSelect,
  rows,
  drag,
  onDown,
}: TrackProps & { rows: ReturnType<typeof useTextRows>['rows']; drag: FxDrag; onDown: (e: React.PointerEvent, item: FxItem) => void }) {
  if (!rows.length) return <Hint>Nenhum texto na tela além da legenda</Hint>;
  return (
    <>
      {rows.map(({ item: e, lane }) => {
        const top = 3 + lane * 22;
        if (e.kind === 'fx') {
          if (!visible(e.item.fx.t, e.item.fx.dur, span)) return null;
          return <FxPill key={`fx-${e.item.scene.id}-${e.item.fx.i}`} item={e.item} top={top} color={POP_COLOR} pps={pps} sel={sel} drag={drag} onDown={onDown} onSelect={onSelect} />;
        }
        const { item } = e;
        if (!visible(item.t, item.dur, span)) return null;
        const mine: Selection = { type: 'text', scene: item.scene.id, key: item.key };
        const width = Math.max(3, item.dur * pps - 2);
        return (
          <button
            key={`${item.scene.id}-${item.key}`}
            type="button"
            className="ed-item"
            data-static=""
            data-selected={sameSelection(sel, mine) || undefined}
            data-far={width < 12 || undefined}
            style={{ left: item.t * pps, width, top, background: TEXT_COLOR[item.key] }}
            aria-label={`${TEXT_LABEL[item.key]}: ${item.text}, aos ${clock(item.t)}`}
            title={`${TEXT_LABEL[item.key]}: ${item.text} · ${clock(item.t)}`}
            onClick={(ev) => {
              ev.stopPropagation();
              onSelect(mine);
            }}
          >
            {width > 30 ? item.text : null}
          </button>
        );
      })}
    </>
  );
});

export const useEffectRows = (ix: EditorIndex, pps: number) =>
  useMemo(
    () => layLanes(ix.effects, (x) => [x.fx.t, x.fx.t + Math.max(pps < FAR_PPS ? 6 : 26, x.fx.dur * pps) / pps], pps < FAR_PPS ? 1 : 2),
    [ix, pps],
  );

export const EffectTrack = memo(function EffectTrack({
  pps,
  span,
  sel,
  onSelect,
  rows,
  drag,
  onDown,
}: TrackProps & { rows: ReturnType<typeof useEffectRows>['rows']; drag: FxDrag; onDown: (e: React.PointerEvent, item: FxItem) => void }) {
  if (!rows.length) return <Hint>Nenhum efeito</Hint>;
  return (
    <>
      {rows
        .filter(({ item }) => visible(item.fx.t, item.fx.dur, span))
        .map(({ item, lane }) => (
          <FxPill key={`${item.scene.id}-${item.fx.i}`} item={item} top={3 + lane * 22} color={FX_COLOR} pps={pps} sel={sel} drag={drag} onDown={onDown} onSelect={onSelect} />
        ))}
    </>
  );
});

/* ------------------------------------------------------------------ */
/* Fundo, narração, legenda, sons e trilha                             */
/* ------------------------------------------------------------------ */

const baseName = (path: string) => path.split('/').pop()?.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ') ?? path;

export const BackgroundTrack = memo(function BackgroundTrack({ ix, pps, span, sel, onSelect }: TrackProps) {
  const { background, scenes, duration } = ix.view;
  if (!background || background.mode === 'off')
    return <Hint>Arraste um vídeo seu para cá: ele toca mudo atrás do texto e da narração</Hint>;
  const label = background.files.map(baseName).join(' → ');
  // Trechos seguidos em que o fundo aparece (no modo "cartões" ele entra e sai).
  const runs: { t: number; end: number }[] = [];
  for (const s of scenes) {
    if (!s.bg) continue;
    const last = runs[runs.length - 1];
    if (last && Math.abs(last.end - s.t) < 0.05) last.end = s.t + s.dur;
    else runs.push({ t: s.t, end: s.t + s.dur });
  }
  const blocks = runs.length ? runs : [{ t: 0, end: duration }];
  return (
    <>
      {blocks
        .filter((r) => visible(r.t, r.end - r.t, span))
        .map((r) => (
          <button
            key={r.t}
            type="button"
            className="ed-item"
            data-static=""
            data-selected={sel?.type === 'background' || undefined}
            style={{ ...box(r.t, r.end - r.t, pps), top: 5, background: PROV.own.color, opacity: runs.length ? 1 : 0.55 }}
            aria-label={`Vídeo de fundo: ${label}`}
            title={runs.length ? `Vídeo de fundo: ${label}` : 'O vídeo de fundo aparece depois de atualizar a prévia'}
            onClick={(e) => {
              e.stopPropagation();
              onSelect({ type: 'background' });
            }}
          >
            {(r.end - r.t) * pps > 60 ? label : null}
          </button>
        ))}
    </>
  );
});

const Wave: React.FC<{ peaks: number[]; width: number }> = memo(function Wave({ peaks, width }) {
  const points = useMemo(() => {
    const step = Math.max(1, Math.ceil(peaks.length / Math.max(8, width / 1.5)));
    let top = '';
    let bottom = '';
    for (let j = 0; j < peaks.length; j += step) {
      let v = 0;
      for (let k = j; k < Math.min(peaks.length, j + step); k++) v = Math.max(v, peaks[k]);
      const h = (v / 99) * 46;
      top += `${j},${(50 - h).toFixed(1)} `;
      bottom = `${j},${(50 + h).toFixed(1)} ${bottom}`;
    }
    return top + bottom;
  }, [peaks, width]);
  return (
    <svg viewBox={`0 0 ${Math.max(1, peaks.length)} 100`} preserveAspectRatio="none" aria-hidden="true">
      <polygon points={points} fill="#1f6f58" />
    </svg>
  );
});

export const NarrationTrack = memo(function NarrationTrack({ ix, pps, span, sel, onSelect }: TrackProps) {
  const showWords = pps > 95;
  return (
    <>
      {ix.view.segments
        .filter((s) => visible(s.t, s.dur, span))
        .map((s, k) => {
          const width = s.dur * pps;
          const chosen = sel?.type === 'segment' && sel.id === s.id;
          return (
            <div
              key={s.id}
              role="button"
              tabIndex={0}
              aria-pressed={chosen}
              aria-label={`Trecho ${k + 1} da narração: ${s.text.slice(0, 120)}`}
              title={s.estimated ? `Ainda não gravada (tempo estimado)\n${s.text}` : s.text}
              className="ed-narr"
              data-selected={chosen || undefined}
              data-estimated={s.estimated || undefined}
              style={box(s.t, s.dur, pps)}
              onClick={(e) => {
                e.stopPropagation();
                onSelect({ type: 'segment', id: s.id });
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  onSelect({ type: 'segment', id: s.id });
                }
              }}
            >
              <Wave peaks={s.peaks} width={Math.min(4000, width)} />
              {showWords ? (
                (ix.segmentWords.get(s.id) ?? [])
                  .filter((w) => visible(w.t, w.end - w.t, span))
                  .map((w) => (
                    <span key={w.i} className="ed-word" style={{ left: (w.t - s.t) * pps }}>
                      {w.text}
                    </span>
                  ))
              ) : width > 40 ? (
                <p>{s.text}</p>
              ) : null}
            </div>
          );
        })}
    </>
  );
});

export const CaptionTrack = memo(function CaptionTrack({ ix, pps, span }: TrackProps) {
  if (!ix.captions.length) return <Hint>Este estilo não queima legenda no vídeo</Hint>;
  return (
    <>
      {ix.captions
        .filter((c) => visible(c.t, c.dur, span))
        .map((c) => (
          <div key={c.t} className="ed-caption" style={box(c.t, c.dur, pps)} title={c.text}>
            {c.dur * pps > 24 ? c.text : null}
          </div>
        ))}
    </>
  );
});

export const SoundTrack = memo(function SoundTrack({ ix, pps, span, sel, onSelect }: TrackProps) {
  // Sons que são eventos da cena (dá para mexer) e os automáticos do corte (vêm da transição e do cartão).
  const own = ix.sounds.filter((s) => visible(s.fx.t, s.fx.dur, span));
  const times = new Set(ix.sounds.map((s) => Math.round(s.fx.t * 20)));
  const auto = ix.view.timeline.sfx.filter((s) => {
    const at = s.at ?? s.start;
    return s.at === undefined && !times.has(Math.round(at * 20)) && visible(at, 0.2, span);
  });
  return (
    <>
      {auto.map((s, k) => (
        <span key={`a${k}`} className="ed-sfx" data-auto="" style={{ left: s.start * pps }} title={`${sfxLabel(s.lib_id ?? s.type)} · ${clock(s.start)} (automático do corte)`} />
      ))}
      {own.map((item) => (
        <button
          key={`${item.scene.id}-${item.fx.i}`}
          type="button"
          className="ed-sfx"
          style={{ left: item.fx.t * pps, outline: isSelected(sel, item) ? '2px solid var(--color-accent)' : undefined }}
          aria-label={`Som: ${fxTitle(item.fx)}, aos ${clock(item.fx.t)}`}
          title={`${fxTitle(item.fx)} · ${clock(item.fx.t)}`}
          onClick={(e) => {
            e.stopPropagation();
            onSelect({ type: 'fx', scene: item.scene.id, i: item.fx.i });
          }}
        />
      ))}
    </>
  );
});

/** Nome da trilha que tocou na última prévia (arquivo da pasta, clima ou gerada). */
export const musicName = (view: EditorView): string => {
  const used = view.music.used as { title?: string; track?: string; name?: string; mood?: string; source?: string } | null;
  const cue = view.music.cues.find((c) => c.enabled) ?? view.music.cues[0];
  const raw = used?.title || used?.name || used?.track || cue?.track || '';
  if (raw) return baseName(raw);
  return cue?.mood || used?.mood || 'automática';
};

export const MusicTrack = memo(function MusicTrack({ ix, pps, span, sel, onSelect }: TrackProps) {
  const { view } = ix;
  const on = view.music.cues.some((c) => c.enabled) || !view.music.cues.length;
  const drops = view.timeline.music_drops ?? [];
  return (
    <>
      <button
        type="button"
        className="ed-music"
        data-selected={sel?.type === 'music' || undefined}
        style={{ ...box(0, view.duration, pps), opacity: on ? 1 : 0.4 }}
        aria-label={on ? `Trilha: ${musicName(view)}` : 'Trilha desligada'}
        onClick={(e) => {
          e.stopPropagation();
          onSelect({ type: 'music' });
        }}
      >
        <span className="sticky left-2 z-[3]">{on ? `♪ ${musicName(view)}` : '♪ desligada'}</span>
      </button>
      {drops
        .filter((d) => visible(d.at, d.dur, span))
        .map((d) => (
          <div key={d.at} className="ed-drop" style={box(d.at, d.dur, pps, 2)} title={`Silêncio antes da revelação · ${clock(d.at)}`} />
        ))}
    </>
  );
});
