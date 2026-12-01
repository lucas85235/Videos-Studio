// Peças do formulário de vídeo novo.
import { ExternalLink } from 'lucide-react';
import React, { useId } from 'react';
import { Link } from 'react-router-dom';

const FOCUS = 'has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-accent';

/** Opções exclusivas com rótulo, no visual do Field. `note`: a linha curta de baixo, lida quando muda. */
export const RadioGroup: React.FC<{ label: string; note?: string | null; children: React.ReactNode }> = ({ label, note, children }) => {
  const id = useId();
  return (
    <div role="radiogroup" aria-labelledby={id} className="flex min-w-0 flex-col gap-1.5">
      <div id={id} data-field-label="" className="text-sm font-medium text-fg">
        {label}
      </div>
      {children}
      {/* Vazia, continua no DOM: a região viva só é lida se já existia antes de o texto mudar. */}
      {note === undefined ? null : (
        <p role="status" className={note ? 'text-[13px] leading-snug text-subtle' : 'sr-only'}>
          {note}
        </p>
      )}
    </div>
  );
};

/**
 * Uma opção: <input type="radio"> de verdade (as setas, o Espaço e o leitor de tela vêm do navegador), escondido; o
 * rótulo inteiro é o alvo do clique e mostra o foco.
 */
export const RadioOption: React.FC<{
  name: string;
  checked: boolean;
  onPick: () => void;
  /** Clique na opção que já estava escolhida (o navegador não dispara a mudança). */
  onConfirm?: () => void;
  disabled?: boolean;
  title?: string;
  className?: string;
  children: React.ReactNode;
}> = ({ name, checked, onPick, onConfirm, disabled, title, className = '', children }) => (
  <label
    title={title}
    className={`relative flex min-w-0 items-center border transition-colors ${FOCUS} ${
      checked
        ? 'border-accent/70 bg-accent/10 text-fg'
        : disabled
          ? 'cursor-not-allowed border-line text-muted opacity-60'
          : 'cursor-pointer border-line bg-card text-muted hover:border-line-strong hover:bg-raised hover:text-fg'
    } ${className}`}
  >
    <input type="radio" name={name} checked={checked} disabled={disabled} onChange={onPick} onClick={checked ? onConfirm : undefined} className="sr-only" />
    {children}
  </label>
);

/** Link para outra página do app que abre em outra aba, para o formulário não se perder. */
export const NewTabLink: React.FC<{ to: string; children: React.ReactNode }> = ({ to, children }) => (
  <Link
    to={to}
    target="_blank"
    rel="noopener"
    className="inline-flex items-center gap-1 text-fg underline decoration-line-strong underline-offset-2 hover:decoration-fg"
  >
    {children}
    <ExternalLink size={14} aria-hidden="true" className="shrink-0" />
    <span className="sr-only"> (abre em outra aba)</span>
  </Link>
);
