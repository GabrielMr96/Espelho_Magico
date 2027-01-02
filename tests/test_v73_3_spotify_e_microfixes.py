# -*- coding: utf-8 -*-
"""Testes unitários offline da release v7.3.3-alpha (Spotify Copy limpo/P2/anti-repetição/ordinais + micro-fixes)."""

from __future__ import annotations

import json
from pathlib import Path

from espelho_magico.consolidacao import (
    remover_enquetes_e_feedback_newsletter,
    sanear_mecanismo_prosa,
)
from espelho_magico.prompt_renderer import extrair_sinais_conteudo_md
from espelho_magico.spotify_copy import (
    detectar_repeticao_valor_titulo_p1,
    extrair_blocos_spotify,
    formatar_arquivo_spotify,
    gerar_e_salvar_copy_spotify,
    validar_saida_spotify,
)
from espelho_magico.triagem_lote import aplicar_triagem_lote_itens
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.web_sources import eh_fora_de_escopo_programa, eh_lixo_seo_rss

ROOT = Path(__file__).resolve().parent.parent


def test_v73_3_versao_e_spotify_saida_limpa_sem_cercas(tmp_path):
    assert VERSAO_ORQUESTRADOR.startswith("v7.3.")

    titulo = "Petrobras fecha contrato de R$ 12 bilhões — Boletim Fora de Ordem #1"
    html_desc = (
        "<p>O acordo destrava obras no Nordeste e muda o calendário de 2027.</p>\n"
        "<p>Ainda falamos do ajuste fiscal em Brasília e da decisão sobre juros.</p>\n"
        '<p>Manda 5 estrelas no Spotify, comenta o que achou e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>'
    )
    formatado = formatar_arquivo_spotify(titulo, html_desc)
    assert "```" not in formatado
    assert "=== " not in formatado
    partes = formatado.strip().split("\n\n")
    assert len(partes) == 4
    assert partes[0] == titulo
    assert all(p.startswith("<p>") and p.endswith("</p>") for p in partes[1:])

    res = gerar_e_salvar_copy_spotify(
        "# Boletim Fora de Ordem T3 #1\n\n## Petrobras\n\nFato.",
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem T3 #1.md",
        pasta_saida=tmp_path,
        chamador_llm=lambda _c, _p: (f"```text\n{titulo}\n```\n\n```html\n{html_desc}\n```", "mock"),
        base_dir=ROOT,
    )
    assert res["sucesso"] is True
    conteudo = Path(res["caminho"]).read_text(encoding="utf-8")
    assert conteudo == formatado


def test_v73_3_spotify_teto_p2_e_tolerancia_330(tmp_path):
    md_base = "# Boletim Fora de Ordem T3 #1\n\n## Pauta\n\nFato.\n"
    p2_318 = "A" * 318
    p2_340 = "B" * 340

    def _montar(p2_txt):
        return (
            "```text\n"
            "Estatais fecham ano no vermelho — Boletim Fora de Ordem #1\n"
            "```\n\n"
            "```html\n"
            "<p>A pressão sobre o orçamento de 2027 sobe logo na abertura do ano.</p>\n"
            f"<p>{p2_txt}</p>\n"
            '<p>Manda 5 estrelas no Spotify, comenta o que achou e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
            "```"
        )

    v_over = validar_saida_spotify(_montar(p2_318), programa="Boletim Fora de Ordem", numero_edicao=1, idioma="pt")
    assert v_over["ok"] is False
    assert any(e.startswith("p2_acima_300_chars(318)") for e in v_over["erros"])

    # Pós-retry: 318 <= 330 é aceito com tolerância.
    res_ok = gerar_e_salvar_copy_spotify(
        md_base,
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem T3 #1.md",
        pasta_saida=tmp_path / "ok",
        chamador_llm=lambda _c, _p: (_montar(p2_318), "mock"),
        base_dir=ROOT,
    )
    assert res_ok["sucesso"] is True
    assert res_ok["tentativas"] == 2

    # Pós-retry: 340 > 330 continua rejeitado.
    res_rej = gerar_e_salvar_copy_spotify(
        md_base,
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem T3 #1.md",
        pasta_saida=tmp_path / "rej",
        chamador_llm=lambda _c, _p: (_montar(p2_340), "mock"),
        base_dir=ROOT,
    )
    assert res_rej["sucesso"] is False
    assert any(e.startswith("p2_acima_300_chars(340)") for e in res_rej["erros"])


