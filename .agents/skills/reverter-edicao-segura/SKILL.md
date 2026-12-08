---
name: reverter-edicao-segura
description: Runbook cirúrgico para reverter apenas 1 edição específica de um programa sem afetar outras edições do mesmo dia nem corromper controle_edicoes, controle_fontes ou historico_dinamicas.
---

# Reverter Edição Segura (Cirúrgico — Somente Programa Alvo)

Use esta skill quando o usuário pedir para desfazer/regerar uma edição específica (`Programa #<N>`, ex.: `Gol Contra #217`).

## Regras Invioláveis
- **NUNCA** apague ou reinicialize `controle_edicoes.json`, `controle_fontes.json`, `historico_dinamicas.json`, `controle_agenda_gol_contra.json` ou `resultados_markdown/` inteiros.
- Nunca altere dados de outros programas gerados no mesmo dia.

## Passo a passo cirúrgico
1. **Inspecionar antes (somente leitura):**
   - Localizar os arquivos do alvo:
     - `resultados_markdown/<Programa> #<N>.md`
     - `temp_prompts/<Programa> #<N>.prompt.txt`
   - Ler as entradas exatas do programa alvo em:
     - `controle_edicoes.json` (chave `<Programa>`)
     - `controle_fontes.json` (chave(s) de prefixo em `config.json`, ex.: `tns sports`)
     - `historico_dinamicas.json` (lista `<Programa>`)
     - `controle_agenda_gol_contra.json` (se `Gol Contra`, data ISO da edição revertida)
2. **Reverter controle de fontes via comando nativo quando aplicável:**
   ```powershell
   .\.venv\Scripts\python.exe orquestrador.py --desfazer "<Programa ou prefixo>"
   ```
   *(Confirme antes que `controle_fontes.json` só volta o programa alvo para a data/URL anterior.)*
3. **Remover exclusivamente os arquivos e registros da edição `#<N>`:**
   - Remover `resultados_markdown/<Programa> #<N>.md` e `temp_prompts/<Programa> #<N>.prompt.txt`.
   - Em `controle_edicoes.json`: ajustar a chave `<Programa>` para `N - 1` (somente se o valor atual for `N`).
   - Em `historico_dinamicas.json`: remover apenas a última entrada de `<Programa>` correspondente à execução de `#<N>`.
   - Em `controle_agenda_gol_contra.json`: se for `Gol Contra` e a edição tiver gravado agenda na data da edição revertida, remover somente essa chave ISO (ou atualizar ao reexecutar).
   - Se o e-mail no Gmail já foi marcado como lido, orientar ou reverter `UNREAD` apenas para a mensagem da edição alvo (ou passar `--url`).
4. **Confirmar integridade pós-reversão:**
   - Rodar `.\.venv\Scripts\python.exe orquestrador.py --status` e exibir o antes/depois apenas das chaves modificadas.
