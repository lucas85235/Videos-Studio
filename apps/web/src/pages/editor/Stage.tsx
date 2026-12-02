/* O vídeo no meio da tela (na Timeline e nas cenas), com a timeline do documento de agora. O som é a mixagem do rascunho
 * (ou do último build) enquanto a fala é a mesma; se a fala mudou, toca a narração trecho a trecho (no tempo certo), sem a
 * trilha. A velocidade vale para o vídeo e o som juntos, e o navegador mantém o tom da voz. */
import { Player, type PlayerRef } from '@remotion/player';
import { VideoTimeline, type TimelineProps } from '@vstudio/renderer';
import { Check, CircleCheck, CircleX, Info, Maximize, Pause, Play, SkipBack, SkipForward, TriangleAlert, Undo2, Volume2, VolumeX, X } from 'lucide-react';
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Audio, Sequence } from 'remotion';
import { fileUrl } from '../../api';
import { readLocal, useLiveJob, writeLocal } from '../../shell/data';
import { Button, buttonClass, IconButton, PLAYBACK_RATES } from '../../ui';
import { clock as clockText, sceneIndexAt } from './model';
import { useClock, useEditor } from './state';

type Voice = { url: string; from: number; frames: number };

const EditorComposition: React.FC<TimelineProps & { mixUrl: string | null; voices: Voice[] }> = ({ mixUrl, voices, ...props }) => (
  <>
    <VideoTimeline {...props} />
    {mixUrl ? <Audio src={mixUrl} /> : null}
    {voices.map((v) => (
      <Sequence key={`${v.url}@${v.from}`} from={v.from} durationInFrames={v.frames} layout="none">
        <Audio src={v.url} />
      </Sequence>
    ))}
  </>
);

