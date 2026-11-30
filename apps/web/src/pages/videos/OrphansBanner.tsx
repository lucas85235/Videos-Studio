// Aviso dos vídeos que ficaram no disco quando o projeto deles foi apagado, com o convite para copiar para a biblioteca.
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ArchiveRestore, FolderInput } from 'lucide-react';
import React, { useId, useState } from 'react';
import { videoOrphansKey, videosApi, type VideoOrphans } from '../../apiVideos';
import { isStringArray, readLocal, writeLocal } from '../../shell/data';
import { Button, ErrorBox, formatBytes, Select, useToast } from '../../ui';
import { Notice } from '../project/delivery/shared';
import { GENERAL_NAME, plural, videosCount } from './parts';

const DISMISSED_KEY = 'vulto.videosOrfaosDispensados';

/** O mesmo aviso (projeto e quantidade): com um vídeo novo na pasta, ele volta. */
const stamp = (o: VideoOrphans) => `${o.project_id}:${o.files.length}`;

const Orphan: React.FC<{
  orphan: VideoOrphans;
  channels: { id: string; name: string }[];
  /** Canal de destino do envio: o aviso parte dele até a pessoa escolher outro. */
  target: string;
  onDismiss: () => void;
}> = ({ orphan, channels, target, onDismiss }) => {
  const client = useQueryClient();
  const { toast } = useToast();
  const selectId = useId();
  const [picked, setPicked] = useState<string | null>(null);
  const channel = picked ?? target;
  const name = channels.find((c) => c.id === channel)?.name ?? GENERAL_NAME;
  const bring = useMutation({
    mutationFn: () => videosApi.importOrphans(orphan.project_id, channel),
    onSuccess: async ({ saved, skipped, warnings }) => {
      toast({
        tone: warnings.length ? 'warn' : 'good',
        title: `${plural(saved.length, 'vídeo copiado', 'vídeos copiados')} para ${name}`,
        description: warnings.length
          ? warnings.join(' ')
          : `${skipped ? `${plural(skipped, 'já estava', 'já estavam')} na biblioteca. ` : ''}Os originais continuam onde estavam.`,
      });
      await Promise.all([client.invalidateQueries({ queryKey: ['videos'] }), client.invalidateQueries({ queryKey: videoOrphansKey })]);
    },
  });
  const shown = orphan.files.slice(0, 3).map((f) => f.name);
  const more = orphan.files.length - shown.length;
  return (
    <div className="flex flex-col gap-2">
      <Notice
        tone="info"
        icon={ArchiveRestore}
        title={`Achei ${videosCount(orphan.files.length)} de um projeto apagado`}
        actions={
          <>
            <label htmlFor={selectId} className="sr-only">
              Canal que recebe os vídeos
            </label>
            <Select id={selectId} value={channel} disabled={bring.isPending} onChange={(e) => setPicked(e.target.value)} className="max-w-48 py-1 text-[13px]">
              <option value="">{GENERAL_NAME}</option>
              {channels.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
            <Button size="sm" icon={FolderInput} busy={bring.isPending} onClick={() => bring.mutate()}>
              {bring.isPending ? 'Copiando…' : 'Trazer para cá'}
            </Button>
            <Button size="sm" variant="ghost" disabled={bring.isPending} onClick={onDismiss}>
              Agora não
            </Button>
          </>
        }
      >
        <p>{formatBytes(orphan.bytes)} que você já tinha enviado. Copio para a sua biblioteca sem mexer nos originais.</p>
        <p className="mt-0.5 [overflow-wrap:anywhere]">
          {shown.join(', ')}
          {more > 0 ? ` e mais ${more}` : ''}
        </p>
      </Notice>
      <ErrorBox error={bring.error} title="Não foi possível trazer os vídeos" onClose={() => bring.reset()} />
    </div>
  );
};

/** Um aviso por projeto apagado que ainda tem vídeos fora da biblioteca (nada na tela quando não há). */
export const OrphansBanner: React.FC<{ orphans: VideoOrphans[]; channels: { id: string; name: string }[]; target: string }> = ({
  orphans,
  channels,
  target,
}) => {
  const [dismissed, setDismissed] = useState<string[]>(() => readLocal<string[]>(DISMISSED_KEY, [], isStringArray));
  const shown = orphans.filter((o) => !dismissed.includes(stamp(o)));
  if (!shown.length) return null;
  return (
    <div className="flex flex-col gap-2">
      {shown.map((o) => (
        <Orphan
          key={o.project_id}
          orphan={o}
          channels={channels}
          target={target}
          onDismiss={() => {
            const next = [...dismissed, stamp(o)].slice(-50);
            setDismissed(next);
            writeLocal(DISMISSED_KEY, next);
          }}
        />
      ))}
    </div>
  );
};
