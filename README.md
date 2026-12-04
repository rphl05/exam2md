# exam2md — Provas em PDF e Word viram Markdown com fórmulas em LaTeX

O **exam2md** transforma uma prova em **PDF** ou em **Word (.docx)** (EEAR/CFS, EPCAR, EsPCEx, VUNESP, FGV, ENEM, concursos em geral) em um arquivo de texto **Markdown** que você pode editar, com:

- as questões e alternativas na ordem certa, mesmo em provas de duas colunas;
- **negrito**, *itálico*, <u>sublinhado</u> e quebras de linha preservados;
- fórmulas convertidas para **LaTeX** (`$\frac{2x}{1 - 2x}$`, `$\sqrt{3}$`, `$x^{2}$`);
- as **imagens** salvas em uma pasta, com o nome da questão em que aparecem.

Tudo roda **no seu computador**: nenhum arquivo é enviado para a internet (a não ser que você ligue a [classificação com IA](#classificar-matéria-e-comentar-com-ia), que é opcional). Funciona no Windows, macOS e Linux.

```
prova.pdf   →   prova.md               ← o texto da prova, com as fórmulas
ou .docx        prova_images/
                  ├── prova_q05_1.png        ← figura da questão 05
                  ├── prova_q53_altB_1.png   ← figura da alternativa B da questão 53
                  └── prova_pag01_1.png      ← imagem antes da 1ª questão (capa)
```

---

## Instalação

Escolha **uma** das opções. A instalação leva de 2 a 5 minutos e precisa de internet só nessa hora.

### Opção 1 — Um comando (recomendado)

O instalador baixa o exam2md, instala o Python se precisar e cria um atalho na área de trabalho.

**Windows**

1. Aperte a tecla **Windows**, digite **PowerShell** e aperte **Enter**.
2. Cole o comando abaixo (botão direito do mouse cola) e aperte **Enter**:

```powershell
irm https://raw.githubusercontent.com/rphl05/exam2md/main/instalar.ps1 | iex
```

**macOS** — abra o app **Terminal** (Cmd+Espaço, digite "Terminal") e cole:

```bash
curl -fsSL https://raw.githubusercontent.com/rphl05/exam2md/main/instalar.sh | bash
```

**Linux** — abra um terminal e cole o mesmo comando:

```bash
curl -fsSL https://raw.githubusercontent.com/rphl05/exam2md/main/instalar.sh | bash
```

No fim, o exam2md abre sozinho no navegador. Os arquivos ficam na pasta **`exam2md`**, dentro da sua pasta de usuário.

> No macOS e no Linux, o Python 3.10+ precisa estar instalado. Se não estiver, o instalador avisa como instalar
> (macOS: [python.org/downloads](https://www.python.org/downloads/); Ubuntu/Debian: `sudo apt install python3 python3-venv`).

### Opção 2 — Baixar o ZIP (sem digitar comandos)

1. Instale o [Python](https://www.python.org/downloads/) (3.10 ou mais novo). **No Windows, marque a caixa "Add python.exe to PATH"** na primeira tela do instalador.
2. Nesta página do GitHub, clique no botão verde **Code** → **Download ZIP** e descompacte o arquivo.
3. Abra a pasta e dê dois cliques em:
   - **Windows:** `Iniciar.bat`
   - **macOS:** `Iniciar.command` (na primeira vez: botão direito → **Abrir** → **Abrir**)
   - **Linux:** `iniciar.sh`

Na primeira vez ele prepara tudo sozinho (de 1 a 3 minutos). Nas próximas, abre na hora.

---

## Como usar

### Pelo navegador

1. Abra o atalho **exam2md** (ou o `Iniciar` da pasta). Uma janela preta abre e o navegador mostra o exam2md.
   **Deixe a janela preta aberta** enquanto usar; feche quando terminar.
2. Arraste uma ou mais provas (PDF ou Word .docx) para a área tracejada (ou clique nela para escolher).
3. Clique em **Converter** e acompanhe o progresso.
4. Clique em **Baixar**. Você recebe um `.zip` com o `prova.md` e a pasta de imagens. Também dá para copiar o texto direto da prévia.

| Opção | Para que serve |
|---|---|
| Extrair imagens | Salva as figuras da prova na pasta `prova_images/` (ligado por padrão) |
| Fórmulas em imagem → LaTeX | Para provas em que as fórmulas são figuras, sem texto selecionável. Na primeira vez, clique em **Instalar este recurso** (~1,2 GB; também ativa a conversão de imagens) |
| Classificar a matéria e comentar (IA) | Cada questão ganha matéria, assunto e um comentário feitos por uma IA (Claude, ChatGPT, Gemini, Ollama…). Precisa de uma chave de API ([veja abaixo](#classificar-matéria-e-comentar-com-ia)) |
| Páginas | Converte só algumas páginas, ex.: `1-5, 8` (só PDF; o Word não tem páginas fixas) |

### Arrastando sobre o atalho (Windows)

Arraste uma ou mais provas (PDF ou .docx) sobre o atalho **exam2md - arraste provas aqui** (ou sobre o arquivo `Arraste provas aqui.bat`). O `.md` e a pasta de imagens são criados **ao lado de cada prova**.

### Como abrir o arquivo `.md`

O `.md` é texto puro: abre até no Bloco de Notas. Para ver as fórmulas e as imagens formatadas, use um editor de Markdown:

- [Obsidian](https://obsidian.md) ou [Typora](https://typora.io): abrem com fórmulas e imagens prontas;
- [VS Code](https://code.visualstudio.com): abra o arquivo e aperte **Ctrl+Shift+V**.

Mantenha o `.md` **na mesma pasta** que `prova_images/`, senão as imagens não aparecem.

## Imagem de uma fórmula ou questão

Também dá para enviar só uma **imagem** (print, foto ou recorte em PNG, JPG, WEBP, BMP, TIFF): arraste o arquivo na interface ou **cole um print com Ctrl+V**. Precisa do recurso **Fórmulas em imagem** instalado (botão **Instalar este recurso** na interface).

| A imagem contém | Resultado |
|---|---|
| Só uma fórmula | `$$x=\frac{-b\pm\sqrt{b^{2}-4ac}}{2a}$$` |
| Uma questão (texto + fórmulas) | O texto em português, com as fórmulas do meio do texto em `$...$` e as fórmulas em linha própria em `$$...$$` |

A opção **A imagem contém** aparece quando há uma imagem na lista. No modo padrão (**Detectar sozinho**), o exam2md decide sozinho se a imagem é uma fórmula ou uma questão.

Como funciona:

- **Fotos e prints** são preparados antes: a sombra e a cor do papel somem, a imagem é endireitada (até ±5°), prints pequenos são ampliados e a moldura da página (quando o recorte pega a borda da prova) é apagada.
- **Texto** é lido pelo [EasyOCR](https://github.com/JaidedAI/EasyOCR) em português. Rótulos de alternativa que o leitor pula ("a)", "c)") são relidos ou deduzidos pela sequência.
- **Fórmulas** são lidas pelo reconhecedor do [Pix2Text](https://github.com/breezedeus/Pix2Text) (MFR 1.5, licença MIT), inclusive frações no meio do texto. O modelo (~115 MB) é baixado na instalação do recurso e depois funciona sem internet.
- Quando a leitura de uma fórmula fica na dúvida, ela é lida de novo e só vale se as duas concordarem. Sem concordância, a questão fica com o texto lido e a fórmula sozinha fica como imagem: melhor isso que uma fórmula errada.

O reconhecimento pode errar símbolos (principalmente em fotos tortas, borradas ou com pouca resolução), então confira o resultado.

## Classificar matéria e comentar com IA

Opcional: o exam2md pode mandar as questões para uma **IA (LLM) da sua escolha**, que devolve para cada uma a matéria, o assunto e um comentário curto (o que a questão cobra, como resolver e, quando dá para ter certeza, a alternativa correta). O resultado entra no `.md`, logo depois das alternativas:

```
> **Matéria:** Matemática · **Assunto:** Função do 2º grau
>
> **Comentário (IA):** A questão cobra o vértice da parábola ...
```

| Provedor | Onde criar a chave |
|---|---|
| Anthropic (Claude) | [console.anthropic.com](https://console.anthropic.com/settings/keys) |
| OpenAI (ChatGPT) | [platform.openai.com](https://platform.openai.com/api-keys) |
| Google Gemini | [aistudio.google.com](https://aistudio.google.com/apikey) |
| DeepSeek, Groq, Mistral, OpenRouter | no painel de cada um (o link aparece na interface) |
| Ollama | sem chave: roda no seu computador ([ollama.com](https://ollama.com)); nada sai da máquina |
| Outro | qualquer API compatível com a da OpenAI (`/chat/completions`): informe o endereço, a chave e o modelo |

1. Na interface, clique em **Configurar chave de API** e escolha o provedor.
2. Cole a chave e clique em **Listar modelos**: isso confere a chave e mostra os modelos dela. Escolha um (dá para digitar parte do nome).
3. Clique em **Salvar e usar** e marque **Classificar a matéria e comentar cada questão (IA)**. Converta normalmente.

- Cada provedor guarda a sua chave: dá para trocar de IA sem digitar a chave de novo. As chaves ficam só neste computador, em `~/.exam2md/config.json` (pasta do usuário, fora da pasta do exam2md). A interface mostra só o começo e o fim delas.
- Com a opção ligada, **o texto da prova é enviado para a API do provedor escolhido** (exceto no Ollama, que é local), e o uso pode ser cobrado na sua conta. As imagens não são enviadas: se a questão depende de uma figura, o comentário avisa.
- Quanto melhor o modelo, melhores os comentários; modelos pequenos (principalmente os locais) erram mais a alternativa correta.
- Se a IA falhar (sem internet, sem créditos), a conversão sai normalmente, só sem os comentários.
- A IA pode errar a matéria ou o comentário: confira, principalmente a alternativa indicada.

Pela linha de comando, com um `.md` já convertido:

```bash
python classificar.py --listar-modelos --provedor openai            # pede a chave e lista os modelos
python classificar.py --salvar-chave --provedor openai --modelo NOME  # pede a chave e salva
python classificar.py --salvar-chave --provedor ollama --modelo NOME  # Ollama: Enter na chave
python classificar.py --salvar-chave --provedor outro --base-url https://api.exemplo.com/v1 --modelo NOME
python classificar.py prova.md                       # classifica com a IA salva por último
python classificar.py prova.md -o prova_comentada.md --provedor anthropic --modelo claude-sonnet-5-5
python classificar.py --remover-chave --provedor openai
```

Rodar de novo no mesmo arquivo substitui os comentários antigos (não duplica).

## Provas em Word (.docx)

O exam2md lê o arquivo do Word diretamente (não precisa ter o Word instalado) e entende os jeitos mais comuns de montar uma prova:

| No Word | No Markdown |
|---|---|
| Numeração automática (listas `1.`, `01`, `a)`, `I-`) | O número/letra aparece no texto, contado como o Word conta |
| Numeração digitada (`**21)**`, `Questão 5`, `(A)`) | Reconhecida do mesmo jeito para nomear as imagens |
| Equações do Word (Inserir > Equação) | LaTeX exato: `$\frac{-b\pm \sqrt{b^{2}-4ac}}{2a}$` |
| Equações do **MathType** ou do Editor de Equações 3.0 | LaTeX exato, lido de dentro do objeto (sem OCR) |
| Sobrescrito / subscrito | `$x^{2}$`, `$H_{2}O$`, `1º`, `2ª` |
| Negrito, itálico, sublinhado, fonte Symbol (→, ≤, π) | Preservados |
| Imagens (PNG, JPG, WMF/EMF) | Salvas em `prova_images/` com o nome da questão e da alternativa |
| Tabelas de dados | Tabelas Markdown; tabelas usadas só para diagramar são desmontadas em texto |
| Caixas de texto, notas de rodapé, títulos | Texto da caixa logo após o parágrafo; notas no fim (`[^1]`); títulos como `#` |

Arquivos `.doc` (formato antigo) não são lidos: abra no Word e use **Salvar como > Documento do Word (.docx)**.

---

## Atualizar e desinstalar

- **Atualizar:** rode o comando de instalação de novo. Ele baixa a versão mais nova e mantém o que já foi instalado.
- **Desinstalar:** apague a pasta `exam2md` da sua pasta de usuário e os atalhos.

## Problemas comuns

| O que aparece | O que fazer |
|---|---|
| "Python não encontrado" | Instale pelo [python.org](https://www.python.org/downloads/) marcando **"Add python.exe to PATH"** e abra de novo. No Windows, o `Iniciar.bat` oferece instalar sozinho |
| Windows: aviso de segurança ao abrir o `Iniciar.bat` | Aparece em arquivos baixados da internet. Clique em **Executar** (ou **Mais informações** → **Executar assim mesmo**) |
| macOS: "não pode ser aberto porque é de um desenvolvedor não identificado" | Botão direito no arquivo → **Abrir** → **Abrir** |
| O navegador não abriu | Abra à mão o endereço mostrado na janela preta (ex.: `http://localhost:8000`) |
| Erro estranho depois de atualizar | Recarregue a página com **Ctrl+F5** (macOS: **Cmd+Shift+R**) |
| PDF escaneado (foto/scan, sem texto selecionável) | Sai quase vazio. Veja o modo `--ocr` em [Uso avançado](#uso-avançado) |
| Uma fórmula ficou como imagem mesmo com "Fórmulas em imagem" | É de propósito: quando o reconhecimento não é confiável (vários sistemas lado a lado, por exemplo), a imagem original é mantida para não gerar uma fórmula errada |

---

## O que o conversor preserva

| Elemento | Saída |
|---|---|
| Duas colunas | Lidas na ordem certa (esquerda, depois direita), com cabeçalho em largura total |
| Frações e radicais | `$\frac{2x}{1 - 2x}$`, `$\sqrt{3}$` |
| Sub/sobrescritos | `$x^{2}$`, `$H_{2}O$`; ordinais viram `1º`, `2ª` |
| Negrito / itálico | `**texto**`, `*texto*`, `***texto***` (pela fonte do PDF) |
| Sublinhado | `<u>termo</u>`, essencial em "assinale o termo sublinhado" |
| Lacunas `____` | `\_\_\_\_\_` (ex.: questões de crase) |
| Quebras de linha | Junta só as linhas quebradas pela margem; versos, listas, alternativas e parágrafos ficam separados |
| Hifenização | `apli-` + `cado` → `aplicado`; `pé-` + `-rapado` → `pé-rapado` |
| `R$` | Escapado como `R\$` para não virar fórmula |
| Imagens e figuras desenhadas | Recortadas como PNG na posição em que aparecem no texto, inclusive gráficos e figuras geométricas feitos com vetores |
| Tabelas | Linhas da tabela não são coladas num parágrafo |
| Cabeçalhos/rodapés repetidos | Removidos ("Confidencial até…", "Página 3", nome do concurso) |

As fórmulas usam `$...$` (no meio do texto) e `$$...$$` (em destaque), compatíveis com Obsidian, Typora, VS Code, KaTeX, MathJax, Jupyter e GitHub.

## Limitações conhecidas

- **Tabelas do PDF** saem como texto linha a linha (as do Word viram tabela Markdown).
- Caixas decorativas da capa podem sair como imagem.
- Mais de 2 colunas não são detectadas.
- O reconhecimento de fórmulas em imagem às vezes erra dígitos: confira o resultado.
- Uma figura compartilhada por várias questões ("Leia a tira para responder às questões 01 e 02") recebe o nome da questão anterior a ela.
- **Word:** imagens soltas na página (flutuantes) saem logo depois do parágrafo em que estão ancoradas. Em documentos convertidos de PDF para Word, o Word costuma agrupar todas as imagens de uma página num só bloco, e elas ficam todas na mesma questão.
- **Word:** figuras desenhadas com as formas do Word (setas, retângulos, linhas) não viram imagem; WMF/EMF só são convertidos para PNG no Windows (nos outros sistemas ficam no formato original).

---

## Uso avançado

### Linha de comando

Com o ambiente instalado (pasta `.venv`), use o Python dele: `.venv\Scripts\python` no Windows ou `.venv/bin/python` no macOS/Linux.

```bash
python reconstruir.py prova.pdf                  # prova.md + prova_images/
python reconstruir.py prova.pdf -o saida/p.md    # nome/pasta de saída
python reconstruir.py prova.pdf --pages 1,3-5    # só algumas páginas
python reconstruir.py prova.pdf --no-images      # sem extrair imagens
python reconstruir.py prova.pdf --hybrid         # fórmulas em imagem → LaTeX (pix2tex)
python reconstruir.py prova.pdf --ocr            # PDF escaneado (Nougat)
python reconstruir.py prova.docx                 # prova do Word
python reconstruir.py questao.png                # imagem de fórmula ou questão (detecta sozinho)
python reconstruir.py formula.jpg --imagem formula   # força: só fórmula (ou --imagem questao)

python exam2md_batch.py provas/ -o saida/        # lote: pasta inteira (PDF e .docx)
python api.py --abrir                            # só o servidor web (porta 8000)
```

| Modo | Quando usar | Como funciona |
|---|---|---|
| Padrão | PDF digital (texto selecionável) | `pdfplumber` lê texto, fontes e vetores do PDF. ~0,5 s por página |
| `--hybrid` | Fórmulas como imagem ou desenho | Padrão + `pix2tex` nas imagens pequenas com cara de fórmula. Quando o resultado não é confiável (LaTeX malformado, vários blocos lado a lado, caixas), mantém a imagem e avisa no console. Instale com `python exam2md_launcher.py --instalar-formulas` |
| `--ocr` | PDF escaneado | Usa o [Nougat](https://github.com/facebookresearch/nougat) em um ambiente separado. Instale com `python exam2md_launcher.py --instalar-ocr` (~2 GB) |

### Opções do instalador

| Variável | Efeito |
|---|---|
| `EXAM2MD_DESTINO` | Instala em outra pasta (padrão: `~/exam2md`) |
| `EXAM2MD_NAO_ABRIR=1` | Não abre o exam2md no fim da instalação |

### API local

O servidor escuta só em `127.0.0.1` e apaga as conversões depois de 6 h.

```
POST /convert                 files=<pdf|docx|png|jpg>[, ...]  pages="1,3-5"  extrair_imagens=true  formulas_imagem=false
                              modo_imagem=auto|formula|questao   (só para imagens)
                              → {"job_id": "..."}
GET  /jobs/{job_id}           status, progresso (%), resultados e prévia do Markdown
GET  /jobs/{job_id}/download  .md, ou .zip com prova.md + prova_images/
GET  /recursos                recursos opcionais instalados (fórmulas em imagem)
POST /recursos/formulas       instala o reconhecimento de fórmulas (pix2tex)
GET  /ia                      provedores, chaves salvas (mascaradas), modelo e provedor ativo
POST /ia/modelos              {"provedor": "openai", "chave": "...", "base_url": null}  confere a chave e lista os modelos
POST /ia                      {"provedor": "openai", "chave": "...", "modelo": "...", "base_url": null}  testa, salva e ativa
DELETE /ia?provedor=openai    apaga a chave salva do provedor
POST /convert ... classificar_ia=true   classifica matéria + comentário de cada questão
```

### Estrutura

```
Iniciar.bat / Iniciar.command / iniciar.sh   abrir com duplo clique
Arraste provas aqui.bat                       conversão direta, arrastando PDFs/.docx
instalar.ps1 / instalar.sh                    instaladores de um comando
exam2md_launcher.py   prepara o .venv, instala recursos opcionais e sobe o servidor
reconstruir.py        conversor (CLI e biblioteca: converter(arquivo, md, paginas, pasta_imagens, ...))
docx2md.py            leitor de provas do Word (.docx): numeração, equações OMML, imagens, tabelas
mtef.py               equações do MathType/Editor de Equações (MTEF) -> LaTeX
imagem2md.py          imagem de fórmula/questão -> Markdown (EasyOCR para o texto, MFR do Pix2Text para as fórmulas)
classificar.py        matéria + assunto + comentário de cada questão com a LLM escolhida (chaves em ~/.exam2md)
api.py                servidor local (FastAPI) + interface em web/index.html
exam2md_batch.py      conversão em lote
```

## Licença

MIT.
