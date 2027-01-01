# -*- coding: utf-8 -*-
"""Testes unitários offline da release v7.3.2-alpha (Prompts Context-Aware: Camadas 1 + 2 e trava completa de luto)."""

from __future__ import annotations

import datetime
import hashlib
import json
import random
from pathlib import Path

from espelho_magico.prompt_renderer import (
    _expandir_template_contexto_dia,
    _normalizar_chave_programa,
    calcular_feriados_moveis,
    carregar_dinamicas,
    carregar_historico_dinamicas,
    extrair_sinais_conteudo_md,
    renderizar_prompt_programa,
    resolver_contexto_dia_edicao,
    salvar_prompt_edicao,
    sortear_dinamicas_programa,
    validar_referencias_dinamicas,
    validar_todas_combinacoes_prompts,
)
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from scripts.check_budgets import executar_check_budgets

ROOT = Path(__file__).resolve().parent.parent


def test_v73_2_versao_referencias_limites_e_orcamento_global():
    assert VERSAO_ORQUESTRADOR.startswith("v7.3.")

    dados = carregar_dinamicas()
    assert validar_referencias_dinamicas(dados) == []

    cfg_cal = dados["contexto_calendario"]
    for perfil in ("pt_br", "en_ca"):
        bloco = cfg_cal[perfil]
        for k_sim in ("estreia_temporada_ano_novo", "estreia_temporada", "edicao_redonda"):
            linha = _expandir_template_contexto_dia(bloco[k_sim], temporada=10, ano=2027, edicao=1000)
            assert len(linha) <= 94 and len("\n" + linha) <= 95
            assert not linha.lower().startswith(("- clima:", "- vibe:"))
        for k_grp in ("fixos", "moveis", "dias_semana"):
            for txt in bloco[k_grp].values():
                linha = _expandir_template_contexto_dia(txt, temporada=10, ano=2027, edicao=1000)
                assert len(linha) <= 94 and len("\n" + linha) <= 95
                assert not linha.lower().startswith(("- clima:", "- vibe:"))

    res = validar_todas_combinacoes_prompts()
    assert len(res) == 10
    for prog, info in res.items():
        assert info["max_expandido_com_quiz_e_contexto"] <= 4500, (
            f"{prog} excedeu 4500 chars com quiz + contexto: {info['max_expandido_com_quiz_e_contexto']}"
        )

    cod, linhas = executar_check_budgets(ROOT)
    assert cod == 0, "\n".join(linhas)


def test_v73_2_estreia_temporada_2027_01_01_e_marco_redondo(tmp_path):
    assert _normalizar_chave_programa("Gol Contra T3 #1.md") == "gol contra"
    assert _normalizar_chave_programa("The Out of Order Dispatch S2 #1.md") == "the out of order dispatch"

    hist = tmp_path / "historico_dinamicas.json"
    # PT-BR: 01/01/2027 + T3 #1 (funde estreia + Ano-Novo).
    arq_pt, txt_pt = salvar_prompt_edicao(
        "Boletim Fora de Ordem",
        tmp_path / "prompts",
        "Boletim Fora de Ordem T3 #1.md",
        caminho_historico_dinamicas=hist,
        persistir_dinamicas=True,
        data_ref=datetime.date(2027, 1, 1),
        md_texto="# Boletim Fora de Ordem #1 — 1 de janeiro de 2027\n\n## Economia em 2027\n\nO mercado abriu estável.\n",
        rng=random.Random(1),
    )
    assert arq_pt and arq_pt.exists()
    assert "Estreia da 3ª temporada e Ano-Novo" in txt_pt
    assert "Clima:" not in txt_pt
    assert len(txt_pt) <= 4500
    assert txt_pt.index("ABERTURA") < txt_pt.index("Estreia da 3ª temporada e Ano-Novo") < txt_pt.index("CONDUÇÃO")

    # EN-CA: 01/01/2027 + S2 #1 (funde Season 2 premiere + New Year's Day).
    arq_en, txt_en = salvar_prompt_edicao(
        "The Out of Order Dispatch",
        tmp_path / "prompts",
        "The Out of Order Dispatch S2 #1.md",
        caminho_historico_dinamicas=hist,
        persistir_dinamicas=True,
        data_ref=datetime.date(2027, 1, 1),
        md_texto="# The Out of Order Dispatch #1 — January 1, 2027\n\n## Markets Open\n\nTrading begins flat.\n",
        rng=random.Random(2),
    )
    assert arq_en and arq_en.exists()
    assert "Season 2 premiere and New Year's Day" in txt_en
    assert "Vibe:" not in txt_en
    assert len(txt_en) <= 4500
    assert txt_en.index("COLD OPEN") < txt_en.index("Season 2 premiere and New Year's Day") < txt_en.index("FLOW")

    # Estreia fora de 01/01 (ex.: 05/01/2027).
    linha_est, meta_est = resolver_contexto_dia_edicao(
        "Ata de Reunião",
        idioma="pt",
        data_ref=datetime.date(2027, 1, 5),
        numero_edicao=1,
        temporada=3,
    )
    assert meta_est["tipo"] == "estreia_temporada"
    assert "Estreia da 3ª temporada em 2027" in linha_est

    # Edição redonda (#200) em quarta-feira comum.
    linha_ed, meta_ed = resolver_contexto_dia_edicao(
        "Boletim Fora de Ordem",
        idioma="pt",
        data_ref=datetime.date(2027, 3, 10),
        numero_edicao=200,
        temporada=3,
    )
    assert meta_ed["tipo"] == "edicao_redonda"
    assert "edição #200" in linha_ed