/** Maior retângulo com a proporção do vídeo que cabe na caixa. */
const useFit = (ratio: number) => {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  useLayoutEffect(() => {
    const box = ref.current;
    if (!box) return;
    const measure = () => {
      const { clientWidth, clientHeight } = box;
      const w = Math.floor(Math.min(clientWidth, clientHeight * ratio));
      const h = Math.floor(w / ratio);
      setSize((s) => (s && s.w === w && s.h === h ? s : { w, h }));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, [ratio]);
  return { ref, size };
};

const Time: React.FC = () => {
  const { clock, view } = useEditor();
  const text = useClock(clock, (t) => clockText(t));
  return (
    <span className="min-w-28 text-center text-[13px] tabular-nums text-muted">
      <span className="text-fg">{text}</span> / {clockText(view.duration)}
    </span>
  );
};

const TONE = {
  good: { icon: CircleCheck, className: 'text-emerald-300' },
  info: { icon: Info, className: 'text-sky-300' },
  warn: { icon: TriangleAlert, className: 'text-amber-200' },
  bad: { icon: CircleX, className: 'text-red-300' },
};

/** O aviso da última edição, embaixo do vídeo. */
const NoticeBar: React.FC = () => {
  const { notice, notify, undo, canUndo } = useEditor();
  const tone = TONE[notice?.tone ?? 'info'];
  return (
    <div aria-live="polite" className="pointer-events-none absolute inset-x-2 bottom-14 z-20 flex justify-center">
      {notice ? (
        <div className="pointer-events-auto flex max-w-[min(560px,100%)] animate-toast-in items-center gap-2 rounded-lg border border-line-strong bg-raised/95 py-1 pl-3 pr-1 text-[13px] shadow-2xl shadow-black/60">
          <tone.icon size={16} aria-hidden="true" className={`shrink-0 ${tone.className}`} />
          <span className="min-w-0 py-0.5">
            <b className="font-semibold">{notice.title}</b>
            {notice.description ? <span className="text-muted"> · {notice.description}</span> : null}
          </span>
          {notice.undo && canUndo ? (
            <Button
              size="sm"
              icon={Undo2}
              onClick={() => {
                notify(null);
                undo();
              }}
              className="shrink-0"
            >
              Desfazer
            </Button>
          ) : null}
          <IconButton size="sm" label="Fechar o aviso" icon={X} onClick={() => notify(null)} />
        </div>
      ) : null}
    </div>
  );
};

/** Sem narração gravada o vídeo toca mudo: diz por quê, em cima dele, até o som de rascunho sair. */
const MuteNote: React.FC = () => {
  const { view, sound } = useEditor();
  const job = useLiveJob(sound.kind === 'running' && sound.job.kind === 'sound' ? sound.job : null);
  if (view.audio.voice !== 'estimada') return null;
  const text = job
    ? `Gravando a narração… ${Math.round(job.progress * 100)}%`
    : sound.kind === 'running' || (sound.kind === 'gate' && sound.soon)
      ? 'O som sai em instantes'
      : 'Ainda sem som';
  return (
    <span
      role="status"
      className="pointer-events-none absolute left-1/2 top-4 z-10 inline-flex -translate-x-1/2 items-center gap-1.5 whitespace-nowrap rounded-md bg-black/75 px-2 py-1 text-xs text-fg"
    >
      <VolumeX size={14} aria-hidden="true" className="text-amber-200" />
      {text}
    </span>
  );
};

const RATE_KEY = 'vulto.player.velocidade';
const isRate = (v: unknown): v is number => typeof v === 'number' && PLAYBACK_RATES.includes(v);
const rateText = (rate: number) => `${String(rate).replace('.', ',')}x`;

/** A velocidade do vídeo: um botão com a de agora e a lista por cima dele. Vale nas Cenas e na Timeline, e fica guardada. */
const Speed: React.FC<{ value: number; onChange: (rate: number) => void }> = ({ value, onChange }) => {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    box.current?.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus();
    const away = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', away);
    return () => document.removeEventListener('pointerdown', away);
  }, [open]);
  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };
  // As setas, o espaço e o Esc ficam no menu: não andam o vídeo nem tocam por baixo dele.
  const onKey = (e: React.KeyboardEvent) => {
    const items = [...(box.current?.querySelectorAll<HTMLButtonElement>('[role=menuitemradio]') ?? [])];
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === 'Escape' || e.key === 'Tab') {
      if (e.key === 'Escape') e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      e.stopPropagation();
      const next = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : (at + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      items[next]?.focus();
    } else if (e.key === ' ' || e.key === 'Enter' || e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.stopPropagation();
    }
  };
  return (
    <div ref={box} className="relative" onKeyDown={open ? onKey : undefined}>
      <button
        ref={trigger}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Velocidade: ${rateText(value)}`}
        title="Velocidade"
        onClick={() => setOpen((o) => !o)}
        className={`${buttonClass({ variant: 'ghost', size: 'sm' })} min-w-11 tabular-nums ${value !== 1 ? 'text-accent' : ''}`}
      >
        {rateText(value)}
      </button>
      {open ? (
        <div role="menu" aria-label="Velocidade" className="absolute bottom-full right-0 z-30 mb-1.5 flex min-w-28 flex-col rounded-lg border border-line-strong bg-raised p-1 shadow-2xl shadow-black/60">
          {PLAYBACK_RATES.map((rate) => (
            <button
              key={rate}
              type="button"
              role="menuitemradio"
              aria-checked={rate === value}
              onClick={() => {
                onChange(rate);
                close();
              }}
              className="flex items-center justify-between gap-3 rounded-md px-2 py-1 text-left text-[13px] tabular-nums text-fg hover:bg-card focus-visible:bg-card"
            >
              {rate === 1 ? 'Normal' : rateText(rate)}
              {rate === value ? <Check size={14} strokeWidth={2.5} aria-hidden="true" className="text-accent" /> : null}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
};

export const Stage: React.FC = () => {
  const { view, clock } = useEditor();
  const t = view.timeline;
  const origin = window.location.origin;
  const playerRef = useRef<PlayerRef>(null);
  const shell = useRef<HTMLDivElement>(null);
  const { ref: boxRef, size } = useFit(view.width / view.height);
  const [muted, setMuted] = useState(false);
  const [rate, setRate] = useState(() => readLocal(RATE_KEY, 1, isRate));
  const changeRate = (value: number) => {
    setRate(value);
    writeLocal(RATE_KEY, value);
  };

  const inputProps = useMemo(() => {
    const voices: Voice[] = view.audio.synced
      ? []
      : t.narration
          .filter((n) => n.path)
          .map((n) => ({ url: `${origin}${fileUrl(n.path)}`, from: Math.round(n.start * t.fps), frames: Math.max(1, Math.ceil(n.duration * t.fps)) }));
    return {
      ...t,
      isChunk: false,
      assetBaseUrl: `${origin}/files/`,
      fontBaseUrl: origin,
      mixUrl: view.audio.synced && t.mix ? `${origin}${fileUrl(t.mix)}` : null,
      voices,
    };
  }, [t, view.audio.synced, origin]);

  const ready = size !== null;
  useEffect(() => {
    const player = playerRef.current;
    if (!player || !ready) return;
    return clock.attach(player, view.fps, view.frames);
  }, [clock, ready, view.fps, view.frames]);

  const toggleMute = useCallback(() => {
    const player = playerRef.current;
    if (!player) return;
    if (player.isMuted()) player.unmute();
    else player.mute();
    setMuted(player.isMuted());
  }, []);

  const playing = useClock(clock, (_t, p) => p);
  const index = useClock(clock, (time) => sceneIndexAt(view, time));
  const jump = (step: number) => {
    const scene = view.scenes[Math.min(view.scenes.length - 1, Math.max(0, index + step))];
    if (!scene) return;
    // Voltar no meio da cena vai para o começo dela (como em qualquer player).
    if (step < 0 && clock.t - view.scenes[index].t > 0.6) clock.seek(view.scenes[index].t);
    else clock.seek(scene.t);
  };
  const expand = () => {
    const el = shell.current;
    if (!el) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void el.requestFullscreen?.();
  };

  return (
    <section aria-label="Vídeo" className="ed-stage @container relative flex min-h-0 min-w-0 flex-col bg-black">
      <div ref={shell} className="relative min-h-0 flex-1 bg-black p-2">
        <MuteNote />
        <div ref={boxRef} className="grid h-full w-full place-items-center overflow-hidden" onClick={(e) => clock.toggle(e)}>
          {size ? (
            <Player
              ref={playerRef}
              component={EditorComposition}
              inputProps={inputProps}
              durationInFrames={Math.max(1, view.frames)}
              fps={view.fps}
              compositionWidth={view.width}
              compositionHeight={view.height}
              acknowledgeRemotionLicense
              clickToPlay={false}
              spaceKeyToPlayOrPause={false}
              moveToBeginningWhenEnded={false}
              playbackRate={rate}
              style={{ width: size.w, height: size.h, borderRadius: 6, overflow: 'hidden' }}
            />
          ) : null}
        </div>
      </div>
      <div className="flex shrink-0 flex-wrap items-center justify-center gap-1.5 border-t border-line bg-panel px-2 py-1.5">
        <IconButton label="Cena anterior" icon={SkipBack} onClick={() => jump(-1)} />
        <IconButton label={playing ? 'Pausar (espaço)' : 'Tocar (espaço)'} icon={playing ? Pause : Play} variant="secondary" onClick={(e) => clock.toggle(e)} className="w-11" />
        <IconButton label="Próxima cena" icon={SkipForward} onClick={() => jump(1)} />
        <Time />
        <span className="rounded-md border border-line-strong px-1.5 py-0.5 text-xs tabular-nums text-muted @max-[430px]:hidden">
          Cena {index + 1} de {view.scenes.length}
        </span>
        <Speed value={rate} onChange={changeRate} />
        <IconButton label={muted ? 'Ligar o som' : 'Tirar o som'} icon={muted ? VolumeX : Volume2} onClick={toggleMute} />
        <IconButton label="Tela cheia" icon={Maximize} onClick={expand} className="max-sm:hidden" />
      </div>
      <NoticeBar />
    </section>
  );
};
