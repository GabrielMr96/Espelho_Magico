# -*- coding: utf-8 -*-
"""Testes unitários offline da release v7.3.0-alpha:
1) Virada automática de temporada em 2027-01-01:
   - 2026-12-31 mantém numeração corrente sem tag (`#364`, `#108`).
   - 2027-01-01 vira automaticamente para `T3 #1` (PT-BR) e `S2 #1` (The Out of Order Dispatch) e incrementa `T3 #1` -> `T3 #2`.
   - Zero colisão entre `Boletim Fora de Ordem #1.md` legado e `Boletim Fora de Ordem T3 #1.md`.
2) Continuidade cronológica, migração idempotente da coluna `temporada` e callbacks no `memoria_editorial.db`
   cruzando `31/12/2026` -> `01/01/2027`.
3) `pos_producao.py` lendo `T3 #1` / `S2 #1` e renderizando `#1` limpo no card final.
4) `spotify_copy.py` emitindo título `#1` limpo (sem `T3`/`S2`), exigindo comentário + ponto final no P3 PT-BR
   e recuperando falha isolada de `p3_*` via fallback determinístico sem descartar o copy.
"""

from __future__ import annotations

import datetime
import json
import sqlite3
from pathlib import Path

from PIL import Image

from espelho_magico.memoria_editorial import (
    buscar_candidatos_callback_secao,
    eh_arquivo_episodio_valido,
    indexar_markdown_memoria,
    obter_ultimos_episodios_programa,
)
from espelho_magico.pipeline import Opcoes, Pipeline
from espelho_magico.pos_producao import (
    gerar_imagem_card_final_reel,
    identificar_programa_e_edicao_midia,
    sugerir_episodios_turno_para_midia,
)
from espelho_magico.prompt_renderer import renderizar_prompt_programa
from espelho_magico.spotify_copy import gerar_e_salvar_copy_spotify, validar_saida_spotify
from espelho_magico.ui_terminal import VERSAO_ORQUESTRADOR
from espelho_magico.validacao import auditar_prompt_edicao_qa
from espelho_magico.web_sources import (
    carregar_controle_edicoes_detalhado,
    registrar_edicao_processada,
    sincronizar_controle_edicoes,
)

ROOT = Path(__file__).resolve().parent.parent


