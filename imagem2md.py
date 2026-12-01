"""Imagem (foto, print ou recorte) de uma fórmula ou de uma questão -> Markdown com LaTeX.

    python reconstruir.py formula.png                 # detecta sozinho: fórmula ou questão
    python reconstruir.py questao.jpg --imagem questao

Como funciona:
  - Preparo: tira sombra/cor do papel, apaga a moldura da página, endireita e
    amplia prints pequenos (melhorar_imagem).
  - Fórmula sozinha: o MFR do Pix2Text (ONNX) lê a imagem inteira -> $$...$$.
  - Questão (texto + fórmulas): o EasyOCR acha as palavras (em português) e a
    posição de cada uma. Palavras com cara de matemática (=, +, x2, f(x), log,
    frações empilhadas...) são agrupadas em trechos, e cada trecho é recortado e
    lido pelo MFR, virando $...$ no texto (ou $$...$$ numa linha só de fórmula).
    Leitura na dúvida é refeita e só vale se concordar; senão fica o texto lido.
  - Sem o MFR (modelo não baixado e sem internet), o pix2tex é a reserva.

Precisa do recurso opcional "Fórmulas em imagem" (EasyOCR + MFR + pix2tex):
    python exam2md_launcher.py --instalar-formulas
"""

import collections
import re
import shutil
import statistics
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

FORMATOS_IMAGEM = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif")
MODOS_IMAGEM = ("auto", "formula", "questao")

_LEITOR_TEXTO = None


class RecursoAusente(RuntimeError):
    """O reconhecimento de fórmulas/texto em imagem não está instalado."""


AVISO_INSTALAR = ("Para converter imagens, instale o recurso 'Fórmulas em imagem' "
                  "(botão na interface, ou: python exam2md_launcher.py --instalar-formulas)")


def carregar_leitor_texto():
    """EasyOCR (português + inglês), carregado uma vez por processo."""
    global _LEITOR_TEXTO
    if _LEITOR_TEXTO is None:
        try:
            import easyocr
        except ImportError as e:
            raise RecursoAusente(AVISO_INSTALAR) from e
        print("Carregando leitor de texto (EasyOCR)...", file=sys.stderr)
        _LEITOR_TEXTO = easyocr.Reader(["pt", "en"], gpu=False, verbose=False)
    return _LEITOR_TEXTO


# Reconhecedor de fórmulas do Pix2Text (MFR 1.5, licença MIT): TrOCR exportado
# para ONNX. Acerta bem mais que o pix2tex e lê cada fórmula em ~1 s. Roda direto
# no onnxruntime (sem o pacote pix2text, cujas dependências conflitam entre si).
MFR_REPO = "breezedeus/pix2text-mfr-1.5"
MFR_REVISAO = "1cef9f0bdcd6a4c63df7de1311fb0894593340cc"
MFR_ARQUIVOS = ["encoder_model.onnx", "decoder_model.onnx", "tokenizer.json"]
_LEITOR_MFR = None


def baixar_modelo_mfr(local_only: bool = False) -> Path:
    """Pasta com o modelo (baixa ~115 MB na 1ª vez; depois funciona sem internet)."""
    from huggingface_hub import snapshot_download
    return Path(snapshot_download(MFR_REPO, revision=MFR_REVISAO, allow_patterns=MFR_ARQUIVOS,
                                  local_files_only=local_only))


