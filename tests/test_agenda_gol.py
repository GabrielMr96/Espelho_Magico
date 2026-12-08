import datetime
import json
from types import SimpleNamespace

from espelho_magico.agenda_gol import (
    carregar_agenda_anterior,
    consultar_resultados_agenda_web,
    cruzar_agenda_com_espn,
    extrair_agenda_do_markdown,
    extrair_data_markdown,
    mesclar_resultados_no_bloco_espn,
    resolver_resultados_agenda_anterior_detalhado,
    salvar_agenda_por_data,
)


def test_extrair_agenda_multiplos_esportes_e_horarios():
    md = (
        "# Gol Contra #217 — terça-feira, 8 de dezembro de 2026\n\n"
        "## Agenda do Dia\n\n"
        "- **17h00 — Champions League:** Barcelona x Manchester City (SBT, TNT e HBO Max)\n"
        "- **17h00 — Champions League:** Aston Villa x PSG (YouTube da TNT Sports e HBO Max)\n"
        "- **17h00 — Mundial de Clubes de Vôlei Feminino:** Sesi Bauru x Al Ahly (SporTV 2 e ge TV)\n"
        "- **20h00 — NBB:** Osasco x União Corinthians (ESPN 2)\n"
        "- **21h00 — Copinha Feminina (semifinal):** Ferroviária x Flamengo (CazéTV e TV Brasil)\n"
        "- **21h00 — NBA Cup (semifinal):** Boston Celtics x Atlanta Hawks (Prime Video)\n\n"
        "### Liga Extra\n\n"
        "- 19:30: Cruzeiro vs Atlético-MG (Premiere)\n"
    )
    assert extrair_data_markdown(md) == datetime.date(2026, 12, 8)
    jogos = extrair_agenda_do_markdown(md)
    assert len(jogos) == 7
    assert jogos[0] == {
        "horario": "17h00",
        "competicao": "Champions League",
        "mandante": "Barcelona",
        "visitante": "Manchester City",
    }
    assert jogos[1]["visitante"] == "PSG"
    assert jogos[2]["competicao"] == "Mundial de Clubes de Vôlei Feminino"
    assert jogos[3] == {
        "horario": "20h00",
        "competicao": "NBB",
        "mandante": "Osasco",
        "visitante": "União Corinthians",
    }
    assert jogos[4]["competicao"] == "Copinha Feminina (semifinal)"
    assert jogos[4]["mandante"] == "Ferroviária" and jogos[4]["visitante"] == "Flamengo"
    assert jogos[5]["competicao"] == "NBA Cup (semifinal)"
    assert jogos[6] == {
        "horario": "19:30",
        "competicao": "Liga Extra",
        "mandante": "Cruzeiro",
        "visitante": "Atlético-MG",
    }


def test_persistencia_agenda_indexada_por_data_retencao_7_dias_e_reexecucao(tmp_path):
    caminho = tmp_path / "controle_agenda_gol_contra.json"
    jogo_antigo = [{"horario": "19h00", "competicao": "Brasileirão", "mandante": "Bahia", "visitante": "Vasco"}]
    jogo_sexta = [{"horario": "20h00", "competicao": "NBB", "mandante": "Franca", "visitante": "Flamengo"}]
    jogo_terca = [{"horario": "17h00", "competicao": "Champions League", "mandante": "Barcelona", "visitante": "Man City"}]

    assert salvar_agenda_por_data(
        datetime.date(2026, 11, 25),
        jogo_antigo,
        caminho=caminho,
        retencao_dias=7,
        hoje_ref=datetime.date(2026, 12, 8),
    ) is True
    assert salvar_agenda_por_data(
        datetime.date(2026, 12, 5),
        jogo_sexta,
        caminho=caminho,
        retencao_dias=7,
        hoje_ref=datetime.date(2026, 12, 8),
    ) is True
    assert salvar_agenda_por_data(
        datetime.date(2026, 12, 8),
        jogo_terca,
        caminho=caminho,
        retencao_dias=7,
        hoje_ref=datetime.date(2026, 12, 8),
    ) is True

    # Reexecução do mesmo dia (08/12) preserva intacta a agenda anterior (05/12) e poda > 7 dias (25/11)
    assert salvar_agenda_por_data(
        datetime.date(2026, 12, 8),
        jogo_terca,
        caminho=caminho,
        retencao_dias=7,
        hoje_ref=datetime.date(2026, 12, 8),
    ) is True
    salvo = json.loads(caminho.read_text(encoding="utf-8"))
    assert "2026-11-25" not in salvo
    assert salvo["2026-12-05"] == jogo_sexta
    assert salvo["2026-12-08"] == jogo_terca

    # Dia 09/12 busca 08/12 (anterior ao dia atual); dia 08/12 busca 05/12 na janela de 3 dias
    dt_09, ag_09 = carregar_agenda_anterior(datetime.date(2026, 12, 9), caminho=caminho, max_dias_atras=3)
    assert dt_09 == datetime.date(2026, 12, 8)
    assert ag_09 == jogo_terca

    dt_08, ag_08 = carregar_agenda_anterior(datetime.date(2026, 12, 8), caminho=caminho, max_dias_atras=3)
    assert dt_08 == datetime.date(2026, 12, 5)
    assert ag_08 == jogo_sexta

    # Fora da janela (14/12 vs 08/12 = 6 dias > 3) retorna vazio
    dt_vazio, ag_vazio = carregar_agenda_anterior(datetime.date(2026, 12, 14), caminho=caminho, max_dias_atras=3)
    assert dt_vazio is None and ag_vazio == []


