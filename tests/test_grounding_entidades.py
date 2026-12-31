import json
import logging
from types import SimpleNamespace

from espelho_magico import config
from espelho_magico.grounding import (
    aplicar_vinculos_entidades,
    consultar_vinculos_gemini_search,
    enriquecer_vinculos_entidades_detalhado,
    extrair_entidades_ambiguas,
    parsear_resposta_grounding_json,
)


def test_grounding_injecao_deterministica_com_mock_preserva_numeros_e_links(monkeypatch):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)

    md = (
        "# 8 de dezembro de 2026\n\n"
        "## Penta do Palmeiras: muito além do placar\n\n"
        "- Aos 22', pênalti foi **convertido por Flaco López** no 2 a 0.\n"
        "Já o Grêmio, que sobrevivia de **Weverton**, perdeu por 2 a 1. "
        "Veja mais em [resumo oficial](https://exemplo.com/palmeiras-gremio).\n\n"
        "## Agenda do Dia\n\n"
        "- **17h00 — Champions League:** Barcelona x Manchester City (HBO Max)\n"
    )
    chamadas = []

    def mock_consultor(entidades, data_edicao="", idioma="pt", timeout=None):
        chamadas.append(([e["nome"] for e in entidades], data_edicao, idioma, timeout))
        return [
            {"nome": "Flaco López", "vinculo": "Palmeiras", "confianca": "alta"},
            {"nome": "Weverton", "vinculo": "Grêmio", "confianca": "alta"},
        ]

    novo_md, info = enriquecer_vinculos_entidades_detalhado(
        md,
        programa="Gol Contra",
        data_referencia="8 de dezembro de 2026",
        consultor=mock_consultor,
        ativo=True,
    )
    assert info["acionado"] is True
    assert len(chamadas) == 1
    assert "Flaco López" in chamadas[0][0]
    assert "Weverton" in chamadas[0][0]
    assert "**convertido por Flaco López** (Palmeiras) no 2 a 0." in novo_md
    # v7.3.1-alpha (BL-020): 'Grêmio' já está explícito na mesma frase — não injeta tag redundante.
    assert "sobrevivia de **Weverton**, perdeu por 2 a 1." in novo_md
    # Estrutura, links e agenda preservados 100%
    assert "[resumo oficial](https://exemplo.com/palmeiras-gremio)" in novo_md
    assert "## Agenda do Dia" in novo_md
    assert "Barcelona x Manchester City" in novo_md
    assert len(info["injetados"]) == 1


def test_grounding_skip_quando_vinculo_explicito_ou_programa_desabilitado(monkeypatch):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)

    # Sem nenhum nome próprio de atleta/técnico no texto -> skip
    md_sem_nomes = (
        "# 8 de dezembro de 2026\n\n"
        "## Regulamento\n\n"
        "O campeonato terá novo regulamento técnico na próxima temporada.\n"
    )
    assert extrair_entidades_ambiguas(md_sem_nomes) == []

    # Modo legado auditar_vinculos_existentes=False ainda pula nomes com `(Clube)`,
    # enquanto o modo padrão (zero-trust) extrai com `vinculo_atual` para auditoria
    md_explicito = (
        "# 8 de dezembro de 2026\n\n"
        "## Mercado da bola\n\n"
        "Danilo (Botafogo) negociou com o Santos enquanto Flaco López (Palmeiras) comemorava o título.\n"
    )
    assert extrair_entidades_ambiguas(md_explicito, auditar_vinculos_existentes=False) == []
    auditaveis = extrair_entidades_ambiguas(md_explicito)
    assert [c["nome"] for c in auditaveis] == ["Danilo", "Flaco López"]
    assert auditaveis[0]["vinculo_atual"] == "Botafogo"
    assert auditaveis[1]["vinculo_atual"] == "Palmeiras"

    chamou = False

    def consultor_proibido(*_args, **_kwargs):
        nonlocal chamou
        chamou = True
        return []

    out_exp, info_exp = enriquecer_vinculos_entidades_detalhado(
        md_sem_nomes,
        programa="Gol Contra",
        consultor=consultor_proibido,
        ativo=True,
    )
    assert out_exp == md_sem_nomes
    assert info_exp["acionado"] is False
    assert info_exp["motivo_skip"] == "nenhuma_entidade_ambigua"
    assert chamou is False

    # Outro programa não habilitado por padrão (ex.: Pipoca Vencida) também dá skip
    md_outro = "# 8 de dezembro de 2026\n\n## Estreias\n\n**Weverton** apareceu na notícia.\n"
    out_prog, info_prog = enriquecer_vinculos_entidades_detalhado(
        md_outro,
        programa="Pipoca Vencida",
        consultor=consultor_proibido,
        ativo=True,
    )
    assert out_prog == md_outro
    assert info_prog["acionado"] is False
    assert info_prog["motivo_skip"] == "programa_nao_habilitado"
    assert chamou is False


