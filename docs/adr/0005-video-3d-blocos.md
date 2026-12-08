# ADR 0005: vídeo 3D de bonecos de blocos (motor Blender)

Status: fases 0 e 1 feitas (04/12/2026). O motor existe como pacote, sem tela, e encena sozinho um roteiro novo. Fases 2 e 3 continuam propostas; o app ainda não usa o motor.

Base: o teste manual aprovado em `VideosStudioData/library/estudos/teste-nuvem-de-mentira/`. São 83 s, 75 planos e 18 cenários, e o resultado está em `render/teste3d_completo.mp4`. O LEIAME de lá tem o passo a passo.

## Resumo

- **Para quem usa:** basta escolher o estilo "3D de blocos" em Novo vídeo. A tela Cenas continua igual (voz, trilha, prévia das cenas, Criar vídeo).
- **Por baixo:** não basta trocar o estilo. O 3D troca a origem da imagem: no lugar de "uma imagem por cena" entra "uma encenação por cena", e o Blender devolve um clipe por plano.
- Todo o resto do pipeline já existe e é reaproveitado.

## Por que não basta trocar o estilo

1. Hoje o estilo define o prompt da imagem, a cor, a legenda e o movimento de câmera sobre a imagem parada (`StyleSpec`: `art` e `edit`). Cada cena vira uma imagem do Codex.
2. A família `three_d` já existe no código, mas cai no modo "imagens paradas": ela não está em `FAMILIES_V1` (`core/styles/schema.py:42`). Escrever "render 3D" no prompt só dá uma imagem parada com cara de 3D. Foi o teste 2D, que ficou fraco em câmera e movimento.
3. O que fez o vídeo funcionar não cabe numa imagem:
   - o boneco anda, pula e ri;
   - a câmera se move no espaço;
   - o rosto fala junto com a voz;
   - a chuva, o raio e a nuvem são animados.

**O que já existe e serve:**
- roteiro e divisão em cenas;
- voz (Gemini) e alinhamento das palavras;
- legenda palavra a palavra;
- trilha, efeitos sonoros e mix a −14 LUFS;
- montagem no Remotion, com cache por bloco;
- miniatura e publicação.

O renderer já toca um clipe por cena, com corte no quadro exato (`ClipLayer`, `ShotStack`).

**O que é novo:**
1. **Encenação.** Para cada cena:
   - o cenário;
   - quem está onde;
   - o que cada um faz e com que rosto, preso à palavra do mesmo jeito que os `fx` (`"palavra"`, `"palavra#2"`);
   - o tipo de plano de cada corte.
2. **Biblioteca 3D:** cenários, objetos, poses, ações, rostos e clima. Hoje são 18 cenários feitos à mão.
3. **Câmera automática**, com conferência.
4. **Motor Blender:** um job na fila, um Blender por vez, cache por plano.
5. **Prévia rápida e conferência automática** antes do render final.

## Tempo: onde foi e quanto dá para cortar

| Etapa | No teste manual | Com os ajustes | Como |
|---|---|---|---|
| Encenação e cenários | ~1 h só para encenar os 83 s (sem contar as horas nos 18 cenários) | ~5 min, se a história couber no catálogo; na fase 1, 31 s de LLM + 7 s de câmeras para 24 s de vídeo | LLM com catálogo fechado |
| Render | 1 h 41 (4.321 quadros a 60 qps, 24 amostras, ~1,3 s/quadro) | 38,5 min + 5,2 min de prévia (medido na fase 0) | 30 qps, modo leve, 16 amostras, PNG sem compressão |
| Consertos | 32 min (planos sem amostra, câmera dentro da cabeça, chapéu, e depois o flick) | ~5 min | prévia + conferência antes do render final |
| Montagem | 15 min | 2 min 24 s (medido na fase 0) | leitura em paralelo e NVENC a 14 Mbps (o Remotion do app já usa NVENC) |
| **Total** | **~3 h 40** | **~55 min de máquina** | sem trabalho manual, fora a revisão |

Medição no plano mais pesado (plano 14, padaria). Foram 20 quadros por variação; a tabela mostra a mediana em segundos por quadro:

