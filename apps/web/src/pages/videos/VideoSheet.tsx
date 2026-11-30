// Painel de um vídeo da biblioteca: assistir, dizer o que aparece, liberar para a IA, mudar de canal, pôr de fundo e
// apagar.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Film, Gamepad2, Trash2, X } from 'lucide-react';
import React, { useId, useState } from 'react';
import { Link } from 'react-router-dom';
import type { Channel } from '../../api';
import { BACKGROUND_MAX_FILES, channelBackgroundApi, channelBackgroundKey } from '../../apiBackground';
import { GENERAL_COLLECTION, type OwnVideo, VideoInUseError, type VideoItem, type VideoPatch, videosApi } from '../../apiVideos';
import { Badge, Button, ErrorBox, Field, formatBytes, formatRelative, IconButton, Input, Select, Skeleton, Textarea, useConfirm, useToast } from '../../ui';
import { Sheet } from '../ops/common';
import { clock, GENERAL_NAME, opens, Player, quality, Switch } from './parts';

/** Limites de `own_videos` (TITLE_MAX, NOTE_MAX, TAG_MAX, TAGS_MAX). */
const TITLE_MAX = 160;
const NOTE_MAX = 600;
const TAG_MAX = 40;
const TAGS_MAX = 20;

type Form = { title: string; note: string; tags: string[]; use_in_scenes: boolean; collection: string };

const formOf = (v: OwnVideo): Form => ({ title: v.title, note: v.note, tags: v.tags, use_in_scenes: v.use_in_scenes, collection: v.collection });

/** Só o que mudou vai para o servidor. */
const changes = (form: Form, v: OwnVideo): VideoPatch => {
  const patch: VideoPatch = {};
  if (form.title.trim() !== v.title) patch.title = form.title.trim();
  if (form.note.trim() !== v.note) patch.note = form.note.trim();
  if (JSON.stringify(form.tags) !== JSON.stringify(v.tags)) patch.tags = form.tags;
  if (form.use_in_scenes !== v.use_in_scenes) patch.use_in_scenes = form.use_in_scenes;
  if (form.collection !== v.collection) patch.collection = form.collection;
  return patch;
};

/** Etiquetas: Enter ou vírgula põe, Backspace no campo vazio tira a última. */
const TagInput: React.FC<{ value: string[]; onChange: (tags: string[]) => void }> = ({ value, onChange }) => {
  const id = useId();
  const hintId = useId();
  const [draft, setDraft] = useState('');
  const add = (text: string) => {
    const known = new Set(value.map((t) => t.toLowerCase()));
    const fresh: string[] = [];
    for (const raw of text.split(',')) {
      const tag = raw.replace(/^[#\s]+/, '').replace(/\s+/g, ' ').trim().slice(0, TAG_MAX);
      if (!tag || known.has(tag.toLowerCase())) continue;
      known.add(tag.toLowerCase());
      fresh.push(tag);
    }
    if (fresh.length) onChange([...value, ...fresh].slice(0, TAGS_MAX));
    setDraft('');
  };
  const full = value.length >= TAGS_MAX;
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm font-medium text-fg">
        Etiquetas
      </label>
      {value.length ? (
        <ul aria-label="Etiquetas do vídeo" className="flex flex-wrap gap-1.5">
          {value.map((tag) => (
            <li key={tag} className="inline-flex max-w-full items-center gap-0.5 rounded-md border border-line-strong bg-raised py-0.5 pl-2 pr-0.5 text-xs text-fg">
              <span className="min-w-0 truncate">{tag}</span>
              <IconButton size="sm" label={`Tirar a etiqueta ${tag}`} icon={X} onClick={() => onChange(value.filter((t) => t !== tag))} className="h-5 w-5" />
            </li>
          ))}
        </ul>
      ) : null}
      <Input
        id={id}
        value={draft}
        disabled={full}
        aria-describedby={hintId}
        placeholder={full ? `No máximo ${TAGS_MAX} etiquetas` : 'ex.: GTA 6, treino, Jason'}
        onChange={(e) => (e.target.value.includes(',') ? add(e.target.value) : setDraft(e.target.value))}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault(); // não salva o painel: só fecha a etiqueta
            add(draft);
          } else if (e.key === 'Backspace' && !draft && value.length) {
            onChange(value.slice(0, -1));
          }
        }}
        onBlur={() => add(draft)}
      />
      <p id={hintId} className="text-[13px] leading-snug text-subtle">
        Jogo, personagem, lugar. Enter ou vírgula separa.
      </p>
    </div>
  );
};

