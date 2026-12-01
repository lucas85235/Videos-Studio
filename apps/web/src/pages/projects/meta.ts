// Etapas, próximo passo e filtros da lista de projetos (a partir do status salvo que a API devolve).
// A lista não tem o documento do projeto: a aba inicial fica a cargo da página do projeto (defaultTab).

import { STATUS_LABELS, type Job, type StyleSpec } from '../../api';
import type { BadgeTone } from '../../ui';
import { STEP_LABELS, type StepId } from '../project/core/model';

export type ProjectListItem = {
  id: string;
  title: string;
  style_id: string;
  channel_id: string | null;
  status: string;
  current_version: number;
  updated_at: string | null;
};

/**
 * As etapas de um vídeo (título e thumb, roteiro, cenas, vídeo, publicação), na ordem em que acontecem. Mesma tabela da página do projeto
 * (STEP_LABELS de core/model.ts), para a lista e o projeto nunca darem etapas diferentes.
 */
export const PIPELINE_STEP_IDS = Object.keys(STEP_LABELS) as StepId[];
export const PIPELINE_STEPS = PIPELINE_STEP_IDS.map((id) => STEP_LABELS[id]);

type StatusMeta = {
  /** Nome da etapa no selo (mesmo vocabulário das abas: Roteiro, Cenas, Vídeo). */
  label: string;
  tone: BadgeTone;
  /** Índice em PIPELINE_STEPS da etapa em que o vídeo está (a primeira que falta, como em nextStep). */
  step: number;
  /** O que o usuário faz a seguir. */
  next: string;
  /** Um portão de aprovação: o vídeo só anda quando o usuário age. */
  waiting: boolean;
};

const stepIndex = (id: StepId) => PIPELINE_STEP_IDS.indexOf(id);

// A etapa é a primeira ainda não concluída, como em nextStep (core/model.ts): as cenas só acabam quando o usuário manda
// criar o vídeo.
const STATUS_META: Record<string, StatusMeta> = {
  draft: { label: 'Rascunho', tone: 'neutral', step: stepIndex('script'), next: 'Gerar o roteiro', waiting: false },
  // Parado na escolha do título e da thumb (parada do pacote, ligada só no projeto longo novo).
  package_review: {
    label: 'Escolher título e thumb',
    tone: 'warn',
    step: stepIndex('package'),
    next: 'Escolher o título e a thumb e aprovar',
    waiting: true,
  },
  script_review: { label: 'Roteiro para revisar', tone: 'warn', step: stepIndex('script'), next: 'Revisar e aprovar o roteiro', waiting: true },
  storyboard: { label: 'Cenas prontas', tone: 'info', step: stepIndex('scenes'), next: 'Conferir as cenas e gerar as imagens', waiting: false },
  // Parado na conferência das cenas (a parada vem ligada nos projetos novos): nada anda até o usuário seguir.
  storyboard_review: { label: 'Cenas para conferir', tone: 'warn', step: stepIndex('scenes'), next: 'Conferir as cenas e criar o vídeo', waiting: true },
  // As imagens e o rascunho saíram: só falta o usuário mandar criar o vídeo.
  preview_ready: { label: 'Pronto para criar o vídeo', tone: 'warn', step: stepIndex('scenes'), next: 'Conferir as cenas e criar o vídeo', waiting: true },
  rendered: { label: 'Vídeo pronto', tone: 'good', step: stepIndex('publish'), next: 'Vídeo pronto: baixar, publicar ou agendar', waiting: false },
};

const FALLBACK_META: StatusMeta = { label: 'Etapa desconhecida', tone: 'neutral', step: 0, next: 'Abrir o projeto', waiting: false };

/** Rascunho com a parada do pacote ligada: a etapa atual é "Título e thumb", não o roteiro. */
const DRAFT_WITH_PACKAGE: StatusMeta = { label: 'Rascunho', tone: 'neutral', step: stepIndex('package'), next: 'Gerar títulos e thumbs', waiting: false };

