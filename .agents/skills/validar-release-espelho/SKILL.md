---
name: validar-release-espelho
description: Checklist padrão de pré-commit e release no Espelho Mágico: valida prompts modulares (360 combos <= 4.500 chars), --auditar, pytest -q e garante zero arquivo runtime no git status antes de commitar e enviar para a main.
---

# Validar Release — Espelho Mágico

Execute sempre nesta ordem antes de fazer commit ou push na `main`:

1. **Validar prompts modulares e roletas (não altera estado runtime):**
   ```powershell
   .\.venv\Scripts\python.exe orquestrador.py --renderizar-prompts
   ```
   - Exigir todos os 10 programas (`360` combinações) com `<= 4.500` caracteres e `0 chaves pendentes`.

2. **Auditar Markdowns recentes (se houver `.md` gerado no dia):**
   ```powershell
   .\.venv\Scripts\python.exe orquestrador.py --auditar
   ```

3. **Rodar toda a suíte offline de testes:**
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -q
   ```
   - Exigir `100%` dos testes passando (0 falhas).

4. **Atualizar documentação:**
   - Confirmar se [BASE_CONHECIMENTO_ORQUESTRADOR.md](file:///c:/Users/gabriel.rodrigues/OneDrive%20-%20compasa.com.br/Documentos/markitdown/docs/BASE_CONHECIMENTO_ORQUESTRADOR.md) reflete a versão/mudança atual.

5. **Conferir `git status --short` (trava anti-vazamento runtime):**
   ```powershell
   git status --short
   ```
   - Nunca faça `git add -A` nem `git commit` com arquivos de estado runtime (`controle_edicoes.json`, `controle_fontes.json`, `controle_noticias.json`, `controle_gol.json`, `controle_agenda_gol_contra.json`, `historico_dinamicas.json`, `historico_pautas.json`, `metricas_execucao.jsonl`, `.cache_*`, `resultados_markdown/`, `temp_prompts/`).
   - Adicione explicitamente apenas os arquivos de código, prompts, docs, skills e testes alterados.
