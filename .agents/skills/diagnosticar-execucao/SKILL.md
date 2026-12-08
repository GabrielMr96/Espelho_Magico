---
name: diagnosticar-execucao
description: Diagnostica execuções reais do Espelho Mágico varrendo espelho_magico.log* e metricas_execucao.jsonl sem ruído de pytest. Use para investigar 429/503/404, grounding, agenda ou lentidão gastando o mínimo de tokens.
---

# Diagnosticar Execução (Zero Leitura Manual de Log)

Nunca leia milhares de linhas de `espelho_magico.log*` diretamente. Execute o script pronto desta skill:

```powershell
.\.venv\Scripts\python.exe .agents/skills/diagnosticar-execucao/scripts/diagnosticar_execucao.py --limite 15
```

## Parâmetros úteis
- `--dias N`: restringe aos últimos `N` dias (ex.: `--dias 2`).
- `--programa FILTRO`: filtra pelo nome do programa/edição (ex.: `--programa "Gol Contra"`).
- `--limite N`: máximo de execuções recentes exibidas (padrão `15`).

## O que o script entrega em 1 chamada
1. Cruza `espelho_magico.log.3` → `.log.2` → `.log.1` → `espelho_magico.log` ignorando entradas geradas por `pytest` (caminhos em `Temp` e mocks `m1`/`m2`/`velho`/`novo`).
2. Consolida por edição real (`<Programa #N>`): timestamp, partes fatiadas, chamadas Gemini, erros `404`/`429`/`503-504`, provedor usado no grounding/agenda e alertas de dupla verificação.
3. Mostra as métricas correspondentes de `metricas_execucao.jsonl` (status, duração em segundos, KB/chars e resumo QA).
