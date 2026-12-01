/* Janela por cima da tela: fecha no X, no Esc e no clique fora. */
import { X } from 'lucide-react';
import React, { useEffect, useRef } from 'react';
import { IconButton } from '../../ui';

export const Modal: React.FC<{ title: string; description?: React.ReactNode; onClose: () => void; children: React.ReactNode }> = ({ title, description, onClose, children }) => {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal();
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialog.current) onClose();
      }}
      // As teclas da tela de trás (espaço toca o vídeo) não valem aqui dentro.
      onKeyDown={(e) => e.stopPropagation()}
      className="m-auto w-[min(720px,calc(100vw-2rem))] rounded-xl border border-line-strong bg-card p-0 text-fg shadow-2xl shadow-black/60 backdrop:bg-black/60"
    >
      <div className="flex max-h-[min(84vh,720px)] flex-col gap-3 p-4">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h2 className="text-base font-bold">{title}</h2>
            {description ? <p className="text-[13px] text-muted">{description}</p> : null}
          </div>
          <IconButton label="Fechar" icon={X} size="sm" onClick={onClose} />
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
      </div>
    </dialog>
  );
};