def test_grounding_ignora_confianca_baixa_e_media(monkeypatch):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)

    md = (
        "# 8 de dezembro de 2026\n\n"
        "## Final da Copa\n\n"
        "**Weverton** pegou um pênalti e **Wallace** descontou depois de **Vitor Roque** entrar.\n"
    )
    out, det = aplicar_vinculos_entidades(
        md,
        [
            {"nome": "Weverton", "vinculo": "Grêmio", "confianca": "alta"},
            {"nome": "Wallace", "vinculo": "Grêmio", "confianca": "media"},
            {"nome": "Vitor Roque", "vinculo": "Palmeiras", "confianca": "baixa"},
        ],
    )
    assert "**Weverton** (Grêmio)" in out
    assert "**Wallace** (Grêmio)" not in out
    assert "**Vitor Roque** (Palmeiras)" not in out
    assert det["injetados"] == ["Weverton -> (Grêmio)"]
    assert det["ignorados_confianca"] == ["Wallace (media)", "Vitor Roque (baixa)"]


def test_grounding_fail_open_em_erro_timeout_json_invalido_e_kill_switch(monkeypatch):
    md = "# 8 de dezembro de 2026\n\n## Clássico\n\n**Weverton** decidiu o jogo.\n"

    # 1) Kill-switch por env
    monkeypatch.setenv("DESATIVAR_GROUNDING_ENTIDADES", "1")
    out_ks, info_ks = enriquecer_vinculos_entidades_detalhado(
        md,
        programa="Gol Contra",
        consultor=lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Não devia consultar com kill-switch")),
        ativo=True,
    )
    assert out_ks == md
    assert info_ks["motivo_skip"] == "kill_switch_env"

    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)

    # 2) Exceção / Timeout no consultor devolve MD original intacto
    def mock_timeout(*_args, **_kwargs):
        raise TimeoutError("Gemini grounding timeout")

    out_err, info_err = enriquecer_vinculos_entidades_detalhado(
        md,
        programa="Gol Contra",
        consultor=mock_timeout,
        ativo=True,
    )
    assert out_err == md
    assert info_err["motivo_skip"].startswith("erro_fail_open:")

    # 3) JSON inválido / malformado não quebra
    assert parsear_resposta_grounding_json("texto sem json nenhum") == []
    assert parsear_resposta_grounding_json('{"entidades": "invalido"}') == []

    # 4) Sem API key retorna lista vazia sem exceção
    assert consultar_vinculos_gemini_search([{"nome": "Weverton", "trecho": ""}], api_keys=[]) == []


