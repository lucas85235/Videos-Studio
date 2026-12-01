import { type Page, expect, test as base } from '@playwright/test';

/** Chamadas à API em andamento por página (o /api/events, que fica aberto o tempo todo, não conta). */
const atividadeDaApi = new WeakMap<Page, { abertas: number; ultimaMudanca: number }>();

const vigiarApi = (page: Page) => {
  const estado = { abertas: 0, ultimaMudanca: Date.now() };
  atividadeDaApi.set(page, estado);
  const ehApi = (url: string) => {
    const caminho = new URL(url).pathname;
    return caminho.startsWith('/api/') && caminho !== '/api/events';
  };
  page.on('request', (req) => {
    if (!ehApi(req.url())) return;
    estado.abertas += 1;
    estado.ultimaMudanca = Date.now();
  });
  const fechou = (req: { url(): string }) => {
    if (!ehApi(req.url())) return;
    estado.abertas = Math.max(0, estado.abertas - 1);
    estado.ultimaMudanca = Date.now();
  };
  page.on('requestfinished', fechou);
  page.on('requestfailed', fechou);
};

/**
 * Teste com vigia de erros: qualquer erro de JavaScript na página, erro no console ou resposta 5xx da API
 * reprova o teste no fim. Assim uma página que "abre" mas quebra por baixo não passa despercebida.
 */
