"""Testes automatizados (100% offline) da release v6.13."""
import datetime
import json
import random
import re
from pathlib import Path

from espelho_magico.consolidacao import (
    agrupar_giro_extenso_deterministico,
    consolidar_secoes_mesmo_assunto_detalhado,
    filtrar_bullets_fora_escopo_giro,
    limpar_atribuicao_portais_vetados,
    sanear_bastidores_prosa,
)
from espelho_magico.grounding import remover_ancora_vinculos_topo
from espelho_magico.prompt_renderer import (
    carregar_dinamicas,
    markdown_contem_quiz,
    renderizar_prompt_programa,
    renderizar_todos_programas,
    sortear_dinamicas_programa,
    validar_todas_combinacoes_prompts,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import auditar_prompt_edicao_qa
from espelho_magico.web_sources import eh_fora_de_escopo_programa


def test_versao_v613_e_paridade_dinamicas():
    assert VERSAO_ORQUESTRADOR.startswith(("v6.", "v7."))
    cfg = json.loads(Path("config.json").read_text(encoding="utf-8"))
    dyn = json.loads(Path("prompts/dinamicas.json").read_text(encoding="utf-8"))
    assert cfg["prompts_dinamicas"] == dyn


def test_pool_fecho_trava_vocal_e_auditoria_qa():
    din = carregar_dinamicas()
    assert len(din["pt"]["fecho"]) == 4
    assert len(din["en"]["fecho"]) == 4

    for mod_id, txt in din["pt"]["fecho"].items():
        assert "[APRESENTADORA (VOZ FEMININA)]" in txt, mod_id
        assert "[APRESENTADOR (VOZ MASCULINA)]" in txt, mod_id
        assert "Spotify" in txt and "Central do Caos" in txt, mod_id

    for mod_id, txt in din["en"]["fecho"].items():
        assert "[MALE HOST]" in txt and "[FEMALE HOST]" in txt, mod_id
        assert "Spotify" in txt and "Central do Caos" in txt, mod_id

    # Todas as 4 variações de fecho PT e EN devem passar limpas em `auditar_prompt_edicao_qa`.
    md_pt = "# Gol Contra #230 — segunda-feira, 21 de dezembro de 2026\n\n## Capa\n\nTexto.\n"
    for fid, ftxt in din["pt"]["fecho"].items():
        prompt = renderizar_prompt_programa(
            "Gol Contra",
            numero_edicao=230,
            data_ref="2026-12-21",
            dinamicas_forcadas={"DINAMICA_FECHO": ftxt, "id_fecho": fid},
            persistir_dinamicas=False,
        )
        assert auditar_prompt_edicao_qa(prompt, nome_edicao="Gol Contra #230", md_texto=md_pt) == []

    md_en = "# The Out of Order Dispatch #102 — Monday, December 21, 2026\n\n## Lead\n\nText.\n"
    for fid, ftxt in din["en"]["fecho"].items():
        prompt_en = renderizar_prompt_programa(
            "The Out of Order Dispatch",
            numero_edicao=102,
            data_ref="2026-12-21",
            dinamicas_forcadas={"DINAMICA_FECHO": ftxt, "id_fecho": fid},
            persistir_dinamicas=False,
        )
        assert auditar_prompt_edicao_qa(prompt_en, nome_edicao="The Out of Order Dispatch #102", md_texto=md_en) == []


def test_anti_repeticao_3_episodios_e_anti_colisao_noite_ptbr(tmp_path):
    hist = tmp_path / "historico_dinamicas.json"
    rng = random.Random(42)

    # 3 episódios seguidos do mesmo programa não repetem `fecho`.
    fechos_prog = []
    for d in (15, 16, 17):
        ids, _ = sortear_dinamicas_programa(
            "Gol Contra",
            idioma="pt",
            caminho_historico=hist,
            persistir=True,
            rng=rng,
            data_ref=datetime.date(2026, 12, d),
        )
        fechos_prog.append(ids["fecho"])
    assert len(set(fechos_prog)) == 3

    # Simula turno da manhã + 3 programas da noite no mesmo dia: os 3 da noite saem 100% distintos!
    sortear_dinamicas_programa(
        "Boletim Fora de Ordem",
        idioma="pt",
        caminho_historico=hist,
        persistir=True,
        rng=rng,
        data_ref=datetime.date(2026, 12, 21),
    )
    noite = []
    for prog in ("Hackeando o Problema", "Pipoca Vencida", "Controle Quebrado"):
        ids_n, _ = sortear_dinamicas_programa(
            prog,
            idioma="pt",
            caminho_historico=hist,
            persistir=True,
            rng=rng,
            data_ref=datetime.date(2026, 12, 21),
        )
        noite.append(ids_n)
    assert len({x["abertura"] for x in noite}) == 3
    assert len({x["assinatura"] for x in noite}) == 3
    assert len({x["fecho"] for x in noite}) == 3

    # Dispatch (EN) segue 100% independente.
    ids_en, _ = sortear_dinamicas_programa(
        "The Out of Order Dispatch",
        idioma="en",
        caminho_historico=hist,
        persistir=True,
        rng=rng,
        data_ref=datetime.date(2026, 12, 21),
    )
    assert ids_en["fecho"] in carregar_dinamicas()["en"]["fecho"]


def test_pirulitinhos_exclusivo_boletim_quiz_condicional_e_quadros_tematicos():
    todos = renderizar_todos_programas(incluir_externos=True)
    for nome, txt in todos.items():
        if nome == "Boletim Fora de Ordem":
            assert "pirulitinhos" in txt
        elif nome != "The Out of Order Dispatch":
            assert "pirulitinhos" not in txt, f"{nome} não deve conter pirulitinhos"

    # Quiz condicional: ausente quando o .md não tem quiz; presente quando tem ## Quiz.
    md_sem = "# Gol Contra #230\n\n## Rodada\n\nCorinthians venceu.\n"
    md_com = "# Gol Contra #230\n\n## Quiz: Quem marcou?\n\nResposta: Yuri Alberto.\n"
    assert markdown_contem_quiz(md_sem) is False
    assert markdown_contem_quiz(md_com) is True
    p_sem = renderizar_prompt_programa("Gol Contra", md_texto=md_sem, persistir_dinamicas=False)
    p_com = renderizar_prompt_programa("Gol Contra", md_texto=md_com, persistir_dinamicas=False)
    assert "Quiz:" not in p_sem
    assert "Quiz:" in p_com

    p_en_com = renderizar_prompt_programa(
        "The Out of Order Dispatch",
        md_texto="# Dispatch #102\n\n## Quiz: Guess\n\nAnswer: Apple.\n",
        persistir_dinamicas=False,
    )
    assert "Quizzes:" in p_en_com

    # Novos quadros temáticos respeitam `programas_permitidos`.
    din = carregar_dinamicas()
    perm = din["programas_permitidos"]
    assert perm["assinatura.bola_fora_ou_golaco"] == ["Gol Contra"]
    assert perm["assinatura.ingresso_ou_streaming"] == ["Pipoca Vencida"]
    assert perm["assinatura.day_one_ou_promocao"] == ["Controle Quebrado"]
    assert perm["assinatura.solucao_ou_gambiarra"] == ["Hackeando o Problema", "Alucinação Sintética"]
    assert perm["assinatura.conta_fecha_ou_fura"] == ["Fechamento de Caixa", "Ata de Reunião", "Boletim Fora de Ordem"]
    assert perm["assinatura.ciencia_ou_papo_furado"] == ["Diagnóstico Sincero"]
    assert "reality_check" in din["en"]["assinatura"]
    assert "quick_bet" in din["en"]["assinatura"]


def test_prompts_sem_mecanismo_e_novas_muletas_banidas():
    # Nenhum arquivo de prompt (fora a linha literal BANIDO/BANNED) deve usar 'mecanismo'/'mecânica'/'mechanically'.
    for arq in Path("prompts").glob("*"):
        if not arq.is_file() or arq.suffix not in (".txt", ".md", ".json"):
            continue
        for ln in arq.read_text(encoding="utf-8").splitlines():
            if "BANIDO:" in ln or "BANNED:" in ln:
                continue
            assert not re.search(r"\b(?:mecanismo|mec[âa]nica|mec[âa]nicas|mechanically)\b", ln, re.I), (
                f"{arq.name}: {ln}"
            )

    tpl_pt = Path("prompts/template_base.txt").read_text(encoding="utf-8")
    for termo in ('"a mecânica da coisa"', '"o mecanismo"', '"banho de sangue"', "Falando em...", "alternem quem puxa"):
        assert termo in tpl_pt
    assert "2–3 duplos sentidos" not in tpl_pt

    tpl_en = Path("prompts/podcast_en_the_out_of_order_dispatch.md").read_text(encoding="utf-8")
    for termo in ('"mechanically"', '"bloodbath"', "Speaking of...", "alternate freely"):
        assert termo in tpl_en


def test_higiene_bastidores_portais_ancora_escopo_e_dedup():
    # Bastidores na prosa (preserva título # e obra entre aspas/itálico)
    md_b = (
        "# Gol Contra #228\n\n"
        "## Bastidores da rodada\n\n"
        "O clube viveu bastidores tensos e negociou nos bastidores, mas o livro *Bastidores do Futebol* vendeu bem.\n"
    )
    out_b = sanear_bastidores_prosa(md_b)
    # v7.3.1-alpha (BL-010): H1 preservado, headings ##/### saneados e obra em itálico protegida.
    assert "# Gol Contra #228" in out_b
    assert "## Articulações internas da rodada" in out_b
    assert "*Bastidores do Futebol*" in out_b
    assert "articulações internas tensos" in out_b
    assert "fora dos holofotes," in out_b

    # Portais vetados: remove atribuição quando não é protagonista; preserva quando é assunto
    md_p = (
        "## Denúncia na Ponte Preta\n\n"
        "Em entrevista ao portal UOL, o lateral Danilo Barcelos revelou atrasos salariais.\n\n"
        "## UOL compra startup de dados\n\n"
        "Segundo o portal UOL, a operação será concluída em janeiro.\n"
    )
    out_p = limpar_atribuicao_portais_vetados(md_p)
    assert "Em entrevista, o lateral Danilo Barcelos revelou atrasos salariais." in out_p
    assert "Segundo o portal UOL, a operação será concluída em janeiro." in out_p

    # Remoção da âncora `Vínculos confirmados`
    md_anc = "# Gol Contra #228\n\n> **Vínculos confirmados (21/12/2026):** Allegri (Napoli).\n\nCorpo.\n"
    assert "Vínculos confirmados" not in remover_ancora_vinculos_topo(md_anc)

    # escopo_rss
    bloq_007, _ = eh_fora_de_escopo_programa(
        "007 First Light Sequel To Have Its Own Story",
        url="https://insider-gaming.com/007-first-light-sequel/",
        corpo="IO Interactive says the sequel will stand apart from James Bond movies.",
        programa="Controle Quebrado",
    )
    assert bloq_007 is False

    bloq_scored, _ = eh_fora_de_escopo_programa(
        "The Actress Who Scored 100 With Women",
        url="https://variety.com/2026/film/news/actress-scored-100/",
        corpo="A new documentary profile on Broadway and film history.",
        programa="Pipoca Vencida",
    )
    assert bloq_scored is False

    bloq_blitz, _ = eh_fora_de_escopo_programa(
        "Inside Disney’s Multi-Generational Holiday Advertising Blitz",
        url="https://variety.com/2026/tv/news/disney-holiday-blitz/",
        corpo="The campaign airs during NBA and NFL broadcasts.",
        programa="Pipoca Vencida",
    )
    assert bloq_blitz is False

    bloq_tmrw, _ = eh_fora_de_escopo_programa(
        "TMRW Sports",
        corpo="A empresa de tecnologia esportiva, proprietária da liga de golfe TGL, atingiu US$ 1,2 bilhão.",
        programa="Pipoca Vencida",
    )
    assert bloq_tmrw is True

    md_giro_pipoca = (
        "# Pipoca Vencida #314\n\n"
        "## Giro Rápido\n\n"
        "- **TMRW Sports:** A empresa de tecnologia esportiva, proprietária da liga de golfe TGL, atingiu US$ 1,2 bilhão.\n"
        "- **Dungeon Crawler Carl:** A Universal Pictures está desenvolvendo um filme baseado no livro.\n"
    )
    out_gp = filtrar_bullets_fora_escopo_giro(md_giro_pipoca, programa="Pipoca Vencida")
    assert "TMRW Sports" not in out_gp
    assert "Dungeon Crawler Carl" in out_gp

    # deduplicar_secoes / consolidar_secoes_mesmo_assunto_detalhado não rebaixa Palmeiras sob Mercado da Bola
    md_mer = (
        "# Gol Contra #228\n\n"
        "## Mercado da Bola: Acordos no Corinthians, reformulação no Inter e planos do Santos\n\n"
        "O Corinthians fechou acordo com Yuri Alberto. Enquanto isso, o Palmeiras monitora Martinelli para 2027.\n\n"
        "## Palmeiras define calendário para a temporada 2027 com seis competições\n\n"
        "O Palmeiras conheceu a tabela básica de 2027 contra Fortaleza, Flamengo, Santos, Corinthians e São Paulo.\n"
    )
    out_mer, info_mer = consolidar_secoes_mesmo_assunto_detalhado(md_mer)
    assert "## Palmeiras define calendário para a temporada 2027 com seis competições" in out_mer
    assert not info_mer["secoes_concatenadas"]

    # Rótulo neutro em fatia mista do Giro no Gol Contra (esqui + marcha atlética + futebol europeu)
    md_misto = (
        "# Gol Contra #228\n\n"
        "## Giro Rápido\n\n"
        "- **Endrick:** Permanecerá no Real Madrid após proposta do Milan.\n"
        "- **Lucas Pinheiro Braathen:** Esquiador brasileiro venceu etapa da Copa do Mundo na Itália.\n"
        "- **Caio Bonfim:** Conquistou bronze no Circuito Mundial de Marcha Atlética.\n"
        "- **Palmeiras Feminino:** Garantiu o pentacampeonato do Paulistão Feminino.\n"
        "- **Jefté:** Lateral do Palmeiras foi suspenso por dois anos.\n"
        "- **Liverpool:** Gakpo marcou dois gols contra o Tottenham.\n"
        "- **Al-Rayyan:** Goleou o Al-Wahda por 4 a 0.\n"
    )
    # v7.3.1-alpha (BL-017): 7 itens (<= 12) permanecem planos; com max_bullets_bloco=6, testa rótulo neutro.
    out_misto, _ = agrupar_giro_extenso_deterministico(md_misto, programa="Gol Contra", idioma="pt", max_bullets_bloco=6)
    primeiros_h3 = [ln for ln in out_misto.splitlines() if ln.startswith("### ")]
    assert primeiros_h3 and primeiros_h3[0] != "### Futebol Brasileiro"


def test_todas_combinacoes_abaixo_4500_chars_com_vinheta_e_quiz():
    resumo = validar_todas_combinacoes_prompts()
    assert len(resumo) == 10
    for prog, st in resumo.items():
        assert st["max_expandido"] <= 4500, f"{prog}: exp={st['max_expandido']}"
        assert st["max_expandido_com_quiz"] <= 4500, f"{prog}: exp+quiz={st['max_expandido_com_quiz']}"
