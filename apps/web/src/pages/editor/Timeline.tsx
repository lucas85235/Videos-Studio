/* A timeline: barra de ferramentas, minimapa, régua e faixas. Aqui ficam a escala, a rolagem e o arrasto (o corte e o
 * efeito grudam na palavra; o material solto troca a cena, entra na palavra ou vai para o fundo). */
import {
  AudioLines,
  Captions,
  CircleHelp,
  Film,
  Gamepad2,
  Laugh,
  Maximize2,
  Mic,
  Minus,
  Music,
  Plus,
  Scissors,
  Search,
  Sparkles,
  Trash2,
  TriangleAlert,
  Type,
  type LucideIcon,
} from 'lucide-react';
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { EditorScene } from '../../apiEditor';
import { useAdvanced } from '../../shell/advanced';
import { Button, IconButton, Input, SegmentedControl } from '../../ui';
import { useEditMetrics } from '../project/EditScore';
import { type DropTarget, removeLabel, useActions } from './actions';
import { dragPayload, subscribeDrag, usePointerDrag } from './drag';
import { clamp, clock as clockText, clockShort, cutWords, type FxItem, nearestWord, plural, PROV, sceneAt, search, type Selection, type Word } from './model';
import { useEditor } from './state';
import {
  BackgroundTrack,
  CaptionTrack,
  type CutDrag,
  EffectTrack,
  type FxDrag,
  MusicTrack,
  NarrationTrack,
  ReactionTrack,
  SoundTrack,
  type Span,
  TextTrack,
  useEffectRows,
  useTextRows,
  VIDEO_H,
  VideoTrack,
} from './tracks';

const MAX_PPS = 240;
const RULER_STEPS = [0.5, 1, 2, 5, 10, 15, 30, 60, 120];

type Tip = { text: string; x: number; y: number } | null;
type Over = { target: DropTarget; tip: Tip } | null;

/** Avisos da checagem de edição com lugar no vídeo. */
export type Warning = { title: string; detail: string; t: number | null; scene: string | null };

export const useWarnings = (): Warning[] => {
  const { projectId, lang, view } = useEditor();
  // No modo simples a checagem de edição não aparece: o que falta de verdade é a faixa "Ajustar tudo" que diz.
  const advanced = useAdvanced();
  const metrics = useEditMetrics(projectId, lang, 'auto', view.version);
  return useMemo(
    () =>
      (advanced ? (metrics.data?.items ?? []) : [])
        .filter((i) => i.level !== 'ok')
        .map((i) => {
          // A medida pode ter sido feita com outros tempos (estimativa): o lugar do aviso é a cena dele.
          const scene = view.scenes.find((s) => s.id === i.scene_id);
          const at = i.at_s ?? null;
          const t = !scene ? at : at !== null && at >= scene.t && at < scene.t + scene.dur ? at : scene.t;
          return { title: i.title, detail: i.detail ?? '', t, scene: i.scene_id ?? null };
        }),
    [advanced, metrics.data, view.scenes],
  );
};

/* ------------------------------------------------------------------ */
/* Busca                                                               */
/* ------------------------------------------------------------------ */