def test_v73_3_spotify_anti_repeticao_valor_titulo_p1_e_falsos_positivos_ordinais():
    # Anti-repetição de valor monetário/% entre Título e P1.
    assert detectar_repeticao_valor_titulo_p1(
        "Meta paga US$ 17 bilhões em acordo — Boletim Fora de Ordem #1",
        "O pagamento de US$ 17 bilhões encerra a briga regulatória.",
    )
    assert detectar_repeticao_valor_titulo_p1(
        "Meta paga US$ 17 bilhões em acordo — Boletim Fora de Ordem #1",
        "A empresa encerra a briga regulatória antes do balanço anual.",
    ) is None

    v_rep = validar_saida_spotify(
        "```text\n"
        "Meta paga US$ 17 bilhões em acordo — Boletim Fora de Ordem #1\n"
        "```\n```html\n"
        "<p>O pagamento de US$ 17 bilhões encerra a briga nos EUA.</p>\n"
        "<p>Também falamos de tarifas e do novo pacote fiscal em Brasília.</p>\n"
        '<p>Manda 5 estrelas no Spotify, comenta aí e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```",
        programa="Boletim Fora de Ordem",
        numero_edicao=1,
        idioma="pt",
    )
    assert v_rep["ok"] is False
    assert any(e.startswith("p1_repete_valor_titulo(") for e in v_rep["erros"])

    # Falsos positivos eliminados: "segundo relatos", "do segundo", "em segundos", "nesta quarta", "um caso", "uma semana".
    v_fp_pt = validar_saida_spotify(
        "```text\n"
        "Governo segura veto nesta quarta — Boletim Fora de Ordem #1\n"
        "```\n```html\n"
        "<p>Segundo relatos em Brasília, o texto atrasou uma semana por um caso isolado.</p>\n"
        "<p>O anúncio caiu em segundos e abriu crise do segundo bloco de emendas.</p>\n"
        '<p>Manda 5 estrelas no Spotify, comenta aí e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```",
        programa="Boletim Fora de Ordem",
        numero_edicao=1,
        idioma="pt",
    )
    assert v_fp_pt["ok"] is True, v_fp_pt["erros"]

    v_fp_en = validar_saida_spotify(
        "```text\n"
        "Ottawa Faces Backlash Over Rail Delays — The Out of Order Dispatch #1\n"
        "```\n```html\n"
        "<p>Commuters lost patience over split-second outages across CN lines.</p>\n"
        "<p>Also: per second billing returns for roaming and one week of transit strikes looms.</p>\n"
        "<p>Drop 5 stars, comment, and follow Central do Caos on Spotify.</p>\n"
        "```",
        programa="The Out of Order Dispatch",
        numero_edicao=1,
        idioma="en",
    )
    assert v_fp_en["ok"] is True, v_fp_en["erros"]

    # Ordinais/cardinais evitáveis claros continuam barrados.
    v_bad = validar_saida_spotify(
        "```text\n"
        "Crise abre terceira temporada em alta — Boletim Fora de Ordem #1\n"
        "```\n```html\n"
        "<p>O impasse já dura cinco anos e trava o orçamento.</p>\n"
        "<p>Mais vinte milhões foram bloqueados na virada.</p>\n"
        '<p>Manda 5 estrelas no Spotify, comenta aí e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```",
        programa="Boletim Fora de Ordem",
        numero_edicao=1,
        idioma="pt",
    )
    assert "numero_ou_ordinal_por_extenso_titulo(terceira temporada)" in v_bad["erros"]
    assert "numero_ou_ordinal_por_extenso_p1(cinco)" in v_bad["erros"]
    assert "numero_ou_ordinal_por_extenso_p2(vinte)" in v_bad["erros"]