def test_grounding_consulta_gemini_search_mockada_e_parse_json():
    configs_recebidas = []

    class FakeModels:
        def generate_content(self, model, contents, config):
            configs_recebidas.append((model, contents, config))
            payload = {"entidades": [{"nome": "Weverton", "vinculo": "Grêmio", "confianca": "alta"}]}
            return SimpleNamespace(text="```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```")

    fake_client = SimpleNamespace(models=FakeModels())
    itens = consultar_vinculos_gemini_search(
        [{"nome": "Weverton", "trecho": "O goleiro Weverton salvou o Grêmio."}],
        data_edicao="8 de dezembro de 2026",
        api_keys=["chave-teste"],
        modelos=["gemini-3-flash-preview"],
        client_factory=lambda _k: fake_client,
        usar_google_search_nativo=True,
    )
    assert itens == [{"nome": "Weverton", "vinculo": "Grêmio", "confianca": "alta"}]
    assert len(configs_recebidas) == 1
    modelo_usado, _contents, cfg = configs_recebidas[0]
    assert modelo_usado == "gemini-3-flash-preview"
    assert cfg.tools and cfg.tools[0].google_search is not None


def test_grounding_extrai_e_injeta_meio_frase_fim_frase_e_camelcase(monkeypatch):
    from espelho_magico.grounding import _selecionar_modelos_grounding

    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    modelos = _selecionar_modelos_grounding()
    assert len(modelos) > 2
    assert "gemini-helium" in modelos
    assert "gemini-3-flash-preview" in modelos

    md = (
        "# 8 de dezembro de 2026\n\n"
        "## Final da Copa do Brasil\n\n"
        "Após mão na bola do zagueiro Wallace, Flaco López converteu pênalti e Jhon Arias marcou com assistência de Ramón Sosa.\n"
        "Contudo, Vitor Roque, que havia entrado pouco antes, foi expulso. No dia anterior, o meia Danilo, do Botafogo, recebeu sondagem na Vila Belmiro.\n"
        "O Newcastle fez proposta pelo zagueiro Arthur Dias, do Athletico. O São Paulo Futebol Clube foi denunciado. "
        "Nos Chargers, Mike McDaniel caiu. No Giro: Leonardo Jardim saiu e Cole Palmer viralizou.\n"
    )
    cands = extrair_entidades_ambiguas(md, max_entidades=25)
    nomes = [c["nome"] for c in cands]
    for esperado in ("Wallace", "Flaco López", "Ramón Sosa", "Vitor Roque", "Danilo", "Arthur Dias", "Mike McDaniel", "Leonardo Jardim", "Cole Palmer"):
        assert esperado in nomes, f"Faltou extrair {esperado} de {nomes}"
    assert "Vila Belmiro" not in nomes
    assert "São Paulo Futebol Clube" not in nomes

    def mock_consultor(entidades, data_edicao="", idioma="pt", timeout=None):
        return [
            {"nome": "Vitor Roque", "vinculo": "Palmeiras", "confianca": "alta"},
            {"nome": "Wallace", "vinculo": "Grêmio", "confianca": "alta"},
            {"nome": "Arthur Dias", "vinculo": "Athletico", "confianca": "alta"},
        ]

    out, info = enriquecer_vinculos_entidades_detalhado(md, programa="Gol Contra", consultor=mock_consultor, ativo=True)
    assert "zagueiro Wallace (Grêmio)" in out
    assert "Contudo, Vitor Roque (Palmeiras), que havia entrado" in out
    # v7.3.1-alpha (BL-020): 'do Athletico' já consta na mesma frase — não duplica '(Athletico)'.
    assert "zagueiro Arthur Dias, do Athletico." in out
    assert len(info["injetados"]) == 2


