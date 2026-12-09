import datetime
import io

import orquestrador
from espelho_magico import config
from espelho_magico.kit_publicacao import (
    gerar_e_salvar_kit_publicacao,
    limpar_pasta_kits_temporarios,
    sanitizar_texto_kit,
    validar_estrutura_kit,
)
from espelho_magico.pipeline import ConfigGrupo, Opcoes, Pipeline
from espelho_magico.ui_terminal import UITerminal

_KIT_SUJO_EXEMPLO = """```text
1. **SPOTIFY — 3 OPÇÕES DE TÍTULO** 🔥
1) Bancos jogam conta de R\\$ 5 bilhões no cartão — Boletim Fora de Ordem #345 [1]
2) Selic trava crédito e varejo recua 12% — Boletim Fora de Ordem #345 (2)
3) Big Techs entram na mira de US\\$ 7 bilhões — Boletim Fora de Ordem #345

2. **SPOTIFY — DESCRIÇÃO DO EPISÓDIO** 🚨
Pacote tributário fecha o cerco em R\\$ 12 bilhões e joga a conta direto no consumidor [1, 2].
- Bancos e fintechs reagem à cobrança de R\\$ 5 bilhões e projetam repasse nos juros (3)
- Big Techs entram na mira de US\\$ 7 bilhões com imposto digital em debate
Larga 5 estrelas no Spotify, joga tua opinião nos comentários e cola no @centraldocaos.pod.

3. REELS — OPÇÃO 1 DE CORTE + LEGENDA CASADA
TEMA DO CORTE: Pacote de R\\$ 5 bilhões sobre bancos e fintechs com repasse ao consumidor 🔥
LEGENDA PRONTA:
**Bancos vão repassar R\\$ 5 bilhões direto pro teu cartão.** 😂 [1]

E ainda tem gente achando que imposto no andar de cima não chega no boleto de quem tá embaixo. (2)

O resto dessa conta e o debate das Big Techs de US\\$ 7 bilhões estão no Boletim Fora de Ordem #345, no Spotify (link na bio @centraldocaos.pod). 🎧

#economia #bancos #juros #podcastbrasil

4. REELS — OPÇÃO 2 DE CORTE + LEGENDA CASADA
TEMA DO CORTE: Tributação de US\\$ 7 bilhões sobre Big Techs e streaming
LEGENDA PRONTA:
US\\$ 7 bilhões na mesa e ninguém vai pagar essa conta sorrindo. 🚀

Será que o algoritmo vai ficar mais caro no mês que vem ou a plataforma absorve o baque?

Vem ouvir a treta completa com o corte dos bancos de R\\$ 5 bilhões no Boletim Fora de Ordem Ep. #345 no Spotify, link na bio @centraldocaos.pod.

#bigtechs #impostos #brasil #podcastbrasil
```"""


def test_kit_sanitizacao_remove_escapes_emojis_bold_citacoes_e_hash_na_legenda():
    limpo = sanitizar_texto_kit(_KIT_SUJO_EXEMPLO)

    assert "```" not in limpo
    assert "R\\$" not in limpo
    assert "US\\$" not in limpo
    assert "\\$" not in limpo
    assert "R$ 5 bilhões" in limpo
    assert "US$ 7 bilhões" in limpo
    assert "**" not in limpo
    assert "[1]" not in limpo
    assert "[1, 2]" not in limpo
    assert "(2)" not in limpo
    assert "(3)" not in limpo
    for emoji in ("🔥", "🚨", "😂", "🎧", "🚀"):
        assert emoji not in limpo

    # Preserva acentuação, travessão, # nos títulos do Spotify e troca #345 por Ep. 345 nas legendas
    assert "SPOTIFY — 3 OPÇÕES DE TÍTULO" in limpo
    assert "Boletim Fora de Ordem #345" in limpo  # nos títulos do Spotify mantém #345
    assert "Boletim Fora de Ordem Ep. 345, no Spotify" in limpo
    assert "Boletim Fora de Ordem Ep. 345 no Spotify" in limpo
    assert "#podcastbrasil" in limpo

    # Opções numeradas com (1) no início da linha não devem ser destruídas pelo filtro de citações
    com_opcoes_paren = limpo.replace("1) Bancos", "(1) Bancos").replace("2) Selic", "(2) Selic").replace("3) Big Techs", "(3) Big Techs")
    assert "(1) Bancos" in sanitizar_texto_kit(com_opcoes_paren)
    assert "(2) Selic" in sanitizar_texto_kit(com_opcoes_paren)

    ok, motivo = validar_estrutura_kit(limpo)
    assert ok is True, motivo


