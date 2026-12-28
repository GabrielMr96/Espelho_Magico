"""Ponto de entrada do Espelho Mágico.

Exemplos:
    python orquestrador.py
    python orquestrador.py --status
    python orquestrador.py --saude
    python orquestrador.py --indexar-memoria
    python orquestrador.py --indexar-memoria --drive
    python orquestrador.py --pos-producao
    python orquestrador.py --auditar
    python orquestrador.py --metricas
    python orquestrador.py --so-rss
    python orquestrador.py --desfazer "Boletim"
    python orquestrador.py --dry-run -v
    python orquestrador.py --grupo "tns sports" --unificar sim
    python orquestrador.py --sem-interacao   # para o Agendador de Tarefas
"""
import argparse
import sys

from espelho_magico.log import configurar_logging
from espelho_magico.pipeline import (
    Opcoes,
    executar,
    executar_auditar,
    executar_desfazer,
    executar_indexar_memoria,
    executar_metricas,
    executar_pos_producao,
    executar_renderizar_prompts,
    executar_saude,
    executar_status,
    interativo_disponivel,
)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Extrai newsletters do Gmail para Markdown limpo (NotebookLM).")
    parser.add_argument("--dry-run", action="store_true",
                        help="Gera os arquivos em resultados_markdown/_dry_run sem subir ao Drive, "
                             "sem marcar e-mails como lidos e sem atualizar o controle do futebol.")
    parser.add_argument("--unificar", choices=["perguntar", "sim", "nao"], default=None,
                        help="O que fazer quando um grupo tiver 2+ e-mails (padrão: automático conforme config.json).")
    parser.add_argument("--perguntar-unificacao", action="store_true",
                        help="Pergunta (S/N) antes de unificar múltiplos e-mails do mesmo programa (sobrescreve unificar_automatico).")
    parser.add_argument("--grupo", action="append", default=[], metavar="FILTRO",
                        help="Processa apenas grupos cujo prefixo ou título contenha FILTRO (pode repetir).")
    parser.add_argument("--sem-interacao", action="store_true",
                        help="Nunca faz perguntas (edição sem histórico usa a data; unificação segue --unificar).")
    parser.add_argument("--max-workers", type=int, default=0,
                        help="Grupos processados em paralelo (padrão: MAX_WORKERS do .env ou nº de chaves, até 3).")
    parser.add_argument("--ia", choices=["gemini", "alt", "perplexity"], default="",
                        help="IA principal nesta execução (padrão: IA_PADRAO do .env). "
                             "'alt' usa o provedor ALT_* do .env, com Gemini de fallback.")
    parser.add_argument("--url", action="append", default=[], metavar="URL",
                        help="Extrai diretamente a partir de uma ou mais URLs de edição online (sem buscar no Gmail).")
    parser.add_argument("--sem-web", action="store_true",
                        help="Desativa a verificação automática nos sites oficiais quando um e-mail não chega.")
    parser.add_argument("--forcar-pares", action="store_true",
                        help="Ignora o modo stand by dos pares de newsletters e extrai imediatamente o que já chegou.")
    parser.add_argument("--status", action="store_true",
                        help="Exibe painel instantâneo do estado local de todos os programas (sem chamar APIs).")
    parser.add_argument("--saude", action="store_true",
                        help="Exibe diagnóstico passivo de feeds RSS, chaves Gemini (24h), OAuth e QA recorrente.")
    parser.add_argument("--metricas", nargs="?", const=30, type=int, default=None, metavar="DIAS",
                        help="Exibe painel de telemetria histórica das execuções (padrão: últimos 30 dias).")
    parser.add_argument("--auditar", nargs="*", default=None, metavar="FILTRO",
                        help="Executa pré-auditoria QA nos MDs de hoje (ou arquivos/filtros informados), sem chamar APIs.")
    parser.add_argument("--so-rss", action="store_true",
                        help="Coleta e extrai apenas os programas via RSS (ignora janela das 16:50 e trava diária).")
    parser.add_argument("--desfazer", action="append", default=[], metavar="PROGRAMA",
                        help="Reverte a última data/URL registrada em controle_fontes.json para o programa informado.")
    parser.add_argument("--renderizar-prompts", nargs="*", default=None, metavar="PROGRAMA",
                        help="Valida e renderiza os prompts modulares de todos os programas (ou dos informados).")
    parser.add_argument("--indexar-memoria", nargs="*", default=None, metavar="PASTA",
                        help="Indexa os arquivos Markdown existentes em memoria_editorial.db (SQLite FTS5, idempotente).")
    parser.add_argument("--drive", action="store_true",
                        help="Usado com --indexar-memoria: varre e indexa episódios históricos direto do Google Drive (em memória).")
    parser.add_argument("--pasta-drive", default=None, metavar="ID",
                        help="ID da pasta do Google Drive a varrer com --indexar-memoria --drive (sobrescreve DRIVE_FOLDER_ID).")
    parser.add_argument("--forcar", action="store_true",
                        help="Força reprocessamento: ignora trava de edição já gerada hoje na extração e reprocessa itens em --indexar-memoria/--pos-producao.")
    parser.add_argument("--turno", choices=("manha", "tarde", "todos"), default=None,
                        help="Seleciona turno da grade semanal (manha, tarde ou todos; padrão: automático <13h=manha, >=13h=tarde).")
    parser.add_argument("--ignorar-grade", action="store_true",
                        help="Ignora restrições de dia da semana e turno da grade_programas nesta execução.")
    parser.add_argument("--weekend-reader", choices=("auto", "sim", "nao"), default="auto",
                        help="Controla processamento da edição de sábado 'The Peak Weekend Reader' (padrão: auto/PROCESSAR_PEAK_WEEKEND_READER).")
    parser.add_argument("--pos-producao", action="store_true",
                        help="Executa pós-produção local FFmpeg em podcasts (.m4a/.mp3) e Reels (.mp4) de fila_edicao/.")
    parser.add_argument("--downloads", action="store_true",
                        help="Usado com --pos-producao: lista takes novos de hoje em Downloads para seleção interativa.")
    parser.add_argument("--corte-final", type=float, default=None, metavar="SEGUNDOS",
                        help="Usado com --pos-producao: segundos cortados do final dos Reels para remover a vinheta do NotebookLM (0 desativa; padrão: REEL_CORTE_FINAL_SEGUNDOS).")
    parser.add_argument("--sem-card-final", action="store_true",
                        help="Usado com --pos-producao: desativa o card final fixo de 2,5s com capa nos Reels.")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="Exibe no terminal todos os logs detalhados de tentativas/modelos e tabelas completas de verificação.")
    parser.add_argument("--sem-som", action="store_true",
                        help="Desativa o aviso sonoro discreto ao finalizar a execução.")
    parser.add_argument("--sem-ui", "--plain", dest="sem_ui", action="store_true",
                        help="Desativa painel interativo, spinners e cores ANSI (modo texto puro).")
    parser.add_argument("--sem-memoria", action="store_true",
                        help="Desativa a injeção de callbacks da memória editorial de longo prazo nos Markdowns.")
    parser.add_argument("--sem-spotify", action="store_true",
                        help="Desativa a geração local automática de título e descrição HTML do Spotify pós-extração.")
    grupo_v7 = parser.add_mutually_exclusive_group()
    grupo_v7.add_argument("--extracao-json", dest="extracao_json", action="store_true", default=None,
                          help="Força extração estruturada JSON v7.0-alpha para programas PT-BR nesta rodada.")
    grupo_v7.add_argument("--sem-extracao-json", dest="extracao_json", action="store_false",
                          help="Força o extrator legado v6.x em todos os programas nesta rodada.")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    configurar_logging(verbose=args.verbose, sem_ui=args.sem_ui)
    try:
        if args.status:
            return executar_status(sem_ui=args.sem_ui)
        if args.saude:
            return executar_saude(sem_ui=args.sem_ui)
        if args.metricas is not None:
            return executar_metricas(dias=args.metricas, sem_ui=args.sem_ui)
        if args.auditar is not None:
            return executar_auditar(alvos=args.auditar, sem_ui=args.sem_ui)
        if args.desfazer:
            return executar_desfazer(args.desfazer, sem_ui=args.sem_ui)
        if args.renderizar_prompts is not None:
            return executar_renderizar_prompts(alvos=args.renderizar_prompts, sem_ui=args.sem_ui)
        if args.indexar_memoria is not None:
            return executar_indexar_memoria(
                pastas=args.indexar_memoria,
                sem_ui=args.sem_ui,
                usar_drive=args.drive,
                pasta_drive=args.pasta_drive,
                forcar=args.forcar,
                interativo=interativo_disponivel() and not args.sem_interacao,
            )
        if args.pos_producao:
            return executar_pos_producao(
                usar_downloads=args.downloads,
                forcar=args.forcar,
                corte_final_segundos=args.corte_final,
                usar_card_final=not getattr(args, "sem_card_final", False),
                sem_ui=args.sem_ui,
                interativo=interativo_disponivel() and not args.sem_interacao,
            )
        unificar_eff = (
            "perguntar"
            if getattr(args, "perguntar_unificacao", False)
            else (args.unificar if args.unificar is not None else "auto")
        )
        bypass_grade = bool(getattr(args, "ignorar_grade", False) or args.grupo or args.url)
        opcoes = Opcoes(
            dry_run=args.dry_run,
            unificar=unificar_eff,
            grupos=args.grupo,
            interativo=interativo_disponivel() and not args.sem_interacao,
            max_workers=args.max_workers,
            ia=args.ia,
            urls=args.url,
            verificar_web=not args.sem_web,
            forcar_pares=args.forcar_pares,
            verbose=args.verbose,
            so_rss=args.so_rss,
            sem_som=args.sem_som,
            sem_ui=args.sem_ui,
            sem_memoria=args.sem_memoria,
            sem_spotify=bool(getattr(args, "sem_spotify", False)),
            turno=args.turno or "",
            forcar=args.forcar,
            respeitar_grade=not bypass_grade,
            ignorar_grade=bool(getattr(args, "ignorar_grade", False)),
            weekend_reader=args.weekend_reader,
            extracao_json=args.extracao_json,
        )
        return executar(opcoes)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
