import { Check } from 'lucide-react';
import React, { useEffect, useRef } from 'react';
import type { StyleItem } from '../../api';
import { styleDetail } from '../novo/styleChoice';

// Os do usuário vêm antes: quem criou um estilo procura por ele.
const GROUPS: { source: StyleItem['source']; title: string }[] = [
  { source: 'user', title: 'Meus estilos' },
  { source: 'preset', title: 'Estilos prontos' },
];

const STEPS: Record<string, number> = { ArrowDown: 1, ArrowUp: -1, Home: -Infinity, End: Infinity };

/** Lista de estilos (os de um formato só: quem chama filtra). Um clique escolhe; as setas andam pela lista. */
export const StylePicker: React.FC<{ styles: StyleItem[]; value: string; onChange: (id: string) => void }> = ({ styles, value, onChange }) => {
  const selectedRef = useRef<HTMLButtonElement>(null);

  // A lista abre no estilo em uso, com o foco nele. No próximo tique: o painel só vira modal depois deste efeito.
  useEffect(() => {
    const timer = window.setTimeout(() => selectedRef.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, []);

  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const step = STEPS[e.key];
    if (!step) return;
    e.preventDefault();
    const items = [...e.currentTarget.querySelectorAll<HTMLButtonElement>('button')];
    const at = items.findIndex((el) => el === document.activeElement);
    items[Math.min(items.length - 1, Math.max(0, at + step))]?.focus();
  };

  const groups = GROUPS.map((g) => ({ ...g, items: styles.filter((s) => s.source === g.source) })).filter((g) => g.items.length);
  return (
    <div onKeyDown={onKeyDown} className="flex flex-col gap-4">
      {groups.map((group) => (
        <div key={group.source} role="group" aria-label={group.title} className="flex flex-col gap-2">
          {groups.length > 1 ? (
            <div aria-hidden="true" className="text-[13px] font-medium text-muted">
              {group.title}
            </div>
          ) : null}
          {group.items.map(({ style: s }) => {
            const selected = s.id === value;
            return (
              <button
                key={s.id}
                ref={selected ? selectedRef : undefined}
                type="button"
                aria-pressed={selected}
                onClick={() => onChange(s.id)}
                className={`flex min-w-0 flex-col gap-1 rounded-lg border p-3 text-left transition-colors ${
                  selected ? 'border-accent/70 bg-accent/10' : 'border-line bg-canvas hover:border-line-strong hover:bg-raised'
                }`}
              >
                <span className="flex items-baseline justify-between gap-3">
                  <span className="min-w-0 font-medium text-fg [overflow-wrap:anywhere]">{s.name}</span>
                  <span className="flex shrink-0 items-center gap-2 text-xs tabular-nums text-subtle">
                    {styleDetail(s)}
                    {selected ? <Check size={16} strokeWidth={2.5} aria-hidden="true" className="text-accent" /> : null}
                  </span>
                </span>
                {s.description ? <span className="line-clamp-2 text-[13px] leading-snug text-muted">{s.description}</span> : null}
              </button>
            );
          })}
        </div>
      ))}
    </div>
  );
};