def test_gerar_e_salvar_kit_publicacao_em_temp_kits(tmp_path):
    chamadas = []

    def llm_fake(conteudo, prompt):
        chamadas.append((conteudo, prompt))
        return _KIT_SUJO_EXEMPLO

    arq_kit, texto_kit = gerar_e_salvar_kit_publicacao(
        "# Boletim Fora de Ordem #345 — terça-feira, 09 de dezembro de 2026\n\n## Pauta principal\n\nTexto real.",
        chamar_llm=llm_fake,
        pasta_saida=tmp_path,
        nome_arquivo_md="Boletim Fora de Ordem #345.md",
        programa="Boletim Fora de Ordem",
        idioma="pt",
    )

    assert len(chamadas) == 1
    assert arq_kit == tmp_path / "Boletim Fora de Ordem #345_kit.txt"
    assert arq_kit.exists()
    conteudo_salvo = arq_kit.read_text(encoding="utf-8")
    assert "SPOTIFY — 3 OPÇÕES DE TÍTULO" in conteudo_salvo
    assert "SPOTIFY — DESCRIÇÃO DO EPISÓDIO" in conteudo_salvo
    assert conteudo_salvo.count("TEMA DO CORTE:") == 2
    assert conteudo_salvo.count("LEGENDA PRONTA:") == 2
    assert "\\$" not in conteudo_salvo
    assert "🔥" not in conteudo_salvo
    assert texto_kit in conteudo_salvo


def _cfg_boletim_teste():
    return ConfigGrupo(
        chave="boletim",
        emails=[{
            "id": None,
            "assunto": "boletim: terça",
            "remetente": "contato@exemplo.com",
            "data": "Tue, 09 Dec 2026 09:00:00 +0000",
            "conteudo_html": (
                "<p>Texto suficientemente longo de teste sobre bancos de R$ 5 bilhões e "
                "Big Techs de US$ 7 bilhões no Congresso Nacional nesta semana.</p>"
            ),
            "eh_html": True,
        }],
        titulo_base="Boletim Fora de Ordem",
        nome_final="Boletim Fora de Ordem #345.md",
    )


def _md_extraido_valido():
    return (
        "# 09 de dezembro de 2026\n\n"
        "## Bancos reagem a pacote de R$ 5 bilhões\n\n"
        + ("Os bancos estimam impacto de R$ 5 bilhões com possível repasse no crédito. " * 6)
        + "\n\n## Big Techs discutem taxa de US$ 7 bilhões\n\n"
        + ("Plataformas avaliam cobrança de US$ 7 bilhões prevista no projeto em tramitação. " * 6)
    )