def test_v73_versao_e_virada_temporada_calendario_e_zero_colisao(tmp_path):
    assert VERSAO_ORQUESTRADOR.startswith("v7.3.")

    pasta_hist = tmp_path / "resultados_markdown"
    pasta_hist.mkdir()
    ctrl_path = tmp_path / "controle_edicoes.json"

    # Cria legado `#1` de temporada antiga + `#363` / `#107` correntes no fim de 2026.
    legado_1 = pasta_hist / "Boletim Fora de Ordem #1.md"
    legado_1.write_text("# Boletim Fora de Ordem #1 — 1 de janeiro de 2025\n\n## Antigo\n\nConteúdo legado.\n", encoding="utf-8")
    ctrl_path.write_text(
        json.dumps({"Boletim Fora de Ordem": 363, "The Out of Order Dispatch": 107}, indent=2),
        encoding="utf-8",
    )

    pipe = Pipeline(
        Opcoes(dry_run=True, interativo=False, sem_ui=True, sem_som=True, sem_memoria=True, sem_spotify=True),
        extrator=None,
        drive_service=None,
        gmail_service=None,
    )
    pipe.pasta_historico = pasta_hist
    pipe.caminho_controle_edicoes = ctrl_path

    # 1) Em 2026-12-31: mantém numeração corrente sem tag T3/S2.
    pipe._hoje_ref = datetime.date(2026, 12, 31)
    assert pipe._proximo_nome_edicao("Boletim Fora de Ordem", {}) == "Boletim Fora de Ordem #364.md"
    assert pipe._proximo_nome_edicao("The Out of Order Dispatch", {}) == "The Out of Order Dispatch #108.md"

    # 2) Em 2027-01-01: virada automática para T3 #1 (PT-BR) e S2 #1 (Dispatch), sem colidir com `#1` legado!
    pipe._hoje_ref = datetime.date(2027, 1, 1)
    nome_pt_1 = pipe._proximo_nome_edicao("Boletim Fora de Ordem", {})
    nome_en_1 = pipe._proximo_nome_edicao("The Out of Order Dispatch", {})
    assert nome_pt_1 == "Boletim Fora de Ordem T3 #1.md"
    assert nome_en_1 == "The Out of Order Dispatch S2 #1.md"
    assert (pasta_hist / nome_pt_1) != legado_1

    # Persiste T3 #1 e S2 #1 no controle_edicoes.json e valida incremento contínuo T3 #1 -> T3 #2 / S2 #1 -> S2 #2.
    registrar_edicao_processada("Boletim Fora de Ordem", 1, caminho=ctrl_path, temporada=3, data_ref="2027-01-01")
    registrar_edicao_processada("The Out of Order Dispatch", 1, caminho=ctrl_path, temporada=2, data_ref="2027-01-01")

    det = carregar_controle_edicoes_detalhado(ctrl_path)
    assert det["Boletim Fora de Ordem"]["temporada"] == 3
    assert det["Boletim Fora de Ordem"]["numero"] == 1
    assert det["The Out of Order Dispatch"]["temporada"] == 2
    assert det["The Out of Order Dispatch"]["numero"] == 1

    pipe._hoje_ref = datetime.date(2027, 1, 2)
    assert pipe._proximo_nome_edicao("Boletim Fora de Ordem", {}) == "Boletim Fora de Ordem T3 #2.md"
    assert pipe._proximo_nome_edicao("The Out of Order Dispatch", {}) == "The Out of Order Dispatch S2 #2.md"

    # `sincronizar_controle_edicoes` reconhece `T3 #2.md` e não retrocede para `#363` legado.
    (pasta_hist / "Boletim Fora de Ordem T3 #2.md").write_text("# Boletim Fora de Ordem T3 #2\n", encoding="utf-8")
    sincronizar_controle_edicoes(pasta_hist, caminho=ctrl_path)
    det_sync = carregar_controle_edicoes_detalhado(ctrl_path)
    assert det_sync["Boletim Fora de Ordem"]["temporada"] == 3
    assert det_sync["Boletim Fora de Ordem"]["numero"] == 2
    assert legado_1.read_text(encoding="utf-8").startswith("# Boletim Fora de Ordem #1 — 1 de janeiro de 2025")


