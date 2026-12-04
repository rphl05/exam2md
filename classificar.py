"""Classifica as questões de uma prova em Markdown por matéria e adiciona um comentário,
usando a LLM que você escolher (Claude, ChatGPT, Gemini, DeepSeek, Groq, Mistral, OpenRouter,
Ollama ou qualquer API compatível com a da OpenAI). A chave de API fica salva só neste computador.

    python classificar.py --salvar-chave --provedor openai --modelo gpt-...   # pede a chave e salva
    python classificar.py --listar-modelos --provedor openai                   # modelos da sua chave
    python classificar.py prova.md                   # classifica e grava no próprio prova.md
    python classificar.py prova.md -o comentada.md   # grava em outro arquivo
    python classificar.py --remover-chave --provedor openai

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
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, ValidationError

PASTA_CONFIG = Path(os.environ.get("EXAM2MD_CONFIG", Path.home() / ".exam2md"))
ARQUIVO_CONFIG = PASTA_CONFIG / "config.json"

# tipo "anthropic": SDK oficial da Anthropic. tipo "openai": API de Chat Completions
# (a da OpenAI, que Gemini, DeepSeek, Groq, Mistral, OpenRouter e Ollama também oferecem).
PROVEDORES = {
    "anthropic": {"nome": "Anthropic (Claude)", "tipo": "anthropic", "base_url": None,
                  "url_chaves": "https://console.anthropic.com/settings/keys", "modelo_sugerido": "claude-opus-5-5"},
    "openai": {"nome": "OpenAI (ChatGPT)", "tipo": "openai", "base_url": "https://api.openai.com/v1",
               "url_chaves": "https://platform.openai.com/api-keys"},
    "gemini": {"nome": "Google Gemini", "tipo": "openai",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "url_chaves": "https://aistudio.google.com/apikey"},
    "deepseek": {"nome": "DeepSeek", "tipo": "openai", "base_url": "https://api.deepseek.com",
                 "url_chaves": "https://platform.deepseek.com/api_keys"},
    "groq": {"nome": "Groq", "tipo": "openai", "base_url": "https://api.groq.com/openai/v1",
             "url_chaves": "https://console.groq.com/keys"},
    "mistral": {"nome": "Mistral", "tipo": "openai", "base_url": "https://api.mistral.ai/v1",
                "url_chaves": "https://console.mistral.ai/api-keys"},
    "openrouter": {"nome": "OpenRouter (vários modelos)", "tipo": "openai", "base_url": "https://openrouter.ai/api/v1",
                   "url_chaves": "https://openrouter.ai/keys",
                   "rota_validar": "/key"},  # a lista de modelos dele é pública: não confere a chave
    "ollama": {"nome": "Ollama (no seu computador, sem chave)", "tipo": "openai",
               "base_url": "http://localhost:11434/v1", "sem_chave": True, "url_editavel": True},
    "outro": {"nome": "Outro (API compatível com a da OpenAI)", "tipo": "openai", "base_url": None,
              "sem_chave": True, "url_editavel": True},
}
PROVEDOR_PADRAO = "anthropic"
# Modelos da Anthropic com fallback no servidor quando o modelo recusa um pedido
CLAUDE_COM_FALLBACK = {"claude-opus-5-5", "claude-sonnet-5-5"}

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
TEMPO_LIMITE = 300  # segundos por chamada

MARCA_INICIO = "<!-- ia:inicio -->"
MARCA_FIM = "<!-- ia:fim -->"
RE_BLOCO_IA = re.compile(r"\n*" + re.escape(MARCA_INICIO) + r".*?" + re.escape(MARCA_FIM) + r"\n?", re.S)


class ErroIA(Exception):
    """Erro com mensagem pronta para mostrar ao usuário."""


# ---------------------------------------------------------------------------
# Configuração (arquivo local, fora da pasta do projeto)
#   {"provedor": "openai", "provedores": {"openai": {"chave": ..., "modelo": ..., "base_url": ...}}}
# ---------------------------------------------------------------------------

def carregar_config() -> dict:
    try:
        cfg = json.loads(ARQUIVO_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    if "anthropic_api_key" in cfg:  # formato antigo (só Claude)
        cfg.setdefault("provedores", {})["anthropic"] = {"chave": cfg.pop("anthropic_api_key"),
                                                        "modelo": cfg.pop("modelo", "claude-opus-5-5")}
        cfg.setdefault("provedor", "anthropic")
    cfg.pop("modelo", None)
    cfg.setdefault("provedores", {})
    if cfg.get("provedor") not in PROVEDORES:
        cfg["provedor"] = PROVEDOR_PADRAO
    return cfg


def _gravar_config(cfg: dict):
    PASTA_CONFIG.mkdir(parents=True, exist_ok=True)
    ARQUIVO_CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    try:
        os.chmod(ARQUIVO_CONFIG, 0o600)  # só o próprio usuário lê (no Windows vale a pasta do usuário)
    except OSError:
        pass


def mascarar(chave: str) -> str:
    return f"{chave[:6]}…{chave[-4:]}" if len(chave) > 14 else "…"


def _dados(cfg: dict, provedor: str) -> dict:
    """Preset do provedor + o que o usuário salvou para ele."""
    if provedor not in PROVEDORES:
        raise ErroIA(f"Provedor desconhecido. Use um destes: {', '.join(PROVEDORES)}")
    salvo = cfg["provedores"].get(provedor, {})
    preset = PROVEDORES[provedor]
    return {
        "id": provedor,
        **preset,
        "chave": salvo.get("chave", ""),
        "modelo": salvo.get("modelo", ""),
        "base_url": (salvo.get("base_url") or preset["base_url"] or "").rstrip("/"),
    }


def _pronto(d: dict) -> bool:
    return bool(d["modelo"] and (d["chave"] or d.get("sem_chave")) and (d["tipo"] == "anthropic" or d["base_url"]))


def config_publica() -> dict:
    """O que a interface pode ver: nunca a chave inteira."""
    cfg = carregar_config()
    provedores = {}
    for pid in PROVEDORES:
        d = _dados(cfg, pid)
        provedores[pid] = {
            "nome": d["nome"],
            "base_url": d["base_url"],
            "url_editavel": bool(d.get("url_editavel")),
            "sem_chave": bool(d.get("sem_chave")),
            "url_chaves": d.get("url_chaves"),
            "modelo_sugerido": d.get("modelo_sugerido", ""),
            "chave": mascarar(d["chave"]) if d["chave"] else None,
            "modelo": d["modelo"],
            "configurado": pid in cfg["provedores"] and _pronto(d),
        }
    ativo = provedores[cfg["provedor"]]
    return {
        "configurada": ativo["configurado"],
        "provedor": cfg["provedor"],
        "modelo": ativo["modelo"],
        "provedores": provedores,
    }


def _validar_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not re.match(r"^https?://[^\s/]+", url):
        raise ErroIA("Informe o endereço da API (ex.: https://api.exemplo.com/v1).")
    return url


# ---------------------------------------------------------------------------
# HTTP (provedores compatíveis com a OpenAI) e SDK da Anthropic
# ---------------------------------------------------------------------------

class ErroHTTP(Exception):
    def __init__(self, status: int, corpo: str):
        super().__init__(f"HTTP {status}: {corpo[:300]}")
        self.status, self.corpo = status, corpo


def _http(metodo: str, url: str, chave: str = "", corpo: Optional[dict] = None) -> dict:
    cabecalhos = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "exam2md"}
    if chave:
        cabecalhos["Authorization"] = f"Bearer {chave}"
    dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
    for tentativa in range(4):
        req = urllib.request.Request(url, data=dados, headers=cabecalhos, method=metodo)
        try:
            with urllib.request.urlopen(req, timeout=TEMPO_LIMITE) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            texto = e.read().decode("utf-8", "replace")
            if e.code in (429, 500, 502, 503, 504) and tentativa < 3:
                espera = e.headers.get("retry-after")
                time.sleep(min(float(espera), 30) if espera and espera.isdigit() else 2 ** (tentativa + 1))
                continue
            raise ErroHTTP(e.code, texto)
        except urllib.error.URLError as e:
            raise ErroIA(f"Não foi possível conectar em {url.split('/')[2]} ({e.reason}). "
                         "Verifique a internet (ou, no Ollama, se ele está aberto).")
        except (TimeoutError, OSError) as e:
            raise ErroIA(f"A API demorou demais para responder ({e}). Tente de novo.")
        except ValueError:
            raise ErroIA("A API respondeu algo que não é JSON. Confira o endereço da API.")
    raise ErroIA("A API não respondeu depois de várias tentativas.")


def _mensagem_http(e: ErroHTTP, nome: str) -> ErroIA:
    try:
        j = json.loads(e.corpo)
        j = j[0] if isinstance(j, list) and j else j
        detalhe = j.get("error", j) if isinstance(j, dict) else j
        detalhe = detalhe.get("message", detalhe) if isinstance(detalhe, dict) else detalhe
    except ValueError:
        detalhe = e.corpo
    detalhe = str(detalhe).strip()[:300]
    if e.status in (401, 403) or "api key" in detalhe.lower() or "api_key" in detalhe.lower():
        return ErroIA(f"Chave de API inválida ou sem permissão ({nome}). Confira a chave e salve de novo.")
    if e.status == 402 or "quota" in detalhe.lower() or "credit" in detalhe.lower() or "balance" in detalhe.lower():
        return ErroIA(f"Sem créditos ou cota na conta ({nome}): {detalhe}")
    if e.status == 404:
        return ErroIA(f"Modelo ou endereço não encontrado ({nome}): {detalhe}")
    if e.status == 429:
        return ErroIA(f"Limite de uso da API atingido ({nome}). Espere um pouco e tente de novo.")
    if e.status >= 500:
        return ErroIA(f"Erro no servidor da API ({nome}, {e.status}). Tente de novo em alguns minutos.")
    return ErroIA(f"A API recusou o pedido ({nome}): {detalhe}")


def _anthropic(chave: str):
    try:
        import anthropic
    except ImportError:
        raise ErroIA("Falta o componente 'anthropic'. Feche e abra o exam2md de novo para instalá-lo "
                     "(ou rode: pip install -r requirements.txt).")
    return anthropic, anthropic.Anthropic(api_key=chave, max_retries=3, timeout=TEMPO_LIMITE)


def _erro_anthropic(anthropic, e: Exception) -> ErroIA:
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


# ---------------------------------------------------------------------------
# Salvar / listar / remover
# ---------------------------------------------------------------------------

def _resolver(provedor: Optional[str], chave: Optional[str], base_url: Optional[str]) -> dict:
    """Dados do provedor com a chave/URL informadas agora (ou as já salvas)."""
    cfg = carregar_config()
    d = _dados(cfg, provedor or cfg["provedor"])
    if chave and chave.strip():
        d["chave"] = chave.strip()
    if base_url and base_url.strip() and d.get("url_editavel"):
        d["base_url"] = base_url.strip().rstrip("/")
    if d["tipo"] == "openai":
        d["base_url"] = _validar_url(d["base_url"])
    if not d["chave"] and not d.get("sem_chave"):
        raise ErroIA(f"Cole a chave de API ({d['nome']}).")
    if d["id"] == "anthropic" and not d["chave"].startswith("sk-ant-"):
        raise ErroIA("Isso não parece uma chave da API da Anthropic (ela começa com sk-ant-).")
    return d


def _listar(d: dict) -> List[str]:
    if d["tipo"] == "anthropic":
        anthropic, cliente = _anthropic(d["chave"])
        try:
            return [m.id for m in cliente.models.list(limit=100)]
        except Exception as e:  # noqa: BLE001
            raise _erro_anthropic(anthropic, e)
    try:
        if d.get("rota_validar"):
            _http("GET", f"{d['base_url']}{d['rota_validar']}", d["chave"])
        j = _http("GET", f"{d['base_url']}/models", d["chave"])
    except ErroHTTP as e:
        raise _mensagem_http(e, d["nome"])
    itens = j.get("data", j.get("models", [])) if isinstance(j, dict) else j
    ids = [(m.get("id") or m.get("name") or "") if isinstance(m, dict) else str(m) for m in itens or []]
    return sorted({re.sub(r"^models/", "", i) for i in ids if i})


def listar_modelos(provedor: Optional[str] = None, chave: Optional[str] = None,
                   base_url: Optional[str] = None) -> List[str]:
    """Modelos disponíveis para a chave (também serve para conferir se a chave funciona)."""
    return _listar(_resolver(provedor, chave, base_url))


def salvar_chave(chave: Optional[str], modelo: Optional[str] = None, provedor: Optional[str] = None,
                 base_url: Optional[str] = None) -> dict:
    """Confere a chave e o modelo no provedor e salva; passa a usar esse provedor.
    Sem chave, reaproveita a já salva (para trocar só o modelo ou o provedor ativo)."""
    d = _resolver(provedor, chave, base_url)
    modelo = (modelo or "").strip() or d["modelo"] or d.get("modelo_sugerido", "")
    if not modelo:
        raise ErroIA("Escolha o modelo (clique em “Listar modelos” para ver os da sua chave).")
    modelos = _listar(d)  # confere a chave sem gastar tokens
    if modelos and modelo not in modelos:
        parecidos = [m for m in modelos if modelo.lower() in m.lower()][:5]
        dica = f" Parecidos: {', '.join(parecidos)}." if parecidos else " Clique em “Listar modelos”."
        raise ErroIA(f"O modelo “{modelo}” não existe para esta chave ({d['nome']}).{dica}")
    cfg = carregar_config()
    novo = {"chave": d["chave"], "modelo": modelo}
    if d.get("url_editavel"):
        novo["base_url"] = d["base_url"]
    cfg["provedores"][d["id"]] = novo
    cfg["provedor"] = d["id"]
    _gravar_config(cfg)
    return config_publica()


def remover_chave(provedor: Optional[str] = None) -> dict:
    cfg = carregar_config()
    cfg["provedores"].pop(provedor or cfg["provedor"], None)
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
# Chamada à LLM
# ---------------------------------------------------------------------------

class Classificacao(BaseModel):
    model_config = ConfigDict(extra="forbid")
    numero: int
    materia: str
    assunto: str
    comentario: str


class Resposta(BaseModel):
    model_config = ConfigDict(extra="forbid")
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
# Para APIs sem saída estruturada garantida: o formato vai escrito no pedido
FORMATO_JSON = (
    "\n\nResponda somente com um objeto JSON, sem texto antes ou depois, neste formato:\n"
    '{"questoes": [{"numero": 1, "materia": "...", "assunto": "...", "comentario": "..."}]}'
)


class RespostaCortada(Exception):
    """A resposta veio cortada ou ilegível: vale tentar com um lote menor."""


def _conteudo(lote: List[dict]) -> str:
    questoes = "\n\n".join(f'<questao numero="{q["numero"]}">\n{q["texto"]}\n</questao>' for q in lote)
    return f"Classifique e comente estas questões:\n\n{questoes}"


def _pedir_anthropic(d: dict, cliente, anthropic, lote: List[dict]) -> List[Classificacao]:
    extras = {}
    if d["modelo"] in CLAUDE_COM_FALLBACK:
        # Se o modelo recusar o pedido, a API refaz no modelo recomendado (dentro da mesma chamada)
        extras = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    try:
        resposta = cliente.beta.messages.parse(
            model=d["modelo"],
            max_tokens=16000,
            system=SISTEMA,
            output_config={"effort": "medium"},
            output_format=Resposta,
            messages=[{"role": "user", "content": _conteudo(lote)}],
            **extras,
        )
    except Exception as e:  # noqa: BLE001
        raise _erro_anthropic(anthropic, e)
    if resposta.stop_reason == "refusal":
        raise ErroIA("O modelo recusou analisar estas questões.")
    if resposta.stop_reason == "max_tokens" or resposta.parsed_output is None:
        raise RespostaCortada()
    return resposta.parsed_output.questoes


def _ler_json(texto: str) -> Resposta:
    texto = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", texto or "")
    if not texto.lstrip().startswith(("{", "[")):  # algum texto antes do JSON
        m = re.search(r"[{\[].*[}\]]", texto, re.S)
        texto = m.group() if m else texto
    j = json.loads(texto)
    if isinstance(j, list):
        j = {"questoes": j}
    return Resposta.model_validate(j)


def _pedir_openai(d: dict, estado: dict, lote: List[dict]) -> List[Classificacao]:
    corpo = {
        "model": d["modelo"],
        "messages": [{"role": "system", "content": SISTEMA + FORMATO_JSON},
                     {"role": "user", "content": _conteudo(lote)}],
    }
    formatos = [
        {"type": "json_schema", "json_schema": {"name": "classificacao", "strict": True,
                                                "schema": Resposta.model_json_schema()}},
        {"type": "json_object"},
        None,  # algumas APIs não aceitam response_format: o formato pedido no texto basta
    ]
    j = None
    for i, formato in enumerate(formatos[estado.get("formato", 0):], estado.get("formato", 0)):
        pedido = dict(corpo, response_format=formato) if formato else corpo
        try:
            j = _http("POST", f"{d['base_url']}/chat/completions", d["chave"], pedido)
            break
        except ErroHTTP as e:
            recusou_formato = e.status in (400, 422) and re.search(
                r"response_format|json_schema|json_object|structured|schema|not supported", e.corpo, re.I)
            if recusou_formato and formato is not None:
                estado["formato"] = i + 1  # lembra para os próximos lotes
                continue
            raise _mensagem_http(e, d["nome"])
    try:
        escolha = j["choices"][0]
        texto = escolha["message"].get("content") or ""
    except (KeyError, IndexError, TypeError):
        raise ErroIA(f"Resposta inesperada da API ({d['nome']}).")
    if escolha.get("finish_reason") == "length":
        raise RespostaCortada()
    if escolha["message"].get("refusal"):
        raise ErroIA("O modelo recusou analisar estas questões.")
    try:
        return _ler_json(texto).questoes
    except (ValueError, ValidationError):
        raise RespostaCortada()


def _pedir(d: dict, contexto, lote: List[dict]) -> List[Classificacao]:
    try:
        if d["tipo"] == "anthropic":
            return _pedir_anthropic(d, *contexto, lote)
        return _pedir_openai(d, contexto, lote)
    except RespostaCortada:
        if len(lote) > 1:  # resposta cortada ou fora do formato: divide o lote e tenta de novo
            meio = len(lote) // 2
            return _pedir(d, contexto, lote[:meio]) + _pedir(d, contexto, lote[meio:])
        raise ErroIA(f"A IA não devolveu uma resposta válida para a questão {lote[0]['numero']}.")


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


def classificar_texto(texto: str, provedor: Optional[str] = None, modelo: Optional[str] = None,
                      progresso: Optional[Callable[[int, int], None]] = None):
    """Devolve (markdown com os comentários, resumo). Rodar de novo substitui os blocos antigos."""
    cfg = carregar_config()
    d = _dados(cfg, provedor or cfg["provedor"])
    if modelo:
        d["modelo"] = modelo
    if d["id"] not in cfg["provedores"] or not _pronto(d):
        raise ErroIA(f"Configure a chave de API e o modelo ({d['nome']}) antes de classificar.")

    texto = RE_BLOCO_IA.sub("\n", texto)
    questoes = dividir_questoes(texto)
    if not questoes:
        # Imagem de uma questão só, ou documento sem numeração: trata tudo como uma questão
        corpo = "\n".join(l for l in texto.split("\n") if not RE_PAGINA.match(l.strip())).strip()
        if not corpo:
            raise ErroIA("O documento está vazio.")
        linhas = texto.rstrip("\n").split("\n")
        questoes = [{"numero": 1, "inicio": 0, "fim": len(linhas), "texto": corpo}]

    if d["tipo"] == "anthropic":
        anthropic, cliente = _anthropic(d["chave"])
        contexto = (cliente, anthropic)
    else:
        contexto = {}  # lembra qual response_format a API aceita
    lotes = _lotes(questoes)
    feitos = 0
    if progresso:
        progresso(0, len(lotes))

    resultados: Dict[int, Classificacao] = {}
    erros = []
    simultaneas = 1 if d["id"] == "ollama" else CHAMADAS_SIMULTANEAS  # local: um de cada vez
    with ThreadPoolExecutor(max_workers=simultaneas) as pool:
        futuros = [pool.submit(_pedir, d, contexto, lote) for lote in lotes]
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
        "provedor": d["nome"],
        "modelo": d["modelo"],
        "erros": list(dict.fromkeys(erros)),
    }
    return novo, resumo


def classificar_arquivo(md: Path, saida: Optional[Path] = None, **kwargs) -> dict:
    md = Path(md)
    novo, resumo = classificar_texto(md.read_text(encoding="utf-8"), **kwargs)
    (Path(saida) if saida else md).write_text(novo, encoding="utf-8")
    return resumo


def main():
    parser = argparse.ArgumentParser(description="Classifica questões por matéria e comenta (LLM)")
    parser.add_argument("md", nargs="?", type=Path, help="prova em Markdown (.md)")
    parser.add_argument("-o", "--saida", type=Path, help="arquivo de saída (padrão: o próprio .md)")
    parser.add_argument("--provedor", choices=list(PROVEDORES), help="padrão: o último salvo")
    parser.add_argument("--modelo", help="nome do modelo (padrão: o salvo)")
    parser.add_argument("--base-url", help="endereço da API (Ollama ou 'outro')")
    parser.add_argument("--salvar-chave", action="store_true", help="pede a chave de API e salva")
    parser.add_argument("--listar-modelos", action="store_true", help="mostra os modelos da chave")
    parser.add_argument("--remover-chave", action="store_true", help="apaga a chave salva do provedor")
    args = parser.parse_args()

    try:
        if args.remover_chave:
            remover_chave(args.provedor)
            print("Chave removida.")
            return 0
        chave = None
        if args.salvar_chave or args.listar_modelos:
            p = PROVEDORES[args.provedor or carregar_config()["provedor"]]
            import getpass
            chave = getpass.getpass(f"Chave de API — {p['nome']} (Enter = usar a salva"
                                    f"{' / sem chave' if p.get('sem_chave') else ''}): ")
        if args.listar_modelos:
            print("\n".join(listar_modelos(args.provedor, chave, args.base_url)))
            return 0
        if args.salvar_chave:
            cfg = salvar_chave(chave, args.modelo, args.provedor, args.base_url)
            atual = cfg["provedores"][cfg["provedor"]]
            print(f"Salvo em {ARQUIVO_CONFIG}: {atual['nome']} · {atual['modelo']} · chave {atual['chave'] or '(nenhuma)'}")
            return 0
        if not args.md:
            parser.print_help()
            return 1

        def progresso(feitos, total):
            print(f"\rClassificando… {feitos}/{total} lotes", end="", file=sys.stderr, flush=True)

        resumo = classificar_arquivo(args.md, args.saida, provedor=args.provedor, modelo=args.modelo,
                                     progresso=progresso)
        print(file=sys.stderr)
        print(f"{resumo['classificadas']}/{resumo['questoes']} questões classificadas "
              f"({resumo['provedor']} · {resumo['modelo']}):")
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
