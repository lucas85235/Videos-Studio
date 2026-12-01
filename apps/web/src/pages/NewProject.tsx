import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { History, Palette, Plus, Wand2, X } from 'lucide-react';
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { api, ApiError, type Channel, DEFAULT_STYLE_ID, type StyleItem, type VoiceChoice } from '../api';
import { Button, ErrorBox, Field, IconButton, Page, PageHeader, Skeleton, Textarea, useConfirm, useToast } from '../ui';
import { ChannelField } from './novo/ChannelField';
import { DEFAULT_PRIMARY, type Draft, readDraft, removeDraft, savedWhen, TITLE_MAX, type Touched, usesExtraOptions, writeDraft } from './novo/draft';
import { ExtraOptions } from './novo/ExtraOptions';
import { FormatField } from './novo/FormatField';
import { NewTabLink } from './novo/parts';
import { channelStyle, findStyle, type FormatMemory, formatOf, onlyByHand, rememberStyle, suggestStyle, type VideoFormat } from './novo/styleChoice';
import { StyleField } from './novo/StyleField';
import type { ProjectListItem } from './projects/meta';

const TOPIC_ID = 'novo-projeto-tema';
const BLOCKER_ID = 'novo-projeto-bloqueio';
const OUTCOME_ID = 'novo-projeto-resultado';
const UNTOUCHED: Touched = { style: false, langs: false, format: false };

const focusTopic = () => document.getElementById(TOPIC_ID)?.focus();

/** O campo aceita várias linhas, mas o tema do projeto é uma linha só (o projeto o edita num campo de uma linha). */
const oneLine = (text: string) => (/[\r\n]/.test(text) ? text.trim().replace(/\s*[\r\n]+\s*/g, ' ') : text);
const firstLine = (text: string) => text.trim().split(/[\r\n]/, 1)[0].trim();

const listOf = new Intl.ListFormat('pt-BR', { type: 'conjunction' });

/** O servidor recusou um campo que fica em "Mais opções" (422: uma linha "campo: mensagem" por problema; o número é a posição do idioma na lista). */
const errorInExtraOptions = (error: unknown) =>
  error instanceof ApiError && error.status === 422 && /^(title|brief|languages|\d+|voice|provider|autopilot|seed_candidate):/m.test(error.message);

/* ------------------------------------------------------------------ */
/* Canal: o que ele preencheu, para poder desfazer                     */
/* ------------------------------------------------------------------ */

type ChannelApplied = {
  channelName: string;
  /** Estilo que estava antes de o canal trocar (só se o canal trocou e o usuário não mexeu depois). */
  prevStyle?: string;
  /** Idiomas que estavam antes de o canal trocar. */
  prevLangs?: { primary: string; extras: string[] };
};

/** Estado da navegação vindo de "Novo projeto a partir desta referência": o estilo feito dela já escolhido. */
export type NewProjectState = { fromReference?: { styleId: string; styleName: string; title: string } };

const isRefState = (v: unknown): v is Required<NewProjectState> => {
  if (!v || typeof v !== 'object') return false;
  const ref = (v as NewProjectState).fromReference;
  return Boolean(ref) && typeof ref?.styleId === 'string' && typeof ref.styleName === 'string' && typeof ref.title === 'string';
};

