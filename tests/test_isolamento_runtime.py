import hashlib
import json

from espelho_magico import config
from espelho_magico.pipeline import ConfigGrupo, Opcoes, Pipeline


def _sha256(caminho):
    if not caminho.exists():
        return None
    return hashlib.sha256(caminho.read_bytes()).hexdigest()


def test_todos_caminhos_runtime_isolados_no_pytest(tmp_path):
    atributos_runtime = (
        "RUNTIME_DIR",
        "LOG_PATH",
        "CACHE_PARTES_DIR",
        "CACHE_MODELOS_404_PATH",
        "GROUNDING_CACHE_PATH",
        "METRICAS_PATH",
        "SAUDE_RUNTIME_PATH",
        "MEMORIA_EDITORIAL_PATH",
        "CONTROLE_GOL_PATH",
        "CONTROLE_AGENDA_GOL_PATH",
        "CONTROLE_NOTICIAS_PATH",
        "CONTROLE_FONTES_PATH",
        "CONTROLE_EDICOES_PATH",
        "HISTORICO_PAUTAS_PATH",
        "HISTORICO_DINAMICAS_PATH",
        "POS_PRODUCAO_PROCESSADOS_PATH",
        "TEMP_PROMPTS_DIR",
        "FILA_EDICAO_DIR",
        "PRONTOS_PUBLICACAO_DIR",
    )
    base_res = config.BASE_DIR.resolve()
    tmp_res = tmp_path.resolve()
    for attr in atributos_runtime:
        val = getattr(config, attr).resolve()
        assert val.parent != base_res, f"{attr} aponta para raiz do projeto: {val}"
        assert tmp_res in (val, *val.parents), f"{attr} não está isolado em tmp_path: {val}"


def test_pipeline_dry_run_false_nao_contamina_controle_fontes_ou_noticias_da_raiz(tmp_path):
    raiz_fontes = config.BASE_DIR / "controle_fontes.json"
    raiz_noticias = config.BASE_DIR / "controle_noticias.json"
    raiz_mem = config.BASE_DIR / "memoria_editorial.db"
    hash_fontes_antes = _sha256(raiz_fontes)
    hash_noticias_antes = _sha256(raiz_noticias)
    hash_mem_antes = _sha256(raiz_mem)

    class ExtratorFake:
        def __init__(self):
            self.chamadas = 0

        def extrair(self, _conteudo, _prompt, **_kwargs):
            self.chamadas += 1
            return (
                "# 09 de dezembro de 2026\n\n"
                "## Capcom anuncia nova expansão de Onimusha para consoles\n\n"
                + ("A Capcom detalhou hoje a nova expansão de Onimusha com lançamento em 2027. " * 3)
            )

    extrator = ExtratorFake()
    pipe = Pipeline(
        Opcoes(dry_run=False, interativo=False, sem_ui=True, sem_memoria=True),
        extrator,
        None,
        None,
    )
    pipe.pasta_saida = tmp_path / "mds"
    pipe.pasta_historico = pipe.pasta_saida
    pipe.pasta_prompts_temp = tmp_path / "prompts"

    cfgs = [
        ConfigGrupo(
            chave="notícias de games",
            emails=[{
                "id": None,
                "assunto": "notícias de games: quarta",
                "remetente": "rss@exemplo.com",
                "data": "Wed, 09 Dec 2026 12:00:00 +0000",
                "conteudo_html": "<p>A Capcom revelou detalhes da nova expansão de Onimusha hoje.</p>",
                "eh_html": True,
            }],
            titulo_base="Controle Quebrado",
            nome_final="Controle Quebrado #399.md",
        ),
        ConfigGrupo(
            chave="boletim",
            emails=[{
                "id": None,
                "assunto": "boletim: quarta",
                "remetente": "teste@exemplo.com",
                "data": "Wed, 09 Dec 2026 12:00:00 +0000",
                "conteudo_html": "<p>Nota curta suficientemente longa para testar isolamento do controle de fontes.</p>",
                "eh_html": True,
            }],
            titulo_base="Boletim Fora de Ordem",
            nome_final="Boletim Fora de Ordem #399.md",
        ),
    ]

    resultados = pipe.executar(cfgs)
    assert all(r.status == "ok" for r in resultados)

    # Gravou apenas nos caminhos isolados de tmp_path
    dados_fontes_tmp = json.loads(config.CONTROLE_FONTES_PATH.read_text(encoding="utf-8"))
    assert "notícias de games" in dados_fontes_tmp
    assert "boletim" in dados_fontes_tmp

    # Arquivos de produção da raiz permanecem 100% intocados (e sem criação de temp_kits/)
    assert extrator.chamadas == 2
    assert not (config.BASE_DIR / "temp_kits").exists()
    assert _sha256(raiz_fontes) == hash_fontes_antes
    assert _sha256(raiz_noticias) == hash_noticias_antes
    assert _sha256(raiz_mem) == hash_mem_antes
