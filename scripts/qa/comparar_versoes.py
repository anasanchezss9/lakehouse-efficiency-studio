"""
QA do LES: compara duas versões do app sobre a mesma fonte (ex.: a versão anterior num git worktree na porta 8766 e a
nova na 8765, ambas com LES_STORE=memory e uma análise feita em cada). Mostra, por check, achados, economia bruta e
líquida e a parte em confiança baixa, e marca o que mudou mais que --limite (padrão 20%). Mudança grande de valor
entre versões precisa de explicação para o cliente antes de ele ver o número cair ou subir.

  python scripts/qa/comparar_versoes.py --antes http://localhost:8766 --depois http://localhost:8765 --fonte sintetico
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request


def scan(base: str, fonte: str) -> dict:
    with urllib.request.urlopen(f"{base.rstrip('/')}/api/scan/latest?fonte={fonte}", timeout=300) as r:
        s = json.load(r).get("scan")
    if not s:
        sys.exit(f"sem análise em {base} (fonte {fonte})")
    return s


def por_check(s: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    liq = {p["check_id"]: p.get("liquido", 0) for p in (s.get("cascata") or {}).get("passos") or []}
    for f in s.get("findings") or []:
        c = out.setdefault(f["check_id"], {"achados": 0, "bruto": 0.0, "baixa": 0.0, "liquido": liq.get(f["check_id"], 0.0)})
        c["achados"] += 1
        c["bruto"] += f.get("economia_mensal") or 0
        if f.get("confianca") == "baixa":
            c["baixa"] += f.get("economia_mensal") or 0
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--antes", required=True)
    ap.add_argument("--depois", required=True)
    ap.add_argument("--fonte", default="sintetico")
    ap.add_argument("--limite", type=float, default=0.2)
    a = ap.parse_args()
    s0, s1 = scan(a.antes, a.fonte), scan(a.depois, a.fonte)
    k0, k1 = (s0.get("cascata") or {}).get("liquido", 0), (s1.get("cascata") or {}).get("liquido", 0)
    b0, b1 = (s0.get("cascata") or {}).get("fora_confianca_baixa", 0), (s1.get("cascata") or {}).get("fora_confianca_baixa", 0)
    print(f"economia potencial (KPI): {k0:,.0f} -> {k1:,.0f} ({(k1 - k0) / k0 * 100 if k0 else 0:+.0f}%)")
    print(f"fora por confiança baixa: {b0 or 0:,.0f} -> {b1 or 0:,.0f}")
    print(f"achados: {len(s0['findings'])} -> {len(s1['findings'])}\n")
    c0, c1 = por_check(s0), por_check(s1)
    print(f"{'check':6} {'achados':>13} {'bruta':>21} {'líquida (KPI)':>21} {'conf. baixa':>21}")
    alerta = False
    for k in sorted(set(c0) | set(c1)):
        x, y = c0.get(k, {"achados": 0, "bruto": 0, "baixa": 0, "liquido": 0}), c1.get(k, {"achados": 0, "bruto": 0, "baixa": 0, "liquido": 0})
        muda = max(abs(y["liquido"] - x["liquido"]), abs(y["bruto"] - x["bruto"])) > a.limite * max(x["liquido"], x["bruto"], 1) \
            and max(abs(y["liquido"] - x["liquido"]), abs(y["bruto"] - x["bruto"])) > 0.01 * max(k0, 1)
        alerta |= muda
        print(f"{k:6} {x['achados']:>6}->{y['achados']:<6} {x['bruto']:>10,.0f}->{y['bruto']:<10,.0f} "
              f"{x['liquido']:>10,.0f}->{y['liquido']:<10,.0f} {x['baixa']:>10,.0f}->{y['baixa']:<10,.0f}{'  <<< mudou' if muda else ''}")
    if abs(k1 - k0) > a.limite * max(k0, 1):
        print(f"\nKPI mudou mais que {a.limite:.0%}: explique ao cliente (ATUALIZAR.md e mensagem da versão) antes de soltar.")
    return 1 if alerta else 0


if __name__ == "__main__":
    sys.exit(main())
