"""Imagem (foto, print ou recorte) de uma fórmula ou de uma questão -> Markdown com LaTeX.

    python reconstruir.py formula.png                 # detecta sozinho: fórmula ou questão
    python reconstruir.py questao.jpg --imagem questao

Como funciona:
  - Fórmula sozinha: o pix2tex lê a imagem inteira e devolve $$...$$.
  - Questão (texto + fórmulas): o EasyOCR acha as palavras (em português) e a
    posição de cada uma. Palavras com cara de matemática (=, +, x2, f(x), frações
    altas...) são agrupadas em trechos, e cada trecho é recortado e lido pelo
    pix2tex, virando $...$ no meio do texto (ou $$...$$ numa linha só de fórmula).
    Quando o pix2tex não é confiável num trecho, fica o texto lido pelo EasyOCR.

Precisa do recurso opcional "Fórmulas em imagem" (pix2tex + EasyOCR):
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


# ---------------------------------------------------------------------------
# Palavras -> linhas -> trechos de texto e de fórmula
# ---------------------------------------------------------------------------
RE_ROTULO = re.compile(r"^(?:\(?[A-Ea-e]\)|\d{1,3}[).]|quest[ãa]o)", re.I)
RE_SIMBOLO_MATH = re.compile(r"[=+±×÷^<>≤≥≠≈√∑∫∞π·/]|[−–-](?=\s*[\w(])")
RE_LETRA_NUMERO = re.compile(r"(?:\d[a-zA-Z]|[a-zA-Z]\d)")       # 5x, x2
RE_FUNCAO = re.compile(r"^[a-zA-Z]{1,3}\(.{1,4}\)")               # f(x), sen(x)
RE_PALAVRA = re.compile(r"^[A-Za-zÀ-ÿ]{2,}[.,;:!?]?$")


def _palavras(leitor, img) -> List[dict]:
    import numpy as np
    resultado = leitor.readtext(np.array(img), width_ths=0.05, ycenter_ths=0.3, height_ths=0.3)
    palavras = []
    for caixa, texto, conf in resultado:
        xs, ys = [p[0] for p in caixa], [p[1] for p in caixa]
        texto = texto.strip()
        if texto:
            palavras.append({"x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys),
                             "texto": texto, "conf": float(conf)})
    return palavras


def _agrupar_linhas(palavras: List[dict]) -> List[List[dict]]:
    """Agrupa palavras cujos centros verticais caem dentro da mesma faixa."""
    linhas = []
    for p in sorted(palavras, key=lambda p: (p["y0"] + p["y1"]) / 2):
        centro = (p["y0"] + p["y1"]) / 2
        for linha in linhas:
            y0 = min(q["y0"] for q in linha)
            y1 = max(q["y1"] for q in linha)
            if y0 <= centro <= y1:
                linha.append(p)
                break
        else:
            linhas.append([p])
    for linha in linhas:
        linha.sort(key=lambda p: p["x0"])
    linhas.sort(key=lambda l: min(p["y0"] for p in l))
    return linhas


def _tipo(p: dict, altura_texto: float, primeira: bool) -> str:
    """'math', 'texto' ou 'neutro' (número solto, letra solta: decide pelos vizinhos)."""
    t = p["texto"]
    if primeira and RE_ROTULO.match(t):
        return "texto"
    altura = p["y1"] - p["y0"]
    # Frações e radicais deixam a "palavra" bem mais alta que o texto
    if altura > 1.5 * altura_texto and not RE_PALAVRA.match(t):
        return "math"
    if RE_PALAVRA.match(t) and p["conf"] >= 0.5:
        return "texto"
    if RE_SIMBOLO_MATH.search(t) or RE_LETRA_NUMERO.search(t) or RE_FUNCAO.match(t):
        return "math"
    if re.fullmatch(r"V\d+", t):  # √3 lido como "V3"
        return "math"
    if re.fullmatch(r"[\d.,]+|[a-zA-Z]|[()\[\]]", t.replace(" ", "")):
        return "neutro"
    return "texto" if p["conf"] >= 0.3 else "math"


def _trechos(linha: List[dict], altura_texto: float) -> List[dict]:
    """Divide a linha em trechos consecutivos {'tipo': 'texto'|'math', 'palavras': [...]}."""
    tipos = [_tipo(p, altura_texto, i == 0) for i, p in enumerate(linha)]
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
    x0 = min(p["x0"] for p in palavras)
    x1 = max(p["x1"] for p in palavras)
    y0 = min(p["y0"] for p in palavras) - 0.1 * altura_texto
    y1 = max(p["y1"] for p in palavras) + 0.1 * altura_texto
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


def _tirar_chaves_redundantes(latex: str) -> str:
    """{\\frac{a}{b}} -> \\frac{a}{b}; ^{{2}} -> ^{2}. Mantém as chaves que são
    argumento (depois de \\comando, ^, _, ] ou de outro grupo, como em \\frac{a}{b})."""
    pilha, remover = [], set()
    for i, c in enumerate(latex):
        if c not in "{}" or (i and latex[i - 1] == "\\"):
            continue
        if c == "{":
            antes = latex[:i]
            comando = re.search(r"\\([a-zA-Z]+)\s*$", antes)
            argumento = (antes.endswith(("^", "_", "]", "}"))
                         or bool(comando and comando.group(1) in COMANDOS_COM_ARGUMENTO))
            pilha.append((i, argumento))
        elif pilha:
            j, argumento = pilha.pop()
            if not argumento:
                remover.update((i, j))
    return "".join(c for i, c in enumerate(latex) if i not in remover)


def _normalizar_latex(latex: str) -> str:
    """Forma canônica: duas leituras iguais da fórmula viram o mesmo texto."""
    latex = (latex or "").strip()
    latex = re.sub(r"\\(?:display|text|script|scriptscript)style(?![a-zA-Z])", "", latex)
    latex = re.sub(r"\\(?:[,;:! ]|q?quad(?![a-zA-Z]))|~", " ", latex)    # espaçamentos
    latex = re.sub(r"[\s.,;:]+$", "", latex)                            # pontuação no fim
    latex = re.sub(r"\\frac(\d)(\d)", r"\\frac{\1}{\2}", latex)          # \frac13
    # Tira os espaços, menos o que separa um comando de uma letra (\pm b)
    latex = re.sub(r"(\\[a-zA-Z]+)\s+(?=[a-zA-Z])", "\\1\0", latex)
    latex = re.sub(r"\s+", "", latex).replace("\0", " ")
    return _tirar_chaves_redundantes(latex)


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


def ler_formula(modelo, img, altura_palavra: float, texto_ocr: str = ""):
    """(LaTeX, pontuação logo depois da fórmula) do recorte de uma fórmula, ou
    (None, "") quando o resultado não é confiável."""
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
def _formula_inteira(modelo, img, altura_texto: float, texto_ocr: str) -> Optional[str]:
    if not altura_texto:
        # Sem referência do EasyOCR: supõe uma fórmula de até dois andares
        altura_texto = img.height / 2
    return ler_formula(modelo, img, altura_texto, texto_ocr)[0]


def _eh_so_formula(linhas, altura_texto) -> bool:
    """Menos de duas palavras de verdade (3+ letras, lidas com confiança): é uma
    fórmula. Uma só não basta: pedaços de fórmula às vezes parecem palavra ("Aac")."""
    palavras = 0
    for linha in linhas:
        for i, p in enumerate(linha):
            if _tipo(p, altura_texto, i == 0) == "texto" and RE_PALAVRA.match(p["texto"]) \
                    and len(p["texto"].rstrip(".,;:!?")) >= 3 and p["conf"] >= 0.6:
                palavras += 1
    return palavras < 2


def _questao(modelo, img, linhas, altura_texto, progresso=None) -> str:
    from reconstruir import RE_INICIO_BLOCO
    saida = []
    for n, linha in enumerate(linhas, 1):
        pecas = []
        trechos = _trechos(linha, altura_texto)
        so_formula = len(trechos) == 1 and trechos[0]["tipo"] == "math"
        for trecho in trechos:
            if trecho["tipo"] == "texto":
                pecas.append(_texto_puro(trecho["palavras"]))
                continue
            texto_ocr = " ".join(p["texto"] for p in trecho["palavras"])
            latex, final = ler_formula(modelo, _recorte(img, trecho["palavras"], altura_texto),
                                       altura_texto, texto_ocr)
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

        # Linha que continua a frase anterior é juntada; alternativas, número da
        # questão e fórmulas em destaque ficam em parágrafo próprio
        anterior = saida[-1] if saida else ""
        if anterior and not so_formula and not anterior.startswith("$$") \
                and not RE_INICIO_BLOCO.match(texto) and not re.search(r"[.:?!]$", anterior):
            saida[-1] = f"{anterior} {texto}"
        else:
            saida.append(texto)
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
    img = abrir_imagem(caminho)
    modelo = _carregar_formulas()

    # O EasyOCR roda também no modo fórmula: a altura das "palavras" dá a escala
    # certa para o pix2tex e o texto lido ajuda a acertar maiúsculas/minúsculas
    palavras = _palavras(carregar_leitor_texto(), img)
    linhas = _agrupar_linhas(palavras)
    alturas = [p["y1"] - p["y0"] for p in palavras if RE_PALAVRA.match(p["texto"])] \
        or [p["y1"] - p["y0"] for p in palavras]
    altura_texto = statistics.median(alturas) if alturas else 0.0
    texto_ocr = " ".join(p["texto"] for p in palavras)
    if modo == "auto":
        modo = "formula" if _eh_so_formula(linhas, altura_texto) else "questao"
    if progresso:
        progresso(0, 1)

    imagens = 0
    if modo == "formula" or not linhas:
        latex = _formula_inteira(modelo, img, altura_texto, texto_ocr)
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
        documento = _questao(modelo, img, linhas, altura_texto, progresso)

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
