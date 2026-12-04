# ADR 0005: vídeo 3D de bonecos de blocos (motor Blender)

Status: fase 0 feita (04/12/2026): o motor existe como pacote, sem tela. Fases 1 a 3 continuam propostas; o app ainda não usa o motor.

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
| Encenação e cenários | ~1 h só para encenar os 83 s (sem contar as horas nos 18 cenários) | ~5 min, se a história couber no catálogo | LLM com catálogo fechado |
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
