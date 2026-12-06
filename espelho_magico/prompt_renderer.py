"""Renderizador modular e validação estrita de prompts por programa."""
import datetime
import json
import re
import unicodedata
from pathlib import Path

from . import config
from .log import escape, log_detalhe, logger

_RE_CHAVE_TEMPLATE = re.compile(r"\{([A-Za-z0-9_]+)\}")
_RE_RESIDUO_CHAVE = re.compile(r"\{[^{}]*\}")
_RE_BLOCO_CODE_MD = re.compile(r"```(?:text|markdown|md)?\s*\r?\n(.*?)\r?\n```", re.S | re.I)


class ErroRenderizacaoPrompt(ValueError):
    """Falha na leitura, renderização ou validação estrita do prompt de um programa."""


def _normalizar_chave_programa(nome):
    """Normaliza nome ou arquivo de edição ('Gol Contra #214.md' -> 'gol contra') para casar sem depender de acentos."""
    texto = Path(str(nome or "")).stem
    texto = re.sub(r"\s*#\d+.*$", "", texto)
    decomposed = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    limpo = re.sub(r"[^a-zA-Z0-9]+", " ", sem_acento).strip().lower()
    return limpo


def extrair_chaves_template(template):
    """Extrai dinamicamente as chaves `{...}` presentes no template sem hardcoding no Python."""
    vistas = []
    for chave in _RE_CHAVE_TEMPLATE.findall(template or ""):
        if chave not in vistas:
            vistas.append(chave)
    return vistas


def carregar_template_base(caminho_template=None):
    """Lê e valida o arquivo externo de template base."""
    caminho = Path(caminho_template) if caminho_template else Path(config.PROMPT_TEMPLATE_BASE_PATH)
    try:
        conteudo = caminho.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        msg = f"Arquivo de template base não encontrado: {caminho}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc
    except Exception as exc:
        msg = f"Falha ao ler template base em {caminho}: {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    texto = conteudo.strip()
    if not texto:
        msg = f"Arquivo de template base está vazio: {caminho}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)
    return texto


def carregar_config_programas(caminho_programas=None):
    """Lê e valida o JSON externo com os módulos por programa e prompts externos."""
    caminho = Path(caminho_programas) if caminho_programas else Path(config.PROMPT_PROGRAMAS_PATH)
    try:
        bruto = caminho.read_text(encoding="utf-8")
        dados = json.loads(bruto)
    except FileNotFoundError as exc:
        msg = f"Arquivo de configuração de programas não encontrado: {caminho}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc
    except json.JSONDecodeError as exc:
        msg = f"JSON inválido na configuração de programas ({caminho}): {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc
    except Exception as exc:
        msg = f"Falha ao carregar configuração de programas ({caminho}): {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    if not isinstance(dados, dict) or not isinstance(dados.get("programas"), dict):
        msg = f"Estrutura inválida em {caminho}: esperado objeto JSON com chave 'programas'."
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)
    return dados


def validar_prompt_renderizado(texto, nome_programa, limite_caracteres=None):
    """Garante que o prompt final não está vazio nem manteve chaves `{...}` ou colchetes de chave soltos."""
    limpo = (texto or "").strip()
    if not limpo:
        msg = f"Prompt renderizado ficou vazio para '{nome_programa}'."
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)

    residuos = _RE_RESIDUO_CHAVE.findall(limpo)
    if residuos or "{" in limpo or "}" in limpo:
        amostra = ", ".join(dict.fromkeys(residuos)) if residuos else "chave '{' ou '}' solta"
        msg = f"Prompt de '{nome_programa}' manteve variável/chave sem substituição: {amostra}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)

    if isinstance(limite_caracteres, int) and limite_caracteres > 0 and len(limpo) > limite_caracteres:
        logger.warning(
            f"[yellow]⚠ Prompt de '{escape(nome_programa)}' tem {len(limpo)} caracteres "
            f"(acima do limite sugerido de {limite_caracteres}).[/yellow]"
        )
    return limpo


def _carregar_prompt_externo(caminho_relativo, base_dir=None):
    """Carrega prompts fora do template PT (ex.: edições em inglês) sem quebrar o fluxo existente."""
    raiz = Path(base_dir) if base_dir else Path(config.BASE_DIR)
    caminho_cfg = Path(caminho_relativo)
    caminho = caminho_cfg if caminho_cfg.is_absolute() else (raiz / caminho_cfg)
    try:
        bruto = caminho.read_text(encoding="utf-8")
    except Exception as exc:
        msg = f"Falha ao ler prompt externo '{caminho}': {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    if caminho.suffix.lower() == ".md":
        m = _RE_BLOCO_CODE_MD.search(bruto)
        return (m.group(1) if m else bruto).strip()
    return bruto.strip()


