import { Check } from 'lucide-react';
import React, { useId } from 'react';
import { FormatGlyph } from '../projects/parts';
import { RadioGroup, RadioOption } from './parts';
import type { VideoFormat } from './styleChoice';

const FORMATS: { id: VideoFormat; name: string; hint: string; aspect: string }[] = [
  { id: 'short', name: 'Curto', hint: 'Vertical 9:16, até 1 min', aspect: '9:16' },
  { id: 'long', name: 'Longo', hint: 'Horizontal 16:9, 8 a 20 min', aspect: '16:9' },
];

/** Curto ou longo. O formato é o do estilo escolhido: sem estilo num formato (ou sem a lista ainda), ele não pode ser escolhido. */
export const FormatField: React.FC<{ value: VideoFormat | null; available: VideoFormat[]; onPick: (format: VideoFormat) => void }> = ({ value, available, onPick }) => {
  const name = useId();
  return (
    <RadioGroup label="Formato">
      <div className="grid grid-cols-2 gap-2">
        {FORMATS.map((f) => (
          <RadioOption
            key={f.id}
            name={name}
            checked={value === f.id}
            disabled={!available.includes(f.id)}
            onPick={() => onPick(f.id)}
            onConfirm={() => onPick(f.id)}
            className="gap-3 rounded-lg p-3"
          >
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-md bg-raised text-fg max-sm:hidden">
              <FormatGlyph aspect={f.aspect} className="scale-150" />
            </span>
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="flex items-center gap-2 font-display text-[15px] font-semibold text-fg">
                <FormatGlyph aspect={f.aspect} className="sm:hidden" />
                {f.name}
              </span>
              <span className="text-[13px] leading-snug text-balance text-muted">{f.hint}</span>
            </span>
            {/* O lugar do ícone fica reservado: escolher não muda a quebra de linha do cartão. */}
            <Check
              size={16}
              strokeWidth={2.5}
              aria-hidden="true"
              className={`shrink-0 self-start text-accent sm:self-center ${value === f.id ? '' : 'invisible'}`}
            />
          </RadioOption>
        ))}
      </div>
    </RadioGroup>
  );
};
