/* Pergunta onde o material solto vai: num cartão (trocar o cartão ou ficar atrás dele) ou numa cena com vários planos
 * (a cena toda ou só o plano em que caiu). Cena simples não pergunta nada. */
import { Film, Layers, Square, X } from 'lucide-react';
import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import type { EditorScene } from '../../apiEditor';
import { Button, IconButton } from '../../ui';
import { kindLabel } from './model';

export type SwapChoice = 'replace' | 'background' | 'shot';
type Ask = { scene: EditorScene; title: string; card: boolean; shot: number | null; shots: number };

const SwapContext = createContext<(ask: Ask) => Promise<SwapChoice | null>>(() => Promise.resolve('replace'));
export const useSwapDialog = () => useContext(SwapContext);

const Choice: React.FC<{ icon: typeof Film; title: string; text: string; onClick: () => void; autoFocus?: boolean }> = ({ icon: Icon, title, text, onClick, autoFocus }) => (
  <button
    type="button"
    autoFocus={autoFocus}
    onClick={onClick}
    className="flex w-full items-start gap-3 rounded-lg border border-line-strong bg-raised p-3 text-left transition-colors hover:border-accent"
  >
    <Icon size={18} aria-hidden="true" className="mt-0.5 shrink-0 text-accent" />
    <span className="flex flex-col">
      <span className="text-sm font-semibold">{title}</span>
      <span className="text-[13px] text-muted">{text}</span>
    </span>
  </button>
);

export const SwapDialogProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [ask, setAsk] = useState<Ask | null>(null);
  const resolver = useRef<((choice: SwapChoice | null) => void) | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const open = useCallback(
    (next: Ask) =>
      new Promise<SwapChoice | null>((resolve) => {
        resolver.current?.(null);
        resolver.current = resolve;
        setAsk(next);
      }),
    [],
  );
  const close = (choice: SwapChoice | null) => {
    resolver.current?.(choice);
    resolver.current = null;
    setAsk(null);
  };
  useEffect(() => {
    const el = dialog.current;
    if (ask && el && !el.open) el.showModal();
  }, [ask]);

  return (
    <SwapContext.Provider value={open}>
      {children}
      {ask ? (
        <dialog
          ref={dialog}
          aria-label="Onde pôr o material"
          onCancel={(e) => {
            e.preventDefault();
            close(null);
          }}
          onClick={(e) => {
            if (e.target === dialog.current) close(null);
          }}
          className="m-auto w-[min(460px,calc(100vw-2rem))] rounded-xl border border-line-strong bg-card p-0 text-fg shadow-2xl shadow-black/60 backdrop:bg-black/60"
        >
          <div className="flex flex-col gap-3 p-4">
            <div className="flex items-start gap-2">
              <h2 className="min-w-0 flex-1 text-base font-bold">
                {ask.card ? `A cena ${ask.scene.n} é um cartão (${kindLabel(ask.scene.kind).toLowerCase()})` : `A cena ${ask.scene.n} tem ${ask.shots} planos`}
              </h2>
              <IconButton label="Fechar" icon={X} size="sm" onClick={() => close(null)} />
            </div>
            <p className="truncate text-[13px] text-muted">{ask.title}</p>
            {ask.shot !== null && ask.shots > 1 ? (
              <Choice icon={Layers} autoFocus title="Só neste plano" text="Os outros planos da cena ficam como estão." onClick={() => close('shot')} />
            ) : null}
            <Choice
              icon={Film}
              autoFocus={ask.shot === null || ask.shots < 2}
              title={ask.card ? 'Trocar o cartão pelo material' : 'Na cena inteira'}
              text={ask.card ? 'A cena vira imagem. Os textos do cartão ficam guardados.' : 'Os planos automáticos da cena saem.'}
              onClick={() => close('replace')}
            />
            {ask.card ? (
              <Choice icon={Square} title="Usar de fundo do cartão" text="O texto continua, com o material atrás dele." onClick={() => close('background')} />
            ) : null}
            <div className="flex justify-end">
              <Button variant="ghost" onClick={() => close(null)}>
                Cancelar
              </Button>
            </div>
          </div>
        </dialog>
      ) : null}
    </SwapContext.Provider>
  );
};
