"""Gerador automático de copys prontas (Título/Descrição Spotify + Legenda Instagram Reels).

Reaproveita os templates oficiais em `prompts_notebooklm/` como fonte única da verdade,
eliminando a etapa manual de abrir o chat do NotebookLM para cada episódio.
"""
import datetime
import re
import threading
from pathlib import Path

from . import config
from .consolidacao import extrair_data_de_texto

_LOCK_COPYS = threading.Lock()
_MAX_CONTEXTO_COPY = 18000

_RE_BLOCO_PROMPT = re.compile(r"```+text\s*\n(.*?)\n```+", re.S | re.I)
_RE_CERCA_SAIDA = re.compile(r"^\s*```+(?:text|markdown|md)?\s*\n(.*?)\n\s*```+\s*$", re.S | re.I)
_RE_CITACAO_NLM = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")


def carregar_prompt_copy(nome_arquivo, pasta_prompts=None):
    """Lê o bloco ```text do arquivo de prompt em `prompts_notebooklm/`."""
    pasta = Path(pasta_prompts or config.PROMPTS_NOTEBOOKLM_DIR)
    caminho = pasta / nome_arquivo
    if not caminho.exists():
        return ""
    bruto = caminho.read_text(encoding="utf-8")
    m = _RE_BLOCO_PROMPT.search(bruto)
    return m.group(1).strip() if m else bruto.strip()


def limpar_saida_copy(texto):
    """Remove cercas de código externas, marcações Markdown proibidas e citações [1]."""
    if not texto:
        return ""
    limpo = texto.strip()
    m = _RE_CERCA_SAIDA.match(limpo)
    if m:
        limpo = m.group(1).strip()
    else:
        limpo = re.sub(r"^```+(?:text|markdown|md)?\s*\n", "", limpo, flags=re.I)
        limpo = re.sub(r"\n```+\s*$", "", limpo)
    limpo = _RE_CITACAO_NLM.sub("", limpo)
    limpo = limpo.replace("**", "")
    limpo = re.sub(r"\n{3,}", "\n\n", limpo)
    return limpo.strip()


def _resumir_contexto_copy(md_texto, limite=_MAX_CONTEXTO_COPY):
    """Preserva o cabeçalho H1, seções principais e a Enquete do Dia dentro do limite de contexto."""
    txt = (md_texto or "").strip()
    if len(txt) <= limite:
        return txt
    # Mantém topo + trecho final (onde está a Enquete do Dia) sem estourar janela de chamada auxiliar
    fatia_topo = int(limite * 0.78)
    fatia_fim = limite - fatia_topo - 40
    return f"{txt[:fatia_topo].rstrip()}\n\n[...]\n\n{txt[-fatia_fim:].lstrip()}"


def gerar_copy_spotify(md_texto, idioma="pt", gerar=None, pasta_prompts=None):
    """Gera Título + Descrição prontos para o Spotify for Creators usando o prompt oficial."""
    if not gerar or not (md_texto or "").strip():
        return ""
    arq = "spotify_en_the_out_of_order_dispatch.md" if idioma == "en" else "spotify_pt_br_universal.md"
    prompt = carregar_prompt_copy(arq, pasta_prompts=pasta_prompts)
    if not prompt:
        return ""
    ctx = _resumir_contexto_copy(md_texto)
    bruto = gerar(ctx, prompt)
    return limpar_saida_copy(bruto)


def gerar_legenda_reels(md_texto, idioma="pt", gerar=None, pasta_prompts=None):
    """Gera Legenda pronta para Instagram Reels (somente programas em português)."""
    if idioma == "en" or not gerar or not (md_texto or "").strip():
        return ""
    prompt = carregar_prompt_copy("legenda_instagram_pt_br_universal.md", pasta_prompts=pasta_prompts)
    if not prompt:
        return ""
    ctx = _resumir_contexto_copy(md_texto)
    bruto = gerar(ctx, prompt)
    return limpar_saida_copy(bruto)


def formatar_documento_copy(nome_edicao, copy_spotify, legenda_reels="", idioma="pt"):
    """Monta o Markdown limpo com blocos prontos para Ctrl+C / Ctrl+V."""
    partes = [f"# Copy Pronta — {nome_edicao}"]
    if copy_spotify:
        titulo_sp = "Spotify (Title + Description)" if idioma == "en" else "Spotify (Título + Descrição)"
        partes.append(f"## {titulo_sp}\n\n```text\n{copy_spotify}\n```")
    if legenda_reels:
        partes.append(f"## Instagram Reels (Legenda)\n\n```text\n{legenda_reels}\n```")
    return "\n\n".join(partes).strip() + "\n"