def test_grounding_zero_trust_sobrescreve_clube_errado_e_preserva_quando_igual_ou_baixa_confianca(monkeypatch, caplog):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    monkeypatch.setattr(config, "GROUNDING_PRESERVAR_VINCULO_TEXTO", False)
    caplog.set_level(logging.WARNING)

    md = (
        "# 8 de dezembro de 2026\n\n"
        "## Final da Copa\n\n"
        "Contudo, a reação foi freada pela expulsão de Vitor Roque (Grêmio) aos 38 minutos. "
        "Já **Flaco López** (Palmeiras) converteu e **Weverton** (Internacional) falhou.\n"
    )

    def mock_consultor(entidades, data_edicao="", idioma="pt", timeout=None):
        nomes = [e["nome"] for e in entidades]
        assert "Vitor Roque" in nomes
        assert "Flaco López" in nomes
        assert "Weverton" in nomes
        return [
            {"nome": "Vitor Roque", "vinculo": "Palmeiras", "confianca": "alta"},
            {"nome": "Flaco López", "vinculo": "Palmeiras", "confianca": "alta"},
            {"nome": "Weverton", "vinculo": "Grêmio", "confianca": "baixa"},
        ]

    out, info = enriquecer_vinculos_entidades_detalhado(
        md,
        programa="Gol Contra",
        consultor=mock_consultor,
        ativo=True,
    )
    assert "Vitor Roque (Palmeiras) aos 38 minutos." in out
    assert "Vitor Roque (Grêmio)" not in out
    assert "**Flaco López** (Palmeiras) converteu" in out
    assert "**Weverton** (Internacional) falhou." in out
    assert info["corrigidos"] == ["Vitor Roque: (Grêmio) -> (Palmeiras)"]
    assert info["confirmados_iguais"] == ["Flaco López (Palmeiras)"]
    assert info["ignorados_confianca"] == ["Weverton (baixa)"]
    assert info["ancora_topo_inserida"] is False
    assert "Vínculos confirmados" not in out
    assert "Vitor Roque (Palmeiras)" in info["ancoras_confirmadas"]
    assert len(info["alertas_causalidade"]) == 1
    assert info["alertas_causalidade"][0]["nome"] == "Vitor Roque"
    assert any("vinculo_corrigido_revisar_causalidade" in rec.message for rec in caplog.records)


def test_grounding_camada_rss_e_gemini_json_sem_google_search_tool():
    chamadas = []

    def fake_rss_fetcher(nome, _url, _timeout):
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<rss><channel>"
            f"<item><title>{nome} marca gol decisivo pelo Palmeiras hoje - ESPN</title></item>"
            "</channel></rss>"
        )
        return SimpleNamespace(status_code=200, text=xml)

    class FakeModels:
        def generate_content(self, model, contents, config):
            chamadas.append((model, contents[0], config))
            payload = {"entidades": [{"nome": "Vitor Roque", "vinculo": "Palmeiras", "confianca": "alta"}]}
            return SimpleNamespace(text=json.dumps(payload, ensure_ascii=False))

    itens, provedor = consultar_vinculos_gemini_search(
        [{"nome": "Vitor Roque", "trecho": "Vitor Roque entrou na etapa final.", "vinculo_atual": "Grêmio"}],
        data_edicao="8 de dezembro de 2026",
        api_keys=["chave-teste"],
        modelos=["gemini-3-flash-preview"],
        client_factory=lambda _k: SimpleNamespace(models=FakeModels()),
        rss_fetcher=fake_rss_fetcher,
        retornar_meta=True,
    )
    assert itens == [{"nome": "Vitor Roque", "vinculo": "Palmeiras", "confianca": "alta"}]
    assert provedor == "rss_gemini:gemini-3-flash-preview"
    assert len(chamadas) == 1
    _modelo, prompt_enviado, cfg = chamadas[0]
    assert "Manchetes recentes (Google News RSS)" in prompt_enviado
    assert "Vitor Roque marca gol decisivo pelo Palmeiras" in prompt_enviado
    assert not getattr(cfg, "tools", None)
    assert getattr(cfg, "response_mime_type", "") == "application/json"