/**
 * Selo, etapa e próximo passo pelo status salvo. `packageGate`: a parada do pacote do projeto (quem tem os
 * `settings.gates`); sem ela (a lista não tem), o rascunho aponta para o roteiro, como nos projetos antigos.
 */
export const statusMeta = (status: string, opts: { packageGate?: boolean } = {}): StatusMeta =>
  status === 'draft' && opts.packageGate ? DRAFT_WITH_PACKAGE : (STATUS_META[status] ?? FALLBACK_META);

/** Em que etapa cada tipo de tarefa trabalha (igual à página do projeto). Sem etapa própria: a etapa atual. */
const JOB_STEP: Record<string, StepId> = {
  package: 'package',
  package_thumbs: 'package',
  script: 'script',
  storyboard: 'scenes',
  translate: 'scenes',
  metadata: 'publish',
  preview: 'scenes',
  render: 'video',
  publish_youtube: 'publish',
};

/** Índice da etapa em que uma tarefa falhou (o piloto automático falha na etapa em que o vídeo está). */
export const failedStepOf = (job: Job, status: string): number => {
  const id = JOB_STEP[job.kind];
  return id ? stepIndex(id) : statusMeta(status).step;
};

export const statusLabel = (status: string) => STATUS_META[status]?.label ?? STATUS_LABELS[status] ?? 'Etapa desconhecida';

/** Link para o projeto. Sem ?aba=: a página do projeto escolhe a aba olhando o roteiro, as cenas e os arquivos. */
export const projectLink = (project: ProjectListItem) => `/projetos/${project.id}`;

/* ------------------------------------------------------------------ */
/* Filtros                                                             */
/* ------------------------------------------------------------------ */

export type ProjectFilter = 'todos' | 'esperando' | 'producao' | 'prontos';

export const FILTERS: { id: ProjectFilter; label: string; hint: string }[] = [
  { id: 'todos', label: 'Todos', hint: 'Todos os projetos' },
  {
    id: 'esperando',
    label: 'Esperando você',
    hint: 'Aprovação pendente (pela última etapa salva do projeto) ou tarefa que falhou',
  },
  { id: 'producao', label: 'Em produção', hint: 'Tarefas rodando e vídeos que ainda não chegaram ao fim' },
  { id: 'prontos', label: 'Prontos', hint: 'Vídeo final renderizado' },
];

export const isFilter = (v: string | null): v is ProjectFilter => FILTERS.some((f) => f.id === v);

/**
 * Em que filtro o projeto cai. Com uma tarefa rodando, ele não espera ninguém: está em produção.
 * Uma falha ainda não vista pede ação. Se a última tarefa foi cancelada, a etapa salva pode estar
 * atrasada (ex.: roteiro já aprovado), então o projeto não conta como "esperando aprovação".
 */
export const bucketOf = (
  project: ProjectListItem,
  activeJob: Job | undefined,
  failedJob: Job | undefined,
  canceledJob?: Job,
): Exclude<ProjectFilter, 'todos'> => {
  if (activeJob) return 'producao';
  if (failedJob) return 'esperando';
  if (project.status === 'rendered') return 'prontos';
  if (canceledJob) return 'producao';
  return statusMeta(project.status).waiting ? 'esperando' : 'producao';
};

/** Busca sem acento e sem diferença de maiúsculas. */
export const normalize = (s: string) =>
  s
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .trim();

/* ------------------------------------------------------------------ */
/* Canal, formato e ordem da lista                                     */
/* ------------------------------------------------------------------ */

/** Valor de ?canal= para os projetos sem canal (o mesmo da Agenda). */
export const NO_CHANNEL = 'sem-canal';

/** Formato pelo estilo do projeto. Com o estilo desconhecido (removido, lista sem carregar), o projeto só aparece em "Todos". */
export type FormatFilter = 'todos' | 'short' | 'long';

