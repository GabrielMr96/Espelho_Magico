---
name: auditar-md-notebooklm
description: Checklist rápido de QA para auditar um arquivo .md gerado pelo Espelho Mágico antes de enviar ao NotebookLM (tamanho > 30 KB, enquetes residuais, entidades sem clube ou causalidade suspeita, listas > 12 bullets, créditos de veículos e duplicação).
---

# Auditar `.md` para NotebookLM

Use esta skill antes de subir ou rodar áudio em lote no NotebookLM.

## Comando base (0 tokens)
```powershell
.\.venv\Scripts\python.exe orquestrador.py --auditar "Nome do Programa"
```

## Checklist de 7 pontos críticos
1. **Densidade (`<= 30 KB`):** edições acima de `30 KB` arriscam acelerar a 2ª metade do áudio; confirmar se compactação factual atuou sem cortar números/pautas.
2. **Âncora de vínculos no topo (`> **Vínculos confirmados...**`):** verificar se está limpa, factual e **sem texto meta** (`regra`, `prompt`, `memória anterior`, `NotebookLM`).
3. **Entidades e causalidade (`vinculo_corrigido_revisar_causalidade`):** em esportes (*Gol Contra*), checar se nenhum atleta/técnico ficou sem `(Clube)` ou com vínculo trocado (`(Grêmio)` vs `(Palmeiras)`) numa frase com nexo causal (*"freou a reação"*, *"impediu o empate"*).
4. **Zero enquete / feedback de newsletter:** garantir ausência de `## Enquete do Dia`, `## Daily Poll`, `## Voz dos Ouvintes`, `## Listener Feedback`, percentuais de imparcialidade ou resultados de votação de leitores dentro de `## Aspas do Dia`.
5. **Listas extensas (`<= 12` bullets seguidos):** evitar listas corridas longas que geram leitura robótica.
6. **Créditos de veículos (`(Veículo)`):** confirmar ausência de `(The Guardian)`, `(Exame)`, `(InfoMoney)`, `(NeoFeed)` no fim de parágrafos.
7. **Sem duplicação `##` vs. `Tour/Giro`:** pautas que já têm seção `##` própria no corpo não devem reaparecer repetidas em `## Tour de Manchetes` / `## Giro de Notícias`.
