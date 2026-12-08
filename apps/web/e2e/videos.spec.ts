import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { Page } from '@playwright/test';
import { E2E_DATA_DIR } from './ambiente.mjs';
import { criarProjetoComCenaPelaApi, esperarApiQuieta, expect, test, tituloDaPagina } from './apoio';

// Meus vídeos, com o servidor de verdade: os arquivos são gravados na pasta de dados temporária dos testes, conferidos
// pelo ffprobe e analisados offline (a visão é a simulada: nada sai do computador).

type Video = {
  path: string;
  title: string;
  note: string;
  tags: string[];
  use_in_scenes: boolean;
  collection: string;
  used_in: { project_id: string; how: string }[];
};

const RASCUNHO = join(tmpdir(), `vulto-e2e-videos-${process.pid}`);
const ORFAO = 'prj_e2eapagado';
const PASTA_ORFA = join(E2E_DATA_DIR, 'uploads', ORFAO, 'acervo');

/** Vídeo de verdade, curto e com textura (VP8 em WebM: qualquer Chromium toca). Cada nome dá um conteúdo diferente. */
const gravar = (nome: string, segundos = 2): Buffer => {
  mkdirSync(RASCUNHO, { recursive: true });
  const arquivo = join(RASCUNHO, nome);
  const fonte = `testsrc2=size=320x180:rate=15:duration=${segundos}`;
  const saida = ['-c:v', 'libvpx', '-b:v', '300k', '-metadata', `comment=${nome}`, arquivo];
  execFileSync(process.env.VS_FFMPEG || 'ffmpeg', ['-y', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', fonte, ...saida]);
  return readFileSync(arquivo);
};

const listar = async (page: Page) => ((await (await page.request.get('/api/videos')).json()) as { items: Video[] }).items;

/** A análise roda em segundo plano (e segura o arquivo aberto): espera acabar. */
const esperarAnalise = (page: Page) =>
  expect
    .poll(
      async () => {
        const jobs = (await (await page.request.get('/api/jobs?limit=20')).json()) as { kind: string; status: string }[];
        return jobs.filter((j) => j.kind === 'video_library' && (j.status === 'queued' || j.status === 'running')).length;
      },
      { timeout: 60_000 },
    )
    .toBe(0);

const criarCanal = async (page: Page, nome: string): Promise<string> => {
  const res = await page.request.post('/api/channels', { data: { name: nome, niche: 'jogos' } });
  expect(res.ok(), await res.text()).toBeTruthy();
  return ((await res.json()) as { id: string }).id;
};

const enviarPelaApi = async (page: Page, nome: string, canal = ''): Promise<Video> => {
  const res = await page.request.post('/api/videos', { multipart: { channel_id: canal, files: { name: nome, mimeType: 'video/webm', buffer: gravar(nome) } } });
  expect(res.ok(), await res.text()).toBeTruthy();
  return ((await res.json()) as { saved: Video[] }).saved[0];
};

/** O erro de rede esperado (o navegador escreve no console) não reprova o teste; qualquer outro continua reprovando. */
const perdoar = (erros: string[], trecho: string) => {
  const esperados = erros.filter((e) => e.includes(trecho));
  expect(esperados.length, `esperava um erro com "${trecho}"`).toBeGreaterThan(0);
  erros.splice(0, erros.length, ...erros.filter((e) => !e.includes(trecho)));
};

// Um backend só para todos os testes: cada um começa com a biblioteca vazia.
test.beforeEach(async ({ page }) => {
  await esperarAnalise(page);
  for (const v of await listar(page)) {
    const res = await page.request.delete(`/api/videos?path=${encodeURIComponent(v.path)}&force=true`);
    expect(res.ok(), await res.text()).toBeTruthy();
  }
  rmSync(join(E2E_DATA_DIR, 'uploads', ORFAO), { recursive: true, force: true });
});

test.afterAll(() => {
  rmSync(RASCUNHO, { recursive: true, force: true });
  rmSync(join(E2E_DATA_DIR, 'uploads', ORFAO), { recursive: true, force: true });
});

const cartao = (page: Page, titulo: string | RegExp) => page.getByRole('list', { name: 'Vídeos', exact: true }).getByRole('button', { name: titulo });

test('a barra lateral leva aos Meus vídeos, que abre vazia e explica para que serve', async ({ page }) => {
  await page.goto('/');
  const barra = page.getByRole('complementary', { name: 'Barra lateral' });
  const link = barra.getByRole('link', { name: 'Meus vídeos', exact: true });
  await link.click();
  await expect(page).toHaveURL('/videos');
  await expect(tituloDaPagina(page)).toHaveText('Meus vídeos');
  await expect(page).toHaveTitle(/Meus vídeos · Offscreen/);
  await expect(page.getByRole('heading', { name: 'Traga seus gameplays e gravações' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Enviar vídeos' })).toBeVisible();
  await expect(page.getByLabel('Enviar para')).toHaveValue('');
  await expect(page.getByText(/projeto apagado/)).toHaveCount(0);
  // O item novo não empurrou os outros para fora da janela.
  await expect(barra.getByRole('link', { name: 'Configurações', exact: true })).toBeInViewport();
  await esperarApiQuieta(page);
  await expect(page.getByText(/Não foi possível/)).toHaveCount(0);
});

test('enviar mostra o andamento, recusa o que não é vídeo e põe o cartão na grade', async ({ page }) => {
  const canal = await criarCanal(page, 'Canal do envio e2e');
  await page.goto('/videos');
  await page.getByLabel('Enviar para').selectOption(canal);
  const escolha = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: 'Enviar vídeos' }).click();
  await (await escolha).setFiles([
    { name: 'agachamento-com-barra.webm', mimeType: 'video/webm', buffer: gravar('agachamento-com-barra.webm') },
    { name: 'notas.txt', mimeType: 'text/plain', buffer: Buffer.from('não é vídeo') },
  ]);
  const envios = page.getByRole('region', { name: 'Envios' });
  await expect(envios.getByText('Formato não aceito: use MP4, MOV, MKV, WebM ou M4V.')).toBeVisible();
  await expect(envios.getByRole('listitem').filter({ hasText: 'agachamento-com-barra.webm' })).toContainText('Pronto');
  await expect(envios.getByRole('status')).toHaveText('1 vídeo enviado, 1 não entrou');

  const novo = cartao(page, /Agachamento com barra/);
  await expect(novo).toContainText('0:02');
  await expect(novo).toContainText('Canal do envio e2e');
  await expect(novo).toContainText('Ainda não usado');
  expect(await listar(page)).toMatchObject([{ collection: canal, title: 'Agachamento com barra', use_in_scenes: true }]);
  // A análise roda sozinha depois do envio e avisa quando acaba.
  await expect(page.getByText('1 vídeo analisado')).toBeVisible({ timeout: 60_000 });

  await envios.getByRole('button', { name: 'Limpar' }).click();
  await expect(envios).toHaveCount(0);
  await page.reload();
  await expect(cartao(page, /Agachamento com barra/)).toBeVisible();
});

test('o arquivo que o servidor recusa fica na lista com o motivo e não entra na biblioteca', async ({ page, erros }) => {
  await page.goto('/videos');
  const escolha = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: 'Enviar vídeos' }).click();
  await (await escolha).setFiles({ name: 'falso.mp4', mimeType: 'video/mp4', buffer: Buffer.from('isto não é um vídeo') });
  const linha = page.getByRole('region', { name: 'Envios' }).getByRole('listitem');
  await expect(linha).toContainText('falso.mp4: não é um vídeo que abre.');
  await expect(linha.getByRole('button', { name: 'Tentar enviar falso.mp4 de novo' })).toBeVisible();
  await linha.getByRole('button', { name: 'Tirar falso.mp4 da lista' }).click();
  await expect(linha).toHaveCount(0);
  expect(await listar(page)).toEqual([]);
  perdoar(erros, '422');
});

test('soltar arquivos em qualquer lugar da página envia', async ({ page }) => {
  await page.goto('/videos');
  await expect(page.getByRole('heading', { name: 'Traga seus gameplays e gravações' })).toBeVisible();
  const dados = await page.evaluateHandle(
    (base64) => {
      const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
      const dt = new DataTransfer();
      dt.items.add(new File([bytes], 'solto.webm', { type: 'video/webm' }));
      return dt;
    },
    gravar('solto.webm').toString('base64'),
  );
  await page.locator('main').dispatchEvent('dragenter', { dataTransfer: dados });
  await expect(page.getByRole('heading', { name: 'Solte para enviar' })).toBeVisible();
  await page.locator('main').dispatchEvent('drop', { dataTransfer: dados });
  await expect(cartao(page, /Solto/)).toBeVisible();
});

test('o cartão toca mudo com o mouse e com o foco do teclado, e o painel abre com Enter', async ({ page }) => {
  await enviarPelaApi(page, 'corrida-na-praia.webm');
  await page.goto('/videos');
  const alvo = cartao(page, /Corrida na praia/);
  await expect(alvo).toBeVisible();
  await expect(alvo.locator('video')).toHaveCount(0);
  await alvo.hover();
  await expect(alvo.locator('video')).toHaveJSProperty('muted', true);
  await expect(alvo.locator('video')).toHaveJSProperty('paused', false);
  await page.mouse.move(5, 5);
  await expect(alvo.locator('video')).toHaveCount(0);

  // Só pelo teclado: o Tab chega no cartão, a prévia toca e o Enter abre; o Esc fecha e o foco volta para ele.
  await page.getByRole('group', { name: 'Filtrar por canal' }).getByRole('button', { name: /^Todos os canais/ }).focus();
  await page.keyboard.press('Tab');
  await expect(alvo).toBeFocused();
  await expect(alvo.locator('video')).toHaveJSProperty('muted', true);
  await page.keyboard.press('Enter');
  const painel = page.getByRole('dialog', { name: 'Corrida na praia' });
  await expect(painel.getByLabel('Título')).toBeFocused();
  await expect(painel.getByLabel('Vídeo Corrida na praia')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(painel).toHaveCount(0);
  await expect(alvo).toBeFocused();
});

test('o painel edita o vídeo, muda de canal e guarda o que a IA pode usar', async ({ page }) => {
  const canal = await criarCanal(page, 'Canal do painel e2e');
  await enviarPelaApi(page, 'treino-no-quintal.webm');
  await esperarAnalise(page);
  await page.goto('/videos');
  await cartao(page, /Treino no quintal/).click();
  const painel = page.getByRole('dialog');
  const salvar = painel.getByRole('button', { name: 'Salvar' });
  await expect(salvar).toBeDisabled();

  await painel.getByLabel('Título').fill('Treino do Jason');
  await painel.getByLabel('O que aparece neste vídeo').fill('barra e supino\nno fim da tarde');
  const etiquetas = painel.getByLabel('Etiquetas', { exact: true });
  await etiquetas.fill('GTA 6, #Jason,');
  await etiquetas.fill('repetida');
  await etiquetas.press('Enter'); // fecha a etiqueta, não salva o painel
  await painel.getByRole('button', { name: 'Tirar a etiqueta repetida' }).click();
  const uso = painel.getByRole('switch', { name: 'A IA pode usar nas cenas' });
  await expect(uso).toHaveAttribute('aria-checked', 'true');
  await uso.press('Space');
  await expect(uso).toHaveAttribute('aria-checked', 'false');
  await painel.getByLabel('Canal', { exact: true }).selectOption(canal);
  expect(await listar(page)).toMatchObject([{ title: 'Treino no quintal', collection: 'geral' }]); // nada gravado ainda

  // Fechar com mudanças pergunta antes.
  await page.keyboard.press('Escape');
  const descartar = page.getByRole('dialog', { name: 'Descartar as alterações?' });
  await descartar.getByRole('button', { name: 'Cancelar' }).click();
  await salvar.click();
  await expect(page.getByText('Vídeo salvo')).toBeVisible();
  await expect(painel.getByRole('heading', { name: 'Treino do Jason' })).toBeVisible();
  await expect(salvar).toBeDisabled();
  expect(await listar(page)).toMatchObject([
    {
      path: `library/videos/${canal}/treino-no-quintal.webm`,
      title: 'Treino do Jason',
      note: 'barra e supino\nno fim da tarde',
      tags: ['GTA 6', 'Jason'],
      use_in_scenes: false,
      collection: canal,
    },
  ]);
  await painel.getByRole('button', { name: 'Fechar', exact: true }).click();
  const salvo = cartao(page, /Treino do Jason/);
  await expect(salvo).toContainText('Canal do painel e2e');
  await expect(salvo).toContainText('fora das cenas');

  // O filtro fica no endereço, e o destino do envio segue o canal filtrado.
  await page.getByRole('group', { name: 'Filtrar por canal' }).getByRole('button', { name: /^Canal do painel e2e/ }).click();
  await expect(page).toHaveURL(new RegExp(`canal=${canal}`));
  await expect(page.getByLabel('Enviar para')).toHaveValue(canal);
  await page.reload();
  await expect(cartao(page, /Treino do Jason/)).toBeVisible();
});

test('usar de fundo no canal, e apagar o que está no fundo pergunta duas vezes', async ({ page, erros }) => {
  const nome = 'Canal do fundo dos vídeos e2e';
  const canal = await criarCanal(page, nome);
  const video = await enviarPelaApi(page, 'parkour.webm', canal);
  await esperarAnalise(page);
  await page.goto('/videos');
  await cartao(page, /Parkour/).click();
  const painel = page.getByRole('dialog', { name: 'Parkour' });
  await painel.getByRole('button', { name: 'Usar de fundo no canal' }).click();
  await expect(painel.getByText(`no fundo de ${nome}`)).toBeVisible();
  const fundo = async () => ((await (await page.request.get(`/api/channels/${canal}/background`)).json()) as { background: unknown }).background;
  expect(await fundo()).toEqual({ mode: 'all', files: [video.path], dim: 0.25 }); // sem enviar o arquivo de novo

  await painel.getByRole('button', { name: 'Apagar', exact: true }).click();
  await page.getByRole('dialog', { name: 'Apagar “Parkour”?' }).getByRole('button', { name: 'Apagar vídeo' }).click();
  const segunda = page.getByRole('dialog', { name: 'Este vídeo está no vídeo de fundo' });
  await expect(segunda.getByRole('listitem')).toHaveText([`Canal ${nome}`]);
  await segunda.getByRole('button', { name: 'Cancelar' }).click();
  expect(await listar(page)).toHaveLength(1);
  await painel.getByRole('button', { name: 'Apagar', exact: true }).click();
  await page.getByRole('dialog', { name: 'Apagar “Parkour”?' }).getByRole('button', { name: 'Apagar vídeo' }).click();
  await segunda.getByRole('button', { name: 'Apagar mesmo assim' }).click();
  await expect(page.getByText('Vídeo apagado')).toBeVisible();
  await expect(painel).toHaveCount(0);
  expect(await listar(page)).toEqual([]);
  expect(await fundo()).toEqual({ mode: 'all', files: [], dim: 0.25 });
  perdoar(erros, '409');
});

test('os vídeos de um projeto apagado aparecem no aviso e são copiados, sem mexer nos originais', async ({ page }) => {
  const canal = await criarCanal(page, 'Canal dos órfãos e2e');
  mkdirSync(PASTA_ORFA, { recursive: true });
  const originais = new Map(['supino-no-banco.webm', 'cozinha-geladeira.webm'].map((nome) => [nome, gravar(nome)]));
  for (const [nome, dados] of originais) writeFileSync(join(PASTA_ORFA, nome), dados);
  await page.goto('/videos');
  await expect(page.getByText('Achei 2 vídeos de um projeto apagado')).toBeVisible();
  await page.getByLabel('Canal que recebe os vídeos').selectOption(canal);
  await page.getByRole('button', { name: 'Trazer para cá' }).click();
  await expect(page.getByText('2 vídeos copiados para Canal dos órfãos e2e')).toBeVisible();
  await expect(cartao(page, /Supino no banco/)).toBeVisible();
  await expect(cartao(page, /Cozinha geladeira/)).toBeVisible();
  await expect(page.getByText(/projeto apagado/)).toHaveCount(0);
  for (const [nome, dados] of originais) expect(readFileSync(join(PASTA_ORFA, nome)).equals(dados)).toBe(true);
  await page.reload();
  await expect(cartao(page, /Supino no banco/)).toBeVisible();
  await expect(page.getByText(/projeto apagado/)).toHaveCount(0);

  // Um vídeo novo na pasta traz o aviso de volta; "Agora não" guarda a escolha.
  writeFileSync(join(PASTA_ORFA, 'novo.webm'), gravar('novo.webm'));
  await page.reload();
  await expect(page.getByText('Achei 1 vídeo de um projeto apagado')).toBeVisible();
  await page.getByRole('button', { name: 'Agora não' }).click();
  await expect(page.getByText(/projeto apagado/)).toHaveCount(0);
  await page.reload();
  await expect(cartao(page, /Supino no banco/)).toBeVisible();
  await expect(page.getByText(/projeto apagado/)).toHaveCount(0);
  expect(existsSync(join(PASTA_ORFA, 'novo.webm'))).toBe(true);
});

test('o vídeo de fundo do projeto e o do canal escolhem dos Meus vídeos, sem enviar de novo', async ({ page }) => {
  const nome = 'Canal do seletor e2e';
  const canal = await criarCanal(page, nome);
  const doCanal = await enviarPelaApi(page, 'fase-secreta.webm', canal);
  const geral = await enviarPelaApi(page, 'chefe-final.webm');
  await esperarAnalise(page);

  // No canal: o link para a biblioteca diz quantos vídeos há, e o seletor põe e tira.
  await page.goto('/canais');
  await page.getByRole('article', { name: nome }).getByRole('button', { name: `Vídeo de fundo do canal ${nome}` }).click();
  const painel = page.getByRole('dialog', { name: `Vídeo de fundo de “${nome}”` });
  await expect(painel.getByRole('link', { name: 'Meus vídeos (2)' })).toHaveAttribute('href', `/videos?canal=${canal}`);
  await painel.getByRole('button', { name: 'Escolher dos Meus vídeos' }).click();
  const opcoes = painel.getByRole('list', { name: 'Meus vídeos' });
  await expect(opcoes.getByRole('button')).toHaveCount(2);
  const opcao = opcoes.getByRole('button', { name: /Chefe final/ });
  await opcao.click();
  await expect(opcao).toHaveAttribute('aria-pressed', 'true');
  const escolhidos = painel.getByRole('list', { name: 'Vídeos do canal' });
  await expect(escolhidos.getByRole('listitem')).toContainText(['chefe-final.webm']);
  const fundoDoCanal = async () => ((await (await page.request.get(`/api/channels/${canal}/background`)).json()) as { background: unknown }).background;
  expect(await fundoDoCanal()).toEqual({ mode: 'all', files: [geral.path], dim: 0.25 });
  await escolhidos.getByRole('button', { name: 'Tirar chefe-final.webm do fundo' }).click();
  await expect(opcao).toHaveAttribute('aria-pressed', 'false');
  expect(await fundoDoCanal()).toEqual({ mode: 'all', files: [], dim: 0.25 });
  expect(await listar(page)).toHaveLength(2); // tirar do fundo não apaga

  // No projeto do canal.
  const projeto = await criarProjetoComCenaPelaApi(page, 'O chefe que ninguém vence', { channel_id: canal });
  await page.goto(`/projetos/${projeto}?aba=cenas`);
  const doProjeto = page.getByRole('region', { name: 'Vídeo de fundo' });
  await doProjeto.getByRole('button', { name: 'Configurar' }).click();
  await doProjeto.getByRole('button', { name: 'Escolher dos Meus vídeos' }).click();
  await doProjeto.getByRole('list', { name: 'Meus vídeos' }).getByRole('button', { name: /Fase secreta/ }).click();
  await expect(doProjeto.getByRole('list', { name: 'Vídeos do projeto' }).getByRole('listitem')).toContainText(['fase-secreta.webm']);
  const fundo = async () => ((await (await page.request.get(`/api/projects/${projeto}/background`)).json()) as { override: unknown }).override;
  expect(await fundo()).toEqual({ mode: null, files: [doCanal.path], dim: null }); // segue o modo do canal (ligado)
  await expect
    .poll(async () => (await listar(page)).find((v) => v.path === doCanal.path)?.used_in)
    .toEqual([{ project_id: projeto, title: 'O chefe que ninguém vence', how: 'fundo' }]);

  // E a tela diz onde o vídeo é usado.
  await page.goto('/videos');
  await expect(cartao(page, /Fase secreta/)).toContainText('Fundo de 1 projeto');

  // Um trecho dele numa cena: a cena ganha a cópia dela, e apagar avisa o que muda nos projetos.
  const anexo = await page.request.post(`/api/projects/${projeto}/scenes/scn_e2e/media`, { data: { via: 'video', video: geral.path, start_s: 0.5, dur_s: 1 } });
  expect(anexo.ok(), await anexo.text()).toBeTruthy();
  const { media } = (await anexo.json()) as { media: Record<string, unknown> };
  expect(media).toMatchObject({ kind: 'clip', tier: 'own', title: 'Chefe final', hold: true, mute: true, start_s: 0, dur_s: 1 });
  await page.reload();
  await expect(cartao(page, /Chefe final/)).toContainText('Em cenas de 1 projeto');
  await cartao(page, /Chefe final/).click();
  const doVideo = page.getByRole('dialog', { name: 'Chefe final' });
  await expect(doVideo.getByRole('region', { name: 'Onde é usado' }).getByRole('listitem')).toContainText(['O chefe que ninguém venceem cena']);
  await doVideo.getByRole('button', { name: 'Apagar', exact: true }).click();
  const apagar = page.getByRole('dialog', { name: 'Apagar “Chefe final”?' });
  await expect(apagar).toContainText('cada uma tem a cópia dela');
  await expect(apagar).toContainText('voltam a mostrar a imagem da cena');
  await apagar.getByRole('button', { name: 'Cancelar' }).click();
  expect(await listar(page)).toHaveLength(2);
});

test('com muitos vídeos a busca acha pelo título, pela nota e pelas etiquetas, sem acento', async ({ page }) => {
  for (const nome of ['um.webm', 'dois.webm', 'tres.webm', 'quatro.webm', 'cinco.webm', 'seis.webm']) await enviarPelaApi(page, nome);
  await esperarAnalise(page);
  await page.request.patch('/api/videos', { data: { path: 'library/videos/geral/dois.webm', note: 'pôr do sol na praia', tags: ['Vice City'] } });
  await page.goto('/videos');
  const grade = page.getByRole('list', { name: 'Vídeos', exact: true }).getByRole('listitem');
  await expect(grade).toHaveCount(6);
  const busca = page.getByRole('searchbox', { name: 'Buscar nos seus vídeos' });
  for (const termo of ['por do sol', 'vice', 'DOIS']) {
    await busca.fill(termo);
    await expect(grade).toHaveCount(1);
    await expect(grade).toContainText('Dois');
  }
  await busca.fill('nada disso');
  await expect(page.getByText('Nenhum vídeo com esse termo')).toBeVisible();
  await page.getByRole('button', { name: 'Mostrar todos' }).click();
  await expect(grade).toHaveCount(6);
});

for (const largura of [1024, 1440, 390]) {
  test(`cabe em ${largura} px de largura, sem rolagem para o lado`, async ({ page }) => {
    await page.setViewportSize({ width: largura, height: largura === 390 ? 844 : 900 });
    mkdirSync(PASTA_ORFA, { recursive: true });
    writeFileSync(join(PASTA_ORFA, 'um-nome-de-arquivo-bem-comprido-para-nao-caber-numa-linha-so-da-tela.webm'), gravar('comprido.webm'));
    await enviarPelaApi(page, 'a-b.webm');
    await page.goto('/videos');
    await expect(cartao(page, /A b/)).toBeVisible();
    await expect(page.getByText('Achei 1 vídeo de um projeto apagado')).toBeVisible();
    const sobra = () => page.locator('main').evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(await sobra()).toBeLessThanOrEqual(0);
    await cartao(page, /A b/).click();
    const painel = page.getByRole('dialog');
    await expect(painel.getByLabel('Título')).toBeVisible();
    expect(await painel.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  });
}