const SearchBox: React.FC<{ onGo: (t: number, scene: string) => void }> = ({ onGo }) => {
  const { ix } = useEditor();
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const hits = useMemo(() => search(ix, query), [ix, query]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener('pointerdown', onDown);
    return () => window.removeEventListener('pointerdown', onDown);
  }, [open]);
  const go = (t: number, scene: string) => {
    setOpen(false);
    onGo(t, scene);
  };
  const shown = open && query.trim().length > 1;
  return (
    <div ref={root} className="relative w-64 shrink-0 max-sm:w-40">
      <Search size={14} aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-subtle" />
      <Input
        value={query}
        data-search=""
        aria-label="Buscar na fala, no texto da tela e no material"
        placeholder="Buscar na fala, tela ou material"
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && hits[0]) go(hits[0].t, hits[0].scene);
          if (e.key === 'Escape') {
            setOpen(false);
            e.currentTarget.blur();
          }
        }}
        className="w-full py-1 pl-8 text-[13px]"
      />
      {shown ? (
        <div className="absolute bottom-full left-0 z-40 mb-1 max-h-72 w-96 max-w-[90vw] overflow-y-auto rounded-lg border border-line-strong bg-raised p-1 shadow-2xl shadow-black/60">
          {hits.length ? (
            hits.map((h, k) => (
              <button
                key={k}
                type="button"
                onClick={() => go(h.t, h.scene)}
                className="flex w-full items-baseline gap-2 rounded-md px-2 py-1 text-left text-[13px] text-muted hover:bg-card"
              >
                <span className="shrink-0 tabular-nums text-subtle">{clockText(h.t)}</span>
                <span className="shrink-0 text-[11px] text-subtle">{h.kind}</span>
                <span className="line-clamp-2 min-w-0">
                  {h.before ? `… ${h.before} ` : ''}
                  <b className="font-semibold text-accent">{h.match}</b>
                  {h.after ? ` ${h.after} …` : ''}
                </span>
              </button>
            ))
          ) : (
            <p className="px-2 py-1.5 text-[13px] text-subtle">Nada com esse texto neste vídeo.</p>
          )}
        </div>
      ) : null}
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Minimapa                                                            */
/* ------------------------------------------------------------------ */

const Minimap: React.FC<{
  width: number;
  left: number;
  pps: number;
  warnings: Warning[];
  onScroll: (left: number) => void;
}> = ({ width, left, pps, warnings, onScroll }) => {
  const { view, ix, clock } = useEditor();
  const ref = useRef<HTMLDivElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const drag = usePointerDrag();
  const total = view.duration || 1;
  useEffect(() => {
    const place = () => {
      if (head.current) head.current.style.left = `${(clock.t / total) * 100}%`;
    };
    place();
    return clock.subscribe(place);
  }, [clock, total]);
  const shots = useMemo(
    () =>
      [...ix.shots.values()].flat().map((s, k) => (
        <div key={k} className="ed-mini-shot" style={{ left: `${(s.t / total) * 100}%`, width: `max(1px, calc(${(s.dur / total) * 100}% - 0.5px))`, background: `${PROV[s.prov].color}aa` }} />
      )),
    [ix, total],
  );
  const onDown = (e: React.PointerEvent) => {
    const box = ref.current?.getBoundingClientRect();
    if (!box) return;
    e.preventDefault();
    const k = box.width / total;
    const onWindow = (e.target as HTMLElement).classList.contains('ed-mini-win');
    const grab = onWindow ? e.clientX - (e.target as HTMLElement).getBoundingClientRect().left : ((width / pps) * k) / 2;
    const move = (ev: PointerEvent | React.PointerEvent) => onScroll(((ev.clientX - box.left - grab) / k) * pps);
    if (!onWindow) {
      clock.seek((e.clientX - box.left) / k);
      move(e);
    }
    drag(move);
  };
  return (
    <div ref={ref} className="ed-mini" onPointerDown={onDown} aria-hidden="true">
      {view.segments.map((s, k) => (
        <div key={s.id} className="ed-mini-seg" style={{ left: `${(s.t / total) * 100}%`, width: `${(s.dur / total) * 100}%` }} title={s.text.slice(0, 140)}>
          {s.chapter || k + 1}
        </div>
      ))}
      {shots}
      {warnings.map((w, k) => (w.t === null ? null : <div key={k} className="ed-mini-warn" style={{ left: `${(w.t / total) * 100}%` }} />))}
      <div className="ed-mini-win" style={{ left: `${(left / pps / total) * 100}%`, width: `max(10px, ${Math.min(100, (width / pps / total) * 100)}%)` }} />
      <div ref={head} className="ed-mini-head" />
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Cursor                                                              */
/* ------------------------------------------------------------------ */

const Playhead: React.FC<{ pps: number; scroll: React.RefObject<HTMLDivElement | null> }> = ({ pps, scroll }) => {
  const { clock } = useEditor();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const place = () => {
      const x = clock.t * pps;
      if (ref.current) ref.current.style.transform = `translateX(${x}px)`;
      // Tocando, a timeline acompanha o cursor (vira a página quando ele chega perto da borda).
      const box = scroll.current;
      if (clock.playing && box && (x < box.scrollLeft || x > box.scrollLeft + box.clientWidth - 40)) box.scrollLeft = Math.max(0, x - 80);
    };
    place();
    return clock.subscribe(place);
  }, [clock, pps, scroll]);
  return <div ref={ref} className="ed-playhead" />;
};

