"""Geração automática do Kit de Publicação (Spotify + Reels) em ``temp_kits/`` (v4.0).

Produz em 1 única chamada leve de LLM (padrão Flash-Lite, *fail-open*) um arquivo
``<Programa> #<Edicao>_kit.txt`` em texto puro pronto para Ctrl+C / Ctrl+V:
1. Spotify — 3 opções de título;
2. Spotify — descrição do episódio;
3. Reels — 2 opções de corte (``TEMA DO CORTE:`` + ``LEGENDA PRONTA:`` casada).

Aplica sanitização determinística para eliminar escapes ``R\\$`` / ``US\\$``,
emojis, negrito ``**``, citações ``[1]`` e ``#<N>`` em legendas do Instagram.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import config
from .log import escape, log_detalhe
from .prompt_renderer import limpar_arquivos_temporarios

MAX_CHARS_ENTRADA_KIT = 28000

PROMPT_KIT_PUBLICACAO_PT = """Você cria o Kit de Publicação em TEXTO PURO (pronto para copiar e colar) da rede Central do Caos (@centraldocaos.pod) a partir do Markdown final de um episódio.

REGRAS CRÍTICAS DE CONTEÚDO:
- Use EXCLUSIVAMENTE fatos, pautas, entidades e números reais do Markdown recebido. Proibido inventar dados, citar anúncios, enquetes/comentários de leitores ou nomes de newsletters ("the news", "MoneyDrops", "TechDrops", "AiDrops", "The Peak").
- Extraia Nome do Programa e Número da Edição da linha 1 (#). Escreva todos os valores e percentuais em algarismos exatos.
- Em investigações, rumores ou estimativas em aberto, mantenha ressalvas ("sob investigação", "suspeita de", "estimativa", "alegou").
- PROIBIDO: emojis, negrito (**), itálico (* ou _), cercas ```, citações numéricas ([1], (1)), listas com • ou escape de cifrão (escreva R$ ou US$, NUNCA R\\$ ou US\\$).
- PROIBIDO jargão de agência/IA: "Neste episódio", "Mergulhe", "Descubra", "Prepare-se", "Fique por dentro", "Confira", "Avalie", "Acompanhe".

ENTREGA OBRIGATÓRIA NESTA ORDEM EXATA:

1. SPOTIFY — 3 OPÇÕES DE TÍTULO
- Liste 3 opções numeradas (1), 2), 3)), curtas, ácidas e concretas (máx. 95 caracteres cada).
- Formato: <Manchete Curta e Ácida com as 2 entidades mais buscadas> — <Nome do Programa> #<N>
- Proibido começar com o nome do programa ou usar pipes `|`.

2. SPOTIFY — DESCRIÇÃO DO EPISÓDIO
- 1 parágrafo inicial seco e direto (até 120 chars) resumindo a manchete mais forte.
- Lista curta (3 a 5 linhas começando com `- `) cobrindo apenas as pautas reais do episódio com entidades e números exatos.
- 1 linha final seca e variada chamando para largar 5 estrelas, comentar no episódio e seguir a Central do Caos (@centraldocaos.pod) no Instagram (sem verbos corporativos e sem citar enquetes).

3. REELS — OPÇÃO 1 DE CORTE + LEGENDA CASADA
TEMA DO CORTE: <1 linha objetiva pronta para colar no prompt de vídeo do NotebookLM apontando a 1ª pauta mais forte do episódio>
LEGENDA PRONTA:
<Linha 1: frase seca e concreta de até 100 chars sobre o fato desse corte (pegada de tuíte ácido)>

<Bloco 2: 1–2 linhas de provocação natural com a linguagem nativa do programa para puxar comentários, sem fórmula pronta>

<Bloco 3: 1 linha casual mandando para o episódio completo sem filtro no Spotify (<Nome do Programa> Ep. <N>, SEM # no número), instigando também 1–2 outras pautas reais do mesmo episódio — link na bio @centraldocaos.pod>

#<tag1> #<tag2> #<tag3> #podcastbrasil

4. REELS — OPÇÃO 2 DE CORTE + LEGENDA CASADA
TEMA DO CORTE: <1 linha objetiva pronta para colar no prompt de vídeo do NotebookLM apontando a 2ª pauta mais forte do episódio>
LEGENDA PRONTA:
<Linha 1: até 100 chars, seguindo exatamente as mesmas regras acima para a 2ª pauta>

<Bloco 2: 1–2 linhas de provocação natural>

<Bloco 3: 1 linha casual com <Nome do Programa> Ep. <N> no Spotify + teaser de 1–2 outras pautas reais do episódio — link na bio @centraldocaos.pod>

#<tag1> #<tag2> #<tag3> #podcastbrasil

TRAVA ANTI-SHADOWBAN DA META (APLICAR NAS DUAS LEGENDAS):
- Zero palavrões escritos (nem censurados como "p*rra"), zero emojis, zero R\\$/US\\$, ZERO `#` antes do número do episódio (use `Ep. X`), zero imputação criminal sem condenação, zero gatilhos literais como "massacre", "autópsia" ou "estupro".
- Última linha de cada legenda: exatamente 4 hashtags minúsculas e sem espaços, sendo a última obrigatoriamente `#podcastbrasil`."""

PROMPT_KIT_PUBLICACAO_EN = """You create a PLAIN TEXT Publication Kit (ready for Ctrl+C / Ctrl+V) for the Central do Caos network (@centraldocaos.pod) from an episode's final Markdown source. Write in dry, sharp Canadian English (no polite clichés).

CRITICAL CONTENT RULES:
- Use ONLY real facts, topics, entities, and exact digits from the Markdown provided. Never hallucinate, mention sponsors/ads, reader polls, or newsletter names ("The Peak").
- Extract Episode Number from line 1 (#). Qualify open probes or estimates ("under investigation", "allegedly", "projected").
- FORBIDDEN: emojis, Markdown bold (**), italics, code fences ```, citations ([1], (1)), bullet symbols •, or escaped currency signs (write $ or US$, NEVER \\$ or US\\$).
- BANNED AI filler: "In this episode", "Dive in", "Deep dive", "Discover", "Stay tuned", "Rate us", "Check out".

OUTPUT EXACTLY IN THIS STRUCTURE:

1. SPOTIFY — 3 OPÇÕES DE TÍTULO
- List 3 numbered options (1), 2), 3)), short, blunt, and concrete (max 80 chars each).
- Format: <Blunt Headline with 2 strongest searchable entities> (#<N>)
- Never start with the show name or use spammy pipes `|`.

2. SPOTIFY — DESCRIÇÃO DO EPISÓDIO
- 1 sharp opening paragraph (up to 120 chars) hitting the lead story.
- Short list (3 to 5 lines starting with `- `) covering only real stories from this episode with exact numbers and searchable entities.
- 1 dry, casual closing line asking for 5 stars, an episode comment, and a follow on Central do Caos (@centraldocaos.pod) — no corporate verbs, no polls.

3. REELS — OPÇÃO 1 DE CORTE + LEGENDA CASADA
TEMA DO CORTE: <1 direct line ready to paste into NotebookLM short video prompt targeting the #1 strongest story>
LEGENDA PRONTA:
<Line 1: sharp, concrete punchline up to 100 chars about this cut>

<Block 2: 1–2 lines of natural provocation to spark comments>

<Block 3: 1 casual line sending viewers to the full unfiltered episode on Spotify (The Out of Order Dispatch Ep. <N>, NEVER # before episode number) teasing 1–2 other real topics from the same episode — link in bio @centraldocaos.pod>

#<tag1> #<tag2> #<tag3> #podcastbrasil

4. REELS — OPÇÃO 2 DE CORTE + LEGENDA CASADA
TEMA DO CORTE: <1 direct line ready to paste into NotebookLM short video prompt targeting the #2 strongest story>
LEGENDA PRONTA:
<Line 1: sharp punchline up to 100 chars for the 2nd story>

<Block 2: 1–2 lines of natural provocation>

<Block 3: 1 casual line sending viewers to The Out of Order Dispatch Ep. <N> on Spotify + teasing 1–2 other real topics — link in bio @centraldocaos.pod>

#<tag1> #<tag2> #<tag3> #podcastbrasil

META ANTI-SHADOWBAN RULES (BOTH CAPTIONS):
- Zero written profanity (even censored), zero emojis, zero escaped \\$, ZERO `#` before episode number (always use `Ep. X`), zero unconvicted criminal accusations.
- Final line of each caption: strictly 4 lowercase hashtags with no spaces, ending with `#podcastbrasil`."""

_RE_CERCA_INICIO = re.compile(r"^\s*```(?:text|txt|markdown|md)?\s*\n?", re.IGNORECASE)
_RE_CERCA_FIM = re.compile(r"\n?```\s*$")
_RE_CIFRAO_ESCAPADO = re.compile(r"\\+\$")
_RE_EMOJIS = re.compile(
    "["
    "\U0001F1E0-\U0001FAFF"
    "\u2600-\u27BF"
    "\u2300-\u23FF"
    "\u2B50\u2B55\uFE0F\u200D"
    "]+",
    flags=re.UNICODE,
)
_RE_CITACAO_COLCHETE = re.compile(r"[ \t]*\[\s*\d+(?:\s*,\s*\d+)*\s*\]")
_RE_CITACAO_PARENTESE = re.compile(
    r"(?<=[A-Za-zÀ-ÿ0-9.,;!?\"”\)])[ \t]*\([ \t]*\d{1,2}(?:[ \t]*,[ \t]*\d{1,2})*[ \t]*\)(?=[.,;:!?)]|[ \t]|$)",
    flags=re.MULTILINE,
)
_RE_NEGRITO_DUPLO = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_RE_SUBLINHADO_DUPLO = re.compile(r"__(.+?)__", re.DOTALL)
_RE_LINHAS_BRANCAS_EXCESSO = re.compile(r"\n{3,}")
_RE_NUMERO_EP_COM_CERQUILHA = re.compile(r"(?<!\w)(?:Ep\.?\s*)?#(\d+)\b", re.IGNORECASE)


def obter_prompt_kit(idioma: str = "pt") -> str:
    """Retorna o prompt do Kit de Publicação adequado ao idioma do programa."""
    return PROMPT_KIT_PUBLICACAO_EN if (idioma or "").strip().lower() == "en" else PROMPT_KIT_PUBLICACAO_PT


def _normalizar_numero_ep_em_legendas(texto: str) -> str:
    """Substitui `#123` acidental por `Ep. 123` dentro de blocos `LEGENDA PRONTA:`, preservando hashtags textuais."""
    linhas = texto.splitlines()
    saida: list[str] = []
    em_legenda = False
    for linha in linhas:
        strip = linha.strip()
        if re.match(r"^(?:\d+\.\s*(?:SPOTIFY|REELS)\b|TEMA DO CORTE\s*:|={3,})", strip, re.IGNORECASE):
            em_legenda = False
            saida.append(linha)
            continue
        if re.match(r"^LEGENDA PRONTA\s*:", strip, re.IGNORECASE):
            em_legenda = True
            cab, sep, resto = linha.partition(":")
            resto_norm = _RE_NUMERO_EP_COM_CERQUILHA.sub(r"Ep. \1", resto)
            saida.append(f"{cab}{sep}{resto_norm}")
            continue
        if em_legenda:
            linha = _RE_NUMERO_EP_COM_CERQUILHA.sub(r"Ep. \1", linha)
        saida.append(linha)
    return "\n".join(saida)


def sanitizar_texto_kit(texto: str) -> str:
    """Limpa escapes de moeda, emojis, negrito, citações numéricas e `#N` nas legendas."""
    limpo = (texto or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not limpo:
        return ""
    limpo = _RE_CERCA_INICIO.sub("", limpo)
    limpo = _RE_CERCA_FIM.sub("", limpo)
    limpo = _RE_CIFRAO_ESCAPADO.sub("$", limpo)
    limpo = _RE_EMOJIS.sub("", limpo)
    limpo = _RE_NEGRITO_DUPLO.sub(r"\1", limpo)
    limpo = _RE_SUBLINHADO_DUPLO.sub(r"\1", limpo)
    limpo = limpo.replace("**", "")
    limpo = _RE_CITACAO_COLCHETE.sub("", limpo)
    limpo = _RE_CITACAO_PARENTESE.sub("", limpo)
    limpo = _normalizar_numero_ep_em_legendas(limpo)

    linhas = [re.sub(r"[ \t]{2,}", " ", ln).rstrip() for ln in limpo.splitlines()]
    resultado = "\n".join(linhas)
    resultado = _RE_LINHAS_BRANCAS_EXCESSO.sub("\n\n", resultado)
    return resultado.strip()


def validar_estrutura_kit(texto: str) -> tuple[bool, str]:
    """Valida se o kit contém os 3 blocos principais (Spotify títulos, descrição e 2 cortes Reels)."""
    txt = (texto or "").strip()
    if not txt:
        return False, "resposta vazia"
    low = txt.lower()
    tem_titulos = "spotify" in low and ("título" in low or "titulo" in low or "title" in low)
    if not tem_titulos:
        return False, "seção de títulos do Spotify ausente"
    if "descrição" not in low and "descricao" not in low and "description" not in low:
        return False, "seção de descrição do Spotify ausente"
    qtd_temas = len(re.findall(r"TEMA DO CORTE\s*:", txt, re.IGNORECASE))
    qtd_legendas = len(re.findall(r"LEGENDA PRONTA\s*:", txt, re.IGNORECASE))
    if qtd_temas < 2 or qtd_legendas < 2:
        return False, f"Reels incompleto (TEMA DO CORTE={qtd_temas}, LEGENDA PRONTA={qtd_legendas})"
    return True, ""


def _preparar_entrada_kit(markdown_final: str, max_chars: int = MAX_CHARS_ENTRADA_KIT) -> str:
    txt = (markdown_final or "").strip()
    if len(txt) <= max_chars:
        return txt
    corte = txt.rfind("\n## ", 0, max_chars)
    if corte < int(max_chars * 0.5):
        corte = txt.rfind("\n\n", 0, max_chars)
    if corte < int(max_chars * 0.5):
        corte = max_chars
    return txt[:corte].rstrip()


def gerar_kit_publicacao(
    markdown_final: str,
    chamar_llm,
    programa: str = "",
    nome_arquivo_md: str = "",
    idioma: str = "pt",
    max_chars_entrada: int = MAX_CHARS_ENTRADA_KIT,
) -> str:
    """Executa 1 chamada leve ao LLM, sanitiza e valida o Kit de Publicação."""
    entrada = _preparar_entrada_kit(markdown_final, max_chars=max_chars_entrada)
    if not entrada:
        raise ValueError("Markdown final vazio para geração do Kit de Publicação.")

    prompt = obter_prompt_kit(idioma=idioma)
    bruto = chamar_llm(entrada, prompt)
    kit_limpo = sanitizar_texto_kit(bruto)
    ok, motivo = validar_estrutura_kit(kit_limpo)
    if not ok:
        raise ValueError(f"Kit de Publicação inválido para '{programa or nome_arquivo_md}': {motivo}")
    return kit_limpo


def gerar_e_salvar_kit_publicacao(
    markdown_final: str,
    chamar_llm,
    pasta_saida: Path | str,
    nome_arquivo_md: str,
    programa: str = "",
    idioma: str = "pt",
    sufixo: str | None = None,
) -> tuple[Path, str]:
    """Gera e grava ``temp_kits/<Programa> #<Edicao>_kit.txt`` em texto puro."""
    kit_texto = gerar_kit_publicacao(
        markdown_final,
        chamar_llm=chamar_llm,
        programa=programa,
        nome_arquivo_md=nome_arquivo_md,
        idioma=idioma,
    )
    sufixo_limpo = (sufixo if sufixo is not None else config.KIT_SAIDA_SUFIXO) or "_kit.txt"
    pasta = Path(pasta_saida)
    pasta.mkdir(parents=True, exist_ok=True)
    caminho_kit = pasta / f"{Path(nome_arquivo_md).stem}{sufixo_limpo}"
    caminho_kit.write_text(kit_texto + "\n", encoding="utf-8")
    log_detalhe.info(
        f"[green]📦 Kit de Publicação salvo:[/green] [bold]{escape(str(caminho_kit))}[/bold] "
        f"[dim]({len(kit_texto):,} caracteres)[/dim]"
    )
    return caminho_kit, kit_texto


def limpar_pasta_kits_temporarios(
    pasta_kits: Path | str,
    modo_lote: bool = True,
    programas_atuais: list[str] | None = None,
    sufixo: str | None = None,
    hoje=None,
) -> list[Path]:
    """Remove kits antigos em ``temp_kits/`` mantendo o mesmo padrão de ``temp_prompts/``."""
    sufixo_limpo = (sufixo if sufixo is not None else config.KIT_SAIDA_SUFIXO) or "_kit.txt"
    return limpar_arquivos_temporarios(
        pasta_kits,
        sufixo_limpo,
        modo_lote=modo_lote,
        programas_atuais=programas_atuais,
        hoje=hoje,
        rotulo="kit(s)",
    )
