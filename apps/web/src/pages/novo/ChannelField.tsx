import type { UseQueryResult } from '@tanstack/react-query';
import React, { useId } from 'react';
import type { Channel, ChannelYouTube } from '../../api';
import { ErrorBox, Skeleton } from '../../ui';
import { NewTabLink, RadioGroup, RadioOption } from './parts';

/** Só quando publicar nele vai dar problema: o canal que publica normalmente não precisa de aviso aqui. */
const youtubeProblem = (y: ChannelYouTube | null | undefined) => {
  if (!y || y.token === 'ok' || y.token === 'global') return null;
  return y.token === 'public'
    ? 'Para publicar neste canal, vincule com o login do Google em Canais.'
    : 'Este canal está sem acesso ao YouTube: vincule de novo em Canais.';
};

/** O canal do vídeo. `note`: o que ele preencheu (ou o que voltou ao que era). */
export const ChannelField: React.FC<{
  channels: UseQueryResult<Channel[]>;
  value: string;
  note: string | null;
  onPick: (id: string) => void;
}> = ({ channels, value, note, onPick }) => {
  const name = useId();
  if (channels.error) {
    return <ErrorBox error={channels.error} title="Não foi possível carregar os canais" onRetry={() => channels.refetch()} />;
  }
  const list = channels.data ?? [];
  const problem = youtubeProblem(list.find((c) => c.id === value)?.youtube);
  return (
    <RadioGroup label="Canal" note={note || problem ? [note, problem].filter(Boolean).join(' ') : null}>
      {channels.isLoading ? (
        <Skeleton className="h-8 w-full sm:w-80" />
      ) : (
        <div className="flex flex-wrap items-center gap-1.5">
          {[{ id: '', name: 'Sem canal', title: undefined }, ...list.map((c) => ({ id: c.id, name: c.name, title: c.youtube?.handle || undefined }))].map((c) => (
            <RadioOption
              key={c.id}
              name={name}
              checked={value === c.id}
              title={c.title}
              onPick={() => onPick(c.id)}
              className="min-h-8 max-w-full rounded-md px-2.5 py-1 text-[13px] pointer-coarse:min-h-10"
            >
              <span className="truncate">{c.name}</span>
            </RadioOption>
          ))}
          {list.length ? null : (
            <span className="ml-1.5 text-[13px]">
              <NewTabLink to="/canais">Cadastrar um canal</NewTabLink>
            </span>
          )}
        </div>
      )}
    </RadioGroup>
  );
};