def test_grounding_aborta_rapido_em_429_cota_e_loga_perplexity_401(monkeypatch, caplog):
    from espelho_magico import config
    from espelho_magico import grounding as g_mod

    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(config, "GEMINI_API_KEYS", ["k1", "k2"])
    monkeypatch.setattr(config, "GEMINI_MODELS", ["gemini-3-flash-preview", "gemini-2.5-flash", "gemini-flash-latest"])
    monkeypatch.setattr(config, "PERPLEXITY_API_KEY", "pplx-fake")
    monkeypatch.setattr(g_mod, "buscar_manchetes_google_news_rss", lambda *_a, **_kw: {"Wallace": []})

    tentativas = []

    class FakeModels429:
        def generate_content(self, model, contents, config):
            tentativas.append(model)
            raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota, limit: 0")

    monkeypatch.setattr(
        g_mod.genai,
        "Client",
        lambda **_kw: SimpleNamespace(models=FakeModels429()),
    )

    def fake_pplx_post(*_a, **_kw):
        return SimpleNamespace(
            status_code=401,
            text='{"error":{"message":"You exceeded your current quota","code":401}}',
        )

    monkeypatch.setattr(g_mod.requests, "post", fake_pplx_post)

    itens, provedor = consultar_vinculos_gemini_search(
        [{"nome": "Wallace", "trecho": "O zagueiro Wallace marcou."}],
        data_edicao="8 de dezembro de 2026",
        retornar_meta=True,
        usar_google_search_nativo=True,
        usar_fallback_perplexity=True,
    )
    assert itens == []
    assert provedor == ""
    # Abortou após o 1º modelo (2 chaves = 2 chamadas) em vez de tentar todos os modelos restantes
    assert len(tentativas) == 2
    assert any("abortado após 2 falhas de cota 429" in r.message for r in caplog.records)
    assert any("Grounding Perplexity retornou HTTP 401" in r.message for r in caplog.records)


def test_grounding_padrao_nao_chama_google_search_nem_perplexity_em_conta_gratuita(monkeypatch):
    from espelho_magico import config
    from espelho_magico import grounding as g_mod

    monkeypatch.setattr(config, "USAR_GOOGLE_SEARCH_NATIVO", False)
    monkeypatch.setattr(config, "USAR_FALLBACK_PERPLEXITY_GROUNDING", False)
    monkeypatch.setattr(config, "GEMINI_API_KEYS", ["k1", "k2"])
    monkeypatch.setattr(config, "PERPLEXITY_API_KEY", "pplx-fake")
    monkeypatch.setattr(g_mod, "buscar_manchetes_google_news_rss", lambda *_a, **_kw: {"Wallace": []})

    chamadas_proibidas = []

    class Proibido:
        def generate_content(self, model, contents, config):
            chamadas_proibidas.append(("gemini", model))
            return SimpleNamespace(text="{}")

    monkeypatch.setattr(g_mod.genai, "Client", lambda **_kw: SimpleNamespace(models=Proibido()))
    monkeypatch.setattr(
        g_mod.requests,
        "post",
        lambda *_a, **_kw: chamadas_proibidas.append(("perplexity", "post")),
    )

    itens, provedor = consultar_vinculos_gemini_search(
        [{"nome": "Wallace", "trecho": "O zagueiro Wallace marcou."}],
        data_edicao="8 de dezembro de 2026",
        retornar_meta=True,
    )
    assert itens == [] and provedor == ""
    assert chamadas_proibidas == []


def test_auditoria_qa_sinaliza_vinculo_corrigido_revisar_causalidade_e_ancora_topo(monkeypatch):
    from espelho_magico.validacao import auditar_markdown_qa

    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    monkeypatch.setattr(config, "GROUNDING_PRESERVAR_VINCULO_TEXTO", False)
    md = (
        "# 8 de dezembro de 2026\n\n"
        "## Vitória do Palmeiras\n\n"
        "Contudo, a reação foi freada pela expulsão de Vitor Roque (Grêmio).\n"
    )
    out, info = enriquecer_vinculos_entidades_detalhado(
        md,
        programa="Gol Contra",
        data_referencia="8 de dezembro de 2026",
        consultor=lambda *_a, **_kw: [{"nome": "Vitor Roque", "vinculo": "Palmeiras", "confianca": "alta"}],
        ativo=True,
    )
    qa = auditar_markdown_qa(out, nome="Gol Contra #217", alertas_grounding=info["alertas_causalidade"])
    codigos = [a["codigo"] for a in qa["alertas"]]
    assert "vinculo_corrigido_revisar_causalidade" in codigos
    assert "Vínculos confirmados" not in out
    assert "Vitor Roque (Palmeiras)" in info["ancoras_confirmadas"]