def test_pipeline_gera_kit_com_sucesso_fail_open_e_sem_kit(tmp_path):
    # 1) Fluxo normal (dry_run=False): gera .md + temp_kits/*_kit.txt e UI exibe Kit OK
    class ExtratorKitOK:
        def __init__(self):
            self.chamadas = []

        def extrair(self, conteudo, prompt, **_kwargs):
            self.chamadas.append(prompt)
            if len(self.chamadas) == 1:
                return _md_extraido_valido()
            return _KIT_SUJO_EXEMPLO

    buf_ok = io.StringIO()
    ui_ok = UITerminal(sem_ui=True, stream=buf_ok)
    pipe_ok = Pipeline(Opcoes(dry_run=False, interativo=False, sem_ui=True), ExtratorKitOK(), None, None, ui=ui_ok)
    pipe_ok.pasta_saida = tmp_path / "mds_ok"
    pipe_ok.pasta_historico = pipe_ok.pasta_saida
    pipe_ok.pasta_prompts_temp = tmp_path / "prompts_ok"
    pipe_ok.pasta_kits_temp = tmp_path / "kits_ok"
    pipe_ok.salvar_prompt = False

    res_ok = pipe_ok.executar([_cfg_boletim_teste()])
    assert res_ok[0].status == "ok"
    assert res_ok[0].kit_status == "ok"
    kit_path = tmp_path / "kits_ok" / "Boletim Fora de Ordem #345_kit.txt"
    assert kit_path.exists()
    assert res_ok[0].caminho_kit == str(kit_path)
    assert "Kit OK" in buf_ok.getvalue()

    # 2) Resiliência fail-open: erro de cota/rede na geração do kit não falha a extração do .md
    class ExtratorKitFalha:
        def __init__(self):
            self.n = 0

        def extrair(self, _conteudo, _prompt, **_kwargs):
            self.n += 1
            if self.n == 1:
                return _md_extraido_valido()
            raise RuntimeError("429 Quota exceeded simulada")

    pipe_err = Pipeline(Opcoes(dry_run=False, interativo=False, sem_ui=True), ExtratorKitFalha(), None, None)
    pipe_err.pasta_saida = tmp_path / "mds_err"
    pipe_err.pasta_historico = pipe_err.pasta_saida
    pipe_err.pasta_kits_temp = tmp_path / "kits_err"
    pipe_err.salvar_prompt = False

    res_err = pipe_err.executar([_cfg_boletim_teste()])
    assert res_err[0].status == "ok"
    assert (tmp_path / "mds_err" / "Boletim Fora de Ordem #345.md").exists()
    assert res_err[0].kit_status == "erro"
    assert not (tmp_path / "kits_err" / "Boletim Fora de Ordem #345_kit.txt").exists()

    # 3) --sem-kit pula geração sem chamar LLM para o kit e registra Pulado
    ext_pulado = ExtratorKitOK()
    buf_skip = io.StringIO()
    ui_skip = UITerminal(sem_ui=True, stream=buf_skip)
    pipe_skip = Pipeline(
        Opcoes(dry_run=False, interativo=False, sem_ui=True, sem_kit=True),
        ext_pulado,
        None,
        None,
        ui=ui_skip,
    )
    pipe_skip.pasta_saida = tmp_path / "mds_skip"
    pipe_skip.pasta_historico = pipe_skip.pasta_saida
    pipe_skip.pasta_kits_temp = tmp_path / "kits_skip"
    pipe_skip.salvar_prompt = False

    res_skip = pipe_skip.executar([_cfg_boletim_teste()])
    assert res_skip[0].status == "ok"
    assert res_skip[0].kit_status == "pulado"
    assert len(ext_pulado.chamadas) == 1
    assert not (tmp_path / "kits_skip").exists()
    assert "Pulado" in buf_skip.getvalue()


def test_limpeza_temp_kits_e_flag_cli_sem_kit(tmp_path):
    hoje = datetime.date(2026, 12, 9)
    ontem = datetime.datetime(2026, 12, 8, 12, 0).timestamp()

    arq_antigo = tmp_path / "Boletim Fora de Ordem #344_kit.txt"
    arq_mesmo_prog = tmp_path / "Boletim Fora de Ordem #345_kit.txt"
    arq_outro_hoje = tmp_path / "Gol Contra #218_kit.txt"
    for arq in (arq_antigo, arq_mesmo_prog, arq_outro_hoje):
        arq.write_text("kit", encoding="utf-8")

    import os
    os.utime(arq_antigo, (ontem, ontem))

    limpar_pasta_kits_temporarios(tmp_path, modo_lote=False, programas_atuais=["Boletim Fora de Ordem"], hoje=hoje)
    assert not arq_antigo.exists()
    assert not arq_mesmo_prog.exists()
    assert arq_outro_hoje.exists()

    assert orquestrador.parse_args(["--sem-kit"]).sem_kit is True
    assert orquestrador.parse_args([]).sem_kit is False
    assert config.KIT_SAIDA_SUFIXO == "_kit.txt"
