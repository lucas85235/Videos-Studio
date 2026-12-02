// A capa e o material de terceiros do próprio vídeo. Num vídeo só com material oficial a capa sai lisa (o dono pode
// reivindicar os direitos, e a capa é o que mais chama): o aviso vem com o botão que põe um quadro dele na capa.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ImageOff, ImagePlus, ShieldAlert } from 'lucide-react';
import React from 'react';
import { packageApi, packageQueryKey, type CoverState } from '../../../apiPackage';
import { thumbsQueryKey, visualApi } from '../../../apiVisual';
import { Button, useToast } from '../../../ui';
import { Notice } from '../delivery/shared';

const BUSY_REASON = 'Aguarde a tarefa em andamento terminar.';
const imageName = (cover: CoverState) => ({ game: 'imagem do jogo', official: 'imagem oficial', other: 'imagem do vídeo' })[cover.what];
const owner = (cover: CoverState) => (cover.credit ? ` (${cover.credit})` : '');

/** Põe ou tira o quadro da capa. O servidor refaz a capa do vídeo pronto na hora (no computador, sem cota). */
const useOfficialCover = (projectId: string, cover: CoverState | null | undefined) => {
  const client = useQueryClient();
  const { toast } = useToast();
  const name = cover ? imageName(cover) : 'imagem';
  return useMutation({
    mutationFn: (official: boolean) => packageApi.setOfficialCover(projectId, official),
    onSuccess: async (remade, official) => {
      // Espera as consultas: até a tela saber da capa nova, o botão continua ocupado.
      await Promise.all([
        client.invalidateQueries({ queryKey: packageQueryKey(projectId) }),
        client.invalidateQueries({ queryKey: ['thumbs', projectId] }),
        client.invalidateQueries({ queryKey: ['project', projectId] }),
      ]);
      toast({ tone: 'good', title: official ? `${remade ? 'Capa refeita' : 'A capa vai sair'} com a ${name}` : `Capa sem a ${name}` });
    },
    onError: (e) => toast({ tone: 'bad', title: 'Não foi possível trocar a capa', description: e instanceof Error ? e.message : undefined }),
  });
};

/** A capa sairia lisa: o aviso com o botão que resolve. */
export const CoverNotice: React.FC<{ projectId: string; cover: CoverState | null | undefined; disabled?: boolean }> = ({ projectId, cover, disabled }) => {
  const save = useOfficialCover(projectId, cover);
  if (cover?.state !== 'blocked') return null;
  return (
    <Notice
      icon={ImageOff}
      title="A capa está sem imagem"
      actions={
        <Button size="sm" icon={ImagePlus} busy={save.isPending} disabled={disabled} title={disabled ? BUSY_REASON : undefined} onClick={() => save.mutate(true)}>
          Usar {imageName(cover)}
        </Button>
      }
    >
      As imagens deste vídeo são {cover.what === 'other' ? 'de terceiros' : 'material oficial'}
      {owner(cover)}. Com uma delas na capa, o dono pode reivindicar os direitos (Content ID). O crédito já vai na descrição.
    </Notice>
  );
};

/** O mesmo aviso na aba Vídeo (a consulta é a das miniaturas, que a aba já faz). */
export const VideoCoverNotice: React.FC<{ projectId: string; lang: string; disabled?: boolean }> = ({ projectId, lang, disabled }) => {
  const thumbs = useQuery({ queryKey: thumbsQueryKey(projectId, lang), queryFn: () => visualApi.thumbs(projectId, lang) });
  return <CoverNotice projectId={projectId} cover={thumbs.data?.cover} disabled={disabled} />;
};

/** A capa usa um quadro de terceiros, liberado neste vídeo (pelo botão) ou no estilo: o risco e o botão de tirar. */
export const OfficialCoverNote: React.FC<{ projectId: string; cover: CoverState; disabled?: boolean }> = ({ projectId, cover, disabled }) => {
  const save = useOfficialCover(projectId, cover);
  return (
    <Notice
      icon={ShieldAlert}
      title={`Capa com a ${imageName(cover)}${owner(cover)}`}
      actions={
        <Button size="sm" variant="ghost" icon={ImageOff} busy={save.isPending} disabled={disabled} title={disabled ? BUSY_REASON : undefined} onClick={() => save.mutate(false)}>
          Tirar da capa
        </Button>
      }
    >
      O dono pode reivindicar os direitos (Content ID). O crédito já vai na descrição.
    </Notice>
  );
};
