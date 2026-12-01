/** Abas da página do projeto (também usadas na URL: ?aba=roteiro, ?aba=cenas…). */
export type ProjectTab = 'package' | 'script' | 'scenes' | 'output' | 'versions';

export const PROJECT_TAB_SLUGS: Record<ProjectTab, string> = {
  package: 'titulo-thumb',
  script: 'roteiro',
  scenes: 'cenas',
  output: 'video',
  versions: 'versoes',
};

/** A prévia já foi uma aba: o link antigo (favorito, aviso) abre as cenas, que tocam o mesmo vídeo. */
export const OLD_TAB_SLUGS: Record<string, ProjectTab> = { previa: 'scenes' };

/** Props comuns das abas: `goTo` troca de aba (ex.: depois de criar o vídeo, ir para Vídeo e publicação). */
export type TabNavigation = { goTo?: (tab: ProjectTab) => void };
