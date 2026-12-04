"""Classifica as questões de uma prova em Markdown por matéria e adiciona um comentário,
usando o Claude (API da Anthropic). A chave de API fica salva só neste computador.

    python classificar.py --salvar-chave             # pede a chave e salva
    python classificar.py prova.md                   # classifica e grava no próprio prova.md
    python classificar.py prova.md -o comentada.md   # grava em outro arquivo
    python classificar.py --remover-chave

Cada questão recebe, logo depois das alternativas, um bloco assim:

    > **Matéria:** Matemática · **Assunto:** Função do 2º grau
    >
    > **Comentário (IA):** A questão cobra ...
"""

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List, Optional

from pydantic import BaseModel

PASTA_CONFIG = Path(os.environ.get("EXAM2MD_CONFIG", Path.home() / ".exam2md"))
ARQUIVO_CONFIG = PASTA_CONFIG / "config.json"

MODELOS = {
    "claude-opus-5-5": "Claude Opus 5.5 — melhor qualidade (padrão)",
    "claude-sonnet-5-5": "Claude Sonnet 5.5 — mais rápido e mais barato",
    "claude-haiku-5-5": "Claude Haiku 5.5 — o mais barato",
}
MODELO_PADRAO = "claude-opus-5-5"
# Haiku não tem fallback no servidor quando o modelo recusa um pedido
MODELOS_COM_FALLBACK = {"claude-opus-5-5", "claude-sonnet-5-5"}

MATERIAS = [
    "Língua Portuguesa", "Literatura", "Redação", "Inglês", "Espanhol", "Matemática", "Raciocínio Lógico",
    "Física", "Química", "Biologia", "História", "Geografia", "Filosofia", "Sociologia", "Artes",
    "Educação Física", "Informática", "Atualidades", "Direito", "Legislação", "Administração",
    "Contabilidade", "Economia", "Conhecimentos Gerais",
]

# Lote enviado em cada chamada: poucas questões por vez para a resposta não ser cortada
MAX_QUESTOES_LOTE = 8
MAX_CARACTERES_LOTE = 30_000
CHAMADAS_SIMULTANEAS = 3

MARCA_INICIO = "<!-- ia:inicio -->"
MARCA_FIM = "<!-- ia:fim -->"
RE_BLOCO_IA = re.compile(r"\n*" + re.escape(MARCA_INICIO) + r".*?" + re.escape(MARCA_FIM) + r"\n?", re.S)


class ErroIA(Exception):
    """Erro com mensagem pronta para mostrar ao usuário."""


# ---------------------------------------------------------------------------
# Chave de API (arquivo local, fora da pasta do projeto)
# ---------------------------------------------------------------------------

