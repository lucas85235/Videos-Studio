import {
  AudioLines,
  Check,
  Download,
  Film,
  LayoutGrid,
  RotateCw,
  Upload,
} from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import React, { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, fileUrl, JOB_LABELS, type ProjectDetail } from "../../api";
import { langLabel } from "../../labels";
import { useAdvanced } from "../../shell/advanced";
import { MoreOptions } from "../../shell/MoreOptions";
import {
  Button,
  buttonClass,
  Empty,
  ErrorBox,
  formatSeconds,
  Section,
  SpeedButtons,
  useConfirm,
} from "../../ui";
import { awaitingScenes, formatDuration, isBlocking, isFinalStale, nextStep } from "./core/model";
import { usePreviewPlan } from "./core/usePreviewPlan";
import { FinalVoiceSummary, useVoiceGuard } from "./delivery/AudioPanels";
import { AffiliateLinks } from "./delivery/AffiliateLinks";
import { ShortsFromLong } from "./delivery/ShortsFromLong";
import { PreflightPanel } from "./delivery/PreflightPanel";
import { PreflightBadge } from "./delivery/preflight/state";
import { ThumbVariants } from "./delivery/ThumbVariants";
import { VideoCoverNotice } from "./package/CoverNotice";
import { MultiTrackPanel } from "./delivery/MultiTrackPanel";
import { tabOwnsAction } from "./core/NextStep";
import {
  discardMetaDraft,
  MetadataSection,
  useUnsavedMeta,
} from "./delivery/MetadataSection";
import {
  BufferCard,
  ChannelSlotsRow,
  ManualPackageCard,
  NoveltyCheck,
  type PickedSlot,
  PublicationsList,
  useYouTubeStatus,
  YouTubeCard,
} from "./delivery/publishing";
import { InstagramCard } from "./delivery/instagram";
import {
  artifactsToken,
  BuildSummary,
  buildToken,
  finalJobKinds,
  findActiveJob,
  humanizeWarning,
  JobProgress,
  LangSwitcher,
  Notice,
  useDeliveryLang,
  withBust,
} from "./delivery/shared";
import type { TabNavigation } from "./types";
import { approveKey, useApproving, useStartJob } from "../ProjectPage";

// Um vídeo novo volta para 1x ao carregar; `defaultPlaybackRate` mantém a escolha.
const applyRate = (video: HTMLVideoElement, rate: number) => {
  video.defaultPlaybackRate = rate;
  video.playbackRate = rate;
};

const STEP_IDS = {
  video: "saida-video",
  meta: "saida-metadados",
  publish: "saida-publicar",
} as const;

/** Rola até o passo e leva o foco junto (quem usa teclado continua dali). */
const scrollToStep = (id: string) => {
  const el = document.getElementById(id);
  if (!el) return;
  el.scrollIntoView({ behavior: "smooth", block: "start" });
  el.focus({ preventScroll: true });
};

const DONE_PUBLICATION = new Set(["uploaded", "scheduled", "published"]);

const metaLangsOf = (payload: Record<string, unknown> | undefined) =>
  Array.isArray(payload?.langs) ? (payload.langs as string[]) : null;

export const OutputTab: React.FC<
  { detail: ProjectDetail; busy: boolean } & TabNavigation