def test_v73_2_isolamento_calendario_pt_br_vs_en_ca_e_moveis():
    # Páscoa 2027 = 28/03 -> Carnaval = 08/02 e 09/02; Sexta-Feira Santa = 26/03.
    mov_pt_2027 = calcular_feriados_moveis(2027, "pt_br")
    assert mov_pt_2027["2027-02-08"] == "carnaval"
    assert mov_pt_2027["2027-02-09"] == "carnaval"
    assert mov_pt_2027["2027-03-26"] == "sexta_santa"
    assert mov_pt_2027["2027-03-28"] == "pascoa"
    assert mov_pt_2027["2027-11-26"] == "black_friday"

    mov_en_2027 = calcular_feriados_moveis(2027, "en_ca")
    assert mov_en_2027["2027-05-24"] == "victoria_day"
    assert mov_en_2027["2027-09-06"] == "labour_day"
    assert mov_en_2027["2027-10-11"] == "canadian_thanksgiving"
    assert mov_en_2027["2027-11-25"] == "us_thanksgiving"
    assert mov_en_2027["2027-11-26"] == "black_friday"

    # Datas exclusivas EN-CA nunca vazam para PT-BR.
    for dt_en in (
        datetime.date(2027, 7, 1),    # Canada Day (quinta)
        datetime.date(2027, 12, 26),  # Boxing Day (domingo)
        datetime.date(2027, 11, 11),  # Remembrance Day (quinta)
        datetime.date(2027, 10, 11),  # Canadian Thanksgiving (segunda — sem clima se cooldown=2)
        datetime.date(2027, 5, 24),   # Victoria Day
        datetime.date(2027, 11, 25),  # US Thanksgiving (quinta)
    ):
        ln_en, meta_en = resolver_contexto_dia_edicao(
            "The Out of Order Dispatch", idioma="en", data_ref=dt_en, numero_edicao=17, temporada=2
        )
        assert ln_en != "" and meta_en["tipo"] in ("feriado_fixo", "feriado_movel"), dt_en
        if dt_en == datetime.date(2027, 11, 11):
            assert "respectful and sober" in ln_en.lower()

        ln_pt, meta_pt = resolver_contexto_dia_edicao(
            "Boletim Fora de Ordem",
            idioma="pt",
            data_ref=dt_en,
            numero_edicao=17,
            temporada=3,
            historico_prog={"historico_clima_dia": [True]},
        )
        assert ln_pt == "" and meta_pt["tipo"] is None, f"Vazamento EN->PT em {dt_en}: {ln_pt}"

    # Datas exclusivas PT-BR nunca vazam para EN-CA.
    for dt_pt in (
        datetime.date(2027, 2, 9),   # Carnaval terça
        datetime.date(2027, 3, 26),  # Sexta-Feira Santa
        datetime.date(2027, 3, 28),  # Páscoa domingo
        datetime.date(2027, 5, 1),   # 1º de Maio sábado
    ):
        ln_pt, meta_pt = resolver_contexto_dia_edicao(
            "Boletim Fora de Ordem", idioma="pt", data_ref=dt_pt, numero_edicao=17, temporada=3
        )
        assert ln_pt != "" and meta_pt["tipo"] in ("feriado_fixo", "feriado_movel"), dt_pt
        if dt_pt == datetime.date(2027, 3, 26):
            assert "sóbrio" in ln_pt.lower()

        ln_en, meta_en = resolver_contexto_dia_edicao(
            "The Out of Order Dispatch",
            idioma="en",
            data_ref=dt_pt,
            numero_edicao=17,
            temporada=2,
            historico_prog={"historico_clima_dia": [True]},
        )
        assert ln_en == "" and meta_en["tipo"] is None, f"Vazamento PT->EN em {dt_pt}: {ln_en}"