| Ajuste | s/quadro | Ganho | Qualidade |
|---|---|---|---|
| Base (24 amostras) | 3,7 | — | referência |
| 12 amostras | 2,3 | −36% | grão leve, só com zoom |
| 6 amostras | 1,5 | −59% | grão visível |
| Meia resolução | 1,4 | −63% | imagem mole |
| Sem brilho, sem desfoque de movimento ou compositor na GPU | 3,7–3,9 | 0 | — |
| **Leve, 24 amostras** (reflexo, GI e sombra em meia resolução) | **2,0** | **−46%** | igual à base |
| **Leve, 12 amostras** | **1,4** | **−63%** | grão leve, invisível no celular |
| Leve, 8 amostras | 1,1 | −70% | grão visível |
| Piso (1 amostra, 25%) | 0,23 | — | só para prévia |

- A GPU fica em 95–98% o tempo todo, então o render é limitado pela placa. Rodar dois Blenders ao mesmo tempo não ajuda (e só sobram ~2,5 GB de RAM livre).
- O que corta tempo: menos quadros (30 qps), menos amostras e o modo leve. Abrir o Blender e montar o cenário leva 5–10 s por cenário, o que não pesa.
- Disco: os PNG deste vídeo ocupam 9,2 GB, e o C: está com 12 GB livres. O motor tem que codificar cada plano em clipe logo depois do render e apagar os PNG.

## O flick

Ele tinha três causas. Todas foram consertadas nos scripts, e os planos 15, 36, 37, 40, 50 e 59 foram refeitos.

- **Rua.** A grama e o asfalto estavam na mesma altura e brigavam (z-fighting). A faixa depois do meio-fio piscava verde e cinza (planos 15, 36 e 37; em 16,4 s e de 38,9 a 40,7 s).
- **Chuva.** Um pingo passando colado na lente virava uma barra branca por 1 ou 2 quadros (planos 50 e 59).
- **Risada.** O corpo sacudia 7 vezes por segundo, com tranco embaixo. No close da TV (43,7–44,7 s), ele mudava de lugar a cada 2–4 quadros.

O motor vai seguir três regras:
- nada de superfícies na mesma altura (a conferência procura faces coplanares ao montar o cenário);
- a chuva some perto da câmera;
- `flick.py` e `confere3d.py lisos` rodam na prévia.

## Plano em fases (entregas pequenas)

### Fase 0: motor 3D como pacote, sem tela

**Entrega:** este mesmo vídeo, refeito a partir de um arquivo de encenação, com relatório de conferência.

- Levar os scripts para o repo:
  - `backend/studio/engine3d/` (lado do app): formato da encenação (pydantic), câmera, conferência e chamada do Blender (`run_tree` com trava);
  - `backend/studio/engine3d/blender/` (o que roda dentro do Blender): `b3d`, `r6`, `curvas`, `objetos`, cenários e rostos.
- Trocar o `planos3d.py` escrito à mão por uma encenação em JSON e converter este vídeo para ela. Esse é o teste de regressão.
- Já entra com:
  - os ajustes medidos (30 qps, leve, 12–16 amostras);
  - um clipe por plano em vez de PNG;
  - a prévia e a conferência.
- **Pronto quando** `python -m studio.engine3d render encenacao.json` gera o vídeo igual ao de hoje (sem o flick) em menos de 40 min.

**Feito (04/12/2026):**
- Pacote `backend/studio/engine3d/`:
  - `formato.py`: valida a encenação com pydantic (chave desconhecida é erro) e confere as referências: plano → cenário, cenário → elenco, poses, expressões, quem fala e índices de palavra;
  - `blender/encenacao.py`: lê o JSON no Blender e no app, com os mesmos nomes do `planos3d.py`;
  - `blender/`: `cena3d`, `cenarios`, `cenarios2`, `objetos`, `r6`, `b3d` e `curvas`, vindos do estudo;
  - `rostos.py`: rostos de cada quadro, boca pela voz e texturas;
  - `blender_exec.py`: acha o Blender (`ENGINE3D_BLENDER` ou Arquivos de Programas), trava de um Blender por vez (Lock no processo e arquivo com PID entre processos), progresso plano a plano e `--python-exit-code 1` para erro de script virar falha;
  - `clipes.py`: PNG → clipe H.264 (crf 12) assim que o plano fica pronto, e apaga os PNG;
  - `confere.py`: piscada, quadro quase liso (câmera dentro de objeto), ponta de plano e folha de contato;
  - `motor.py` e a linha de comando: `python -m studio.engine3d valida|previa|render|confere`.
