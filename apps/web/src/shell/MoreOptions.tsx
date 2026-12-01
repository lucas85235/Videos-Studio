import React, { useState } from 'react';

/** O que sai da frente no modo simples: fechado por padrão, e o conteúdo só é montado ao abrir. */
export const MoreOptions: React.FC<{ label: string; children: React.ReactNode; className?: string }> = ({ label, children, className = '' }) => {
  const [open, setOpen] = useState(false);
  return (
    <details className={`rounded-xl border border-line ${className}`} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer px-4 py-2.5 text-[13px] text-muted hover:text-fg">{label}</summary>
      {open ? <div className="flex flex-col gap-6 border-t border-line p-4">{children}</div> : null}
    </details>
  );
};