def test_grounding_perfis_politica_macro_e_corporativo_tech_com_zero_trust(monkeypatch):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)
    monkeypatch.setattr(config, "GROUNDING_PRESERVAR_VINCULO_TEXTO", False)

    # 1) Sem gatilho político/corporativo -> 0 chamadas LLM
    chamou = False

    def proibido(*_a, **_kw):
        nonlocal chamou
        chamou = True
        return []

    md_sem_gatilho_pol = "# 8 de dezembro de 2026\n\n## Economia\n\nO mercado acompanhou dados do IBGE com otimismo.\n"
    out_sem, info_sem = enriquecer_vinculos_entidades_detalhado(
        md_sem_gatilho_pol,
        programa="Boletim Fora de Ordem",
        consultor=proibido,
        ativo=True,
    )
    assert out_sem == md_sem_gatilho_pol
    assert info_sem["perfil"] == "politica_macro"
    assert info_sem["motivo_skip"] == "nenhuma_entidade_ambigua"
    assert chamou is False

    # 2) Perfil política_macro: extrai nomes ancorados em cargos e corrige cargo antigo
    md_pol = (
        "# 8 de dezembro de 2026\n\n"
        "## Política Monetária\n\n"
        "O ministro da Fazenda, Fernando Haddad (MDB), e o presidente do BC, Gabriel Galípolo, comentaram o orçamento.\n"
    )
    out_pol, info_pol = enriquecer_vinculos_entidades_detalhado(
        md_pol,
        programa="Boletim Fora de Ordem",
        data_referencia="8 de dezembro de 2026",
        consultor=lambda ents, **_kw: [
            {"nome": "Fernando Haddad", "vinculo": "Ministro da Fazenda", "confianca": "alta"},
            {"nome": "Gabriel Galípolo", "vinculo": "Presidente do BC", "confianca": "alta"},
        ],
        ativo=True,
    )
    assert info_pol["perfil"] == "politica_macro"
    assert "Fernando Haddad (Ministro da Fazenda)" in out_pol
    assert "Fernando Haddad (MDB)" not in out_pol
    assert "Gabriel Galípolo (Presidente do BC)" not in out_pol
    assert "Vínculos confirmados" not in out_pol
    assert "Fernando Haddad (Ministro da Fazenda)" in info_pol["ancoras_confirmadas"]
    assert "Gabriel Galípolo (Presidente do BC)" not in info_pol["ancoras_confirmadas"]
    assert "Gabriel Galípolo (Presidente do BC)" in info_pol["confirmados_iguais"]

    # 3) Perfil corporativo_tech: extrai nomes ancorados em CEO/fundador e corrige empresa errada
    md_corp = (
        "# 8 de dezembro de 2026\n\n"
        "## Mercado de IA\n\n"
        "O CEO da Anthropic, Dario Amodei (Google), anunciou parceria com a startup liderada por Sam Altman.\n"
    )
    out_corp, info_corp = enriquecer_vinculos_entidades_detalhado(
        md_corp,
        programa="Alucinação Sintética",
        data_referencia="8 de dezembro de 2026",
        consultor=lambda ents, **_kw: [
            {"nome": "Dario Amodei", "vinculo": "CEO da Anthropic", "confianca": "alta"},
            {"nome": "Sam Altman", "vinculo": "CEO da OpenAI", "confianca": "alta"},
        ],
        ativo=True,
    )
    assert info_corp["perfil"] == "corporativo_tech"
    assert "Dario Amodei (CEO da Anthropic)" in out_corp
    assert "Dario Amodei (Google)" not in out_corp
    assert "Sam Altman (CEO da OpenAI)" in out_corp
    assert "Vínculos confirmados" not in out_corp
    assert "Dario Amodei (CEO da Anthropic)" in info_corp["ancoras_confirmadas"]
    assert "Sam Altman (CEO da OpenAI)" in info_corp["ancoras_confirmadas"]