def test_cruzamento_espn_deduplica_com_aliases():
    agenda = [
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Barcelona", "visitante": "Manchester City"},
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Aston Villa", "visitante": "PSG"},
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Bayern de Munique", "visitante": "Slavia Praga"},
        {"horario": "20h00", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"},
    ]
    espn_md = (
        "## RESULTADOS RECENTES (08/12/2026)\n\n"
        "### UEFA Champions League\n"
        "- Barcelona 2 x 1 Man City\n"
        "- Aston Villa 1 x 3 Paris Saint-Germain\n"
        "- Bayern Munich 4 x 0 Slavia Prague\n"
    )
    cobertos, lacunas = cruzar_agenda_com_espn(agenda, espn_md)
    assert len(cobertos) == 3
    assert len(lacunas) == 1
    assert lacunas[0]["mandante"] == "Osasco"

    # Mesclar os 3 já cobertos nunca duplica no Markdown
    mesclado = mesclar_resultados_no_bloco_espn(
        espn_md,
        [{"competicao": "Champions League", "mandante": "Barcelona", "visitante": "Manchester City", "placar": "2 x 1"}],
        datetime.date(2026, 12, 8),
    )
    assert mesclado.count("Barcelona 2 x 1 Man City") == 1
    assert "Manchester City" not in mesclado


def test_busca_web_mockada_aceita_apenas_encerrado_alta_e_respeita_teto_e_prioridade(tmp_path, monkeypatch):
    monkeypatch.delenv("DESATIVAR_RESULTADOS_AGENDA", raising=False)
    caminho = tmp_path / "controle_agenda.json"

    agenda = [
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Napoli", "visitante": "Club Brugge"},
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Barcelona", "visitante": "Man City"},
        {"horario": "18h30", "competicao": "Superliga Feminina", "mandante": "Mackenzie", "visitante": "Pinheiros"},
        {"horario": "20h00", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"},
        {"horario": "21h00", "competicao": "NBA Cup (semifinal)", "mandante": "Boston Celtics", "visitante": "Atlanta Hawks"},
        {"horario": "21h30", "competicao": "Torneio Regional", "mandante": "Time A", "visitante": "Time B"},
        {"horario": "22h00", "competicao": "Copinha Feminina (semifinal)", "mandante": "Ferroviária", "visitante": "Flamengo"},
    ]
    salvar_agenda_por_data(datetime.date(2026, 12, 8), agenda, caminho=caminho, hoje_ref=datetime.date(2026, 12, 9))

    espn_md = (
        "## RESULTADOS RECENTES (08/12/2026)\n\n"
        "### UEFA Champions League\n"
        "- Barcelona 2 x 1 Manchester City\n"
    )

    def mock_consultor(lacunas, data_agenda=None, timeout=None):
        assert all(j["mandante"] != "Barcelona" for j in lacunas)  # Já veio da ESPN!
        return [
            {"mandante": "Napoli", "visitante": "Club Brugge", "placar": "3 x 0", "status": "encerrado", "confianca": "alta"},
            {"mandante": "Mackenzie", "visitante": "Pinheiros", "placar": "2 x 1", "status": "em_andamento", "confianca": "alta"},
            {"mandante": "Osasco", "visitante": "União Corinthians", "placar": "88 x 80", "status": "encerrado", "confianca": "media"},
            {"mandante": "Boston Celtics", "visitante": "Atlanta Hawks", "placar": "118-110", "status": "encerrado", "confianca": "alta"},
            {"mandante": "Ferroviária", "visitante": "Flamengo", "placar": "2 x 0", "status": "encerrado", "confianca": "alta"},
            {"mandante": "Time A", "visitante": "Time B", "placar": "1 x 1", "status": "encerrado", "confianca": "alta"},
            {"mandante": "Real Madrid", "visitante": "Getafe", "placar": "5 x 0", "status": "encerrado", "confianca": "alta"},  # nao solicitado!
        ]

    # Teto = 3 -> prioriza Champions League (prio 0), Copinha (semifinal, prio 1), NBA Cup (semifinal, prio 1), deixando Torneio Regional (prio 3) fora
    out_md, info = resolver_resultados_agenda_anterior_detalhado(
        espn_md,
        data_atual=datetime.date(2026, 12, 9),
        caminho_agenda=caminho,
        consultor=mock_consultor,
        max_complementares=3,
    )
    assert info["acionado"] is True
    assert info["cobertos_espn"] == 1
    assert len(info["injetados"]) == 3
    assert "Napoli 3 x 0 Club Brugge" in out_md
    assert "Ferroviária 2 x 0 Flamengo" in out_md
    assert "Boston Celtics 118 x 110 Atlanta Hawks" in out_md
    assert "### NBA Cup (semifinal)" in out_md
    assert "Mackenzie" not in out_md  # em_andamento rejeitado
    assert "Osasco" not in out_md  # confianca media rejeitada
    assert "Time A" not in out_md  # acima do teto
    assert "Real Madrid" not in out_md  # alucinacao nao solicitada rejeitada


def test_agenda_resultados_fail_open_erro_timeout_kill_switch_e_gemini_mock(tmp_path, monkeypatch):
    caminho = tmp_path / "controle_agenda.json"
    agenda = [{"horario": "20h00", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"}]
    salvar_agenda_por_data(datetime.date(2026, 12, 8), agenda, caminho=caminho, hoje_ref=datetime.date(2026, 12, 9))
    espn_base = "## RESULTADOS RECENTES (08/12/2026)\n\n### Brasileiro Serie A\n- Flamengo 2 x 0 Vasco\n"

    # 1) Kill-switch DESATIVAR_RESULTADOS_AGENDA=1
    monkeypatch.setenv("DESATIVAR_RESULTADOS_AGENDA", "1")
    out_ks, info_ks = resolver_resultados_agenda_anterior_detalhado(
        espn_base,
        data_atual=datetime.date(2026, 12, 9),
        caminho_agenda=caminho,
        consultor=lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Não deveria consultar")),
    )
    assert out_ks == espn_base
    assert info_ks["motivo_skip"] == "kill_switch_env"

    monkeypatch.delenv("DESATIVAR_RESULTADOS_AGENDA", raising=False)

    # 2) Timeout / Exceção devolve espn_base intacto (fail-open)
    out_err, info_err = resolver_resultados_agenda_anterior_detalhado(
        espn_base,
        data_atual=datetime.date(2026, 12, 9),
        caminho_agenda=caminho,
        consultor=lambda *_a, **_kw: (_ for _ in ()).throw(TimeoutError("Search timeout")),
    )
    assert out_err == espn_base
    assert info_err["motivo_skip"].startswith("erro_fail_open:")

    # 3) Chamada Gemini GoogleSearch mockada + parse JSON com cercas + falha sem API key
    chamadas = []

    class FakeModels:
        def generate_content(self, model, contents, config):
            chamadas.append((model, contents, config))
            payload = {
                "resultados": [
                    {
                        "mandante": "Osasco",
                        "visitante": "União Corinthians",
                        "placar": "84 x 79",
                        "status": "encerrado",
                        "confianca": "alta",
                    }
                ]
            }
            return SimpleNamespace(text="```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```")

    itens = consultar_resultados_agenda_web(
        agenda,
        datetime.date(2026, 12, 8),
        api_keys=["chave-fake"],
        modelos=["gemini-3-flash-preview"],
        client_factory=lambda _k: SimpleNamespace(models=FakeModels()),
    )
    assert len(itens) == 1 and itens[0]["placar"] == "84 x 79"
    assert chamadas[0][2].tools and chamadas[0][2].tools[0].google_search is not None
    assert consultar_resultados_agenda_web(agenda, datetime.date(2026, 12, 8), api_keys=[]) == []


def test_extrair_agenda_formato_subsecoes_h3_e_inline_lado_a_lado():
    md = (
        "# Gol Contra #217 — terça-feira, 8 de dezembro de 2026\n\n"
        "## Agenda do Dia\n\n"
        "### Champions League\n"
        "- **17h00:** Barcelona x Manchester City\n"
        "- **17h00:** Aston Villa x PSG\n\n"
        "### Vôlei\n"
        "- **17h00:** Mundial de Clubes Feminino: Sesi Bauru x Al Ahly\n"
        "- **18h30:** Superliga Feminina: Mackenzie x Pinheiros\n\n"
        "- **20h00 — NBB:** Osasco x União Corinthians (ESPN 2)\n"
        "- **21h00:** NBA Cup (semifinal) — Boston Celtics x Atlanta Hawks\n"
    )
    jogos = extrair_agenda_do_markdown(md)
    assert jogos == [
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Barcelona", "visitante": "Manchester City"},
        {"horario": "17h00", "competicao": "Champions League", "mandante": "Aston Villa", "visitante": "PSG"},
        {"horario": "17h00", "competicao": "Mundial de Clubes Feminino", "mandante": "Sesi Bauru", "visitante": "Al Ahly"},
        {"horario": "18h30", "competicao": "Superliga Feminina", "mandante": "Mackenzie", "visitante": "Pinheiros"},
        {"horario": "20h00", "competicao": "NBB", "mandante": "Osasco", "visitante": "União Corinthians"},
        {"horario": "21h00", "competicao": "NBA Cup (semifinal)", "mandante": "Boston Celtics", "visitante": "Atlanta Hawks"},
    ]