def test_v73_2_clima_dia_semana_probabilidade_e_cooldown(tmp_path):
    # Terça, quarta, quinta e domingo nunca geram clima de dia da semana.
    for dt_comum in (
        datetime.date(2027, 3, 9),   # terça
        datetime.date(2027, 3, 10),  # quarta
        datetime.date(2027, 3, 11),  # quinta
        datetime.date(2027, 3, 14),  # domingo
    ):
        ln, meta = resolver_contexto_dia_edicao(
            "Boletim Fora de Ordem", idioma="pt", data_ref=dt_comum, numero_edicao=19, temporada=3
        )
        assert ln == "" and meta["tipo"] is None

    # Localiza uma segunda/sexta/sábado comum em 2027 cujo hash determinístico fique < 0.30.
    dt_hit = None
    d_cur = datetime.date(2027, 3, 1)
    for _ in range(90):
        if d_cur.weekday() in (0, 4, 5):
            dig = hashlib.sha256(f"boletim fora de ordem:{d_cur.isoformat()}:clima_dia".encode("utf-8")).hexdigest()
            u = int(dig[:8], 16) / 0xFFFFFFFF
            ln_t, meta_t = resolver_contexto_dia_edicao(
                "Boletim Fora de Ordem", idioma="pt", data_ref=d_cur, numero_edicao=19, temporada=3
            )
            if u < 0.30 and meta_t["tipo"] == "clima_dia_semana":
                dt_hit = d_cur
                break
        d_cur += datetime.timedelta(days=1)
    assert dt_hit is not None

    hist = tmp_path / "hist_clima.json"
    _, _, ln_1, meta_1 = sortear_dinamicas_programa(
        "Boletim Fora de Ordem",
        idioma="pt",
        caminho_historico=hist,
        persistir=True,
        data_ref=dt_hit,
        numero_edicao=19,
        temporada=3,
        rng=random.Random(10),
        retornar_contexto=True,
    )
    assert meta_1["tipo"] == "clima_dia_semana" and meta_1["usou_clima_dia"] is True and ln_1

    # Re-render no MESMO dia continua idempotente (ignora marca própria de hoje).
    _, _, ln_re, meta_re = sortear_dinamicas_programa(
        "Boletim Fora de Ordem",
        idioma="pt",
        caminho_historico=hist,
        persistir=True,
        data_ref=dt_hit,
        numero_edicao=19,
        temporada=3,
        rng=random.Random(10),
        retornar_contexto=True,
    )
    assert meta_re["tipo"] == "clima_dia_semana" and ln_re == ln_1

    # Próximos 2 episódios do mesmo programa devem respeitar o cooldown = 2 episódios.
    _, _, ln_2, meta_2 = sortear_dinamicas_programa(
        "Boletim Fora de Ordem",
        idioma="pt",
        caminho_historico=hist,
        persistir=True,
        data_ref=dt_hit,
        numero_edicao=20,
        temporada=3,
        rng=random.Random(11),
        retornar_contexto=True,
    )
    # Simula episódio seguinte (outra data != dt_hit com hash < 0.30).
    hist_dados = carregar_historico_dinamicas(hist)
    hist_dados["boletim fora de ordem"]["data_dia"] = (dt_hit - datetime.timedelta(days=1)).isoformat()
    hist_dados["boletim fora de Ordem".lower()]["historico_clima_dia"] = [True]
    hist.write_text(json.dumps(hist_dados, ensure_ascii=False, indent=2), encoding="utf-8")

    _, _, ln_cool, meta_cool = sortear_dinamicas_programa(
        "Boletim Fora de Ordem",
        idioma="pt",
        caminho_historico=hist,
        persistir=True,
        data_ref=dt_hit,
        numero_edicao=20,
        temporada=3,
        rng=random.Random(12),
        retornar_contexto=True,
    )
    assert ln_cool == "" and meta_cool["usou_clima_dia"] is False
    assert ln_2 == ln_1 and meta_2["tipo"] == "clima_dia_semana"


