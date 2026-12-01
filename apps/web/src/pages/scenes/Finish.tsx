/* O fim da revisão das cenas: a voz e a trilha do vídeo, o que ainda falta gerar e o botão que faz o vídeo. A imagem de IA
 * vem antes da voz: o usuário vê tudo na tela e só então grava a narração, que pode ser paga. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AudioLines, Check, Film, Images, Music, Play, RotateCw, Square, TriangleAlert } from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';
import { api, type BuildPlan, type LibraryMusic, MOOD_LABELS, type MusicUsed, type ProjectDetail } from '../../api';
import { label } from '../../labels';
import { useAdvanced } from '../../shell/advanced';
import { Button, ErrorBox, formatMoney, IconButton, Input, Loading, Skeleton, useToast } from '../../ui';
import { useVoiceSample } from '../../voices';
import { norm, plural } from '../editor/model';
import { useEditor } from '../editor/state';
import { approveKey, useApproving, useJobStarting } from '../ProjectPage';
import { useUnsavedCount } from '../project/core/drafts';
import { DIRECTION_MISSING_REASON, directionMissing, DOC_BUSY_REASON, docJobRunning, freshness, gatesOf, quotaMinutes, renderJobOf, STYLE_MISSING_REASON } from '../project/core/model';
import { usePreviewPlan } from '../project/core/usePreviewPlan';
import { FinalVoiceSection, MusicPanel, useFinalVoice, useVoiceGuard } from '../project/delivery/AudioPanels';
import { shortProviderName } from '../project/delivery/shared';
import type { ProjectTab } from '../project/types';
import { Modal } from './Modal';

/* ------------------------------------------------------------------ */
/* Voz                                                                 */
/* ------------------------------------------------------------------ */

const ROW = 'flex min-w-0 flex-1 basis-60 items-center gap-2.5 rounded-lg border border-line bg-card py-1.5 pl-2.5 pr-1.5';