export const FORMAT_FILTERS: { id: FormatFilter; label: string }[] = [
  { id: 'todos', label: 'Todos' },
  { id: 'short', label: 'Shorts' },
  { id: 'long', label: 'Longos' },
];

export const isFormatFilter = (v: string | null): v is FormatFilter => FORMAT_FILTERS.some((f) => f.id === v);

export type ProjectSort = 'recentes' | 'antigos' | 'titulo' | 'etapa';

/** Sem "criados recentemente": a lista da API traz só a data da última atualização, não a de criação. */
export const SORTS: { id: ProjectSort; label: string }[] = [
  { id: 'recentes', label: 'Atualizados recentemente' },
  { id: 'antigos', label: 'Mais antigos' },
  { id: 'titulo', label: 'Título (A–Z)' },
  { id: 'etapa', label: 'Etapa' },
];

export const isSort = (v: string | null): v is ProjectSort => SORTS.some((s) => s.id === v);

const STATUS_KEYS = Object.keys(STATUS_META);

/**
 * Posição do status na esteira, para ordenar por etapa: a etapa do selo (a mesma da trilha do cartão) e, na mesma
 * etapa, a ordem de STATUS_META (o rascunho antes do roteiro para revisar). Status desconhecido vai para o fim.
 */
const stageRank = (status: string) =>
  Object.hasOwn(STATUS_META, status) ? STATUS_META[status].step * STATUS_KEYS.length + STATUS_KEYS.indexOf(status) : Number.MAX_SAFE_INTEGER;

const updatedTime = (p: ProjectListItem) => (p.updated_at ? Date.parse(p.updated_at) : NaN);

/** Pela última atualização. Sem data (ou com data inválida) vai para o fim nas duas direções. */
const byUpdated =
  (direction: 1 | -1) =>
  (a: ProjectListItem, b: ProjectListItem): number => {
    const ta = updatedTime(a);
    const tb = updatedTime(b);
    if (Number.isNaN(ta) || Number.isNaN(tb)) return Number(Number.isNaN(ta)) - Number(Number.isNaN(tb));
    return (ta - tb) * direction;
  };

const newestFirst = byUpdated(-1);

/** Ordem de dicionário: sem diferença de acento e maiúscula, números pelo valor ("2" antes de "10"). */
const titleOrder = new Intl.Collator('pt-BR', { sensitivity: 'base', numeric: true });

/** Aspas e outros sinais no começo não contam ("“Mãe, troquei de número”" fica no M). */
const titleKey = (title: string) => title.replace(/^[^\p{L}\p{N}]+/u, '');

const COMPARE: Record<ProjectSort, (a: ProjectListItem, b: ProjectListItem) => number> = {
  recentes: newestFirst,
  antigos: byUpdated(1),
  titulo: (a, b) => titleOrder.compare(titleKey(a.title), titleKey(b.title)) || newestFirst(a, b),
  etapa: (a, b) => stageRank(a.status) - stageRank(b.status) || newestFirst(a, b),
};

/** Comparador da ordem escolhida. No empate, o atualizado mais recentemente vem primeiro. */
export const compareProjects = (sort: ProjectSort) => COMPARE[sort];

/* ------------------------------------------------------------------ */
/* Formato                                                             */
/* ------------------------------------------------------------------ */

/** "Curto 9:16" ou "Longo 16:9" (mesmo texto da página do projeto). */
export const formatLabel = (format: StyleSpec['format']) => {
  const aspect = format.aspect || (format.type === 'short' ? '9:16' : '16:9');
  return `${format.type === 'short' ? 'Curto' : 'Longo'} ${aspect}`;
};

/** "~60 s" ou "~8 min". */
export const durationLabel = (seconds: number) => {
  const s = Math.round(seconds);
  if (s < 90) return `~${s} s`;
  return `~${Math.round(s / 60)} min`;
};