/* ------------------------------------------------------------------ */
/* Timeline                                                            */
/* ------------------------------------------------------------------ */

type TrackDef = { id: string; label: string; icon: LucideIcon; height: number };

const HELP = [
  ['Espaço', 'tocar e pausar'],
  ['← →', 'um quadro (com Shift, 1 segundo)'],
  ['↑ ↓', 'cena anterior e próxima'],
  ['S', 'dividir a cena no cursor'],
  ['Del', 'apagar o que está selecionado'],
  ['Ctrl+Z · Ctrl+Y', 'desfazer e refazer'],
  ['Ctrl+roda', 'aproximar e afastar'],
  ['F', 'ver o vídeo inteiro'],
  ['Ctrl+F', 'buscar'],
  ['Esc', 'soltar a seleção'],
] as const;

export const Timeline: React.FC<{ registerReveal: (fn: (t: number, close?: boolean) => void) => void; onZoomKey: (fn: { fit: () => void }) => void }> = ({
  registerReveal,
  onZoomKey,
}) => {
  const ed = useEditor();
  const { view, ix, clock, sel, select, full, setFull } = ed;
  const actions = useActions();
  const warnings = useWarnings();
  const advanced = useAdvanced();
  const root = useRef<HTMLElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  const [left, setLeft] = useState(0);
  const total = view.duration || 1;
  const minPps = Math.max(0.5, (width - 20) / total);
  const [zoom, setZoom] = useState<number | null>(null); // null: o vídeo inteiro
  const pps = clamp(zoom ?? minPps, minPps, MAX_PPS);
  const ppsRef = useRef(pps);
  ppsRef.current = pps;

  useLayoutEffect(() => {
    const el = scroll.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Rolagem: uma atualização por quadro.
  const raf = useRef(0);
  const onScroll = useCallback(() => {
    cancelAnimationFrame(raf.current);
    raf.current = requestAnimationFrame(() => setLeft(scroll.current?.scrollLeft ?? 0));
  }, []);
  useEffect(() => () => cancelAnimationFrame(raf.current), []);

  // Zoom mantendo o ponto `anchor` (s) no mesmo lugar da tela.
  const keep = useRef<{ t: number; x: number } | null>(null);
  const zoomTo = useCallback(
    (next: number, anchor?: number) => {
      const el = scroll.current;
      if (!el) return;
      const t = anchor ?? clamp(clock.t, el.scrollLeft / ppsRef.current, (el.scrollLeft + el.clientWidth) / ppsRef.current);
      keep.current = { t, x: clamp(t * ppsRef.current - el.scrollLeft, 0, el.clientWidth) };
      setZoom(next <= minPps * 1.001 ? null : clamp(next, minPps, MAX_PPS));
    },
    [clock, minPps],
  );
  useLayoutEffect(() => {
    const el = scroll.current;
    const k = keep.current;
    if (!el || !k) return;
    keep.current = null;
    el.scrollLeft = Math.max(0, k.t * pps - k.x);
    setLeft(el.scrollLeft);
  }, [pps]);
  const fit = useCallback(() => {
    keep.current = { t: 0, x: 0 };
    setZoom(null);
  }, []);
  useEffect(() => onZoomKey({ fit }), [fit, onZoomKey]);

  /** Mostra o instante `t` no meio da timeline (`close`: aproxima o bastante para ler). */
  const reveal = useCallback(
    (t: number, close = false) => {
      const el = scroll.current;
      if (!el) return;
      if (close && ppsRef.current < 45) {
        keep.current = { t, x: el.clientWidth / 2 };
        setZoom(clamp(60, minPps, MAX_PPS));
        return;
      }
      const x = t * ppsRef.current;
      if (x < el.scrollLeft + 24 || x > el.scrollLeft + el.clientWidth - 24) el.scrollLeft = Math.max(0, x - el.clientWidth / 2);
    },
    [minPps],
  );
  useEffect(() => registerReveal(reveal), [registerReveal, reveal]);

  // Roda do mouse: Ctrl aproxima (no ponto do mouse), sozinha anda para os lados. Precisa ser não passiva.
  useEffect(() => {
    const el = scroll.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        const box = inner.current?.getBoundingClientRect();
        zoomTo(ppsRef.current * (e.deltaY < 0 ? 1.25 : 0.8), box ? (e.clientX - box.left) / ppsRef.current : undefined);
      } else if (!e.shiftKey && Math.abs(e.deltaY) > Math.abs(e.deltaX) && el.scrollWidth > el.clientWidth + 1) {
        e.preventDefault();
        el.scrollLeft += e.deltaY;
      }
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [zoomTo]);

  const span: Span = useMemo(() => {
    const pad = Math.max(200, width * 0.5);
    return { from: (left - pad) / pps, to: (left + width + pad) / pps };
  }, [left, width, pps]);

  const timeAt = useCallback((clientX: number) => {
    const box = inner.current?.getBoundingClientRect();
    return box ? (clientX - box.left) / ppsRef.current : 0;
  }, []);

  const textRows = useTextRows(ix, pps, full);
  const effectRows = useEffectRows(ix, pps);
  const tracks: TrackDef[] = [
    { id: 'react', label: 'Reações', icon: Laugh, height: 33 },
    { id: 'text', label: 'Textos', icon: Type, height: 5 + textRows.lanes * 22 },
    ...(full ? [{ id: 'fx', label: 'Efeitos', icon: Sparkles, height: 5 + effectRows.lanes * 22 }] : []),
    { id: 'video', label: 'Vídeo', icon: Film, height: VIDEO_H },
    { id: 'bg', label: 'Fundo', icon: Gamepad2, height: 31 },
    ...(full ? [{ id: 'cap', label: 'Legenda', icon: Captions, height: 24 }] : []),
    { id: 'narr', label: 'Narração', icon: Mic, height: 54 },
    ...(full ? [{ id: 'sfx', label: 'Sons', icon: AudioLines, height: 24 }] : []),
    { id: 'music', label: 'Trilha', icon: Music, height: 28 },
  ];

  /* ---------------------------------------------------------------- */
  /* Arrastar dentro da timeline                                       */
  /* ---------------------------------------------------------------- */

  const [tip, setTip] = useState<Tip>(null);
  const [ghost, setGhost] = useState<number | null>(null);
  const [cutDrag, setCutDrag] = useState<CutDrag>(null);
  const [fxDrag, setFxDrag] = useState<FxDrag>(null);
  const tipAt = (text: string, e: { clientX: number; clientY: number }): Tip => ({ text, x: clamp(e.clientX + 12, 4, window.innerWidth - 280), y: e.clientY - 36 });

  /** Segue o ponteiro até soltar; Esc cancela. */
  const drag = usePointerDrag();
  const escape = useRef<((ev: KeyboardEvent) => void) | null>(null);
  useEffect(() => () => {
    if (escape.current) window.removeEventListener('keydown', escape.current, true);
  }, []);
  const follow = useCallback(
    (e: React.PointerEvent, move: (ev: PointerEvent) => void, done: (moved: boolean) => void) => {
      e.preventDefault();
      e.stopPropagation();
      const x0 = e.clientX;
      let moved = false;
      const cancel = drag(
        (ev) => {
          if (!moved && Math.abs(ev.clientX - x0) < 4) return;
          moved = true;
          move(ev);
        },
        (cancelled) => {
          window.removeEventListener('keydown', onKey, true);
          escape.current = null;
          setTip(null);
          setGhost(null);
          setCutDrag(null);
          setFxDrag(null);
          if (!cancelled) done(moved);
        },
      );
      const onKey = (ev: KeyboardEvent) => {
        if (ev.key !== 'Escape') return;
        ev.preventDefault();
        ev.stopPropagation();
        cancel();
      };
      window.addEventListener('keydown', onKey, true);
      escape.current = onKey;
    },
    [drag],
  );

  const onCutDown = useCallback(
    (e: React.PointerEvent, scene: EditorScene) => {
      const words = cutWords(ix, scene);
      const t0 = scene.t;
      const x0 = e.clientX;
      let word: Word | null = null;
      follow(
        e,
        (ev) => {
          word = nearestWord(words, t0 + (ev.clientX - x0) / ppsRef.current);
          if (!word) return;
          const t = Math.max(0, word.t - 0.05);
          setCutDrag({ id: scene.id, t });
          setGhost(t);
          setTip(tipAt(`corta em “${word.text}” · ${clockText(word.t)}`, ev));
        },
        (moved) => {
          if (moved && word) void actions.cut(scene, word);
          else if (!moved) select({ type: 'scene', id: scene.id });
        },
      );
    },
    [actions, follow, ix, select],
  );

  // Corte pelo teclado: cada seta anda uma palavra a partir de onde a anterior parou, e grava uma vez só no fim (senão
  // as setas rápidas partiriam todas do lugar antigo, antes de a primeira gravar).
  const nudge = useRef<{ id: string; word: Word; timer: number } | null>(null);
  useEffect(() => () => window.clearTimeout(nudge.current?.timer), []);
  const onCutKey = useCallback(
    (e: React.KeyboardEvent, scene: EditorScene) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      e.stopPropagation();
      const going = nudge.current?.id === scene.id ? nudge.current : null;
      const from = going?.word.i ?? scene.range[0];
      const words = cutWords(ix, scene);
      const next = e.key === 'ArrowLeft' ? words.filter((w) => w.i < from).pop() : words.find((w) => w.i > from);
      if (!next) return;
      window.clearTimeout(nudge.current?.timer);
      const t = Math.max(0, next.t - 0.05);
      setCutDrag({ id: scene.id, t });
      setGhost(t);
      const timer = window.setTimeout(() => {
        nudge.current = null;
        setGhost(null);
        void actions.cut(scene, next).finally(() => setCutDrag((d) => (d?.id === scene.id ? null : d)));
      }, 350);
      nudge.current = { id: scene.id, word: next, timer };
    },
    [actions, ix],
  );

  const onFxDown = useCallback(
    (e: React.PointerEvent, item: FxItem) => {
      if (e.button !== 0) return;
      const { scene, fx } = item;
      const x0 = e.clientX;
      const t0 = fx.t;
      const locked = scene.locked;
      const words = fx.pinned ? ix.words.filter((w) => w.scene === scene.id) : ix.words;
      let word: Word | null = null;
      follow(
        e,
        (ev) => {
          if (locked) {
            setTip(tipAt('cena travada', ev));
            return;
          }
          word = nearestWord(words, t0 + (ev.clientX - x0) / ppsRef.current);
          if (!word) return;
          setFxDrag({ scene: scene.id, i: fx.i, t: word.t });
          setGhost(word.t);
          setTip(tipAt(`entra em “${word.text}” · ${clockText(word.t)}`, ev));
        },
        (moved) => {
          if (!moved) select({ type: 'fx', scene: scene.id, i: fx.i });
          else if (word && !(word.scene === scene.id && word.at === fx.at)) void actions.moveFx(scene.id, fx.i, word);
        },
      );
    },
    [actions, follow, ix, select],
  );

  const onRulerDown = (e: React.PointerEvent) => {
    e.preventDefault();
    const go = (ev: { clientX: number }) => clock.seek(timeAt(ev.clientX));
    go(e);
    drag(go);
  };

  /* ---------------------------------------------------------------- */
  /* Soltar material da biblioteca                                     */
  /* ---------------------------------------------------------------- */

  const payload = useSyncExternalStore(subscribeDrag, dragPayload);
  const [over, setOver] = useState<Over>(null);
  useEffect(() => {
    if (!payload) setOver(null);
  }, [payload]);

  const targetAt = (e: React.DragEvent): DropTarget => {
    const t = clamp(timeAt(e.clientX), 0, total - 0.02);
    const el = e.target as HTMLElement;
    const track = el.closest<HTMLElement>('[data-track]')?.dataset.track ?? 'video';
    const scene = sceneAt(view, t) ?? null;
    const shots = scene ? (ix.shots.get(scene.id) ?? []) : [];
    const shot = scene && shots.length > 1 ? (shots.find((s) => t >= s.t && t < s.t + s.dur)?.i ?? null) : null;
    return { track, t, scene, shot, word: nearestWord(ix.words, t) };
  };
  const onDragOver = (e: React.DragEvent) => {
    const p = dragPayload();
    if (!p) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
    const target = targetAt(e);
    let text: string;
    if (p.kind === 'meme' || p.kind === 'sound') {
      target.track = p.kind === 'meme' ? 'react' : 'sfx';
      text = target.word ? `entra em “${target.word.text}” · ${clockText(target.word.t)}` : 'sem palavra aqui';
      setGhost(target.word?.t ?? null);
    } else if (target.track === 'bg') {
      text = p.kind === 'video' ? 'toca mudo no fundo do vídeo' : 'só vídeo seu vai para o fundo';
      setGhost(null);
    } else {
      target.track = 'video';
      text = target.scene ? (target.scene.locked ? `a cena ${target.scene.n} está travada` : `troca o material da cena ${target.scene.n}`) : '';
      setGhost(null);
    }
    setOver({ target, tip: tipAt(text, e) });
  };
  const leave = () => {
    setOver(null);
    setGhost(null);
  };
  const onDrop = (e: React.DragEvent) => {
    const p = dragPayload();
    const at = over?.target;
    leave();
    if (!p) return;
    e.preventDefault();
    actions.drop(p, at ?? targetAt(e));
  };

  /* ---------------------------------------------------------------- */
  /* Altura, avisos, ruler                                             */
  /* ---------------------------------------------------------------- */

  const setHeight = (h: number) => {
    const el = root.current?.parentElement;
    if (!el) return;
    const value = clamp(h, 200, window.innerHeight - 260);
    el.style.setProperty('--ed-timeline', `${Math.round(value)}px`);
    localStorage.setItem('vulto.timeline.altura', String(Math.round(value)));
  };
  useEffect(() => {
    const saved = Number(localStorage.getItem('vulto.timeline.altura'));
    if (saved > 0) setHeight(saved);
  }, []);
  const onGripDown = (e: React.PointerEvent) => {
    e.preventDefault();
    drag((ev) => setHeight(window.innerHeight - ev.clientY));
  };

  const placed = warnings.filter((w) => w.t !== null);
  const [warnAt, setWarnAt] = useState(-1);
  const goTo = (t: number, scene: string | null) => {
    clock.seek(t + 0.05);
    const id = scene ?? sceneAt(view, t + 0.05)?.id;
    if (id) select({ type: 'scene', id }, { seek: false });
    reveal(t, true);
  };
  const nextWarning = () => {
    if (!placed.length) {
      select(null);
      ed.setPanel('inspector');
      return;
    }
    const k = (warnAt + 1) % placed.length;
    setWarnAt(k);
    goTo(placed[k].t as number, placed[k].scene);
    setTipFor(placed[k]);
  };
  const [shownWarning, setTipFor] = useState<Warning | null>(null);
  useEffect(() => {
    if (!shownWarning) return;
    const timer = window.setTimeout(() => setTipFor(null), 6000);
    return () => window.clearTimeout(timer);
  }, [shownWarning]);

  const step = RULER_STEPS.find((s) => s * pps > 62) ?? 120;
  const ticks = useMemo(() => {
    const out: number[] = [];
    const from = Math.max(0, Math.floor(span.from / step) * step);
    for (let t = from; t <= Math.min(total, span.to); t += step) out.push(t);
    return out;
  }, [span, step, total]);

  const sliderValue = minPps >= MAX_PPS ? 0 : (100 * Math.log(pps / minPps)) / Math.log(MAX_PPS / minPps);
  const [help, setHelp] = useState(false);
  const remove = removeLabel(ed);
  const trackProps = { ix, pps, span, sel, onSelect: select };
  const onZoomScene = useCallback(
    (scene: EditorScene) => {
      const el = scroll.current;
      if (!el) return;
      keep.current = { t: scene.t + scene.dur / 2, x: el.clientWidth / 2 };
      setZoom(clamp((el.clientWidth * 0.55) / Math.max(0.4, scene.dur), minPps, MAX_PPS));
      clock.seek(scene.t + 0.02);
    },
    [clock, minPps],
  );
  const overTrack = over?.target.track;

  return (
    <section ref={root} className="ed-tl" aria-label="Timeline">
      <div
        className="ed-grip"
        role="separator"
        aria-orientation="horizontal"
        aria-label="Altura da timeline"
        tabIndex={0}
        onPointerDown={onGripDown}
        onKeyDown={(e) => {
          if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
          e.preventDefault();
          e.stopPropagation();
          setHeight((root.current?.offsetHeight ?? 430) + (e.key === 'ArrowUp' ? 24 : -24));
        }}
      />

      <div className="flex shrink-0 items-center gap-1.5 overflow-x-auto border-b border-line px-2.5 py-1.5 [scrollbar-width:none] lg:overflow-visible">
        <SearchBox onGo={goTo} />
        {advanced ? (
          <Button
            size="sm"
            icon={TriangleAlert}
            onClick={nextWarning}
            disabled={!warnings.length}
            title={warnings.length ? `${plural(warnings.length, 'aviso', 'avisos')} da checagem: ir para o próximo` : 'Nenhum aviso'}
            className="shrink-0 tabular-nums"
          >
            {warnings.length}
          </Button>
        ) : null}
        <Button size="sm" icon={Scissors} onClick={actions.split} disabled={Boolean(ed.blocked)} title="Dividir a cena no cursor (S)" className="shrink-0">
          Dividir
        </Button>
        <Button size="sm" icon={Trash2} onClick={actions.removeSelected} disabled={!remove || Boolean(ed.blocked)} title={remove ?? 'Selecione algo para apagar'} className="shrink-0">
          Apagar
        </Button>
        <span className="flex-1" />
        <SegmentedControl
          size="sm"
          label="Faixas"
          className="shrink-0 flex-nowrap"
          options={[
            { id: 'simples', label: 'Simples', title: 'Só as faixas do dia a dia' },
            { id: 'completo', label: 'Completo', title: 'Também efeitos, legenda e sons' },
          ]}
          value={full ? 'completo' : 'simples'}
          onChange={(id) => setFull(id === 'completo')}
        />
        <Button size="sm" icon={Maximize2} onClick={fit} title="Ver o vídeo inteiro (F)" className="shrink-0">
          Tudo
        </Button>
        <IconButton size="sm" label="Afastar" icon={Minus} onClick={() => zoomTo(pps / 1.5)} />
        <input
          type="range"
          min={0}
          max={100}
          step={1}
          value={Math.round(sliderValue)}
          onChange={(e) => zoomTo(minPps * Math.pow(MAX_PPS / minPps, Number(e.target.value) / 100))}
          aria-label="Zoom da timeline"
          className="w-28 shrink-0 max-sm:hidden"
        />
        <IconButton size="sm" label="Aproximar" icon={Plus} onClick={() => zoomTo(pps * 1.5)} />
        <div className="relative">
          <IconButton size="sm" label="Atalhos do teclado" icon={CircleHelp} aria-expanded={help} onClick={() => setHelp((v) => !v)} />
          {help ? (
            <div className="absolute bottom-full right-0 z-40 mb-1 w-80 rounded-xl border border-line-strong bg-raised p-3 shadow-2xl shadow-black/60">
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[13px]">
                {HELP.map(([key, text]) => (
                  <React.Fragment key={key}>
                    <dt className="font-semibold text-fg">{key}</dt>
                    <dd className="text-muted">{text}</dd>
                  </React.Fragment>
                ))}
              </dl>
              <p className="mt-2 border-t border-line pt-2 text-[13px] text-muted">
                Arraste a borda entre duas cenas: o corte gruda na palavra. Arraste um vídeo seu para uma cena ou para o Fundo, e um meme para a palavra em que ele entra.
              </p>
            </div>
          ) : null}
        </div>
      </div>

      <Minimap width={width} left={left} pps={pps} warnings={placed} onScroll={(x) => scroll.current && (scroll.current.scrollLeft = x)} />

      <div className="ed-body">
        <div className="ed-heads" aria-hidden="true">
          <div className="ed-head" style={{ height: 24 }} />
          {tracks.map((t) => (
            <div key={t.id} className="ed-head" style={{ height: t.height }} title={t.label}>
              <t.icon size={14} className="shrink-0" />
              <span>{t.label}</span>
            </div>
          ))}
        </div>
        <div ref={scroll} className="ed-scroll" onScroll={onScroll}>
          <div ref={inner} className="ed-inner" style={{ width: Math.ceil(total * pps) + 20 }}>
            <div className="ed-ruler" onPointerDown={onRulerDown}>
              {ticks.map((t) => (
                <span key={t} style={{ left: t * pps }}>
                  {step < 1 ? clockText(t) : clockShort(t)}
                </span>
              ))}
              {placed.map((w, k) =>
                (w.t as number) >= span.from && (w.t as number) <= span.to ? (
                  <button
                    key={k}
                    type="button"
                    className="ed-warn"
                    style={{ left: Math.max(9, (w.t as number) * pps) }}
                    title={`${w.title}${w.detail ? `: ${w.detail}` : ''}`}
                    aria-label={`Aviso: ${w.title}`}
                    onPointerDown={(e) => e.stopPropagation()}
                    onClick={() => {
                      goTo(w.t as number, w.scene);
                      setTipFor(w);
                    }}
                  >
                    <TriangleAlert size={14} aria-hidden="true" className="mx-auto" />
                  </button>
                ) : null,
              )}
            </div>
            <div
              onDragOver={onDragOver}
              onDragLeave={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) leave();
              }}
              onDrop={onDrop}
              onClick={(e) => {
                if (!(e.target as HTMLElement).matches('[data-track]')) return;
                select(null);
                clock.seek(timeAt(e.clientX));
              }}
            >
              {tracks.map((t) => (
                <div key={t.id} className="ed-track" data-track={t.id} data-drop={overTrack === t.id && t.id !== 'video' ? '' : undefined} style={{ height: t.height }}>
                  {t.id === 'react' ? <ReactionTrack {...trackProps} drag={fxDrag} onDown={onFxDown} /> : null}
                  {t.id === 'text' ? <TextTrack {...trackProps} rows={textRows.rows} drag={fxDrag} onDown={onFxDown} /> : null}
                  {t.id === 'fx' ? <EffectTrack {...trackProps} rows={effectRows.rows} drag={fxDrag} onDown={onFxDown} /> : null}
                  {t.id === 'video' ? (
                    <VideoTrack
                      {...trackProps}
                      full={full}
                      drag={cutDrag}
                      overScene={overTrack === 'video' ? (over?.target.scene?.id ?? null) : null}
                      onCutDown={onCutDown}
                      onCutKey={onCutKey}
                      onZoom={onZoomScene}
                    />
                  ) : null}
                  {t.id === 'bg' ? <BackgroundTrack {...trackProps} /> : null}
                  {t.id === 'cap' ? <CaptionTrack {...trackProps} /> : null}
                  {t.id === 'narr' ? <NarrationTrack {...trackProps} /> : null}
                  {t.id === 'sfx' ? <SoundTrack {...trackProps} /> : null}
                  {t.id === 'music' ? <MusicTrack {...trackProps} /> : null}
                </div>
              ))}
            </div>
            {ghost !== null ? <div className="ed-ghost" style={{ left: ghost * pps }} /> : null}
            <Playhead pps={pps} scroll={scroll} />
          </div>
        </div>
      </div>

      {shownWarning ? (
        <div role="status" className="absolute left-1/2 top-12 z-40 flex max-w-[min(640px,92%)] -translate-x-1/2 items-start gap-2 rounded-lg border border-amber-300/40 bg-raised px-3 py-2 text-[13px] shadow-2xl shadow-black/60">
          <TriangleAlert size={15} aria-hidden="true" className="mt-0.5 shrink-0 text-amber-200" />
          <span>
            <b className="font-semibold">{shownWarning.title}</b>
            {shownWarning.detail ? <span className="text-muted">: {shownWarning.detail}</span> : null}
          </span>
        </div>
      ) : null}
      {(over?.tip ?? tip) ? (
        <div className="ed-tip" style={{ left: (over?.tip ?? tip)?.x, top: (over?.tip ?? tip)?.y }}>
          {(over?.tip ?? tip)?.text}
        </div>
      ) : null}
    </section>
  );
};

export type { Selection };
