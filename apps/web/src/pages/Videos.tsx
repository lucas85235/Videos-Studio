// Página Meus vídeos: a biblioteca do usuário (gameplay, gravações próprias) por canal. O vídeo é enviado uma vez e vale
// para todos os projetos: a IA escolhe trechos para as cenas, e qualquer um pode ser o vídeo de fundo.
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Search, SearchX, X } from 'lucide-react';
import React, { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api, type Channel } from '../api';
import { GENERAL_COLLECTION, type VideoItem, type VideoLibrary, videoOrphansKey, videosApi, videosKey } from '../apiVideos';
import { isActiveJob, isBoolean, readLocal, useJobs, writeLocal } from '../shell/data';
import { Button, Empty, ErrorBox, formatBytes, IconButton, Input, Page, PageHeader, SegmentedControl, Skeleton, Spinner, useToast } from '../ui';
import { OrphansBanner } from './videos/OrphansBanner';
import { clock, collectionName, fold, GENERAL_NAME, opens, videosCount } from './videos/parts';
import { enqueueUploads } from './videos/uploads';
import { UploadZone, useFileDrop } from './videos/UploadZone';
import { VideoSheet } from './videos/VideoSheet';
import { VideoTile } from './videos/VideoTile';

const GRID = 'grid grid-cols-[repeat(auto-fill,minmax(min(100%,15rem),1fr))] gap-3';
const SEARCH_ID = 'videos-busca';
const EMPTY_KEY = 'vulto.meusVideosVazio';
/** A partir de quantos vídeos a busca aparece. */
const SEARCH_FROM = 6;

/** Falta miniatura num vídeo que abre: a lista faz algumas por vez (pasta cheia de arquivos largados à mão). */
const missingThumbs = (data: VideoLibrary | undefined) => Boolean(data?.items.some((v) => opens(v) && !v.thumb));

/** Canais que têm o vídeo na lista de fundo, com o fundo ligado (`style_bible.background`). */
const backgroundChannels = (channels: Channel[]) => {
  const map = new Map<string, string[]>();
  for (const c of channels) {
    const raw = c.style_bible?.background as { mode?: unknown; files?: unknown } | undefined;
    if (!raw || (raw.mode !== 'cards' && raw.mode !== 'all') || !Array.isArray(raw.files)) continue;
    for (const path of raw.files) if (typeof path === 'string') map.set(path, [...(map.get(path) ?? []), c.name]);
  }
  return map;
};

/** Os jobs que analisam os vídeos novos. Não têm projeto, então os eventos não atualizam a lista: quando um termina, a
 * lista é relida. Devolve o texto do que está rodando. */
const useAnalysis = (): string | null => {
  const client = useQueryClient();
  const jobs = useJobs();
  const active = (jobs.data ?? []).filter((j) => j.kind === 'video_library' && isActiveJob(j));
  const ids = active.map((j) => j.id).join(',');
  const seen = useRef('');
  useEffect(() => {
    const before = seen.current ? seen.current.split(',') : [];
    seen.current = ids;
    const now = new Set(ids ? ids.split(',') : []);
    if (before.some((id) => !now.has(id))) void client.invalidateQueries({ queryKey: ['videos'] });
  }, [ids, client]);
  const running = active.find((j) => j.status === 'running') ?? active[0];
  if (!running) return null;
  return running.status === 'running' && running.message ? `Analisando ${running.message}` : 'Análise na fila';
};

