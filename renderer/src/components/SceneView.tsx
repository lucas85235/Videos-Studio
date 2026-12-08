import React from 'react';
import { AbsoluteFill, interpolate, Sequence, useCurrentFrame, useVideoConfig } from 'remotion';
import { sceneImageBox } from '../frame';
import { imageFilter } from '../look';
import type { RenderStyle, SceneKind, SceneTreatment, ShotEasing, ShotFraming, TimelineScene } from '../types';
import { CameraRig, TimeWarp } from './CameraRig';
import { type CaptionReserve, CaptionScrim, Captions, captionCenter, captionHalfHeight, captionTop, SCRIM_ALPHA_TEXT } from './Captions';
import { ChartCard, chartRows } from './ChartCard';
import {
  type CardBand,
  type CardViewProps,
  CompareCard,
  Headline,
  headlineBox,
  headlineRect,
  SourceChip,
  Stamp,
  StatCard,
  stampGeom,
  stampPreferred,
} from './DataCards';
import { EffectsLayer } from './EffectsLayer';
import { EndScreenCard } from './EndScreen';
import { counterRect, FxAnchored, FxLayer } from './fx/FxLayer';
import {
  ANCHORED_FX,
  bandOverlap,
  cameraAt,
  cameraFx,
  cardBackdropOff,
  clearFraming,
  cardDim,
  cutsOf,
  entryFrames,
  fxRects,
  fxSpan,
  type ImageBox,
  inkOnImage,
  isEasing,
  keptFraming,
  placeChip,
  placeCorner,
  placeStamp,
  pRects,
  type Rect,
  rectThroughCamera,
  rectThroughFraming,
  screenFrame,
  screenInnerMax,
  type ShotSlot,
  shotSlots,
  spaceAt,
  STAMP_GAP,
  STAMP_SAFE,
  stampEntryScale,
  stampRect,
  type StampSpot,
  textInScreen,
  type TextLayer,
  textOnScreen,
  timeWeighted,
  captionsWithoutTitle,
} from './fx/math';
import { MapCard, mapItems } from './MapCard';
import { PresenterLayer, presenterRect } from './PresenterLayer';
import { assetUrl, NewsCard } from './RealMedia';
import { ClipLayer } from './ClipLayer';
import { textCardRects } from './TextBoxes';
import { CountCard, DocumentCard, KineticText, QuoteCard, TitleCard } from './TextCards';
import { TransitionIn } from './TransitionIn';
import { ShotStack, shotScene } from './ShotStack';
import { focusXY, isTreatment, sceneScreenVariant, TreatmentLayer, treatmentKeep } from './Treatments';
import { keepOnScreen, keepRect, VisualLayer } from './VisualLayer';

type Props = {
  scene: TimelineScene;
  style: RenderStyle;
  assetBaseUrl: string | null | undefined;
  staticBase?: string | null;
  lang?: string;
};

// Mora em RealMedia.tsx (o cartão de notícia também usa) e continua exportado daqui.
export { assetUrl };

/** Cartão desenhado sobre o fundo, por tipo de cena (image e video não têm). */
const CARD_VIEWS: Partial<Record<SceneKind, React.FC<CardViewProps>>> = {
  title: TitleCard,
  count: CountCard,
  quote: QuoteCard,
  text: KineticText,
  stat: StatCard,
  compare: CompareCard,
  chart: ChartCard,
  map: MapCard,
  endscreen: EndScreenCard,
};

/** Quanto o fundo escurece em cada tipo. */
const DIM: Partial<Record<SceneKind, number>> = { title: 0.55, count: 0.55, quote: 0.55, text: 0.62, stat: 0.6, compare: 0.6, chart: 0.62 };
/** Desfoque do fundo (px a 1080): os cartões ficam sobre a imagem (em geral reaproveitada) desfocada. */
const BLUR: Partial<Record<SceneKind, number>> = { stat: 8, compare: 8, chart: 8, text: 6, title: 4 };
/** Desfoque (px a 1080) e escurecimento mínimo do fundo do cartão quando a imagem de trás tem letras: com 4-8 px a
 * manchete da captura e o texto do slate continuavam legíveis atrás do título ("njRAT + DCRat" sobre a manchete da
 * ESET, "Arquivo pesado" sobre o texto da ESRB). */
const CARD_TEXT_BLUR = 22;
const CARD_TEXT_DIM = 0.7;

/** A imagem da cena (ou a de algum plano dela) tem letras conhecidas (`text_rects`). */
const imageHasText = (scene: TimelineScene, slots: ShotSlot[]) =>
  Boolean(scene.text_rects?.length) || slots.some((s) => !s.shot?.video && Boolean(s.shot?.text_rects?.length));

/** Sem imagem, o cartão de frase (o tipográfico, o título, a citação e a contagem) fica sobre o fundo com textura do
 * estilo, clareado (`VisualLayer` com `solid`; com imagem, ela só escurecida e desfocada). O título "REMOTE PLAY" sem
 * imagem saía no fundo escurecido liso, lido como mais um cartão tipográfico (QA r4 do prj_gq4krrs11w). */
const SOLID_WITHOUT_IMAGE = new Set<SceneKind>(['text', 'title', 'quote', 'count']);
/** Cartão grande no meio da tela (ou o mapa, que ocupa a tela): a legenda desce para baixo dele. */
const CARD_KINDS = new Set<SceneKind>(['title', 'count', 'stat', 'compare', 'chart', 'map']);
/** O próprio cartão mostra as palavras, então não há legenda (no cartão tipográfico com frase própria, `scene.text`,
 * a fala continua na legenda). */
const NO_CAPTIONS = new Set<SceneKind>(['text', 'quote', 'endscreen']);
/** O painel do cartão já mostra a fonte e o carimbo; o cartão entra quando o número é dito (`reveal`). */
const PANEL_KINDS = new Set<SceneKind>(['stat', 'compare', 'chart']);
/** O cartão começa estes quadros antes do número dito: o painel já está entrando quando o impacto bate. */
const REVEAL_LEAD = 3;
/** Cartão de dado sem fundo para ler (só o fundo do estilo): esperar o número deixaria a tela vazia, quadro morto. */
const bareBackdrop = (url: string | null, clipUrl: string | null, scene: TimelineScene) =>
  !url && !clipUrl && !(scene.shots ?? []).some((s) => Boolean(s.src || s.video));
