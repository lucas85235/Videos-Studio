import {
  criarProjetoComCenaPelaApi,
  criarProjetoPelaApi,
  esperarApiQuieta,
  expect,
  simularFundoDoProjeto,
  test,
  tituloDaPagina,
} from './apoio';

// Páginas principais: cada uma abre com o título certo, sem erro na tela nem no console.
const PAGINAS = [
  { caminho: '/', titulo: 'Projetos' },
  { caminho: '/novo', titulo: 'Novo vídeo' },
  { caminho: '/estilos', titulo: 'Estilos' },
  { caminho: '/agenda', titulo: 'Agenda' },
  { caminho: '/canais', titulo: 'Canais' },
  { caminho: '/configuracoes', titulo: 'Configurações' },
];

for (const { caminho, titulo } of PAGINAS) {
  test(`a página ${titulo} abre sem erro`, async ({ page }) => {
    await page.goto(caminho);
    await expect(tituloDaPagina(page)).toHaveText(titulo);
    await expect(page).toHaveTitle(new RegExp(`${titulo} · Offscreen`));
    // O <h1> sai antes dos dados: espera as consultas (e a nova tentativa das que falham) antes de conferir.
    await esperarApiQuieta(page);
    await expect(page.getByText(/Não foi possível/)).toHaveCount(0);
  });
}

// Página Agente: cada aba abre pelo endereço, marcada, sem erro na tela nem no console.
const ABAS_DO_AGENTE = [
  { aba: 'conversa', rotulo: 'Conversa' },
  { aba: 'aprovacoes', rotulo: 'Aprovações' },
  { aba: 'diario', rotulo: 'Diário' },
  { aba: 'aprendizado', rotulo: 'Aprendizado' },
  { aba: 'canais', rotulo: 'Canais novos' },
  { aba: 'produtos', rotulo: 'Produtos' },
  { aba: 'ajustes', rotulo: 'Ajustes' },
];

for (const { aba, rotulo } of ABAS_DO_AGENTE) {
  test(`a aba ${rotulo} da página Agente abre sem erro`, async ({ page }) => {
    await page.goto(`/agente?aba=${aba}`);
    await expect(tituloDaPagina(page)).toHaveText('Agente');
    await expect(page).toHaveTitle(/Agente · Offscreen/);
    // O rótulo de Aprovações pode levar o número de pendências ao lado.
    await expect(page.getByRole('tab', { name: new RegExp(`^${rotulo}`), selected: true })).toBeVisible();
    await esperarApiQuieta(page);
    await expect(page.getByText(/Não foi possível/)).toHaveCount(0);
  });
}

test('a barra lateral navega entre as páginas', async ({ page }) => {
  await page.goto('/');
  await expect(tituloDaPagina(page)).toHaveText('Projetos');
  const barra = page.getByRole('complementary', { name: 'Barra lateral' });
  for (const [nome, caminho, titulo] of [
    ['Estilos', '/estilos', 'Estilos'],
    ['Agenda', '/agenda', 'Agenda'],
    ['Canais', '/canais', 'Canais'],
    ['Configurações', '/configuracoes', 'Configurações'],
    ['Projetos', '/', 'Projetos'],
  ] as const) {
    await barra.getByRole('link', { name: nome, exact: true }).click();
    await expect(page).toHaveURL(caminho);
    await expect(tituloDaPagina(page)).toHaveText(titulo);
  }
});

test('endereço inexistente mostra a página de não encontrado', async ({ page }) => {
  await page.goto('/endereco-que-nao-existe');
  await expect(page.getByText('Página não encontrada')).toBeVisible();
  await page.getByRole('link', { name: 'Voltar aos projetos' }).click();
  await expect(tituloDaPagina(page)).toHaveText('Projetos');
});