/** Pôr e tirar o vídeo do fundo de um canal (sem enviar de novo). */
const BackgroundUse: React.FC<{ video: OwnVideo; channels: Channel[] }> = ({ video, channels }) => {
  const client = useQueryClient();
  const { toast } = useToast();
  const own = channels.find((c) => c.id === video.collection);
  const [picked, setPicked] = useState(channels[0]?.id ?? '');
  const channel = own ?? channels.find((c) => c.id === picked);
  const query = useQuery({
    queryKey: channelBackgroundKey(channel?.id ?? ''),
    queryFn: () => channelBackgroundApi.get(channel?.id ?? ''),
    enabled: Boolean(channel),
  });
  const background = query.data?.background;
  const on = background?.files.includes(video.path) ?? false;
  const full = !on && (background?.files.length ?? 0) >= BACKGROUND_MAX_FILES;
  const change = useMutation({
    // Parte do estado de agora no servidor: outra aba pode ter mudado o fundo do canal.
    mutationFn: async (add: boolean) => {
      const id = channel!.id;
      const { background: fresh } = await channelBackgroundApi.get(id);
      const files = add ? [...new Set([...fresh.files, video.path])] : fresh.files.filter((f) => f !== video.path);
      // Quem põe um vídeo no fundo quer ver ele: com o fundo desligado, liga no vídeo todo (como no envio).
      return channelBackgroundApi.save(id, { ...fresh, files, mode: add && fresh.mode === 'off' ? 'all' : fresh.mode });
    },
    onSuccess: (view, add) => {
      client.setQueryData(channelBackgroundKey(channel!.id), view);
      void client.invalidateQueries({ queryKey: ['channels'] });
      void client.invalidateQueries({ queryKey: ['videos'] });
      void client.invalidateQueries({ predicate: (q) => q.queryKey[0] === 'project' && q.queryKey[2] === 'background' });
      toast({
        tone: 'good',
        title: add ? `Vídeo no fundo de “${channel!.name}”` : `Vídeo fora do fundo de “${channel!.name}”`,
        description: add
          ? view.background.mode === 'cards'
            ? 'Toca atrás dos cartões dos projetos do canal.'
            : 'Toca atrás do texto e da narração dos projetos do canal.'
          : undefined,
      });
    },
  });
  if (!channel) return null;
  return (
    <section aria-label="Vídeo de fundo" className="flex flex-col gap-2 border-t border-line pt-4">
      <div className="flex items-start gap-2">
        <Gamepad2 size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-muted" />
        <div>
          <h3 className="text-sm font-medium text-fg">Vídeo de fundo</h3>
          <p className="text-[13px] leading-snug text-subtle">Toca mudo atrás do texto e da narração. O projeto pode trocar ou desligar.</p>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {own ? null : (
          <Select aria-label="Canal que usa o vídeo de fundo" value={channel.id} onChange={(e) => setPicked(e.target.value)} className="max-w-56 py-1 text-[13px]">
            {channels.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        )}
        {query.isPending ? (
          <Skeleton className="h-8 w-44" />
        ) : (
          <Button
            size="sm"
            icon={on ? X : Gamepad2}
            busy={change.isPending}
            disabled={full || query.isError}
            title={full ? `O fundo do canal já tem ${BACKGROUND_MAX_FILES} vídeos.` : undefined}
            onClick={() => change.mutate(!on)}
          >
            {on ? 'Tirar do fundo do canal' : 'Usar de fundo no canal'}
          </Button>
        )}
        {on ? <Badge tone="good">no fundo de {channel.name}</Badge> : null}
      </div>
      <ErrorBox error={change.error ?? query.error} title="Não foi possível mudar o fundo do canal" onClose={change.error ? () => change.reset() : undefined} />
    </section>
  );
};

const HOW: Record<VideoItem['used_in'][number]['how'], string> = { fundo: 'de fundo', cena: 'em cena' };

/** Os projetos que mostram o vídeo, cada um uma vez. */
const UsedIn: React.FC<{ video: VideoItem }> = ({ video }) => {
  const byProject = new Map<string, { title: string; how: string[] }>();
  for (const use of video.used_in) {
    const entry = byProject.get(use.project_id) ?? { title: use.title, how: [] };
    entry.how.push(HOW[use.how]);
    byProject.set(use.project_id, entry);
  }
  return (
    <section aria-label="Onde é usado" className="flex flex-col gap-2 border-t border-line pt-4">
      <h3 className="text-sm font-medium text-fg">Onde é usado</h3>
      {byProject.size ? (
        <ul className="flex max-h-48 flex-col gap-1.5 overflow-y-auto">
          {[...byProject].map(([id, use]) => (
            <li key={id} className="flex min-w-0 items-center gap-2 rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-[13px]">
              <Film size={14} aria-hidden="true" className="shrink-0 text-subtle" />
              <Link to={`/projetos/${id}`} className="min-w-0 flex-1 truncate text-fg hover:underline">
                {use.title}
              </Link>
              <span className="shrink-0 text-subtle">{use.how.join(' e ')}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-[13px] text-subtle">Nenhum projeto mostra este vídeo ainda.</p>
      )}
    </section>
  );
};

export const VideoSheet: React.FC<{
  video: VideoItem;
  channels: Channel[];
  onClose: () => void;
  /** O vídeo mudou (o caminho muda junto com o canal): a lista se atualiza e o painel segue aberto nele. */
  onSaved: (video: OwnVideo) => Promise<void>;
  onDeleted: () => Promise<void>;
}> = ({ video, channels, onClose, onSaved, onDeleted }) => {
  const confirm = useConfirm();
  const { toast } = useToast();
  const [form, setForm] = useState<Form>(() => formOf(video));
  /** Com o player na tela o arquivo fica aberto, e o Windows não deixa mover nem apagar. */
  const [released, setReleased] = useState(false);
  const set = (patch: Partial<Form>) => setForm((f) => ({ ...f, ...patch }));
  const patch = changes(form, video);
  const dirty = Object.keys(patch).length > 0;
  const names = new Map(channels.map((c) => [c.id, c.name]));
  const orphanCollection = video.collection !== GENERAL_COLLECTION && !names.has(video.collection);

  /** Tira o player da tela e espera o navegador soltar o arquivo. */
  const releaseFile = async () => {
    setReleased(true);
    await new Promise((resolve) => window.setTimeout(resolve, 150));
  };

  const save = useMutation({
    mutationFn: async () => {
      if (patch.collection !== undefined) await releaseFile();
      return videosApi.update(video.path, patch);
    },
    onSuccess: async (saved) => {
      setForm(formOf(saved));
      await onSaved(saved);
      toast({ tone: 'good', title: 'Vídeo salvo', description: 'Vale para os próximos storyboards.' });
    },
    onSettled: () => setReleased(false),
  });

  const remove = useMutation({
    mutationFn: async (force: boolean) => {
      await releaseFile();
      return videosApi.remove(video.path, force);
    },
    onSuccess: onDeleted,
    onError: () => setReleased(false),
  });

  const askDelete = async () => {
    const ok = await confirm({
      title: `Apagar “${video.title}”?`,
      description: (
        <>
          <p>
            O arquivo sai da sua biblioteca. Não dá para desfazer. As cenas que já mostram um trecho ficam como estão: cada uma tem a cópia dela.
          </p>
          {video.used_in.some((u) => u.how === 'cena') ? (
            <p className="mt-2">Os cortes rápidos que a edição automática tirou deste vídeo, dentro das cenas, voltam a mostrar a imagem da cena.</p>
          ) : null}
        </>
      ),
      confirmLabel: 'Apagar vídeo',
      tone: 'danger',
    });
    if (!ok) return;
    remove.mutate(false, {
      onError: async (error) => {
        if (!(error instanceof VideoInUseError)) return;
        remove.reset();
        const force = await confirm({
          title: 'Este vídeo está no vídeo de fundo',
          description: (
            <>
              <p>Apagar também tira ele daqui:</p>
              <ul className="mt-2 list-disc space-y-0.5 pl-4">
                {error.channels.map((c) => (
                  <li key={c.id}>Canal {c.name}</li>
                ))}
                {error.usedIn.map((u) => (
                  <li key={u.project_id}>Projeto “{u.title}”</li>
                ))}
              </ul>
            </>
          ),
          confirmLabel: 'Apagar mesmo assim',
          tone: 'danger',
        });
        if (force) remove.mutate(true);
      },
    });
  };

  const close = async () => {
    if (save.isPending || remove.isPending) return;
    if (
      dirty &&
      !(await confirm({ title: 'Descartar as alterações?', description: 'O que você mudou neste vídeo não foi salvo.', confirmLabel: 'Descartar', tone: 'danger' }))
    )
      return;
    onClose();
  };

  const facts = [opens(video) ? clock(video.dur) : '', quality(video), formatBytes(video.size), video.added_at ? `entrou ${formatRelative(video.added_at)}` : ''];

  return (
    <Sheet
      title={video.title}
      description={facts.filter(Boolean).join(' · ')}
      onRequestClose={() => void close()}
      onSubmit={() => {
        if (dirty && !save.isPending) save.mutate();
      }}
      footer={
        <>
          <ErrorBox error={save.error} title="Não foi possível salvar o vídeo" onClose={() => save.reset()} className="w-full" />
          <ErrorBox error={remove.error} title="Não foi possível apagar o vídeo" onClose={() => remove.reset()} className="w-full" />
          <Button variant="danger" icon={Trash2} busy={remove.isPending} onClick={() => void askDelete()} className="mr-auto">
            Apagar
          </Button>
          <Button onClick={() => void close()}>{dirty ? 'Cancelar' : 'Fechar'}</Button>
          <Button type="submit" variant="primary" busy={save.isPending} disabled={!dirty}>
            Salvar
          </Button>
        </>
      }
    >
      {opens(video) ? (
        released ? (
          <div className="aspect-video w-full shrink-0 rounded-lg border border-line bg-black" />
        ) : (
          <Player video={video} className="shrink-0" />
        )
      ) : (
        <p role="alert" className="rounded-lg border border-red-400/35 bg-red-400/10 p-3 text-[13px] text-red-200">
          Este arquivo não abriu (cópia pela metade ou gravação interrompida). Troque o arquivo na pasta ou apague e envie de novo.
        </p>
      )}
      <Field label="Título">
        <Input value={form.title} maxLength={TITLE_MAX} onChange={(e) => set({ title: e.target.value })} placeholder={video.file} />
      </Field>
      <Field label="O que aparece neste vídeo" hint="A IA lê isto para escolher a cena certa. Diga o que acontece, quem aparece e onde.">
        <Textarea
          rows={3}
          value={form.note}
          maxLength={NOTE_MAX}
          onChange={(e) => set({ note: e.target.value })}
          placeholder="ex.: o Jason treina no quintal ao pôr do sol: barra, supino e saco de pancada"
        />
      </Field>
      <TagInput value={form.tags} onChange={(tags) => set({ tags })} />
      <div className="border-t border-line pt-4">
        <Switch
          label="A IA pode usar nas cenas"
          description={
            form.use_in_scenes
              ? 'Os próximos storyboards podem mostrar trechos dele.'
              : 'Fica de fora do storyboard. Você ainda pode pôr numa cena ou de fundo.'
          }
          checked={form.use_in_scenes}
          onChange={(use_in_scenes) => set({ use_in_scenes })}
        />
      </div>
      <Field
        label="Canal"
        hint={
          form.collection === GENERAL_COLLECTION
            ? 'Vale para os projetos de todos os canais.'
            : form.collection !== video.collection
              ? 'O arquivo muda de pasta ao salvar. O que já usa o vídeo continua funcionando.'
              : 'Vale só para os projetos deste canal.'
        }
      >
        <Select value={form.collection} onChange={(e) => set({ collection: e.target.value })}>
          <option value={GENERAL_COLLECTION}>{GENERAL_NAME}</option>
          {channels.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
          {orphanCollection ? <option value={video.collection}>Canal apagado</option> : null}
        </Select>
      </Field>
      <BackgroundUse key={video.path} video={video} channels={channels} />
      <UsedIn video={video} />
      <p className="text-xs text-subtle [overflow-wrap:anywhere]">Arquivo: {video.file}</p>
    </Sheet>
  );
};