- Tempo no JSON: palavra (`5`), palavra + segundos (`[5, 0.2]`), segundos (`5.0`) ou "logo antes do corte da palavra" (`{"corte": 32}`). O último existe porque, a 30 qps, o corte cai num quadro diferente do que caía a 60.
- 30 qps é o padrão, e `--qps 60` continua valendo. O que o estudo media em quadros de 60 (clarão do raio, pisca da nuvem, piscada, boca, fusão de emoção) agora lê o tempo.
- Regressão, com os mesmos quadros a 60 qps pelos dois caminhos (25%, 1 amostra, 366 quadros):
  - rostos e boca: 9.687 quadros iguais;
  - 13 dos 21 cenários: quadros idênticos bit a bit;
  - 6 cenários com chuva: mudam até rodando o caminho velho duas vezes;
  - pátio e padaria: ruído em até 14 pixels.
- Ficam fora do motor a legenda, a cor do plano, os clarões e o som. No estudo, quem faz é o `final3d_motor.py`; no app, será o Remotion (fase 2).
- Achado: o Eevee não repete a chuva de uma execução para outra. O cache por plano continua valendo, porque cada plano é um corte, mas refazer um plano muda a chuva dele.
- Medido (04/12/2026, RTX 3070, 30 qps):
  - prévia do vídeo inteiro: 5,2 min (1.263 quadros: 25% do tamanho, 1 amostra, 1 quadro a cada 2), conferência sem problema;
  - final (modo leve, 16 amostras): 41,9 min (2.479 quadros, ~1,0 s/quadro), com o PNG gravado a 15% de compressão;
  - final de novo, com o PNG sem compressão: **38,5 min** (Blender 37,8 min, conferência 33 s). Cumpre o "pronto quando". A conferência marcou os mesmos 7 planos nos dois renders;
  - legenda, clarões e som por cima (`final3d_motor.py`): 2,4 min.
- Onde vai o tempo de um quadro (plano 27, 0,75 s no total):
  - 0,11 s trocando de quadro (cena e rostos);
  - 0,35 s nas 16 amostras;
  - 0,06 s no compositor;
  - 0,16 s gravando o PNG.
- Por isso, 12 amostras quase não ganham: −6% em 5 planos variados (229 → 216 s). Ficam as 16.
- O PNG agora sai sem compressão: −8% por quadro (0,744 → 0,687 s). Ele é temporário: vira clipe e é apagado, e enquanto isso ocupa 6,2 MB em vez de ~3 MB. BMP ganharia só mais 1%.
- Conferência: no 1º render marcou 15 de 75 planos, e todas as marcas eram falsas (revistas quadro a quadro). Agora marca 7:
  - a diferença entre quadros tolera deslocamento de até 2 px na cópia pequena (~16 px no quadro cheio), nos dois sentidos e sem a borda. Soco de câmera, pulo e balanço deixam de contar como piscada;
  - os relâmpagos de propósito (clarão de raio e relâmpago dentro da nuvem) saem da conta. A encenação calcula esses instantes (`piscas_de_proposito`), e o Blender usa a mesma conta;
  - sobram a antecipação do pulo (agacha em 1 quadro a 30 qps), a risada, a chuva grossa perto da câmera e uma troca seca de expressão. Nenhuma é defeito, mas são os lugares para olhar.

### Fase 1: encenação automática (a parte mais difícil)

**Entrega:** um roteiro novo e curto (~30 s) vira vídeo 3D sem ninguém escrever cena à mão.

- **Catálogo:**
  - os 18 cenários com "marcas", que são lugares com nome onde alguém pode ficar (balcão, porta, banco...) e para onde a pessoa olha;
  - objetos, poses, ações (pulo, ri, corre, acena...), rostos e clima.
- **LLM diretor.** Recebe o roteiro com falas e emoções, mais o catálogo, e devolve a encenação em JSON.
  - O JSON é validado: só vale nome que existe no catálogo, e os eventos ficam presos a palavras.
- **Câmera automática.**
  - Recebe o tipo de plano (geral, médio, close, por cima do ombro), quem aparece e o lado. Daí calcula órbita, altura, distância e lente.
  - Ela confere com raios no Blender:
    - a câmera não pode estar dentro de um objeto;
    - o rosto tem que estar visível e virado para a câmera;
    - a cabeça não pode cair na faixa da legenda.
  - Plano reprovado é recalculado sozinho.