test('o editor de estilo abre a partir da lista de estilos', async ({ page }) => {
  await page.goto('/estilos');
  const primeiro = page.locator('main a[href^="/estilos/"]').first();
  await expect(primeiro).toBeVisible();
  const destino = await primeiro.getAttribute('href');
  await primeiro.click();
  await expect(page).toHaveURL(destino ?? /\/estilos\//);
  await expect(tituloDaPagina(page)).not.toBeEmpty();
  await esperarApiQuieta(page);
  await expect(page.getByText(/Não foi possível/)).toHaveCount(0);
});

test('um projeto criado aparece na lista e abre na aba Roteiro', async ({ page }) => {
  const tema = 'A cidade que mudou de lugar inteira';
  const id = await criarProjetoPelaApi(page, tema);
  await page.goto('/');
  const cartao = page.locator(`main a[href="/projetos/${id}"]`).first();
  await expect(cartao).toBeVisible();
  await cartao.click();
  await expect(page).toHaveURL(new RegExp(`/projetos/${id}`));
  await expect(tituloDaPagina(page)).toContainText(tema);
  await expect(page.getByRole('tab', { name: /Roteiro/ })).toHaveAttribute('aria-selected', 'true');
});

test('a lista de projetos filtra por canal e formato, ordena e guarda a escolha no endereço', async ({ page }) => {
  const res = await page.request.post('/api/channels', { data: { name: 'Canal dos filtros e2e', niche: 'curiosidades' } });
  expect(res.ok(), await res.text()).toBeTruthy();
  const { id: canal } = (await res.json()) as { id: string };
  // Criados nesta ordem: o "Zebra" é o atualizado mais recentemente; pelo título, o "Abelha" vem antes.
  const abelha = await criarProjetoPelaApi(page, 'Abelha longa sem canal', { style_id: 'curiosidades-longo' });
  const zebra = await criarProjetoPelaApi(page, 'Zebra curta do canal dos filtros', { channel_id: canal, style_id: 'curiosidades-short' });

  const cartao = (id: string) => page.locator(`main a[href="/projetos/${id}"]`);
  const vemAntes = (primeiro: string, segundo: string) =>
    expect
      .poll(async () => {
        const links = await page.locator('main ul > li > a[href^="/projetos/"]').evaluateAll((els) => els.map((el) => el.getAttribute('href')));
        const i = links.indexOf(`/projetos/${primeiro}`);
        const j = links.indexOf(`/projetos/${segundo}`);
        return i >= 0 && j >= 0 && i < j;
      })
      .toBe(true);
  const seletorCanal = page.getByRole('combobox', { name: 'Canal' });
  const seletorOrdem = page.getByRole('combobox', { name: 'Ordenar por' });
  const longos = page.getByRole('group', { name: 'Formato' }).getByRole('button', { name: /^Longos/ });
  const limpar = page.getByRole('button', { name: 'Limpar filtros' });

  await page.goto('/');
  await expect(cartao(abelha)).toBeVisible();
  await expect(cartao(zebra)).toBeVisible();
  await vemAntes(zebra, abelha);
  await expect(limpar).toHaveCount(0);

  // Canal: fica só o projeto do canal, e a escolha sobrevive a recarregar a página.
  await seletorCanal.selectOption(canal);
  await expect(page).toHaveURL(new RegExp(`[?&]canal=${canal}`));
  await expect(cartao(zebra)).toBeVisible();
  await expect(cartao(abelha)).toHaveCount(0);
  await page.reload();
  await expect(seletorCanal).toHaveValue(canal);
  await expect(cartao(zebra)).toBeVisible();
  await expect(cartao(abelha)).toHaveCount(0);

  await seletorCanal.selectOption({ label: 'Sem canal' });
  await expect(page).toHaveURL(/[?&]canal=sem-canal/);
  await expect(cartao(abelha)).toBeVisible();
  await expect(cartao(zebra)).toHaveCount(0);

  await limpar.click();
  await expect(page).not.toHaveURL(/canal=/);
  await expect(seletorCanal).toHaveValue('');
  await expect(cartao(zebra)).toBeVisible();

  // Formato, pelo estilo do projeto.
  await longos.click();
  await expect(longos).toHaveAttribute('aria-pressed', 'true');
  await expect(page).toHaveURL(/[?&]formato=long/);
  await expect(cartao(abelha)).toBeVisible();
  await expect(cartao(zebra)).toHaveCount(0);

  // A ordem não é filtro: "Limpar filtros" tira o formato e mantém o título (A–Z).
  await seletorOrdem.selectOption({ label: 'Título (A–Z)' });
  await expect(page).toHaveURL(/[?&]ordem=titulo/);
  await limpar.click();
  await expect(page).not.toHaveURL(/formato=/);
  await expect(seletorOrdem).toHaveValue('titulo');
  await vemAntes(abelha, zebra);

  // Voltar de um projeto mantém a ordem escolhida.
  await cartao(zebra).click();
  await expect(page).toHaveURL(new RegExp(`/projetos/${zebra}`));
  await page.goBack();
  await expect(page).toHaveURL(/[?&]ordem=titulo/);
  await expect(seletorOrdem).toHaveValue('titulo');
  await vemAntes(abelha, zebra);
});

test.describe('no celular', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('o menu abre em gaveta e navega', async ({ page }) => {
    await page.goto('/');
    await expect(tituloDaPagina(page)).toHaveText('Projetos');
    await page.getByRole('button', { name: 'Abrir menu' }).click();
    const gaveta = page.getByRole('dialog', { name: 'Menu' });
    await expect(gaveta).toBeVisible();
    await gaveta.getByRole('link', { name: 'Estilos', exact: true }).click();
    await expect(gaveta).toBeHidden();
    await expect(tituloDaPagina(page)).toHaveText('Estilos');
  });
});

