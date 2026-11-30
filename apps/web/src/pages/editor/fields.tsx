/* Campos do painel de detalhes: gravam ao sair do campo ou no Enter (cada gravação é um passo do desfazer, então não
 * gravam a cada tecla). */
import React, { useEffect, useId, useRef, useState } from 'react';
import { Input, Select, Textarea } from '../../ui';

/** Texto local até confirmar. Se o valor de fora muda (desfazer, outra aba), o campo acompanha. */
const useDraft = (value: string, commit: (value: string) => void) => {
  const [draft, setDraft] = useState(value);
  const base = useRef(value);
  useEffect(() => {
    if (base.current !== value) {
      base.current = value;
      setDraft(value);
    }
  }, [value]);
  const save = () => {
    if (draft.trim() !== value.trim()) commit(draft);
    else setDraft(value);
  };
  const reset = () => setDraft(value);
  return { draft, setDraft, save, reset };
};

export const Row: React.FC<{ label: string; htmlFor?: string; hint?: React.ReactNode; children: React.ReactNode }> = ({ label, htmlFor, hint, children }) => (
  <div className="flex min-w-0 flex-col gap-1">
    {htmlFor ? (
      <label htmlFor={htmlFor} className="text-xs text-muted">
        {label}
      </label>
    ) : (
      <span className="text-xs text-muted">{label}</span>
    )}
    {children}
    {hint ? <span className="text-xs leading-snug text-subtle">{hint}</span> : null}
  </div>
);

export const TextField: React.FC<{
  label: string;
  value: string;
  onCommit: (value: string) => void;
  placeholder?: string;
  maxLength?: number;
  disabled?: boolean;
  hint?: React.ReactNode;
}> = ({ label, value, onCommit, placeholder, maxLength, disabled, hint }) => {
  const id = useId();
  const { draft, setDraft, save, reset } = useDraft(value, onCommit);
  return (
    <Row label={label} htmlFor={id} hint={hint}>
      <Input
        id={id}
        value={draft}
        placeholder={placeholder}
        maxLength={maxLength}
        disabled={disabled}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={save}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur();
          if (e.key === 'Escape') {
            e.stopPropagation();
            reset();
          }
        }}
        className="w-full"
      />
    </Row>
  );
};

/** Área de texto com botão: para o que custa algo ao gravar (regravar a fala, gerar outra imagem). */
export const AreaField: React.FC<{
  label: string;
  value: string;
  rows?: number;
  disabled?: boolean;
  hint?: React.ReactNode;
  action: (draft: string, changed: boolean, reset: () => void) => React.ReactNode;
}> = ({ label, value, rows = 5, disabled, hint, action }) => {
  const id = useId();
  const [draft, setDraft] = useState(value);
  const base = useRef(value);
  useEffect(() => {
    if (base.current !== value) {
      base.current = value;
      setDraft(value);
    }
  }, [value]);
  return (
    <Row label={label} htmlFor={id} hint={hint}>
      <Textarea id={id} rows={rows} value={draft} disabled={disabled} onChange={(e) => setDraft(e.target.value)} className="w-full text-[13px]" />
      {action(draft, draft.trim() !== value.trim(), () => setDraft(value))}
    </Row>
  );
};

export const Choice: React.FC<{
  label: string;
  value: string;
  options: [string, string][];
  onChange: (value: string) => void;
  disabled?: boolean;
  hint?: React.ReactNode;
}> = ({ label, value, options, onChange, disabled, hint }) => {
  const id = useId();
  return (
    <Row label={label} htmlFor={id} hint={hint}>
      <Select id={id} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} className="w-full">
        {options.some(([v]) => v === value) ? null : <option value={value}>{value || '—'}</option>}
        {options.map(([v, text]) => (
          <option key={v} value={v}>
            {text}
          </option>
        ))}
      </Select>
    </Row>
  );
};

/** Controle deslizante que grava quando se solta (ou na pausa do teclado). */
export const Slider: React.FC<{
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  format: (value: number) => string;
  onCommit: (value: number) => void;
  onPreview?: (value: number) => void;
  disabled?: boolean;
  hint?: React.ReactNode;
}> = ({ label, value, min, max, step, format, onCommit, onPreview, disabled, hint }) => {
  const id = useId();
  const [draft, setDraft] = useState(value);
  const timer = useRef<number | undefined>(undefined);
  const latest = useRef(value);
  useEffect(() => {
    setDraft(value);
    latest.current = value;
  }, [value]);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const commit = () => {
    window.clearTimeout(timer.current);
    if (Math.abs(latest.current - value) > step / 2) onCommit(latest.current);
  };
  return (
    <Row label={label} htmlFor={id} hint={hint}>
      <div className="flex items-center gap-2">
        <input
          id={id}
          type="range"
          min={min}
          max={max}
          step={step}
          value={draft}
          disabled={disabled}
          onChange={(e) => {
            const v = Number(e.target.value);
            latest.current = v;
            setDraft(v);
            onPreview?.(v);
            window.clearTimeout(timer.current);
            timer.current = window.setTimeout(commit, 900);
          }}
          onPointerUp={commit}
          className="min-w-0 flex-1"
        />
        <span className="w-14 shrink-0 text-right text-xs tabular-nums text-muted">{format(draft)}</span>
      </div>
    </Row>
  );
};

/** Grupo que abre e fecha, para o que se usa pouco. */
export const Fold: React.FC<{ title: string; children: React.ReactNode; open?: boolean }> = ({ title, children, open }) => (
  <details open={open} className="rounded-lg border border-line">
    <summary className="px-2.5 py-1.5 text-[13px] text-muted hover:text-fg">{title}</summary>
    <div className="flex flex-col gap-2.5 px-2.5 pb-2.5 pt-1">{children}</div>
  </details>
);
