// Envio dos Meus vídeos: a área de soltar, o canal de destino e o andamento de cada arquivo.
import { CircleCheck, CircleX, CloudUpload, RotateCw, Upload, X } from 'lucide-react';
import React, { useEffect, useId, useRef, useState } from 'react';
import { VIDEO_ACCEPT } from '../../apiVideos';
import { Button, formatBytes, IconButton, ProgressBar, Select } from '../../ui';
import { GENERAL_NAME, plural } from './parts';
import { cancelUpload, clearFinishedUploads, dismissUpload, retryUpload, type UploadEntry, useUploads } from './uploads';

/**
 * Arquivos soltos em qualquer lugar da página (o alvo não é só a caixa: errar por um dedo abriria o vídeo no navegador e
 * sairia do app). Devolve se há arquivos sendo arrastados por cima.
 */
export const useFileDrop = (onFiles: (files: File[]) => void) => {
  const [over, setOver] = useState(false);
  const latest = useRef(onFiles);
  latest.current = onFiles;
  useEffect(() => {
    let depth = 0;
    const carries = (e: DragEvent) => Array.from(e.dataTransfer?.types ?? []).includes('Files');
    const enter = (e: DragEvent) => {
      if (!carries(e)) return;
      e.preventDefault();
      depth += 1;
      setOver(true);
    };
    const move = (e: DragEvent) => {
      if (!carries(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
    };
    const leave = (e: DragEvent) => {
      if (!carries(e)) return;
      depth = Math.max(0, depth - 1);
      if (!depth) setOver(false);
    };
    const drop = (e: DragEvent) => {
      if (!carries(e)) return;
      e.preventDefault();
      depth = 0;
      setOver(false);
      const files = Array.from(e.dataTransfer?.files ?? []);
      if (files.length) latest.current(files);
    };
    window.addEventListener('dragenter', enter);
    window.addEventListener('dragover', move);
    window.addEventListener('dragleave', leave);
    window.addEventListener('drop', drop);
    return () => {
      window.removeEventListener('dragenter', enter);
      window.removeEventListener('dragover', move);
      window.removeEventListener('dragleave', leave);
      window.removeEventListener('drop', drop);
    };
  }, []);
  return over;
};

const STATE_TEXT: Record<UploadEntry['state'], string> = {
  queued: 'Na fila',
  sending: 'Enviando',
  checking: 'Conferindo o vídeo…',
  done: 'Pronto',
  error: 'Não entrou',
};

const UploadRow: React.FC<{ entry: UploadEntry }> = ({ entry: e }) => {
  const pct = Math.round(e.fraction * 100);
  return (
    <li className="flex items-center gap-3 rounded-lg border border-line bg-canvas px-3 py-2">
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex items-baseline justify-between gap-3 text-[13px]">
          <span className="min-w-0 truncate text-fg" title={e.name}>
            {e.name}
          </span>
          <span className="shrink-0 tabular-nums text-muted">{e.state === 'sending' ? `${pct}%` : STATE_TEXT[e.state]}</span>
        </div>
        {e.state === 'error' ? (
          <p className="flex items-start gap-1.5 text-[13px] text-red-300">
            <CircleX size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
            <span className="min-w-0 [overflow-wrap:anywhere]">{e.error}</span>
          </p>
        ) : (
          <ProgressBar
            value={e.fraction}
            indeterminate={e.state === 'checking'}
            tone={e.state === 'done' ? 'good' : 'accent'}
            label={`Envio de ${e.name}`}
            valueText={e.state === 'sending' ? undefined : STATE_TEXT[e.state]}
          />
        )}
        <span className="text-xs tabular-nums text-subtle">
          {e.state === 'sending' ? `${formatBytes(e.size * e.fraction)} de ${formatBytes(e.size)}` : formatBytes(e.size)} · {e.channelName}
        </span>
      </div>
      {/* Largura fixa: o texto ao lado não pula quando o botão troca. */}
      <div className="flex w-16 shrink-0 items-center justify-end">
        {e.state === 'queued' || e.state === 'sending' ? (
          <IconButton label={`Cancelar o envio de ${e.name}`} icon={X} size="sm" onClick={() => cancelUpload(e.id)} />
        ) : e.state === 'error' ? (
          <>
            {e.final ? null : <IconButton label={`Tentar enviar ${e.name} de novo`} icon={RotateCw} size="sm" onClick={() => retryUpload(e.id)} />}
            <IconButton label={`Tirar ${e.name} da lista`} icon={X} size="sm" onClick={() => dismissUpload(e.id)} />
          </>
        ) : e.state === 'done' ? (
          <CircleCheck size={16} aria-hidden="true" className="mr-1.5 text-emerald-300" />
        ) : null}
      </div>
    </li>
  );
};

const UploadList: React.FC<{ entries: UploadEntry[] }> = ({ entries }) => {
  const pending = entries.filter((e) => e.state === 'queued' || e.state === 'sending' || e.state === 'checking').length;
  const failed = entries.filter((e) => e.state === 'error').length;
  const done = entries.filter((e) => e.state === 'done').length;
  const total = entries.reduce((sum, e) => sum + (e.state === 'error' ? 0 : e.size), 0);
  const sent = entries.reduce((sum, e) => sum + (e.state === 'error' ? 0 : e.size * e.fraction), 0);
  const summary = pending
    ? `Enviando ${plural(pending, 'vídeo', 'vídeos')}`
    : [done ? plural(done, 'vídeo enviado', 'vídeos enviados') : '', failed ? plural(failed, 'não entrou', 'não entraram') : ''].filter(Boolean).join(', ');
  return (
    <section aria-label="Envios" className="flex flex-col gap-2">
      <div className="flex min-h-7 flex-wrap items-center justify-between gap-2">
        {/* O leitor de tela ouve só a troca de quantos faltam, não cada tique. */}
        <p role="status" className="text-[13px] font-medium text-fg">
          {summary}
        </p>
        <div className="flex items-center gap-3">
          {pending && entries.length > 1 ? (
            <span className="text-[13px] tabular-nums text-muted">
              {formatBytes(sent)} de {formatBytes(total)}
            </span>
          ) : null}
          {!pending ? (
            <Button size="sm" variant="ghost" icon={X} onClick={clearFinishedUploads}>
              Limpar
            </Button>
          ) : null}
        </div>
      </div>
      {pending ? <p className="text-[13px] text-subtle">Pode trocar de tela: o envio continua. Só não feche esta aba.</p> : null}
      <ul className="flex max-h-80 flex-col gap-1.5 overflow-y-auto">
        {entries.map((e) => (
          <UploadRow key={e.id} entry={e} />
        ))}
      </ul>
    </section>
  );
};

export const UploadZone: React.FC<{
  channels: { id: string; name: string }[];
  /** Canal de destino ("" = todos os canais). */
  target: string;
  onTarget: (channelId: string) => void;
  onFiles: (files: File[]) => void;
  /** Há arquivos sendo arrastados sobre a página. */
  over: boolean;
  /** Biblioteca vazia: a área explica para que serve. */
  empty: boolean;
}> = ({ channels, target, onTarget, onFiles, over, empty }) => {
  const input = useRef<HTMLInputElement>(null);
  const headingId = useId();
  const selectId = useId();
  const entries = useUploads();
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3">
      <div
        className={`flex flex-col items-center gap-3 rounded-xl border-2 border-dashed px-6 text-center transition-colors ${empty ? 'py-12' : 'py-8'} ${
          over ? 'border-accent bg-accent/10' : 'border-line-strong bg-card'
        }`}
      >
        <div className={`flex h-11 w-11 items-center justify-center rounded-full ${over ? 'bg-accent/15 text-accent' : 'bg-raised text-muted'}`}>
          <CloudUpload size={22} strokeWidth={1.75} aria-hidden="true" />
        </div>
        <div className="flex flex-col gap-1">
          <h2 id={headingId} className="font-display text-[17px] font-semibold text-fg">
            {over ? 'Solte para enviar' : empty ? 'Traga seus gameplays e gravações' : 'Solte seus vídeos aqui'}
          </h2>
          {empty ? (
            <p className="max-w-xl text-sm text-muted">
              Envie uma vez e use em todos os projetos: a IA escolhe trechos para as cenas, e qualquer vídeo pode tocar de fundo atrás do texto e da
              narração.
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-2">
          <label htmlFor={selectId} className="text-[13px] text-muted">
            Enviar para
          </label>
          <Select id={selectId} value={target} onChange={(e) => onTarget(e.target.value)} className="max-w-56">
            <option value="">{GENERAL_NAME}</option>
            {channels.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          <Button variant="primary" icon={Upload} onClick={() => input.current?.click()}>
            Enviar vídeos
          </Button>
          <input
            ref={input}
            type="file"
            accept={VIDEO_ACCEPT}
            multiple
            hidden
            onChange={(e) => {
              const picked = Array.from(e.target.files ?? []);
              e.target.value = '';
              if (picked.length) onFiles(picked);
            }}
          />
        </div>
        <p className="text-xs text-subtle">
          MP4, MOV, MKV, WebM ou M4V, até 2 GB cada. Ao receber um vídeo, a IA olha alguns quadros para saber o que aparece (usa o plano do Claude).
        </p>
      </div>
      {entries.length ? <UploadList entries={entries} /> : null}
    </section>
  );
};