export const test = base.extend<{ erros: string[]; avancado: boolean }>({
  /** Modo avançado (todos os painéis e telas à vista): o padrão dos testes. `test.use({ avancado: false })` testa o simples. */
  avancado: [true, { option: true }],
  erros: [
    async ({ page, avancado }, use) => {
      const erros: string[] = [];
      // Só a primeira vez: o teste que troca o modo na tela não pode ter a escolha desfeita ao recarregar.
      await page.addInitScript((ligado) => {
        if (window.localStorage.getItem('vulto.avancado') === null) window.localStorage.setItem('vulto.avancado', JSON.stringify(ligado));
      }, avancado);
      page.on('pageerror', (e) => erros.push(`erro na página: ${e.message}`));
      page.on('console', (msg) => {
        if (msg.type() === 'error') erros.push(`console: ${msg.text()}`);
      });
      vigiarApi(page);
      page.on('response', (res) => {
        if (res.status() >= 500 && new URL(res.url()).pathname.startsWith('/api/')) {
          erros.push(`API ${res.status()}: ${res.request().method()} ${res.url()}`);
        }
      });
      await use(erros);
      expect(erros, 'erros durante o teste').toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

/** Título principal da página (o <h1> dentro do conteúdo). */
export const tituloDaPagina = (page: Page) => page.locator('main h1');

/** Cria um projeto pela API (mais rápido que pela tela) e devolve o id. `extra`: outros campos do pedido (ex.: canal, estilo). */
export const criarProjetoPelaApi = async (page: Page, tema: string, extra: Record<string, unknown> = {}): Promise<string> => {
  const res = await page.request.post('/api/projects', { data: { title: tema, topic: tema, autopilot: false, ...extra } });
  expect(res.ok(), await res.text()).toBeTruthy();
  const body = (await res.json()) as { project: { id: string } };
  return body.project.id;
};


/**
 * Espera a API ficar quieta: nenhuma chamada a /api/ em andamento por `quietoMs` seguidos. O padrão de 1,5 s passa
 * da espera de 1 s antes da nova tentativa do react-query (retry: 1 em main.tsx), então uma consulta que falha já
 * virou caixa de erro na tela quando a função volta.
 */
export const esperarApiQuieta = async (page: Page, quietoMs = 1_500, limiteMs = 20_000) => {
  const estado = atividadeDaApi.get(page);
  if (!estado) throw new Error('use o "test" de e2e/apoio.ts, que vigia a API');
  const inicio = Date.now();
  while (estado.abertas > 0 || Date.now() - estado.ultimaMudanca < quietoMs) {
    if (Date.now() - inicio > limiteMs) throw new Error(`a API não ficou quieta em ${limiteMs / 1000} s`);
    await page.waitForTimeout(100);
  }
};

/** Projeto com um trecho e uma cena gravados direto no documento (sem roteiro nem storyboard): a aba Cenas já abre
 * com os painéis do projeto. Devolve o id. */
export const criarProjetoComCenaPelaApi = async (page: Page, tema: string, extra: Record<string, unknown> = {}): Promise<string> => {
  const id = await criarProjetoPelaApi(page, tema, extra);
  const atual = await page.request.get(`/api/projects/${id}`);
  expect(atual.ok(), await atual.text()).toBeTruthy();
  const { doc } = (await atual.json()) as { doc: Record<string, unknown> & { primary_language: string } };
  const res = await page.request.put(`/api/projects/${id}/doc`, {
    data: {
      message: 'Cena de teste',
      doc: {
        ...doc,
        segments: [{ id: 'seg_e2e', role: 'hook', text: { [doc.primary_language]: tema } }],
        scenes: [{ id: 'scn_e2e', segment_id: 'seg_e2e', visual: { prompt: 'an old arcade cabinet glowing in the dark' } }],
      },
    },
  });
  expect(res.ok(), await res.text()).toBeTruthy();
  return id;
};

/* ---------- Vídeo de fundo simulado ---------- */

export type ModoDoFundo = 'off' | 'cards' | 'all';
/** O fundo no projeto: `mode` null segue o canal; `files` vazio usa os do canal; `dim` null, o do canal. */
export type FundoDoProjeto = { mode: ModoDoFundo | null; files: string[]; dim: number | null };
export type FundoDoCanal = { id: string; mode: ModoDoFundo; files: string[]; dim: number };

/**
 * Simula no navegador as rotas do vídeo de fundo de um projeto (`/api/projects/<id>/background…`): o envio de verdade
 * confere o vídeo com o FFmpeg. Guarda o estado como o servidor (o vídeo enviado entra na lista do projeto e liga o
 * fundo que estava desligado) e anota os pedidos para o teste conferir. `canal`: o fundo do canal do projeto.
 */
export const simularFundoDoProjeto = async (page: Page, projeto: string, inicio: { canal?: FundoDoCanal; fundo?: Partial<FundoDoProjeto> } = {}) => {
  const rota = `/api/projects/${projeto}/background`;
  const pasta = `uploads/${projeto}/background`;
  const canal = inicio.canal ?? null;
  const pedidos = {
    /** Corpo de cada PUT, na ordem, com a query string em `busca`. */
    salvos: [] as (FundoDoProjeto & { busca: string })[],
    /** Nomes dos arquivos de cada envio. */
    enviados: [] as string[][],
    apagados: [] as string[],
  };
  let fundo: FundoDoProjeto = { mode: null, files: [], dim: null, ...inicio.fundo };
  let arquivos: { name: string; size: number; path: string }[] = [];
  let versao = 1;
  // Espelho de `effective_background`: o projeto vence o canal; desligado ou sem arquivo, nada vale.
  const valendo = (f: FundoDoProjeto) => {
    const mode = f.mode ?? canal?.mode ?? 'off';
    const files = f.files.length ? f.files : (canal?.files ?? []);
    return mode === 'off' || !files.length ? null : { mode, files, dim: f.dim ?? canal?.dim ?? 0.25 };
  };
  const vista = () => ({
    override: fundo,
    channel_id: canal?.id ?? null,
    channel: canal ? { mode: canal.mode, files: canal.files, dim: canal.dim } : null,
    effective: valendo(fundo),
    files: arquivos,
    channel_files: (canal?.files ?? []).map((path) => ({ name: path.slice(path.lastIndexOf('/') + 1), size: 50_000_000, path })),
  });
  const gravou = () => ({ version: ++versao, job: null, notice: null, ...vista() });

  await page.route(`**${rota}**`, async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const resto = url.pathname.slice(rota.length);
    const metodo = req.method();
    if (metodo === 'GET' && resto === '') return route.fulfill({ json: vista() });
    if (metodo === 'PUT' && resto === '') {
      const corpo = req.postDataJSON() as FundoDoProjeto;
      pedidos.salvos.push({ ...corpo, busca: url.search });
      fundo = { mode: corpo.mode, files: corpo.files, dim: corpo.dim };
      return route.fulfill({ json: gravou() });
    }
    if (metodo === 'POST' && resto === '/files') {
      const corpo = req.postDataBuffer()?.toString('latin1') ?? '';
      const nomes = [...corpo.matchAll(/filename="([^"]+)"/g)].map((m) => m[1]);
      pedidos.enviados.push(nomes);
      arquivos = [...arquivos, ...nomes.map((name) => ({ name, size: 12_345_678, path: `${pasta}/${name}` }))];
      const files = [...new Set([...fundo.files, ...nomes.map((n) => `${pasta}/${n}`)])];
      const liga = valendo({ ...fundo, files, mode: null }) === null && (fundo.mode === null || fundo.mode === 'off');
      fundo = { ...fundo, files, mode: liga ? 'all' : fundo.mode };
      return route.fulfill({ json: { saved: nomes, ...gravou() } });
    }
    if (metodo === 'DELETE' && resto.startsWith('/files/')) {
      const nome = decodeURIComponent(resto.slice('/files/'.length));
      pedidos.apagados.push(nome);
      arquivos = arquivos.filter((a) => a.name !== nome);
      fundo = { ...fundo, files: fundo.files.filter((f) => f !== `${pasta}/${nome}`) };
      return route.fulfill({ json: gravou() });
    }
    return route.continue();
  });
  return pedidos;
};
