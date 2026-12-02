import type { Page } from '@playwright/test';
import { criarProjetoPelaApi, esperarApiQuieta, expect, test } from './apoio';

// O modo simples (o padrão do app): menos telas na barra, a revisão das cenas com o vídeo tocando, o pedido à IA e o
// "Ajustar tudo". O resto dos testes roda no avançado, com todos os painéis à vista. Offline: a IA é a de regras e as
// lojas de jogos não respondem.
test.use({ avancado: false });

const FALA_1 = 'O gato viu o rato e o rato fugiu para o buraco da parede.';
const FALA_2 = 'Depois disso a casa ficou em silêncio por muito tempo.';

type Projeto = { doc: { scenes: { id: string; look: { brightness: number }; card: { headline: Record<string, string> } | null }[] }; project: { current_version: number }; jobs: { kind: string; status: string }[] };
const projeto = async (page: Page, id: string) => (await (await page.request.get(`/api/projects/${id}`)).json()) as Projeto;

/** Três cenas esperando a conferência (a parada das cenas ligada): nada foi narrado nem gerado ainda. */
const comCenasPorAprovar = async (page: Page, tema: string) => {
  const id = await criarProjetoPelaApi(page, tema);
  const { doc } = (await (await page.request.get(`/api/projects/${id}`)).json()) as { doc: Record<string, unknown> & { primary_language: string } };
  const lang = doc.primary_language;
  const cena = (n: number, trecho: string, part: number, parts: number, span: number, extra: Record<string, unknown> = {}) => ({
    id: `scn_${n}`,
    segment_id: trecho,
    part,
    parts,
    span,
    visual: { prompt: `a quiet old house, picture ${n}`, seed: n },
    ...extra,
  });
  const salvo = await page.request.put(`/api/projects/${id}/doc`, {
    data: {
      message: 'Cenas de teste',
      doc: {
        ...doc,
        script_approved: true,
        storyboard_approved: false,
        segments: [
          { id: 'seg_a', role: 'hook', text: { [lang]: FALA_1 } },
          { id: 'seg_b', role: 'body', text: { [lang]: FALA_2 } },
        ],
        scenes: [
          cena(1, 'seg_a', 0, 2, 5, { card: { headline: { [lang]: 'O RATO' } } }),
          cena(2, 'seg_a', 1, 2, 9, { kind: 'text', visual: { type: 'none' }, overlay_text: { [lang]: 'buraco da parede' } }),
          cena(3, 'seg_b', 0, 1, 10, { visual: { prompt: 'an empty house', seed: 3, ai_reason: 'conceito' } }),
        ],
      },
    },
  });
  expect(salvo.ok(), await salvo.text()).toBeTruthy();
  const portao = await page.request.patch(`/api/projects/${id}/settings`, { data: { gates: { storyboard: true } } });
  expect(portao.ok(), await portao.text()).toBeTruthy();
  return id;
};

const revisao = (page: Page) => page.getByRole('region', { name: 'Revisão das cenas' });
const cenas = (page: Page) => revisao(page).getByRole('list', { name: 'Cenas' }).locator('> li');
const caixa = (page: Page) => page.getByLabel('Peça uma mudança à IA');

const abrir = async (page: Page, id: string) => {
  await page.goto(`/projetos/${id}?aba=cenas`);
  await expect(cenas(page)).toHaveCount(3, { timeout: 30_000 });
};

/** O job do tipo terminou. */
const terminou = async (page: Page, id: string, kind: string) =>
  expect
    .poll(async () => (await projeto(page, id)).jobs.find((j) => j.kind === kind)?.status ?? 'nenhum', { timeout: 60_000, intervals: [500] })
    .toBe('done');

