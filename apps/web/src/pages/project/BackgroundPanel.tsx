// Vídeo de fundo (gameplay, clipe próprio) que toca mudo e contínuo atrás do texto, da legenda e da narração: o painel
// do projeto, na aba Cenas, e o painel do canal (página Canais). No projeto o modo pode seguir o canal, e os vídeos do
// projeto valem mais que os do canal. Os vídeos podem ser enviados aqui ou escolhidos dos Meus vídeos (sem enviar de
// novo). Cada mudança grava uma versão nova, e as cenas preparam o fundo sozinhas (grátis).
import { type QueryKey, useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, ChevronUp, Film, Gamepad2, Info, RotateCcw, Trash2, Upload, X } from 'lucide-react';
import React, { useEffect, useId, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { fileUrl, type ProjectDetail } from '../../api';
import {
  BACKGROUND_ACCEPT,
  BACKGROUND_DIM_DEFAULT,
  BACKGROUND_DIM_MAX,
  BACKGROUND_MAX_FILES,
  backgroundApi,
  type BackgroundFile,
  type BackgroundMode,
  type BackgroundOverride,
  type BackgroundVideo,
  type ChannelBackground,
  channelBackgroundApi,
  channelBackgroundKey,
  type ProjectBackground,
  projectBackgroundKey,
} from '../../apiBackground';
import { videosApi, videosKey, videoUrl } from '../../apiVideos';
import { Badge, Button, buttonClass, ErrorBox, FieldGroup, formatBytes, IconButton, SegmentedControl, type SegmentOption, Skeleton, useConfirm } from '../../ui';
import { Sheet } from '../ops/common';
import { VideoPicker } from '../videos/VideoPicker';

/** Escolha do controle de modo no projeto: "channel" é o `mode` null (segue o canal). */
type Choice = BackgroundMode | 'channel';
/** Um vídeo dos Meus vídeos que entra no fundo ou sai dele (o caminho na biblioteca). */
type FilePatch = { addFile?: string; dropFile?: string };
type ProjectPatch = Partial<Pick<BackgroundOverride, 'mode' | 'dim'>> & FilePatch;
type ChannelPatch = Partial<Pick<BackgroundVideo, 'mode' | 'dim'>> & FilePatch;

const MODES: BackgroundMode[] = ['off', 'cards', 'all'];
const MODE_LABELS: Record<BackgroundMode, string> = { off: 'Desligado', cards: 'Atrás dos cartões', all: 'No vídeo todo' };
const MODE_HINTS: Record<BackgroundMode, string> = {
  off: 'Sem vídeo de fundo.',
  cards: 'Só nas cenas sem imagem, no lugar do fundo liso.',
  all: 'No lugar das imagens; não gera imagens de IA.',
};
/** Dica do projeto no "Padrão do canal", pelo modo do canal. */
const CHANNEL_HINTS: Record<BackgroundMode, string> = {
  off: 'Segue o canal, que está sem vídeo de fundo.',
  cards: 'Segue o canal: só nas cenas sem imagem, no lugar do fundo liso.',
  all: 'Segue o canal: no lugar das imagens; não gera imagens de IA.',
};
const MODE_OPTIONS: SegmentOption<BackgroundMode>[] = MODES.map((id) => ({
  id,
  label: MODE_LABELS[id],
  title: id === 'off' ? undefined : MODE_HINTS[id],
}));
const NO_VIDEO = 'Sem vídeo: envie um gameplay ou escolha dos Meus vídeos para o fundo aparecer.';

const percent = (dim: number) => `${Math.round(dim * 100)}%`;
const baseName = (path: string) => path.slice(path.lastIndexOf('/') + 1);
const LIBRARY_PREFIX = 'library/videos/';
const fromLibrary = (files: string[]) => files.filter((f) => f.startsWith(LIBRARY_PREFIX));
/** A lista com o vídeo posto no fim ou tirado (a ordem dos outros não muda: um segue o outro). */
const withFile = (files: string[], { addFile, dropFile }: FilePatch) =>
  addFile ? [...new Set([...files, addFile])] : files.filter((f) => f !== dropFile);
const videos = (n: number) => (n === 1 ? '1 vídeo' : `${n} vídeos`);

/**
 * Leitura e gravações do vídeo de fundo (do projeto ou do canal). As gravações vão em fila (`scope`) e cada mudança de
 * modo ou de escurecimento parte do estado mais novo do servidor: um envio em andamento (que mexe na lista e pode
 * ligar o fundo) não se perde. `pending`: as mudanças ainda na fila, para a tela já mostrar o que vai ficar.
 */
function useBackground<V, P extends FilePatch>(o: {
  scope: string;
  queryKey: QueryKey;
  load: () => Promise<V>;
  save: (fresh: V, patch: P) => Promise<V>;
  upload: (files: File[]) => Promise<V>;
  remove: (name: string) => Promise<V>;
  onChange: () => void;
}) {
  const client = useQueryClient();
  const query = useQuery({ queryKey: o.queryKey, queryFn: o.load });
  const scope = { id: `fundo:${o.scope}` };
  const saveKey = ['fundo', o.scope, 'salvar'];
  const removeKey = ['fundo', o.scope, 'apagar'];
  const done = (view: V) => {
    client.setQueryData(o.queryKey, view);
    o.onChange();
  };
  const save = useMutation({ mutationKey: saveKey, scope, mutationFn: async (patch: P) => o.save(await o.load(), patch), onSuccess: done });
  const upload = useMutation({
    scope,
    mutationFn: o.upload,
    onSuccess: done,
    // Envio em lotes: os primeiros podem ter entrado antes do erro.
    onError: () => void client.invalidateQueries({ queryKey: o.queryKey }),
  });
  const remove = useMutation({ mutationKey: removeKey, scope, mutationFn: o.remove, onSuccess: done });
  const queued = useMutationState({ filters: { mutationKey: saveKey, status: 'pending' }, select: (m) => m.state.variables as P });
  const removing = useMutationState({ filters: { mutationKey: removeKey, status: 'pending' }, select: (m) => m.state.variables as string });
  /** Vídeos dos Meus vídeos entrando ou saindo do fundo. */
  const toggling = new Set(queued.flatMap((p) => [p.addFile, p.dropFile]).filter((path) => path !== undefined));
  return { query, save, upload, remove, pending: Object.assign({}, ...queued) as Partial<P>, removing: new Set(removing), toggling };
}

/** Escurecimento do vídeo: mostra o valor enquanto arrasta e só grava ao soltar. O "change" do controle sai ao soltar o
 * mouse ou o dedo, e a cada tecla: um instante de espera junta as teclas seguidas numa gravação só. */
const DimSlider: React.FC<{
  value: number;
  disabled?: boolean;
  hint?: React.ReactNode;
  reset?: { label: string; onClick: () => void };
  onCommit: (dim: number) => void;
}> = ({ value, disabled, hint, reset, onCommit }) => {
  const id = useId();
  const hintId = useId();
  const ref = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState<number | null>(null);
  const latest = useRef({ value, onCommit });
  latest.current = { value, onCommit };
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let timer: number | undefined;
    let next: number | null = null;
    const commit = () => {
      window.clearTimeout(timer);
      timer = undefined;
      if (next === null) return;
      const value = next;
      next = null;
      setDraft(null);
      if (Math.abs(value - latest.current.value) > 0.001) latest.current.onCommit(value);
    };
    const onChange = () => {
      const value = Number(el.value);
      if (!Number.isFinite(value)) return;
      // O valor solto fica no estado já (o React reporia o valor controlado num novo render antes de gravar).
      next = value;
      setDraft(value);
      window.clearTimeout(timer);
      timer = window.setTimeout(commit, 250);
    };
    el.addEventListener('change', onChange);
    return () => {
      el.removeEventListener('change', onChange);
      // Saiu da tela com a gravação esperando: grava já.
      commit();
    };
  }, []);
  const shown = draft ?? value;
  return (
    <div className="flex max-w-md flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="text-sm font-medium text-fg">
          Escurecer o vídeo
        </label>
        <output htmlFor={id} className="text-[13px] tabular-nums text-muted">
          {percent(shown)}
        </output>
      </div>
      <input
        ref={ref}
        id={id}
        type="range"
        min={0}
        max={BACKGROUND_DIM_MAX}
        step={0.05}
        value={shown}
        disabled={disabled}
        aria-valuetext={percent(shown)}
        aria-describedby={hint ? hintId : undefined}
        onChange={(e) => setDraft(Number(e.target.value))}
        className="h-5 w-full cursor-pointer accent-accent disabled:cursor-not-allowed disabled:opacity-60"
      />
      {hint || reset ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {hint ? (
            <p id={hintId} className="text-xs text-subtle">
              {hint}
            </p>
          ) : null}
          {reset ? (
            <Button size="sm" variant="ghost" icon={RotateCcw} disabled={disabled} onClick={reset.onClick}>
              {reset.label}
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};

/** Lista de vídeos (enviados aqui, do projeto ou do canal, e os escolhidos dos Meus vídeos), com o envio e o seletor. */
const FilesField: React.FC<{
  title: string;
  files: BackgroundFile[];
  /** Caminhos que entram no fundo: os outros ficam guardados, fora da lista. */
  used: ReadonlySet<string>;
  removing: ReadonlySet<string>;
  uploading: boolean;
  disabled?: boolean;
  empty?: React.ReactNode;
  note?: React.ReactNode;
  warning?: React.ReactNode;
  /** Canal cujos vídeos o seletor oferece, junto com os de todos os canais (null: só esses). */
  channelId: string | null;
  /** Vídeos dos Meus vídeos entrando ou saindo do fundo. */
  toggling: ReadonlySet<string>;
  onUpload: (files: File[]) => void;
  onRemove: (file: BackgroundFile) => void;
  onToggle: (path: string, add: boolean) => void;
}> = ({ title, files, used, removing, uploading, disabled, empty, note, warning, channelId, toggling, onUpload, onRemove, onToggle }) => {
  const headingId = useId();
  const pickerId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [picking, setPicking] = useState(false);
  const picked = fromLibrary([...used]);
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={headingId} className="text-sm font-medium text-fg">
          {title}
        </h3>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" icon={Gamepad2} aria-expanded={picking} aria-controls={picking ? pickerId : undefined} onClick={() => setPicking(!picking)}>
            {picking ? 'Fechar Meus vídeos' : 'Escolher dos Meus vídeos'}
          </Button>
          <Button size="sm" icon={Upload} busy={uploading} disabled={disabled} onClick={() => input.current?.click()}>
            {uploading ? 'Enviando…' : 'Enviar vídeos'}
          </Button>
        </div>
        <input
          ref={input}
          type="file"
          accept={BACKGROUND_ACCEPT}
          multiple
          hidden
          onChange={(e) => {
            const chosen = Array.from(e.target.files ?? []);
            e.target.value = '';
            if (chosen.length) onUpload(chosen);
          }}
        />
      </div>
      {picking ? (
        <div id={pickerId}>
          <VideoPicker channelId={channelId} used={used} busy={toggling} full={used.size >= BACKGROUND_MAX_FILES} disabled={disabled} onToggle={onToggle} />
        </div>
      ) : null}
      {files.length || picked.length ? (
        <ul aria-labelledby={headingId} className="flex flex-col gap-1.5">
          {files.map((f) => (
            <li key={f.path} className="flex min-w-0 items-center gap-2 rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-[13px]">
              <Film size={14} aria-hidden="true" className="shrink-0 text-subtle" />
              <a href={fileUrl(f.path)} target="_blank" rel="noreferrer" title={f.name} className="min-w-0 flex-1 truncate text-fg hover:underline">
                {f.name}
              </a>
              {used.has(f.path) ? null : <Badge title={`Guardado, mas fora da lista do fundo (até ${BACKGROUND_MAX_FILES} vídeos).`}>não usado</Badge>}
              <span className="shrink-0 tabular-nums text-subtle">{formatBytes(f.size)}</span>
              <IconButton
                label={`Apagar ${f.name}`}
                icon={Trash2}
                size="sm"
                busy={removing.has(f.name)}
                disabled={disabled}
                onClick={() => onRemove(f)}
                className="hover:text-red-300"
              />
            </li>
          ))}
          {picked.map((path) => (
            <li key={path} className="flex min-w-0 items-center gap-2 rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-[13px]">
              <Gamepad2 size={14} aria-hidden="true" className="shrink-0 text-subtle" />
              <a href={videoUrl(path)} target="_blank" rel="noreferrer" title={baseName(path)} className="min-w-0 flex-1 truncate text-fg hover:underline">
                {baseName(path)}
              </a>
              <Badge title="Vem dos Meus vídeos: tirar do fundo não apaga o arquivo.">Meus vídeos</Badge>
              <IconButton
                label={`Tirar ${baseName(path)} do fundo`}
                icon={X}
                size="sm"
                busy={toggling.has(path)}
                disabled={disabled}
                onClick={() => onToggle(path, false)}
              />
            </li>
          ))}
        </ul>
      ) : empty ? (
        <p className="text-[13px] text-muted">{empty}</p>
      ) : null}
      {note ? <p className="text-[13px] text-muted">{note}</p> : null}
      {warning ? <p className="text-[13px] text-amber-200">{warning}</p> : null}
      <p className="text-xs text-subtle">
        MP4, MOV, MKV, WebM ou M4V, até 2 GB cada. Com vários (até {BACKGROUND_MAX_FILES}), um segue o outro.
      </p>
    </div>
  );
};

/** Resumo do que vale no vídeo: o modo, quantos vídeos (e se são do canal) e o escurecimento. */
const Summary: React.FC<{ mode: BackgroundMode; files: number; fromChannel: boolean; dim: number }> = ({ mode, files, fromChannel, dim }) =>
  mode === 'off' ? (
    <Badge>Desligado</Badge>
  ) : !files ? (
    <Badge tone="warn" title={NO_VIDEO}>
      {MODE_LABELS[mode]}: sem vídeo
    </Badge>
  ) : (
    <>
      <Badge tone="good">{MODE_LABELS[mode]}</Badge>
      <span>
        {videos(files)}
        {fromChannel ? ' do canal' : ''} · escurece {percent(dim)}
      </span>
    </>
  );

/** Painel do projeto (aba Cenas): modo (ou o padrão do canal), vídeos do projeto e escurecimento. */
export const BackgroundPanel: React.FC<{ detail: ProjectDetail; disabled?: boolean }> = ({ detail, disabled }) => {
  const projectId = detail.doc.id;
  const client = useQueryClient();
  const confirm = useConfirm();
  const bodyId = useId();
  const [open, setOpen] = useState(false);
  /** Quando esta tela gravou a última mudança (a dica some quando o rascunho mais novo sai). */
  const [changedAt, setChangedAt] = useState(0);
  const bg = useBackground<ProjectBackground, ProjectPatch>({
    scope: `projeto:${projectId}`,
    queryKey: projectBackgroundKey(projectId),
    load: () => backgroundApi.get(projectId),
    save: (fresh, { addFile, dropFile, ...patch }) => {
      const next = { ...fresh.override, ...patch, files: withFile(fresh.override.files, { addFile, dropFile }) };
      // Quem põe um vídeo quer ver ele: com o fundo desligado, liga no vídeo todo (como no envio).
      const off = (next.mode ?? fresh.channel?.mode ?? 'off') === 'off';
      return backgroundApi.save(projectId, addFile && off ? { ...next, mode: 'all' } : next);
    },
    upload: (files) => backgroundApi.addFiles(projectId, files),
    remove: (name) => backgroundApi.removeFile(projectId, name),
    onChange: () => {
      setChangedAt(Date.now());
      // Cada mudança é uma versão nova: o vídeo das cenas prepara o fundo sozinho.
      void client.invalidateQueries({ queryKey: ['project', projectId] });
    },
  });

  const data = bg.query.data;
  const override: BackgroundOverride | null = data ? { ...data.override, ...bg.pending } : null;
  const channel = data?.channel ?? null;
  const hasChannel = Boolean(data?.channel_id);
  // Espelho de `effective_background`: o projeto vence o canal; sem arquivo, nada aparece.
  const mode: BackgroundMode = override?.mode ?? channel?.mode ?? 'off';
  const ownFiles = data?.override.files ?? [];
  const channelFiles = channel?.files ?? [];
  const fromChannel = !ownFiles.length && channelFiles.length > 0;
  const inUse = ownFiles.length ? ownFiles : channelFiles;
  const dim = override?.dim ?? channel?.dim ?? BACKGROUND_DIM_DEFAULT;
  const choice: Choice = override?.mode ?? (hasChannel ? 'channel' : 'off');
  const options: SegmentOption<Choice>[] = [
    ...(hasChannel
      ? [
          {
            id: 'channel' as const,
            label: (
              <>
                Padrão do canal{' '}
                <span className="font-normal text-subtle">(canal: {MODE_LABELS[channel?.mode ?? 'off'].toLowerCase()})</span>
              </>
            ),
            title: 'Segue o vídeo de fundo do canal.',
          },
        ]
      : []),
    ...MODE_OPTIONS,
  ];
  const ready = detail.jobs.some((j) => (j.kind === 'sound' || j.kind === 'preview') && j.status === 'done' && Date.parse(j.created_at ?? '') > changedAt);
  const showHint = changedAt > 0 && !ready;

  const choose = (next: Choice) => {
    if (next !== choice) bg.save.mutate({ mode: next === 'channel' ? null : next });
  };
  const askRemove = async (f: BackgroundFile) => {
    const ok = await confirm({
      title: `Apagar “${f.name}”?`,
      description: 'O vídeo sai do projeto e o arquivo é apagado. Não dá para desfazer.',
      confirmLabel: 'Apagar vídeo',
      tone: 'danger',
    });
    if (ok) bg.remove.mutate(f.name);
  };

  return (
    <section aria-label="Vídeo de fundo" className="rounded-xl border border-line bg-card">
      <header className="flex flex-wrap items-start gap-x-3 gap-y-2 px-4 py-3">
        <Gamepad2 size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-muted" />
        <div className="min-w-0 flex-1 basis-64">
          <h2 className="font-display text-[15px] font-semibold leading-6 text-fg">Vídeo de fundo</h2>
          <p className="text-[13px] text-muted">Gameplay ou clipe seu tocando mudo atrás do texto e da narração.</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[13px] text-muted">
            {data ? (
              <Summary mode={mode} files={inUse.length} fromChannel={fromChannel} dim={dim} />
            ) : bg.query.isError ? (
              <span>Não foi possível ler o vídeo de fundo.</span>
            ) : (
              <Skeleton className="h-4 w-40" />
            )}
          </div>
          <div role="status" aria-live="polite">
            {showHint ? (
              <p className="mt-1.5 flex items-center gap-1.5 text-[13px] text-sky-300">
                <Info size={14} aria-hidden="true" className="shrink-0" />
                O fundo aparece no vídeo das cenas em instantes.
              </p>
            ) : null}
          </div>
        </div>
        <Button size="sm" variant="ghost" icon={open ? ChevronUp : ChevronDown} aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen(!open)}>
          {open ? 'Esconder' : 'Configurar'}
        </Button>
      </header>
      <div id={bodyId} hidden={!open} className="flex flex-col gap-4 border-t border-line px-4 py-3">
        {bg.query.isError ? <ErrorBox error={bg.query.error} title="Não foi possível ler o vídeo de fundo" onRetry={() => void bg.query.refetch()} /> : null}
        {data && override ? (
          <>
            <FieldGroup legend="Onde o vídeo aparece" hint={choice === 'channel' ? CHANNEL_HINTS[channel?.mode ?? 'off'] : MODE_HINTS[choice]}>
              <SegmentedControl options={options} value={choice} disabled={disabled} onChange={choose} />
            </FieldGroup>
            <ErrorBox error={bg.save.error} title="Não foi possível salvar o vídeo de fundo" onClose={() => bg.save.reset()} />
            <FilesField
              title="Vídeos do projeto"
              files={data.files}
              used={new Set(ownFiles)}
              removing={bg.removing}
              uploading={bg.upload.isPending}
              disabled={disabled}
              empty={fromChannel ? null : 'Nenhum vídeo ainda.'}
              note={fromChannel ? `Usando os vídeos do canal: ${channelFiles.map(baseName).join(', ')}` : null}
              warning={mode !== 'off' && !inUse.length ? NO_VIDEO : null}
              channelId={data.channel_id}
              toggling={bg.toggling}
              onUpload={(files) => bg.upload.mutate(files)}
              onRemove={(f) => void askRemove(f)}
              onToggle={(path, add) => bg.save.mutate(add ? { addFile: path } : { dropFile: path })}
            />
            <ErrorBox error={bg.upload.error} title="Não foi possível enviar o vídeo" onClose={() => bg.upload.reset()} />
            <ErrorBox error={bg.remove.error} title="Não foi possível apagar o vídeo" onClose={() => bg.remove.reset()} />
            <DimSlider
              value={dim}
              disabled={disabled}
              hint={override.dim === null && hasChannel ? 'Igual ao do canal.' : null}
              reset={override.dim !== null ? { label: hasChannel ? 'usar o do canal' : 'usar o padrão', onClick: () => bg.save.mutate({ dim: null }) } : undefined}
              onCommit={(value) => bg.save.mutate({ dim: value })}
            />
          </>
        ) : bg.query.isPending ? (
          <Skeleton className="h-32" />
        ) : null}
      </div>
    </section>
  );
};

/** Painel do canal (página Canais): a biblioteca de vídeos de fundo, o modo e o escurecimento de todos os vídeos. */
export const ChannelBackgroundSheet: React.FC<{ target: { id: string; name: string }; onClose: () => void }> = ({ target, onClose }) => {
  const client = useQueryClient();
  const confirm = useConfirm();
  const bg = useBackground<ChannelBackground, ChannelPatch>({
    scope: `canal:${target.id}`,
    queryKey: channelBackgroundKey(target.id),
    load: () => channelBackgroundApi.get(target.id),
    save: (fresh, { addFile, dropFile, ...patch }) => {
      const next = { ...fresh.background, ...patch, files: withFile(fresh.background.files, { addFile, dropFile }) };
      return channelBackgroundApi.save(target.id, addFile && next.mode === 'off' ? { ...next, mode: 'all' } : next);
    },
    upload: (files) => channelBackgroundApi.addFiles(target.id, files),
    remove: (name) => channelBackgroundApi.removeFile(target.id, name),
    onChange: () => {
      // O cartão mostra se o fundo está ligado, e o formulário do canal regrava o `style_bible` inteiro: relê a lista.
      void client.invalidateQueries({ queryKey: ['channels'] });
      // Os projetos que seguem o canal mudam junto.
      void client.invalidateQueries({ predicate: (q) => q.queryKey[0] === 'project' && q.queryKey[2] === 'background' });
    },
  });

  const library = useQuery({ queryKey: videosKey(target.id), queryFn: () => videosApi.list(target.id) });
  const data = bg.query.data;
  const current: BackgroundVideo | null = data ? { ...data.background, ...bg.pending } : null;
  const askRemove = async (f: BackgroundFile) => {
    const ok = await confirm({
      title: `Apagar “${f.name}”?`,
      description: 'O vídeo sai da biblioteca do canal, e o arquivo é apagado. Os projetos que usam os vídeos do canal deixam de mostrá-lo. Não dá para desfazer.',
      confirmLabel: 'Apagar vídeo',
      tone: 'danger',
    });
    if (ok) bg.remove.mutate(f.name);
  };

  return (
    <Sheet
      title={`Vídeo de fundo de “${target.name}”`}
      description="Vale para todos os vídeos do canal (o projeto pode trocar ou desligar)."
      onRequestClose={onClose}
      footer={<Button onClick={onClose}>Fechar</Button>}
    >
      <ErrorBox error={bg.query.error} title="Não foi possível ler o vídeo de fundo" onRetry={() => void bg.query.refetch()} />
      {bg.query.isPending ? <Skeleton className="h-40" /> : null}
      {data && current ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
            <p className="min-w-0 grow basis-56 text-[13px] text-muted">Gameplay ou clipe seu tocando mudo atrás do texto e da narração.</p>
            <Link to={`/videos?canal=${encodeURIComponent(target.id)}`} className={buttonClass({ size: 'sm', variant: 'ghost' })}>
              <Gamepad2 size={14} aria-hidden="true" className="shrink-0" />
              Meus vídeos{library.data ? ` (${library.data.items.length})` : ''}
            </Link>
          </div>
          <FieldGroup legend="Onde o vídeo aparece" hint={MODE_HINTS[current.mode]}>
            <SegmentedControl
              options={MODE_OPTIONS}
              value={current.mode}
              onChange={(mode) => {
                if (mode !== current.mode) bg.save.mutate({ mode });
              }}
            />
          </FieldGroup>
          <ErrorBox error={bg.save.error} title="Não foi possível salvar o vídeo de fundo" onClose={() => bg.save.reset()} />
          <FilesField
            title="Vídeos do canal"
            files={data.files}
            used={new Set(data.background.files)}
            removing={bg.removing}
            uploading={bg.upload.isPending}
            empty="Nenhum vídeo na biblioteca do canal."
            warning={current.mode !== 'off' && !data.background.files.length ? NO_VIDEO : null}
            channelId={target.id}
            toggling={bg.toggling}
            onUpload={(files) => bg.upload.mutate(files)}
            onRemove={(f) => void askRemove(f)}
            onToggle={(path, add) => bg.save.mutate(add ? { addFile: path } : { dropFile: path })}
          />
          <ErrorBox error={bg.upload.error} title="Não foi possível enviar o vídeo" onClose={() => bg.upload.reset()} />
          <ErrorBox error={bg.remove.error} title="Não foi possível apagar o vídeo" onClose={() => bg.remove.reset()} />
          <DimSlider value={current.dim} onCommit={(dim) => bg.save.mutate({ dim })} />
        </>
      ) : null}
    </Sheet>
  );
};