test.describe('vídeo de fundo', () => {
  test('o painel do projeto segue o canal, troca o modo, escurece e recebe um vídeo', async ({ page }) => {
    const id = await criarProjetoComCenaPelaApi(page, 'O speedrun que quebrou o jogo');
    const biblioteca = 'library/background/ch_e2e_fundo';
    const pedidos = await simularFundoDoProjeto(page, id, {
      canal: { id: 'ch_e2e_fundo', mode: 'all', files: [`${biblioteca}/corrida.mp4`, `${biblioteca}/fase-2.mp4`], dim: 0.3 },
    });
    await page.goto(`/projetos/${id}?aba=cenas`);
    const painel = page.getByRole('region', { name: 'Vídeo de fundo' });
    await expect(painel.getByRole('heading', { name: 'Vídeo de fundo' })).toBeVisible();
    await expect(painel.getByText('Gameplay ou clipe seu tocando mudo atrás do texto e da narração.')).toBeVisible();
    // Fechado, o painel resume o que vale no vídeo: aqui, o fundo do canal.
    await expect(painel.getByText('2 vídeos do canal · escurece 30%')).toBeVisible();

    await painel.getByRole('button', { name: 'Configurar' }).click();
    const modo = painel.getByRole('group', { name: 'Onde o vídeo aparece' });
    const padrao = modo.getByRole('button', { name: /^Padrão do canal/ });
    await expect(padrao).toHaveAttribute('aria-pressed', 'true');
    await expect(padrao).toContainText('canal: no vídeo todo');
    await expect(painel.getByText('Usando os vídeos do canal: corrida.mp4, fase-2.mp4')).toBeVisible();

    // Trocar o modo grava o fundo do projeto inteiro, sem gerar imagem nenhuma.
    const cartoes = modo.getByRole('button', { name: 'Atrás dos cartões' });
    await cartoes.click();
    await expect(cartoes).toHaveAttribute('aria-pressed', 'true');
    await expect.poll(() => pedidos.salvos).toEqual([{ mode: 'cards', files: [], dim: null, busca: '?rebuild=false' }]);
    await expect(painel.getByText('Só nas cenas sem imagem, no lugar do fundo liso.')).toBeVisible();
    await expect(painel.getByText('O fundo aparece no vídeo das cenas em instantes.')).toBeVisible();

    // Escurecer grava ao soltar; "usar o do canal" volta ao valor do canal.
    const escurecer = painel.getByRole('slider', { name: 'Escurecer o vídeo' });
    await expect(escurecer).toHaveValue('0.3');
    await escurecer.fill('0.5');
    await expect.poll(() => pedidos.salvos.at(-1)).toEqual({ mode: 'cards', files: [], dim: 0.5, busca: '?rebuild=false' });
    await expect(escurecer).toHaveAttribute('aria-valuetext', '50%');
    await painel.getByRole('button', { name: 'usar o do canal' }).click();
    await expect.poll(() => pedidos.salvos.length).toBe(3);
    expect(pedidos.salvos.at(-1)).toEqual({ mode: 'cards', files: [], dim: null, busca: '?rebuild=false' });
    await expect(escurecer).toHaveValue('0.3');

    // Enviar um vídeo: ele entra na lista do projeto e passa a valer no lugar dos do canal.
    const escolha = page.waitForEvent('filechooser');
    await painel.getByRole('button', { name: 'Enviar vídeos' }).click();
    await (await escolha).setFiles({ name: 'gameplay.mp4', mimeType: 'video/mp4', buffer: Buffer.from('vídeo de teste') });
    const lista = painel.getByRole('list', { name: 'Vídeos do projeto' });
    await expect(lista.getByRole('listitem')).toHaveCount(1);
    await expect(lista.getByRole('listitem').first()).toContainText('gameplay.mp4');
    expect(pedidos.enviados).toEqual([['gameplay.mp4']]);
    await expect(painel.getByText(/Usando os vídeos do canal/)).toHaveCount(0);
    await expect(painel.getByText('1 vídeo · escurece 30%')).toBeVisible();
  });

  test('sem canal, o painel do projeto não oferece o padrão do canal', async ({ page }) => {
    const id = await criarProjetoComCenaPelaApi(page, 'A fase secreta que ninguém achou');
    const pedidos = await simularFundoDoProjeto(page, id);
    await page.goto(`/projetos/${id}?aba=cenas`);
    const painel = page.getByRole('region', { name: 'Vídeo de fundo' });
    await expect(painel.locator('header').getByText('Desligado', { exact: true })).toBeVisible();
    await painel.getByRole('button', { name: 'Configurar' }).click();
    const modo = painel.getByRole('group', { name: 'Onde o vídeo aparece' });
    await expect(modo.getByRole('button')).toHaveText(['Desligado', 'Atrás dos cartões', 'No vídeo todo']);
    await expect(modo.getByRole('button', { name: 'Desligado', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await modo.getByRole('button', { name: 'No vídeo todo' }).click();
    await expect.poll(() => pedidos.salvos).toEqual([{ mode: 'all', files: [], dim: null, busca: '?rebuild=false' }]);
    await expect(painel.getByText('No lugar das imagens; não gera imagens de IA.')).toBeVisible();
    // Sem vídeo nenhum, o fundo não aparece: o painel avisa.
    await expect(painel.getByText(/^Sem vídeo: envie/)).toBeVisible();
  });

  test('o canal guarda o vídeo de fundo de todos os vídeos dele', async ({ page }) => {
    const nome = 'Canal do gameplay e2e';
    const res = await page.request.post('/api/channels', { data: { name: nome, niche: 'jogos' } });
    expect(res.ok(), await res.text()).toBeTruthy();
    const { id } = (await res.json()) as { id: string };
    await page.goto('/canais');
    await page.getByRole('article', { name: nome }).getByRole('button', { name: `Vídeo de fundo do canal ${nome}` }).click();
    const painel = page.getByRole('dialog', { name: `Vídeo de fundo de “${nome}”` });
    await expect(painel.getByText('Vale para todos os vídeos do canal (o projeto pode trocar ou desligar).')).toBeVisible();
    await expect(painel.getByText('Nenhum vídeo na biblioteca do canal.')).toBeVisible();
    const modo = painel.getByRole('group', { name: 'Onde o vídeo aparece' });
    await expect(modo.getByRole('button')).toHaveText(['Desligado', 'Atrás dos cartões', 'No vídeo todo']);
    await expect(modo.getByRole('button', { name: 'Desligado', exact: true })).toHaveAttribute('aria-pressed', 'true');
    const cartoes = modo.getByRole('button', { name: 'Atrás dos cartões' });
    await cartoes.click();
    await expect(cartoes).toHaveAttribute('aria-pressed', 'true');
    // Gravado de verdade no canal; sem vídeo ainda, o fundo não aparece e o painel avisa.
    await expect
      .poll(async () => ((await (await page.request.get(`/api/channels/${id}/background`)).json()) as { background: { mode: string } }).background.mode)
      .toBe('cards');
    await expect(painel.getByText(/^Sem vídeo: envie/)).toBeVisible();
    await painel.getByRole('button', { name: 'Fechar', exact: true }).click();
    await expect(painel).toBeHidden();
  });
});