def test_v73_2_luto_fura_anticolisao_forca_fecho_bloqueia_saideira_e_suprime_contexto(tmp_path):
    hist = tmp_path / "hist_luto.json"
    # Simula que OUTRO programa PT-BR já usou `fecho_seco_sem_vilao` hoje e o próprio Boletim também
    # tem `fecho_seco_sem_vilao` + todas as saideiras seguras no histórico recente.
    hist.write_text(
        json.dumps(
            {
                "gol contra": {
                    "programa": "Gol Contra",
                    "idioma": "pt",
                    "data_dia": "2027-01-01",
                    "fecho": "fecho_seco_sem_vilao",
                    "abertura": "manchete_seca",
                    "saideira": "salva_ou_queima",
                    "atualizado_em": "2027-01-01T08:00:00",
                },
                "boletim fora de ordem": {
                    "programa": "Boletim Fora de Ordem",
                    "idioma": "pt",
                    "data_dia": "2026-12-31",
                    "fecho": "fecho_seco_sem_vilao",
                    "historico_slots": {
                        "fecho": ["fecho_seco_sem_vilao", "fecho_seco_sem_vilao", "fecho_seco_sem_vilao"],
                        "saideira": ["salva_ou_queima", "resumo_frase_toxica", "pergunta_bomba_spotify"],
                    },
                    "atualizado_em": "2026-12-31T08:00:00",
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    md_luto_pt = "# Boletim Fora de Ordem #1 — 1 de janeiro de 2027\n\n## Acidente grave deixa duas mortes na rodovia\n\nAutoridades confirmaram o óbito das vítimas.\n"
    prompt_pt, ids_pt = renderizar_prompt_programa(
        "Boletim Fora de Ordem",
        caminho_historico_dinamicas=hist,
        persistir_dinamicas=True,
        numero_edicao=1,
        temporada=3,
        data_ref=datetime.date(2027, 1, 1),
        md_texto=md_luto_pt,
        retornar_metadados=True,
        rng=random.Random(7),
    )
    assert ids_pt["fecho"] == "fecho_seco_sem_vilao"
    assert ids_pt["saideira"] not in {"trofeu_cara_de_pau", "dilema_impossivel"}
    assert ids_pt["abertura"] not in {"velorio_ironico", "fofoca_de_firma", "gancho_choque", "choque_de_numeros"}
    assert "Ano-Novo" not in prompt_pt and "Estreia da 3ª temporada" not in prompt_pt

    # EN-CA: mesmo comportamento rigoroso sem cruzar com histórico PT-BR.
    md_luto_en = "# The Out of Order Dispatch #1 — January 1, 2027\n\n## Fatal crash leaves three deaths\n\nOfficials confirmed the fatalities.\n"
    prompt_en, ids_en = renderizar_prompt_programa(
        "The Out of Order Dispatch",
        caminho_historico_dinamicas=hist,
        persistir_dinamicas=True,
        numero_edicao=1,
        temporada=2,
        data_ref=datetime.date(2027, 1, 1),
        md_texto=md_luto_en,
        retornar_metadados=True,
        rng=random.Random(9),
    )
    assert ids_en["fecho"] == "fecho_seco_sem_vilao"
    assert ids_en["saideira"] not in {"trofeu_cara_de_pau", "dilema_impossivel"}
    assert ids_en["abertura"] not in {"velorio_ironico", "fofoca_de_firma", "gancho_choque", "choque_de_numeros"}
    assert "New Year's Day" not in prompt_en and "Season 2 premiere" not in prompt_en


def test_v73_2_camada2_sinais_ignora_blocos_estruturais_e_aplica_pesos_suaves(tmp_path):
    # Blocos estruturais (RESULTADOS RECENTES, Agenda, Fechamento de Mercado) não devem inflar sinais editoriais.
    md_estrutural = (
        "# Gol Contra #10 — 10 de janeiro de 2027\n\n"
        "## RESULTADOS RECENTES\n\n"
        "Multa, fraude, processo, vazamento e escândalo e lançamento de trailer.\n\n"
        "## Agenda Esportiva\n\n"
        "Retrospectiva completa e balanço de 2026 com recorde de US$ 10 bilhões.\n\n"
        "## Fechamento de Mercado\n\n"
        "Ibovespa dispara com juros e dólar em queda recorde de 5%.\n\n"
        "## Palmeiras se reapresenta no CT\n\n"
        + ("O elenco iniciou os trabalhos físicos na manhã de segunda-feira com foco no torneio. " * 45)
        + "\n"
    )
    sinais_est = extrair_sinais_conteudo_md(md_estrutural, idioma="pt")
    assert sinais_est["n_h2_editoriais"] == 1
    assert "escandalo_ou_desculpa" not in sinais_est["sinais_ativos"]
    assert "retrospectiva" not in sinais_est["sinais_ativos"]
    assert "choque_numerico_bolso" not in sinais_est["sinais_ativos"]
    assert "edicao_enxuta" in sinais_est["sinais_ativos"]

    # Escândalo + choque numérico + edição densa.
    md_esc = (
        "# Boletim Fora de Ordem #51 — 10 de janeiro de 2027\n\n"
        "## Banco leva multa recorde de R$ 2 bilhões por fraude\n\n"
        "A empresa divulgou nota oficial após investigação federal sobre vazamento de dados.\n\n"
        "## Segundo processo atinge diretoria\n\n"
        "O Ministério Público abriu nova investigação contra executivos.\n"
    )
    sinais_esc = extrair_sinais_conteudo_md(md_esc, idioma="pt")
    assert "escandalo_ou_desculpa" in sinais_esc["sinais_ativos"]
    assert "choque_numerico_bolso" in sinais_esc["sinais_ativos"]

    # Estatística: sobre 300 sorteios com o mesmo histórico limpo, `escandalo_ou_desculpa`
    # deve elevar a frequência de `trofeu_cara_de_pau` na `saideira` sem jamais quebrar o histórico.
    hist = tmp_path / "hist_pesos.json"
    rng_esc = random.Random(2027)
    rng_neutro = random.Random(2027)
    md_neutro = "# Boletim Fora de Ordem #51 — 10 de janeiro de 2027\n\n## Município reforma praça central\n\nObras seguem até junho.\n"
    hits_esc = 0
    hits_neutro = 0
    for _ in range(300):
        ids_e, _ = sortear_dinamicas_programa(
            "Boletim Fora de Ordem",
            idioma="pt",
            caminho_historico=hist,
            persistir=False,
            md_texto=md_esc,
            rng=rng_esc,
        )
        ids_n, _ = sortear_dinamicas_programa(
            "Boletim Fora de Ordem",
            idioma="pt",
            caminho_historico=hist,
            persistir=False,
            md_texto=md_neutro,
            rng=rng_neutro,
        )
        if ids_e["saideira"] == "trofeu_cara_de_pau":
            hits_esc += 1
        if ids_n["saideira"] == "trofeu_cara_de_pau":
            hits_neutro += 1
    assert hits_esc > hits_neutro + 20, f"Peso não surtiu efeito esperado: esc={hits_esc} vs neutro={hits_neutro}"