export const VideosPage: React.FC = () => {
  const client = useQueryClient();
  const { toast } = useToast();
  const library = useQuery({
    queryKey: videosKey(),
    queryFn: () => videosApi.list(),
    refetchInterval: (q) => (missingThumbs(q.state.data) && q.state.dataUpdateCount < 12 ? 2000 : false),
  });
  const orphans = useQuery({ queryKey: videoOrphansKey, queryFn: videosApi.orphans, staleTime: 60_000 });
  const channelsQuery = useQuery({ queryKey: ['channels'], queryFn: () => api.get<Channel[]>('/api/channels') });
  const channels = useMemo(() => channelsQuery.data ?? [], [channelsQuery.data]);
  const names = useMemo(() => new Map(channels.map((c) => [c.id, c.name])), [channels]);
  const backgrounds = useMemo(() => backgroundChannels(channels), [channels]);
  const items = useMemo(() => library.data?.items ?? [], [library.data]);
  const analysis = useAnalysis();

  // O filtro fica no endereço (?canal=): o painel do canal em Canais traz para cá já filtrado.
  const [params, setParams] = useSearchParams();
  const raw = params.get('canal') ?? '';
  const known = new Set([GENERAL_COLLECTION, ...names.keys(), ...items.map((v) => v.collection)]);
  // Canal que não existe (link antigo) vale "Todos"; com as listas ainda carregando, o filtro já vale.
  const filter = !raw || !channelsQuery.data || !library.data || known.has(raw) ? raw : '';
  const setFilter = (id: string) =>
    setParams(
      (prev) => {
        const p = new URLSearchParams(prev);
        if (id) p.set('canal', id);
        else p.delete('canal');
        return p;
      },
      { replace: true },
    );
  // Para onde vai o envio: segue o canal filtrado até a pessoa escolher outro.
  const [picked, setPicked] = useState<string | null>(null);
  const followed = names.has(filter) ? filter : '';
  const target = picked !== null && (picked === '' || names.has(picked)) ? picked : followed;

  const [search, setSearch] = useState('');
  const terms = fold(useDeferredValue(search)).split(/\s+/).filter(Boolean);
  const visible = items.filter((v) => {
    if (filter && v.collection !== filter) return false;
    const text = fold([v.title, v.note, v.file, ...v.tags].join(' '));
    return terms.every((t) => text.includes(t));
  });

  const [openPath, setOpenPath] = useState<string | null>(null);
  const opened: VideoItem | undefined = items.find((v) => v.path === openPath);

  const onFiles = (files: File[]) =>
    enqueueUploads(files, { id: target, name: target ? (names.get(target) ?? GENERAL_NAME) : GENERAL_NAME }, { client, toast });
  const over = useFileDrop((files) => {
    if (!openPath) onFiles(files);
  });

  const counts = new Map<string, number>();
  for (const v of items) counts.set(v.collection, (counts.get(v.collection) ?? 0) + 1);
  // Só as coleções com vídeo viram filtro (mais a que está filtrada): canal vazio é ruído.
  const shownCollections = [...new Set([GENERAL_COLLECTION, ...channels.map((c) => c.id), ...counts.keys()])].filter(
    (id) => counts.has(id) || id === filter,
  );
  const bytes = items.reduce((sum, v) => sum + v.size, 0);
  const seconds = items.reduce((sum, v) => sum + v.dur, 0);
  // O aviso dos projetos apagados e a grade entram juntos: um não empurra o outro depois de pintado.
  const loading = library.isLoading || orphans.isLoading;
  // A área de envio explica para que serve quando não há vídeo nenhum, e aí é maior. Enquanto a lista carrega, vale o que
  // era na última visita: a página não pula quando ela chega.
  const [wasEmpty] = useState(() => readLocal(EMPTY_KEY, true, isBoolean));
  const empty = library.data ? !items.length : wasEmpty;
  useEffect(() => {
    if (library.data) writeLocal(EMPTY_KEY, !library.data.items.length);
  }, [library.data]);

  return (
    <Page width="wide">
      <PageHeader
        title="Meus vídeos"
        description="Seus gameplays e gravações. Envie uma vez: valem para todos os projetos do canal, nas cenas e de fundo."
        meta={
          <>
            <span className="tabular-nums">
              {library.data
                ? items.length
                  ? `${videosCount(items.length)} · ${clock(seconds)} de gravação · ${formatBytes(bytes)}`
                  : 'Nenhum vídeo ainda'
                : 'Carregando…'}
            </span>
            {/* Na mesma linha, sem empurrar a página; a barra de progresso fica na barra lateral. */}
            {analysis ? (
              <span className="flex min-w-0 items-center gap-1.5 text-sky-300">
                <Spinner className="h-3 w-3" />
                <span className="min-w-0 truncate">{analysis}</span>
              </span>
            ) : null}
          </>
        }
      />

      <div className="flex flex-col gap-4">
        <UploadZone channels={channels} target={target} onTarget={setPicked} onFiles={onFiles} over={over && !openPath} empty={empty} />
        <ErrorBox error={library.error} title="Não foi possível carregar os seus vídeos" onRetry={() => library.refetch()} />
        <ErrorBox error={channelsQuery.error} title="Não foi possível carregar os canais" onRetry={() => channelsQuery.refetch()} />

        {loading ? (
          <div role="status" className={GRID}>
            <span className="sr-only">Carregando seus vídeos…</span>
            {Array.from({ length: 8 }, (_, i) => (
              <div key={i} aria-hidden="true" className="overflow-hidden rounded-xl border border-line bg-card">
                <div className="aspect-video animate-pulse bg-raised" />
                <div className="flex h-[104px] flex-col gap-2 p-3">
                  <Skeleton className="h-4 w-4/5" />
                  <Skeleton className="h-3 w-1/2" />
                </div>
              </div>
            ))}
          </div>
        ) : (
          <OrphansBanner orphans={orphans.data ?? []} channels={channels} target={target} />
        )}

        {!loading && items.length ? (
          <section aria-label="Biblioteca" className="flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <SegmentedControl
                label="Filtrar por canal"
                value={filter}
                onChange={setFilter}
                options={[
                  { id: '', label: 'Todos', count: items.length },
                  ...shownCollections.map((id) => ({ id, label: collectionName(id, names), count: counts.get(id) ?? 0 })),
                ]}
              />
              {items.length >= SEARCH_FROM || search ? (
                <div className="relative w-full sm:w-64">
                  <Search size={16} aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-subtle" />
                  <Input
                    id={SEARCH_ID}
                    type="search"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Buscar nos seus vídeos"
                    aria-label="Buscar nos seus vídeos"
                    className="w-full pl-8 pr-8 [&::-webkit-search-cancel-button]:hidden"
                  />
                  {search ? (
                    <IconButton
                      label="Limpar busca"
                      icon={X}
                      size="sm"
                      onClick={() => {
                        setSearch('');
                        document.getElementById(SEARCH_ID)?.focus();
                      }}
                      className="absolute right-1 top-1/2 -translate-y-1/2"
                    />
                  ) : null}
                </div>
              ) : null}
            </div>
            {visible.length ? (
              <ul aria-label="Vídeos" className={GRID}>
                {visible.map((v) => (
                  <VideoTile
                    key={v.path}
                    video={v}
                    collection={collectionName(v.collection, names)}
                    backgroundOf={backgrounds.get(v.path) ?? []}
                    onOpen={() => setOpenPath(v.path)}
                  />
                ))}
              </ul>
            ) : (
              <Empty
                icon={SearchX}
                title={terms.length ? 'Nenhum vídeo com esse termo' : `Nenhum vídeo em ${collectionName(filter, names)}`}
                action={
                  <Button
                    onClick={() => {
                      setSearch('');
                      setFilter('');
                    }}
                  >
                    Mostrar todos
                  </Button>
                }
              >
                {terms.length ? 'A busca olha o título, o que aparece no vídeo e as etiquetas.' : 'Solte um vídeo aqui para enviar a este canal.'}
              </Empty>
            )}
          </section>
        ) : null}
      </div>

      {opened ? (
        <VideoSheet
          key="painel"
          video={opened}
          channels={channels}
          onClose={() => setOpenPath(null)}
          onSaved={async (saved) => {
            // Antes de reler a lista: com o caminho novo, o painel acha o vídeo assim que ela chega.
            client.setQueryData<VideoLibrary>(videosKey(), (old) =>
              old ? { ...old, items: old.items.map((v) => (v.path === opened.path ? { ...v, ...saved } : v)) } : old,
            );
            setOpenPath(saved.path);
            await Promise.all([client.invalidateQueries({ queryKey: ['videos'] }), client.invalidateQueries({ queryKey: ['channels'] })]);
          }}
          onDeleted={async () => {
            setOpenPath(null);
            toast({ tone: 'good', title: 'Vídeo apagado' });
            await Promise.all([
              client.invalidateQueries({ queryKey: ['videos'] }),
              client.invalidateQueries({ queryKey: ['channels'] }),
              client.invalidateQueries({ queryKey: ['channel-background'] }),
            ]);
          }}
        />
      ) : null}
    </Page>
  );
};
