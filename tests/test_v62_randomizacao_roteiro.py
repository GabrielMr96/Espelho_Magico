import random
import re

from espelho_magico.prompt_renderer import (
    CHAVES_DINAMICAS,
    carregar_dinamicas,
    carregar_historico_dinamicas,
    listar_combinacoes_dinamicas,
    renderizar_prompt_programa,
    renderizar_todos_programas,
    salvar_prompt_edicao,
    sortear_dinamicas_programa,
    validar_todas_combinacoes_prompts,
)


def test_v62_todos_10_programas_renderizam_sem_chaves_e_abaixo_teto():
    """Todos os 10 programas (9 PT + 1 EN) devem renderizar 1.500 combos sem `{...}` e <= 4.500 chars."""
    assert CHAVES_DINAMICAS == (
        "DINAMICA_ABERTURA",
        "ATRITO_DINAMICA",
        "DINAMICA_CONDUCAO",
        "ASSINATURA",
        "DINAMICA_SAIDEIRA",
    )

    combos_pt = listar_combinacoes_dinamicas("pt")
    combos_en = listar_combinacoes_dinamicas("en")
    assert len(combos_pt) >= 1500
    assert len(combos_en) >= 1500

    resumo = validar_todas_combinacoes_prompts()
    assert len(resumo) == 10
    for prog, stats in resumo.items():
        assert stats["combos"] >= 1000, f"{prog} combos inesperados: {stats['combos']}"
        assert stats["max"] <= 4500, f"{prog} excedeu 4500 chars: {stats['max']}"
        assert stats["max_expandido"] <= 4500, f"{prog} expandido excedeu 4500 chars: {stats['max_expandido']}"
        assert "{" not in stats["pior_prompt"] and "}" not in stats["pior_prompt"]
        assert not re.search(r"\{[^{}]*\}", stats["pior_prompt"])


def test_v62_sorteio_global_anti_repeticao_5_slots_e_mega_edicao(tmp_path):
    """Sorteio deve variar os 5 slots entre edições consecutivas do mesmo programa (PT e EN)."""
    hist_path = tmp_path / "historico_dinamicas.json"
    rng = random.Random(2026)

    for prog, idioma in (("Gol Contra", "pt"), ("The Out of Order Dispatch", "en")):
        anterior = None
        for ed in range(10, 15):
            arq, prompt_txt = salvar_prompt_edicao(
                prog,
                tmp_path / "temp_prompts",
                f"{prog} #{ed}.md",
                caminho_historico_dinamicas=hist_path,
                persistir_dinamicas=True,
                rng=rng,
            )
            assert arq.exists()
            assert len(prompt_txt) <= 4500
            chave = prog.lower()
            atual = carregar_historico_dinamicas(hist_path)[chave]
            if anterior is not None:
                for slot in ("abertura", "atrito", "conducao", "assinatura", "saideira"):
                    assert atual[slot] != anterior[slot], f"{prog} repetiu {slot} em edições consecutivas"
            anterior = atual

    # Mega edição prioriza metralhadora_de_fatos de forma configurável (config.json)
    hist_mega = tmp_path / "hist_mega.json"
    rng_mega = random.Random(7)
    qtd_metralhadora = 0
    for _ in range(120):
        hist_mega.write_text(
            '{"boletim fora de ordem": {"abertura": "gancho_choque", "atrito": "choque_de_lentes", '
            '"conducao": "ritmo_cadenciado", "assinatura": "hype_ou_golpe", "saideira": "salva_ou_queima"}}\n',
            encoding="utf-8",
        )
        ids_m, _ = sortear_dinamicas_programa(
            "Boletim Fora de Ordem",
            idioma="pt",
            caminho_historico=hist_mega,
            persistir=False,
            mega_edicao=True,
            rng=rng_mega,
        )
        if ids_m["conducao"] == "metralhadora_de_fatos":
            qtd_metralhadora += 1
    assert qtd_metralhadora > 45


def test_v62_dispatch_en_usa_pools_exclusivamente_em_ingles():
    """The Out of Order Dispatch só pode usar pools EN (zero vazamento PT-BR)."""
    din = carregar_dinamicas()
    assert set(din["en"].keys()) == {"abertura", "atrito", "conducao", "assinatura", "saideira"}
    assert set(din["pt"].keys()) == {"abertura", "atrito", "conducao", "assinatura", "saideira"}

    marcadores_pt_proibidos = (
        "APRESENTADOR",
        "APRESENTADORA",
        "pirulitinhos",
        "Selo Detector de Bullshit",
        "Salva ou Queima",
        "vão à merda",
        "Empate/unanimidade",
        "Edições curtas",
    )
    for _ids, textos_en in listar_combinacoes_dinamicas("en")[:60]:
        txt_en = renderizar_prompt_programa(
            "The Out of Order Dispatch",
            dinamicas_forcadas=textos_en,
            persistir_dinamicas=False,
        )
        assert len(txt_en) <= 4500
        for termo_pt in marcadores_pt_proibidos:
            assert termo_pt not in txt_en, f"Vazamento PT detectado no Dispatch EN: {termo_pt}"
        assert "MALE HOST" in txt_en and "FEMALE HOST" in txt_en
        assert "unanimity ok" not in txt_en
        assert "ENERGY:" in txt_en
        assert "1–2 turns" in txt_en


def test_v62_travas_vocais_noticia_primeiro_e_pacto_contra_absurdo_intactos():
    """Todas as gerações mantêm trava vocal no fecho, ritmo notícia-primeiro e energia/atrito real."""
    todos = renderizar_todos_programas(incluir_externos=True)
    assert len(todos) == 10
    for nome, txt in todos.items():
        assert len(txt) <= 4500
        if nome == "The Out of Order Dispatch":
            assert '[MALE HOST]: "Drop 5 stars on fucking Spotify' in txt
            assert '[FEMALE HOST]: "I\'m out!"' in txt
            assert "News-first: cover 100% of stories/data in order" in txt
            assert "unite only on death, tragedy, or serious crime" in txt
        else:
            assert '[APRESENTADORA (VOZ FEMININA)]: "Deixem 5 estrelas na porra do Spotify' in txt
            assert '[APRESENTADOR (VOZ MASCULINA)]: "Fui!"' in txt
            assert "Prioridade: 100% das notícias/dados" in txt
            assert "1–2 trocas/pauta" in txt
            assert "só fecham juntos em" in txt