def _atualizar_compilado_diario(pasta_copys, data_iso, nome_edicao, copy_spotify, legenda_reels="", idioma="pt"):
    """Atualiza (ou cria) o compilado diário `Copys_AAAA-MM-DD.md` substituindo a seção se já existir."""
    caminho_dia = Path(pasta_copys) / f"Copys_{data_iso}.md"
    blocos_ed = [f"## {nome_edicao}"]
    if copy_spotify:
        sub_sp = "### Spotify (Title + Description)" if idioma == "en" else "### Spotify (Título + Descrição)"
        blocos_ed.append(f"{sub_sp}\n\n```text\n{copy_spotify}\n```")
    if legenda_reels:
        blocos_ed.append(f"### Instagram Reels (Legenda)\n\n```text\n{legenda_reels}\n```")
    novo_bloco = "\n\n".join(blocos_ed).strip()

    with _LOCK_COPYS:
        Path(pasta_copys).mkdir(parents=True, exist_ok=True)
        if not caminho_dia.exists():
            conteudo = f"# Copys Prontas — {data_iso}\n\n{novo_bloco}\n"
            caminho_dia.write_text(conteudo, encoding="utf-8")
            return caminho_dia

        atual = caminho_dia.read_text(encoding="utf-8")
        # Divide mantendo H1 no topo e seções `## <Nome da Edição>`
        linhas = atual.splitlines()
        cabecalho = linhas[0] if linhas and linhas[0].startswith("# ") else f"# Copys Prontas — {data_iso}"
        secoes = []
        sec_atual = None
        for linha in linhas[1:]:
            if linha.startswith("## "):
                sec_atual = {"nome": linha[3:].strip(), "linhas": [linha]}
                secoes.append(sec_atual)
            elif sec_atual is not None:
                sec_atual["linhas"].append(linha)

        substituiu = False
        for s in secoes:
            if s["nome"].lower() == nome_edicao.lower():
                s["linhas"] = novo_bloco.splitlines()
                substituiu = True
                break
        if not substituiu:
            secoes.append({"nome": nome_edicao, "linhas": novo_bloco.splitlines()})

        reconstruido = "\n\n".join([cabecalho] + ["\n".join(s["linhas"]).strip() for s in secoes]).strip() + "\n"
        caminho_dia.write_text(reconstruido, encoding="utf-8")
        return caminho_dia


def salvar_copys_edicao(
    nome_edicao,
    md_texto,
    idioma="pt",
    gerar=None,
    pasta_copys=None,
    pasta_prompts=None,
    incluir_reels=True,
    data_ref=None,
):
    """Gera e grava os arquivos de copy (individual + compilado diário) para uma edição.

    Retorna dict `{spotify, reels, arquivo_individual, arquivo_diario}` (vazio se falhar).
    """
    pasta = Path(pasta_copys or config.COPYS_DIR)
    copy_sp = ""
    legenda = ""
    try:
        copy_sp = gerar_copy_spotify(md_texto, idioma=idioma, gerar=gerar, pasta_prompts=pasta_prompts)
    except Exception:
        copy_sp = ""
    if incluir_reels and idioma != "en":
        try:
            legenda = gerar_legenda_reels(md_texto, idioma=idioma, gerar=gerar, pasta_prompts=pasta_prompts)
        except Exception:
            legenda = ""

    if not copy_sp and not legenda:
        return {"spotify": "", "reels": "", "arquivo_individual": None, "arquivo_diario": None}

    pasta.mkdir(parents=True, exist_ok=True)
    arq_ind = pasta / f"{nome_edicao} — Copy.md"
    doc = formatar_documento_copy(nome_edicao, copy_sp, legenda, idioma=idioma)
    arq_ind.write_text(doc, encoding="utf-8")

    dt = data_ref or extrair_data_de_texto((md_texto or "").splitlines()[0] if md_texto else "") or datetime.date.today()
    arq_dia = _atualizar_compilado_diario(
        pasta,
        dt.isoformat(),
        nome_edicao,
        copy_sp,
        legenda,
        idioma=idioma,
    )
    return {
        "spotify": copy_sp,
        "reels": legenda,
        "arquivo_individual": arq_ind,
        "arquivo_diario": arq_dia,
    }