/** Tempo (s) em que o fundo do cartão de dado escurece e desfoca quando o cartão entra depois do corte. */
const BACKDROP_RAMP_S = 0.4;
const CLAMP = { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' } as const;
/** Cartão de notícia: fundo (a própria imagem da notícia) como o dos cartões de dado. */
const NEWS_DIM = 0.6;
const NEWS_BLUR = 8;
/** Cartões que mostram o texto da própria cena em destaque: a fonte solta apoia esse texto. */
const TEXT_KINDS = new Set<SceneKind>(['title', 'count', 'quote', 'text', 'document']);
/** Quadro em que o `SourceChip` aparece (inteiro, no quadro 8) e quando o carimbo entra por padrão. */
const SOURCE_FADE_IN = 8;
const STAMP_DELAY = 6;

// Medidas do `SourceChip` (mesma conta de DataCards), para o cartão de notícia desviar dele.
const sourceChipFont = (width: number, height: number) => Math.max(14, Math.min(width, height) * 0.028);
/** Meia altura em fração da altura da tela (linha 1,2 e respiro de 0,3 em cima e embaixo). */
const sourceChipHalf = (width: number, height: number) => (sourceChipFont(width, height) * 0.9) / height;

const filled = (t: string | undefined) => Boolean(t?.trim());

/** A caixa `r` com o centro horizontal em `x` (sem `x`, como está). */
const shiftRect = (r: Rect, x?: number): Rect => (x === undefined ? r : [x - r[2] / 2, r[1], r[2], r[3]]);

/**
 * Tipo que a cena desenha de fato: número sem valor nem rótulo, comparação com menos de 2 itens, gráfico sem números e
 * mapa sem região (tipo trocado na aba
 * Cenas, sem cartão) viram imagem, ou a fala em destaque quando não há imagem, em vez de um painel vazio.
 */
const effectiveKind = (scene: TimelineScene, hasImage: boolean): SceneKind => {
  const card = scene.card;
  // Gráfico com menos de 2 números vira comparação (que tem a sua própria reserva); mapa sem região conhecida, imagem.
  if (scene.kind === 'chart' && chartRows(scene, 'en').length < 2) return effectiveKind({ ...scene, kind: 'compare' }, hasImage);
  if (scene.kind === 'map' && !mapItems(scene, 'en').length) return hasImage ? 'image' : 'text';
  // Título, citação e contagem sem nada para mostrar desenhariam só o fundo escurecido e desfocado (quadro morto):
  // a cena vira a imagem nítida.
  const empty =
    ((scene.kind === 'title' || scene.kind === 'quote') && !filled(scene.text)) ||
    (scene.kind === 'count' && scene.number == null && !filled(scene.text)) ||
    (scene.kind === 'stat' && !filled(card?.value) && !filled(card?.label) && scene.number == null && !filled(scene.text)) ||
    (scene.kind === 'compare' && (card?.items ?? []).filter((it) => filled(it.label) || filled(it.value)).length < 2);
  if (!empty) return scene.kind;
  return hasImage ? 'image' : 'text';
};

/**
 * O que a fonte solta ("Fonte: X") apoia na tela. 'shown': algo que já está lá no corte (faixa do topo, cartão de
 * notícia, painel do dado ou o texto grande da própria cena); 'stamp': só o carimbo, e a fonte entra junto com ele;
 * null: nada (só a fonte, sobre a imagem), e a fonte sai — sozinha ela parece crédito da imagem.
 */
const sourceSupport = (scene: TimelineScene, kind: SceneKind, hasNews: boolean): 'shown' | 'stamp' | null => {
  const card = scene.card;
  if (filled(card?.headline) || hasNews || PANEL_KINDS.has(kind) || kind === 'map') return 'shown';
  if (TEXT_KINDS.has(kind) && (filled(scene.text) || (kind === 'text' && scene.words.length > 0) || (kind === 'count' && scene.number != null))) {
    return 'shown';
  }
  return filled(card?.stamp) ? 'stamp' : null;
};

const tokens = (text: string) =>
  text
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);

/** Mesmo nome sem caixa, acento nem pontuação ("Rockstar Newswire" = "rockstar newswire"). */
const sameName = (a: string | undefined, b: string) => {
  const left = tokens(a ?? '').join(' ');
  return Boolean(left) && left === tokens(b).join(' ');
};

/** O título só repete a fala da cena ("EM 24 HORAS" sobre a legenda "EM 24 HORAS"): a legenda sai. */
const titleEchoesSpeech = (scene: TimelineScene) => {
  const title = tokens(scene.text);
  const spoken = scene.captions.flatMap((l) => l.words.flatMap((w) => tokens(w.text)));
  if (!title.length || !spoken.length) return false;
  const inTitle = new Set(title);
  const said = new Set(spoken);
  return title.every((t) => said.has(t)) && spoken.filter((t) => inTitle.has(t)).length >= spoken.length * 0.75;
};

type ImageTextContext = {
  kind: SceneKind;
  news: boolean;
  clip: boolean;
  treatment: SceneTreatment | undefined;
  slots: ShotSlot[];
  sceneBox: ImageBox | null;
  zoom: number;
  width: number;
  height: number;
};

/** Caixas de uma cena ou plano levadas para a tela: as letras (`text_rects`) ou só a manchete guardada (`keep`). */
type ImageRects = 'text' | 'keep';
const rectsOf = (item: { text_rects?: number[][]; keep?: number[] } | null | undefined, which: ImageRects): Rect[] =>
  which === 'keep' ? pRects({ rect: item?.keep }) : pRects({ rects: item?.text_rects });