const VoiceRow: React.FC<{ detail: ProjectDetail; busy: boolean; lang: string }> = ({ detail, busy, lang }) => {
  const final = useFinalVoice(detail, lang);
  const { toast } = useToast();
  const { playing, playError, sample, listen, loading } = useVoiceSample(lang);
  const [open, setOpen] = useState(false);
  const problem = sample.error ?? playError;
  useEffect(() => {
    if (problem) toast({ tone: 'bad', title: 'Não deu para ouvir a voz', description: problem instanceof Error ? problem.message : problem });
  }, [problem, toast]);
  const { current, option, provider } = final;
  const id = current ? `${current.provider}:${current.voice}` : '';
  const free = Boolean(option?.sample || provider?.local);
  const hear = playing === id ? 'Parar a voz' : free ? `Ouvir ${final.label ?? 'a voz'}` : `Gerar a amostra de ${final.label ?? 'voz'} (usa um pedido da cota)`;
  return (
    <div className={ROW} role="group" aria-label="Voz do vídeo">
      <AudioLines size={16} aria-hidden="true" className="shrink-0 text-muted" />
      <div className="min-w-0 flex-1 leading-tight">
        <div className="text-[11px] text-subtle">Voz do vídeo</div>
        <div className="truncate text-[13px] text-fg">
          {final.label ?? <Skeleton className="inline-block h-3.5 w-24 align-middle" />}
          {final.providerName ? <span className="text-muted"> · {final.providerName}</span> : null}
        </div>
      </div>
      {current && provider?.available ? (
        <IconButton size="sm" label={hear} icon={playing === id ? Square : Play} busy={loading(current.provider, current.voice)} onClick={() => listen(current.provider, current.voice, option?.sample ?? null)} />
      ) : null}
      <Button size="sm" aria-label="Trocar a voz" disabled={!detail.style} onClick={() => setOpen(true)}>
        Trocar
      </Button>
      {open ? (
        <Modal title="Voz do vídeo" description="A voz que grava a narração quando você cria o vídeo." onClose={() => setOpen(false)}>
          <FinalVoiceSection detail={detail} busy={busy} lang={lang} />
        </Modal>
      ) : null}
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Trilha                                                              */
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

const useLibrary = () => useQuery({ queryKey: ['library-music'], queryFn: () => api.get<LibraryMusic>('/api/library/music') });

const Choice: React.FC<{ title: string; note?: string; on: boolean; disabled: boolean; onPick: () => void; listen?: React.ReactNode }> = ({ title, note, on, disabled, onPick, listen }) => (
  <li className={`flex items-center gap-2 rounded-lg border px-2 py-1.5 ${on ? 'border-accent/60 bg-accent/10' : 'border-line'}`}>
    {listen ?? <span className="w-7 shrink-0" aria-hidden="true" />}
    <button type="button" aria-pressed={on} disabled={disabled} onClick={onPick} className="flex min-w-0 flex-1 items-center gap-2 rounded-md text-left disabled:cursor-not-allowed disabled:opacity-60">
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[13px] text-fg">{title}</span>
        {note ? <span className="block truncate text-xs text-subtle">{note}</span> : null}
      </span>
      {on ? <Check size={16} strokeWidth={2.5} aria-label="Escolhida" className="shrink-0 text-accent" /> : null}
    </button>
  </li>
);

/** Escolher a trilha de ouvido: a automática (pelo clima), nenhuma, ou uma faixa da biblioteca. */
const MusicList: React.FC = () => {
  const ed = useEditor();
  const library = useLibrary();
  const player = usePlayer();
  const [query, setQuery] = useState('');
  const { cues } = ed.view.music;
  const cue = cues.find((c) => c.enabled) ?? cues[0];
  const on = !cue || cue.enabled;
  const disabled = Boolean(ed.blocked);
  const set = (data: Record<string, unknown>, message: string) => void ed.ops([{ op: 'set_music', ...(cue ? { cue_id: cue.id } : {}), ...data }], message);
  const used = ed.view.music.used as MusicUsed | null;
  const q = norm(query);
  const tracks = library.data?.tracks ?? [];
  const found = tracks.filter((t) => !q || norm(`${t.name} ${label(MOOD_LABELS, t.mood)}`).includes(q));
  // A que está tocando vem primeiro; depois, as do mesmo clima.
  const mood = used?.mood ?? null;
  const rank = (path: string, m: string) => (path === used?.track ? 0 : m === mood ? 1 : 2);
  const sorted = [...found].sort((a, b) => rank(a.path, a.mood) - rank(b.path, b.mood));
  const auto = used?.track && !cue?.track ? (tracks.find((t) => t.path === used.track)?.name ?? null) : null;
  return (
    <div className="flex flex-col gap-3">
      {cues.length > 1 ? <p className="text-[13px] text-muted">Este vídeo troca de faixa ao longo do tempo: aqui muda a primeira. As outras ficam na Timeline.</p> : null}
      {tracks.length > 8 ? <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Buscar por nome ou clima" aria-label="Buscar trilha" /> : null}
      <ErrorBox error={library.error} title="Não foi possível abrir a biblioteca de músicas" onRetry={() => void library.refetch()} />
      {library.isLoading ? <Loading label="Carregando as trilhas…" /> : null}
      <ul className="m-0 flex list-none flex-col gap-1 p-0" aria-label="Trilhas">
        {q ? null : (
          <>
            <Choice
              title="Automática"
              note={auto ? `Pelo clima do vídeo: ${auto}` : 'O app escolhe pelo clima do vídeo'}
              on={on && !cue?.track}
              disabled={disabled}
              onPick={() => set({ track: '', enabled: true }, 'Trilha automática')}
            />
            <Choice title="Sem música" on={!on} disabled={disabled} onPick={() => set({ enabled: false }, 'Música desligada')} />
          </>
        )}
        {sorted.map((t) => (
          <Choice
            key={t.path}
            title={t.name}
            note={label(MOOD_LABELS, t.mood)}
            on={on && cue?.track === t.path}
            disabled={disabled}
            onPick={() => set({ track: t.path, enabled: true }, `Trilha fixada: ${t.name}`)}
            listen={
              <IconButton
                size="sm"
                label={player.playing === t.path ? `Parar ${t.name}` : `Ouvir ${t.name}`}
                icon={player.playing === t.path ? Square : Play}
                onClick={() => player.toggle(t.path, `/files/library/music/${t.path.split('/').map(encodeURIComponent).join('/')}`)}
              />
            }
          />
        ))}
      </ul>
      {library.data && !tracks.length ? <p className="text-[13px] text-subtle">A biblioteca de músicas está vazia: o app gera a trilha. Para usar as suas, ponha faixas na pasta de músicas (Configurações).</p> : null}
    </div>
  );
};

const MusicRow: React.FC<{ detail: ProjectDetail; busy: boolean }> = ({ detail, busy }) => {
  const { view } = useEditor();
  const advanced = useAdvanced();
  const library = useLibrary();
  const [open, setOpen] = useState(false);
  const used = view.music.used as MusicUsed | null;
  const cue = view.music.cues.find((c) => c.enabled) ?? view.music.cues[0];
  const off = cue ? !cue.enabled : false;
  const path = cue?.track ?? used?.track ?? null;
  const name = path ? (library.data?.tracks.find((t) => t.path === path)?.name ?? path.split('/').pop()?.replace(/\.[a-z0-9]+$/i, '')) : null;
  const text = off ? 'Sem música' : name ? name : used ? 'Gerada pelo app' : 'Automática';
  const many = (used?.beds?.length ?? 0) > 1;
  return (
    <div className={ROW} role="group" aria-label="Trilha do vídeo">
      <Music size={16} aria-hidden="true" className="shrink-0 text-muted" />
      <div className="min-w-0 flex-1 leading-tight">
        <div className="text-[11px] text-subtle">Trilha{many ? ` (${plural(used!.beds!.length, 'faixa', 'faixas')})` : ''}</div>
        <div className="truncate text-[13px] text-fg" title={text}>
          {text}
          {!off && name && !cue?.track ? <span className="text-muted"> · automática</span> : null}
        </div>
      </div>
      <Button size="sm" aria-label="Trocar a trilha" onClick={() => setOpen(true)}>
        Trocar
      </Button>
      {open ? (
        <Modal title="Trilha do vídeo" description="A que você ouve aqui é a do vídeo pronto." onClose={() => setOpen(false)}>
          {advanced ? <MusicPanel detail={detail} busy={busy} warnings={[]} used={used} /> : <MusicList />}
        </Modal>
      ) : null}
    </div>
  );
};

/** A voz e a trilha do vídeo, à mão embaixo das cenas. */
export const SoundRows: React.FC<{ detail: ProjectDetail; busy: boolean; lang: string }> = ({ detail, busy, lang }) => (
  <div className="flex flex-wrap gap-2">
    <VoiceRow detail={detail} busy={busy} lang={lang} />
    <MusicRow detail={detail} busy={busy} />
  </div>
);

/* ------------------------------------------------------------------ */
/* Criar o vídeo                                                       */
/* ------------------------------------------------------------------ */

/** O que a narração do vídeo ainda vai gastar, em poucas palavras. */
const voiceCost = (p: BuildPlan, provider: { name: string; local: boolean } | undefined): string => {
  const n = p.tts_missing.length;
  if (!n) return 'A narração já está gravada';
  const what = `Grava ${plural(n, 'trecho', 'trechos')}`;
  if (provider?.local) return `${what} com a voz local, grátis`;
  const est = p.credits_estimate;
  if (est) return `${what} ≈ ${est.credits.toLocaleString('pt-BR')} créditos${est.usd != null ? ` (${formatMoney(est.usd)})` : ''}`;
  return provider ? `${what} com a cota do ${shortProviderName(provider.name)}` : what;
};

/** Um botão por vez: gerar as imagens que faltam, criar o vídeo ou ver o que já está pronto. */
export const CreateButton: React.FC<{
  detail: ProjectDetail;
  busy: boolean;
  lang: string;
  /** Outro botão da tela já é o principal ("Ajustar tudo"). */
  quiet?: boolean;
  goTo?: (tab: ProjectTab) => void;
}> = ({ detail, busy, lang, quiet = false, goTo }) => {
  const { doc, style } = detail;
  const client = useQueryClient();
  const { toast } = useToast();
  const starting = useJobStarting(doc.id);
  const creating = useApproving(doc.id, 'video');
  const unsaved = useUnsavedCount(doc.id);
  const voice = useFinalVoice(detail, lang);
  const images = usePreviewPlan(detail);
  const { plan, ask, noVoice } = useVoiceGuard(detail, lang);
  const invalidate = () => client.invalidateQueries({ queryKey: ['project', doc.id] });

  const draw = useMutation({
    mutationKey: approveKey(doc.id, 'storyboard'),
    mutationFn: () => api.post(`/api/projects/${doc.id}/approve`, { stage: 'images', continue_pipeline: true }),
    // Espera o refetch: até o job aparecer, o botão continua ocupado (um 2º clique faria um 2º trabalho).
    onSuccess: async () => {
      await invalidate();
      toast({ tone: 'good', title: 'Gerando as imagens', description: 'Elas aparecem aqui nas cenas. Você pode continuar editando.' });
    },
  });
  const create = useMutation({
    mutationKey: approveKey(doc.id, 'video'),
    mutationFn: () => api.post(`/api/projects/${doc.id}/approve`, { stage: 'video', continue_pipeline: true }),
    onSuccess: async () => {
      await invalidate();
      toast({ tone: 'good', title: 'Criando o vídeo', description: 'Você pode sair desta página: o trabalho continua.' });
      goTo?.('output');
    },
  });

  const { finalFresh } = freshness(detail);
  const rendering = renderJobOf(detail);
  const lost = directionMissing(doc);
  const missing = images.data?.images_missing.length ?? 0;
  const toFinal = !gatesOf(detail).preview;
  const blocked = !style
    ? STYLE_MISSING_REASON
    : docJobRunning(detail)
      ? DOC_BUSY_REASON
      : busy || starting || creating
        ? 'Espere o trabalho em andamento terminar.'
        : lost
          ? DIRECTION_MISSING_REASON
          : unsaved.prompts
            ? 'Há um prompt não salvo nas opções avançadas.'
            : null;

  const p = plan.data;
  const main = quiet ? 'secondary' : 'primary';

  if (rendering)
    return (
      <Button icon={Film} onClick={() => goTo?.('output')}>
        Ver o andamento
      </Button>
    );

  const error = create.error ?? draw.error;
  const start = async () => {
    if (await ask()) create.mutate();
  };

  // As imagens de IA primeiro: a voz só é gravada com o que o usuário já viu (salvo no automático, sem a parada).
  const drawFirst = missing > 0 && !toFinal;
  // O rascunho usa a voz local, grátis. Num idioma que ela não fala, ele já grava com a voz do vídeo: o custo aparece aqui.
  const draftVoice = images.data && images.data.tts_free === false ? voiceCost(images.data, voice.provider) : '';
  const note = !images.data || !p
    ? null
    : drawFirst
      ? [`Usa a cota de imagens (~${quotaMinutes(missing)} min)`, draftVoice].filter(Boolean).join(' · ')
      : [missing ? `Gera ${plural(missing, 'imagem', 'imagens')}` : '', voiceCost(p, voice.provider)].filter(Boolean).join(' · ');
  return (
    <>
      {note && !finalFresh ? <span className="min-w-0 text-right text-[13px] leading-snug text-subtle">{note}</span> : null}
      {drawFirst ? (
        <Button variant={main} className="shrink-0 whitespace-nowrap" icon={Images} busy={draw.isPending} disabled={Boolean(blocked)} title={blocked ?? undefined} onClick={() => draw.mutate()}>
          {missing === 1 ? 'Gerar 1 imagem' : `Gerar ${missing} imagens`}
        </Button>
      ) : finalFresh ? (
        <>
          <Button variant="ghost" className="shrink-0 whitespace-nowrap" icon={RotateCw} busy={create.isPending} disabled={Boolean(blocked) || noVoice} title={blocked ?? 'Refaz só o que mudou'} onClick={() => void start()}>
            Criar de novo
          </Button>
          <Button variant={main} className="shrink-0 whitespace-nowrap" icon={Film} onClick={() => goTo?.('output')}>
            Ver o vídeo
          </Button>
        </>
      ) : (
        <Button variant={main} className="shrink-0 whitespace-nowrap" icon={Film} busy={create.isPending} disabled={Boolean(blocked) || noVoice || !images.data || !p} title={blocked ?? undefined} onClick={() => void start()}>
          {detail.outputs.final ? 'Criar o vídeo de novo' : 'Criar vídeo'}
        </Button>
      )}
      {noVoice && !finalFresh ? (
        <p className="flex basis-full items-start justify-end gap-1.5 text-right text-[13px] text-amber-200">
          <TriangleAlert size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
          Nenhuma voz está disponível agora (cota do dia ou chave). Troque a voz ou espere a cota voltar.
        </p>
      ) : null}
      {blocked && !busy && !starting && !creating ? <p className="basis-full text-right text-[13px] text-amber-200">{blocked}</p> : null}
      <ErrorBox
        className="basis-full"
        error={error ?? images.error ?? plan.error}
        title={create.error ? 'Não foi possível criar o vídeo' : draw.error ? 'Não foi possível gerar as imagens' : 'Não foi possível calcular o que falta'}
        onClose={
          error
            ? () => {
                create.reset();
                draw.reset();
              }
            : undefined
        }
        onRetry={error ? undefined : () => void Promise.all([images.refetch(), plan.refetch()])}
      />
    </>
  );
};
