import React, { useId } from 'react';

/**
 * Símbolo do Offscreen: uma tela (moldura branca) e um disco violeta saindo pelo canto, fora do quadro, num ladrilho
 * grafite. O vão em volta do disco separa os dois em qualquer tamanho (docs/MARCA.md).
 */
export const OffscreenMark: React.FC<{ size?: number; className?: string }> = ({ size = 28, className = '' }) => {
  const id = `ofs-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  return (
    <svg
      viewBox="0 0 32 32"
      xmlns="http://www.w3.org/2000/svg"
      width={size}
      height={size}
      className={`shrink-0 ${className}`}
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <clipPath id={`${id}-tile`}>
          <rect width="32" height="32" rx="8" />
        </clipPath>
        <mask id={`${id}-gap`} maskUnits="userSpaceOnUse" x="0" y="0" width="32" height="32">
          <rect width="32" height="32" fill="#fff" />
          <circle cx="23" cy="23" r="8.5" fill="#000" />
        </mask>
      </defs>
      <g clipPath={`url(#${id}-tile)`}>
        <rect width="32" height="32" fill="#181922" />
        <rect x="0.5" y="0.5" width="31" height="31" rx="7.5" fill="none" stroke="#333645" />
        <rect x="6.5" y="6.5" width="15" height="15" rx="3.5" fill="none" stroke="#ECEDF3" strokeWidth="2.6" mask={`url(#${id}-gap)`} />
        <circle cx="23" cy="23" r="6.5" fill="#8C7CFF" />
      </g>
    </svg>
  );
};

/** Nome escrito: "offscreen" em minúsculas, IBM Plex Sans 600, letras um pouco mais juntas. */
export const OffscreenWordmark: React.FC<{ className?: string }> = ({ className = 'text-[18px]' }) => (
  <span className={`font-display font-semibold leading-none tracking-[-0.02em] text-fg ${className}`}>offscreen</span>
);

/** Logotipo: símbolo + nome + descritor quando há espaço. */
export const OffscreenLogo: React.FC<{ collapsed?: boolean }> = ({ collapsed = false }) => (
  <span className="flex min-w-0 items-center gap-2">
    <OffscreenMark size={30} />
    {collapsed ? (
      <span className="sr-only">Offscreen</span>
    ) : (
      <span className="flex min-w-0 flex-col leading-none">
        <OffscreenWordmark />
        <span className="mt-1 truncate text-xs text-subtle">estúdio de vídeos sem rosto</span>
      </span>
    )}
  </span>
);