test('a barra mostra só o caminho do vídeo, e o resto está em "Mais telas"', async ({ page }) => {
  await page.goto('/');
  const barra = page.getByRole('complementary', { name: 'Barra lateral' });
  for (const nome of ['Projetos', 'Ideias', 'Agenda', 'Meus vídeos', 'Canais', 'Configurações']) await expect(barra.getByRole('link', { name: new RegExp(`^${nome}`) })).toBeVisible();
  await expect(barra.getByRole('link', { name: 'Radar' })).toHaveCount(0);
  await barra.getByRole('button', { name: 'Mais telas' }).click();
  await barra.getByRole('link', { name: 'Radar' }).click();
  await expect(page).toHaveURL(/\/radar/);
  // Abrir uma tela de lá mantém a lista aberta (a tela atual fica à vista).
  await expect(barra.getByRole('link', { name: 'Radar' })).toHaveAttribute('aria-current', 'page');

  await barra.getByRole('switch', { name: 'Modo avançado' }).click();
  await expect(barra.getByText('Gestão', { exact: true })).toBeVisible();
  await expect(barra.getByRole('button', { name: 'Mais telas' })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('switch', { name: 'Modo avançado' })).toHaveAttribute('aria-checked', 'true');
  await page.getByRole('switch', { name: 'Modo avançado' }).click();
  await expect(barra.getByText('Gestão', { exact: true })).toHaveCount(0);
});

test('a revisão das cenas cabe na tela, sem a parede de avisos, e já toca com som', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Revisão simples');
  await abrir(page, id);
  await expect(revisao(page).getByText('1. O gato viu o rato')).toBeVisible();
  await expect(cenas(page).nth(1).getByText('Sem imagem')).toBeVisible();
  for (const sumiu of ['Direção de arte deste vídeo', 'Cara de IA (antes de gastar cota)', 'Revisão da curadoria', 'Acervo de material real']) await expect(page.getByText(sumiu)).toHaveCount(0);
  // A cena 1 é imagem de IA sem motivo e a 2 é só texto; a 3 tem motivo.
  await expect(page.getByText('2 de 3 cenas ainda não mostram o assunto do vídeo')).toBeVisible();

  // Tudo (vídeo, pedido, cenas, voz, trilha e o botão do fim) numa tela de 900 px, sem rolar a página.
  await expect(page.getByRole('button', { name: 'Gerar 2 imagens' })).toBeInViewport();
  await expect(page.getByRole('group', { name: 'Voz do vídeo' })).toBeInViewport();
  await expect(page.getByRole('group', { name: 'Trilha do vídeo' })).toBeInViewport();
  await expect(caixa(page)).toBeInViewport();

  // O som de rascunho sai sozinho: sem aprovar nada e sem gerar imagem.
  await terminou(page, id, 'sound');
  await expect(page.getByText('Gravando a narração')).toHaveCount(0);
  const som = page.locator('audio[src*="mix"]').first();
  await expect(som).toHaveCount(1);
  await page.getByRole('button', { name: 'Tocar (espaço)' }).click();
  await expect.poll(() => som.evaluate((el: HTMLAudioElement) => !el.paused && !el.muted && el.currentTime > 0.2), { timeout: 15_000 }).toBeTruthy();
  const agora = await projeto(page, id);
  expect(agora.jobs.some((j) => j.kind === 'preview')).toBeFalsy();
  expect(agora.project.current_version).toBe(2); // o som não grava versão
});

test('a velocidade do vídeo vale para o som, pelo mouse e pelo teclado, e fica guardada', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Velocidade');
  await abrir(page, id);
  await terminou(page, id, 'sound');
  const som = page.locator('audio[src*="mix"]').first();
  await expect(som).toHaveCount(1);
  await page.getByRole('button', { name: 'Velocidade: 1x' }).click();
  await page.getByRole('menuitemradio', { name: '1,5x' }).click();
  await expect(page.getByRole('menu', { name: 'Velocidade' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Tocar (espaço)' }).click();
  await expect.poll(() => som.evaluate((el: HTMLAudioElement) => (el.paused ? 0 : el.playbackRate)), { timeout: 15_000 }).toBe(1.5);
  await page.getByRole('button', { name: 'Pausar (espaço)' }).click();

  // Pelo teclado: o menu abre na velocidade de agora, as setas andam nele e o Esc fecha sem mudar nada.
  const botao = page.getByRole('button', { name: 'Velocidade: 1,5x' });
  await botao.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('menuitemradio', { name: '1,5x' })).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('button', { name: 'Velocidade: 1,75x' })).toBeFocused();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu', { name: 'Velocidade' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Velocidade: 1,75x' })).toBeFocused();

  // Volta assim na próxima vez (nas Cenas e na Timeline).
  await page.reload();
  await expect(page.getByRole('button', { name: 'Velocidade: 1,75x' })).toBeVisible({ timeout: 30_000 });
  await page.goto(`/projetos/${id}/timeline`);
  await expect(page.getByRole('button', { name: 'Velocidade: 1,75x' })).toBeVisible({ timeout: 30_000 });
});

