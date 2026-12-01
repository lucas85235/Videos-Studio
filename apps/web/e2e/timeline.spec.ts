import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { Page } from '@playwright/test';
import { criarProjetoPelaApi, esperarApiQuieta, expect, test } from './apoio';

// A tela Timeline (`/projetos/:id/timeline`), com as imagens e o rascunho gerados offline (voz e imagens de teste): nada
// sai do computador. Cada teste cria o próprio projeto.

const TRECHO_1 = 'O gato viu o rato e o rato fugiu para o buraco da parede.';
const TRECHO_2 = 'Depois disso a casa ficou em silêncio por muito tempo.';

type Visao = {
  version: number;
  scenes: { id: string; n: number; kind: string; prov: string; range: [number, number]; overlay: string; card: Record<string, string>; fx: { i: number; type: string; at: string }[]; material: { type: string; title?: string } }[];
  audio: { synced: boolean; stale: string[]; preview_version: number | null };
  background: { mode: string } | null;
};

/** O servidor fecha a conexão parada depois de 5 s; se o pedido cai bem nessa hora, vem um ECONNRESET: tenta de novo. */
const visao = async (page: Page, id: string): Promise<Visao> => {
  const ler = async () => (await (await page.request.get(`/api/projects/${id}/editor`)).json()) as Visao;
  return ler().catch(ler);
};

const cena = (id: string, trecho: string, part: number, parts: number, span: number, extra: Record<string, unknown> = {}) => ({
  id,
  segment_id: trecho,
  part,
  parts,
  span,
  visual: { prompt: `a quiet old house, picture ${id}`, seed: part + 1 },
  ...extra,
});

/** Projeto com 4 cenas em 2 trechos e, se pedido, as imagens e o rascunho prontos. */
const projetoComCenas = async (page: Page, tema: string, pronto = true, fala = TRECHO_1): Promise<string> => {
  const id = await criarProjetoPelaApi(page, tema);
  const { doc } = (await (await page.request.get(`/api/projects/${id}`)).json()) as { doc: Record<string, unknown> & { primary_language: string } };
  const lang = doc.primary_language;
  const salvo = await page.request.put(`/api/projects/${id}/doc`, {
    data: {
      message: 'Cenas de teste',
      doc: {
        ...doc,
        storyboard_approved: true,
        segments: [
          { id: 'seg_a', role: 'hook', text: { [lang]: fala } },
          { id: 'seg_b', role: 'body', text: { [lang]: TRECHO_2 } },
        ],
        scenes: [
          cena('scn_1', 'seg_a', 0, 2, 5, { mark: { role: 'hook', emphasis: ['rato'], origin: 'user' } }),
          cena('scn_2', 'seg_a', 1, 2, 9, { fx: [{ type: 'punch', at: 'fugiu', params: { scale: 1.2 }, origin: 'user' }] }),
          cena('scn_3', 'seg_b', 0, 2, 5, { card: { headline: { [lang]: 'SILÊNCIO' } } }),
          cena('scn_4', 'seg_b', 1, 2, 5, { kind: 'stat', visual: { type: 'none' }, card: { value: { [lang]: '40 anos' }, label: { [lang]: 'sem ninguém' } } }),
        ],
      },
    },
  });
  expect(salvo.ok(), await salvo.text()).toBeTruthy();
  if (pronto) {
    const job = (await (await page.request.post(`/api/projects/${id}/jobs`, { data: { kind: 'preview', payload: {} } })).json()) as { id: string };
    await expect
      .poll(async () => ((await (await page.request.get(`/api/jobs/${job.id}`)).json()) as { status: string }).status, { timeout: 120_000, intervals: [500] })
      .toBe('done');
  }
  return id;
};

const abrir = async (page: Page, id: string) => {
  await page.goto(`/projetos/${id}/timeline`);
  await expect(page.locator('[data-scene="scn_1"]')).toBeVisible({ timeout: 30_000 });
};

const bloco = (page: Page, id: string) => page.locator(`[data-scene="${id}"]`);
const detalhes = (page: Page) => page.getByRole('complementary', { name: 'Detalhes' });