def _localizar_modulo_programa(nome_programa, mapa_programas):
    """Busca o programa por chave exata ou normalizada (incluindo aliases opcionais no JSON)."""
    alvo_norm = _normalizar_chave_programa(nome_programa)
    if not alvo_norm or not isinstance(mapa_programas, dict):
        return None, None
    for chave_cfg, item in mapa_programas.items():
        if _normalizar_chave_programa(chave_cfg) == alvo_norm:
            return chave_cfg, item
        if isinstance(item, dict):
            aliases = item.get("aliases") or []
            if any(_normalizar_chave_programa(alias) == alvo_norm for alias in aliases):
                return chave_cfg, item
    return None, None


def renderizar_prompt_programa(
    nome_programa,
    caminho_template=None,
    caminho_programas=None,
    obrigar_cadastro=True,
    base_dir=None,
):
    """Renderiza e valida o prompt completo de um programa a partir de template e configuração externos."""
    cfg = carregar_config_programas(caminho_programas=caminho_programas)
    limite_chars = cfg.get("limite_caracteres_aviso")

    nome_canonico, dados_prog = _localizar_modulo_programa(nome_programa, cfg.get("programas"))
    if dados_prog is not None:
        if not isinstance(dados_prog, dict):
            msg = f"Configuração do programa '{nome_canonico}' deve ser um objeto JSON."
            logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
            raise ErroRenderizacaoPrompt(msg)

        template = carregar_template_base(caminho_template=caminho_template)
        chaves_cfg = cfg.get("chaves_obrigatorias") or []
        chaves_tmpl = extrair_chaves_template(template)
        chaves_obrigatorias = list(dict.fromkeys([*chaves_cfg, *chaves_tmpl]))

        faltando = []
        vazias = []
        for chave in chaves_obrigatorias:
            if chave not in dados_prog:
                faltando.append(chave)
                continue
            val = dados_prog[chave]
            if not isinstance(val, str) or not val.strip():
                vazias.append(chave)

        if faltando or vazias:
            detalhes = []
            if faltando:
                detalhes.append(f"ausentes: {', '.join(faltando)}")
            if vazias:
                detalhes.append(f"vazias: {', '.join(vazias)}")
            msg = f"Configuração incompleta para '{nome_canonico}' ({'; '.join(detalhes)})."
            logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
            raise ErroRenderizacaoPrompt(msg)

        # Substituição explícita de cada token evita colisões de str.format caso o texto contenha chaves literais.
        prompt_renderizado = template
        for chave in chaves_tmpl:
            prompt_renderizado = prompt_renderizado.replace("{" + chave + "}", dados_prog[chave].strip())

        prompt_validado = validar_prompt_renderizado(
            prompt_renderizado,
            nome_canonico,
            limite_caracteres=limite_chars,
        )
        log_detalhe.info(
            f"[cyan]🎙 Prompt modular renderizado para '{escape(nome_canonico)}' "
            f"({len(prompt_validado):,} caracteres)[/cyan]"
        )
        return prompt_validado

    nome_ext, path_ext = _localizar_modulo_programa(nome_programa, cfg.get("prompts_externos") or {})
    if path_ext is not None:
        if not isinstance(path_ext, str) or not path_ext.strip():
            msg = f"Caminho de prompt externo inválido para '{nome_ext}'."
            logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
            raise ErroRenderizacaoPrompt(msg)
        prompt_ext = _carregar_prompt_externo(path_ext.strip(), base_dir=base_dir)
        prompt_validado = validar_prompt_renderizado(
            prompt_ext,
            nome_ext,
            limite_caracteres=limite_chars,
        )
        log_detalhe.info(
            f"[cyan]🎙 Prompt externo carregado para '{escape(nome_ext)}' "
            f"({len(prompt_validado):,} caracteres)[/cyan]"
        )
        return prompt_validado

    if obrigar_cadastro:
        msg = f"Programa '{nome_programa}' não encontrado na configuração de prompts."
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg)

    log_detalhe.info(
        f"[dim]ℹ Programa '{escape(str(nome_programa))}' não possui módulo de prompt cadastrado; etapa ignorada.[/dim]"
    )
    return None


def renderizar_todos_programas(
    caminho_template=None,
    caminho_programas=None,
    incluir_externos=False,
    base_dir=None,
):
    """Renderiza e valida todos os programas configurados, retornando `{nome_programa: prompt_final}`."""
    cfg = carregar_config_programas(caminho_programas=caminho_programas)
    template = carregar_template_base(caminho_template=caminho_template)
    # Mantém a instância carregada de template apenas para falhar rápido caso ausente antes do laço.
    _ = template

    saida = {}
    for nome_prog in cfg.get("programas", {}):
        saida[nome_prog] = renderizar_prompt_programa(
            nome_prog,
            caminho_template=caminho_template,
            caminho_programas=caminho_programas,
            obrigar_cadastro=True,
            base_dir=base_dir,
        )

    if incluir_externos:
        for nome_ext in (cfg.get("prompts_externos") or {}):
            saida[nome_ext] = renderizar_prompt_programa(
                nome_ext,
                caminho_template=caminho_template,
                caminho_programas=caminho_programas,
                obrigar_cadastro=True,
                base_dir=base_dir,
            )

    logger.info(f"[green]✔ Prompts modulares validados com sucesso: {len(saida)} programa(s).[/green]")
    return saida


