/* O que está sendo arrastado da biblioteca para a timeline. Fica num módulo (e não no dataTransfer): durante o arrasto o
 * navegador só mostra o tipo do que vem, e a timeline precisa saber o que é para mostrar onde vai cair. */
import type { Prov } from '@vstudio/renderer';
import { useCallback, useEffect, useRef } from 'react';

export type MediaPayload =
  | { kind: 'video'; path: string; title: string; dur: number; thumb: string | null }
  | { kind: 'pool'; id: string; title: string; prov: Prov; video: boolean; thumb: string | null }
  | { kind: 'meme'; id: string; title: string; thumb: string }
  | { kind: 'sound'; id: string; lib: boolean; title: string };

let current: MediaPayload | null = null;
const listeners = new Set<() => void>();

export const dragPayload = () => current;
export const setDragPayload = (payload: MediaPayload | null) => {
  current = payload;
  listeners.forEach((l) => l());
};
export const subscribeDrag = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

/** Segue o ponteiro até soltar (ou até o sistema tomar o gesto: rolagem no toque, alt-tab). Um arrasto por vez; se a
 * tela sair no meio dele, ele para sem terminar. `onEnd(true)`: foi cancelado. */
export const usePointerDrag = () => {
  const stop = useRef<(() => void) | null>(null);
  useEffect(() => () => stop.current?.(), []);
  return useCallback((onMove: (e: PointerEvent) => void, onEnd?: (cancelled: boolean) => void) => {
    stop.current?.();
    const off = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
      stop.current = null;
    };
    const onUp = () => {
      off();
      onEnd?.(false);
    };
    const onCancel = () => {
      off();
      onEnd?.(true);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
    stop.current = off;
    /** Para o arrasto daqui (Esc). */
    return () => {
      if (stop.current === off) onCancel();
    };
  }, []);
};