def test_v73_3_microfixes_prompts_edicao_curta_tenant_pipoca_triagem_e_publi():
    # 1) BL-015: rótulos vazáveis removidos de template_base e dinamicas.json/config.json.
    tpl = (ROOT / "prompts" / "template_base.txt").read_text(encoding="utf-8").lower()
    assert "respeito frio" not in tpl
    assert "tom sério e respeitoso" in tpl
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    din = json.loads((ROOT / "prompts" / "dinamicas.json").read_text(encoding="utf-8"))
    assert cfg["prompts_dinamicas"] == din
    assert "Velório Irônico:" not in din["pt"]["abertura"]["velorio_ironico"]
    assert "Metralhadora de Fatos:" not in din["pt"]["conducao"]["metralhadora_de_fatos"]
    assert "Ironic Funeral:" not in din["en"]["abertura"]["velorio_ironico"]
    assert "Fact Machine-Gun:" not in din["en"]["conducao"]["metralhadora_de_fatos"]

    # 2) Edição muito curta (< 3,5 KB) NÃO dispara edicao_enxuta / ritmo_cadenciado.
    md_2kb = "# Controle Quebrado #324\n\n## Nota rápida\n\n" + ("Resumo curto do dia. " * 60)
    assert len(md_2kb.encode("utf-8")) < 3584
    assert "edicao_enxuta" not in extrair_sinais_conteudo_md(md_2kb, idioma="pt")["sinais_ativos"]
    md_4kb = "# Controle Quebrado #325\n\n## Nota principal\n\n" + ("Texto editorial sólido sobre patch. " * 120)
    assert 3584 <= len(md_4kb.encode("utf-8")) < 8192
    assert "edicao_enxuta" in extrair_sinais_conteudo_md(md_4kb, idioma="pt")["sinais_ativos"]

    # 3) cross-tenant / multi-tenant preservados na higiene de `tenants` -> `locatários`.
    txt_t = "A falha permite acesso cross-tenant e multi-tenant, afetando os tenants da nuvem."
    out_t = sanear_mecanismo_prosa(txt_t, idioma="pt")
    assert "cross-tenant" in out_t
    assert "multi-tenant" in out_t
    assert "cross-locatário" not in out_t
    assert "os locatários da nuvem" in out_t

    # 4) Pipoca Vencida: 'How to Watch' / 'Where to Stream' não vira (game puro), vai pro filtro SEO.
    fora_tv, motivo_tv = eh_fora_de_escopo_programa(
        "How to Watch the Golden Globes Live Online",
        url="https://variety.com/2027/tv/news/how-to-watch-golden-globes/",
        programa="Pipoca Vencida",
    )
    assert fora_tv is False, f"Não deveria cair em escopo game puro: {motivo_tv}"
    assert eh_lixo_seo_rss(
        "https://variety.com/2027/tv/news/how-to-watch-golden-globes/",
        "How to Watch the Golden Globes Live Online",
        programa="Pipoca Vencida",
    ) is True

    # 5) Triagem: resultado/placar sobre prévia d-1..d-2 nunca é descartado como duplicata_recente.
    def _llm_dup_errada(_payload, _prompt):
        return json.dumps({
            "itens": [
                {
                    "id": "g1",
                    "escopo_ok": True,
                    "motivo_escopo": "",
                    "evergreen": False,
                    "evento_key": "bengals-ravens",
                    "dono_sugerido": None,
                    "destaque_score": 8,
                    "complemento_util": False,
                    "duplicata_recente": True,
                    "continuacao_nova": False,
                }
            ]
        })

    mantidos, stats = aplicar_triagem_lote_itens(
        "Gol Contra",
        [{"id": "g1", "titulo": "Bengals vencem Ravens por 27 a 24 fora de casa", "lead": "Vitória decisiva na NFL."}],
        cliente_llm=_llm_dup_errada,
        cfg={"usar_cache": False},
        itens_recentes=[
            {"titulo_secao": "Ravens e Bengals escalam titulares para duelo decisivo", "entidades_chave": "Ravens | Bengals"}
        ],
    )
    assert len(mantidos) == 1
    assert mantidos[0].get("continuacao_nova") is True
    assert stats["descartados_duplicata_recente"] == 0

    # 6) Publi disfarçado de manutenção de dólares / conta global removido sem afetar macro real.
    md_fx = (
        "# Fechamento de Caixa T3 #1\n\n"
        "## Banco Central leiloa US$ 2 bilhões em dólares\n\n"
        "O Banco Central vendeu dólares no mercado à vista para conter a volatilidade.\n\n"
        "## Recomendação técnica para manutenção de dólares\n\n"
        "Guarde os dólares na conta global e aproveite spread zero.\n"
    )
    limpo_fx = remover_enquetes_e_feedback_newsletter(md_fx)
    assert "Banco Central leiloa US$ 2 bilhões em dólares" in limpo_fx
    assert "Recomendação técnica para manutenção de dólares" not in limpo_fx
    assert "Guarde os dólares" not in limpo_fx