class LeitorMFR:
    """Imagem de fórmula -> (LaTeX, confiança). Confiança = menor probabilidade
    entre os símbolos escolhidos: um símbolo duvidoso já torna a leitura suspeita."""

    LADO = 384          # o modelo vê a imagem como 384 x 384
    INICIO, FIM = 1, 2  # tokens de início e fim
    MAX_TOKENS = 300

    def __init__(self, pasta: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        opcoes = ort.SessionOptions()
        opcoes.log_severity_level = 3
        self.encoder = ort.InferenceSession(str(pasta / "encoder_model.onnx"), opcoes,
                                            providers=["CPUExecutionProvider"])
        self.decoder = ort.InferenceSession(str(pasta / "decoder_model.onnx"), opcoes,
                                            providers=["CPUExecutionProvider"])
        self.tokens = Tokenizer.from_file(str(pasta / "tokenizer.json"))

    def __call__(self, img):
        import numpy as np
        from PIL import Image
        x = img.convert("RGB").resize((self.LADO, self.LADO), Image.BICUBIC)
        x = (np.asarray(x, np.float32) / 255 - 0.5) / 0.5
        estados = self.encoder.run(None, {"pixel_values": x.transpose(2, 0, 1)[None]})[0]
        ids, menor = [self.INICIO], 1.0
        for _ in range(self.MAX_TOKENS):
            logits = self.decoder.run(None, {"input_ids": np.array([ids], np.int64),
                                             "encoder_hidden_states": estados})[0][0, -1]
            proximo = int(logits.argmax())
            p = np.exp(logits - logits.max())
            menor = min(menor, float(p[proximo] / p.sum()))
            if proximo == self.FIM:
                break
            ids.append(proximo)
        else:
            return "", 0.0  # não terminou: leitura em loop
        return self.tokens.decode(ids[1:], skip_special_tokens=True), menor


def carregar_mfr() -> Optional[LeitorMFR]:
    """Carrega o MFR uma vez por processo. None se faltar dependência ou o modelo
    não puder ser baixado (sem internet na 1ª vez): aí o pix2tex é usado."""
    global _LEITOR_MFR
    if _LEITOR_MFR is None:
        try:
            try:
                pasta = baixar_modelo_mfr(local_only=True)
            except Exception:  # noqa: BLE001 - ainda não baixado
                print("Baixando o modelo de fórmulas (~115 MB, só na 1ª vez)...", file=sys.stderr)
                pasta = baixar_modelo_mfr()
            _LEITOR_MFR = LeitorMFR(pasta)
        except Exception as e:  # noqa: BLE001
            print(f"[aviso] reconhecedor de fórmulas MFR indisponível ({e}); usando o pix2tex",
                  file=sys.stderr)
            _LEITOR_MFR = False
    return _LEITOR_MFR or None


def _carregar_formulas():
    from reconstruir import carregar_pix2tex
    modelo = carregar_pix2tex()
    if modelo is None:
        raise RecursoAusente(AVISO_INSTALAR)
    return modelo


def abrir_imagem(caminho: Path):
    """Abre a imagem em RGB sobre fundo branco (PNG com transparência fica preto no OCR)."""
    from PIL import Image, ImageOps
    img = Image.open(caminho)
    img.seek(0)  # GIF/TIFF com vários quadros: só o primeiro
    img = ImageOps.exif_transpose(img)  # fotos de celular deitadas
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        fundo = Image.new("RGBA", img.size, "white")
        img = Image.alpha_composite(fundo, img)
    return img.convert("RGB")


# Altura mínima (px) de uma linha de texto para o EasyOCR ler bem; prints
# pequenos são ampliados até isso
ALTURA_MIN_LINHA = 30


def _angulo_inclinacao(tinta) -> float:
    """Ângulo (graus) que deixa as linhas de texto na horizontal: o que maximiza
    a variação da projeção horizontal da tinta (linhas nítidas = picos altos)."""
    import numpy as np
    from PIL import Image
    pequena = tinta
    if max(tinta.size) > 900:
        f = 900 / max(tinta.size)
        pequena = tinta.resize((max(1, int(tinta.width * f)), max(1, int(tinta.height * f))), Image.BILINEAR)

    def nota(angulo):
        a = np.asarray(pequena.rotate(angulo, resample=Image.BILINEAR, expand=False, fillcolor=0), np.float32)
        return float(np.var(a.sum(axis=1)))

    melhor = max(np.arange(-5, 5.01, 0.5), key=nota)
    melhor = max(np.arange(melhor - 0.4, melhor + 0.41, 0.1), key=nota)
    return float(melhor) if abs(nota(melhor) / max(nota(0.0), 1e-6) - 1) > 0.03 else 0.0


def _apagar_bordas(a):
    """Apaga moldura/borda de tabela perto das margens (recorte de prova com o
    quadro da página): o EasyOCR lê a linha como "1" ou "|" e perde o número da
    questão e os "a)". Só linhas retas longas na faixa de 12% junto à borda, para
    não apagar traço de fração."""
    import numpy as np
    tinta = a < 128
    h, w = tinta.shape
    for eixo, n in ((1, h), (0, w)):
        fracao = tinta.mean(axis=eixo)  # eixo 1: por linha; eixo 0: por coluna
        margem = max(2, int(0.12 * n))
        for i in list(range(margem)) + list(range(n - margem, n)):
            # Só a própria linha da borda: apagar a vizinha também comia o
            # 1º dígito do número da questão, colado na moldura
            if fracao[i] >= 0.6:
                if eixo == 1:
                    a[i, :] = 255
                else:
                    a[:, i] = 255
    return a


def melhorar_imagem(img):
    """Prepara fotos e prints para o reconhecimento: tira sombra e cor do papel
    (fundo branco uniforme), endireita a inclinação e amplia imagens pequenas.
    Num print limpo (fundo branco, reto) não muda quase nada."""
    import numpy as np
    from PIL import Image, ImageFilter, ImageOps

    cinza = img.convert("L")
    # Fundo estimado numa versão reduzida (rápido): o máximo local tira a tinta,
    # o borrão suaviza; dividir pelo fundo apaga sombras e o tom do papel
    f = min(1.0, 400 / max(cinza.size))
    reduzida = cinza.resize((max(1, int(cinza.width * f)), max(1, int(cinza.height * f))), Image.BILINEAR)
    fundo = reduzida.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(4))
    fundo = np.asarray(fundo.resize(cinza.size, Image.BILINEAR), np.float32)
    a = np.asarray(cinza, np.float32) / np.maximum(fundo, 1) * 255
    # Contraste: tinta mais escura vira preto, papel vira branco
    escuro = np.percentile(a, 1)
    a = np.clip((a - escuro) / max(250 - escuro, 1) * 255, 0, 255)
    a = _apagar_bordas(a)
    limpa = Image.fromarray(a.astype(np.uint8))

    angulo = _angulo_inclinacao(ImageOps.invert(limpa))
    if angulo:
        limpa = limpa.rotate(angulo, resample=Image.BICUBIC, expand=True, fillcolor=255)
    # Margem branca: letra encostada na borda do recorte o EasyOCR não vê
    # (perdia o 1º dígito do número da questão e o "a)" das alternativas)
    margem = max(12, int(0.03 * max(limpa.size)))
    limpa = ImageOps.expand(limpa, border=margem, fill=255)
    return limpa.convert("RGB"), angulo


# ---------------------------------------------------------------------------
# Palavras -> linhas -> trechos de texto e de fórmula
# ---------------------------------------------------------------------------
RE_ROTULO = re.compile(r"^(?:\(?[A-Ea-e]\)|\d{1,3}\s*(?:[).]|[–—-](?!\s*\d))|quest[ãa]o)", re.I)
RE_SIMBOLO_MATH = re.compile(r"[=+±×÷^*<>≤≥≠≈√∑∫∞π·/]|[−–-](?=\s*[\w(])")
RE_LETRA_NUMERO = re.compile(r"(?:\d[a-zA-Z]|[a-zA-Z]\d)")       # 5x, x2
RE_FUNCAO = re.compile(r"^[a-zA-Z]{1,3}\(.{1,4}\)")               # f(x), sen(x)
# log_a 2, sen x, tg 30°: o EasyOCR junta tudo numa "palavra" ("logaz")
RE_FUNCAO_NOMEADA = re.compile(r"^(?:log|ln|sen|sin|cos|tg|tan|cotg|sec|cossec|lim)(?![a-zà-ú]{3})",
                               re.I)
RE_PALAVRA = re.compile(r"^[A-Za-zÀ-ÿ]{2,}(?:-[A-Za-zÀ-ÿ]+)*[.,;:!?]?$")  # inclui "tem-se"
PALAVRAS_DUAS_LETRAS = {
    "de", "da", "do", "em", "no", "na", "um", "se", "os", "as", "ao", "há", "ou", "me", "te", "já",
    "só", "lá", "cá", "nó", "dó", "pé", "fé", "vê", "dá", "lê", "tu", "eu", "ir", "ser", "é",
    "km", "cm", "mm", "kg", "ml", "ha", "dm", "hm", "of", "to", "in", "is", "on", "at", "by", "an",
}
PALAVRAS_CURTAS = {"a", "e", "o", "é", "à", "ou", "de", "da", "do", "em", "no", "na", "um", "se", "os", "as"}


