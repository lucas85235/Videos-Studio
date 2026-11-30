// Peças dos Meus vídeos: textos, miniatura, prévia muda e o interruptor.
import { Film, VideoOff } from 'lucide-react';
import React, { useEffect, useId, useRef, useState } from 'react';
import { GENERAL_COLLECTION, type OwnVideo, type VideoItem, videoUrl } from '../../apiVideos';

export const GENERAL_NAME = 'Todos os canais';

/** "0:24", "12:05" ou "1:02:30". */
export const clock = (seconds: number) => {
  const total = Math.max(0, Math.round(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
};

/** "1080p60", "720p". */
export const quality = (v: OwnVideo) => (v.w && v.h ? `${Math.min(v.w, v.h)}p${v.fps >= 48 ? Math.round(v.fps) : ''}` : '');

/** O arquivo abriu no servidor (o que não abre fica na lista, sem duração). */
export const opens = (v: OwnVideo) => v.dur > 0;

export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

export const videosCount = (n: number) => plural(n, 'vídeo', 'vídeos');

/** Nome da coleção: o do canal, ou "Todos os canais". */
export const collectionName = (id: string, names: ReadonlyMap<string, string>) =>
  id === GENERAL_COLLECTION ? GENERAL_NAME : (names.get(id) ?? 'Canal apagado');

/** Texto sem acento nem caixa, para buscar. */
export const fold = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

/** "Fundo de 2 projetos · em cenas de 1 projeto"; null quando não é usado. */
export const usesText = (v: VideoItem): string | null => {
  const background = v.used_in.filter((u) => u.how === 'fundo').length;
  const scenes = v.used_in.filter((u) => u.how === 'cena').length;
  const parts = [
    background ? `fundo de ${plural(background, 'projeto', 'projetos')}` : '',
    scenes ? `em cenas de ${plural(scenes, 'projeto', 'projetos')}` : '',
  ].filter(Boolean);
  if (!parts.length) return null;
  const text = parts.join(' · ');
  return text[0].toUpperCase() + text.slice(1);
};

const prefersReducedMotion = () => {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return false;
  }
};

/** Solta o arquivo já: só tirar o `<video>` da tela deixa o navegador baixando (e o Windows não deixa apagar nem mover
 * um arquivo aberto). */
const release = (el: HTMLVideoElement | null) => {
  if (!el) return;
  el.pause();
  el.removeAttribute('src');
  el.load();
};

/** Player com controles que solta o arquivo ao sair da tela. */
export const Player: React.FC<{ video: OwnVideo; className?: string }> = ({ video, className = '' }) => {
  const ref = useRef<HTMLVideoElement>(null);
  const [broken, setBroken] = useState(false);
  const url = videoUrl(video.path);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.src = url;
    setBroken(false);
    return () => release(el);
  }, [url]);
  return (
    <div className={`relative overflow-hidden rounded-lg border border-line bg-black ${className}`}>
      <video
        ref={ref}
        controls
        playsInline
        preload="metadata"
        poster={video.thumb ? videoUrl(video.thumb) : undefined}
        aria-label={`Vídeo ${video.title}`}
        onError={() => {
          if (ref.current?.getAttribute('src')) setBroken(true);
        }}
        className="aspect-video w-full bg-black object-contain"
      />
      {broken ? (
        <p className="absolute inset-x-0 top-0 bg-black/85 px-3 py-2 text-[13px] text-fg">
          O navegador não toca este formato, mas o vídeo entra normal nos seus vídeos.
        </p>
      ) : null}
    </div>
  );
};

/** O vídeo tocando mudo por cima da miniatura, a partir do mesmo instante dela (aparece só quando já há imagem). */
const MutedPreview: React.FC<{ video: OwnVideo; onBroken: () => void }> = ({ video, onBroken }) => {
  const ref = useRef<HTMLVideoElement>(null);
  const [ready, setReady] = useState(false);
  const broken = useRef(onBroken);
  broken.current = onBroken;
  const { path, dur } = video;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fail = () => {
      if (el.getAttribute('src')) broken.current();
    };
    el.muted = true; // o React não escreve o atributo `muted`: sem isto o navegador barra o autoplay
    el.onloadedmetadata = () => {
      el.currentTime = dur * 0.45;
    };
    el.onerror = fail;
    el.src = videoUrl(path);
    el.play().catch(() => undefined);
    return () => {
      el.onerror = null;
      release(el);
    };
  }, [path, dur]);
  return (
    <video
      ref={ref}
      loop
      playsInline
      tabIndex={-1}
      aria-hidden="true"
      onPlaying={() => setReady(true)}
      className={`absolute inset-0 h-full w-full bg-black object-contain transition-opacity duration-150 ${ready ? 'opacity-100' : 'opacity-0'}`}
    />
  );
};