- **Prévia:** em ~5 min para o vídeo todo, com uma folha de contato por plano.
- **Pronto quando** o vídeo sai sem conserto à mão, ou com no máximo 1 plano a ajustar a cada 10.

**Feito (04/12/2026):**
- Arquivos novos em `backend/studio/engine3d/`:
  - `catalogo.py`: 17 cenários com marcas e limites de câmera, mais poses, expressões, ações, cabelos, extras, portes, objetos e nuvens. Cada item leva a descrição que vai para o LLM.
    - Marca: lugar, para onde a pessoa olha, pose, se ela senta, objetos e eventos.
    - Limites de câmera do cenário: yaw mínimo e máximo e distância até a parede.
  - `diretor.py`: monta o pedido para o LLM (catálogo, fala com o índice de cada palavra e ideia) e chama o LLM do app (`authoring._llm`, tarefa `encenacao3d`, esquema JSON estrito no padrão do CLI).
    - Se a decupagem vier com erro, os erros voltam para o LLM uma vez.
    - `ajusta_cameras` compila, confere com raios no Blender e recalcula só os planos recusados, em até 3 rodadas.
  - `compila.py`: transforma a decupagem (o JSON do LLM) na encenação do motor.
    - A decupagem tem o elenco, as cenas com os lugares e os planos (tipo, foco, lado, movimento, rostos, ações e poses), tudo preso a palavras.
    - Valida com mensagens em português para o LLM corrigir e junta o plano curto (menos de 0,9 s) com o vizinho.
    - Quem está sentado mantém as pernas da marca na pose pedida. Objeto na mão segura o braço; o balde de pipoca no colo solta os braços quando a pose pede.
    - Olhar para alguém vira giro do corpo mais giro da cabeça. Também entram as piscadas e a nuvem, a chuva e o raio do clima.
  - `camera.py`: transforma tipo de plano (close, médio, geral, aberto, por cima do ombro), foco, lado e movimento em alvo, yaw, pitch, distância e lente.
    - A conferência sem Blender projeta cabeças e corpos e procura: rosto fora da tela, rosto na faixa da legenda, pessoa de costas, rosto tampado por outra pessoa e câmera dentro de alguém.
    - Desde o teste, também procura alguém fora de foco tampando mais de 4% do quadro.
    - Ela tenta ângulos vizinhos e fica com o que tem menos problemas.
  - `blender/cena3d.py --mira` e `motor.mira`: montam a cena e lançam raios da câmera até cada cabeça em foco, no primeiro e no último quadro do plano.
    - Se o raio bate antes em parede, balcão ou mão de alguém, a câmera é recusada.
    - Leva ~1 s por cenário e não renderiza nada.
- Teste com um roteiro novo, "O cinema onde rir custa caro" (`library/estudos/teste-fase1-cinema/`): 7 falas, 3 vozes Kokoro, 23,9 s e 67 palavras.
  - O LLM decupou em 31 s, sem erro de validação: 11 planos em 2 cenas. A segunda cena é a mesma sala com a nuvem de chuva em cima da Lia.
  - Câmeras conferidas no Blender em 6 s, prévia do vídeo todo em 1,0 min e conferência de quadros com 0 problema em 11 planos.
  - A primeira prévia tinha 2 planos de 11 com defeito: nos dois closes do Lauro, a nuca da Lia tampava um terço do quadro, porque o raio até o rosto dele passava livre.
  - Ela também tinha 1 pose pedida sem efeito: mãos no rosto, com o balde de pipoca prendendo os braços.
  - Os dois defeitos viraram regra do motor, sem mexer nos planos: a câmera passou a medir quanto do quadro quem está fora de foco tampa, e o balde no colo solta os braços.
  - Com a mesma decupagem recompilada, os dois closes mudaram de ângulo. No último, a mira achou a mão da Lia (agora no rosto) na frente do rosto do Lauro e recalculou sozinha. A prévia final ficou com 0 plano a consertar.
  - Render final: **12,0 min** (717 quadros a 30 qps, ~1,0 s/quadro), com conferência sem problema nos 11 planos.
  - Legenda palavra a palavra, trilha (alegre e, na parte da dívida, piano triste com a chuva da nuvem) e normalização a −14 LUFS (`scripts/final.py`): 24 s. Vídeo em `render/cinema3d.mp4`.
  - Caminho todo, de máquina: decupagem 31 s, câmeras 7 s, prévia 1,0 min, render 12,0 min e montagem 24 s, ~14 min para 24 s de vídeo.
