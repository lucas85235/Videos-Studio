// Que estilo vale em cada formato (curto ou longo) e a memória do formato que ficou para trás.
import type { Channel, StyleItem, StyleSpec, VoiceChoice } from '../../api';
import { isBoolean, readLocal, writeLocal } from '../../shell/data';
import { durationLabel, normalize, type ProjectListItem } from '../projects/meta';

export type VideoFormat = StyleSpec['format']['type'];

export const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
export const isStr = (v: unknown): v is string => typeof v === 'string';
const optional = (v: unknown, check: (x: unknown) => boolean) => v === undefined || check(v);

export const isVoice = (v: unknown): v is VoiceChoice => isObj(v) && isStr(v.provider) && isStr(v.voice);

export const findStyle = (styles: StyleItem[], id: string | null | undefined) => (id ? styles.find((s) => s.style.id === id) : undefined);

export const formatOf = (item: StyleItem | undefined): VideoFormat | null => item?.style.format.type ?? null;

const USUAL_ASPECT: Record<VideoFormat, string> = { short: '9:16', long: '16:9' };

/** "~50 s"; com a proporção na frente quando não é a de costume do formato ("1:1 · ~50 s"). */
export const styleDetail = ({ format }: StyleSpec) =>
  (format.aspect === USUAL_ASPECT[format.type] ? '' : `${format.aspect} · `) + durationLabel(format.duration.target_s);

/** A voz é a que o estilo já usaria sozinho. */
export const isStyleVoice = (item: StyleItem | undefined, v: VoiceChoice) => item?.style.voice.voice === v.voice && item.style.voice.chain[0] === v.provider;

/* ------------------------------------------------------------------ */
/* Ida e volta entre os formatos                                       */
/* ------------------------------------------------------------------ */

/** O que estava escolhido num formato quando o usuário foi para o outro. `voice`: só a escolhida à mão, no idioma `lang`. */
export type FormatChoice = { styleId: string; byHand: boolean; voice: VoiceChoice | null; lang: string };
export type FormatMemory = Partial<Record<VideoFormat, FormatChoice>>;

const isFormatChoice = (v: unknown) =>
  isObj(v) && isStr(v.styleId) && isBoolean(v.byHand) && (v.voice === null || isVoice(v.voice)) && isStr(v.lang);

export const isFormatMemory = (v: unknown): v is FormatMemory => isObj(v) && optional(v.short, isFormatChoice) && optional(v.long, isFormatChoice);

/** Com outro canal, o que o app escolheu sozinho deixa de valer; o que foi escolhido à mão fica. */
export const onlyByHand = (memory: FormatMemory): FormatMemory => ({
  ...(memory.short?.byHand ? { short: memory.short } : {}),
  ...(memory.long?.byHand ? { long: memory.long } : {}),
});

/* ------------------------------------------------------------------ */
/* Último estilo usado                                                 */
/* ------------------------------------------------------------------ */

const LAST_KEY = 'vulto.ultimoEstilo';
type LastStyles = Partial<Record<VideoFormat, string>>;

const isLastStyles = (v: unknown): v is LastStyles => isObj(v) && optional(v.short, isStr) && optional(v.long, isStr);
const readLast = () => readLocal<LastStyles>(LAST_KEY, {}, isLastStyles);

/** Guarda o estilo do vídeo que acabou de ser criado: é a sugestão da próxima vez que o formato for escolhido. */
export const rememberStyle = (format: VideoFormat, styleId: string) => writeLocal(LAST_KEY, { ...readLast(), [format]: styleId });

/* ------------------------------------------------------------------ */
/* Sugestão                                                            */
/* ------------------------------------------------------------------ */

/** O nome do estilo é o do canal, com ou sem complemento ("Lucas em Vice (Short)" e "Lucas em Vice"). */
const namedAfter = (style: StyleItem, channel: Channel) => {
  const [full, name] = [normalize(style.style.name), normalize(channel.name)];
  return full.startsWith(name) && !/^[\p{L}\p{N}]/u.test(full.slice(name.length));
};

/**
 * Estilo do canal: o padrão dele. Com `format`, o padrão só vale se for desse formato; senão, o do vídeo mais recente do
 * canal nesse formato (a lista de projetos vem do mais recente para o mais antigo) ou o estilo do usuário com o nome do
 * canal.
 */
export const channelStyle = (channel: Channel | undefined, format: VideoFormat | null, styles: StyleItem[], projects: ProjectListItem[]): StyleItem | undefined => {
  if (!channel) return undefined;
  const own = findStyle(styles, channel.default_style_id);
  if (!format || formatOf(own) === format) return own;
  const options = styles.filter((s) => formatOf(s) === format);
  const used = projects.find((p) => p.channel_id === channel.id && findStyle(options, p.style_id));
  return findStyle(options, used?.style_id) ?? options.find((s) => s.source === 'user' && namedAfter(s, channel));
};

/** Estilo do formato quando nem o usuário nem o canal dizem qual: o último usado nele ou o primeiro pronto. */
export const suggestStyle = (format: VideoFormat, styles: StyleItem[]): StyleItem | undefined => {
  const options = styles.filter((s) => formatOf(s) === format);
  return findStyle(options, readLast()[format]) ?? options.find((s) => s.source === 'preset') ?? options[0];
};
