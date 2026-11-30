// Escolher dos Meus vídeos (o vídeo de fundo do projeto e do canal): cada vídeo é um botão que põe ou tira, sem enviar o
// arquivo de novo.
import { useQuery } from '@tanstack/react-query';
import { Check } from 'lucide-react';
import React from 'react';
import { Link } from 'react-router-dom';
import { GENERAL_COLLECTION, type VideoItem, videosApi, videosKey } from '../../apiVideos';
import { ErrorBox, Skeleton, Spinner } from '../../ui';
import { opens, Thumb, usePreview } from './parts';

const GRID = 'grid grid-cols-[repeat(auto-fill,minmax(8.5rem,1fr))] gap-2';

const Option: React.FC<{ video: VideoItem; on: boolean; busy: boolean; disabled: boolean; onToggle: () => void }> = ({ video, on, busy, disabled, onToggle }) => {
  const preview = usePreview(video);
  return (
    <li className="flex">
      <button
        type="button"
        aria-pressed={on}
        aria-busy={busy || undefined}
        disabled={disabled && !on}
        onClick={() => {
          if (!busy) onToggle();
        }}
        {...preview.handlers}
        title={video.title}
        className={`flex w-full min-w-0 flex-col overflow-hidden rounded-lg border bg-canvas text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
          on ? 'border-accent' : 'border-line enabled:hover:border-line-strong'
        }`}
      >
        <Thumb video={video} playing={preview.active} onBroken={preview.onBroken}>
          {on || busy ? (
            <span className="absolute left-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-accent text-on-accent">
              {busy ? <Spinner className="h-3 w-3" /> : <Check size={14} strokeWidth={3} aria-hidden="true" />}
            </span>
          ) : null}
        </Thumb>
        <span className="truncate px-2 py-1.5 text-xs text-fg">{video.title}</span>
      </button>
    </li>
  );
};

export const VideoPicker: React.FC<{
  /** Canal do projeto ou do fundo; null: projeto sem canal (só os vídeos de todos os canais). */
  channelId: string | null;
  /** Caminhos que já estão no fundo. */
  used: ReadonlySet<string>;
  /** Caminhos sendo gravados. */
  busy: ReadonlySet<string>;
  /** O fundo já tem o máximo de vídeos: só dá para tirar. */
  full: boolean;
  disabled?: boolean;
  onToggle: (path: string, add: boolean) => void;
}> = ({ channelId, used, busy, full, disabled, onToggle }) => {
  const scope = channelId ?? GENERAL_COLLECTION;
  const library = useQuery({ queryKey: videosKey(scope), queryFn: () => videosApi.list(scope) });
  const items = (library.data?.items ?? []).filter(opens);
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-line bg-card p-2.5">
      <ErrorBox error={library.error} title="Não foi possível ler os seus vídeos" onRetry={() => void library.refetch()} />
      {library.isPending ? (
        <div className={GRID}>
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
        </div>
      ) : items.length ? (
        // p-1: o contorno de foco do primeiro e do último cartão não é cortado pela rolagem.
        <ul aria-label="Meus vídeos" className={`max-h-80 overflow-y-auto p-1 ${GRID}`}>
          {items.map((v) => (
            <Option
              key={v.path}
              video={v}
              on={used.has(v.path)}
              busy={busy.has(v.path)}
              disabled={Boolean(disabled) || full}
              onToggle={() => onToggle(v.path, !used.has(v.path))}
            />
          ))}
        </ul>
      ) : library.data ? (
        <p className="px-1 py-2 text-[13px] text-muted">Nenhum vídeo na sua biblioteca ainda.</p>
      ) : null}
      <p className="px-1 text-xs text-subtle">
        Clique para pôr ou tirar do fundo.{' '}
        <Link to={channelId ? `/videos?canal=${encodeURIComponent(channelId)}` : '/videos'} className="text-fg underline decoration-line-strong underline-offset-2 hover:decoration-fg">
          Abrir Meus vídeos
        </Link>
      </p>
    </div>
  );
};
