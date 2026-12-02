import type { Locator, Page } from '@playwright/test';
import { criarProjetoComCenaPelaApi, esperarApiQuieta, expect, test } from './apoio';

// As abas do projeto no celular: a barra de abas rola por dentro, e a página nunca rola para o lado. O projeto do teste
// junta o que já esticou a página: o selo "(vídeo pronto)" (só para leitor de tela, ele escapava do corte da barra), o
// vídeo deitado (a altura mínima do player virava largura) e nomes e endereços compridos, sem espaço para quebrar.

const TRILHA = 'uma-faixa-de-nome-bem-comprido-para-nao-caber-numa-linha-so-da-tela-do-celular';
const ENDERECO = `https://commons.wikimedia.org/wiki/File:${'Um_arquivo_de_nome_comprido_'.repeat(2)}.jpg`; // o crédito vai até 120 letras

type Resposta = { project: { current_version: number }; outputs: Record<string, unknown>; jobs: Record<string, unknown>[] };

/** Muda a resposta do projeto no caminho: o render e as falhas de verdade não acontecem nos testes. */
const mudarResposta = (page: Page, id: string, mudar: (projeto: Resposta) => void) =>
  page.route(`**/api/projects/${id}`, async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const resposta = await route.fetch();
    const json = (await resposta.json()) as Resposta;
    mudar(json);
    return route.fulfill({ response: resposta, json });
  });

/** Quanto o conteúdo passa da largura da tela. */
const sobra = (page: Page) => page.locator('main').evaluate((el) => el.scrollWidth - el.clientWidth);

const projetoComVideoPronto = async (page: Page): Promise<string> => {
  const id = await criarProjetoComCenaPelaApi(page, 'O elevador que só parava no andar errado', { style_id: 'curiosidades-longo' });
  // Qualquer imagem serve (com 320 px ou mais): uma foto da própria tela.
  const anexo = await page.request.post(`/api/projects/${id}/scenes/scn_e2e/media/upload`, {
    multipart: { credit: ENDERECO, file: { name: 'foto.png', mimeType: 'image/png', buffer: await page.screenshot() } },
  });
  expect(anexo.ok(), await anexo.text()).toBeTruthy();
  const { doc } = (await (await page.request.get(`/api/projects/${id}`)).json()) as { doc: Record<string, unknown> };
  const salvo = await page.request.put(`/api/projects/${id}/doc`, {
    data: { message: 'Trilha de teste', doc: { ...doc, script_approved: true, music: [{ track: `tensao/${TRILHA}.mp3` }] } },
  });
  expect(salvo.ok(), await salvo.text()).toBeTruthy();
  await mudarResposta(page, id, (projeto) => {
    projeto.outputs.final = { mode: 'final', langs: {}, generated: {}, reused: {}, cost_usd: 0, preview_only_providers: [], version: projeto.project.current_version };
  });
  return id;
};

/** As abas e o que prova que o conteúdo de cada uma já está na tela (medir antes disso não acharia nada). */
const ABAS: [nome: string, pronto: (painel: Locator, avancado: boolean) => Locator][] = [
  ['Título e thumb', (painel) => painel.getByRole('button', { name: 'Gerar pacote' })],
  ['Roteiro', (painel) => painel.getByText('Trecho 1', { exact: true })],
  // No avançado, cena por cena fica aberto embaixo da revisão, com o crédito da imagem.
  ['Cenas', (painel, avancado) => (avancado ? painel.getByText(`Na descrição: ${ENDERECO}`) : painel.getByRole('group', { name: 'Trilha do vídeo' }).getByText(TRILHA))],
  ['Vídeo', (painel) => painel.getByText(ENDERECO)],
  ['Versões', (painel) => painel.getByText('Trilha de teste', { exact: true })],
];

for (const avancado of [false, true]) {
  test.describe(`no modo ${avancado ? 'avançado' : 'simples'}`, () => {
    test.use({ avancado });

    for (const largura of [375, 390]) {
      test(`as abas do projeto cabem em ${largura} px de largura, sem rolagem para o lado`, async ({ page }) => {
        await page.setViewportSize({ width: largura, height: 844 });
        const id = await projetoComVideoPronto(page);
        await page.goto(`/projetos/${id}?aba=roteiro`);
        const barra = page.getByRole('tablist', { name: 'Etapas do projeto' });
        const painel = page.locator('[id^="projeto-painel-"]');
        await expect(barra.getByRole('tab', { name: /^Vídeo/ })).toContainText('(vídeo pronto)');

        for (const [nome, pronto] of ABAS) {
          const aba = barra.getByRole('tab', { name: new RegExp(`^${nome}`) });
          await aba.click();
          await expect(aba).toHaveAttribute('aria-selected', 'true');
          // A barra rola até a aba aberta: nenhuma fica escondida (a fração de pixel da borda não conta).
          await expect(aba).toBeInViewport({ ratio: 0.95 });
          await expect(pronto(painel, avancado)).toBeVisible();
          await esperarApiQuieta(page);
          expect(await sobra(page), `aba ${nome}`).toBeLessThanOrEqual(0);
        }

        // A Timeline é outra tela, mas abre por uma aba.
        await barra.getByRole('tab', { name: 'Timeline' }).click();
        await expect(page.getByRole('region', { name: 'Timeline' })).toBeVisible();
        await esperarApiQuieta(page);
        expect(await sobra(page), 'aba Timeline').toBeLessThanOrEqual(0);
      });
    }
  });
}

test('a trilha de etapas com uma falha rola por dentro, sem alargar a página no celular', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 844 });
  const id = await criarProjetoComCenaPelaApi(page, 'A escada que descia para cima');
  await mudarResposta(page, id, (projeto) => {
    const falha = { id: 'job_e2e', kind: 'package', project_id: id, status: 'failed', progress: 1, message: '', error: 'Falhou', payload: {}, result: {} };
    projeto.jobs = [{ ...falha, created_at: null, started_at: null, finished_at: null }];
  });
  await page.goto(`/projetos/${id}?aba=versoes`);
  // A etapa com erro e a atual mostram o nome por extenso: a trilha não cabe e rola sozinha.
  const trilha = page.getByRole('list', { name: 'Etapas' });
  await expect(trilha).toContainText('(com erro)');
  expect(await trilha.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeGreaterThan(0);
  expect(await sobra(page)).toBeLessThanOrEqual(0);
});