def salvar_prompt_edicao(
    nome_programa,
    pasta_saida,
    nome_arquivo_md,
    caminho_template=None,
    caminho_programas=None,
    sufixo=None,
    base_dir=None,
):
    """Renderiza e grava o prompt junto ao arquivo da edição sem usar extensão `.md` para não interferir no histórico."""
    prompt_texto = renderizar_prompt_programa(
        nome_programa,
        caminho_template=caminho_template,
        caminho_programas=caminho_programas,
        obrigar_cadastro=False,
        base_dir=base_dir,
    )
    if not prompt_texto:
        return None, ""

    sufixo_limpo = (sufixo if sufixo is not None else config.PROMPT_SAIDA_SUFIXO) or ".prompt.txt"
    pasta = Path(pasta_saida)
    caminho_prompt = pasta / f"{Path(nome_arquivo_md).stem}{sufixo_limpo}"
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        caminho_prompt.write_text(prompt_texto + "\n", encoding="utf-8")
    except Exception as exc:
        msg = f"Falha ao gravar arquivo de prompt em '{caminho_prompt}': {exc}"
        logger.error(f"[bold red]✖ {escape(msg)}[/bold red]")
        raise ErroRenderizacaoPrompt(msg) from exc

    log_detalhe.info(
        f"[green]🎙 Prompt salvo:[/green] [bold]{escape(str(caminho_prompt))}[/bold] "
        f"[dim]({len(prompt_texto):,} caracteres)[/dim]"
    )
    return caminho_prompt, prompt_texto


def limpar_arquivos_temporarios(
    pasta,
    sufixo,
    modo_lote=True,
    programas_atuais=None,
    hoje=None,
    rotulo="arquivo(s)",
):
    """Remove arquivos antigos de uma pasta temporária (tudo em lote; dias anteriores e programa atual no modo avulso)."""
    pasta_p = Path(pasta)
    if not pasta_p.exists():
        return []

    sufixo_low = sufixo.lower()
    data_hoje = hoje or datetime.date.today()
    chaves_atuais = {
        _normalizar_chave_programa(prog)
        for prog in (programas_atuais or [])
        if _normalizar_chave_programa(prog)
    }

    removidos = []
    try:
        candidatos = [p for p in pasta_p.iterdir() if p.is_file() and p.name.lower().endswith(sufixo_low)]
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Não foi possível listar arquivos temporários em '{escape(str(pasta_p))}': {escape(str(exc))}[/yellow]")
        return removidos

    for arq in candidatos:
        deve_remover = False
        if modo_lote:
            deve_remover = True
        else:
            try:
                data_arq = datetime.date.fromtimestamp(arq.stat().st_mtime)
            except Exception:
                data_arq = None
            if data_arq is not None and data_arq < data_hoje:
                deve_remover = True
            else:
                nome_sem_sufixo = arq.name[: -len(sufixo)] if arq.name.lower().endswith(sufixo_low) else arq.stem
                if _normalizar_chave_programa(nome_sem_sufixo) in chaves_atuais:
                    deve_remover = True

        if not deve_remover:
            continue
        try:
            arq.unlink(missing_ok=True)
            removidos.append(arq)
        except Exception as exc:
            logger.warning(f"[yellow]⚠ Falha ao remover arquivo antigo '{escape(str(arq))}': {escape(str(exc))}[/yellow]")

    if removidos:
        escopo = "lote completo" if modo_lote else "avulso (dias anteriores/programa atual)"
        log_detalhe.info(f"[dim]🧹 Limpeza em {escape(str(pasta_p))} ({escopo}): {len(removidos)} {rotulo} removido(s)[/dim]")
    return removidos


def limpar_pasta_prompts_temporarios(
    pasta_prompts,
    modo_lote=True,
    programas_atuais=None,
    sufixo=None,
    hoje=None,
):
    """Limpa `temp_prompts/` antes de gravar novos arquivos (tudo em lote; apenas dias anteriores e o próprio programa no modo avulso)."""
    sufixo_limpo = (sufixo if sufixo is not None else config.PROMPT_SAIDA_SUFIXO) or ".prompt.txt"
    return limpar_arquivos_temporarios(
        pasta_prompts,
        sufixo_limpo,
        modo_lote=modo_lote,
        programas_atuais=programas_atuais,
        hoje=hoje,
        rotulo="prompt(s)",
    )
