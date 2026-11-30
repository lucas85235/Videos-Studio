/* A biblioteca de mídia, à esquerda: seus vídeos, o acervo do projeto, os memes e o áudio. Tudo se arrasta para a
 * timeline; dois cliques (ou Enter) põem no cursor. */
import type { Prov } from '@vstudio/renderer';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Gamepad2, Laugh, Layers, Music, Play, Search, Square, Upload, X } from 'lucide-react';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api, type LibraryMusic, MOOD_LABELS } from '../../api';
import { libraryApi, type MemeLibrary, type SfxLibrary } from '../../apiAudio';
import { thumbUrl } from '../../apiEditor';
import { poolApi, type PoolItem } from '../../apiPool';
import { GENERAL_COLLECTION, type OwnVideo, VIDEO_ACCEPT, videoOrphansKey, videosApi, videosKey } from '../../apiVideos';
import { label } from '../../labels';
import { Button, buttonClass, Empty, ErrorBox, IconButton, Input, Loading, useToast } from '../../ui';
import { GENERAL_NAME } from '../videos/parts';
import { useFileDrop } from '../videos/UploadZone';
import { cancelUpload, dismissUpload, enqueueUploads, useUploads } from '../videos/uploads';
import { useActions } from './actions';
import { type MediaPayload, setDragPayload } from './drag';
import { clockShort, nearestWord, norm, plural, PROV, sceneAt, secs, SFX_KIND, sfxLabel } from './model';
import { type BinTab, useEditor } from './state';

const PAGE = 60;

/** Um item da biblioteca que se arrasta para a timeline. */
const MediaCard: React.FC<{
  payload: MediaPayload;
  title: string;
  thumb: string | null;
  corner?: string | null;
  color: string;
  square?: boolean;
  hint: string;
  onUse: () => void;
}> = ({ payload, title, thumb, corner, color, square, hint, onUse }) => (
  <div
    role="button"
    tabIndex={0}
    draggable
    className="ed-media"
    data-square={square || undefined}
    title={`${title}\n${hint}`}
    aria-label={`${title}. ${hint}`}
    onDragStart={(e) => {
      setDragPayload(payload);
      e.dataTransfer.setData('text/plain', title);
      e.dataTransfer.effectAllowed = 'copy';
    }}
    onDragEnd={() => setDragPayload(null)}
    onDoubleClick={onUse}
    onKeyDown={(e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        onUse();
      }
    }}
  >
    <u style={{ background: color }} />
    {thumb ? <img alt="" src={thumb} loading="lazy" draggable={false} /> : <div className="aspect-video w-full bg-canvas" />}
    {corner ? <i>{corner}</i> : null}
    <b>{title}</b>
  </div>
);

const Filter: React.FC<{ value: string; onChange: (v: string) => void; placeholder: string }> = ({ value, onChange, placeholder }) => (
  <div className="relative px-2.5">
    <Search size={14} aria-hidden="true" className="pointer-events-none absolute left-5 top-1/2 -translate-y-1/2 text-subtle" />
    <Input value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label={placeholder} className="w-full py-1 pl-8 text-[13px]" />
  </div>
);

const More: React.FC<{ shown: number; total: number; onMore: () => void }> = ({ shown, total, onMore }) =>
  shown < total ? (
    <Button size="sm" variant="ghost" onClick={onMore} className="col-span-full">
      Mostrar mais ({total - shown})
    </Button>
  ) : null;

/* ------------------------------------------------------------------ */
/* Meus vídeos                                                         */
/* ------------------------------------------------------------------ */

/** Andamento dos envios (a fila é a mesma da página Meus vídeos: sair daqui não cancela). */
const Sending: React.FC = () => {
  const uploads = useUploads().filter((u) => u.state !== 'done');
  if (!uploads.length) return null;
  return (
    <ul aria-label="Envios" className="flex max-h-28 flex-col gap-1 overflow-y-auto px-2.5">
      {uploads.map((u) => (
        <li key={u.id} className="flex items-center gap-2 text-xs text-muted">
          <span className="min-w-0 flex-1 truncate" title={u.error ?? u.name}>
            {u.name}
          </span>
          {u.state === 'error' ? (
            <span className="max-w-32 truncate text-red-300" title={u.error ?? undefined}>
              {u.error}
            </span>
          ) : (
            <span className="shrink-0 tabular-nums">{u.state === 'queued' ? 'na fila' : u.state === 'checking' ? 'conferindo' : `${Math.round(u.fraction * 100)}%`}</span>
          )}
          {u.state === 'checking' ? null : (
            <IconButton size="sm" label={u.state === 'error' ? `Fechar o aviso de ${u.name}` : `Cancelar o envio de ${u.name}`} icon={X} onClick={() => (u.state === 'error' ? dismissUpload(u.id) : cancelUpload(u.id))} />
          )}
        </li>
      ))}
    </ul>
  );
};