def _palavras(leitor, img) -> List[dict]:
    import numpy as np
    resultado = leitor.readtext(np.array(img), width_ths=0.05, ycenter_ths=0.3, height_ths=0.3)
    palavras = []
    for caixa, texto, conf in resultado:
        xs, ys = [p[0] for p in caixa], [p[1] for p in caixa]
        texto = texto.strip()
        if not texto:
            continue
        palavra = {"x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys),
                   "texto": texto, "conf": float(conf)}
        palavras.extend(_separar_palavras(palavra))
    return palavras


def _separar_palavras(p: dict) -> List[dict]:
    """O EasyOCR às vezes devolve várias palavras numa caixa só ("f(1) é",
    "x = 2 e y"). Divide nos espaços, com a largura proporcional ao número de
    letras, para "é"/"e" poderem ficar fora da fórmula. As bordas estimadas
    ficam marcadas, e o recorte da fórmula ganha folga nelas."""
    partes = p["texto"].split()
    if len(partes) < 2:
        return [p]
    largura = (p["x1"] - p["x0"]) / max(len(p["texto"]), 1)
    resultado, pos = [], 0
    for i, parte in enumerate(partes):
        inicio = p["texto"].index(parte, pos)
        pos = inicio + len(parte)
        resultado.append({**p, "texto": parte,
                          "x0": p["x0"] + inicio * largura, "x1": p["x0"] + pos * largura,
                          "estimada_esq": i > 0, "estimada_dir": i < len(partes) - 1})
    return resultado


def _agrupar_linhas(palavras: List[dict]) -> List[List[dict]]:
    """Agrupa palavras cujos centros verticais caem dentro da faixa típica da
    linha (mediana do topo e da base das palavras dela). Usar a faixa total
    juntava duas linhas quando uma fração alta esticava a primeira."""
    linhas = []
    for p in sorted(palavras, key=lambda p: (p["y0"] + p["y1"]) / 2):
        centro = (p["y0"] + p["y1"]) / 2
        for linha in linhas:
            y0 = statistics.median(q["y0"] for q in linha)
            y1 = statistics.median(q["y1"] for q in linha)
            if y0 <= centro <= y1:
                linha.append(p)
                break
        else:
            linhas.append([p])
    for linha in linhas:
        linha.sort(key=lambda p: p["x0"])
    return _ordenar_linhas(linhas)


def _ordenar_linhas(linhas: List[List[dict]]) -> List[List[dict]]:
    """De cima para baixo pelo centro típico da linha (uma caixa alta e torta
    não puxa a linha para cima, como acontecia ordenando pelo topo)."""
    return sorted(linhas, key=lambda l: statistics.median((p["y0"] + p["y1"]) / 2 for p in l))


RE_SO_ROTULO = re.compile(r"^\(?[A-Ea-e]\)$")


def _descartar_caixas_altas(linhas: List[List[dict]], altura_texto: float) -> List[List[dict]]:
    """O detector às vezes junta a coluna de rótulos "b)", "c)", "d)" numa caixa
    só, da altura de três linhas (lida como "9"), e ela embaralha a ordem das
    alternativas. Caixa que cobre o centro de duas ou mais outras linhas é
    descartada (os rótulos são recuperados depois). Fração alta numa linha
    própria não cobre outras linhas e fica."""
    centros = [statistics.median((p["y0"] + p["y1"]) / 2 for p in linha) for linha in linhas]
    saida = []
    for i, linha in enumerate(linhas):
        mantidas = []
        for p in linha:
            if p["y1"] - p["y0"] > 1.8 * altura_texto:
                cobertas = sum(1 for j, c in enumerate(centros) if j != i and p["y0"] <= c <= p["y1"])
                if cobertas >= 2:
                    continue
            mantidas.append(p)
        if mantidas:
            saida.append(mantidas)
    return _ordenar_linhas(saida)


def _recuperar_rotulos(leitor, img, linhas: List[List[dict]], altura_texto: float) -> None:
    """O detector do EasyOCR pula rótulos curtos ("a)", "c)"). Se outras
    alternativas têm o rótulo numa coluna à esquerda e esta linha começa na
    coluna do conteúdo, relê só aquele pedacinho. Sem leitura mas com tinta,
    usa a próxima letra da sequência."""
    import numpy as np
    rotulos = [l[0] for l in linhas if RE_SO_ROTULO.match(l[0]["texto"]) and len(l) > 1]
    if not rotulos:
        return
    col_rotulo = statistics.median(p["x0"] for p in rotulos)
    col_conteudo = statistics.median(l[1]["x0"] for l in linhas
                                     if RE_SO_ROTULO.match(l[0]["texto"]) and len(l) > 1)
    tinta = np.asarray(img.convert("L")) < 128
    matriz = np.array(img)
    letras = {}     # índice da linha -> letra ("a".."e") ou None (sem rótulo, a deduzir)
    caixas = {}
    for i, linha in enumerate(linhas):
        primeiro = linha[0]
        if RE_SO_ROTULO.match(primeiro["texto"]):
            letras[i] = primeiro["texto"].strip("()").lower()
            continue
        if abs(primeiro["x0"] - col_conteudo) > 0.6 * altura_texto:
            continue
        y0, y1 = int(primeiro["y0"]), int(primeiro["y1"])
        x0, x1 = int(max(0, col_rotulo - 0.3 * altura_texto)), int(primeiro["x0"] - 1)
        if x1 <= x0 or not tinta[y0:y1, x0:x1].any():
            continue
        lido = leitor.recognize(matriz, horizontal_list=[[x0, x1, y0, y1]], free_list=[])
        texto = lido[0][1].strip() if lido else ""
        letras[i] = texto.strip("()").lower() if RE_SO_ROTULO.match(texto) else None
        caixas[i] = (x0, x1, y0, y1, texto)
    # Rótulo ilegível: deduz pela sequência (vizinho de cima + 1 ou de baixo - 1)
    ordem = sorted(letras)
    for pos, i in enumerate(ordem):
        if letras[i] is not None:
            continue
        acima = next((letras[j] for j in reversed(ordem[:pos]) if letras[j]), None)
        abaixo = next((letras[j] for j in ordem[pos + 1:] if letras[j]), None)
        if acima and acima < "e":
            letras[i] = chr(ord(acima) + 1)
        elif abaixo and abaixo > "a":
            letras[i] = chr(ord(abaixo) - 1)
    for i, (x0, x1, y0, y1, texto) in caixas.items():
        if letras.get(i):
            rotulo = texto if RE_SO_ROTULO.match(texto) else f"{letras[i]})"
            linhas[i].insert(0, {"x0": x0, "x1": x1, "y0": y0, "y1": y1, "texto": rotulo, "conf": 0.5})