def test_v373_grounding_nao_quebra_hifen_nem_aninha_parenteses_e_qa_detecta_regressao(monkeypatch):
    from espelho_magico.grounding import inserir_ancora_vinculos_topo
    from espelho_magico.validacao import auditar_markdown_qa

    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)

    md_gol = (
        "# Gol Contra #218 — quarta-feira, 9 de dezembro de 2026\n\n"
        "## Mundial Intercontinental\n\n"
        "Se vencer ambos os confrontos, o Palmeiras disputará a grande final contra o Paris Saint-Germain (PSG).\n"
        "- **André Jardine (Orlando City):** O treinador está próximo de renovar com o clube norte-americano.\n"
        "- **Abel Ferreira:** técnico comentou a preparação em coletiva.\n"
    )

    cands = extrair_entidades_ambiguas(md_gol, perfil="esportes")
    nomes_cands = [c["nome"] for c in cands]
    assert "Paris Saint" not in nomes_cands
    assert "Germain" not in nomes_cands
    assert "Orlando City" not in nomes_cands
    assert "Copa Intercontinental" not in nomes_cands
    assert "André Jardine" in nomes_cands
    assert "Abel Ferreira" in nomes_cands

    # Mesmo que uma resposta mockada problemática tente injetar em fragmentos hifenizados ou em parênteses existentes
    out_inj, det = aplicar_vinculos_entidades(
        md_gol,
        [
            {"nome": "Paris Saint", "vinculo": "Paris Saint-Germain", "confianca": "alta"},
            {"nome": "Germain", "vinculo": "Paris Saint-Germain", "confianca": "alta"},
            {"nome": "André Jardine", "vinculo": "Orlando City", "confianca": "alta"},
            {"nome": "Orlando City", "vinculo": "MLS", "confianca": "alta"},
            {"nome": "Abel Ferreira", "vinculo": "Palmeiras", "confianca": "alta"},
        ],
    )
    assert "Paris Saint-Germain (PSG)" in out_inj
    assert "-Germain" in out_inj
    assert "Paris Saint (" not in out_inj
    assert "(Orlando City (MLS))" not in out_inj
    assert "André Jardine (Orlando City)" in out_inj
    assert "Abel Ferreira (Palmeiras)" in out_inj
    assert any("Paris Saint -> (Paris Saint-Germain)" in x for x in det["ignorados_vinculo_invalido"])
    assert any("Germain -> (Paris Saint-Germain)" in x for x in det["ignorados_vinculo_invalido"])

    out_anc = inserir_ancora_vinculos_topo(
        out_inj,
        [
            ("Paris Saint", "Paris Saint-Germain"),
            ("Germain", "Paris Saint-Germain"),
            ("Abel Ferreira", "Palmeiras"),
        ],
        data_referencia="9 de dezembro de 2026",
    )
    linha_topo = out_anc.splitlines()[2]
    assert "Paris Saint (" not in linha_topo
    assert "Germain (" not in linha_topo
    assert "Abel Ferreira (Palmeiras)" in linha_topo

    qa_ok = auditar_markdown_qa(out_anc, nome="Gol Contra #218")
    assert not any(a["codigo"] == "grounding_parentese_ou_hifen_quebrado" for a in qa_ok["alertas"])

    md_corrompido = (
        "# Gol Contra #218 — quarta-feira, 9 de dezembro de 2026\n\n"
        "## Mundial\n\n"
        "O rival é o Paris Saint (Paris Saint-Germain (Paris Saint-Germain))-Germain (PSG) "
        "e André Jardine (Orlando City (MLS)) negocia contrato.\n"
    )
    qa_bad = auditar_markdown_qa(md_corrompido, nome="Gol Contra #218")
    assert any(a["codigo"] == "grounding_parentese_ou_hifen_quebrado" for a in qa_bad["alertas"])