- Achado no motor: o `clipes.junta` perdia o último quadro quando a voz acabava antes do vídeo (aqui, 3 ms antes), por causa do `-shortest`. Agora a voz ganha silêncio no fim (`apad`) e o vídeo manda na duração.
- Limites que ficaram:
  - o LLM escolhe a expressão pela descrição. "Orgulho" (satisfeito, convencido) sai de olhos fechados e sorrindo, e pareceu riso na fala "eu nunca rio de nada";
  - a medida de quem tampa o quadro só conhece pessoas. Cenário na frente da câmera, como o encosto de uma poltrona, não conta;
  - o alinhamento das palavras saiu estimado, porque o Whisper não coube na RAM com o Unity aberto. No app, a voz já vem alinhada.

### Fase 2: dentro do app

**Entrega:** escolher "3D de blocos" em Novo vídeo e criar o vídeo pela tela Cenas, sem abrir o terminal.

- **Estilo** `presets/styles/3d-blocos-short.yaml` com `family: three_d`.
  - `three_d` entra em `FAMILIES_V1` só quando o app acha o Blender instalado. Sem o Blender, o estilo não aparece.
- **Storyboard:** passa a pedir também a encenação. `scene_needs_image` devolve False nas cenas 3D, então o Codex não é chamado.
- **Job `cenas3d`**, no molde do `video_clips`:
  - fila com um Blender por vez, que não roda junto com o Remotion;
  - progresso por plano no SSE;
  - cancelar encerra o Blender;
  - cache por plano, com a chave: encenação + falas + tamanho/qps + versão do motor.
- **Tela Cenas** (modo simples):
  - "Gerar N imagens" vira "Gerar cenas 3D" (a prévia), e a miniatura de cada cena passa a ser a prévia;
  - "Criar vídeo" gera a voz final, refaz em qualidade final só o que mudou e monta no Remotion como hoje.
  - A voz final vem antes da prévia. A voz de rascunho tem outro ritmo, e os cortes e a boca dependem do tempo das palavras.
- **Renderer:** um `prov: '3d'` em `SceneView.tsx:312` toca o clipe:
  - sem grão nem vinheta;
  - sem a cor do estilo;
  - com corte seco;
  - com o número exato de quadros da cena, para não cair em câmera lenta nem congelar (`fx/math.ts:371-372`).
- **Pronto quando** você cria um Short 3D do começo ao fim pelo app.

Entregue em 3 partes: (1) o motor no pipeline, (2) a tela Cenas e (3) refazer só o plano que mudou, com a boca pelo áudio.

**Feito, parte 1 (05/12/2026): o motor no pipeline.**
- **Estilo** `3d-blocos-short.yaml` (`family: three_d`):
  - aparece em Novo vídeo só quando `blender_exec.disponivel()` acha o Blender (a resposta fica guardada por 5 min);
  - nunca entra no catálogo que o LLM usa para sugerir estilo;
  - sem câmera, efeito ou transição do estilo por cima: a câmera é a do 3D e o corte é seco;
  - a legenda tem fundo transparente, o que desliga a tarja escura que o renderer põe atrás dela sobre imagem. No 3D claro a tarja virava uma faixa suja por cima dos bonecos; o contorno preto já garante a leitura, como no teste aprovado.
- **Storyboard 3D sem LLM:** uma cena por fala, sem imagem (`Visual(type="none")`), então nada de Codex nem de aviso de imagem faltando na geração.
- **Mudança no plano:** a encenação não sai no storyboard. Ela depende do tempo das palavras da voz final, que só existe no Builder.
  - Por isso a voz de rascunho não roda no estilo 3D (`voice.preview.local: false`): a prévia já sai com a voz final.
- **No Builder** (`workers/pipeline/cenas3d.py`), depois da narração e da linha do tempo, há quatro etapas, cada uma com cache próprio:
  - `decupagem3d`: o LLM decupa. A chave é o texto e quem fala em cada palavra, a ideia, o idioma, o pedido e o catálogo.
  - `encenacao3d`: compila com os tempos reais, confere as câmeras no Blender e grava a voz inteira ao lado (`voz.wav`, que move a boca e o aceno).
  - `video3d`: o render. Na prévia são 25% do tamanho, 1 amostra e 1 quadro a cada 2, com cada plano voltando ao número exato de quadros a 30 qps antes de juntar; no final, é a qualidade do motor.
  - `cena3d`: o vídeo contínuo é cortado no quadro exato de cada cena do app, com 1 quadro de folga. O pôster (quadro do meio) vira a base da capa.