def _juntar_empilhadas(linhas: List[List[dict]], altura_texto: float) -> List[List[dict]]:
    """Fração no meio do texto ("x + yi = 6/(2+√2i)" com o 6 em cima e o
    denominador embaixo): o EasyOCR vê numerador e denominador como linhas à
    parte. Uma "linha" curta, recuada, só de números/símbolos e colada na linha
    vizinha é devolvida a ela, para a fórmula ser recortada inteira."""
    if not linhas or not altura_texto:
        return linhas
    esquerda = min(p["x0"] for linha in linhas for p in linha)

    def fragmento(linha):
        if linha[0]["x0"] < esquerda + 1.5 * altura_texto or RE_ROTULO.match(linha[0]["texto"]):
            return False
        return all(_tipo(p, altura_texto, False) in ("math", "neutro") for p in linha)

    def distancia(a, b):
        return max(min(p["y0"] for p in b) - max(p["y1"] for p in a),
                   min(p["y0"] for p in a) - max(p["y1"] for p in b))

    def livre_embaixo(frag, linha):
        """A vizinha não tem palavra na mesma coluna (é o vão da fração). Isso
        separa numerador de alternativas empilhadas ("b) 12" sob "a) 8")."""
        x0, x1 = min(p["x0"] for p in frag), max(p["x1"] for p in frag)
        # O numerador logo acima do denominador ("π" sobre "9") não conta
        texto = [p for i, p in enumerate(linha) if _tipo(p, altura_texto, i == 0) not in ("math", "neutro")]
        return all(min(x1, p["x1"]) - max(x0, p["x0"]) < 0.3 * (x1 - x0) for p in texto)

    resultado = [list(linha) for linha in linhas]
    i = 0
    while i < len(resultado):
        linha = resultado[i]
        if len(resultado) > 1 and fragmento(linha):
            vizinhas = [j for j in (i - 1, i + 1) if 0 <= j < len(resultado)
                        and not fragmento(resultado[j])
                        and distancia(linha, resultado[j]) <= 0.7 * altura_texto
                        and livre_embaixo(linha, resultado[j])]
            if vizinhas:
                j = min(vizinhas, key=lambda j: distancia(linha, resultado[j]))
                for p in linha:
                    p["empilhada"] = True
                resultado[j] = sorted(resultado[j] + linha, key=lambda p: p["x0"])
                del resultado[i]
                continue
        i += 1
    return resultado


def _tipo(p: dict, altura_texto: float, primeira: bool) -> str:
    """'math', 'texto' ou 'neutro' (número solto, letra solta: decide pelos vizinhos)."""
    t = p["texto"]
    if p.get("empilhada"):
        return "math"
    if primeira and RE_ROTULO.match(t):
        return "texto"
    # Travessão solto ("33 – A função"), conectivos ("e", "ou", "de")
    if re.fullmatch(r"[–—-]", t) or t.lower() in PALAVRAS_CURTAS:
        return "curta"
    altura = p["y1"] - p["y0"]
    # Frações e radicais deixam a "palavra" bem mais alta que o texto
    if altura > 1.5 * altura_texto and not RE_PALAVRA.match(t):
        return "math"
    if RE_FUNCAO_NOMEADA.match(t) and t.lower() not in ("sendo", "seno", "cosseno", "logo"):
        return "math"
    if RE_PALAVRA.match(t) and p["conf"] >= 0.5:
        # "yi", "xy", "ab" são variáveis; palavras de 2 letras são poucas
        if len(t.rstrip(".,;:!?")) == 2 and t.rstrip(".,;:!?").lower() not in PALAVRAS_DUAS_LETRAS:
            return "neutro"
        return "texto"
    if RE_SIMBOLO_MATH.search(t) or RE_LETRA_NUMERO.search(t) or RE_FUNCAO.match(t):
        return "math"
    if re.fullmatch(r"V\d+", t):  # √3 lido como "V3"
        return "math"
    if re.fullmatch(r"[\d.,]+|[a-zA-Z]|[()\[\]]", t.replace(" ", "")):
        return "neutro"
    if re.fullmatch(r"[\d()\[\].,+\-−=]+", t.replace(" ", "")):  # "(2", "3)", "(1,5)"
        return "math"
    return "texto" if p["conf"] >= 0.3 else "math"


def _numero_da_questao(linha: List[dict]) -> None:
    """"45 – Ao dividir": o EasyOCR lê o travessão como "_" ou "=" ("45_",
    "33" + "=A"), e o número viraria fórmula. Número no início de uma linha de
    texto, seguido de um traço desses, vira "45 –"."""
    if len(linha) < 3 or sum(1 for p in linha if RE_PALAVRA.match(p["texto"])) < 2:
        return
    primeiro, segundo = linha[0], linha[1]
    m = re.fullmatch(r"(\d{1,3})\s*[_=–—-]", primeiro["texto"])
    if m:
        primeiro["texto"] = f"{m.group(1)} –"
        return
    m = re.fullmatch(r"[_=–—-]\s*([A-Za-zÀ-ÿ].*)", segundo["texto"])
    if re.fullmatch(r"\d{1,3}", primeiro["texto"]) and m:
        primeiro["texto"] = f"{primeiro['texto']} –"
        segundo["texto"] = m.group(1)