const VideosTab: React.FC = () => {
  const ed = useEditor();
  const actions = useActions();
  const client = useQueryClient();
  const { toast } = useToast();
  const channel = ed.view.channel_id;
  const library = useQuery({ queryKey: videosKey(), queryFn: () => videosApi.list() });
  const orphans = useQuery({ queryKey: videoOrphansKey, queryFn: () => videosApi.orphans() });
  const [query, setQuery] = useState('');
  const file = useRef<HTMLInputElement>(null);
  const channelName = library.data?.collections.find((c) => c.id === channel)?.name ?? GENERAL_NAME;
  const send = (files: File[]) => enqueueUploads(files, { id: channel ?? '', name: channelName }, { client, toast });
  const over = useFileDrop(send);
  const q = norm(query);
  const found = (library.data?.items ?? []).filter((v) => v.dur > 0 && (!q || norm(`${v.title} ${v.note} ${v.tags.join(' ')}`).includes(q)));
  const items = found.filter((v) => v.collection === GENERAL_COLLECTION || v.collection === channel);
  // Os dos outros canais a IA não usa aqui, mas dá para arrastar: aparecem sozinhos quando este canal não tem nenhum.
  const others = found.filter((v) => !items.includes(v));
  const [open, setOpen] = useState<boolean | null>(null);
  const showOthers = others.length > 0 && (open ?? !items.length);
  const lost = (orphans.data ?? []).reduce((n, o) => n + o.files.length, 0);
  const card = (v: OwnVideo) => {
    const payload: MediaPayload = { kind: 'video', path: v.path, title: v.title, dur: v.dur, thumb: v.thumb };
    return (
      <MediaCard
        key={v.path}
        payload={payload}
        title={v.title}
        thumb={v.thumb ? thumbUrl(v.thumb, 128) : thumbUrl(v.path, 128, v.dur * 0.45)}
        corner={v.dur >= 60 ? clockShort(v.dur) : secs(v.dur)}
        color={PROV.own.color}
        hint="Arraste para uma cena ou para o Fundo (dois cliques: na cena do cursor)"
        onUse={() => {
          const scene = sceneAt(ed.view, ed.clock.t);
          if (scene) void actions.swap(scene, payload, null);
        }}
      />
    );
  };
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <div className="flex gap-1.5 px-2.5">
        <Button size="sm" icon={Upload} onClick={() => file.current?.click()} className="flex-1">
          Enviar vídeos
        </Button>
        <Link to="/videos" className="inline-flex min-h-7 items-center rounded-lg px-2 text-xs text-muted hover:bg-raised hover:text-fg">
          Gerenciar
        </Link>
        <input
          ref={file}
          type="file"
          accept={VIDEO_ACCEPT}
          multiple
          className="hidden"
          onChange={(e) => {
            if (e.target.files?.length) send([...e.target.files]);
            e.target.value = '';
          }}
        />
      </div>
      <Sending />
      {(library.data?.items.length ?? 0) > 6 ? <Filter value={query} onChange={setQuery} placeholder="Filtrar seus vídeos" /> : null}
      <ErrorBox error={library.error} className="mx-2.5" />
      <div className={`min-h-0 flex-1 overflow-y-auto px-2.5 pb-3 ${over ? 'rounded-lg ring-2 ring-inset ring-accent' : ''}`}>
        {library.isLoading ? (
          <Loading label="Carregando seus vídeos…" />
        ) : found.length ? (
          <div className="grid grid-cols-2 gap-2">
            {items.map(card)}
            {others.length ? (
              <div className="col-span-full flex items-center gap-2 pt-1 text-xs text-muted">
                <span className="min-w-0 flex-1">{items.length ? `De outros canais (${others.length})` : `Nenhum em ${channelName}. De outros canais (${others.length}):`}</span>
                {items.length ? (
                  <Button size="sm" variant="ghost" aria-expanded={showOthers} onClick={() => setOpen(!showOthers)}>
                    {showOthers ? 'Esconder' : 'Mostrar'}
                  </Button>
                ) : null}
              </div>
            ) : null}
            {showOthers ? others.map(card) : null}
          </div>
        ) : library.data?.items.length ? (
          <p className="px-1 py-2 text-subtle">{q ? `Nenhum vídeo com “${query}”.` : 'Nenhum dos seus vídeos abriu: veja em Gerenciar.'}</p>
        ) : (
          <Empty
            icon={Gamepad2}
            title="Nenhum vídeo seu ainda"
            action={
              lost ? (
                <Link to="/videos" className={buttonClass({ size: 'sm' })}>
                  Trazer {plural(lost, 'vídeo', 'vídeos')} de um projeto apagado
                </Link>
              ) : undefined
            }
          >
            Envie seus gameplays e gravações: ficam no canal e valem em todos os vídeos dele. Dá para soltar os arquivos aqui.
          </Empty>
        )}
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Acervo                                                              */
/* ------------------------------------------------------------------ */

const TIERS: Prov[] = ['own', 'official', 'capture', 'free', 'stock', 'ai'];
const poolThumb = (i: PoolItem): string | null => (i.poster ? thumbUrl(i.poster, 128) : i.path && i.media !== 'clip' ? thumbUrl(i.path, 128) : i.path ? thumbUrl(i.path, 128, i.start_s) : null);

const PoolTab: React.FC = () => {
  const ed = useEditor();
  const actions = useActions();
  const pool = useQuery({ queryKey: ['project', ed.projectId, 'pool'], queryFn: () => poolApi.get(ed.projectId) });
  const [query, setQuery] = useState('');
  const [tier, setTier] = useState<Prov | null>(null);
  const [shown, setShown] = useState(PAGE);
  const all = useMemo(() => (pool.data?.pool.items ?? []).filter((i) => i.path || i.poster), [pool.data]);
  const tiers = TIERS.filter((t) => all.some((i) => i.tier === t));
  const q = norm(query);
  const items = all.filter((i) => (!tier || i.tier === tier) && (!q || norm(`${i.desc} ${i.topic} ${i.tags.join(' ')}`).includes(q)));
  // O que já está no vídeo, para não repetir sem querer.
  const used = useMemo(() => {
    const ids = new Set<string>();
    for (const s of ed.view.scenes) {
      if (s.material.type === 'media' && s.material.pool_id) ids.add(s.material.pool_id);
      for (const x of s.shots) if (x.pool_id) ids.add(x.pool_id);
    }
    return ids;
  }, [ed.view.scenes]);
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <Filter value={query} onChange={setQuery} placeholder="Filtrar o acervo" />
      <div className="flex flex-wrap gap-1 px-2.5">
        {tiers.map((t) => (
          <button
            key={t}
            type="button"
            aria-pressed={tier === t}
            onClick={() => setTier(tier === t ? null : t)}
            className={`inline-flex items-center gap-1.5 rounded-md border px-1.5 py-0.5 text-xs ${tier === t ? 'border-line-strong bg-raised text-fg' : 'border-line text-muted hover:text-fg'}`}
          >
            <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: PROV[t].color }} />
            {PROV[t].label}
          </button>
        ))}
      </div>
      <ErrorBox error={pool.error} className="mx-2.5" />
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-3">
        {pool.isLoading ? (
          <Loading label="Carregando o acervo…" />
        ) : items.length ? (
          <div className="grid grid-cols-2 gap-2">
            {items.slice(0, shown).map((i) => {
              const payload: MediaPayload = { kind: 'pool', id: i.id, title: i.desc || PROV[i.tier].label, prov: i.tier, video: i.media === 'clip', thumb: i.poster };
              return (
                <MediaCard
                  key={i.id}
                  payload={payload}
                  title={i.desc || PROV[i.tier].label}
                  thumb={poolThumb(i)}
                  corner={used.has(i.id) ? (i.dur_s ? `✓ ${secs(i.dur_s)}` : '✓ no vídeo') : i.dur_s ? secs(i.dur_s) : null}
                  color={PROV[i.tier].color}
                  hint={`${PROV[i.tier].label}${used.has(i.id) ? ', já usado no vídeo' : ''}. Arraste para uma cena (dois cliques: na cena do cursor)`}
                  onUse={() => {
                    const scene = sceneAt(ed.view, ed.clock.t);
                    if (scene) void actions.swap(scene, payload, null);
                  }}
                />
              );
            })}
            <More shown={shown} total={items.length} onMore={() => setShown((n) => n + PAGE)} />
          </div>
        ) : all.length ? (
          <p className="px-1 py-2 text-subtle">Nada no acervo com este filtro.</p>
        ) : (
          <Empty icon={Layers} title="Acervo vazio">
            O material deste vídeo (banco, oficial, capturas) é coletado antes das cenas. Na aba Cenas dá para coletar de novo.
          </Empty>
        )}
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Memes                                                               */
/* ------------------------------------------------------------------ */