test('a aba Timeline leva à tela cheia, com cenas, textos e detalhes', async ({ page }) => {
  test.setTimeout(180_000);
  const id = await projetoComCenas(page, 'Timeline: abrir');
  await page.goto(`/projetos/${id}?aba=cenas`);
  const aba = page.getByRole('tab', { name: 'Timeline' });
  await expect(aba).toBeEnabled();
  // A seta só leva o foco até ela: quem abre é o clique ou o Enter.
  await page.getByRole('tab', { name: /^Cenas/ }).press('ArrowRight');
  await expect(aba).toBeFocused();
  await expect(page).toHaveURL(/aba=cenas/);
  await aba.press('Enter');
  await expect(page).toHaveURL(new RegExp(`/projetos/${id}/timeline$`));
  await expect(page.getByRole('complementary', { name: 'Barra lateral' })).toHaveCount(0);
  await expect(page.locator('[data-scene]')).toHaveCount(4);
  await expect(page.getByText('Tudo em dia')).toBeVisible();
  await expect(page.getByRole('button', { name: /^Faixa do topo: SILÊNCIO/ })).toBeVisible();

  // Sem seleção, o resumo; com uma cena, só os controles dela.
  await expect(detalhes(page).getByRole('heading', { name: 'Vídeo' })).toBeVisible();
  await bloco(page, 'scn_2').click();
  await expect(detalhes(page).getByRole('heading', { name: 'Cena 2' })).toBeVisible();
  await expect(page.getByText('Cena 2 de 4')).toBeVisible();
  await expect(detalhes(page).getByText('“e o rato fugiu para o buraco da parede.”')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(detalhes(page).getByRole('heading', { name: 'Vídeo' })).toBeVisible();

  // Simples mostra as faixas do dia a dia; Completo, todas.
  await expect(page.locator('[data-track]')).toHaveCount(6);
  await page.getByRole('button', { name: 'Completo' }).click();
  await expect(page.locator('[data-track]')).toHaveCount(9);
  await expect(page.getByRole('button', { name: /^Punch/ })).toBeVisible();
  await page.getByRole('button', { name: 'Simples' }).click();

  await page.getByRole('link', { name: 'Projeto' }).click();
  await expect(page).toHaveURL(new RegExp(`/projetos/${id}\\?aba=cenas`));

  // Das cenas, o link já abre na cena que está na tela.
  await page.goto(`/projetos/${id}/timeline?cena=scn_3`);
  await expect(detalhes(page).getByRole('heading', { name: 'Cena 3' })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText('Cena 3 de 4')).toBeVisible();
});

test('mover o corte, dividir e apagar mexem na hora, e o desfazer volta', async ({ page }) => {
  test.setTimeout(300_000);
  const id = await projetoComCenas(page, 'Timeline: cortes');
  await abrir(page, id);
  const faixas = async () => (await visao(page, id)).scenes.map((s) => s.range);
  const inicio = await faixas();
  expect(inicio).toEqual([[0, 5], [5, 14], [0, 5], [5, 10]]);

  // Arrastar a borda: gruda na palavra. O começo de cada trecho da fala não tem borda.
  await expect(page.locator('.ed-cut')).toHaveCount(2);
  const borda = page.getByRole('button', { name: /^Corte entre as cenas 1 e 2/ });
  const caixa = await borda.boundingBox();
  if (!caixa) throw new Error('borda fora da tela');
  await page.mouse.move(caixa.x + caixa.width / 2, caixa.y + 30);
  await page.mouse.down();
  await page.mouse.move(caixa.x + 60, caixa.y + 30, { steps: 5 });
  await expect(page.getByText(/^corta em “/)).toBeVisible();
  await page.mouse.up();
  await expect.poll(async () => (await faixas())[0][1]).toBeGreaterThan(5);
  await page.keyboard.press('Control+z');
  await expect.poll(faixas).toEqual(inicio);

  // Pelo teclado: uma palavra por seta, e as setas seguidas gravam uma vez só.
  await esperarApiQuieta(page, 500);
  await borda.focus();
  const versao = (await visao(page, id)).version;
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowRight');
  await expect.poll(async () => (await faixas())[0]).toEqual([0, 4]);
  expect((await visao(page, id)).version).toBe(versao + 1);
  await page.keyboard.press('Control+z');
  await expect.poll(faixas).toEqual(inicio);
  await page.keyboard.press('Control+y');
  await expect.poll(async () => (await faixas())[0]).toEqual([0, 4]);
  await page.keyboard.press('Control+z');
  await expect.poll(faixas).toEqual(inicio);

  // Dividir no cursor e apagar a parte nova: a vizinha cobre a fala.
  await bloco(page, 'scn_2').click();
  await page.getByRole('slider', { name: 'Zoom da timeline' }).fill('40');
  await page.getByRole('button', { name: 'Dividir' }).click();
  await expect(page.locator('[data-scene]')).toHaveCount(5);
  await expect(page.getByText(/^Cena 2 dividida em “/)).toBeVisible();
  await page.keyboard.press('Delete');
  await expect(page.locator('[data-scene]')).toHaveCount(4);
  expect(await faixas()).toEqual(inicio);

  // A primeira cena do trecho, apagada: a seguinte cobre.
  await bloco(page, 'scn_1').click();
  await page.keyboard.press('Delete');
  await expect(page.locator('[data-scene]')).toHaveCount(3);
  await expect(page.getByText('A cena 2 agora cobre a fala dela.')).toBeVisible();
  await page.getByRole('button', { name: 'Desfazer', exact: true }).click();
  await expect(page.locator('[data-scene]')).toHaveCount(4);

  // Editar nunca gera imagem sozinho: no máximo o som de rascunho sai de novo, sem o aviso de pronto a cada vez.
  await expect(page.getByText('Tudo em dia')).toBeVisible({ timeout: 120_000 });
  const { jobs } = (await (await page.request.get(`/api/projects/${id}`)).json()) as { jobs: { kind: string }[] };
  expect(jobs.filter((j) => j.kind === 'preview')).toHaveLength(1);
  await expect(page.getByText('Imagens prontas', { exact: true })).toHaveCount(0);
});

test('texto da tela, efeito e busca', async ({ page }) => {
  test.setTimeout(180_000);
  const id = await projetoComCenas(page, 'Timeline: textos e efeitos');
  await abrir(page, id);
  const cenaDe = async (cenaId: string) => {
    const achada = (await visao(page, id)).scenes.find((s) => s.id === cenaId);
    if (!achada) throw new Error(`sem a cena ${cenaId}`);
    return achada;
  };

  await page.getByRole('button', { name: /^Faixa do topo: SILÊNCIO/ }).click();
  const campo = detalhes(page).getByLabel('Faixa do topo');
  await expect(campo).toHaveValue('SILÊNCIO');
  await campo.fill('A CASA VAZIA');
  await campo.press('Enter');
  await expect(page.getByRole('button', { name: /^Faixa do topo: A CASA VAZIA/ })).toBeVisible();
  expect((await cenaDe('scn_3')).card.headline).toBe('A CASA VAZIA');

  // Um texto que pula na palavra do cursor, e depois em outra palavra.
  await bloco(page, 'scn_1').click();
  await detalhes(page).getByText('Pôr um efeito no cursor').click();
  await detalhes(page).getByRole('button', { name: 'Texto que pula' }).click();
  await expect(detalhes(page).getByRole('heading', { name: 'Texto que pula' })).toBeVisible();
  await detalhes(page).getByLabel('Texto', { exact: true }).fill('MIAU');
  await detalhes(page).getByLabel('Texto', { exact: true }).press('Enter');
  await detalhes(page).getByLabel('Entra na palavra').selectOption({ label: await detalhes(page).getByLabel('Entra na palavra').locator('option', { hasText: 'viu' }).innerText() });
  await expect.poll(async () => (await cenaDe('scn_1')).fx.map((f) => [f.type, f.at])).toEqual([['text_pop', 'viu']]);
  await expect(page.getByRole('button', { name: /^Texto que pula: MIAU/ })).toBeVisible();

  // Efeito apagado some da tela e o desfazer traz de volta.
  await bloco(page, 'scn_2').click();
  await detalhes(page).getByRole('button', { name: /Punch/ }).click();
  await page.keyboard.press('Delete');
  await expect.poll(async () => (await cenaDe('scn_2')).fx.length).toBe(0);
  await page.keyboard.press('Control+z');
  await expect.poll(async () => (await cenaDe('scn_2')).fx.length).toBe(1);

  // Busca na fala leva à cena.
  await page.keyboard.press('Control+f');
  await page.keyboard.type('silêncio');
  await expect(page.getByText('a casa ficou em silêncio', { exact: false }).first()).toBeVisible();
  await page.keyboard.press('Enter');
  await expect(detalhes(page).getByRole('heading', { name: 'Cena 4' })).toBeVisible();
});

test('meme arrastado entra na palavra, o som se atualiza sozinho e apagar leva o som junto', async ({ page }) => {
  test.setTimeout(240_000);
  // Um PNG de 1 px basta: o que se confere é a edição, não o desenho.
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');
  const envio = await page.request.post('/api/library/memes', {
    multipart: { file: { name: 'susto.png', mimeType: 'image/png', buffer: png }, license: 'own', tags: 'choque', lib_id: 'susto-e2e' },
  });
  if (!envio.ok()) test.skip(true, `a biblioteca recusou o meme de teste: ${await envio.text()}`);
  const id = await projetoComCenas(page, 'Timeline: meme');
  await abrir(page, id);
  await page.getByRole('tab', { name: 'Memes' }).click();
  const meme = page.getByRole('button', { name: /^susto e2e/ });
  await expect(meme).toBeVisible();
  const antes = await visao(page, id);
  await meme.dragTo(page.locator('[data-track=react]'), { targetPosition: { x: 220, y: 14 } });
  await expect(page.getByText(/^“susto e2e” entra em “/)).toBeVisible();
  const comMeme = await visao(page, id);
  const efeitos = comMeme.scenes.flatMap((s) => s.fx.map((f) => f.type));
  expect(efeitos.filter((t) => t === 'meme')).toHaveLength(1);
  expect(efeitos.filter((t) => t === 'sfx')).toHaveLength(1);
  expect(comMeme.audio.stale).toContain('sfx');

  // Só o som mudou e nada gasta cota: o rascunho se refaz sozinho e a tela fica em dia.
  await expect(page.getByText('O som atualiza em instantes')).toBeVisible();
  await expect(page.getByText('Tudo em dia')).toBeVisible({ timeout: 120_000 });
  expect((await visao(page, id)).audio.stale).toEqual([]);

  await page.locator('[data-track=react] .ed-item').click();
  await expect(detalhes(page).getByRole('heading', { name: 'Meme' })).toBeVisible();
  await page.keyboard.press('Delete');
  await expect.poll(async () => (await visao(page, id)).scenes.map((s) => s.fx.length)).toEqual(antes.scenes.map((s) => s.fx.length));
});

test('vídeo meu: solto na cena troca o material, no cartão pergunta, e no Fundo toca atrás', async ({ page }) => {
  test.setTimeout(240_000);
  const pasta = mkdtempSync(join(tmpdir(), 'vulto-e2e-video-'));
  const arquivo = join(pasta, 'meu-jogo.mp4');
  try {
    execFileSync(process.env.VS_FFMPEG || 'ffmpeg', ['-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc=duration=14:size=320x180:rate=30', '-pix_fmt', 'yuv420p', arquivo]);
    const envio = await page.request.post('/api/videos', { multipart: { files: { name: 'meu-jogo.mp4', mimeType: 'video/mp4', buffer: readFileSync(arquivo) }, channel_id: '' } });
    expect(envio.ok(), await envio.text()).toBeTruthy();
  } finally {
    rmSync(pasta, { recursive: true, force: true });
  }
  const id = await projetoComCenas(page, 'Timeline: meus vídeos');
  await abrir(page, id);
  const video = page.getByRole('button', { name: /^Meu jogo/i }).first();
  await expect(video).toBeVisible();

  await video.dragTo(bloco(page, 'scn_2'));
  await expect(page.getByText(/^Cena 2 agora mostra/)).toBeVisible({ timeout: 60_000 });
  let v = await visao(page, id);
  expect(v.scenes[1].prov).toBe('own');
  expect(v.scenes[1].fx.map((f) => f.type)).toEqual(['punch']); // o efeito preso à fala fica
  await expect(detalhes(page).getByRole('button', { name: 'Escolher o trecho' })).toBeVisible();

  // Outro pedaço do mesmo vídeo.
  await detalhes(page).getByRole('button', { name: 'Escolher o trecho' }).click();
  const trecho = page.getByRole('dialog', { name: 'Escolher o trecho do vídeo' });
  await expect(trecho.getByRole('button', { name: 'Usar este trecho' })).toBeEnabled({ timeout: 20_000 });
  await trecho.getByRole('slider', { name: 'Onde o trecho começa' }).fill('4');
  await trecho.getByRole('button', { name: 'Usar este trecho' }).click();
  await expect(trecho).toBeHidden();
  await expect
    .poll(async () => JSON.stringify((await visao(page, id)).scenes[1].material), { timeout: 60_000 })
    .toContain('"start_s":4');

  // Cartão: pergunta antes.
  await video.dragTo(bloco(page, 'scn_4'));
  const pergunta = page.getByRole('dialog', { name: 'Onde pôr o material' });
  await pergunta.getByRole('button', { name: /Trocar o cartão pelo material/ }).click();
  await expect(page.getByText(/^Cena 4 agora mostra/)).toBeVisible({ timeout: 60_000 });
  v = await visao(page, id);
  expect(v.scenes[3].kind).toBe('image');
  await page.keyboard.press('Escape');
  await page.keyboard.press('Control+z');
  await expect.poll(async () => (await visao(page, id)).scenes[3].kind).toBe('stat');

  // Fundo: o vídeo aparece na faixa e os detalhes mudam o modo.
  await video.dragTo(page.locator('[data-track=bg]'), { targetPosition: { x: 200, y: 14 } });
  await expect(detalhes(page).getByRole('heading', { name: 'Vídeo de fundo' })).toBeVisible({ timeout: 30_000 });
  await detalhes(page).getByRole('button', { name: 'No vídeo todo' }).click();
  await expect.poll(async () => (await visao(page, id)).background?.mode).toBe('all');
  await detalhes(page).getByRole('button', { name: 'Tirar o fundo deste vídeo' }).click();
  await expect.poll(async () => (await visao(page, id)).background).toBeNull();
});

test('edições seguidas acertam o alvo, e o desfazer não passa por cima do que mudou por fora', async ({ page }) => {
  test.setTimeout(180_000);
  const id = await projetoComCenas(page, 'Timeline: fila de edições');
  for (const [type, at] of [['text_pop', 'rato'], ['shake', 'buraco']]) {
    const posto = await page.request.post(`/api/projects/${id}/editor/fx-add`, { data: { scene_id: 'scn_2', type, at } });
    expect(posto.ok(), await posto.text()).toBeTruthy();
  }
  const efeitos = async () => ((await visao(page, id)).scenes.find((s) => s.id === 'scn_2')?.fx ?? []).map((f) => f.type);
  expect(await efeitos()).toEqual(['punch', 'text_pop', 'shake']);
  await abrir(page, id);

  // Com o servidor lento, o 2º apagar é pedido antes de o 1º voltar: a posição do efeito na lista já é outra quando a vez
  // dele chega, e mesmo assim ele apaga o que foi escolhido.
  let pedidos = 0;
  await page.route('**/editor/fx', async (route) => {
    pedidos += 1;
    await new Promise((r) => setTimeout(r, 1500));
    await route.continue();
  });
  await bloco(page, 'scn_2').click();
  await detalhes(page).getByRole('button', { name: /Punch/ }).click();
  await page.keyboard.press('Delete');
  await expect.poll(() => pedidos).toBe(1);
  await page.getByRole('button', { name: /^Texto que pula: rato/ }).click();
  await page.keyboard.press('Delete');
  await expect.poll(efeitos, { timeout: 20_000 }).toEqual(['shake']);
  expect(pedidos).toBe(2);
  await page.unroute('**/editor/fx');

  // Apagar com o foco no zoom não apaga a cena selecionada.
  await bloco(page, 'scn_2').click();
  await page.getByRole('slider', { name: 'Zoom da timeline' }).focus();
  await page.keyboard.press('Delete');
  await expect(page.locator('[data-scene]')).toHaveCount(4);

  // Voltar à tela mantém o desfazer; se o projeto mudou por fora nesse meio tempo, desfazer apagaria a mudança: recomeça.
  const desfazer = page.getByRole('button', { name: 'Desfazer (Ctrl+Z)' });
  await expect(desfazer).toBeEnabled();
  await page.getByRole('link', { name: 'Projeto' }).click();
  await page.getByRole('tab', { name: 'Timeline' }).click();
  await expect(desfazer).toBeEnabled();
  await page.getByRole('link', { name: 'Projeto' }).click();
  await expect(page).toHaveURL(/aba=cenas/);
  const fora = await page.request.post(`/api/projects/${id}/ops`, {
    data: { ops: [{ op: 'set_scene_motion', scene_id: 'scn_1', motion: 'push' }], message: 'mudança de outra aba' },
  });
  expect(fora.ok(), await fora.text()).toBeTruthy();
  const { version } = await visao(page, id);
  await page.getByRole('tab', { name: 'Timeline' }).click();
  await expect(desfazer).toBeDisabled();
  expect((await visao(page, id)).version).toBe(version);
});

test('antes do rascunho os tempos são estimados, e sem cenas a tela explica', async ({ page }) => {
  test.setTimeout(120_000);
  // Fala que nenhum outro teste gravou: a narração fica no cache pelo texto.
  const id = await projetoComCenas(page, 'Timeline: sem rascunho', false, 'Esta frase nunca foi gravada por nenhum outro teste desta tela aqui.');
  await abrir(page, id);
  await expect(page.getByRole('button', { name: 'Atualizar' })).toBeVisible();
  await page.getByRole('button', { name: /^Trecho 1 da narração/ }).click();
  await expect(detalhes(page).getByText('não gravado')).toBeVisible();

  const vazio = await criarProjetoPelaApi(page, 'Timeline: vazio');
  // 409 é a resposta esperada (o projeto ainda não tem o que mostrar); o navegador anota no console.
  await page.goto(`/projetos/${vazio}`);
  await expect(page.getByRole('tab', { name: 'Timeline' })).toBeDisabled();
});