def _trechos(linha: List[dict], altura_texto: float) -> List[dict]:
    """Divide a linha em trechos consecutivos {'tipo': 'texto'|'math', 'palavras': [...]}."""
    _numero_da_questao(linha)
    tipos = [_tipo(p, altura_texto, i == 0) for i, p in enumerate(linha)]
    # "cm?" no meio da linha: o EasyOCR lê o expoente (cm², x³) como "?"
    for i, p in enumerate(linha[:-1]):
        if re.fullmatch(r"[a-zA-Z]{1,3}\?", p["texto"]):
            tipos[i] = "math"
    # Palavra curta ("a", "e", "o") só é variável quando encosta num operador
    # ("x = a + b"); entre duas fórmulas é texto ("log 2 = 10 e log 5 = 23")
    for i, t in enumerate(tipos):
        if t != "curta":
            continue
        antes = linha[i - 1]["texto"] if i else ""
        depois = linha[i + 1]["texto"] if i + 1 < len(linha) else ""
        if linha[i]["texto"] in "–—-":
            # Sinal de menos entre duas partes de fórmula ("x² - 3x" "-" "6=0");
            # travessão depois do número da questão ou entre palavras é texto
            vizinhos = [tipos[j] for j in (i - 1, i + 1) if 0 <= j < len(tipos)]
            tipos[i] = "math" if len(vizinhos) == 2 and all(v in ("math", "neutro") for v in vizinhos) \
                and not RE_ROTULO.match(antes) else "texto"
            continue
        operador = re.search(r"[=+\-−·×/^<>]$", antes) or re.match(r"^[=+\-−·×/^<>]", depois)
        tipos[i] = "neutro" if operador and len(linha[i]["texto"]) == 1 and linha[i]["texto"] not in "–—-" \
            else "texto"
    # Maiúscula solta depois de ponto final começa frase ("5). O valor"): é texto
    for i in range(1, len(linha)):
        if tipos[i] == "neutro" and re.fullmatch(r"[A-ZÀ-Ý]", linha[i]["texto"]) \
                and re.search(r"[.?!]$", linha[i - 1]["texto"]):
            tipos[i] = "texto"
    # Neutros grudados num trecho de fórmula entram nele ("5x +" "6"); os outros são texto
    mudou = True
    while mudou:
        mudou = False
        for i, t in enumerate(tipos):
            if t != "neutro":
                continue
            vizinhos = [tipos[j] for j in (i - 1, i + 1) if 0 <= j < len(tipos)]
            if "math" in vizinhos:
                tipos[i], mudou = "math", True
    tipos = ["texto" if t == "neutro" else t for t in tipos]
    # "0 valor": o EasyOCR lê o artigo "o" como zero quando está entre palavras
    for i, p in enumerate(linha):
        if p["texto"] == "0" and tipos[i] == "texto" and 0 < i < len(linha) - 1 \
                and RE_PALAVRA.match(linha[i - 1]["texto"]) and RE_PALAVRA.match(linha[i + 1]["texto"]):
            p["texto"] = "o"

    trechos = []
    for p, t in zip(linha, tipos):
        if trechos and trechos[-1]["tipo"] == t:
            trechos[-1]["palavras"].append(p)
        else:
            trechos.append({"tipo": t, "palavras": [p]})
    return trechos


def _recorte(img, palavras: List[dict], altura_texto: float):
    """Recorta o trecho sem margem lateral: a caixa do EasyOCR já é folgada e a
    margem pegaria a letra vizinha ("por f(x)" virava "r f(x)")."""
    folga = 0.25 * altura_texto  # só onde a borda da palavra foi estimada
    x0 = min(p["x0"] - (folga if p.get("estimada_esq") else 0) for p in palavras)
    x1 = max(p["x1"] + (folga if p.get("estimada_dir") else 0) for p in palavras)
    y0 = min(p["y0"] for p in palavras) - 0.1 * altura_texto
    y1 = max(p["y1"] for p in palavras) + 0.1 * altura_texto
    linha = [p for p in palavras if not p.get("empilhada")]
    if linha and len(linha) < len(palavras):
        # Fração: numerador e denominador ficam simétricos em volta da linha;
        # espelha o recorte para pegar a parte que o EasyOCR não detectou
        centro = statistics.median((p["y0"] + p["y1"]) / 2 for p in linha)
        meia = max(centro - y0, y1 - centro)
        y0, y1 = centro - meia, centro + meia
    caixa = (max(0, x0), max(0, y0), min(img.width, x1), min(img.height, y1))
    return img.crop(tuple(int(round(v)) for v in caixa))


# Altura (px) de uma "palavra" com que o pix2tex mais acerta. Mesmo dentro dessa
# faixa ele é instável (2 px a mais e uma fração vira \sqrt{\frac...}): cada
# fórmula é lida em várias escalas e vence o resultado que mais se repete
# (concordância = confiança).
ALTURAS_ALVO = (13, 15, 17, 19, 21, 23, 25, 27, 29)


def _preparar(img, escala: float):
    """Corta o branco em volta, redimensiona e devolve com uma borda branca."""
    from PIL import Image, ImageOps
    tinta = ImageOps.invert(img.convert("L")).point(lambda v: 255 if v > 60 else 0).getbbox()
    if tinta:
        img = img.crop(tinta)
    w, h = max(1, round(img.width * escala)), max(1, round(img.height * escala))
    img = img.resize((w, h), Image.LANCZOS)
    return ImageOps.expand(img, border=10, fill="white")


COMANDOS_COM_ARGUMENTO = {
    "frac", "dfrac", "tfrac", "cfrac", "binom", "sqrt", "root", "text", "textrm", "textit",
    "textbf", "mathrm", "mathit", "mathbf", "mathcal", "mathbb", "mathsf", "mathtt",
    "boldsymbol", "operatorname", "hat", "widehat", "bar", "overline", "underline", "vec",
    "overrightarrow", "overleftarrow", "tilde", "widetilde", "dot", "ddot", "acute", "grave",
    "breve", "check", "stackrel", "overset", "underset", "overbrace", "underbrace",
    "begin", "end", "left", "right", "big", "Big", "bigg", "Bigg", "color", "boxed", "cancel",
}


# Comandos de dois argumentos: o grupo logo depois do 1º também é argumento
COMANDOS_DOIS_ARGUMENTOS = {"frac", "dfrac", "tfrac", "cfrac", "binom", "stackrel", "overset",
                            "underset", "root"}
