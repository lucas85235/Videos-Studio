// Cartão de um vídeo na grade: miniatura 16:9 (toca muda ao passar o mouse ou focar), título, tamanho e onde é usado.
import { EyeOff, TriangleAlert } from 'lucide-react';
import React from 'react';
import type { VideoItem } from '../../apiVideos';
import { Badge, formatBytes } from '../../ui';
import { opens, quality, Thumb, usePreview, usesText } from './parts';

export const VideoTile: React.FC<{
  video: VideoItem;
  /** Nome da coleção (o canal, ou "Todos os canais"). */
  collection: string;
  /** Canais que têm este vídeo no fundo deles. */
  backgroundOf: string[];
  onOpen: () => void;
}> = ({ video: v, collection, backgroundOf, onOpen }) => {
  const preview = usePreview(v);
  const where = [backgroundOf.length ? `Fundo do canal ${backgroundOf.join(', ')}` : '', usesText(v) ?? ''].filter(Boolean).join(' · ') || 'Ainda não usado';
  return (
    <li className="flex">
      <button
        type="button"
        onClick={onOpen}
        {...preview.handlers}
        className="group flex w-full min-w-0 flex-col overflow-hidden rounded-xl border border-line bg-card text-left transition-colors hover:border-line-strong hover:bg-raised"
      >
        <Thumb video={v} playing={preview.active} onBroken={preview.onBroken}>
          {!opens(v) ? (
            <span className="absolute left-1.5 top-1.5 flex rounded-md bg-canvas">
              <Badge tone="bad" icon={TriangleAlert}>
                não abriu
              </Badge>
            </span>
          ) : !v.use_in_scenes ? (
            <span className="absolute left-1.5 top-1.5 flex rounded-md bg-canvas">
              <Badge icon={EyeOff} title="A IA não usa este vídeo nas cenas.">
                fora das cenas
              </Badge>
            </span>
          ) : null}
        </Thumb>
        <span className="flex min-w-0 flex-1 flex-col gap-1 p-3">
          {/* Duas linhas reservadas: os cartões da mesma fileira ficam alinhados. */}
          <span className="line-clamp-2 min-h-10 text-sm font-medium leading-5 text-fg [overflow-wrap:anywhere]">{v.title}</span>
          <span className="truncate text-xs tabular-nums text-subtle">{[formatBytes(v.size), quality(v), collection].filter(Boolean).join(' · ')}</span>
          <span className="truncate text-xs text-muted" title={where}>
            {where}
          </span>
        </span>
      </button>
    </li>
  );
};