/**
 * Letras da imagem da cena na tela (fração), na cena inteira: `text_rects` da cena e dos planos com imagem própria,
 * pelo recorte, pelo movimento de câmera e pelo enquadramento de cada plano; no tratamento "tela", pela área da
 * imagem dentro da janela/celular. Documento, cartão de notícia (fundo escuro atrás do cartão) e clipe: nada.
 * `which = 'keep'`: só a manchete guardada (`keep`, a da captura ou o maior bloco de letras da imagem), parada (sem o
 * movimento lento): ela é obstáculo DURO para carimbo, faixa, contador e texto que pula (nunca coberta quando há
 * saída).
 */
const imageTextOnScreen = (scene: TimelineScene, ctx: ImageTextContext, which: ImageRects = 'text'): Rect[] => {
  const { kind, slots } = ctx;
  if (kind === 'document' || ctx.news || ctx.clip) return [];
  const own = rectsOf(scene, which);
  const hasShotText = slots.some((s) => s.shot?.src && !s.shot.video && rectsOf(s.shot, which).length);
  if (!own.length && !hasShotText) return [];
  if (!slots.length) return slotTextOnScreen(scene, ctx, null, which, null);
  const out: Rect[] = [];
  const frames = Math.max(1, scene.durationInFrames);
  for (const slot of slots) {
    const share = (slot.to - slot.from) / frames;
    out.push(...timeWeighted(slotTextOnScreen(scene, ctx, slot, which, slot.shot?.framing ?? null), share));
  }
  return out;
};

/**
 * Letras (ou a manchete guardada) de um trecho da cena na tela com o enquadramento `framing` (null: o quadro inteiro,
 * para o reenquadramento do plano medir antes de escolher a janela). `slot` null: a cena sem planos. Plano de vídeo:
 * nada.
 */
const slotTextOnScreen = (scene: TimelineScene, ctx: ImageTextContext, slot: ShotSlot | null, which: ImageRects, framing: ShotFraming | null): Rect[] => {
  const { sceneBox, zoom, width, height } = ctx;
  const shot = slot?.shot;
  if (shot?.video) return [];
  // A manchete vai sem o envelope do movimento (a câmera já a mantém no quadro, `keepTransform`): o envelope a
  // esticava até o topo e nenhuma faixa cabia mais acima dela. Só o enquadramento de cada plano vale.
  const still = which === 'keep';
  const aspect = width / height;
  const motion = shot?.motion || scene.motion;
  if (shot?.src) {
    // Imagem de outra origem: já vem no tamanho do vídeo, com o foco no centro.
    const layer: TextLayer = { rects: rectsOf(shot, which), box: null, framing, motion: still ? 'none' : motion };
    return textOnScreen([layer], zoom, [0.5, 0.5], aspect);
  }
  const own = rectsOf(scene, which);
  if (!own.length) return [];
  const focus = focusXY(scene.focus);
  // Visual da própria cena num trecho: no tratamento "tela" a imagem fica dentro da moldura; senão, com câmera.
  if (ctx.treatment === 'screen') {
    const variant = sceneScreenVariant(scene, width, height);
    const { media } = screenFrame(variant, width, height);
    const smax = still ? 1 : screenInnerMax(scene.motion, zoom, variant === 'feed');
    return textInScreen(own, sceneBox?.aspect ?? aspect, media, focus, smax, width, height)
      .map((r) => rectThroughFraming(r, framing))
      .filter((r): r is Rect => r !== null);
  }
  return textOnScreen([{ rects: own, box: sceneBox, framing, motion: still ? 'none' : motion }], zoom, focus, aspect);
};

/** União (caixa que cobre todas) das caixas `rects`; null sem nenhuma. */
const unionRect = (rects: Rect[]): Rect | null => {
  if (!rects.length) return null;
  const x0 = Math.min(...rects.map((r) => r[0]));
  const y0 = Math.min(...rects.map((r) => r[1]));
  const x1 = Math.max(...rects.map((r) => r[0] + r[2]));
  const y1 = Math.max(...rects.map((r) => r[1] + r[3]));
  return [x0, y0, x1 - x0, y1 - y0];
};