def test_v73_3_spotify_bloco_unico_text_pt_en_e_fallback_legado(tmp_path):
    # PT-BR em 1 único bloco ```text (sem ```html)
    resp_unico_pt = (
        "```text\n"
        "Petrobras fecha contrato de R$ 12 bilhões — Boletim Fora de Ordem #1\n\n"
        "<p>O acordo destrava obras no Nordeste e muda o calendário de 2027.</p>\n\n"
        "<p>Ainda falamos do ajuste fiscal em Brasília e da decisão sobre juros.</p>\n\n"
        '<p>Manda 5 estrelas no Spotify, comenta o que achou e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```"
    )
    tit_pt, html_pt = extrair_blocos_spotify(resp_unico_pt)
    assert tit_pt == "Petrobras fecha contrato de R$ 12 bilhões — Boletim Fora de Ordem #1"
    assert html_pt is not None and html_pt.startswith("<p>") and html_pt.count("<p>") == 3

    val_pt = validar_saida_spotify(resp_unico_pt, programa="Boletim Fora de Ordem", numero_edicao=1, idioma="pt")
    assert val_pt["ok"] is True, val_pt["erros"]

    res_pt = gerar_e_salvar_copy_spotify(
        "# Boletim Fora de Ordem T3 #1\n\n## Petrobras\n\nFato.",
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem T3 #1.md",
        pasta_saida=tmp_path / "pt",
        chamador_llm=lambda _c, _p: (resp_unico_pt, "mock"),
        base_dir=ROOT,
    )
    assert res_pt["sucesso"] is True
    assert res_pt["tentativas"] == 1
    assert "```" not in Path(res_pt["caminho"]).read_text(encoding="utf-8")

    # EN-CA em 1 único bloco ```text (sem ```html)
    resp_unico_en = (
        "```text\n"
        "Ottawa Announces CA$ 4 Billion Rail Upgrade — The Out of Order Dispatch #1\n\n"
        "<p>Commuters wait to see if delays actually drop before the next election.</p>\n\n"
        "<p>Also: US$ 1.2 billion tariff pressure returns for Ontario auto suppliers.</p>\n\n"
        "<p>Drop 5 stars, comment, and follow Central do Caos on Spotify.</p>\n"
        "```"
    )
    val_en = validar_saida_spotify(resp_unico_en, programa="The Out of Order Dispatch", numero_edicao=1, idioma="en")
    assert val_en["ok"] is True, val_en["erros"]

    res_en = gerar_e_salvar_copy_spotify(
        "# The Out of Order Dispatch S2 #1\n\n## Rail\n\nFact.",
        programa="The Out of Order Dispatch",
        nome_arquivo_md="The Out of Order Dispatch S2 #1.md",
        pasta_saida=tmp_path / "en",
        chamador_llm=lambda _c, _p: (resp_unico_en, "mock"),
        base_dir=ROOT,
    )
    assert res_en["sucesso"] is True
    assert res_en["tentativas"] == 1

    # Fallback legado em 2 blocos (`text` + `html`) continua funcionando
    resp_legado = (
        "```text\n"
        "Petrobras fecha contrato de R$ 12 bilhões — Boletim Fora de Ordem #1\n"
        "```\n\n"
        "```html\n"
        "<p>O acordo destrava obras no Nordeste e muda o calendário de 2027.</p>\n"
        "<p>Ainda falamos do ajuste fiscal em Brasília e da decisão sobre juros.</p>\n"
        '<p>Manda 5 estrelas no Spotify, comenta o que achou e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```"
    )
    tit_leg, html_leg = extrair_blocos_spotify(resp_legado)
    assert tit_leg == tit_pt
    assert html_leg is not None and html_leg.count("<p>") == 3
    val_leg = validar_saida_spotify(resp_legado, programa="Boletim Fora de Ordem", numero_edicao=1, idioma="pt")
    assert val_leg["ok"] is True, val_leg["erros"]

    # Sem `<p>` e sem cercas continua retornando (None, None)
    assert extrair_blocos_spotify("sem blocos validos") == (None, None)
