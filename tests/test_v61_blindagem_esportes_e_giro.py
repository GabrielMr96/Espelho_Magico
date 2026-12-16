import json

from espelho_magico.consolidacao import (
    _secoes_compartilham_mesmo_evento,
    deduplicar_giros_contra_manchetes,
    encontrar_secoes_enquete_vazadas,
    promover_subsecoes_desconexas,
    remover_secoes_enquete_audiencia,
    sanitizar_markdown_final,
)
from espelho_magico.grounding import (
    aplicar_vinculos_entidades,
    enriquecer_vinculos_entidades_detalhado,
    validar_coerencia_contextual_vinculo,
)
from espelho_magico.validacao import auditar_markdown_qa


def test_grounding_descarta_homonimo_por_conflito_contextual_e_nao_grava_cache(tmp_path, monkeypatch):
    """Luis Henrique (Flamengo) deve ser barrado quando a seção fala de técnico no PSG."""
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    md = (
        "# Gol Contra #224 — 16/12/2026\n\n"
        "## PSG projeta final da Copa Intercontinental\n\n"
        "O técnico Luis Henrique concedeu entrevista antes da decisão pelo PSG e destacou a "
        "intensidade da equipe francesa no torneio intercontinental.\n"
    )

    coer_err, motivo, hint = validar_coerencia_contextual_vinculo(
        md,
        "Luis Henrique",
        "Flamengo",
        papel_item="jogador",
    )
    assert not coer_err
    assert "Flamengo" in motivo or "conflito" in motivo.lower()
    assert hint.get("funcao") == "tecnico"
    assert "paris saint germain" in (hint.get("clubes") or [])

    coer_ok, _, _ = validar_coerencia_contextual_vinculo(
        md,
        "Luis Henrique",
        "PSG",
        papel_item="tecnico",
    )
    assert coer_ok

    md_apl, det = aplicar_vinculos_entidades(
        md,
        [{"nome": "Luis Henrique", "vinculo": "Flamengo", "papel": "jogador", "confianca": "alta"}],
    )
    assert "Luis Henrique (Flamengo)" not in md_apl
    assert "Vínculos confirmados" not in md_apl
    assert any("Luis Henrique (Flamengo)" in x for x in det["ignorados_conflito_contextual"])

    cache_path = tmp_path / "grounding_cache.json"
    chamadas = []

    def _consultor_mock(cands, **kwargs):
        chamadas.append(cands)
        if len(chamadas) == 1:
            return [
                {
                    "nome": "Luis Henrique",
                    "vinculo": "Flamengo",
                    "papel": "jogador",
                    "confianca": "alta",
                }
            ]
        # Segunda chamada é a desambiguação guiada pelo contexto explícito (técnico + PSG)
        assert any(
            any(k in str(c.get("query_desambiguacao", "")).lower() for k in ("paris saint germain", "psg"))
            for c in cands
        )
        return [
            {
                "nome": "Luis Henrique",
                "vinculo": "PSG",
                "papel": "tecnico",
                "confianca": "alta",
            }
        ]

    md_out, info = enriquecer_vinculos_entidades_detalhado(
        md,
        programa="Gol Contra",
        idioma="pt",
        data_referencia="16/12/2026",
        consultor=_consultor_mock,
        programas_habilitados={"Gol Contra"},
        ativo=True,
        caminho_cache=cache_path,
        usar_cache=True,
    )
    assert len(chamadas) == 2
    assert "Flamengo" not in md_out
    assert "Luis Henrique (PSG)" in md_out
    assert info["injetados"] == ["Luis Henrique -> (PSG)"]
    if cache_path.exists():
        dados_cache = json.loads(cache_path.read_text(encoding="utf-8"))
        for reg in (dados_cache.get("entidades") or dados_cache).values():
            if isinstance(reg, dict):
                assert reg.get("vinculo") != "Flamengo"


def test_enquete_inteira_removida_e_pesquisa_real_preservada():
    """Seção `## Enquete: ...` é acusada pelo QA e removida; Datafolha permanece intacto."""
    md = (
        "# Gol Contra #224 — 16/12/2026\n\n"
        "## Enquete: O maior fracasso da Seleção Brasileira\n\n"
        "Em votação popular aberta aos leitores, **87% dos torcedores** elegeram o 7 a 1 "
        "como o pior resultado da história da Seleção em Copas.\n\n"
        "## Pesquisa aponta impacto do calendário nos clubes brasileiros\n\n"
        "Segundo pesquisa Datafolha divulgada nesta terça-feira, 54% dos brasileiros acompanham "
        "o Brasileirão com regularidade durante a temporada.\n"
    )

    achados = encontrar_secoes_enquete_vazadas(md)
    assert any("Enquete" in item for item in achados)

    qa = auditar_markdown_qa(md, programa="Gol Contra")
    codigos_erro = [a["codigo"] for a in qa["alertas"] if a["nivel"] == "erro"]
    assert "secao_enquete_vazada" in codigos_erro

    limpo = remover_secoes_enquete_audiencia(md)
    assert "Enquete: O maior fracasso" not in limpo
    assert "87% dos torcedores" not in limpo
    assert "Pesquisa aponta impacto do calendário" in limpo
    assert "Datafolha" in limpo
    assert "54% dos brasileiros" in limpo