> = ({ detail, busy, goTo }) => {
  const { doc } = detail;
  const advanced = useAdvanced();
  const startJob = useStartJob(doc.id);
  const client = useQueryClient();
  const confirm = useConfirm();
  const [lang, setLang] = useDeliveryLang(doc);
  const final = detail.outputs.final;
  const entry = final?.langs?.[lang];
  const meta = doc.metadata[lang];
  const ytStatus = useYouTubeStatus(doc.id);
  const videoRef = useRef<HTMLVideoElement>(null);
  const [rate, setRate] = useState(1);
  const [pickedSlot, setPickedSlot] = useState<PickedSlot>(null);
  const unsavedMeta = useUnsavedMeta(detail);
  const metaDirty = unsavedMeta(lang);
  // Uma ação, um primário: a faixa "Próximo passo" omite o botão dela nesta aba (publicar, criar o vídeo), então o
  // primário é local. Quando a faixa mostra o primário dela (aprovar o roteiro…), a aba não repete o destaque.
  const { action } = nextStep(detail);
  const bannerPrimary =
    !tabOwnsAction(action, "output") &&
    action.kind !== "job" &&
    action.kind !== "done";

  // O MP4 e a capa têm caminho fixo: o manifesto de artefatos do render força o navegador a buscar o novo
  // (só muda quando o conteúdo muda: um piloto automático que não renderizou não remonta o vídeo).
  const finalKinds = finalJobKinds(detail);
  const token = artifactsToken(final, detail.jobs, finalKinds);
  const videoUrl = entry?.video ? withBust(fileUrl(entry.video), token) : "";
  const thumbUrl = entry?.thumbnail
    ? withBust(fileUrl(entry.thumbnail), token)
    : "";
  // O rascunho também regrava legendas.srt no mesmo caminho: o token do .srt inclui os jobs dele.
  const srtToken = buildToken(final, detail.jobs, [
    "render",
    "autopilot",
    "preview",
  ]);
  const srtUrl = entry?.srt ? withBust(fileUrl(entry.srt), srtToken) : "";

  // Capítulos para a descrição: do vídeo final, ou do rascunho como reserva.
  const chapterSource = (l: string) =>
    final?.langs?.[l] ?? detail.outputs.preview?.langs?.[l];
  const chaptersFor = (l: string) =>
    chapterSource(l)?.chapters?.map(
      (c) => `${formatSeconds(c.start)} ${c.title}`,
    ) ?? [];

  /** Gera título e descrição de um idioma, confirmando antes de substituir texto salvo ou edições. */
  const generateMeta = async (l: string) => {
    const dirty = unsavedMeta(l);
    if (doc.metadata[l] || dirty) {
      const where = doc.languages.length > 1 ? ` em ${langLabel(l)}` : "";
      const ok = await confirm({
        title: `Gerar título e descrição${where} de novo?`,
        description: dirty
          ? "O texto atual e as suas edições não salvas serão substituídos pelo que a IA gerar."
          : "O título, a descrição e as tags atuais serão substituídos. A versão anterior fica no histórico de versões.",
        confirmLabel: dirty ? "Descartar edições e gerar" : "Gerar de novo",
        tone: dirty ? "danger" : "primary",
      });
      if (!ok) return;
    }
    discardMetaDraft(doc.id, l);
    startJob.mutate({
      kind: "metadata",
      payload: { langs: [l], chapters: chaptersFor(l) },
    });
  };

  const startKind = startJob.isPending ? startJob.variables?.kind : undefined;
  const lastKind = startJob.variables?.kind;
  const renderJob = findActiveJob(detail, finalKinds);
  const anyMetadataJob = findActiveJob(detail, ["metadata"]);
  // Job de metadados deste idioma (sem lista de idiomas, vale para todos).
  const metadataJob = findActiveJob(detail, ["metadata"], (j) => {
    const langs = metaLangsOf(j.payload);
    return !langs || langs.includes(lang);
  });
  const pendingMetaLang =
    startKind === "metadata"
      ? metaLangsOf(startJob.variables?.payload)?.[0]
      : undefined;
  const generatingLangs = [
    ...(pendingMetaLang ? [pendingMetaLang] : []),
    ...(anyMetadataJob
      ? (metaLangsOf(anyMetadataJob.payload) ?? doc.languages)
      : []),
  ];
  const metaBusy = Boolean(pendingMetaLang) || Boolean(anyMetadataJob);
  const blocking = detail.jobs.find((j) => isBlocking(j) && j !== metadataJob);
  const generateBlock = !doc.segments.length
    ? "Escreva o roteiro antes de gerar o título e a descrição."
    : metadataJob
      ? null
      : blocking
        ? `Aguarde: ${JOB_LABELS[blocking.kind] ?? "uma tarefa"} em andamento.`
        : null;

  const previewOnly = final?.preview_only_providers ?? [];
  // Os avisos de novidade aparecem na conferência ao vivo (NoveltyCheck) e o da capa lisa no topo, com o botão
  // (VideoCoverNotice): não repetidos aqui.
  const finalWarnings = (final?.warnings ?? [])
    .filter((w) => !w.startsWith("Novidade:") && !w.startsWith("A capa saiu sem imagem"))
    .map((w) => humanizeWarning(w, doc));
  // Modo B: este idioma é só a faixa de áudio do vídeo do idioma principal (não tem MP4 próprio, e está pronto).
  const dubOf = entry?.dub_of && !entry.video ? entry.dub_of : null;
  const rendered = Boolean(entry?.video) || Boolean(dubOf);
  const finalStale = rendered && isFinalStale(detail);

  // Atalhos para as seções (a trilha de etapas fica só na faixa "Próximo passo").
  const videoDone = rendered && !finalStale;
  const metaDone = Boolean(meta?.title) && !metaDirty;
  const publishDone = detail.publications.some(
    (p) => p.language === lang && DONE_PUBLICATION.has(p.status),
  );
  const doneFlags = [videoDone, metaDone, publishDone];
  const firstTodo = doneFlags.findIndex((d) => !d);
  const sections = [
    {
      id: STEP_IDS.video,
      label: finalStale ? "Vídeo final (desatualizado)" : "Vídeo final",
      done: videoDone,
    },
    {
      id: STEP_IDS.meta,
      label: metaDirty ? "Título e descrição (não salvo)" : "Título e descrição",
      done: metaDone,
    },
    { id: STEP_IDS.publish, label: "Publicar", done: publishDone },
  ];

  // Imagem por gerar ou cenas por conferir: o caminho é a aba Cenas (a voz só é gasta com o que o usuário já viu).
  const plan = usePreviewPlan(detail, doc.scenes.length > 0);
  const missing = plan.data?.images_missing.length ?? 0;
  const review = awaitingScenes(detail) || missing > 0;
  const create = useMutation({
    mutationKey: approveKey(doc.id, "video"),
    mutationFn: () =>
      api.post(`/api/projects/${doc.id}/approve`, {
        stage: "video",
        continue_pipeline: true,
      }),
    // Espera o refetch: até o job aparecer, o botão continua ocupado (um 2º clique faria um 2º vídeo).
    onSuccess: () =>
      client.invalidateQueries({ queryKey: ["project", doc.id] }),
  });
  const creating = useApproving(doc.id, "video");
  const { ask, noVoice } = useVoiceGuard(detail, lang);
  const renderDisabled = busy || creating || noVoice || !doc.scenes.length;
  // Primário só quando está liberado e a faixa não mostra o primário dela.
  const renderEmphasis =
    !renderDisabled && (finalStale || !rendered) && !bannerPrimary;
  const renderButton = () =>
    review && (finalStale || !rendered) ? (
      <Button
        variant={renderEmphasis ? "primary" : "secondary"}
        icon={LayoutGrid}
        onClick={() => goTo?.("scenes")}
      >
        Conferir as cenas
      </Button>
    ) : (
      <Button
        variant={renderEmphasis ? "primary" : "secondary"}
        icon={rendered ? RotateCw : Film}
        disabled={renderDisabled}
        busy={create.isPending}
        title={busy ? "Aguarde a tarefa em andamento terminar." : undefined}
        onClick={() => void ask().then((ok) => ok && create.mutate())}
      >
        {rendered ? "Criar de novo" : "Criar vídeo"}
      </Button>
    );

  const scenesState = review ? (
    <span>
      {missing
        ? `${missing === 1 ? "Falta 1 imagem" : `Faltam ${missing} imagens`} de IA: gere e confira na aba Cenas.`
        : "Confira as cenas antes de criar o vídeo."}
    </span>
  ) : (
    <span>As cenas estão prontas.</span>
  );

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <nav aria-label="Seções desta aba">
          <ul className="flex flex-wrap items-center gap-x-1 gap-y-1">
            {sections.map((sec) => (
              <li key={sec.id}>
                <button
                  type="button"
                  onClick={() => scrollToStep(sec.id)}
                  className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[13px] text-muted hover:bg-raised hover:text-fg"
                >
                  {sec.done ? (
                    <Check
                      size={14}
                      strokeWidth={2.5}
                      aria-hidden="true"
                      className="text-emerald-300"
                    />
                  ) : null}
                  {sec.label}
                  {sec.done ? <span className="sr-only"> (concluído)</span> : null}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <LangSwitcher
          languages={doc.languages}
          value={lang}
          onChange={setLang}
          ready={(l) => Boolean(final?.langs?.[l]?.video || final?.langs?.[l]?.dub_of)}
          readyLabel="vídeo pronto"
        />
      </div>

      <ErrorBox
        error={create.error}
        title="Não foi possível criar o vídeo"
        onClose={() => create.reset()}
      />

      <div className="grid grid-cols-1 items-start gap-6 @5xl:grid-cols-[minmax(0,1fr)_400px]">
        {/* 1. Vídeo final */}
        <div id={STEP_IDS.video} tabIndex={-1} className="focus:outline-none">
          <Section
            icon={Film}
            title="Vídeo final"
            description={
              entry?.video
                ? `${formatDuration(entry.duration)}${doc.languages.length > 1 ? ` · ${langLabel(lang)}` : ""} · Criar de novo só grava o que mudou.`
                : "Grava a narração com a voz escolhida e monta o MP4 com as cenas que você conferiu."
            }
            actions={rendered && !finalStale ? renderButton() : undefined}
          >
            {renderJob ? null : (
              <FinalVoiceSummary detail={detail} busy={busy} lang={lang} />
            )}
            {finalStale && !renderJob ? (
              <Notice
                tone="warn"
                title="O vídeo mudou depois deste arquivo"
                actions={renderButton()}
              >
                Voz, cenas ou edições mudaram depois que ele foi criado. Crie
                de novo para publicar com as mudanças.
              </Notice>
            ) : null}
            {previewOnly.length ? (
              <Notice
                tone="warn"
                title="Este vídeo usou voz ou imagens de teste"
                actions={
                  <Link
                    to="/configuracoes"
                    className={buttonClass({ size: "sm" })}
                  >
                    Configurar provedores
                  </Link>
                }
              >
                Serve para conferir, não para um canal monetizado: no YouTube só
                dá para enviar como privado. Configure provedores comerciais e
                crie o vídeo de novo.
              </Notice>
            ) : null}
            {entry?.dub_of ? null : (
              <VideoCoverNotice projectId={doc.id} lang={lang} disabled={busy} />
            )}

            {renderJob && !advanced ? (
              // No simples o andamento (com o Cancelar) está na faixa do topo: não repete aqui.
              <p className="text-[13px] text-muted">
                {entry?.video
                  ? "O vídeo abaixo é a versão anterior. O novo aparece aqui quando ficar pronto."
                  : "O vídeo aparece aqui quando ficar pronto. Você pode sair desta página."}
              </p>
            ) : renderJob ? (
              <Notice tone="info" icon={RotateCw}>
                <JobProgress
                  job={renderJob}
                  title={
                    renderJob.kind === "render" ||
                    renderJob.payload?.finish === true
                      ? "Criando o vídeo"
                      : undefined
                  }
                />
                {entry?.video ? (
                  <div className="mt-1.5">
                    O vídeo abaixo é a versão anterior.
                  </div>
                ) : null}
              </Notice>
            ) : null}

            {entry && dubOf ? (
              <Notice tone="info" icon={AudioLines} title={`Faixa de áudio do vídeo em ${langLabel(dubOf)}`}>
                <p>
                  Com as faixas no mesmo vídeo, {langLabel(lang)} não tem vídeo próprio: a faixa abaixo vai no
                  YouTube Studio (veja Idiomas no YouTube, mais abaixo).
                </p>
                <audio controls preload="none" src={withBust(fileUrl(entry.mix), token)} className="mt-2 w-full" />
              </Notice>
            ) : null}
            {entry?.video ? (
              <>
                <video
                  ref={videoRef}
                  key={token}
                  src={videoUrl}
                  poster={thumbUrl || undefined}
                  controls
                  preload="metadata"
                  onLoadedMetadata={(e) => applyRate(e.currentTarget, rate)}
                  className="max-h-[70vh] w-full rounded-lg bg-black"
                />
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <SpeedButtons
                    value={rate}
                    onChange={(r) => {
                      setRate(r);
                      if (videoRef.current) applyRate(videoRef.current, r);
                    }}
                  />
                  <div
                    role="group"
                    aria-label="Baixar arquivos"
                    className="flex flex-wrap items-center gap-1"
                  >
                    <a
                      className={buttonClass({ variant: "ghost", size: "sm" })}
                      href={videoUrl}
                      download
                    >
                      <Download size={14} aria-hidden="true" />
                      MP4
                    </a>
                    {srtUrl ? (
                      <a
                        className={buttonClass({
                          variant: "ghost",
                          size: "sm",
                        })}
                        href={srtUrl}
                        download
                      >
                        <Download size={14} aria-hidden="true" />
                        Legendas (.srt)
                      </a>
                    ) : null}
                    {thumbUrl ? (
                      <a
                        className={buttonClass({
                          variant: "ghost",
                          size: "sm",
                        })}
                        href={thumbUrl}
                        download
                      >
                        <Download size={14} aria-hidden="true" />
                        Capa
                      </a>
                    ) : null}
                  </div>
                </div>
                <div className="flex flex-wrap items-start gap-3">
                  {thumbUrl ? (
                    <img
                      src={thumbUrl}
                      alt="Capa do vídeo"
                      className="aspect-video w-40 rounded-md border border-line object-cover"
                    />
                  ) : null}
                  {final ? (
                    <BuildSummary build={final} className="min-w-0 flex-1" />
                  ) : null}
                </div>
              </>
            ) : renderJob || entry?.dub_of ? null : (
              <Empty
                icon={Film}
                title="O vídeo ainda não foi criado"
                action={
                  <>
                    {renderButton()}
                    {goTo && !review && doc.scenes.length ? (
                      <Button
                        variant="ghost"
                        icon={LayoutGrid}
                        onClick={() => goTo("scenes")}
                      >
                        Ver as cenas
                      </Button>
                    ) : null}
                  </>
                }
              >
                <div className="flex flex-wrap items-center justify-center gap-1.5">
                  {doc.scenes.length ? scenesState : "Crie as cenas primeiro."}
                </div>
              </Empty>
            )}
            {/* As miniaturas do A/B aparecem também antes do render: com pacote, saem dos candidatos aprovados. */}
            {entry?.dub_of ? null : (
              <ThumbVariants
                detail={detail}
                lang={lang}
                onEditPackage={goTo ? () => goTo("package") : undefined}
              />
            )}
          </Section>
        </div>

        {/* 2. Título e descrição */}
        <div id={STEP_IDS.meta} tabIndex={-1} className="focus:outline-none">
          <MetadataSection
            detail={detail}
            lang={lang}
            hasChapterSource={Boolean(chapterSource(lang))}
            onGenerate={() => generateMeta(lang)}
            generating={pendingMetaLang === lang}
            generateError={lastKind === "metadata" ? startJob.error : null}
            onCloseGenerateError={() => startJob.reset()}
            generateBlock={
              generateBlock ??
              (metaBusy && !metadataJob
                ? "Aguarde a geração do outro idioma terminar."
                : null)
            }
            metadataJob={metadataJob}
            emphasis={firstTodo === 1 && !bannerPrimary}
            onEditPackage={goTo ? () => goTo("package") : undefined}
          />
          {advanced ? <AffiliateLinks detail={detail} lang={lang} /> : null}
        </div>
      </div>

      {advanced ? (
        <>
          <PreflightPanel detail={detail} lang={lang} />
          <MultiTrackPanel detail={detail} busy={busy} />
        </>
      ) : null}

      {/* 3. Publicar */}
      <div id={STEP_IDS.publish} tabIndex={-1} className="focus:outline-none">
        <Section
          icon={Upload}
          title="Publicar"
          actions={
            entry?.video ? <PreflightBadge detail={detail} lang={lang} /> : undefined
          }
          description={
            doc.languages.length > 1
              ? `Versão em ${langLabel(lang)}`
              : undefined
          }
        >
          {finalWarnings.length && advanced ? (
            <Notice
              tone="warn"
              title={`Avisos do vídeo (${finalWarnings.length})`}
              actions={
                goTo ? (
                  <Button
                    size="sm"
                    icon={LayoutGrid}
                    onClick={() => goTo("scenes")}
                  >
                    Conferir nas cenas
                  </Button>
                ) : undefined
              }
            >
              <ul className="flex flex-col gap-1">
                {finalWarnings.map((w) => (
                  <li key={w.raw}>
                    <span className="text-fg">{w.title}</span>
                    {w.detail ? ` ${w.detail}` : ""}
                  </li>
                ))}
              </ul>
            </Notice>
          ) : null}
          {entry?.video && advanced ? (
            <NoveltyCheck projectId={detail.project.id} channelId={doc.channel_id} />
          ) : null}
          {entry?.video ? (
            <ChannelSlotsRow
              channelId={doc.channel_id}
              onPick={(value) =>
                setPickedSlot((prev) => ({ value, n: (prev?.n ?? 0) + 1 }))
              }
            />
          ) : null}
          {dubOf ? (
            <Notice
              tone="info"
              icon={AudioLines}
              title={`Esta faixa vai junto com o vídeo em ${langLabel(dubOf)}`}
              actions={
                <Button size="sm" onClick={() => setLang(dubOf)}>
                  Ir para {langLabel(dubOf)}
                </Button>
              }
            >
              Publique o idioma principal ({langLabel(dubOf)}) e envie a faixa
              de {langLabel(lang)} pelo pacote do Studio (Idiomas no YouTube,
              acima). Título, descrição e legendas deste idioma vão junto ao
              publicar o vídeo principal pelo app.
            </Notice>
          ) : (
          <div className="grid items-start gap-4 @4xl:grid-cols-2">
            <YouTubeCard
              detail={detail}
              lang={lang}
              entry={entry}
              previewOnly={previewOnly}
              busy={busy}
              onGenerateMeta={generateMeta}
              generatingLangs={generatingLangs}
              metaBusy={metaBusy}
              unsavedMeta={metaDirty}
              finalStale={finalStale}
              emphasis={
                firstTodo === 2 &&
                !bannerPrimary &&
                Boolean(ytStatus.data?.client_configured)
              }
              pickedSlot={pickedSlot}
            />
            <ManualPackageCard
              detail={detail}
              lang={lang}
              hasVideo={Boolean(entry?.video)}
              previewOnly={previewOnly}
              primary={
                firstTodo === 2 &&
                !bannerPrimary &&
                Boolean(ytStatus.data) &&
                !ytStatus.data?.client_configured
              }
              unsavedMeta={metaDirty}
              finalStale={finalStale}
              pickedSlot={pickedSlot}
            />
            <BufferCard
              detail={detail}
              lang={lang}
              hasVideo={Boolean(entry?.video)}
              previewOnly={previewOnly}
              busy={busy}
              unsavedMeta={metaDirty}
              finalStale={finalStale}
              pickedSlot={pickedSlot}
              duration={entry?.duration}
            />
            <InstagramCard
              detail={detail}
              lang={lang}
              entry={entry}
              previewOnly={previewOnly}
              busy={busy}
              unsavedMeta={metaDirty}
              finalStale={finalStale}
            />
          </div>
          )}
          <PublicationsList detail={detail} lang={lang} />
        </Section>
      </div>

      {/* Shorts cortados deste vídeo longo */}
      {advanced ? <ShortsFromLong detail={detail} /> : null}

      {advanced ? null : (
        <MoreOptions label="Mais opções (conferências antes de publicar, idiomas, links de afiliado, cortes em Shorts)">
          <PreflightPanel detail={detail} lang={lang} />
          <MultiTrackPanel detail={detail} busy={busy} />
          <AffiliateLinks detail={detail} lang={lang} />
          {entry?.video ? (
            <NoveltyCheck projectId={detail.project.id} channelId={doc.channel_id} />
          ) : null}
          <ShortsFromLong detail={detail} />
        </MoreOptions>
      )}
    </div>
  );
};
