import React, { useState } from 'react';
import type { StyleItem } from '../../api';
import { Button, Field } from '../../ui';
import { Sheet } from '../ops/common';
import { StylePicker } from '../projects/StylePicker';
import { formatOf, styleDetail } from './styleChoice';

/** O estilo escolhido numa linha. "Trocar" abre os estilos do mesmo formato num painel; escolher um fecha o painel. */
export const StyleField: React.FC<{ styles: StyleItem[]; value: StyleItem; onPick: (id: string) => void }> = ({ styles, value, onPick }) => {
  const [open, setOpen] = useState(false);
  const { name, description, format } = value.style;
  return (
    <>
      <Field label="Estilo">
        <div className="flex items-center gap-3 rounded-lg border border-line bg-card px-3 py-2.5">
          <div className="min-w-0 flex-1">
            {/* Trocar o formato ou o canal troca o estilo sozinho: o leitor de tela precisa ouvir o novo. */}
            <p aria-live="polite" className="flex min-w-0 items-baseline gap-2 text-sm">
              <span className="truncate font-medium text-fg" title={name}>
                {name}
              </span>
              <span className="shrink-0 text-[13px] tabular-nums text-subtle">{styleDetail(value.style)}</span>
            </p>
            {description ? (
              <p className="truncate text-[13px] text-muted" title={description}>
                {description}
              </p>
            ) : null}
          </div>
          <Button aria-label="Trocar o estilo" aria-haspopup="dialog" onClick={() => setOpen(true)} className="shrink-0">
            Trocar
          </Button>
        </div>
      </Field>
      {open ? (
        <Sheet title="Trocar o estilo" description={format.type === 'short' ? 'Estilos de vídeo curto' : 'Estilos de vídeo longo'} onRequestClose={() => setOpen(false)}>
          <StylePicker
            styles={styles.filter((s) => formatOf(s) === format.type)}
            value={value.style.id}
            onChange={(id) => {
              onPick(id);
              setOpen(false);
            }}
          />
        </Sheet>
      ) : null}
    </>
  );
};