const MemesTab: React.FC = () => {
  const ed = useEditor();
  const actions = useActions();
  const channel = ed.view.channel_id;
  const library = useQuery({
    queryKey: ['library-memes', channel ?? ''],
    queryFn: () => api.get<MemeLibrary>(`/api/library/memes${channel ? `?channel_id=${encodeURIComponent(channel)}` : ''}`),
  });
  const [query, setQuery] = useState('');
  const q = norm(query);
  // Os virais primeiro: são os que o estilo em corte usa.
  const items = (library.data?.items ?? [])
    .filter((m) => !q || norm(`${m.id} ${m.tags.join(' ')}`).includes(q))
    .sort((a, b) => Number(b.viral ?? false) - Number(a.viral ?? false));
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <Filter value={query} onChange={setQuery} placeholder="Filtrar por nome ou emoção" />
      <ErrorBox error={library.error} className="mx-2.5" />
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-3">
        {library.isLoading ? (
          <Loading label="Carregando os memes…" />
        ) : items.length ? (
          <div className="grid grid-cols-3 gap-2">
            {items.map((m) => {
              const title = m.id.replace(/[-_]/g, ' ');
              return (
                <MediaCard
                  key={m.id}
                  square
                  payload={{ kind: 'meme', id: m.id, title, thumb: thumbUrl(m.file, 96) }}
                  title={title}
                  thumb={thumbUrl(m.file, 96, m.media === 'webm' ? 0.2 : undefined)}
                  color={PROV.meme.color}
                  hint={`${m.tags.slice(0, 3).join(', ')}. Arraste para a palavra em que ele entra (dois cliques: no cursor)`}
                  onUse={() => {
                    const word = nearestWord(ed.ix.words, ed.clock.t);
                    if (word) void actions.addMeme(m.id, title, word);
                  }}
                />
              );
            })}
          </div>
        ) : (
          <Empty icon={Laugh} title={library.data?.items.length ? 'Nenhum meme com este filtro' : 'Nenhum meme na biblioteca'}>
            Os memes ficam em Configurações, na biblioteca de sons e memes.
          </Empty>
        )}
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Áudio                                                               */
/* ------------------------------------------------------------------ */

/** Um som por vez, parando sozinho. */
const usePlayer = () => {
  const audio = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  useEffect(() => () => audio.current?.pause(), []);
  const toggle = (id: string, url: string) => {
    audio.current?.pause();
    if (playing === id) {
      setPlaying(null);
      return;
    }
    const next = new Audio(url);
    audio.current = next;
    next.onended = () => setPlaying(null);
    next.onerror = () => setPlaying(null);
    setPlaying(id);
    void next.play().catch(() => setPlaying(null));
  };
  return { playing, toggle };
};

const AudioTab: React.FC = () => {
  const ed = useEditor();
  const actions = useActions();
  const sfx = useQuery({ queryKey: ['library-sfx'], queryFn: () => api.get<SfxLibrary>('/api/library/sfx') });
  const music = useQuery({ queryKey: ['library-music'], queryFn: () => api.get<LibraryMusic>('/api/library/music') });
  const [query, setQuery] = useState('');
  const player = usePlayer();
  const q = norm(query);
  const sounds = (sfx.data?.items ?? []).filter((s) => !s.missing && (!q || norm(`${s.id} ${s.tags.join(' ')} ${sfxLabel(s.kind)}`).includes(q)));
  const tracks = (music.data?.tracks ?? []).filter((t) => !q || norm(`${t.name} ${label(MOOD_LABELS, t.mood)}`).includes(q));
  const cue = ed.view.music.cues.find((c) => c.enabled) ?? ed.view.music.cues[0];
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <Filter value={query} onChange={setQuery} placeholder="Filtrar sons e trilhas" />
      <ErrorBox error={sfx.error ?? music.error} className="mx-2.5" />
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-2.5 pb-3">
        <section aria-label="Sons" className="flex flex-col gap-1">
          <h3 className="text-xs font-semibold text-subtle">Sons · arraste para a palavra</h3>
          {sfx.isLoading ? <Loading label="Carregando os sons…" /> : null}
          {sounds.map((s) => {
            const name = s.procedural ? (SFX_KIND[s.kind] ?? s.id) : s.id.replace(/[-_]/g, ' ');
            const payload: MediaPayload = { kind: 'sound', id: s.procedural ? s.kind : s.id, lib: !s.procedural, title: name };
            return (
              <div
                key={s.id}
                draggable
                className="flex cursor-grab items-center gap-1 rounded-md border border-line bg-card px-1 hover:border-accent"
                onDragStart={(e) => {
                  setDragPayload(payload);
                  e.dataTransfer.setData('text/plain', name);
                  e.dataTransfer.effectAllowed = 'copy';
                }}
                onDragEnd={() => setDragPayload(null)}
                onDoubleClick={() => {
                  const word = nearestWord(ed.ix.words, ed.clock.t);
                  if (word) actions.drop(payload, { track: 'sfx', t: word.t, word, scene: null, shot: null });
                }}
              >
                <IconButton size="sm" label={player.playing === s.id ? `Parar ${name}` : `Ouvir ${name}`} icon={player.playing === s.id ? Square : Play} onClick={() => player.toggle(s.id, libraryApi.sfxAudioUrl(s.id))} />
                <span className="min-w-0 flex-1 truncate">{name}</span>
                <span className="pr-1 text-[11px] tabular-nums text-subtle">{secs(s.dur)}</span>
              </div>
            );
          })}
          {sfx.data && !sounds.length ? <p className="text-subtle">Nenhum som com este filtro.</p> : null}
        </section>
        <section aria-label="Trilhas" className="flex flex-col gap-1">
          <h3 className="text-xs font-semibold text-subtle">Trilha do vídeo</h3>
          {music.isLoading ? <Loading label="Carregando as trilhas…" /> : null}
          {tracks.map((t) => {
            const on = cue?.track === t.path;
            return (
              <div key={t.path} className={`flex items-center gap-1 rounded-md border bg-card px-1 ${on ? 'border-accent/60' : 'border-line'}`}>
                <IconButton size="sm" label={player.playing === t.path ? `Parar ${t.name}` : `Ouvir ${t.name}`} icon={player.playing === t.path ? Square : Play} onClick={() => player.toggle(t.path, `/files/library/music/${t.path}`)} />
                <span className="min-w-0 flex-1 truncate" title={t.name}>
                  {t.name}
                  <span className="text-subtle"> · {label(MOOD_LABELS, t.mood)}</span>
                </span>
                {on ? (
                  <span className="inline-flex items-center gap-1 pr-1 text-[11px] text-accent">
                    <Check size={12} aria-hidden="true" />
                    no vídeo
                  </span>
                ) : (
                  <Button size="sm" variant="ghost" onClick={() => void ed.ops([{ op: 'set_music', track: t.path, enabled: true }], `Trilha fixada: ${t.name}`)}>
                    Usar
                  </Button>
                )}
              </div>
            );
          })}
          {music.data && !tracks.length ? <p className="text-subtle">Nenhuma trilha com este filtro.</p> : null}
        </section>
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */

const TABS: { id: BinTab; label: string; icon: typeof Music }[] = [
  { id: 'videos', label: 'Meus vídeos', icon: Gamepad2 },
  { id: 'pool', label: 'Acervo', icon: Layers },
  { id: 'memes', label: 'Memes', icon: Laugh },
  { id: 'audio', label: 'Áudio', icon: Music },
];

export const Bin: React.FC = () => {
  const { bin, setBin, panel, setPanel } = useEditor();
  return (
    <aside className="ed-bin flex flex-col gap-2 border-r border-line bg-panel pt-2" aria-label="Mídia" data-open={panel === 'bin' || undefined}>
      <div className="flex items-center gap-1 px-2">
        <div role="tablist" aria-label="Biblioteca de mídia" className="flex min-w-0 flex-1 flex-wrap gap-0.5">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              id={`midia-aba-${t.id}`}
              aria-selected={bin === t.id}
              aria-controls="midia-painel"
              tabIndex={bin === t.id ? 0 : -1}
              onClick={() => setBin(t.id)}
              onKeyDown={(e) => {
                if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
                e.preventDefault();
                const k = TABS.findIndex((x) => x.id === bin) + (e.key === 'ArrowRight' ? 1 : -1);
                const next = TABS[(k + TABS.length) % TABS.length];
                setBin(next.id);
                document.getElementById(`midia-aba-${next.id}`)?.focus();
              }}
              className={`inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[12.5px] ${bin === t.id ? 'bg-raised text-fg shadow-[inset_0_-2px_var(--color-accent)]' : 'text-muted hover:text-fg'}`}
            >
              {t.label}
            </button>
          ))}
        </div>
        {panel === 'bin' ? <IconButton size="sm" label="Fechar a mídia" icon={X} onClick={() => setPanel(null)} /> : null}
      </div>
      <div id="midia-painel" role="tabpanel" aria-labelledby={`midia-aba-${bin}`} className="flex min-h-0 flex-1 flex-col">
        {bin === 'videos' ? <VideosTab /> : bin === 'pool' ? <PoolTab /> : bin === 'memes' ? <MemesTab /> : <AudioTab />}
      </div>
    </aside>
  );
};
