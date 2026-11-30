/* Que parte de um vídeo seu a cena mostra: o vídeo toca a partir do ponto escolhido, pelo tempo da cena, em laço. */
import { Pause, Play, X } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { thumbUrl } from '../../apiEditor';
import { videoUrl } from '../../apiVideos';
import { Button, IconButton } from '../../ui';
import { usePointerDrag } from './drag';
import { clamp, clock as clockText, secs } from './model';

const TILES = 12;

export const TrimDialog: React.FC<{
  path: string;
  title: string;
  /** Onde o trecho começa hoje (s). */
  start: number;
  /** Quanto a cena mostra (s). */
  seconds: number;
  onPick: (start: number) => void;
  onClose: () => void;
}> = ({ path, title, start, seconds, onPick, onClose }) => {
  const dialog = useRef<HTMLDialogElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const strip = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState(start);
  const [dur, setDur] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [broken, setBroken] = useState(false);
  const head = useRef<HTMLDivElement>(null);
  const drag = usePointerDrag();
  const last = Math.max(0, dur - Math.min(seconds, dur));
  const atRef = useRef(at);
  atRef.current = at;

  useEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal();
  }, []);

  // Toca só o trecho: passou do fim, volta para o começo dele.
  useEffect(() => {
    const v = video.current;
    if (!v) return;
    let raf = 0;
    const tick = () => {
      if (v.currentTime > atRef.current + seconds || v.currentTime < atRef.current - 0.3) v.currentTime = atRef.current;
      if (head.current && v.duration) head.current.style.left = `${(v.currentTime / v.duration) * 100}%`;
      raf = requestAnimationFrame(tick);
    };
    if (playing) raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, seconds]);

  const move = (t: number) => {
    const next = clamp(t, 0, last);
    setAt(next);
    if (video.current) video.current.currentTime = next;
    if (head.current && dur) head.current.style.left = `${(next / dur) * 100}%`;
  };
  const onDown = (e: React.PointerEvent) => {
    const box = strip.current?.getBoundingClientRect();
    if (!box || !dur) return;
    e.preventDefault();
    const inside = (e.clientX - box.left) / box.width * dur;
    // Pegou dentro da janela: arrasta a partir dali. Fora: a janela vai para o ponto.
    const grab = inside >= at && inside <= at + seconds ? inside - at : Math.min(seconds, dur) / 2;
    const go = (ev: { clientX: number }) => move(((ev.clientX - box.left) / box.width) * dur - grab);
    go(e);
    drag(go);
  };
  const toggle = () => {
    const v = video.current;
    if (!v) return;
    if (v.paused) {
      v.currentTime = at;
      void v.play();
    } else v.pause();
  };

  return (
    <dialog
      ref={dialog}
      aria-label="Escolher o trecho do vídeo"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onKeyDown={(e) => e.stopPropagation()}
      onClick={(e) => {
        if (e.target === dialog.current) onClose();
      }}
      className="m-auto w-[min(720px,calc(100vw-2rem))] rounded-xl border border-line-strong bg-card p-0 text-fg shadow-2xl shadow-black/60 backdrop:bg-black/60"
    >
      <div className="flex flex-col gap-3 p-4">
        <div className="flex items-start gap-2">
          <h2 className="min-w-0 flex-1 truncate text-base font-bold">{title}</h2>
          <IconButton label="Fechar" icon={X} size="sm" onClick={onClose} />
        </div>
        <video
          ref={video}
          src={videoUrl(path)}
          muted
          playsInline
          preload="auto"
          onLoadedMetadata={(e) => {
            const v = e.currentTarget;
            setDur(v.duration);
            v.currentTime = Math.min(start, Math.max(0, v.duration - 0.1));
          }}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onError={() => setBroken(true)}
          onClick={toggle}
          className="max-h-[46vh] w-full rounded-lg bg-black object-contain"
        />
        {broken ? <p className="text-[13px] text-amber-200">O navegador não toca este formato, mas dá para escolher o trecho pelas miniaturas: a cena mostra normalmente.</p> : null}
        <div ref={strip} onPointerDown={onDown} className="relative h-14 w-full cursor-pointer touch-none overflow-hidden rounded-lg bg-canvas">
          <div className="flex h-full">
            {dur
              ? Array.from({ length: TILES }, (_, k) => (
                  <img key={k} alt="" draggable={false} src={thumbUrl(path, 64, ((k + 0.5) / TILES) * dur)} className="h-full min-w-0 flex-1 object-cover" />
                ))
              : null}
          </div>
          {dur ? (
            <div
              className="absolute inset-y-0 rounded-md border-2 border-accent bg-accent/15 shadow-[0_0_0_999px_rgb(0_0_0/0.45)]"
              style={{ left: `${(at / dur) * 100}%`, width: `${(Math.min(seconds, dur) / dur) * 100}%` }}
            />
          ) : null}
          <div ref={head} className="pointer-events-none absolute inset-y-0 w-px bg-white" />
        </div>
        <div className="flex flex-wrap items-center gap-2 text-[13px] text-muted">
          <IconButton label={playing ? 'Pausar' : 'Tocar o trecho'} icon={playing ? Pause : Play} variant="secondary" onClick={toggle} />
          <label className="flex min-w-40 flex-1 items-center gap-2">
            <span className="shrink-0">Começa em</span>
            <input type="range" min={0} max={last || 0} step={0.1} value={at} onChange={(e) => move(Number(e.target.value))} aria-label="Onde o trecho começa" className="min-w-0 flex-1" />
          </label>
          <span className="tabular-nums">
            {clockText(at)} – {clockText(Math.min(dur || at + seconds, at + seconds))} ({secs(Math.min(seconds, dur || seconds))})
          </span>
        </div>
        {dur && dur < seconds ? <p className="text-[13px] text-subtle">O vídeo é mais curto que a cena: depois que acaba, ele para no último quadro.</p> : null}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            Cancelar
          </Button>
          <Button variant="primary" disabled={!dur} onClick={() => onPick(Math.round(at * 100) / 100)}>
            Usar este trecho
          </Button>
        </div>
      </div>
    </dialog>
  );
};