- **Mudança no plano:** não há job `cenas3d` separado. O 3D roda dentro do job de render (prévia ou final), na mesma fila do app.
  - Um Blender por vez na máquina: o segundo vídeo 3D espera a vez ("Esperando o outro vídeo 3D terminar").
  - Cancelar encerra o Blender, mesmo quando ele está calado no meio de um quadro.
  - O progresso anda por plano.
- **Mudança no plano:** o renderer não mudou. Cada cena recebe o seu trecho como mídia própria (`prov: "own"`), que toca em velocidade normal. O quadro de folga garante que ele nunca chega ao fim do arquivo.
- **Teste pelo app:** "O dentista que cobra POR SORRISO" (`prj_i930jhonhq`), com 5 falas e 50,1 s de vídeo. Saíram 18 planos em 3 cenas.
  - Tempos: decupagem ~70 s, câmeras ~10 s, Blender ~14 min (~45 s por plano) e Remotion ~2 min, ~18 min no total.
  - O vídeo final bate quadro a quadro com o 3D, a −14,1 LUFS e sem aviso.
  - Refazer sem mudança reaproveita todo o 3D do cache; só a montagem no Remotion roda de novo.
- **Achado no teste:** o paciente deitado na cadeira do dentista virava o corpo 50° para olhar o dentista e ficava atravessado na cadeira.
  - Os closes dele, na altura da cabeça, mostravam a nuca e o ombro na frente do rosto (6 planos de 18).
  - Virou regra do motor (versão 0.2):
    - deitado, o corpo fica na marca e só a cabeça vira;
    - a câmera conhece o giro da cabeça (`Pessoa.giro`);
    - no close e no médio de quem tem o rosto apontado para cima, a câmera sobe até 35° e olha para baixo, na direção do rosto.
- **Roteiro de ficção.** Sua opinião sobre o vídeo do dentista: a animação ficou boa, mas o roteiro saiu fraco e sem graça perto do primeiro teste, e a chamada ficou padronizada.
  - Causa: o roteiro saía do pedido dos vídeos informativos ("o vídeo responde UMA pergunta", "E o contrário também existe:") e virava uma lista de piadas em terceira pessoa. A chamada fixa do estilo fechava o vídeo.
  - Agora o estilo pede `script.kind: ficcao`, que troca o pedido (`authoring.FICTION_SYSTEM`) pela receita do teste aprovado:
    - narrador em primeira pessoa que sofre com a ideia;
    - 3 ou 4 piadas rápidas de consequência;
    - plantio e colheita;
    - clímax contra o relógio, virada e fim de coração quente.
  - A chamada é escrita para cada vídeo, brincando com a ideia dele.
  - Quem fala ganha voz própria do Gemini. A voz vai para `style_overrides.script.speakers` do projeto, e o narrador mantém a dele.
  - Alvo de 70 s (de 45 a 90), porque a história precisa de tempo.
  - Mesma premissa, roteiro novo (`prj_r90m1zjxo8`): 233 palavras, com Bia e o doutor falando e a chamada "Curte o vídeo enquanto sorrir aqui ainda não custa dez reais."
  - O vídeo dele tem 87 s, 35 planos, 6 bonecos e 7 cenas (cadeira do dentista e rua), e o render levou 26 min.
  - Achado nesse vídeo: o diretor pediu "saia" sem cor, como o catálogo oferece, e o Blender caía na conferência das câmeras. Agora a saia sem cor usa a cor da calça, e um teste confere que toda cor de extra tem padrão.
  - Ficou de fora: no close de quem está em pé ao lado da cadeira, o braço levantado do paciente às vezes enche a frente do quadro. A medida de quem tampa a câmera só conhece cabeça e tronco.