test('a Timeline de um projeto por aprovar também toca, e sem avisos técnicos', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Timeline com som');
  await page.goto(`/projetos/${id}/timeline`);
  await expect(page.locator('[data-scene="scn_1"]')).toBeVisible({ timeout: 30_000 });
  await terminou(page, id, 'sound');
  await expect(page.locator('audio[src*="mix"]').first()).toHaveCount(1);
  await expect(page.getByRole('link', { name: 'Gerar as imagens' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Criar vídeo' })).toHaveAttribute('href', `/projetos/${id}?aba=cenas`);
  await expect(page.getByRole('complementary', { name: 'Detalhes' }).getByText(/^Avisos \(/)).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Ajustar tudo' })).toBeVisible();
});

test('pedir em texto muda a cena, diz o que fez e dá para desfazer', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Pedido em texto');
  await abrir(page, id);
  await caixa(page).fill('deixa a cena 1 mais escura');
  await caixa(page).press('Enter');
  const feito = page.getByRole('status').filter({ hasText: 'Desfazer' });
  await expect(feito).toBeVisible({ timeout: 60_000 });
  await expect(caixa(page)).toHaveValue('');
  expect((await projeto(page, id)).doc.scenes.find((s) => s.id === 'scn_1')!.look.brightness).toBeLessThan(0);

  await feito.getByRole('button', { name: 'Desfazer' }).click();
  await expect(feito).toHaveCount(0);
  expect((await projeto(page, id)).doc.scenes.find((s) => s.id === 'scn_1')!.look.brightness).toBe(0);
});

test('o pedido pode valer só para a cena que está na tela', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Só esta cena');
  await abrir(page, id);
  await cenas(page).nth(2).getByRole('button').first().click();
  const so = page.getByRole('button', { name: 'Só na cena 3' });
  await so.click();
  await expect(so).toHaveAttribute('aria-pressed', 'true');
  await caixa(page).fill('mais clara');
  await page.getByRole('button', { name: 'Fazer', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Desfazer' })).toBeVisible({ timeout: 60_000 });
  const { doc } = await projeto(page, id);
  expect(doc.scenes.map((s) => s.look.brightness > 0)).toEqual([false, false, true]);
});

test('os pedidos prontos escrevem na caixa, e "tire os memes" não manda nada sozinho', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Pedidos prontos');
  await abrir(page, id);
  await page.getByRole('button', { name: 'Tire os memes' }).click();
  await expect(caixa(page)).toHaveValue('Tire os memes');
  await expect(caixa(page)).toBeFocused();
  await esperarApiQuieta(page);
  expect((await projeto(page, id)).jobs.some((j) => j.kind === 'scene_ai')).toBeFalsy();
  // Pedido vazio não vai.
  await caixa(page).fill('  ');
  await expect(page.getByRole('button', { name: 'Fazer', exact: true })).toBeDisabled();
});

test('"Ajustar tudo" sem material achado não estraga nada e diz por quê', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Ajuste sem rede');
  await abrir(page, id);
  await page.getByRole('button', { name: 'Ajustar tudo' }).click();
  await terminou(page, id, 'scene_ai');
  await expect(page.getByText('Não consegui mudar nada com o que achei.')).toBeVisible();
  await page.getByText(/observaç/).click();
  await expect(page.getByText(/não achei imagem que servisse/)).toBeVisible();
  expect((await projeto(page, id)).project.current_version).toBe(2);
});

test('clicar na cena leva o vídeo até ela e oferece trocar a imagem', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Trocar imagem');
  await abrir(page, id);
  const terceira = cenas(page).nth(2);
  await terceira.getByRole('button').first().click();
  await expect(terceira.getByRole('button', { name: 'Trocar imagem' })).toBeVisible();
  await expect(cenas(page).nth(0).getByRole('button', { name: 'Trocar imagem' })).toHaveCount(0);
  await terceira.getByRole('button', { name: 'Trocar imagem' }).click();
  const janela = page.getByRole('dialog', { name: 'Trocar a imagem da cena 3' });
  await expect(janela.getByText('O app ainda não achou material para este vídeo.')).toBeVisible();
  await janela.getByRole('button', { name: 'Meus vídeos' }).click();
  await expect(janela.getByText('Você ainda não enviou vídeos')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(janela).toHaveCount(0);
  await expect(terceira.getByRole('link', { name: 'Editar na Timeline' })).toHaveAttribute('href', `/projetos/${id}/timeline?cena=scn_3`);
});

test('as opções avançadas continuam lá, com os cortes e a conferência do áudio', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Painéis no simples');
  await abrir(page, id);
  await page.getByText('Opções avançadas').click();
  await expect(page.getByText('Acervo de material real')).toBeVisible();
  await expect(page.getByText('Planos e eventos da cena')).toBeVisible();
  await page.getByRole('tab', { name: 'Voz do rascunho' }).click();
  await expect(page.getByLabel('Usar a voz local grátis no rascunho')).toBeChecked();
  await terminou(page, id, 'sound');
  await page.getByRole('tab', { name: 'Conferir o áudio' }).click();
  await expect(page.getByRole('button', { name: 'Conferir o áudio (sem renderizar)' })).toBeEnabled();
  await page.getByText('Opções avançadas').click();
  await expect(page.getByText('Acervo de material real')).toHaveCount(0);
});

