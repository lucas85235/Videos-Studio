# Offscreen: marca e sistema visual

## Nome

**Offscreen** ("fora da tela"). Tem dois sentidos, e os dois são o produto:

- **Você fica fora da tela.** É um estúdio de canais sem rosto: o canal aparece, o criador não.
- **O trabalho acontece fora da sua tela.** Roteiro, cenas, montagem e publicação andam sozinhos, com você aprovando o que importa. Esse sentido fica mais forte quando o app virar um agente.

- **Slogan**: *Seu canal no ar. Você fora da tela.*
- **Descritor** (abaixo do nome, quando houver espaço): *estúdio de vídeos sem rosto*. Quando o agente existir, troque para *agente de vídeos sem rosto*; o nome não muda.
- **Como escrever**: "Offscreen" (só a inicial maiúscula) em textos, sempre no masculino ("o Offscreen", "pelo Offscreen"). O logotipo usa **offscreen** em minúsculas.
- **Histórico**: Videos Studio → Vulto (14/11/2026) → **Offscreen (08/12/2026)**. Vulto foi trocado por um nome com cara mais profissional. Offscreen venceu Velum e Bastidor por dizer direto o que o app faz. Não há app de vídeo com esse nome; "Narra" foi descartado por já existirem dois produtos de vídeo com ele.
- **Identificadores internos não mudam**, para não quebrar instalações nem dados salvos: o pacote e o comando `videos-studio`, a pasta de dados `VideosStudioData`, o repositório, a tarefa agendada do Windows **Vulto Rotinas**, as variáveis `VULTO_YTDLP` e `VULTO_WIKIMEDIA_CONTACT`, os campos `vulto_*` da API, as chaves `vulto.*` guardadas no navegador, a pasta `assets/sfx/vulto-basico` e o prefixo `vulto` no R2.

## Símbolo

Uma tela (moldura branca) e um disco violeta saindo pelo canto dela, fora do quadro, num ladrilho grafite. O vão em volta do disco separa as duas formas em qualquer tamanho. O ladrilho escuro faz o símbolo funcionar também sobre fundo claro (aba do navegador, documentos). Arquivo: [marca/offscreen-simbolo.svg](marca/offscreen-simbolo.svg).

```svg
<svg viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <clipPath id="t"><rect width="32" height="32" rx="8"/></clipPath>
    <mask id="g" maskUnits="userSpaceOnUse" x="0" y="0" width="32" height="32">
      <rect width="32" height="32" fill="#fff"/><circle cx="23" cy="23" r="8.5" fill="#000"/>
    </mask>
  </defs>
  <g clip-path="url(#t)">
    <rect width="32" height="32" fill="#181922"/>
    <rect x=".5" y=".5" width="31" height="31" rx="7.5" fill="none" stroke="#333645"/>
    <rect x="6.5" y="6.5" width="15" height="15" rx="3.5" fill="none" stroke="#ECEDF3" stroke-width="2.6" mask="url(#g)"/>
    <circle cx="23" cy="23" r="6.5" fill="#8C7CFF"/>
  </g>
</svg>
```

- **Construção** (grade de 32): ladrilho com raio 8; moldura de 15 × 15 em (6,5; 6,5), raio 3,5, traço 2,6; disco de raio 6,5 centrado em (23; 23); vão de 2 entre disco e moldura.
- **Logotipo**: símbolo + **offscreen** em IBM Plex Sans 600, letras a −0,02 em, cor `fg`; distância entre os dois de 8 px com o símbolo a 30 px. Sobre fundo claro o nome vai em `canvas`. Arquivo: [marca/offscreen-logo.svg](marca/offscreen-logo.svg).
- **Área de respiro**: metade da altura do símbolo em volta. Não aplicar sombra, contorno extra nem degradê, e não girar o disco para outro canto: ele sai sempre pela direita, embaixo.
- No código: `OffscreenMark`, `OffscreenWordmark` e `OffscreenLogo` em `apps/web/src/brand.tsx`.

## Cores (tokens em `apps/web/src/index.css`, bloco `@theme`)

Grafite frio com um único destaque violeta.