export const NewProjectPage: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const [fromReference] = useState(() => (isRefState(location.state) ? location.state.fromReference : null));
  const client = useQueryClient();
  const { toast } = useToast();
  const confirm = useConfirm();
  const styles = useQuery({ queryKey: ['styles'], queryFn: () => api.get<StyleItem[]>('/api/styles') });
  const channels = useQuery({ queryKey: ['channels'], queryFn: () => api.get<Channel[]>('/api/channels') });
  // A mesma consulta da barra lateral (cache compartilhado): diz que estilo o canal usou por último em cada formato.
  const projects = useQuery({ queryKey: ['projects'], queryFn: () => api.get<ProjectListItem[]>('/api/projects') });

  const [draft] = useState(readDraft);
  const [restoredAt, setRestoredAt] = useState<string | null>(draft?.savedAt ?? null);

  const [title, setTitle] = useState(draft?.title ?? '');
  const [topic, setTopic] = useState(draft?.topic ?? '');
  const [topicTouched, setTopicTouched] = useState(false);
  const topicTyped = useRef(false);
  const [brief, setBrief] = useState(draft?.brief ?? '');
  const [styleId, setStyleId] = useState(fromReference?.styleId ?? draft?.styleId ?? DEFAULT_STYLE_ID);
  const [channelId, setChannelId] = useState(draft?.channelId ?? '');
  const [primary, setPrimary] = useState(draft?.primary ?? DEFAULT_PRIMARY);
  const [extras, setExtras] = useState<string[]>(draft?.extras ?? []);
  const [autopilot, setAutopilot] = useState(draft?.autopilot ?? true);
  const [voice, setVoice] = useState<VoiceChoice | null>(fromReference && fromReference.styleId !== draft?.styleId ? null : (draft?.voice ?? null));
  // A voz atual veio da voz final padrão do canal (não foi escolhida à mão): trocar de canal pode trocá-la.
  const [voiceFromChannel, setVoiceFromChannel] = useState(draft?.voiceFromChannel ?? false);
  const pickVoice = (v: VoiceChoice | null) => {
    setVoice(v);
    setVoiceFromChannel(false);
  };
  // O que o usuário já escolheu à mão não é sobrescrito pelo canal.
  const [touched, setTouched] = useState<Touched>(() => {
    const base = draft?.touched ?? UNTOUCHED;
    // O estilo feito da referência foi escolhido de propósito: o padrão do canal não o troca.
    return fromReference ? { ...base, style: true } : base;
  });
  // O que estava escolhido no outro formato: ir e voltar entre curto e longo não perde nada.
  const [formats, setFormats] = useState<FormatMemory>(draft?.formats ?? {});
  const [applied, setApplied] = useState<ChannelApplied | null>(null);
  const [channelNote, setChannelNote] = useState<string | null>(null);
  const [moreOpen, setMoreOpen] = useState(draft ? usesExtraOptions(draft) : false);

  const langs = useMemo(() => [primary, ...extras.filter((c) => c !== primary)], [primary, extras]);
  const styleList = useMemo(() => styles.data ?? [], [styles.data]);
  const projectList = projects.data ?? [];
  // Se o estilo guardado não existe (padrão ausente nesta instalação, ou apagado em outra aba), vale o primeiro da lista.
  const style = useMemo(() => findStyle(styleList, styleId) ?? styleList[0], [styleList, styleId]);
  const effectiveStyleId = style?.style.id ?? styleId;
  // O formato é o do estilo: não existe um sem o outro.
  const format = formatOf(style);
  const available = useMemo(() => (['short', 'long'] as const).filter((f) => styleList.some((s) => formatOf(s) === f)), [styleList]);
  // A voz escolhida vale só para o estilo em que foi escolhida (cada estilo tem sua cadeia de provedores).
  const chosenVoice = effectiveStyleId === styleId ? voice : null;
  const channel = channels.data?.find((c) => c.id === channelId);
  // Canal do rascunho apagado enquanto isso: o vídeo fica sem canal.
  const effectiveChannelId = channels.data && !channel ? '' : channelId;

  const create = useMutation({
    mutationFn: () => {
      const base = title.trim() || firstLine(topic);
      const finalTitle = base.length > TITLE_MAX ? `${base.slice(0, TITLE_MAX - 1).trimEnd()}…` : base || 'Novo vídeo';
      return api.post<{ project: { id: string } }>('/api/projects', {
        title: finalTitle,
        topic: oneLine(topic),
        brief,
        style_id: effectiveStyleId,
        channel_id: effectiveChannelId || null,
        languages: langs,
        autopilot,
        voice: chosenVoice,
        // O título digitado vira o 1º candidato do pacote (o tema sozinho, não).
        seed_candidate: Boolean(title.trim()),
      });
    },
    onSuccess: (data) => {
      removeDraft();
      if (format) rememberStyle(format, effectiveStyleId);
      client.invalidateQueries({ queryKey: ['projects'] });
      toast({
        tone: 'good',
        title: 'Projeto criado',
        description: autopilot ? 'O roteiro está sendo escrito. Ele para e espera sua aprovação.' : undefined,
      });
      navigate(`/projetos/${data.project.id}`);
    },
    onError: (error) => {
      if (errorInExtraOptions(error)) setMoreOpen(true);
    },
  });

  const dirty = Boolean(topic.trim() || brief.trim() || title.trim());

  // Rascunho: grava a cada mudança enquanto há texto; some quando o formulário fica vazio ou o projeto é criado.
  useEffect(() => {
    if (create.isSuccess) return;
    if (!dirty) {
      removeDraft();
      return;
    }
    const value: Draft = {
      title,
      topic,
      brief,
      styleId,
      channelId,
      primary,
      extras,
      autopilot,
      voice,
      voiceFromChannel,
      touched,
      formats,
      savedAt: new Date().toISOString(),
    };
    writeDraft(value);
  }, [dirty, create.isSuccess, title, topic, brief, styleId, channelId, primary, extras, autopilot, voice, voiceFromChannel, touched, formats]);

  // Fechar ou recarregar a aba: o rascunho já está salvo, mas o aviso do navegador evita a surpresa.
  useEffect(() => {
    if (!dirty || create.isSuccess) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirty, create.isSuccess]);

  // O campo já abre com o foco (autoFocus); com rascunho, o cursor vai para o fim do texto.
  useEffect(() => {
    const el = document.getElementById(TOPIC_ID);
    if (el instanceof HTMLTextAreaElement) el.setSelectionRange(el.value.length, el.value.length);
  }, []);

  // O erro de criação fica no fluxo da página, logo acima do rodapé: rola até ele para ficar à vista. No próximo quadro,
  // com "Mais opções" já aberta se o erro for lá.
  const createErrorRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!create.error) return;
    const frame = window.requestAnimationFrame(() => createErrorRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
    return () => window.cancelAnimationFrame(frame);
  }, [create.error]);

  const discardDraft = async () => {
    const ok = await confirm({
      title: 'Descartar o rascunho?',
      description: 'O texto e as escolhas deste formulário voltam ao padrão. Não dá para desfazer.',
      confirmLabel: 'Descartar rascunho',
      tone: 'danger',
    });
    if (!ok) return;
    removeDraft();
    setTitle('');
    setTopic('');
    setTopicTouched(false);
    topicTyped.current = false;
    setBrief('');
    setStyleId(DEFAULT_STYLE_ID);
    setChannelId('');
    setPrimary(DEFAULT_PRIMARY);
    setExtras([]);
    setAutopilot(true);
    pickVoice(null);
    setTouched(UNTOUCHED);
    setFormats({});
    setApplied(null);
    setChannelNote(null);
    setMoreOpen(false);
    setRestoredAt(null);
    // No próximo tique: até o diálogo sair da tela, o resto da página está inerte e não recebe o foco.
    window.setTimeout(focusTopic, 0);
  };

  const pickStyle = (id: string) => {
    if (id === effectiveStyleId) return;
    setStyleId(id);
    pickVoice(null);
    setTouched((t) => ({ ...t, style: true }));
    setApplied((a) => (a && a.prevStyle !== undefined ? { ...a, prevStyle: undefined } : a));
    setChannelNote(null);
  };

  const pickPrimary = (code: string) => {
    setPrimary(code);
    setExtras((codes) => codes.filter((c) => c !== code));
    pickVoice(null);
    keepLangs();
  };

  const toggleExtra = (code: string) => {
    setExtras((codes) => (codes.includes(code) ? codes.filter((c) => c !== code) : [...codes, code]));
    keepLangs();
  };

  const keepLangs = () => {
    setTouched((t) => ({ ...t, langs: true }));
    setApplied((a) => (a?.prevLangs ? { ...a, prevLangs: undefined } : a));
    setChannelNote(null);
  };

  /** Voz final padrão do canal: só vale no idioma em que foi escolhida (o primeiro do canal, em Canais). */
  const pickChannelVoice = (c: Channel | undefined, lang: string) => {
    const own = c?.voice_defaults?.final;
    if (own?.provider && own.voice && lang === c?.languages[0]) {
      setVoice({ provider: own.provider, voice: own.voice });
      setVoiceFromChannel(true);
    } else pickVoice(null);
  };

  /** Trocar o formato leva a um estilo dele. O que estava escolhido no outro formato fica guardado para a volta. */
  const pickFormat = (next: VideoFormat) => {
    setChannelNote(null);
    setTouched((t) => ({ ...t, format: true }));
    if (next === format) {
      // Clicou no formato que o canal trouxe: sair do canal passa a desfazer o estilo, mas não o formato.
      const before = findStyle(styleList, applied?.prevStyle);
      if (before && formatOf(before) !== next) setApplied((a) => a && { ...a, prevStyle: suggestStyle(next, styleList)?.style.id });
      return;
    }
    const back = formats[next];
    const kept = findStyle(styleList, back?.styleId);
    // O que foi escolhido à mão volta sempre; o que o app escolheu perde para o estilo do canal de agora.
    const own = back?.byHand && kept ? undefined : channelStyle(channel, next, styleList, projectList);
    const free = kept && kept !== own ? kept : suggestStyle(next, styleList);
    const target = own ?? free;
    if (!format || !target) return;
    setFormats({ ...formats, [format]: { styleId: effectiveStyleId, byHand: touched.style, voice: voiceFromChannel ? null : chosenVoice, lang: primary } });
    setStyleId(target.style.id);
    const same = target === kept ? back : undefined;
    setTouched((t) => ({ ...t, style: same?.byHand ?? false }));
    if (same?.voice && same.lang === primary) pickVoice(same.voice);
    else pickChannelVoice(channel, primary);
    setApplied(channel ? { channelName: channel.name, prevStyle: target === free ? undefined : free?.style.id, prevLangs: applied?.prevLangs } : null);
  };

  /** O que o canal preencheu e que ficou diferente do que estava (a voz dele aparece no resumo de "Mais opções"). */
  const filledByChannel = () => {
    if (!applied) return [];
    const before = applied.prevStyle === undefined ? null : findStyle(styleList, applied.prevStyle);
    return [
      before && formatOf(before) !== format ? 'formato' : '',
      before ? 'estilo' : '',
      applied.prevLangs && [applied.prevLangs.primary, ...applied.prevLangs.extras].join() !== [primary, ...extras].join() ? 'idiomas' : '',
    ].filter(Boolean);
  };

  const pickChannel = (id: string) => {
    setChannelId(id);
    // 1. Desfaz o que o canal anterior preencheu (e que o usuário não mexeu depois).
    const undone = filledByChannel();
    let nextStyle = effectiveStyleId;
    let nextPrimary = primary;
    let nextExtras = extras;
    if (applied?.prevStyle !== undefined) nextStyle = applied.prevStyle;
    if (applied?.prevLangs) {
      nextPrimary = applied.prevLangs.primary;
      nextExtras = applied.prevLangs.extras;
    }

    // 2. Aplica o padrão do novo canal, guardando o que estava antes. O formato vem com o estilo; se o usuário já
    // escolheu o formato, vale o estilo que o canal tem nele.
    const c = channels.data?.find((x) => x.id === id);
    const next: ChannelApplied | null = c ? { channelName: c.name } : null;
    if (c && next) {
      const own = channelStyle(c, touched.format ? format : null, styleList, projectList);
      if (!touched.style && own && own.style.id !== nextStyle) {
        next.prevStyle = nextStyle;
        nextStyle = own.style.id;
      }
      if (!touched.langs && c.languages.length) {
        next.prevLangs = { primary: nextPrimary, extras: nextExtras };
        nextPrimary = c.languages[0];
        nextExtras = c.languages.slice(1).filter((x) => x !== nextPrimary);
      }
    }
    const nextApplied = next && (next.prevStyle !== undefined || next.prevLangs) ? next : null;

    // 3. Voz final: a padrão do canal entra se você não escolheu outra à mão (estilo e idioma iguais mantêm a sua).
    const manualVoice = voice !== null && !voiceFromChannel && nextStyle === effectiveStyleId && nextPrimary === primary;
    if (!manualVoice) pickChannelVoice(c, nextPrimary);
    setStyleId(nextStyle);
    setPrimary(nextPrimary);
    setExtras(nextExtras);
    setFormats(onlyByHand);
    setApplied(nextApplied);
    setChannelNote(!nextApplied && undone.length ? `De volta ao que era: ${listOf.format(undone)}.` : null);
  };

  const filled = filledByChannel();
  const channelHint = applied && filled.length ? `Do canal ${applied.channelName}: ${listOf.format(filled)}.` : channelNote;

  const missingTopic = !topic.trim();
  const blocker = styles.isLoading
    ? 'Carregando os estilos…'
    : styles.error
      ? 'Os estilos não carregaram. Use "Tentar de novo".'
      : !style
        ? 'Nenhum estilo disponível. Crie um em Estilos.'
        : missingTopic
          ? 'Escreva sobre o que é o vídeo.'
          : null;

  return (
    // min-h-full: com a página curta, o rodapé continua no fim da tela.
    <Page width="narrow" className="flex min-h-full flex-col">
      <PageHeader title="Novo vídeo" />

      {fromReference ? (
        <p className="mb-4 flex items-center gap-2 rounded-lg border border-line bg-raised px-3 py-2 text-[13px] text-muted">
          <Palette size={16} aria-hidden="true" className="shrink-0" />
          <span className="min-w-0 truncate" title={fromReference.title}>
            Estilo feito da referência “{fromReference.title}”
          </span>
        </p>
      ) : null}
      {restoredAt ? (
        <div className="mb-4 flex items-center gap-1 rounded-lg border border-sky-400/35 bg-sky-400/10 py-1 pl-3 pr-1 text-[13px] text-sky-200">
          <History size={16} aria-hidden="true" className="mr-1 shrink-0" />
          <span className="min-w-0 flex-1">Rascunho salvo {savedWhen(restoredAt)}</span>
          <Button size="sm" variant="ghost" aria-label="Descartar rascunho" onClick={discardDraft}>
            Descartar
          </Button>
          <IconButton
            size="sm"
            label="Continuar com o rascunho"
            icon={X}
            onClick={() => {
              setRestoredAt(null);
              focusTopic();
            }}
          />
        </div>
      ) : null}

      <div className="flex flex-col gap-5 pb-4 sm:gap-6 sm:pb-6">
        <Field label="Sobre o que é o vídeo?" error={topicTouched && missingTopic ? 'Escreva sobre o que é o vídeo. É o único campo obrigatório.' : null}>
          <Textarea
            id={TOPIC_ID}
            value={topic}
            required
            autoFocus
            rows={3}
            onChange={(e) => {
              topicTyped.current = true;
              setTopic(e.target.value);
            }}
            // O campo abre com o foco: sair dele sem ter escrito nada não é erro (o rodapé já diz o que falta).
            onBlur={() => topicTyped.current && setTopicTouched(true)}
            placeholder="Ex.: Por que Diablo quase foi um jogo por turnos"
            className="field-sizing-content max-h-60 min-h-24 w-full resize-none text-base! sm:min-h-32 [@media(max-height:760px)]:min-h-24"
          />
        </Field>

        <FormatField value={format} available={available} onPick={pickFormat} />

        <ChannelField channels={channels} value={effectiveChannelId} note={channelHint} onPick={pickChannel} />

        {styles.error ? (
          <ErrorBox error={styles.error} title="Não foi possível carregar os estilos" onRetry={() => styles.refetch()} />
        ) : style ? (
          <StyleField styles={styleList} value={style} onPick={pickStyle} />
        ) : styles.isLoading ? (
          <Field label="Estilo">
            <Skeleton className="h-15" />
          </Field>
        ) : (
          <p className="text-sm text-muted">
            Nenhum estilo disponível. <NewTabLink to="/estilos">Ver estilos</NewTabLink>
          </p>
        )}

        <ExtraOptions
          open={moreOpen}
          onToggle={setMoreOpen}
          title={title}
          onTitle={setTitle}
          brief={brief}
          onBrief={setBrief}
          primary={primary}
          onPrimary={pickPrimary}
          extras={extras}
          onToggleExtra={toggleExtra}
          style={style}
          voice={chosenVoice}
          voiceFromChannel={voiceFromChannel}
          onVoice={pickVoice}
          autopilot={autopilot}
          onAutopilot={setAutopilot}
        />
      </div>

      {/* Fora do rodapé fixo: um erro longo não toma a tela. */}
      <div ref={createErrorRef} className={create.error ? 'scroll-mb-20 pb-6' : ''}>
        {create.error ? <ErrorBox error={create.error} title="Não foi possível criar o projeto" onClose={() => create.reset()} /> : null}
      </div>

      {/* No celular o rodapé fica no fim da página (fixo, tomaria boa parte da tela com o teclado aberto).
          Fixo, ele se alinha à coluna do formulário (mesma largura, cantos de cima arredondados), não à caixa da página. */}
      <footer className="bottom-0 z-10 -mx-4 -mb-10 mt-auto border-t border-line bg-panel/95 px-4 py-2.5 backdrop-blur-md sm:sticky sm:mx-0 sm:rounded-t-xl sm:border-x sm:px-5 sm:py-3 sm:shadow-[0_-12px_24px_-12px_rgb(0_0_0/0.5)]">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
          {blocker ? null : (
            <p id={OUTCOME_ID} className="text-[13px] text-muted">
              {autopilot ? 'O app escreve o roteiro e para para você conferir.' : 'Nada é gerado agora: você gera o roteiro dentro do projeto.'}
              {langs.length > 1 ? ` ${langs.length} idiomas gastam mais cota.` : ''}
            </p>
          )}
          {/* Sempre no DOM e anunciado: o botão desabilitado não recebe foco, então o motivo precisa ser lido sozinho. */}
          <p id={BLOCKER_ID} role="status" className={blocker ? 'text-[13px] text-subtle' : 'sr-only'}>
            {blocker && style && missingTopic ? (
              <button
                type="button"
                onClick={() => {
                  setTopicTouched(true);
                  focusTopic();
                }}
                className="rounded-sm underline decoration-line-strong underline-offset-2 hover:text-fg hover:decoration-fg"
              >
                {blocker}
              </button>
            ) : (
              blocker
            )}
          </p>
          <Button
            variant="primary"
            icon={autopilot ? Wand2 : Plus}
            busy={create.isPending}
            disabled={Boolean(blocker)}
            aria-describedby={blocker ? BLOCKER_ID : OUTCOME_ID}
            onClick={() => create.mutate()}
            className="shrink-0"
          >
            Criar vídeo
          </Button>
        </div>
      </footer>
    </Page>
  );
};