def carregar_config() -> dict:
    try:
        return json.loads(ARQUIVO_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _gravar_config(cfg: dict):
    PASTA_CONFIG.mkdir(parents=True, exist_ok=True)
    ARQUIVO_CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    try:
        os.chmod(ARQUIVO_CONFIG, 0o600)  # só o próprio usuário lê (no Windows vale a pasta do usuário)
    except OSError:
        pass


def mascarar(chave: str) -> str:
    return f"{chave[:7]}…{chave[-4:]}" if len(chave) > 14 else "…"


def config_publica() -> dict:
    """O que a interface pode ver: nunca a chave inteira."""
    cfg = carregar_config()
    chave = cfg.get("anthropic_api_key", "")
    return {
        "configurada": bool(chave),
        "chave": mascarar(chave) if chave else None,
        "modelo": cfg.get("modelo", MODELO_PADRAO),
        "modelos": MODELOS,
        "sdk_instalado": _sdk_instalado(),
    }


def _sdk_instalado() -> bool:
    import importlib.util
    return importlib.util.find_spec("anthropic") is not None


def _cliente(chave: str):
    try:
        import anthropic
    except ImportError:
        raise ErroIA("Falta o componente 'anthropic'. Feche e abra o exam2md de novo para instalá-lo "
                     "(ou rode: pip install -r requirements.txt).")
    return anthropic, anthropic.Anthropic(api_key=chave, max_retries=3, timeout=300)


def _traduzir_erro(anthropic, e: Exception) -> ErroIA:
    if isinstance(e, ErroIA):
        return e
    if isinstance(e, anthropic.AuthenticationError):
        return ErroIA("Chave de API inválida. Confira a chave em console.anthropic.com e salve de novo.")
    if isinstance(e, anthropic.PermissionDeniedError):
        return ErroIA("A chave não tem permissão para usar este modelo.")
    if isinstance(e, anthropic.NotFoundError):
        return ErroIA("Modelo não encontrado para esta chave. Escolha outro modelo.")
    if isinstance(e, anthropic.RateLimitError):
        return ErroIA("Limite de uso da API atingido. Espere um pouco e tente de novo.")
    if isinstance(e, anthropic.BadRequestError):
        msg = getattr(e, "message", str(e))
        if "credit" in msg.lower():
            return ErroIA("Sem créditos na conta da API da Anthropic (console.anthropic.com > Billing).")
        return ErroIA(f"A API recusou o pedido: {msg}")
    if isinstance(e, anthropic.APIStatusError):
        return ErroIA(f"Erro no servidor da API ({e.status_code}). Tente de novo em alguns minutos.")
    if isinstance(e, anthropic.APIConnectionError):
        return ErroIA("Sem conexão com a API. Verifique a internet.")
    return ErroIA(f"Erro inesperado na IA: {e}")


def salvar_chave(chave: Optional[str], modelo: Optional[str] = None) -> dict:
    """Valida a chave (e o modelo) na API antes de salvar. Sem chave, só troca o modelo."""
    cfg = carregar_config()
    modelo = modelo or cfg.get("modelo", MODELO_PADRAO)
    if modelo not in MODELOS:
        raise ErroIA(f"Modelo inválido. Use um destes: {', '.join(MODELOS)}")
    chave = (chave or "").strip() or cfg.get("anthropic_api_key", "")
    if not chave:
        raise ErroIA("Cole a chave de API (começa com sk-ant-).")
    if not chave.startswith("sk-ant-"):
        raise ErroIA("Isso não parece uma chave da API da Anthropic (ela começa com sk-ant-).")
    anthropic, cliente = _cliente(chave)
    try:
        cliente.models.retrieve(modelo)  # confere a chave e o modelo sem gastar tokens
    except Exception as e:  # noqa: BLE001
        raise _traduzir_erro(anthropic, e)
    cfg.update(anthropic_api_key=chave, modelo=modelo)
    _gravar_config(cfg)
    return config_publica()


def remover_chave() -> dict:
    cfg = carregar_config()
    cfg.pop("anthropic_api_key", None)
    _gravar_config(cfg)
    return config_publica()


# ---------------------------------------------------------------------------
# Separar as questões do Markdown
# ---------------------------------------------------------------------------

RE_PAGINA = re.compile(r"^<!-- pagina \d+ -->$")
# "01.", "1)", "12 –", "**05**" / "Questão 3", "## Questão 4 (2,0 pontos)", "QUESTÃO 07"
RE_NUMERO = re.compile(r"^(?:\d{1,3}\s*(?:\.(?!\d)|\)|–|-)|\d{1,3}\s*$)")
MAX_SALTO = 10  # maior salto de numeração aceito entre duas questões seguidas
RE_TITULO = re.compile(r"^quest[ãa]o\s*(?:n[º°.]\s*)?(\d{1,3})\b", re.I)


def _candidato(linha: str):
    """(número, é título "Questão N") se a linha parece o início de uma questão; senão None."""
    limpa = re.sub(r"^#{1,6}\s*", "", linha.strip())
    limpa = re.sub(r"^[*_]{1,3}", "", limpa).strip()
    m = RE_TITULO.match(limpa)
    if m:
        return int(m.group(1)), True
    m = RE_NUMERO.match(limpa)
    if m:
        return int(re.match(r"\d+", limpa).group()), False
    return None


def dividir_questoes(texto: str) -> List[dict]:
    """Questões do documento: [{numero, inicio, fim, texto}] com índices de linha (fim exclusivo).

    Listas numeradas dentro de uma questão ("1. Calcule...") e números soltos na capa também
    parecem início de questão. Fica a maior sequência crescente (1, 2, 3... aceitando pular
    alguns números que o conversor não tenha reconhecido)."""
    linhas = texto.split("\n")
    cands = [(i, c) for i, l in enumerate(linhas) if (c := _candidato(l)) is not None and c[0] > 0]
    # Prova que escreve "Questão N": os números soltos ("21", "182") são de outra coisa
    if sum(1 for _, (_, titulo) in cands if titulo) >= 3:
        cands = [(i, c) for i, c in cands if c[1]]
    cands = [(i, n) for i, (n, _) in cands]
    if not cands:
        return []
    melhor = [1] * len(cands)
    anterior = [-1] * len(cands)
    fim_em: Dict[int, int] = {}  # número -> índice do candidato com a maior cadeia terminando nele
    for k, (_, n) in enumerate(cands):
        for passo in range(1, MAX_SALTO + 1):
            j = fim_em.get(n - passo)
            ganho = max(0.1, 1 - 0.2 * (passo - 1))  # pular números vale menos que seguir em ordem
            if j is not None and melhor[j] + ganho > melhor[k]:
                melhor[k], anterior[k] = melhor[j] + ganho, j
        if n not in fim_em or melhor[k] >= melhor[fim_em[n]]:
            fim_em[n] = k
    k = max(range(len(cands)), key=lambda x: melhor[x])
    cadeia = []
    while k != -1:
        cadeia.append(cands[k])
        k = anterior[k]
    cadeia.reverse()

    questoes = []
    for idx, (inicio, numero) in enumerate(cadeia):
        fim = cadeia[idx + 1][0] if idx + 1 < len(cadeia) else len(linhas)
        # não engole linhas em branco e marcas de página do fim do bloco
        while fim > inicio + 1 and (not linhas[fim - 1].strip() or RE_PAGINA.match(linhas[fim - 1].strip())):
            fim -= 1
        corpo = "\n".join(l for l in linhas[inicio:fim] if not RE_PAGINA.match(l.strip()))
        questoes.append({"numero": numero, "inicio": inicio, "fim": fim, "texto": corpo.strip()})
    return questoes


# ---------------------------------------------------------------------------
# Chamada ao Claude
# ---------------------------------------------------------------------------

class Classificacao(BaseModel):
    numero: int
    materia: str
    assunto: str
    comentario: str


class Resposta(BaseModel):
    questoes: List[Classificacao]


SISTEMA = (
    "Você é um professor experiente que analisa questões de provas brasileiras (ENEM, vestibulares, "
    "concursos militares e públicos). Para cada questão recebida, devolva:\n"
    f"- materia: a disciplina, escolhida desta lista sempre que possível: {', '.join(MATERIAS)}. "
    "Se nenhuma servir, use um nome curto de disciplina.\n"
    "- assunto: o tópico específico cobrado, em poucas palavras (ex.: \"Função do 2º grau\", "
    "\"Concordância verbal\", \"Leis de Newton\").\n"
    "- comentario: de 2 a 4 frases em português, para um estudante: o que a questão cobra e o "
    "raciocínio ou conceito-chave para resolvê-la. Se der para determinar a resposta com segurança, "
    "indique a alternativa correta e justifique em uma frase; se não der (por exemplo, a questão depende "
    "de uma figura ou de um texto que não veio junto), diga isso em vez de chutar.\n"
    "Escreva fórmulas em LaTeX entre $...$. O texto das questões veio de uma conversão automática "
    "de PDF/Word e pode ter pequenos erros: interprete com bom senso. Responda uma entrada para cada "
    "número de questão recebido, com o mesmo número."
)


def _pedir(cliente, anthropic, modelo: str, lote: List[dict]) -> List[Classificacao]:
    conteudo = "\n\n".join(f'<questao numero="{q["numero"]}">\n{q["texto"]}\n</questao>' for q in lote)
    extras = {}
    if modelo in MODELOS_COM_FALLBACK:
        # Se o modelo recusar o pedido, a API refaz no modelo recomendado (dentro da mesma chamada)
        extras = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    try:
        resposta = cliente.beta.messages.parse(
            model=modelo,
            max_tokens=16000,
            system=SISTEMA,
            output_config={"effort": "medium"},
            output_format=Resposta,
            messages=[{"role": "user", "content": f"Classifique e comente estas questões:\n\n{conteudo}"}],
            **extras,
        )
    except Exception as e:  # noqa: BLE001
        raise _traduzir_erro(anthropic, e)

    if resposta.stop_reason == "refusal":
        raise ErroIA("O modelo recusou analisar estas questões.")
    if resposta.stop_reason == "max_tokens" or resposta.parsed_output is None:
        if len(lote) > 1:  # resposta cortada: divide o lote e tenta de novo
            meio = len(lote) // 2
            return _pedir(cliente, anthropic, modelo, lote[:meio]) + _pedir(cliente, anthropic, modelo, lote[meio:])
        raise ErroIA(f"Resposta incompleta da IA na questão {lote[0]['numero']}.")
    return resposta.parsed_output.questoes


def _lotes(questoes: List[dict]) -> List[List[dict]]:
    lotes, atual, tamanho = [], [], 0
    for q in questoes:
        if atual and (len(atual) >= MAX_QUESTOES_LOTE or tamanho + len(q["texto"]) > MAX_CARACTERES_LOTE):
            lotes.append(atual)
            atual, tamanho = [], 0
        atual.append(q)
        tamanho += len(q["texto"])
    if atual:
        lotes.append(atual)
    return lotes


def _bloco(c: Classificacao) -> str:
    comentario = c.comentario.strip().replace("\n", "\n> ")
    return (f"{MARCA_INICIO}\n"
            f"> **Matéria:** {c.materia.strip()} · **Assunto:** {c.assunto.strip()}\n"
            f">\n"
            f"> **Comentário (IA):** {comentario}\n"
            f"{MARCA_FIM}")


def classificar_texto(texto: str, chave: Optional[str] = None, modelo: Optional[str] = None,
                      progresso: Optional[Callable[[int, int], None]] = None):
    """Devolve (markdown com os comentários, resumo). Rodar de novo substitui os blocos antigos."""
    cfg = carregar_config()
    chave = chave or cfg.get("anthropic_api_key")
    modelo = modelo or cfg.get("modelo", MODELO_PADRAO)
    if not chave:
        raise ErroIA("Nenhuma chave de API salva. Salve a chave da API da Anthropic antes.")

    texto = RE_BLOCO_IA.sub("\n", texto)
    questoes = dividir_questoes(texto)
    if not questoes:
        # Imagem de uma questão só, ou documento sem numeração: trata tudo como uma questão
        corpo = "\n".join(l for l in texto.split("\n") if not RE_PAGINA.match(l.strip())).strip()
        if not corpo:
            raise ErroIA("O documento está vazio.")
        linhas = texto.rstrip("\n").split("\n")
        questoes = [{"numero": 1, "inicio": 0, "fim": len(linhas), "texto": corpo}]

    anthropic, cliente = _cliente(chave)
    lotes = _lotes(questoes)
    feitos = 0
    if progresso:
        progresso(0, len(lotes))

    resultados: Dict[int, Classificacao] = {}
    erros = []
    with ThreadPoolExecutor(max_workers=CHAMADAS_SIMULTANEAS) as pool:
        futuros = [pool.submit(_pedir, cliente, anthropic, modelo, lote) for lote in lotes]
        for futuro in futuros:
            try:
                for c in futuro.result():
                    resultados[c.numero] = c
            except ErroIA as e:
                erros.append(str(e))
            feitos += 1
            if progresso:
                progresso(feitos, len(lotes))
    if not resultados:
        raise ErroIA(erros[0] if erros else "A IA não devolveu nenhuma classificação.")

    # Insere de baixo para cima para não deslocar os índices das questões anteriores
    linhas = texto.rstrip("\n").split("\n")
    for q in sorted(questoes, key=lambda q: q["inicio"], reverse=True):
        c = resultados.get(q["numero"])
        if c:
            linhas[q["fim"]:q["fim"]] = ["", *_bloco(c).split("\n")]
    novo = re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip() + "\n"

    materias: Dict[str, int] = {}
    for c in resultados.values():
        materias[c.materia.strip()] = materias.get(c.materia.strip(), 0) + 1
    resumo = {
        "questoes": len(questoes),
        "classificadas": sum(1 for q in questoes if q["numero"] in resultados),
        "materias": dict(sorted(materias.items(), key=lambda kv: -kv[1])),
        "modelo": modelo,
        "erros": erros,
    }
    return novo, resumo


def classificar_arquivo(md: Path, saida: Optional[Path] = None, **kwargs) -> dict:
    md = Path(md)
    novo, resumo = classificar_texto(md.read_text(encoding="utf-8"), **kwargs)
    (Path(saida) if saida else md).write_text(novo, encoding="utf-8")
    return resumo


def main():
    parser = argparse.ArgumentParser(description="Classifica questões por matéria e comenta (Claude)")
    parser.add_argument("md", nargs="?", type=Path, help="prova em Markdown (.md)")
    parser.add_argument("-o", "--saida", type=Path, help="arquivo de saída (padrão: o próprio .md)")
    parser.add_argument("--modelo", choices=list(MODELOS), help="modelo do Claude (padrão: o salvo)")
    parser.add_argument("--salvar-chave", action="store_true", help="pede a chave de API e salva")
    parser.add_argument("--remover-chave", action="store_true", help="apaga a chave salva")
    args = parser.parse_args()

    try:
        if args.remover_chave:
            remover_chave()
            print("Chave removida.")
            return 0
        if args.salvar_chave:
            import getpass
            cfg = salvar_chave(getpass.getpass("Chave da API da Anthropic (sk-ant-...): "), args.modelo)
            print(f"Chave {cfg['chave']} salva em {ARQUIVO_CONFIG} (modelo: {cfg['modelo']}).")
            return 0
        if not args.md:
            parser.print_help()
            return 1

        def progresso(feitos, total):
            print(f"\rClassificando… {feitos}/{total} lotes", end="", file=sys.stderr, flush=True)

        resumo = classificar_arquivo(args.md, args.saida, modelo=args.modelo, progresso=progresso)
        print(file=sys.stderr)
        print(f"{resumo['classificadas']}/{resumo['questoes']} questões classificadas ({resumo['modelo']}):")
        for materia, n in resumo["materias"].items():
            print(f"  {materia}: {n}")
        for erro in resumo["erros"]:
            print(f"[aviso] {erro}", file=sys.stderr)
        return 0
    except ErroIA as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