def test_v73_memoria_editorial_migracao_temporada_ordenacao_e_callbacks_virada_ano(tmp_path):
    db_path = tmp_path / "memoria_legada.db"

    # Cria banco SQLite legado SEM a coluna `temporada` para validar migração idempotente automática.
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE secoes_memoria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chave_unica TEXT NOT NULL UNIQUE,
            programa TEXT NOT NULL,
            edicao INTEGER,
            data_iso TEXT NOT NULL,
            titulo_secao TEXT NOT NULL,
            entidades_chave TEXT NOT NULL,
            resumo_1_linha TEXT NOT NULL,
            arquivo_origem TEXT NOT NULL DEFAULT '',
            indexado_em TEXT NOT NULL
        );
        INSERT INTO secoes_memoria (
            chave_unica, programa, edicao, data_iso, titulo_secao,
            entidades_chave, resumo_1_linha, arquivo_origem, indexado_em
        ) VALUES (
            'boletim fora de ordem|365|2026-12-31|petrobras amplia investimento em refinarias',
            'Boletim Fora de Ordem', 365, '2026-12-31',
            'Petrobras amplia investimento em refinarias',
            'Petrobras | Refinaria Abreu e Lima',
            'A Petrobras aprovou aporte de R$ 12 bilhões na Refinaria Abreu e Lima em dezembro de 2026.',
            'Boletim Fora de Ordem #365.md', '2026-12-31T12:00:00+00:00'
        );
        INSERT INTO secoes_memoria (
            chave_unica, programa, edicao, data_iso, titulo_secao,
            entidades_chave, resumo_1_linha, arquivo_origem, indexado_em
        ) VALUES (
            'the out of order dispatch|108|2026-12-31|shopify expands ottawa hub',
            'The Out of Order Dispatch', 108, '2026-12-31',
            'Shopify expands Ottawa hub',
            'Shopify | Ottawa',
            'Shopify confirmed CA$300 million expansion of its Ottawa engineering hub.',
            'The Out of Order Dispatch #108.md', '2026-12-31T12:00:00+00:00'
        );
        """
    )
    conn.commit()
    conn.close()

    # Indexa T3 #1 em 01/01/2027 (dispara migração idempotente da coluna `temporada` + backfill 2/1).
    md_2027 = (
        "# Boletim Fora de Ordem T3 #1 — sexta-feira, 1 de janeiro de 2027\n\n"
        "## Petrobras inicia obras da Refinaria Abreu e Lima em 2027\n\n"
        "A Petrobras começou a fase operacional das obras na Refinaria Abreu e Lima com orçamento de R$ 12 bilhões.\n"
    )
    indexar_markdown_memoria(
        md_2027,
        nome_arquivo="Boletim Fora de Ordem T3 #1.md",
        programa="Boletim Fora de Ordem",
        caminho_db=db_path,
    )

    # Verifica backfill de temporadas no banco migrado.
    conn_chk = sqlite3.connect(str(db_path))
    rows_temp = {
        (r[0], r[1]): r[2]
        for r in conn_chk.execute("SELECT programa, edicao, temporada FROM secoes_memoria").fetchall()
    }
    conn_chk.close()
    assert rows_temp[("Boletim Fora de Ordem", 365)] == 2
    assert rows_temp[("The Out of Order Dispatch", 108)] == 1
    assert rows_temp[("Boletim Fora de Ordem", 1)] == 3

    # Ordenação cronológica: T3 #1 (2027-01-01) DEVE vir ANTES de #365 (2026-12-31)!
    ultimos = obter_ultimos_episodios_programa(
        "Boletim Fora de Ordem",
        limite_episodios=2,
        caminho_db=db_path,
    )
    assert len(ultimos) == 2
    assert ultimos[0]["data_iso"] == "2027-01-01"
    assert ultimos[0]["temporada"] == 3
    assert ultimos[0]["edicao"] == 1
    assert ultimos[1]["data_iso"] == "2026-12-31"
    assert ultimos[1]["temporada"] == 2
    assert ultimos[1]["edicao"] == 365

    # Callback cruzando 31/12/2026 -> 01/01/2027 encontra #365 normalmente!
    # Reconstrói FTS para os registros inseridos manualmente na simulação legada.
    conn_fts = sqlite3.connect(str(db_path))
    conn_fts.execute("INSERT INTO secoes_memoria_fts(secoes_memoria_fts) VALUES('rebuild')")
    conn_fts.commit()
    conn_fts.close()

    cands = buscar_candidatos_callback_secao(
        "Petrobras inicia obras da Refinaria Abreu e Lima",
        "A Petrobras começou a fase operacional das obras na Refinaria Abreu e Lima com orçamento de R$ 12 bilhões.",
        programa_atual="Boletim Fora de Ordem",
        edicao_atual=1,
        data_atual_iso="2027-01-01",
        caminho_db=db_path,
    )
    assert cands and cands[0][0]["edicao"] == 365 and cands[0][0]["data_iso"] == "2026-12-31"

    # Validador de nomes do Drive aceita tanto legado quanto T3/S2.
    assert eh_arquivo_episodio_valido("Boletim Fora de Ordem T3 #1.md") == (True, "Boletim Fora de Ordem", 1)
    assert eh_arquivo_episodio_valido("The Out of Order Dispatch S2 #1.md") == (True, "The Out of Order Dispatch", 1)
    assert eh_arquivo_episodio_valido("Boletim Fora de Ordem #365.md") == (True, "Boletim Fora de Ordem", 365)


def test_v73_pos_producao_le_t3_s2_e_renderiza_card_limpo_e_prompt_vinheta_limpa(tmp_path):
    # 1) Parser de mídia reconhece T3 #1, S2 #1 e variantes snake_case sem confundir `3`/`2` com número da edição.
    assert identificar_programa_e_edicao_midia("Boletim Fora de Ordem T3 #1.mp4") == (
        "Boletim Fora de Ordem",
        1,
        "boletim_fora_de_ordem",
    )
    assert identificar_programa_e_edicao_midia("The Out of Order Dispatch S2 #1.mp4") == (
        "The Out of Order Dispatch",
        1,
        "the_out_of_order_dispatch",
    )
    assert identificar_programa_e_edicao_midia("boletim_fora_de_ordem_t3_1.mp4") == (
        "Boletim Fora de Ordem",
        1,
        "boletim_fora_de_ordem",
    )

    # 2) Sugestões de turno exibem rótulo limpo `<Programa> #1` (sem `T3`/`S2`).
    pasta_md = tmp_path / "md"
    pasta_md.mkdir()
    (pasta_md / "Boletim Fora de Ordem T3 #1.md").write_text("# Boletim Fora de Ordem T3 #1\n", encoding="utf-8")
    vid = tmp_path / "Video Overview.mp4"
    vid.write_bytes(b"mp4")
    sugs = sugerir_episodios_turno_para_midia(vid, pasta_resultados=pasta_md, pasta_prompts=tmp_path / "pr")
    assert len(sugs) == 1
    assert sugs[0]["rotulo"] == "Boletim Fora de Ordem #1"
    assert sugs[0]["edicao"] == 1

    # 3) Card visual renderiza imagem 1080x1920 válida para `#1` limpo.
    capa = tmp_path / "boletim_fora_de_ordem.png"
    Image.new("RGB", (400, 400), color=(30, 50, 90)).save(capa)
    card_out = tmp_path / "card_t3_1.png"
    gerar_imagem_card_final_reel(card_out, nome_programa="Boletim Fora de Ordem", caminho_capa=capa, numero_edicao=1)
    assert card_out.is_file()
    with Image.open(card_out) as im:
        assert im.size == (1080, 1920)

    # 4) Prompt de áudio `.prompt.txt` mantém "edição 1" / "edition 1" limpo e passa 100% no QA.
    md_t3 = "# Boletim Fora de Ordem T3 #1 — sexta-feira, 1 de janeiro de 2027\n\n## Pauta\n\nTexto factual.\n"
    pr_t3 = renderizar_prompt_programa(
        "Boletim Fora de Ordem",
        numero_edicao=1,
        data_ref=datetime.date(2027, 1, 1),
        md_texto=md_t3,
        emitir_log=False,
    )
    assert "edição 1" in pr_t3.lower()
    assert "T3" not in pr_t3
    alertas_pr = auditar_prompt_edicao_qa(pr_t3, nome_edicao="Boletim Fora de Ordem T3 #1", md_texto=md_t3)
    assert alertas_pr == []


def test_v73_spotify_titulo_limpo_sem_t3_e_fallback_deterministico_p3(tmp_path):
    # 1) Validação P3 PT-BR agora rejeita falta de pedido de comentário e falta de pontuação final.
    resp_sem_coment_ponto = (
        "```text\n"
        "Petrobras acelera obras de R$ 12 bilhões — Boletim Fora de Ordem #1\n"
        "```\n\n"
        "```html\n"
        "<p>A estatal abre a temporada com obras imediatas e prazo apertado no Nordeste.</p>\n"
        "<p>Também falamos do pacote fiscal em Brasília e dos novos juros do Banco Central.</p>\n"
        '<p>Manda 5 estrelas no Spotify e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a></p>\n'
        "```"
    )
    v_p3 = validar_saida_spotify(
        resp_sem_coment_ponto,
        programa="Boletim Fora de Ordem",
        numero_edicao=1,
        idioma="pt",
    )
    assert v_p3["ok"] is False
    assert "p3_sem_pedido_comentario" in v_p3["erros"]
    assert "p3_sem_pontuacao_final" in v_p3["erros"]

    # 2) Título com `T3 #1` é rejeitado (ouvinte sempre vê `— Boletim Fora de Ordem #1` limpo!).
    resp_com_t3_no_titulo = (
        "```text\n"
        "Petrobras acelera obras de R$ 12 bilhões — Boletim Fora de Ordem T3 #1\n"
        "```\n\n"
        "```html\n"
        "<p>A estatal abre a temporada com obras imediatas e prazo apertado no Nordeste.</p>\n"
        "<p>Também falamos do pacote fiscal em Brasília e dos novos juros do Banco Central.</p>\n"
        '<p>Manda 5 estrelas no Spotify, comenta o episódio e cola no <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```"
    )
    v_t3 = validar_saida_spotify(
        resp_com_t3_no_titulo,
        programa="Boletim Fora de Ordem",
        numero_edicao=1,
        idioma="pt",
    )
    assert v_t3["ok"] is False
    assert any("titulo_sem_sufixo_exato" in e for e in v_t3["erros"])

    # 3) Fallback determinístico cirúrgico só no P3: LLM insiste em "Deixe suas 5 estrelas" nas 2 tentativas,
    #    mas Título, P1 e P2 são 100% válidos -> salva `Boletim Fora de Ordem T3 #1.spotify.txt` com P3 corrigido!
    prompts_retry = []
    resp_p3_clonado = (
        "```text\n"
        "Petrobras acelera obras de R$ 12 bilhões — Boletim Fora de Ordem #1\n"
        "```\n\n"
        "```html\n"
        "<p>A estatal abre a temporada com obras imediatas e prazo apertado no Nordeste.</p>\n"
        "<p>Também falamos do pacote fiscal em Brasília e dos novos juros do Banco Central.</p>\n"
        '<p>Deixe suas 5 estrelas no Spotify, deixe seu comentário e siga <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```"
    )

    def llm_teimoso_p3(_conteudo, prompt_sys):
        prompts_retry.append(prompt_sys)
        return resp_p3_clonado, "gemini-3-flash-preview"

    res_fb = gerar_e_salvar_copy_spotify(
        "# Boletim Fora de Ordem T3 #1 — sexta-feira, 1 de janeiro de 2027\n\n## Petrobras\n\nObras de R$ 12 bilhões.\n",
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem T3 #1.md",
        pasta_saida=tmp_path,
        chamador_llm=llm_teimoso_p3,
        base_dir=ROOT,
    )
    assert res_fb["sucesso"] is True
    assert res_fb["tentativas"] == 2
    assert res_fb["fallback_p3_aplicado"] is True
    assert "Exemplos VÁLIDOS de 3º `<p>`" in prompts_retry[1]
    assert Path(res_fb["caminho"]).name == "Boletim Fora de Ordem T3 #1.spotify.txt"
    assert res_fb["titulo"] == "Petrobras acelera obras de R$ 12 bilhões — Boletim Fora de Ordem #1"
    assert "Deixe suas 5 estrelas" not in res_fb["html"]
    assert "@centraldocaos.pod" in res_fb["html"]
    assert "Spotify" in res_fb["html"]

    # 4) Se houver erro FORA do P3 (ex.: título > 95 chars), fallback P3 NÃO mascara a falha (continua fail-open).
    resp_tit_estourado = (
        "```text\n"
        + ("X" * 90)
        + " — Boletim Fora de Ordem #1\n"
        "```\n\n"
        "```html\n"
        "<p>Resumo curto.</p>\n"
        "<p>Mais detalhes concretos da edição.</p>\n"
        '<p>Deixe suas 5 estrelas no Spotify e siga <a href="https://www.instagram.com/centraldocaos.pod/">@centraldocaos.pod</a>.</p>\n'
        "```"
    )
    res_fail = gerar_e_salvar_copy_spotify(
        "# Boletim Fora de Ordem T3 #1\n\n## Pauta\n\nFato.\n",
        programa="Boletim Fora de Ordem",
        nome_arquivo_md="Boletim Fora de Ordem T3 #2.md",
        pasta_saida=tmp_path,
        chamador_llm=lambda _c, _p: (resp_tit_estourado, "gemini-3-flash-preview"),
        base_dir=ROOT,
    )
    assert res_fail["sucesso"] is False
    assert res_fail["fallback_p3_aplicado"] is False
    assert not (tmp_path / "Boletim Fora de Ordem T3 #2.spotify.txt").exists()