# Só mudam a fonte: \mathbf{x} -> x (o modelo marca negrito/sem serifa à toa)
COMANDOS_DE_FONTE = ("mathbf", "boldsymbol", "bm", "pmb", "mathsf", "mathit", "textbf", "textit",
                     "mathnormal", "mathtt", "texttt")
FUNCOES = ("sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "exp", "lim", "max", "min",
           "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "det")


def _tirar_chaves_redundantes(latex: str) -> str:
    """{\\frac{a}{b}} -> \\frac{a}{b}; ^{{2}} -> ^{2}; \\sin^{2}{\\theta} -> \\sin^{2}\\theta.
    Mantém as chaves que são argumento (depois de \\comando, ^, _, ] ou o 2º
    argumento de \\frac{a}{b})."""
    pilha, remover = [], set()
    segundo_argumento_em = -1   # posição onde começa o 2º argumento de um \frac
    for i, c in enumerate(latex):
        if c not in "{}" or (i and latex[i - 1] == "\\"):
            continue
        if c == "{":
            antes = latex[:i]
            comando = re.search(r"\\([a-zA-Z]+)\s*$", antes)
            nome = comando.group(1) if comando else ""
            argumento = (antes.endswith(("^", "_", "]")) or i == segundo_argumento_em
                         or nome in COMANDOS_COM_ARGUMENTO)
            pilha.append((i, argumento, nome in COMANDOS_DOIS_ARGUMENTOS))
        elif pilha:
            j, argumento, primeiro_de_dois = pilha.pop()
            if primeiro_de_dois:
                segundo_argumento_em = i + 1
            if not argumento:
                remover.update((i, j))
    return "".join(c for i, c in enumerate(latex) if i not in remover)


def _limpar_fontes(latex: str) -> str:
    from reconstruir import _desembrulhar_comando
    latex = re.sub(r"(\\[a-zA-Z]+)\s+(?=\{)", r"\1", latex)  # "\mathbf {x}" -> "\mathbf{x}"
    for comando in COMANDOS_DE_FONTE:
        latex = _desembrulhar_comando(latex, "\\" + comando)
    latex = re.sub(r"\\(?:sf|bf|rm|it|mit|cal|displaystyle|textstyle|scriptstyle|scriptscriptstyle)"
                   r"(?![a-zA-Z])", " ", latex)
    latex = re.sub(r"\\[dtc]frac(?![a-zA-Z])", r"\\frac", latex)
    # \operatorname{s i n} -> \sin (o MFR escreve as funções letra a letra)
    def funcao(m):
        nome = re.sub(r"\s+", "", m.group(1))
        return f"\\{nome} " if nome in FUNCOES else f"\\operatorname{{{nome}}}"
    latex = re.sub(r"\\operatorname\*?\s*\{([^{}]*)\}", funcao, latex)
    # \mathrm{f}(x), \mathrm{d}x, \mathrm{i}: letra solta em romano é só estilo
    return re.sub(r"\\(?:mathrm|textrm|text)\s*\{\s*([a-zA-Z])\s*\}", r"\1", latex)


def _chave(latex: str) -> str:
    """Para comparar duas leituras: ignora \\mathrm{...}/\\text{...} (o modelo
    alterna entre "f(x)" e "\\mathrm{f}(x)" à toa)."""
    from reconstruir import _desembrulhar_comando
    for comando in (r"\mathrm", r"\textrm", r"\text", r"\textsc", r"\mathit"):
        latex = _desembrulhar_comando(latex, comando)
    return re.sub(r"[{}\s]", "", latex)


def _normalizar_latex(latex: str) -> str:
    """Forma canônica: duas leituras iguais da fórmula viram o mesmo texto."""
    latex = _limpar_fontes((latex or "").strip())
    latex = re.sub(r"\\(?:[,;:! >]|q?quad(?![a-zA-Z]))|~", " ", latex)  # espaçamentos
    latex = re.sub(r"[\s.,;:]+$", "", latex)                            # pontuação no fim
    latex = re.sub(r"\\frac(\d)(\d)", r"\\frac{\1}{\2}", latex)          # \frac13
    # Tira os espaços, menos o que separa um comando de uma letra (\pm b)
    latex = re.sub(r"(\\[a-zA-Z]+)\s+(?=[a-zA-Z])", "\\1\0", latex)
    latex = re.sub(r"\s+", "", latex).replace("\0", " ")
    latex = _tirar_chaves_redundantes(latex)
    latex = re.sub(r"\\left\(([^()]*)\\right\)", r"(\1)", latex)  # \left( 2 \right) simples
    # "^{-6}" sem base: o número só ficou alto no recorte
    return re.sub(r"^[\^_]\{([^{}]*)\}$", r"\1", latex)


def _caixa_das_letras(latex: str, texto_ocr: str) -> str:
    """O pix2tex costuma ler o x itálico como X ou \\chi. Se o EasyOCR viu só a
    minúscula daquela letra, troca (sem mexer em comandos como \\Delta)."""
    if "χ" not in texto_ocr and re.search(r"[xX]", texto_ocr):
        latex = re.sub(r"\\chi(?![a-zA-Z])\s*", "x" if "X" not in texto_ocr else "X", latex)

    def troca(m):
        letra = m.group(0)
        if letra.lower() in texto_ocr and letra not in texto_ocr:
            return letra.lower()
        return letra
    return re.sub(r"(?<![\\a-zA-Z])[A-Z](?![a-zA-Z])", troca, latex)


# Confiança do MFR (menor probabilidade entre os símbolos): acima de ACEITA vale
# direto; entre DUVIDA e ACEITA, só se uma 2ª leitura (com outra margem) concordar.
# Calibrado com provas reais: fórmulas certas ficam em 0,44–1,0; texto lido como
# fórmula fica em 0,12–0,44.
MFR_ACEITA, MFR_DUVIDA = 0.6, 0.25
RE_TEXTO_COMUM = re.compile(r"(?<![\\a-zA-Z])[a-zA-ZÀ-ÿ]{5,}")  # "medidas": era texto


def _resultado_plausivel(latex: str, inline: bool) -> bool:
    from reconstruir import latex_valido
    if not latex or not latex_valido(latex) or RE_TEXTO_COMUM.search(latex):
        return False
    if len(re.findall(r"\{+\s*\}+", latex)) >= 2:  # caixas viram células vazias
        return False
    # Um trecho de uma linha só não tem como ser matriz/sistema
    return not (inline and r"\begin{" in latex)


def _ler_mfr(mfr, img, inline: bool):
    from PIL import ImageOps
    leituras = []  # (confiança, latex, pontuação)
    base = _preparar(img, 1.0)
    for margem in (0.15, 0.45):  # 2ª leitura só se a 1ª ficar na dúvida
        bruto, confianca = mfr(ImageOps.expand(base, border=int(margem * base.height), fill="white"))
        final = re.search(r"([.,;:])(?:\\[ ,;:!]|\s)*$", bruto or "")
        latex = _normalizar_latex(bruto)
        if not _resultado_plausivel(latex, inline) or confianca < MFR_DUVIDA:
            continue
        leituras.append((confianca, latex, final.group(1) if final else ""))
        if confianca >= MFR_ACEITA:
            return latex, leituras[-1][2]
    # Duas leituras na dúvida que dizem a mesma coisa: vale a mais confiante
    if len(leituras) == 2 and _chave(leituras[0][1]) == _chave(leituras[1][1]):
        _, latex, final = max(leituras)
        return latex, final
    return None, ""


def ler_formula(img, altura_palavra: float, texto_ocr: str = "", inline: bool = False):
    """(LaTeX, pontuação logo depois da fórmula) do recorte de uma fórmula, ou
    (None, "") quando o resultado não é confiável. Usa o MFR; sem ele, o pix2tex."""
    mfr = carregar_mfr()
    if mfr is not None:
        try:
            return _ler_mfr(mfr, img, inline)
        except Exception as e:  # noqa: BLE001
            print(f"[aviso] MFR falhou: {e}", file=sys.stderr)
            return None, ""
    return _ler_pix2tex(_carregar_formulas(), img, altura_palavra, texto_ocr)


def _ler_pix2tex(modelo, img, altura_palavra: float, texto_ocr: str = ""):
    """Reserva quando o MFR não está disponível: lê em várias escalas e vota."""
    from reconstruir import _desembrulhar_comando, latex_valido
    altura_palavra = max(altura_palavra, 1.0)
    votos = collections.Counter()
    pontuacao = collections.defaultdict(collections.Counter)
    meio = statistics.median(ALTURAS_ALVO)
    # Ordem das leituras: da escala do meio para as pontas (desempate do voto)
    for alvo in sorted(ALTURAS_ALVO, key=lambda a: abs(a - meio)):
        try:
            latex = modelo(_preparar(img, alvo / altura_palavra))
        except Exception as e:  # noqa: BLE001
            print(f"[aviso] pix2tex falhou: {e}", file=sys.stderr)
            continue
        latex = latex or ""
        final = re.search(r"([.,;:])(?:\\[ ,;:!]|\s)*$", latex)
        # Fontes sem serifa fazem o modelo marcar tudo como negrito
        latex = _normalizar_latex(_desembrulhar_comando(latex, r"\mathbf"))
        if not latex or not latex_valido(latex):
            continue
        # Caixas e campos de formulário viram matrizes de células vazias
        if len(re.findall(r"\{+\s*\}+", latex)) >= 2:
            continue
        if texto_ocr:
            latex = _caixa_das_letras(latex, texto_ocr)
            # Sinal de igual comprido costuma sair como seta
            if "=" in texto_ocr and not re.search(r"→|->|=>|⇒", texto_ocr):
                latex = re.sub(r"\\(?:long)?(?:right|Right)arrow(?![a-zA-Z])", "=", latex,
                               flags=re.I)
        votos[latex] += 1
        pontuacao[latex][final.group(1) if final else ""] += 1
    if not votos:
        return None, ""
    latex, n = votos.most_common(1)[0]
    # Um resultado que só apareceu uma vez é chute
    if n < 2:
        return None, ""
    return latex, pontuacao[latex].most_common(1)[0][0]


def _texto_puro(palavras: List[dict]) -> str:
    from reconstruir import _escapar_markdown
    return _escapar_markdown(" ".join(p["texto"] for p in palavras))


# ---------------------------------------------------------------------------
# Conversão
# ---------------------------------------------------------------------------
def _formula_inteira(img, altura_texto: float, texto_ocr: str) -> Optional[str]:
    if not altura_texto:
        # Sem referência do EasyOCR: supõe uma fórmula de até dois andares
        altura_texto = img.height / 2
    return ler_formula(img, altura_texto, texto_ocr)[0]


def _eh_so_formula(linhas, altura_texto) -> bool:
    """Menos de duas palavras de verdade (3+ letras, lidas com confiança): é uma
    fórmula. Uma só não basta: pedaços de fórmula às vezes parecem palavra ("Aac")."""
    if len(linhas) >= 4:
        # Quatro linhas ou mais é questão (numa foto o EasyOCR pode errar as
        # palavras, mas não a quantidade de linhas)
        return False
    palavras = 0
    for linha in linhas:
        for i, p in enumerate(linha):
            if _tipo(p, altura_texto, i == 0) == "texto" and RE_PALAVRA.match(p["texto"]) \
                    and len(p["texto"].rstrip(".,;:!?")) >= 3 and p["conf"] >= 0.6:
                palavras += 1
    return palavras < 2


# Trocas comuns do EasyOCR na letra da alternativa: "b)" lido como "6)" etc.
CONFUSOES_ROTULO = {"a": "aào@", "b": "b6h8", "c": "ce(C", "d": "dacl", "e": "ec3"}


def _corrigir_rotulo(texto: str, anterior: Optional[str]):
    """Corrige a letra da alternativa pela sequência (a, b, c...). Devolve
    (texto, letra desta linha ou a anterior, se não for alternativa)."""
    m = re.match(r"^(\(?)(\w{1,2})\)", texto)
    if not m:
        return texto, anterior
    lido = m.group(2)
    if lido.lower() in "abcde" and len(lido) == 1:
        return texto, lido.lower()
    esperado = chr(ord(anterior) + 1) if anterior and anterior < "e" else None
    # Letra conhecida antes: rótulo de 1 caractere que não é letra válida ("6)",
    # "8)") só pode ser a próxima da sequência
    if esperado and (lido in CONFUSOES_ROTULO[esperado] or (len(lido) == 1 and not lido.isalpha())):
        return f"{m.group(1)}{esperado}){texto[m.end():]}", esperado
    return texto, anterior


def _questao(img, linhas, altura_texto, progresso=None) -> str:
    from reconstruir import RE_INICIO_BLOCO
    saida, rotulo = [], None
    direita = max((p["x1"] for linha in linhas for p in linha), default=0)
    fim_anterior = None  # onde terminou a linha anterior (x)
    for n, linha in enumerate(linhas, 1):
        pecas = []
        trechos = _trechos(linha, altura_texto)
        so_formula = len(trechos) == 1 and trechos[0]["tipo"] == "math"
        for trecho in trechos:
            if trecho["tipo"] == "texto":
                pecas.append(_texto_puro(trecho["palavras"]))
                continue
            texto_ocr = " ".join(p["texto"] for p in trecho["palavras"])
            latex, final = ler_formula(_recorte(img, trecho["palavras"], altura_texto),
                                       altura_texto, texto_ocr, inline=not so_formula)
            if latex:
                # A pontuação depois da fórmula ("= 0.") fica fora dos $...$
                if not final and texto_ocr[-1] in ".,;:":
                    final = texto_ocr[-1]
                pecas.append((f"$${latex}$$" if so_formula else f"${latex}$") + final)
            else:
                print(f"[aviso] fórmula da linha {n} não reconhecida com confiança; "
                      "mantido o texto lido", file=sys.stderr)
                pecas.append(_texto_puro(trecho["palavras"]))
        texto = " ".join(pecas)
        texto = re.sub(r"\s+([.,;:!?])(?=\s|$)", r"\1", texto)
        texto, rotulo = _corrigir_rotulo(texto, rotulo)

        # Linha que continua a frase anterior é juntada; alternativas, número da
        # questão e fórmulas em destaque ficam em parágrafo próprio. Só continua
        # quem vem depois de uma linha que foi até a margem direita (quebrada
        # pela largura); "b) 66" e "76" (rótulo perdido) ficam separadas
        anterior = saida[-1] if saida else ""
        cheia = fim_anterior is not None and fim_anterior >= direita - 3 * altura_texto
        if anterior and cheia and not so_formula and not anterior.startswith("$$") \
                and not RE_INICIO_BLOCO.match(texto) and not re.search(r"[.:?!]$", anterior):
            saida[-1] = f"{anterior} {texto}"
        else:
            saida.append(texto)
        fim_anterior = max(p["x1"] for p in linha)
        if progresso:
            progresso(n, len(linhas))
    return "\n\n".join(saida)


def converter_imagem(
    caminho: Path,
    output_path: Path,
    pasta_imagens: Optional[Path] = None,
    modo: str = "auto",
    progresso: Optional[Callable[[int, int], None]] = None,
) -> Dict:
    """Converte a imagem de uma fórmula ou questão em Markdown. Retorna um resumo (dict)."""
    caminho, output_path = Path(caminho), Path(output_path)
    if modo not in MODOS_IMAGEM:
        raise ValueError(f"modo de imagem inválido: {modo} (use {', '.join(MODOS_IMAGEM)})")
    img, angulo = melhorar_imagem(abrir_imagem(caminho))
    if angulo:
        print(f"Imagem endireitada ({angulo:+.1f}°)", file=sys.stderr)
    if carregar_mfr() is None:
        _carregar_formulas()  # reserva; avisa se nada estiver instalado
    leitor = carregar_leitor_texto()

    def ler(img):
        palavras = _palavras(leitor, img)
        alturas = [p["y1"] - p["y0"] for p in palavras if RE_PALAVRA.match(p["texto"])] \
            or [p["y1"] - p["y0"] for p in palavras]
        return palavras, (statistics.median(alturas) if alturas else 0.0)

    # O EasyOCR roda também no modo fórmula: a altura das "palavras" dá a escala
    # certa para o pix2tex e o texto lido ajuda a acertar maiúsculas/minúsculas
    palavras, altura_texto = ler(img)
    if 0 < altura_texto < ALTURA_MIN_LINHA:
        # Print pequeno: o EasyOCR erra acentos e símbolos; amplia e lê de novo
        from PIL import Image
        f = ALTURA_MIN_LINHA / altura_texto
        img = img.resize((round(img.width * f), round(img.height * f)), Image.LANCZOS)
        palavras, altura_texto = ler(img)
    linhas = _descartar_caixas_altas(_agrupar_linhas(palavras), altura_texto)
    linhas = _juntar_empilhadas(linhas, altura_texto)
    texto_ocr = " ".join(p["texto"] for p in palavras)
    if modo == "auto":
        modo = "formula" if _eh_so_formula(linhas, altura_texto) else "questao"
    if progresso:
        progresso(0, 1)

    imagens = 0
    if modo == "formula" or not linhas:
        latex = _formula_inteira(img, altura_texto, texto_ocr)
        if latex:
            documento = f"$${latex}$$"
        else:
            # Melhor a imagem certa que uma fórmula errada (mesma regra das provas)
            print("[aviso] fórmula não reconhecida com confiança; mantida como imagem", file=sys.stderr)
            documento = "*(Não foi possível reconhecer a fórmula com confiança.)*"
            if pasta_imagens is not None:
                import os
                from reconstruir import nome_seguro
                pasta_imagens.mkdir(parents=True, exist_ok=True)
                destino = pasta_imagens / f"{nome_seguro(output_path.stem)}_original{caminho.suffix.lower()}"
                shutil.copyfile(caminho, destino)
                rel = Path(os.path.relpath(destino, output_path.parent)).as_posix()
                documento = f"![Fórmula]({rel})"
                imagens = 1
        if progresso:
            progresso(1, 1)
    else:
        _recuperar_rotulos(leitor, img, linhas, altura_texto)
        documento = _questao(img, linhas, altura_texto, progresso)

    documento = documento.strip() + "\n"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(documento, encoding="utf-8")
    return {
        "markdown": str(output_path),
        "caracteres": len(documento),
        "paginas": 0,
        "imagens": imagens,
        "pasta_imagens": str(pasta_imagens) if imagens else None,
        "modo": modo,
    }