def test_promove_subsecoes_desconexas_para_h2_preservando_estruturais_e_irmas():
    """Subseções `###` desconexas sob outra pauta sobem para `##` sem afetar Resultados/Giro."""
    md = (
        "# Gol Contra #224 — 16/12/2026\n\n"
        "## RESULTADOS RECENTES\n\n"
        "### Copa Libertadores\n\n"
        "- Palmeiras 2 x 1 Peñarol — resultado registrado no banco.\n\n"
        "## Mudanças no regulamento do Campeonato Brasileiro para 2027\n\n"
        "A CBF apresentou o novo limite de jogadores inscritos na competição nacional.\n\n"
        "### Limite de inscritos no Brasileirão 2027\n\n"
        "Cada clube poderá registrar até 45 atletas na competição principal do regulamento.\n\n"
        "### Flamengo prioriza preparação física no Ninho do Urubu\n\n"
        "O elenco rubro-negro iniciou testes físicos visando a estreia no Campeonato Carioca.\n\n"
        "### Ex-atacante de Corinthians e Santos anuncia aposentadoria\n\n"
        "Aos 37 anos, o centroavante encerrou a carreira após passagem pelo interior paulista.\n\n"
        "### Fabrício Bruno projeta decisão da Copa do Brasil pelo Cruzeiro\n\n"
        "O zagueiro ressaltou o foco defensivo da equipe mineira para o jogo de volta.\n\n"
        "### Palmeiras define novo técnico do sub-20\n\n"
        "A diretoria alviverde oficializou a promoção interna na Academia de Futebol.\n\n"
        "## Giro Rápido\n\n"
        "### Futebol Europeu\n\n"
        "- **Arsenal:** Mikel Arteta renovou contrato por mais três temporadas em Londres.\n"
    )

    promovido = promover_subsecoes_desconexas(md)
    assert "### Copa Libertadores" in promovido
    assert "### Futebol Europeu" in promovido
    assert "### Limite de inscritos no Brasileirão 2027" in promovido
    assert "## Flamengo prioriza preparação física no Ninho do Urubu" in promovido
    assert "## Ex-atacante de Corinthians e Santos anuncia aposentadoria" in promovido
    assert "## Fabrício Bruno projeta decisão da Copa do Brasil pelo Cruzeiro" in promovido
    assert "## Palmeiras define novo técnico do sub-20" in promovido

    # Clubes distintos em notícias diferentes não devem disparar fusão de mesmo evento
    corpo_fla = "O elenco rubro-negro iniciou testes físicos no Ninho do Urubu para o Carioca."
    corpo_cru = "Fabrício Bruno ressaltou o foco defensivo do Cruzeiro para a Copa do Brasil."
    comp, _, _ = _secoes_compartilham_mesmo_evento(
        "Flamengo prioriza preparação física no Ninho do Urubu",
        "Fabrício Bruno projeta decisão da Copa do Brasil pelo Cruzeiro",
        {"Flamengo", "Ninho do Urubu"},
        {"Fabrício Bruno", "Cruzeiro", "Copa do Brasil"},
        corpo_fla,
        corpo_cru,
    )
    assert not comp


def test_poda_giro_nao_remove_por_nome_de_clube_isolado_mas_poda_mesmo_evento():
    """Barcelona/Corinthians em pautas distintas ficam no Giro; assunto idêntico (Cédric) é podado."""
    md = (
        "# Gol Contra #224 — 16/12/2026\n\n"
        "## Gabriel Jesus relembra adaptação e títulos no Barcelona\n\n"
        "Em entrevista na Espanha, o atacante falou sobre sua passagem pelo futebol catalão.\n\n"
        "## Corinthians vence Flamengo no NBB com 28 pontos de Lucas Cauê\n\n"
        "No basquete nacional, o time paulista dominou o terceiro quarto no Ginásio Wlamir Marques.\n\n"
        "## Cédric Soares desabafa sobre afastamento e rotina em Cotia no São Paulo\n\n"
        "O lateral português afirmou que continua treinando separado no CT de Cotia e aguarda definição.\n\n"
        "## Giro Rápido\n\n"
        "- **Barcelona:** Hansi Flick confirmou que Raphinha retorna ao time titular na Liga dos Campeões.\n"
        "- **Corinthians:** Seedorf revela negociação frustrada para atuar pelo clube em 2012.\n"
        "- **São Paulo:** Cédric Soares desabafou sobre estar afastado e treinando em Cotia.\n"
    )

    dedup = deduplicar_giros_contra_manchetes(md)
    assert "Hansi Flick" in dedup
    assert "Seedorf revela negociação frustrada" in dedup
    assert "Cédric Soares desabafou sobre estar afastado" not in dedup

    # Integração completa via sanitizar_markdown_final
    san = sanitizar_markdown_final(md, consolidar=True, idioma="pt")
    assert "Hansi Flick" in san
    assert "Seedorf revela negociação frustrada" in san
    assert "Cédric Soares desabafou sobre estar afastado" not in san
