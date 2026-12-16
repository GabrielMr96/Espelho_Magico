"""Testes offline de regressão para a blindagem v6.0 (fusão de eventos, higiene de títulos, tags, sanidade temporal e cargos)."""
from espelho_magico import consolidacao, grounding, validacao


def test_v60_higiene_titulo_gagueira_e_cabecalho_newsletter_vazado():
    md = (
        "# 16 de dezembro de 2026\n\n"
        "## Desdobramentos e desdobramentos de investigações no Supremo Tribunal Federal\n\n"
        "A Polícia Federal deflagrou nova fase da Operação Compliance Zero.\n\n"
        "## NIGHT #372\n\n"
        "A Lei Rouanet e a Lei do Audiovisual ficaram fora da redução de 20% nos benefícios fiscais.\n"
    )
    limpo = consolidacao.corrigir_titulos_gaguejados(md)
    assert "## Desdobramentos de investigações no Supremo Tribunal Federal" in limpo
    assert "Desdobramentos e desdobramentos" not in limpo

    tits = validacao.detectar_titulos_newsletter_vazados(limpo)
    assert tits == ["NIGHT #372"]

    qa = validacao.auditar_markdown_qa(limpo, nome="Boletim Fora de Ordem #351", idioma="pt", programa="Boletim Fora de Ordem")
    cods = {a["codigo"]: a["nivel"] for a in qa["alertas"]}
    assert cods.get("titulo_newsletter_vazado") == "erro"


def test_v60_remove_tag_entidade_vazada_na_prosa():
    md = (
        "# December 16, 2026\n\n"
        "## Refurbished Chips Enter Smartphone Supply Chain\n\n"
        "The memory crunch has driven up costs for various consumer tech products; for instance, "
        "the base price for Apple’s Mac mini (Product) reportedly grew 50% over the year.\n"
    )
    assert validacao.detectar_tags_entidade_vazadas(md) == ["(Product)"]
    qa = validacao.auditar_markdown_qa(md, nome="The Out of Order Dispatch #97", idioma="en", programa="The Out of Order Dispatch")
    cods = {a["codigo"]: a["nivel"] for a in qa["alertas"]}
    assert cods.get("tag_entidade_vazada") == "erro"

    limpo = consolidacao.sanitizar_markdown_final(md, consolidar=True, idioma="en")
    assert "(Product)" not in limpo
    assert "Apple’s Mac mini reportedly grew 50%" in limpo
    assert validacao.detectar_tags_entidade_vazadas(limpo) == []


def test_v60_alerta_temporal_futuro_para_data_passada():
    md_err = (
        "# Boletim Fora de Ordem #351 — quarta-feira, 16 de dezembro de 2026\n\n"
        "## Grupo Armani inicia processo de venda de participação acionária\n\n"
        "Giorgio Armani definiu em testamento que a empresa deverá ser vendida gradualmente após sua morte, "
        "prevista para quando tiver 91 anos, em setembro de 2025.\n"
    )
    achados = validacao.detectar_futuro_data_passada(md_err)
    assert len(achados) == 1
    assert "setembro de 2025" in achados[0]

    qa = validacao.auditar_markdown_qa(md_err, nome="Boletim Fora de Ordem #351", idioma="pt", programa="Boletim Fora de Ordem")
    cods = {a["codigo"]: a["nivel"] for a in qa["alertas"]}
    assert cods.get("futuro_para_data_passada") == "aviso"

    md_ok = (
        "# Boletim Fora de Ordem #351 — quarta-feira, 16 de dezembro de 2026\n\n"
        "## Redução da jornada de trabalho\n\n"
        "A transição para 40 horas semanais está prevista para dezembro de 2027, após sua morte ocorrida em setembro de 2025.\n"
    )
    assert validacao.detectar_futuro_data_passada(md_ok) == []


def test_v60_detecta_e_funde_secoes_duplicadas_mesmo_evento():
    md = (
        "# 16 de dezembro de 2026\n\n"
        "## O clube dos tarifados\n\n"
        "No encerramento da cúpula do G20 em Miami, Brasil, Canadá e México anunciaram uma parceria estratégica "
        "para tratar de comércio, minerais críticos, clima e combate ao crime organizado, em reação às tarifas de Donald Trump. "
        "Paralelamente ao bloco, Brasil e Canadá iniciarão negociações para um acordo comercial bilateral.\n\n"
        "## G20 de Miami encerra com declaração sem adesão do Brasil\n\n"
        "A cúpula do G20 em Miami foi encerrada sem assinatura do Brasil no texto final. Durante o evento em Miami, "
        "Brasil, Canadá e México formalizaram uma parceria multilateral para comércio, minerais críticos, clima e combate ao crime organizado, "
        "além de negociações para acordo comercial bilateral fora do Mercosul.\n\n"
        "## Nubank lança assistente para Pix\n\n"
        "O banco liberou integração pelo protocolo MCP para consulta de saldo e pagamento mediante senha.\n"
    )
    ev_dups = validacao.detectar_secoes_evento_duplicado(md)
    assert len(ev_dups) == 1

    fundido, info = consolidacao.consolidar_secoes_mesmo_assunto_detalhado(md)
    assert info["secoes_concatenadas"]
    assert validacao.detectar_secoes_evento_duplicado(fundido) == []
    assert "## Nubank lança assistente para Pix" in fundido


def test_v60_consistencia_cargo_ex_entre_programas_e_giro(tmp_path):
    cache_path = tmp_path / ".cache_grounding_v60.json"
    grounding.salvar_cache_grounding(
        {
            "politica_macro|pt|ibaneis rocha": {
                "nome": "Ibaneis Rocha",
                "vinculo": "Ex-Governador do Distrito Federal",
                "confianca": "alta",
                "ts": 9999999999.0,
            }
        },
        caminho=cache_path,
    )
    md_fechamento = (
        "# Fechamento de Caixa #195 — quarta-feira, 16 de dezembro de 2026\n\n"
        "## Giro Rápido\n\n"
        "### Política e Geopolítica\n\n"
        "- **Investigação Ibaneis:** A Polícia Federal aponta que o governador Ibaneis Rocha recebeu dinheiro em espécie.\n"
    )
    desat = grounding.encontrar_cargos_desatualizados_entidades(
        md_fechamento, caminho_cache=cache_path, usar_cache=True
    )
    assert len(desat) == 1
    assert "Ibaneis Rocha" in desat[0]

    limpo, corrs = grounding.normalizar_cargos_ex_entidades_detalhado(
        md_fechamento, caminho_cache=cache_path, usar_cache=True
    )
    assert len(corrs) == 1
    assert "o ex-governador Ibaneis Rocha" in limpo
    assert grounding.encontrar_cargos_desatualizados_entidades(limpo, caminho_cache=cache_path, usar_cache=True) == []