/**
 * Prévia ao passar o mouse ou focar pelo teclado: `active` liga depois de um instante (atravessar a grade com o mouse não
 * abre um vídeo por cartão). Com "reduzir movimento" no sistema, ou num arquivo que não abre, nunca liga.
 */
export const usePreview = (video: OwnVideo) => {
  const [active, setActive] = useState(false);
  const [broken, setBroken] = useState(false);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const start = () => {
    window.clearTimeout(timer.current);
    if (broken || !opens(video) || prefersReducedMotion()) return;
    timer.current = window.setTimeout(() => setActive(true), 220);
  };
  const stop = () => {
    window.clearTimeout(timer.current);
    setActive(false);
  };
  return {
    active: active && !broken,
    onBroken: () => setBroken(true),
    handlers: {
      onPointerEnter: (e: React.PointerEvent) => {
        if (e.pointerType !== 'touch') start();
      },
      onPointerLeave: stop,
      onFocus: (e: React.FocusEvent) => {
        if (e.currentTarget.matches(':focus-visible')) start();
      },
      onBlur: stop,
    },
  };
};

/** Quadro 16:9 com a miniatura (inteira, sem cortar o vídeo em pé), a duração e, com `playing`, a prévia muda. */
export const Thumb: React.FC<{ video: OwnVideo; playing?: boolean; onBroken?: () => void; children?: React.ReactNode }> = ({
  video,
  playing,
  onBroken = () => undefined,
  children,
}) => (
  <span className="relative block aspect-video w-full overflow-hidden bg-black">
    {video.thumb ? (
      // O tamanho no endereço: o arquivo trocado na pasta ganha outra miniatura com o mesmo nome.
      <img src={`${videoUrl(video.thumb)}?v=${video.size}`} alt="" loading="lazy" decoding="async" className="h-full w-full object-contain" />
    ) : (
      <span className="flex h-full items-center justify-center bg-raised text-subtle">
        {opens(video) ? <Film size={24} aria-hidden="true" /> : <VideoOff size={24} aria-hidden="true" />}
      </span>
    )}
    {playing ? <MutedPreview video={video} onBroken={onBroken} /> : null}
    {opens(video) ? (
      <span className="absolute bottom-1.5 right-1.5 rounded-md bg-black/80 px-1.5 py-0.5 text-xs font-medium tabular-nums leading-4 text-fg">
        <span className="sr-only">Duração: </span>
        {clock(video.dur)}
      </span>
    ) : null}
    {children}
  </span>
);

/** Interruptor liga/desliga (role=switch), com o texto ao lado. */
export const Switch: React.FC<{
  label: React.ReactNode;
  description?: React.ReactNode;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
}> = ({ label, description, checked, onChange, disabled }) => {
  const labelId = useId();
  const descId = useId();
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0">
        <div id={labelId} className="text-sm font-medium text-fg">
          {label}
        </div>
        {description ? (
          <p id={descId} className="text-[13px] leading-snug text-subtle">
            {description}
          </p>
        ) : null}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={labelId}
        aria-describedby={description ? descId : undefined}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition-colors disabled:opacity-50 ${
          checked ? 'border-accent bg-accent' : 'border-line-input bg-canvas hover:border-[#7a7a86]'
        }`}
      >
        <span
          aria-hidden="true"
          className={`absolute left-0.5 top-1/2 h-4.5 w-4.5 -translate-y-1/2 rounded-full transition-transform ${
            checked ? 'translate-x-5 bg-on-accent' : 'bg-muted'
          }`}
        />
      </button>
    </div>
  );
};
