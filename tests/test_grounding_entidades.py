import json
from types import SimpleNamespace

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
    assert "sobrevivia de **Weverton** (Grêmio), perdeu por 2 a 1." in novo_md
    # Estrutura, links e agenda preservados 100%
    assert "[resumo oficial](https://exemplo.com/palmeiras-gremio)" in novo_md
    assert "## Agenda do Dia" in novo_md
    assert "Barcelona x Manchester City" in novo_md
    assert len(info["injetados"]) == 2


def test_grounding_skip_quando_vinculo_explicito_ou_programa_desabilitado(monkeypatch):
    monkeypatch.delenv("DESATIVAR_GROUNDING_ENTIDADES", raising=False)

    md_explicito = (
        "# 8 de dezembro de 2026\n\n"
        "## Mercado da bola\n\n"
        "Danilo (Botafogo) negociou com o Santos enquanto Flaco López (Palmeiras) comemorava o título.\n"
    )
    assert extrair_entidades_ambiguas(md_explicito) == []

    chamou = False

    def consultor_proibido(*_args, **_kwargs):
        nonlocal chamou
        chamou = True
        return []

    out_exp, info_exp = enriquecer_vinculos_entidades_detalhado(
        md_explicito,
        programa="Gol Contra",
        consultor=consultor_proibido,
        ativo=True,
    )
    assert out_exp == md_explicito
    assert info_exp["acionado"] is False
    assert info_exp["motivo_skip"] == "nenhuma_entidade_ambigua"
    assert chamou is False

    # Outro programa não habilitado por padrão (ex.: Boletim Fora de Ordem) também dá skip
    md_outro = "# 8 de dezembro de 2026\n\n## Brasília\n\n**Weverton** apareceu na notícia.\n"
    out_prog, info_prog = enriquecer_vinculos_entidades_detalhado(
        md_outro,
        programa="Boletim Fora de Ordem",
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
    assert "gemini-flash-latest" in modelos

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
    assert "zagueiro Arthur Dias (Athletico), do Athletico" in out
    assert len(info["injetados"]) == 3