| Token | Hex | Uso |
|---|---|---|
| `canvas` | `#0B0C10` | fundo do app |
| `panel` | `#0F1015` | barra lateral, cabeçalhos fixos |
| `card` | `#14151C` | cartões |
| `raised` | `#1B1C25` | campos, menus, itens elevados, hover de cartão |
| `raised-hover` | `#23252F` | hover de botão secundário |
| `line` | `#252733` | bordas |
| `line-strong` | `#333645` | bordas em hover/foco de cartão, divisórias fortes |
| `line-hover` | `#464A5C` | borda de botão secundário em hover |
| `line-input` | `#676B7E` | contorno de campos (≥ 3:1 sobre `canvas` e `card`) |
| `fg` | `#ECEDF3` | texto principal |
| `muted` | `#A7AABA` | texto secundário (7,9:1 sobre `card`) |
| `subtle` | `#8A8D9E` | dicas e metadados (mínimo 12 px; 5,9:1 sobre `canvas`) |
| `accent` | `#8C7CFF` | ação principal, item ativo, foco, progresso (6,0:1 sobre `canvas`) |
| `accent-strong` | `#A497FF` | hover da ação principal |
| `on-accent` | `#0D0A24` | texto sobre `accent` (5,9:1) |

Estados: sucesso `emerald-400`, aviso `amber-300`, erro `red-400`, informação `sky-400`, sempre com fundo da mesma cor a 10–15% e borda a 30–40%. Nenhum deles é violeta, então o destaque nunca se confunde com um estado.

O violeta é a única cor de destaque: aparece na ação principal de cada tela, no item ativo da navegação, no foco do teclado e no progresso. Não use violeta em decoração.

## Tipografia

- **Interface e títulos**: IBM Plex Sans (`font-sans` e `font-display`). Corpo com 14 px, metadados com 13 px, nada abaixo de 12 px. Títulos em semibold ou bold, com letras a −0,012 em; H1 de página com 22–24 px.
- **Prévias de vídeo** (texto de cena, cartões que imitam o vídeo): Montserrat, pela classe `font-video`. Montserrat continua sendo fonte dos vídeos, não da interface.
- Números que mudam (progresso, tempos, contadores) em `tabular-nums`.
- As fontes já vêm no app (`assets/fonts`, servidas em `/fonts`).

## Forma e espaçamento

- Raio: cartões `rounded-xl` (12 px), botões e campos `rounded-lg` (8 px), selos e chips `rounded-md` (6 px).
- Espaçamento em múltiplos de 4 px. Páginas com respiro de 24–32 px e largura máxima conforme o conteúdo (listas 1200 px, formulários 960 px).
- Sombras quase nunca: o relevo vem das superfícies (`canvas` → `card` → `raised`) e das bordas.

## Ícones

`lucide-react` (1.65.0), traço 1,75–2, 16 px em botões e navegação e 20 px em estados vazios. Ícone sozinho só com `aria-label` e dica (`title`). Mapa de referência:

| Conceito | Ícone |
|---|---|
| Projetos | `Clapperboard` |
| Novo projeto | `Plus` |
| Agenda | `CalendarClock` |
| Estilos | `Palette` |
| Canais | `Tv` |
| Configurações | `Settings` |
| Roteiro | `FileText` |
| Cenas | `LayoutGrid` |
| Prévia | `MonitorPlay` |
| Vídeo e publicação | `Film` / `Upload` |
| Versões | `History` |
| Piloto automático | `Wand2` |
| Aprovar | `Check` / `CircleCheck` |
| Aviso / erro | `TriangleAlert` / `CircleX` |
| Voz / música | `AudioLines` / `Music` |
| Travar | `Lock` / `LockOpen` |
| Apagar | `Trash2` |
| Copiar / abrir pasta / link externo | `Copy` / `FolderOpen` / `ExternalLink` |

## Princípios de usabilidade

1. **Próximo passo sempre à vista**: cada tela de projeto diz em que etapa o vídeo está e qual é a ação principal (um único botão violeta).
2. **Nada some sem aviso**: jobs em andamento aparecem na barra lateral; quando terminam ou falham, um aviso aparece em qualquer página.
3. **Gasto de cota é explícito**: ações que geram voz, imagens ou chamam o Claude dizem isso perto do botão.
4. **Português claro, sem ids técnicos**: nada de `ken_burns_in`, `seg_ab12` ou `api_key` na interface; use rótulos e nomes humanos.
5. **Teclado e foco**: todo controle tem foco visível em violeta; abas e grupos de botões com semântica ARIA.
6. **Ações destrutivas confirmam** num diálogo do app (não `window.confirm`) e dizem o que se perde.