/** Uma cena: fundo com câmera + texturas + cartão + sobreposições + legendas + transição de entrada. */
export const SceneView: React.FC<Props> = ({ scene, style, assetBaseUrl, staticBase, lang = 'pt-BR' }) => {
  const { fps, width, height } = useVideoConfig();
  // Quadro real da cena (fora do TimeWarp): o relógio das anotações presas à imagem.
  const frame = useCurrentFrame();
  // Fundo de cartão preto ou liso demais (`bg_luma`, `bg_detail`): o fundo do estilo no lugar da imagem (nunca preto
  // liso nem mancha cinza atrás do texto).
  // Vídeo de fundo (gameplay, clipe próprio: `scene.bg`): toma o lugar da imagem, do clipe e do fundo liso da cena; o
  // texto, o cartão e a legenda vêm por cima, como sempre.
  const bg = scene.bg;
  const bgUrl = bg ? assetUrl(bg.video, assetBaseUrl) : null;
  const url = bgUrl || cardBackdropOff(scene.bg_luma, scene.bg_detail) ? null : assetUrl(scene.src, assetBaseUrl);
  const layers = bgUrl ? [] : (scene.parallax?.layers ?? []).map((rel) => assetUrl(rel, assetBaseUrl)).filter((u): u is string => Boolean(u));
  // Vídeo IA só na cena-chave (kind video) com clipe pronto; sem ele, a imagem com câmera, como as outras. Clipe REAL
  // da cena (timeline com `prov` de nível real): o build manda o proxy já cortado na entrada em `scene.video` (com
  // `video_seconds`) e ele toca em qualquer tipo, também no plano `self` do ShotStack. Os subplanos de clipe chegam
  // em `shots` com `clipIn` e `seconds`.
  const realClip = scene.prov !== undefined && scene.prov !== 'ai';
  const clipUrl = !bgUrl && (scene.kind === 'video' || realClip) ? assetUrl(scene.video, assetBaseUrl) : null;
  const cards = style.textCards;
  // Transição de entrada (desfoque, flash, fade) curta: a do estilo, até ENTRY_MAX_S.
  const entry = entryFrames(style.transitionFrames, fps);
  const kind = effectiveKind(scene, Boolean(url || bgUrl));
  const Card = CARD_VIEWS[kind];
  const headline = scene.card?.headline?.trim();
  const headFrom = Math.max(0, Math.round(scene.card?.headline_from ?? 0));
  const headTo = Math.min(scene.durationInFrames, Math.round(scene.card?.headline_to ?? scene.durationInFrames));
  const stamp = scene.card?.stamp?.trim();
  const inPanel = PANEL_KINDS.has(kind);
  const headBox = headline ? headlineBox(headline, cards, lang, width, height) : null;
  // Mídia real: cartão de notícia (só na cena de imagem dona dela). O crédito da imagem vai na descrição, não na tela.
  const news = kind === 'image' && scene.news && (scene.news.outlet?.trim() || scene.news.headline?.trim()) ? scene.news : undefined;
  // A fonte solta igual ao veículo do cartão de notícia sai: o cartão já diz de onde veio. Sem nada na tela que ela
  // apoie, também sai; se só apoia o carimbo, entra junto com ele.
  const cardSource = scene.card?.source?.trim();
  const support = cardSource ? sourceSupport(scene, kind, Boolean(news)) : null;
  const source = cardSource && support && !(news && sameName(news.outlet, cardSource)) ? cardSource : undefined;
  const stampDelay = Math.round(scene.card?.stamp_from ?? STAMP_DELAY);
  const sourceFrom = support === 'stamp' ? Math.max(0, stampDelay - SOURCE_FADE_IN) : 0;
  // Variação de família (lousa, colagem, tela): só na cena de imagem com imagem e sem cartão de notícia.
  const treatment = kind === 'image' && url && !news && isTreatment(scene.treatment) ? scene.treatment : undefined;

  const position = style.captions.position;
  const captionHalf = captionHalfHeight(style.captions, width, height);
  let captionAt: number | undefined;
  if (CARD_KINDS.has(kind) || news) captionAt = Math.max(0.76, captionTop(position));
  else if (headBox && position === 'top') captionAt = Math.max(0.25, headBox.bottom / height + captionHalf + 0.02);
  // No vertical, a legenda não desce para os 20% de baixo (nome do canal e descrição).
  const captionMid = captionCenter(style.captions, width, height, captionAt);
  if (captionAt !== undefined || captionMid !== captionTop(position)) captionAt = captionMid;
  // Fonte: no vertical fica acima da área da interface do Shorts e longe da legenda.
  const sourceY = width > height ? 0.925 : captionMid < 0.7 ? 0.76 : captionMid - 0.1;
  // Carimbo embaixo (sujeito no meio ou em cima): logo abaixo da legenda do meio, ou acima da legenda de baixo.
  const stampLowY = captionMid >= 0.65 ? 0.52 : captionMid <= 0.35 ? 0.66 : captionMid + captionHalf + 0.075;
  // Carimbo do lado (0,3): desce para baixo da legenda de cima quando a faixa do topo a empurra.
  const stampSideY = captionMid < 0.45 ? Math.max(0.3, captionMid + captionHalf + 0.075) : 0.3;
  // Faixa livre para o painel dos cartões de dado: abaixo da faixa do topo e acima da legenda (meia legenda de 2
  // linhas e uma margem), para o painel nunca passar por baixo de nenhuma das duas.
  const band: CardBand = {
    top: headBox ? headBox.bottom / height + 0.02 : 0.06,
    bottom: captionAt !== undefined && style.captions.style !== 'none' ? captionAt - captionHalf - 0.02 : 0.9,
  };
  // O cartão de notícia não desce até a fonte solta (no vertical ela fica entre o painel e a legenda).
  if (news && source) band.bottom = Math.min(band.bottom, sourceY - sourceChipHalf(width, height) - 0.012);

  // Cartão de dado entra quando o número é dito (dito logo no corte, entra junto com a cena). Número dito na cena
  // entra parado ("pop"), sem contar: a contagem passaria por valores que a fala e a legenda não dizem no mesmo quadro.
  // Sem fundo para ler antes do número (cartão sobre o fundo do estilo), o cartão entra no corte com o número junto: a
  // tela nunca fica vazia, e o painel com o rótulo sem o número ("PC SEGUNDO A GAMESBEAT" por 2,7 s) lia como cartão
  // quebrado (a timeline nova já não manda `reveal` nesse cartão; aqui vale também para a timeline antiga).
  const reveal = inPanel && typeof scene.reveal === 'number' ? scene.reveal : undefined;
  const spokenAtCut = reveal !== undefined && reveal <= Math.round(fps * 0.3);
  const revealFrom = reveal !== undefined && !spokenAtCut ? Math.max(0, reveal - REVEAL_LEAD) : 0;
  const bare = revealFrom > 0 && !bgUrl && bareBackdrop(url, clipUrl, scene);
  const cardFrom = bare ? 0 : revealFrom;
  const avatarRect = scene.presenter ? presenterRect(scene.presenter, width, height, band.top) : null;
  // A frase do cartão tipográfico que repete a fala ("O cookie é o pior" sobre "o cookie é o pior") dispensa a
  // legenda: a mesma frase duas vezes, em duas cores, na mesma tela.
  const hideCaptions =
    (NO_CAPTIONS.has(kind) && !(kind === 'text' && filled(scene.text) && !titleEchoesSpeech(scene))) ||
    (kind === 'title' && titleEchoesSpeech(scene));
  // A frase própria do cartão tipográfico com a legenda da fala embaixo: o bloco da frase fica acima da legenda (a
  // frase de três linhas descia por cima dela).
  const textBand: CardBand =
    kind === 'text' && !hideCaptions && style.captions.style !== 'none'
      ? { ...band, bottom: Math.min(band.bottom, captionMid - captionHalf - 0.03) }
      : band;
  // Cartão de frase sobre imagem (a da cena, o clipe ou o vídeo de fundo): a tinta escura do estilo de papel vira clara
  // (`inkOnImage`); sobre o fundo do próprio estilo, ela fica. Os cartões de dado têm painel próprio e não mudam.
  const overImage = Boolean(url || clipUrl || bgUrl);
  const cardStyle =
    overImage && SOLID_WITHOUT_IMAGE.has(kind) ? { ...cards, color: inkOnImage(cards.color, cards.background) } : cards;
  const card = Card ? (
    <Card
      scene={scene}
      style={cardStyle}
      uppercase={style.captions.uppercase}
      lang={lang}
      band={kind === 'text' ? textBand : band}
      pop={reveal !== undefined}
      avoid={avatarRect}
    />
  ) : null;
  const sourceChip = source && !inPanel ? <SourceChip source={source} style={cards} lang={lang} y={sourceY} /> : null;

  // Edição (ADR 0004): planos, câmera por eventos, tempo do fundo e eventos de tela. Cena sem `shots` nem `fx`
  // desenha a mesma árvore de antes (cada peça devolve o fundo como está).
  const fx = scene.fx;
  // Com o vídeo de fundo, os subplanos (outras imagens da batida) e as marcas presas à imagem não entram.
  const rawSlots = shotSlots(bgUrl ? undefined : scene.shots, scene.durationInFrames);
  const cuts = cutsOf(rawSlots);
  // A camada presa à imagem recebe o quadro REAL da cena (o `frame` daqui, de fora do TimeWarp) e a caixa da imagem
  // do contêiner dela (converte o `rect` do arquivo para o recorte).
  const overlayAt = !bgUrl && (fx ?? []).some((e) => ANCHORED_FX.has(e.type))
    ? (box: ImageBox | null) => <FxAnchored fx={fx} frame={frame} frames={scene.durationInFrames} cuts={cuts} seed={scene.seed} box={box} />
    : undefined;
  // Cartão que entra depois do corte: até ele entrar, o fundo fica nítido (a captura da fonte é lida antes de virar
  // fundo desfocado) e escurece/desfoca em `BACKDROP_RAMP_S` quando o cartão chega.
  const backdrop = cardFrom > 0 ? interpolate(frame, [cardFrom, cardFrom + Math.max(1, Math.round(fps * BACKDROP_RAMP_S))], [0, 1], CLAMP) : 1;
  // O fundo do cartão escurece só até o brilho mínimo (`cardDim`): nunca vira preto liso atrás do texto.
  const dim = news ? NEWS_DIM : cardDim(DIM[kind] ?? 0, scene.bg_luma) * backdrop;
  // Cartão sobre imagem com letras (manchete da captura, slate, logo): desfoque forte e escurecimento mínimo, para as
  // letras de trás não se lerem junto com as do cartão ("Arquivo pesado" sobre o texto do slate da ESRB).
  const textBehind = !bgUrl && (DIM[kind] ?? 0) > 0 && imageHasText(scene, rawSlots);
  const blur = news ? NEWS_BLUR : Math.max(BLUR[kind] ?? 0, textBehind ? CARD_TEXT_BLUR : 0) * backdrop;
  const cardDimmed = textBehind && !news ? Math.max(dim, cardDim(CARD_TEXT_DIM, scene.bg_luma) * backdrop) : dim;
  const image = (sub: TimelineScene, imageUrl: string | null, overlay?: React.ReactNode, easing?: ShotEasing) => (
    <VisualLayer
      scene={sub}
      effects={style.effects}
      zoomStrength={style.zoomStrength}
      transitionFrames={entry}
      url={imageUrl}
      layers={sub === scene ? layers : []}
      cards={cards}
      dim={cardDimmed}
      blur={blur}
      solid={SOLID_WITHOUT_IMAGE.has(kind) || (kind === 'image' && !imageUrl && !clipUrl)}
      easing={easing}
      overlay={overlay}
    />
  );
  const withOverlay = (node: React.ReactNode, overlay: React.ReactNode) =>
    overlay ? (
      <>
        {node}
        {overlay}
      </>
    ) : (
      node
    );
  // Fundo que não é a imagem com câmera (documento, vídeo, lousa/colagem/tela), ou null quando é.
  const otherBackground = (overlay?: React.ReactNode): React.ReactNode =>
    bg && bgUrl ? (
      <ClipLayer scene={scene} effects={style.effects} url={bgUrl} clipIn={bg.clipIn} seconds={bg.seconds} hold dim={bg.dim ?? 0} overlay={overlay} />
    ) : kind === 'document' ? (
      withOverlay(<DocumentCard url={url} scene={scene} style={cards} filter={imageFilter(style.effects, scene.look)} />, overlay)
    ) : clipUrl ? (
      <ClipLayer scene={scene} effects={style.effects} url={clipUrl} overlay={overlay} />
    ) : treatment && url ? (
      withOverlay(
        <TreatmentLayer
          treatment={treatment}
          scene={scene}
          effects={style.effects}
          zoomStrength={style.zoomStrength}
          transitionFrames={entry}
          url={url}
          cards={cards}
        />,
        overlay,
      )
    ) : null;
  const sceneBackground = (overlay?: React.ReactNode) => otherBackground(overlay) ?? image(scene, url, overlay);
  // Caixa da imagem da própria cena (só a imagem com câmera usa o `frame`; documento, clipe e tratamentos: null).
  const ownImage = kind !== 'document' && !clipUrl && !(treatment && url) && Boolean(url);
  const sceneBox = ownImage ? sceneImageBox(scene.frame, width, height) : null;
  // Cada plano enquadra sem cortar a manchete guardada (a da captura ou o maior bloco de letras da imagem): a janela
  // anda até contê-la e, se ela não cabe, aproxima menos ("PRE-ORDEI" na borda direita da página de pré-venda).
  const sceneKeep = ownImage ? keepRect(scene, width, height) : null;
  const keptSlots = rawSlots.map((sl) => {
    const shot = sl.shot;
    if (!shot || shot.video || (!shot.src && !ownImage)) return sl;
    const framing = keptFraming(shot.framing, shot.src ? (pRects({ rect: shot.keep })[0] ?? null) : sceneKeep);
    return framing && framing !== shot.framing ? { ...sl, shot: { ...shot, framing } } : sl;
  });
  // Câmera por eventos sobre os planos `slots` (o enquadramento de cada plano muda o lugar do `zoom_rect` e da manchete).
  const cameraOf = (slots: ShotSlot[]) => {
    // O `zoom_rect` vai para a câmera já na tela (arquivo → recorte → enquadramento do plano em que ele começa).
    const camFx = cameraFx(fx, (at) => spaceAt(slots, at, sceneBox), width / height);
    // A manchete da captura na tela neste quadro (já com o movimento da imagem, o zoom de dentro da moldura e o
    // enquadramento do plano): a câmera por eventos também não a corta.
    const camKeepAt = (frame: number): Rect | null => {
      if (!(fx ?? []).length) return null;
      const motion = { fps, width, height, zoomStrength: style.zoomStrength, transitionFrames: entry, blur, hasImage: true };
      if (!slots.length) {
        if (ownImage) return keepOnScreen(scene, frame, motion);
        return treatment && url ? treatmentKeep(scene, treatment, width, height, style.zoomStrength, frame) : null;
      }
      const i = slots.findIndex((sl) => frame >= sl.from && frame < sl.to);
      const slot = slots[i];
      if (!slot || slot.shot?.video || (!slot.shot?.src && !ownImage)) return null;
      const onScreen = keepOnScreen(shotScene(scene, slot, i), frame - slot.from, { ...motion, easing: isEasing(slot.shot?.easing) ? slot.shot?.easing : undefined });
      return onScreen ? rectThroughFraming(onScreen, slot.shot?.framing) : null;
    };
    // As letras da imagem também onde a câmera por eventos as leva (zoom no retângulo, punch), no auge de cada evento e
    // com o peso do tempo dele: a faixa parada no topo não pode cair sobre a manchete ampliada no meio do plano.
    const throughCamera = (rects: Rect[]): Rect[] => {
      const camCtx = { fps, frames: scene.durationInFrames, cuts, width, height, seed: scene.seed };
      const out: Rect[] = [];
      for (const e of camFx ?? []) {
        if (e.type !== 'punch' && e.type !== 'zoom_rect') continue;
        const span = fxSpan(e, camCtx);
        const peak = Math.min(span.to - 1, span.from + Math.round(fps * 0.5));
        const cam = cameraAt(peak, camFx, { ...camCtx, keep: camKeepAt(peak) });
        if (cam.scale <= 1.001) continue;
        const moved = rects.map((r) => rectThroughCamera(r, cam)).filter((r): r is Rect => r !== null);
        out.push(...timeWeighted(moved, (span.to - span.from) / Math.max(1, scene.durationInFrames)));
      }
      return out;
    };
    return { camFx, camKeepAt, throughCamera };
  };
  const captionsShown = !hideCaptions && style.captions.style !== 'none';

  // Letras da própria imagem na tela (manchete da captura, logo, letreiro: `text_rects` do build), pelo mesmo caminho
  // da imagem (recorte, câmera, enquadramento do plano, janela do tratamento "tela"). Tudo o que a tela põe por cima
  // (faixa do topo, contador, carimbo, texto que pula) desvia delas quando há lugar, e a tarja da legenda escurece e
  // desfoca o que fica atrás dela. A manchete guardada (`keep`) é obstáculo duro: nunca coberta quando há saída.
  // Tudo isto depende só da cena e do estilo (não do quadro): conta uma vez por cena, não a cada quadro.
  const textCtxOf = (slots: ShotSlot[]): ImageTextContext => ({
    kind,
    news: Boolean(news),
    clip: Boolean(clipUrl),
    treatment: treatment && url ? treatment : undefined,
    slots,
    sceneBox,
    zoom: style.zoomStrength,
    width,
    height,
  });
  // Cartão com o fundo já desfocado desde o corte (`textBehind`): as letras de trás não se leem, não atrapalham.
  const lettersVisible = !(textBehind && cardFrom === 0);
  // `fixed`: a faixa e o contador já postos (a segunda conta, depois do reenquadramento, não os move: os planos foram
  // reenquadrados para deixar livre justamente aquele lugar).
  type Fixed = { headX?: number; headY?: number; counterAt: Record<number, Rect> };
  const placeFor = (slots: ShotSlot[], fixed?: Fixed) => {
    const { throughCamera } = cameraOf(slots);
    const textCtx = textCtxOf(slots);
    const plainText = lettersVisible ? imageTextOnScreen(scene, textCtx) : [];
    const plainKeep = lettersVisible ? imageTextOnScreen(scene, textCtx, 'keep') : [];
    const imageText = [...plainText, ...throughCamera(plainText)];
    const imageKeep = [...plainKeep, ...throughCamera(plainKeep)];
    const captionRect: Rect | null = captionsShown ? [0, captionMid - captionHalf, 1, captionHalf * 2] : null;
    // Fundo da cena em letras sem lugar livre: fora da coluna de texto e, sem saída, cobrindo o mínimo.
    const imageLetters = imageText.length > 0 || imageKeep.length > 0;

    // Faixa do topo na cena de imagem: no topo de sempre quando livre; senão, a altura livre mais perto e, quando a
    // coluna de texto da captura ocupa o meio inteiro, de lado (nunca sobre a legenda, o avatar ou a manchete).
    // Cartões e notícia ficam como sempre (o painel mora embaixo).
    let headY: number | undefined = fixed?.headY;
    let headX: number | undefined = fixed?.headX;
    if (!fixed && headline && kind === 'image' && !news && position !== 'top' && imageLetters) {
      const top = headlineRect(headline, cards, lang, width, height);
      const half = top[3] / 2;
      const hard: Rect[] = captionRect ? [captionRect] : [];
      if (avatarRect) hard.push(avatarRect);
      hard.push(...imageKeep);
      const lo = STAMP_SAFE + half;
      const hi = (captionsShown ? captionMid - captionHalf - STAMP_GAP : 1 - STAMP_SAFE) - half;
      const spot = placeChip(top[1] + half, top[2], half, hard, imageText, lo, hi);
      // O avatar (já posto abaixo da faixa) e o contador ficam onde estavam: `band.top` não muda, para o avatar
      // desenhado ser o mesmo retângulo que a faixa e o carimbo evitam.
      if (Math.abs(spot.y - (top[1] + half)) > 1e-6) headY = spot.y;
      if (Math.abs(spot.x - 0.5) > 1e-6) headX = spot.x;
    }
    const headRect: Rect | null = headline ? shiftRect(headlineRect(headline, cards, lang, width, height, headY), headX) : null;

    // Texto que a própria tela desenha (faixa, legenda, avatar, fonte, painel da notícia, texto do cartão): os selos
    // que entram depois (contador, carimbo, texto que pula) nunca o cobrem.
    const screenText: Rect[] = textCardRects(kind, scene, cards, style.captions.uppercase, width, height);
    if (headRect) screenText.push(headRect);
    if (sourceChip) {
      const chipFont = sourceChipFont(width, height);
      const chipW = Math.min(0.7, ((source ?? '').length + 8) * chipFont * 0.56 / width + (chipFont * 1.4) / width);
      const chipHalf = sourceChipHalf(width, height);
      screenText.push([0.06, sourceY - chipHalf, chipW, chipHalf * 2]);
    }
    if (news) {
      const newsW = width > height ? 0.52 : 0.86;
      screenText.push([(1 - newsW) / 2, band.top, newsW, Math.max(0, band.bottom - band.top)]);
    }
    if (captionRect) screenText.push(captionRect);
    if (avatarRect) screenText.push(avatarRect);

    // Contador ("3/5"): no canto de cima quando livre; sobre letras da imagem, o ponto livre mais perto (QA: o "3/5"
    // encostava em "PRE-ORDER").
    const counterAt: Record<number, Rect> = fixed ? { ...fixed.counterAt } : {};
    (fx ?? []).forEach((e, i) => {
      if (fixed || e.type !== 'counter') return;
      const base = counterRect(e.params ?? {}, width, height, band.top);
      if (!base) return;
      const yLo = base[1] + base[3] / 2;
      const yHi = (captionRect ? captionRect[1] - STAMP_GAP : 1 - STAMP_SAFE) - base[3] / 2;
      counterAt[i] = imageLetters ? placeCorner(base, [...screenText, ...imageKeep], imageText, [yLo, Math.max(yLo, yHi)]) : base;
    });

    // Carimbo solto: no lugar da composição da imagem quando está livre; senão, desvia de todo texto conhecido na tela
    // (o do cartão de texto, a faixa do topo, o cartão de notícia, a legenda, o avatar, o contador, a fonte, o trecho
    // marcado da captura e a manchete da imagem) e, quando há lugar, das outras letras da própria imagem.
    let stampSpot: StampSpot | undefined;
    let stampScale: number | undefined;
    let stampBox: Rect | null = null;
    if (stamp && !inPanel) {
      const obstacles: Rect[] = [...screenText, ...Object.values(counterAt), ...imageKeep];
      for (const e of fx ?? []) {
        if (!ANCHORED_FX.has(e.type)) continue;
        const space = spaceAt(slots, Math.round(e.from), sceneBox);
        for (const r of fxRects(e.params, space.box, width / height)) {
          const onScreen = rectThroughFraming(r, space.framing);
          if (onScreen) obstacles.push(onScreen);
        }
      }
      const geom = stampGeom(stamp, cards, lang, width, height);
      stampSpot = placeStamp(stampPreferred(scene.card?.stamp_at, stampLowY, stampSideY), geom, obstacles, imageText);
      stampScale = stampEntryScale(stampSpot, geom);
      stampBox = stampRect(stampSpot, geom);
    }
    // O texto que pula desvia de tudo isso (e da manchete da imagem); sem lugar, ele não entra.
    const popAvoid: Rect[] = [...screenText.filter((r) => r !== captionRect), ...Object.values(counterAt), ...imageKeep];
    if (stampBox) popAvoid.push(stampBox);
    // O meme em corte desvia só do texto que a TELA desenha por cima (faixa, carimbo, contador, avatar, fonte): a
    // imagem por trás fica escura e desfocada enquanto ele está na tela, então as letras dela não contam.
    const cutAvoid: Rect[] = [...screenText.filter((r) => r !== captionRect), ...Object.values(counterAt)];
    if (stampBox) cutAvoid.push(stampBox);
    return { imageText, imageKeep, captionRect, headX, headY, headRect, counterAt, stampSpot, stampScale, popAvoid, cutAvoid };
  };
  // Plano aproximado que levaria letras da imagem para baixo da faixa do topo ou do contador (parados na cena
  // inteira): a janela anda (ou aproxima menos) até deixá-los livres, sem tirar a manchete guardada do quadro (QA:
  // "GOLPE 1 · AGO 2026" sobre a linha de categoria no plano 1,25x da matéria).
  const clearSlots = (slots: ShotSlot[], placed: ReturnType<typeof placeFor>): ShotSlot[] => {
    if (!lettersVisible) return slots;
    const ctx = textCtxOf(slots);
    let changed = false;
    const out = slots.map((sl) => {
      const shot = sl.shot;
      if (!shot || shot.video || (!shot.src && !ownImage && !ctx.treatment)) return sl;
      const zones: Rect[] = placed.headRect ? [placed.headRect] : [];
      (fx ?? []).forEach((e, i) => {
        const counter = placed.counterAt[i];
        if (counter && e.from < sl.to && e.from + Math.max(1, e.dur) > sl.from) zones.push(counter);
      });
      if (!zones.length) return sl;
      const letters = slotTextOnScreen(scene, ctx, sl, 'text', null);
      const keep = unionRect(slotTextOnScreen(scene, ctx, sl, 'keep', null));
      const framing = clearFraming(shot.framing, letters, zones, keep);
      if (!framing || framing === shot.framing) return sl;
      changed = true;
      return { ...sl, shot: { ...shot, framing } };
    });
    return changed ? out : slots;
  };
  const plan = React.useMemo(() => {
    const first = placeFor(keptSlots);
    const cleared = clearSlots(keptSlots, first);
    return cleared === keptSlots ? { slots: keptSlots, placed: first } : { slots: cleared, placed: placeFor(cleared, first) };
  }, [scene, style, width, height, lang, fps]);
  const slots = plan.slots;
  const { camFx, camKeepAt } = cameraOf(slots);
  const camKeep = () => camKeepAt(frame);
  const { imageText, imageKeep, headX, headY, counterAt, stampSpot, stampScale, popAvoid, cutAvoid } = plan.placed;
  // A legenda deixa livre a faixa do avatar enquanto ele está na tela (a ponta dela encostava no recorte).
  const captionReserve: CaptionReserve | undefined =
    avatarRect && scene.presenter
      ? {
          side: scene.presenter.side === 'left' ? 'left' : 'right',
          width: avatarRect[2] + 0.02,
          from: Math.round(scene.presenter.from),
          to: Math.round(scene.presenter.from + scene.presenter.dur),
        }
      : undefined;
  // Fundo de imagem em brilho cheio (foto, captura, logo, tratamento): a legenda ganha uma tarja escura por baixo, para
  // as letras não se misturarem com o texto e o logo da imagem. Cartões já escurecem o fundo; estilo com caixa própria
  // (`captions.background`) já tem a dele. O cartão que entra depois do corte deixa o fundo nítido até chegar: a tarja
  // fica até lá e some junto com o escurecimento (`backdrop`), sem pular de um quadro para o outro.
  const scrimOpacity = news ? 0 : (DIM[kind] ?? 0) === 0 ? 1 : 1 - backdrop;
  const scrim = captionsShown && !style.captions.background && scrimOpacity > 0 && Boolean(url || clipUrl || bgUrl);
  // Legenda sobre letras da imagem (logo, corpo de matéria): a tarja escurece mais, as letras de trás somem.
  const scrimAlpha = bandOverlap(captionMid - captionHalf, captionMid + captionHalf, [...imageText, ...imageKeep]) > 0.002 ? SCRIM_ALPHA_TEXT : undefined;

  const background = slots.length ? (
    <ShotStack
      scene={scene}
      slots={slots}
      fx={fx}
      cuts={cuts}
      effects={style.effects}
      assetBaseUrl={assetBaseUrl}
      renderImage={image}
      selfBackground={otherBackground()}
      sceneBox={sceneBox}
      overlayAt={overlayAt}
    />
  ) : (
    <TimeWarp fx={fx} frames={scene.durationInFrames} cuts={cuts}>
      {sceneBackground(overlayAt?.(sceneBox))}
    </TimeWarp>
  );

  return (
    <AbsoluteFill style={{ backgroundColor: '#000', overflow: 'hidden' }}>
      <CameraRig fx={camFx} frames={scene.durationInFrames} cuts={cuts} seed={scene.seed} id={`${scene.id}-${scene.seed}`} keep={camKeep()}>
        {background}
      </CameraRig>
      <EffectsLayer effects={style.effects} look={scene.look} seed={scene.seed} staticBase={staticBase} clean={scene.clean === true} />
      <FxLayer
        scene={scene}
        fx={fx}
        style={style}
        assetBaseUrl={assetBaseUrl}
        cuts={cuts}
        captionMid={captionMid}
        captionHalf={captionHalf}
        captionsShown={captionsShown}
        minTop={band.top}
        lang={lang}
        imageText={imageText}
        screenText={popAvoid}
        cutAvoid={cutAvoid}
        counterAt={counterAt}
      />
      {card && cardFrom > 0 ? (
        <Sequence from={cardFrom} layout="none" name="Cartão">
          {card}
        </Sequence>
      ) : (
        card
      )}
      {news ? <NewsCard news={news} style={cards} lang={lang} band={band} assetBaseUrl={assetBaseUrl} /> : null}
      {headline && (headFrom > 0 || headTo < scene.durationInFrames) ? (
        // A faixa que acusa ("SITE FALSO") só fica enquanto o plano mostra o material do golpe (`headline_from/_to`).
        <Sequence from={headFrom} durationInFrames={Math.max(1, headTo - headFrom)} layout="none" name="Faixa">
          <Headline text={headline} style={cards} lang={lang} y={headY} x={headX} />
        </Sequence>
      ) : headline ? (
        <Headline text={headline} style={cards} lang={lang} y={headY} x={headX} />
      ) : null}
      {/* A transição de entrada (flash, fade, luz) passa por baixo da tarja e da legenda: a legenda fica sempre opaca
          e com o contraste da tarja, mesmo no quadro do corte. */}
      <TransitionIn type={scene.transition} frames={entry} seed={scene.seed} />
      {scrim ? <CaptionScrim center={captionMid} half={captionHalf} opacity={scrimOpacity} alpha={scrimAlpha} soften={scrimAlpha !== undefined} /> : null}
      {stamp && stampSpot ? <Stamp text={stamp} style={cards} lang={lang} delay={stampDelay} spot={stampSpot} entryScale={stampScale} /> : null}
      {sourceChip && sourceFrom > 0 ? (
        <Sequence from={sourceFrom} layout="none" name="Fonte">
          {sourceChip}
        </Sequence>
      ) : (
        sourceChip
      )}
      {scene.presenter ? (
        <PresenterLayer presenter={scene.presenter} words={scene.words} assetBaseUrl={assetBaseUrl} minTop={band.top} />
      ) : null}
      {hideCaptions ? null : <Captions lines={(kind === 'text' || kind === 'title') && filled(scene.text) ? captionsWithoutTitle(scene) : scene.captions} style={style.captions} topOverride={captionAt} lang={lang} reserve={captionReserve} />}
    </AbsoluteFill>
  );
};