test('as cenas vão até o vídeo: gerar as imagens, conferir e criar', async ({ page }) => {
  test.setTimeout(240_000);
  const id = await comCenasPorAprovar(page, 'Das cenas ao vídeo');
  // O link da prévia de antes abre as cenas, que tocam o mesmo vídeo.
  await page.goto(`/projetos/${id}?aba=previa`);
  await expect(cenas(page)).toHaveCount(3, { timeout: 30_000 });
  for (const aba of ['Título e thumb', 'Roteiro', 'Cenas', 'Timeline', 'Vídeo']) await expect(page.getByRole('tab', { name: new RegExp(`^${aba}`) })).toBeVisible();
  await expect(page.getByRole('tab', { name: /Prévia/ })).toHaveCount(0);

  // Com imagem por gerar não há como gastar a voz: nem aqui, nem na aba Vídeo, nem pela API.
  await expect(page.getByRole('button', { name: 'Gerar 2 imagens' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Criar vídeo' })).toHaveCount(0);
  const negado = await page.request.post(`/api/projects/${id}/approve`, { data: { stage: 'video' } });
  expect(negado.status()).toBe(409);
  await page.getByRole('tab', { name: /^Vídeo/ }).click();
  await expect(page.getByText('Faltam 2 imagens de IA: gere e confira na aba Cenas.')).toBeVisible();
  await page.getByRole('button', { name: 'Conferir as cenas' }).click();

  await page.getByRole('button', { name: 'Gerar 2 imagens' }).click();
  await terminou(page, id, 'preview');
  await expect(page.getByRole('button', { name: 'Criar vídeo' })).toBeEnabled({ timeout: 30_000 });
  await expect(page.getByText('Pronto para criar o vídeo')).toBeVisible();
  expect((await projeto(page, id)).jobs.some((j) => j.kind === 'render')).toBeFalsy();

  // Criar o vídeo aprova o que está na tela, começa o render e leva à aba dele (o render em si fica fora do teste).
  const pedidos: unknown[] = [];
  await page.route(`**/api/projects/${id}/approve`, (route) => {
    pedidos.push(route.request().postDataJSON());
    return route.fulfill({ json: { version: 3, job: null } });
  });
  await page.getByRole('button', { name: 'Criar vídeo' }).click();
  await expect(page).toHaveURL(/aba=video/);
  expect(pedidos).toEqual([{ stage: 'video', continue_pipeline: true }]);
  await expect(page.getByText('As cenas estão prontas.')).toBeVisible();
});

test('a voz e a trilha se escolhem nas cenas, e o som sai de novo sozinho', async ({ page }) => {
  test.setTimeout(150_000);
  const id = await comCenasPorAprovar(page, 'Voz e trilha');
  await abrir(page, id);
  await terminou(page, id, 'sound');
  await page.getByRole('button', { name: 'Trocar a voz' }).click();
  const voz = page.getByRole('dialog', { name: 'Voz do vídeo' });
  await expect(voz.getByText('Voz do vídeo final:')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(voz).toHaveCount(0);

  await page.getByRole('button', { name: 'Trocar a trilha' }).click();
  const trilha = page.getByRole('dialog', { name: 'Trilha do vídeo' });
  await expect(trilha.getByRole('button', { name: /^Automática/ })).toHaveAttribute('aria-pressed', 'true');
  await trilha.getByRole('button', { name: 'Sem música' }).click();
  await expect(trilha.getByRole('button', { name: 'Sem música' })).toHaveAttribute('aria-pressed', 'true');
  await trilha.getByRole('button', { name: 'Fechar' }).click();
  await expect(page.getByRole('group', { name: 'Trilha do vídeo' }).getByText('Sem música')).toBeVisible();
  // O som com a escolha nova sai sozinho: nada é aprovado e nenhuma imagem é gerada.
  const jobs = async () => (await projeto(page, id)).jobs;
  await expect.poll(async () => (await jobs()).filter((j) => j.kind === 'sound' && j.status === 'done').length, { timeout: 60_000, intervals: [500] }).toBe(2);
  expect((await jobs()).some((j) => j.kind === 'preview' || j.kind === 'autopilot')).toBeFalsy();
});

test('capa só com material oficial avisa que está sem imagem, e o botão resolve', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Capa oficial');
  // A única imagem do vídeo é um quadro oficial (claro, com contraste e em pé); o pacote travado ficou no degradê.
  await page.goto('/');
  const png = await page.evaluate(() => {
    const tela = document.createElement('canvas');
    [tela.width, tela.height] = [900, 1600];
    const c = tela.getContext('2d')!;
    c.fillStyle = '#3fbf5f';
    c.fillRect(0, 0, 900, 1600);
    c.fillStyle = '#101010';
    c.fillRect(0, 1100, 900, 500);
    return tela.toDataURL('image/png').split(',')[1];
  });
  const anexo = await page.request.post(`/api/projects/${id}/scenes/scn_1/media/upload`, {
    multipart: { file: { name: 'quadro.png', mimeType: 'image/png', buffer: Buffer.from(png, 'base64') }, kind: 'official', credit: 'Estúdio Teste', editorial: 'true' },
  });
  expect(anexo.ok(), await anexo.text()).toBeTruthy();
  const { doc } = (await (await page.request.get(`/api/projects/${id}`)).json()) as { doc: Record<string, unknown> };
  const layers = { template: 'livre', background: { kind: 'gradient', ref: 'vice' }, text: { words: 'UMA TARDE', pos: 'center' }, logo: 'none' };
  const salvo = await page.request.put(`/api/projects/${id}/doc`, {
    data: {
      message: 'Pacote de teste',
      doc: { ...doc, package: { candidates: [{ id: 'pkc_e2e', title: 'Título', thumb_text: 'UMA TARDE', layers }], chosen_id: 'pkc_e2e', locked: true } },
    },
  });
  expect(salvo.ok(), await salvo.text()).toBeTruthy();

  const aviso = page.getByText('A capa está sem imagem');
  await page.goto(`/projetos/${id}?aba=video`);
  await expect(aviso).toBeVisible({ timeout: 30_000 });
  await page.getByRole('tab', { name: /^Título e thumb/ }).click();
  await expect(aviso).toBeVisible();
  await expect(page.getByText(/material oficial \(Estúdio Teste\)/)).toBeVisible();

  await page.getByRole('button', { name: 'Usar imagem oficial' }).click();
  await expect(page.getByText('Capa com a imagem oficial (Estúdio Teste)')).toBeVisible({ timeout: 30_000 });
  await expect(aviso).toHaveCount(0);
  await terminou(page, id, 'package_thumbs');
  const miniaturas = page.waitForResponse((r) => r.url().includes(`/projects/${id}/thumbs?`) && r.ok());
  await page.getByRole('tab', { name: /^Vídeo/ }).click();
  expect(((await (await miniaturas).json()) as { cover: { state: string } }).cover.state).toBe('official');
  await expect(page.getByText('Miniaturas (teste A/B)')).toBeVisible();
  await expect(aviso).toHaveCount(0);

  // Dá para voltar atrás, e aí o aviso volta com o botão.
  await page.getByRole('tab', { name: /^Título e thumb/ }).click();
  await page.getByRole('button', { name: 'Tirar da capa' }).click();
  await expect(page.getByRole('button', { name: 'Usar imagem oficial' })).toBeVisible({ timeout: 30_000 });
  await terminou(page, id, 'package_thumbs');

  // O estilo que libera (Games): sem clicar em nada a capa já usa a imagem, sem o aviso de risco antes dela, e a prévia
  // de antes (o degradê) se refaz sozinha ao abrir a aba.
  type ComPacote = { doc: Record<string, unknown> & { thumbnail: Record<string, unknown>; package: { candidates: { image: string }[] } } };
  const atual = async () => ((await (await page.request.get(`/api/projects/${id}`)).json()) as ComPacote).doc;
  const antes = await atual();
  const degrade = antes.package.candidates[0].image;
  const pelo = await page.request.put(`/api/projects/${id}/doc`, {
    data: { message: 'Estilo libera', doc: { ...antes, style_overrides: { thumbnail: { allow_editorial: true } }, thumbnail: { ...antes.thumbnail, allow_editorial: null } } },
  });
  expect(pelo.ok(), await pelo.text()).toBeTruthy();
  await page.goto(`/projetos/${id}?aba=titulo-thumb`);
  await expect(page.getByText('Capa com a imagem oficial (Estúdio Teste)')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/Material oficial liberado neste/)).toHaveCount(0);
  await expect.poll(async () => (await atual()).package.candidates[0].image, { timeout: 60_000, intervals: [500] }).not.toBe(degrade);
  await terminou(page, id, 'package_thumbs');
  const refeitas = (await projeto(page, id)).jobs.filter((j) => j.kind === 'package_thumbs').length;
  await page.reload();
  await expect(page.getByText('Capa com a imagem oficial (Estúdio Teste)')).toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(1_500);
  expect((await projeto(page, id)).jobs.filter((j) => j.kind === 'package_thumbs').length).toBe(refeitas); // uma vez só
});

test('o roteiro tem um pedido à IA que muda a fala e desfaz', async ({ page }) => {
  const id = await comCenasPorAprovar(page, 'Pedido no roteiro');
  await page.route('**/edit/propose', (route) =>
    route.fulfill({
      json: {
        summary: 'Encurtei a segunda frase.',
        ops: [
          { op: 'update_segment_text', segment_id: 'seg_b', lang: 'pt-BR', text: 'Depois, silêncio.', reason: '' },
          { op: 'set_scene_look', scene_id: 'scn_1', brightness: 0.5, reason: '' },
        ],
        rejected: [],
        estimate: null,
        provider: 'mock',
        base_version: 2,
      },
    }),
  );
  await page.goto(`/projetos/${id}?aba=roteiro`);
  await page.getByLabel('Peça uma mudança no roteiro').fill('encurte a segunda frase');
  await page.getByRole('button', { name: 'Fazer', exact: true }).click();
  await expect(page.getByText('Encurtei a segunda frase.')).toBeVisible();
  await expect(page.getByText('Depois, silêncio.')).toBeVisible();
  // Só a fala muda por aqui: o resto da proposta não entra.
  expect((await projeto(page, id)).doc.scenes[0].look.brightness).toBe(0);
  await page.getByRole('button', { name: 'Desfazer' }).click();
  await expect(page.getByText(FALA_2)).toBeVisible();
});
