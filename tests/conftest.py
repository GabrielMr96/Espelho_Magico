import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _fechar_handlers_log_raiz():
    """Remove e fecha handlers de arquivo no root logger apontando fora de temp dir."""
    from espelho_magico import config
    from espelho_magico import log as log_mod

    root = logging.getLogger()
    raiz_log = str(config.BASE_DIR / "espelho_magico.log")
    for h in list(root.handlers):
        base_fn = getattr(h, "baseFilename", "")
        if base_fn and Path(base_fn).resolve() == Path(raiz_log).resolve():
            root.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass
    log_mod._configurado = False


@pytest.fixture(scope="session", autouse=True)
def _isolar_log_pytest(tmp_path_factory):
    """Garante que toda a sessão pytest escreva logs apenas em diretório temporário isolado."""
    from espelho_magico import config

    orig_log_path = config.LOG_PATH
    log_teste = tmp_path_factory.mktemp("espelho_logs") / "espelho_magico_teste.log"
    config.LOG_PATH = log_teste
    _fechar_handlers_log_raiz()
    try:
        yield log_teste
    finally:
        _fechar_handlers_log_raiz()
        config.LOG_PATH = orig_log_path


@pytest.fixture(autouse=True)
def _isolar_artefatos_locais(tmp_path, monkeypatch):
    """Impede que testes unitários poluam arquivos runtime e logs na raiz do projeto."""
    from espelho_magico import config

    monkeypatch.delenv("ESPELHO_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(config, "RUNTIME_DIR", tmp_path)
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "espelho_magico_teste.log")
    monkeypatch.setattr(config, "CACHE_PARTES_DIR", tmp_path / "cache_partes_teste")
    monkeypatch.setattr(config, "CACHE_MODELOS_404_PATH", tmp_path / "cache_modelos_404_teste.json")
    monkeypatch.setattr(config, "GROUNDING_CACHE_PATH", tmp_path / "cache_grounding_teste.json")
    monkeypatch.setattr(config, "METRICAS_PATH", tmp_path / "metricas_teste.jsonl")
    monkeypatch.setattr(config, "SAUDE_RUNTIME_PATH", tmp_path / "saude_runtime_teste.json")
    monkeypatch.setattr(config, "MEMORIA_EDITORIAL_PATH", tmp_path / "memoria_editorial_teste.db")
    monkeypatch.setattr(config, "TEMP_PROMPTS_DIR", tmp_path / "temp_prompts_teste")
    monkeypatch.setattr(config, "FILA_EDICAO_DIR", tmp_path / "fila_edicao_teste")
    monkeypatch.setattr(config, "PRONTOS_PUBLICACAO_DIR", tmp_path / "prontos_publicacao_teste")
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets_teste")
    monkeypatch.setattr(config, "POS_PRODUCAO_PROCESSADOS_PATH", tmp_path / "pos_producao_processados_teste.json")
    monkeypatch.setattr(config, "DOWNLOADS_DIR", tmp_path / "downloads_teste")
    monkeypatch.setattr(config, "CONTROLE_GOL_PATH", tmp_path / "controle_gol_teste.json")
    monkeypatch.setattr(config, "CONTROLE_AGENDA_GOL_PATH", tmp_path / "controle_agenda_gol_teste.json")
    monkeypatch.setattr(config, "CONTROLE_NOTICIAS_PATH", tmp_path / "controle_noticias_teste.json")
    monkeypatch.setattr(config, "CONTROLE_FONTES_PATH", tmp_path / "controle_fontes_teste.json")
    monkeypatch.setattr(config, "CONTROLE_EDICOES_PATH", tmp_path / "controle_edicoes_teste.json")
    monkeypatch.setattr(config, "HISTORICO_PAUTAS_PATH", tmp_path / "historico_pautas_teste.json")
    monkeypatch.setattr(config, "HISTORICO_DINAMICAS_PATH", tmp_path / "historico_dinamicas_teste.json")
    monkeypatch.setenv("DESATIVAR_GROUNDING_ENTIDADES", "1")
    monkeypatch.setenv("DESATIVAR_RESULTADOS_AGENDA", "1")
