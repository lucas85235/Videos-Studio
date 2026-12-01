import { expect, test, tituloDaPagina } from './apoio';

// Fluxo principal de ponta a ponta, como o usuário faz: criar o projeto, revisar e aprovar o roteiro, conferir as cenas,
// gerar as imagens e chegar ao botão que cria o vídeo. Offline, o roteiro e as cenas vêm do provedor simulado, a voz é
// um tom de teste e as imagens são procedurais, então nada sai do computador e nenhuma cota é gasta.
test('criar projeto → roteiro → cenas → imagens → criar vídeo', async ({ page }) => {
  test.setTimeout(240_000);
  const tema = 'O farol que ficou aceso sem faroleiro';

  await page.goto('/novo');
  await expect(tituloDaPagina(page)).toHaveText('Novo vídeo');
  // A tela abre pronta para escrever. Sem tema, o botão fica bloqueado e diz por quê.
  const campoDoTema = page.getByLabel('Sobre o que é o vídeo?');
  await expect(campoDoTema).toBeFocused();
  await expect(page.getByRole('button', { name: 'Criar vídeo' })).toBeDisabled();
  await expect(page.getByText('Escreva sobre o que é o vídeo.')).toBeVisible();

  await campoDoTema.fill(tema);
  await page.getByRole('button', { name: 'Criar vídeo' }).click();

  // Projeto criado: o roteiro é escrito sozinho e para esperando a revisão.
  await expect(page).toHaveURL(/\/projetos\/prj_/);
  await expect(tituloDaPagina(page)).toContainText(tema);
  await expect(page.getByText('Roteiro para revisar')).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText('Trecho 1', { exact: true })).toBeVisible();
  await expect(page.getByText('Gancho', { exact: true }).first()).toBeVisible();

  // Aprovar o roteiro cria as cenas e para para conferir antes de gerar imagens.
  await page.getByRole('button', { name: 'Aprovar e criar as cenas' }).click();
  await expect(page.getByText('Roteiro aprovado', { exact: true })).toBeVisible({ timeout: 60_000 });
  const conferir = page.getByRole('button', { name: 'Conferir as cenas' });
  await expect(conferir).toBeVisible({ timeout: 60_000 });
  await conferir.click();
  await expect(page).toHaveURL(/aba=cenas/);
  await expect(page.getByRole('tab', { name: /Cenas/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('region', { name: 'Trecho 1', exact: true }).getByText('Cena 1', { exact: true })).toBeVisible();

  // A prévia não é mais uma etapa: as cenas tocam o vídeo, e o link antigo cai nelas.
  await expect(page.getByRole('tab', { name: /Prévia/ })).toHaveCount(0);
  await page.goto(page.url().replace('aba=cenas', 'aba=previa'));
  await expect(page.getByRole('tab', { name: /Cenas/ })).toHaveAttribute('aria-selected', 'true');

  // As imagens vêm antes da voz: só com elas prontas o botão cria o vídeo.
  await expect(page.getByRole('button', { name: 'Criar vídeo' })).toHaveCount(0);
  await page.getByRole('button', { name: /^Gerar \d+ image/ }).click();
  await expect(page.getByText('Pronto para criar o vídeo')).toBeVisible({ timeout: 180_000 });
  await expect(page.getByRole('button', { name: 'Criar vídeo' })).toBeEnabled({ timeout: 30_000 });
  await expect(page.getByRole('button', { name: /^Gerar \d+ image/ })).toHaveCount(0);

  // O histórico registra cada etapa.
  await page.getByRole('tab', { name: /Versões/ }).click();
  await expect(page.getByText(/^Pacote aprovado: /).first()).toBeVisible();
  for (const etapa of ['Roteiro gerado', 'Roteiro aprovado', 'Cenas aprovadas']) {
    await expect(page.getByText(etapa, { exact: true }).first()).toBeVisible();
  }
});