def test_v373_grounding_corporativo_bloqueia_commodities_indicadores_e_rotulos_genericos(monkeypatch):
    from espelho_magico.grounding import inserir_ancora_vinculos_topo

    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)

    md_fechamento = (
        "# Fechamento de Caixa #190 — quarta-feira, 9 de dezembro de 2026\n\n"
        "## Commodities e Indicadores\n\n"
        "No pregão de hoje, **Minério de Ferro** (Dalian) caiu 1,8% enquanto **Café Arábica** (NY) subiu 2,1%. "
        "Na macroeconomia, o mercado aguarda o **Crescimento do Setor de Serviços** (IBGE).\n\n"
        "## Fechamento de Mercado\n\n"
        "- **Minério de Ferro:** US\\$ 102,40/tonelada.\n"
        "- **Café Arábica:** alta de 2,1% em Nova York.\n\n"
        "## Agenda Econômica\n\n"
        "- **Crescimento do Setor de Serviços (IBGE):** divulgação às 9h00.\n"
    )

    chamou_llm = False

    def proibido(*_args, **_kwargs):
        nonlocal chamou_llm
        chamou_llm = True
        return []

    assert extrair_entidades_ambiguas(md_fechamento, perfil="corporativo_tech") == []
    out_zero, info_zero = enriquecer_vinculos_entidades_detalhado(
        md_fechamento,
        programa="Fechamento de Caixa",
        consultor=proibido,
        ativo=True,
    )
    assert out_zero == md_fechamento
    assert info_zero["acionado"] is False
    assert info_zero["motivo_skip"] == "nenhuma_entidade_ambigua"
    assert chamou_llm is False

    # Bloqueio em profundidade para rótulos genéricos de vínculo em aplicar_vinculos_entidades e âncora do topo
    md_com_exec = md_fechamento + "\n## Tecnologia\n\nA fabricante de semicondutores comandada por Jensen Huang anunciou novos chips.\n"
    out_bloq, det_bloq = aplicar_vinculos_entidades(
        md_com_exec,
        [
            {"nome": "Minério de Ferro", "vinculo": "Commodity", "confianca": "alta"},
            {"nome": "Café Arábica", "vinculo": "Commodity agrícola", "confianca": "alta"},
            {"nome": "Crescimento do Setor de Serviços", "vinculo": "Indicador econômico", "confianca": "alta"},
            {"nome": "Jensen Huang", "vinculo": "CEO da Nvidia", "confianca": "alta"},
        ],
    )
    assert "Minério de Ferro (Commodity)" not in out_bloq
    assert "Café Arábica (Commodity agrícola)" not in out_bloq
    assert "Crescimento do Setor de Serviços (Indicador econômico)" not in out_bloq
    assert "Jensen Huang (CEO da Nvidia)" in out_bloq
    assert len(det_bloq["ignorados_vinculo_invalido"]) == 3

    out_anc_bloq = inserir_ancora_vinculos_topo(
        out_bloq,
        [
            ("Minério de Ferro", "Commodity"),
            ("Café Arábica", "Commodity agrícola"),
            ("Crescimento do Setor de Serviços", "Indicador econômico"),
            ("Jensen Huang", "CEO da Nvidia"),
        ],
        data_referencia="9 de dezembro de 2026",
    )
    assert "Commodity" not in out_anc_bloq.splitlines()[2]
    assert "Indicador econômico" not in out_anc_bloq.splitlines()[2]
    assert "Jensen Huang (CEO da Nvidia)" in out_anc_bloq.splitlines()[2]

    # Confirma que o pipeline end-to-end em perfil corporativo_tech extrai e enriquece o executivo real sem commodities
    out_full, info_full = enriquecer_vinculos_entidades_detalhado(
        md_com_exec,
        programa="Fechamento de Caixa",
        data_referencia="9 de dezembro de 2026",
        consultor=lambda ents, **_kw: [{"nome": e["nome"], "vinculo": "CEO da Nvidia", "confianca": "alta"} for e in ents],
        ativo=True,
    )
    assert info_full["entidades_consultadas"] == ["Jensen Huang"]
    assert "Jensen Huang (CEO da Nvidia)" in out_full
    assert "Commodity" not in out_full