- **Receita refeita (06/12).** Sua opinião sobre os 3 vídeos de 05/12 (avó lutadora, firma do espirro, bicho do cinema): os três têm os mesmos vícios (nuvem em cima de alguém, chuva, estrutura igual), ganchos fracos e conteúdo desinteressante.
  - Causa no roteiro: a receita de 05/12 virou molde. Os três têm três tentativas em lista, relógio até um prazo, onomatopeia como piada, "Curte o vídeo, senão…" e fim de rotina fofa.
  - Causa no diretor: o catálogo descrevia as nuvens como "azar, tristeza, mentira", e toda tristeza virava nuvem de chuva em cima do narrador. A rua com tempestade apareceu em 2 dos 3.
  - Estudo de 6 Shorts narrados que você mandou (0,5 a 5 mi de views):
    - uma lei com preço que não volta, quase sempre um jogo ou costume conhecido levado ao pé da letra;
    - perigo e pergunta aberta já no gancho;
    - 2 ou 3 regras precisas, todas reaproveitadas, e o clímax resolvido por uma brecha na regra;
    - detalhes do mundo que viram pista;
    - uma corrente de perguntas no lugar de uma lista de tentativas;
    - coração (perda, sacrifício, amor);
    - fim com retorno ou arrepio.
    - Têm 140 a 180 s, a ~4 palavras/s, com um plano novo por frase (mediana de 1,25 a 2,25 s), insertos de objeto e texto dentro do mundo.
  - Mudou no roteiro:
    - `FICTION_SYSTEM` com esses 7 princípios e uma lista de vícios proibidos;
    - na ficção, as etapas do estilo viram ingredientes, sem ordem. Com a ordem fixa, os 3 roteiros novos abriram o 2º trecho com "As regras são…" e o 3º com "Por isso…";
    - o pedido traz os 6 roteiros recentes do estilo (começo, fim, nomes e aberturas de trecho), para o novo não repetir;
    - alvo de 100 s, voz a 1,1 com 0,12 s entre falas.
  - Mudou no diretor e no motor (versão 0.4):
    - nuvem, chuva e tempestade só quando o roteiro fala delas (`compila.fala_de_chuva`). Fora disso, o compilador troca o clima e tira a nuvem, com aviso;
    - a mesma ação no máximo duas vezes no vídeo;
    - planos de 1,2 a 2,8 s.
  - Ficou de fora: o motor não tem noite, multidão, objeto gigante, inserto de objeto, texto dentro do mundo nem flashback. É o que as referências mais usam no visual.
- **Limites que ficaram (próximas partes):**
  - com as etapas automáticas ligadas, "Criar vídeo" vai direto ao final, sem prévia 3D;
  - a tela Cenas ainda mostra "Sem imagem" e avisos de imagem nas cenas 3D;
  - mudar uma fala refaz o vídeo 3D inteiro.

### Fase 3: crescer, depois de usar

- "Pedir à IA" mexe na encenação ("câmera mais perto", "ela ri aqui") e refaz só aquele plano.
- Gerador de cenários a partir de peças (cômodo, loja, rua, escola...), para histórias que não cabem nos 18 cenários.
- Personagem novo a partir do `look` do roteiro (roupa, cabelo, cor), guardado no canal.
- Outros idiomas. No começo, a boca segue só o idioma principal.

## Riscos e limites

- **História sem cenário no catálogo.** Até o gerador da fase 3 existir, o LLM escolhe o cenário mais próximo. É o ponto mais caro do plano.
- **Qualidade da encenação do LLM**, principalmente a continuidade (quem está onde de um plano para o outro). A fase 1 testa isso antes de qualquer tela.
- **Tempo de máquina** de ~55 min por Short de 83 s (medido: prévia 5 min, final 38,5 min, montagem 2,4 min), em segundo plano. Com pouca RAM livre, não dá para rodar o Blender, o Remotion e o Whisper ao mesmo tempo.
- **Dependência nova:** Blender 4.2 instalado (ADR 0001, stack local no Windows).
- **Perda de qualidade.** Hoje um clipe passa por proxy CRF 20, depois por JPEG q92 e por fim h264. O clipe 3D tem que entrar sem o proxy.
- **Direitos.** Os bonecos de blocos e os rostos são nossos. As trilhas usadas no teste são CC BY e exigem crédito na descrição.

## Decisões suas

1. 3D a 30 qps? Desde a fase 0 é o padrão do motor (o mesmo do app) e corta o render pela metade. O teste foi feito a 60, que continua possível com `--qps 60`.
2. Começar pela fase 0? Sim (04/12). Feita.
3. Liberar espaço no C:? Em 04/12 sobravam 7 GB de 933 GB. Só os PNG do teste a 60 qps (`render3d/quadros/`) ocupam 9,2 GB, e o motor não precisa deles.
