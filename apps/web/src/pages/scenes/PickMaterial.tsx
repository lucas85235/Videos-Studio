/* Escolher o que a cena mostra: o que o app achou para este vídeo (o acervo) e os vídeos do usuário, numa grade de
 * miniaturas. Um clique põe na cena. */
import { useQuery } from '@tanstack/react-query';
import { Film, Search, X } from 'lucide-react';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { type EditorScene, thumbUrl } from '../../apiEditor';
import { poolApi, type PoolItem } from '../../apiPool';
import { GENERAL_COLLECTION, videosApi, videosKey } from '../../apiVideos';
import { Button, ErrorBox, IconButton, Input, Loading, SegmentedControl } from '../../ui';
import type { MediaPayload } from '../editor/drag';
import { norm, PROV, secs } from '../editor/model';
import { useEditor } from '../editor/state';

const PAGE = 48;
/** Do mais real ao gerado: o que mostra o assunto vem primeiro. */
const ORDER = ['own', 'official', 'capture', 'free', 'stock', 'meme', 'graphic', 'ai'];

const poolThumb = (i: PoolItem): string | null => (i.poster ? thumbUrl(i.poster, 180) : i.path ? thumbUrl(i.path, 180, i.media === 'clip' ? i.start_s : undefined) : null);

type Choice = { key: string; payload: MediaPayload; thumb: string | null; title: string; tag: string; color: string; note: string | null };

export const PickMaterial: React.FC<{ scene: EditorScene; onPick: (payload: MediaPayload) => void; onClose: () => void }> = ({ scene, onPick, onClose }) => {
  const ed = useEditor();
  const dialog = useRef<HTMLDialogElement>(null);
  const [tab, setTab] = useState<'pool' | 'videos'>('pool');
  const [query, setQuery] = useState('');
  const [shown, setShown] = useState(PAGE);
  useEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal();
  }, []);
  const pool = useQuery({ queryKey: ['project', ed.projectId, 'pool'], queryFn: () => poolApi.get(ed.projectId) });
  const library = useQuery({ queryKey: videosKey(), queryFn: () => videosApi.list() });
  const used = useMemo(() => new Set(ed.view.scenes.flatMap((s) => (s.material.type === 'media' && s.material.pool_id ? [s.material.pool_id] : []))), [ed.view.scenes]);
  const choices = useMemo((): Choice[] => {
    if (tab === 'pool')
      return (pool.data?.pool.items ?? [])
        .filter((i) => i.path || i.poster)
        .sort((a, b) => ORDER.indexOf(a.tier) - ORDER.indexOf(b.tier))
        .map((i) => ({
          key: i.id,
          payload: { kind: 'pool', id: i.id, title: i.desc || PROV[i.tier].label, prov: i.tier, video: i.media === 'clip', thumb: i.poster },
          thumb: poolThumb(i),
          title: i.desc || PROV[i.tier].label,
          tag: i.media === 'clip' ? `${PROV[i.tier].label} · vídeo${i.dur_s ? ` ${secs(i.dur_s)}` : ''}` : PROV[i.tier].label,
          color: PROV[i.tier].color,
          note: used.has(i.id) ? 'já no vídeo' : null,
        }));
    const mine = (v: { collection: string }) => v.collection === GENERAL_COLLECTION || v.collection === ed.view.channel_id;
    return (library.data?.items ?? [])
      .filter((v) => v.dur > 0)
      .sort((a, b) => Number(mine(b)) - Number(mine(a)))
      .map((v) => ({
        key: v.path,
        payload: { kind: 'video', path: v.path, title: v.title, dur: v.dur, thumb: v.thumb },
        thumb: v.thumb ? thumbUrl(v.thumb, 180) : thumbUrl(v.path, 180, v.dur * 0.45),
        title: v.title,
        tag: secs(v.dur),
        color: PROV.own.color,
        note: null,
      }));
  }, [tab, pool.data, library.data, used, ed.view.channel_id]);
  const q = norm(query);
  const found = choices.filter((c) => !q || norm(`${c.title} ${c.tag}`).includes(q));
  const loading = tab === 'pool' ? pool.isLoading : library.isLoading;
  return (
    <dialog
      ref={dialog}
      aria-label={`Trocar a imagem da cena ${scene.n}`}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === dialog.current) onClose();
      }}
      className="m-auto w-[min(880px,calc(100vw-2rem))] rounded-xl border border-line-strong bg-card p-0 text-fg shadow-2xl shadow-black/60 backdrop:bg-black/60"
    >
      <div className="flex h-[min(80vh,680px)] flex-col gap-3 p-4">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h2 className="text-base font-bold">O que a cena {scene.n} mostra</h2>
            <p className="truncate text-[13px] text-muted">“{scene.words.map((w) => w.text).join(' ')}”</p>
          </div>
          <IconButton label="Fechar" icon={X} size="sm" onClick={onClose} />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl
            label="De onde"
            size="sm"
            value={tab}
            options={[
              { id: 'pool', label: 'Achados para este vídeo' },
              { id: 'videos', label: 'Meus vídeos' },
            ]}
            onChange={(v) => {
              setTab(v);
              setShown(PAGE);
            }}
          />
          <div className="relative min-w-40 flex-1">
            <Search size={14} aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-subtle" />
            <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Buscar" aria-label="Buscar" className="w-full py-1 pl-8 text-[13px]" />
          </div>
        </div>
        <ErrorBox error={tab === 'pool' ? pool.error : library.error} />
        <div className="min-h-0 flex-1 overflow-y-auto">
          {loading ? (
            <Loading label="Carregando…" />
          ) : found.length ? (
            <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(140px,1fr))] gap-2 p-0">
              {found.slice(0, shown).map((c) => (
                <li key={c.key}>
                  <button
                    type="button"
                    title={c.title}
                    onClick={() => onPick(c.payload)}
                    className="flex w-full flex-col overflow-hidden rounded-lg border border-line bg-canvas text-left transition-colors hover:border-accent"
                  >
                    <span className="relative block aspect-video w-full bg-raised">
                      {c.thumb ? <img src={c.thumb} alt="" loading="lazy" className="h-full w-full object-cover" /> : <Film size={18} aria-hidden="true" className="absolute inset-0 m-auto text-subtle" />}
                      {c.note ? <span className="absolute bottom-1 left-1 rounded bg-black/75 px-1 text-[11px] text-fg">{c.note}</span> : null}
                    </span>
                    <span className="flex flex-col gap-0.5 p-1.5">
                      <span className="truncate text-xs text-fg">{c.title}</span>
                      <span className="inline-flex items-center gap-1 text-[11px] text-subtle">
                        <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: c.color }} />
                        {c.tag}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="px-1 py-6 text-center text-[13px] text-muted">
              {q ? `Nada com “${query}”.` : tab === 'pool' ? 'O app ainda não achou material para este vídeo. Use “Ajustar tudo” ou peça à IA.' : 'Você ainda não enviou vídeos (menu Meus vídeos).'}
            </p>
          )}
          {found.length > shown ? (
            <div className="flex justify-center pt-3">
              <Button size="sm" variant="ghost" onClick={() => setShown((n) => n + PAGE)}>
                Mostrar mais ({found.length - shown})
              </Button>
            </div>
          ) : null}
        </div>
      </div>
    </dialog>
  );
};
