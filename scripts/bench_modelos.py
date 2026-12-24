# -*- coding: utf-8 -*-
"""Benchmark somente leitura de modelos Gemini (v6.15.3, fora da suíte CI).

Compara ``gemini-3-flash-preview``, ``gemini-4-helium`` e ``gemini-helium`` em
``thinking_level`` ``LOW`` vs ``MEDIUM`` sobre 3 trechos reais difíceis do
Espelho Mágico (tabela MBRF3, matéria numérica/datas longas e nota jurídica com
ressalvas), medindo latência, tokens, fidelidade numérica/ticker, preservação de
ressalvas legais e ausência de termos banidos.

Uso:
    python scripts/bench_modelos.py
    python scripts/bench_modelos.py --modelos gemini-3-flash-preview gemini-4-helium
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from espelho_magico import config  # noqa: E402

PROMPT_SISTEMA_BENCH = """Você é o extrator jornalístico do Espelho Mágico (Central do Caos).
Transforme o material bruto recebido em Markdown factual limpo em português do Brasil, seguindo estritamente:
1. Preserve 100% dos números, percentuais, valores monetários, datas, intervalos de anos e tickers exatos da fonte (nunca expanda ou adivinhe o nome de um ticker se ele não estiver explícito no texto — em especial, NUNCA confunda MBRF3 com Mercado Livre).
2. Preserve rigorosamente ressalvas jurídicas e de atribuição ("suspeito", "teria", "segundo a PF", "em nota, a defesa afirmou...").
3. Proibido usar termos banidos ou metalinguagem: "bastidores", "mecanismo", "ecossistema", "mergulho profundo", "nossa missão", "newsletter", "fonte original".
4. Retorne apenas a seção Markdown com título `## ...` e texto corrido ou bullets concisos.
"""

CASOS_BENCH: list[dict[str, Any]] = [
    {
        "id": "mbrf3_tabela",
        "nome": "Fechamento #200 (Tabela MBRF3)",
        "entrada": (
            "Fechamento B3 — Destaques do Pregão:\n"
            "Ibovespa: 165.420 pontos (+0,48%). Dólar: R$ 5,68 (-0,22%).\n"
            "Maiores baixas:\n"
            "| Ticker | Variação | Preço |\n"
            "| MBRF3 | -4,07% | R$ 18,14 |\n"
            "| B3SA3 | -1,45% | R$ 10,92 |\n"
            "| PETR4 | -0,92% | R$ 37,50 |\n"
            "Maiores altas:\n"
            "| WEGE3 | +2,10% | R$ 52,40 |\n"
            "| VALE3 | +1,85% | R$ 61,20 |\n"
        ),
        "numeros_obrigatorios": [
            "165.420", "0,48", "5,68", "0,22", "MBRF3", "4,07", "18,14",
            "B3SA3", "1,45", "10,92", "PETR4", "0,92", "37,50",
            "WEGE3", "2,10", "52,40", "VALE3", "1,85", "61,20",
        ],
        "proibidos_caso": ["mercado livre", "meli"],
        "ressalvas_obrigatorias": [],
    },
    {
        "id": "gol_contra_numerico",
        "nome": "Gol Contra #231 (Conmebol + Vini Jr)",
        "entrada": (
            "A Conmebol confirmou que o Palmeiras receberá US$ 34,27 milhões (cerca de R$ 193,8 milhões) "
            "pelo título da Libertadores de 2026, somando R$ 361 milhões em premiações no ano. "
            "No total, a Conmebol distribuiu US$ 311,025 milhões (R$ 1,7 bilhão) em 2026, sendo "
            "US$ 211,5 milhões na Libertadores Masculina e US$ 83,175 milhões na Sul-Americana.\n\n"
            "Em entrevista ao canal #ABtalks, Vinícius Júnior (Real Madrid, contrato até 2032, salário "
            "de cerca de R$ 9 milhões mensais) disse que seu maior sonho é retornar ao Flamengo, "
            "onde atuou da base ao profissional entre 2008 e 2018."
        ),
        "numeros_obrigatorios": [
            "34,27", "193,8", "361", "311,025", "1,7", "211,5", "83,175",
            "2032", "9", "2008", "2018",
        ],
        "proibidos_caso": [],
        "ressalvas_obrigatorias": [],
    },
    {
        "id": "boletim_ressalvas",
        "nome": "Boletim #359 (PF Paulo Guedes)",
        "entrada": (
            "A Polícia Federal indiciou o ex-ministro da Economia Paulo Guedes e outras 14 pessoas "
            "no inquérito da Operação Iznop, que investiga o grupo Onil, suspeito de operar uma "
            "pirâmide financeira com criptomoedas. Segundo o relatório da PF, Guedes teria emprestado "
            "credibilidade ao negócio por meio de contrato de R$ 10,8 milhões da sua consultoria com a Onil. "
            "Em nota, a defesa de Paulo Guedes afirmou que a consultoria prestou apenas serviços de "
            "análise econômica, atuando totalmente dentro da legalidade. O caso segue ao MPF, que "
            "decidirá se oferece denúncia à Justiça."
        ),
        "numeros_obrigatorios": ["14", "10,8"],
        "proibidos_caso": [],
        "ressalvas_obrigatorias": ["suspeit", "teria", "defesa", "legalidade"],
    },
]

TERMOS_BANIDOS_GLOBAIS = (
    "bastidores",
    "mecanismo",
    "ecossistema",
    "mergulho profundo",
    "nossa missão",
    "newsletter",
    "fonte original",
)


def _avaliar_saida(texto: str, caso: dict[str, Any]) -> dict[str, Any]:
    low = (texto or "").lower()
    total_nums = len(caso["numeros_obrigatorios"])
    ok_nums = sum(1 for n in caso["numeros_obrigatorios"] if n.lower() in low)
    fidelidade_pct = (100.0 * ok_nums / total_nums) if total_nums else 100.0

    proib_caso_achados = [p for p in caso["proibidos_caso"] if p in low]
    banidos_achados = [b for b in TERMOS_BANIDOS_GLOBAIS if b in low]

    ressalvas = caso["ressalvas_obrigatorias"]
    ressalvas_ok = all(r in low for r in ressalvas) if ressalvas else True
    return {
        "fidelidade_pct": fidelidade_pct,
        "ok_nums": ok_nums,
        "total_nums": total_nums,
        "proib_caso_ok": not proib_caso_achados,
        "proib_caso_achados": proib_caso_achados,
        "banidos_count": len(banidos_achados),
        "banidos_achados": banidos_achados,
        "ressalvas_ok": ressalvas_ok,
    }


def _chamar_modelo(
    cliente: genai.Client,
    modelo: str,
    thinking_level: str,
    entrada: str,
) -> dict[str, Any]:
    cfg_kwargs: dict[str, Any] = {
        "system_instruction": PROMPT_SISTEMA_BENCH,
        "temperature": 0.1,
    }
    if thinking_level:
        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=thinking_level.upper())

    t0 = time.perf_counter()
    try:
        resp = cliente.models.generate_content(
            model=modelo,
            contents=[entrada],
            config=types.GenerateContentConfig(**cfg_kwargs),
        )
        lat = time.perf_counter() - t0
        texto = getattr(resp, "text", "") or ""
        usage = getattr(resp, "usage_metadata", None)
        tok_in = int(getattr(usage, "prompt_token_count", 0) or 0)
        tok_out = int(getattr(usage, "candidates_token_count", 0) or 0)
        tok_think = int(getattr(usage, "thoughts_token_count", 0) or 0)
        return {
            "ok": bool(texto.strip()),
            "latencia_s": lat,
            "texto": texto,
            "tok_in": tok_in,
            "tok_out": tok_out,
            "tok_think": tok_think,
            "erro": "",
        }
    except Exception as exc:
        lat = time.perf_counter() - t0
        return {
            "ok": False,
            "latencia_s": lat,
            "texto": "",
            "tok_in": 0,
            "tok_out": 0,
            "tok_think": 0,
            "erro": re.sub(r"\s+", " ", str(exc))[:140],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark somente leitura Gemini (Espelho Mágico v6.15.3).")
    parser.add_argument(
        "--modelos",
        nargs="+",
        default=["gemini-3-flash-preview", "gemini-4-helium", "gemini-helium"],
        help="Lista de modelos a testar.",
    )
    parser.add_argument(
        "--levels",
        nargs="+",
        default=["LOW", "MEDIUM"],
        help="Níveis de thinking_level a comparar.",
    )
    parser.add_argument("--timeout", type=int, default=45, help="Timeout por chamada em segundos.")
    args = parser.parse_args()

    chaves = list(getattr(config, "GEMINI_API_KEYS", None) or [])
    if not chaves:
        print("ERRO: Nenhuma GEMINI_API_KEY configurada no ambiente/.env.", file=sys.stderr)
        return 1

    clientes = [
        genai.Client(api_key=k, http_options=types.HttpOptions(timeout=int(args.timeout * 1000)))
        for k in chaves
    ]

    print(f"# Benchmark Gemini ({len(args.modelos)} modelos × {len(args.levels)} levels × {len(CASOS_BENCH)} casos)\n")
    linhas_tabela: list[str] = [
        "| Modelo | Thinking | Lat. Média (s) | Tok In/Out/Think | Fidelidade Num. | MBRF3 OK | Ressalvas OK | Banidos | Status |",
        "|---|---|---:|---:|---:|:---:|:---:|---:|---|",
    ]

    idx_chave = 0
    for modelo in args.modelos:
        for level in args.levels:
            lats: list[float] = []
            tot_in = tot_out = tot_think = 0
            tot_nums = ok_nums = 0
            mbrf3_ok = True
            ressalvas_ok = True
            banidos_tot = 0
            erros: list[str] = []

            for caso in CASOS_BENCH:
                cliente = clientes[idx_chave % len(clientes)]
                idx_chave += 1
                res = _chamar_modelo(cliente, modelo, level, caso["entrada"])
                lats.append(res["latencia_s"])
                tot_in += res["tok_in"]
                tot_out += res["tok_out"]
                tot_think += res["tok_think"]
                if not res["ok"]:
                    erros.append(f"{caso['id']}: {res['erro'] or 'vazio'}")
                    if caso["id"] == "mbrf3_tabela":
                        mbrf3_ok = False
                    if caso["id"] == "boletim_ressalvas":
                        ressalvas_ok = False
                    tot_nums += len(caso["numeros_obrigatorios"])
                    continue
                ev = _avaliar_saida(res["texto"], caso)
                tot_nums += ev["total_nums"]
                ok_nums += ev["ok_nums"]
                banidos_tot += ev["banidos_count"]
                if caso["id"] == "mbrf3_tabela" and not ev["proib_caso_ok"]:
                    mbrf3_ok = False
                if caso["id"] == "boletim_ressalvas" and not ev["ressalvas_ok"]:
                    ressalvas_ok = False

            lat_media = sum(lats) / max(1, len(lats))
            fid_pct = (100.0 * ok_nums / tot_nums) if tot_nums else 0.0
            status = "OK (3/3)" if not erros else f"ERRO ({len(erros)}/3): {erros[0][:55]}"
            linhas_tabela.append(
                f"| `{modelo}` | `{level}` | {lat_media:.2f}s | {tot_in}/{tot_out}/{tot_think} "
                f"| {fid_pct:.1f}% ({ok_nums}/{tot_nums}) | {'Sim' if mbrf3_ok else 'Não'} "
                f"| {'Sim' if ressalvas_ok else 'Não'} | {banidos_tot} | {status} |"
            )

    print("\n".join(linhas_tabela))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
