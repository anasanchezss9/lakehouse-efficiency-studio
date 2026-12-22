"""
Validação das regras sobre os dados sintéticos do preset, só leitura: o gerador monta cada
tabela sintética como CTE (demo/gerar_sintetico.py, DestinoCte) e cada regra roda numa única
consulta SELECT no warehouse. Nada é criado, alterado ou apagado no workspace.

  python scripts/validar_sintetico.py --profile <perfil> [--checks C09,C32] [--json saida.json]

Serve para conferir, antes de regenerar o demo, que o SQL do gerador e das regras roda e que
cada cenário do preset produz o achado esperado (e a soma da cascata).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, os.path.join(ROOT, "demo"))
os.environ.setdefault("LES_STORE", "memory")

import adapters  # noqa: E402
import config  # noqa: E402
import gerar_sintetico as gen  # noqa: E402
import rules  # noqa: E402
from core import Reader  # noqa: E402
from rules.cascata import cascata  # noqa: E402
from sources import SYSTEM  # noqa: E402

ESTADO_PADRAO = {"cluster_id": "1124-000000-lesdemo0", "job_id": "669300000000001", "warehouse_id": "les-wh-real",
                 "tabela_quarentena": "", "schema_po": "", "workspace_id": "1234567890123456",
                 "workspace_url": "https://hub.example.cloud.databricks.com"}


def estado_demo() -> dict:
    for p in (os.path.join(ROOT, "demo", "estado_demo.json"),
              os.path.join(ROOT, "..", "lakehouse-efficiency-studio", "demo", "estado_demo.json")):
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    return dict(ESTADO_PADRAO)


def inline(statement: str, prefixo: str, schema_ref: str) -> str:
    """Troca as views da camada de fontes pelas CTEs do gerador e junta as CTEs ao WITH da regra."""
    for nome in SYSTEM:
        statement = statement.replace(f"{schema_ref}`{nome}`", f"les_{nome}")
    corpo = "\n".join(line for line in statement.splitlines() if not line.strip().startswith("--")).strip()
    if re.match(r"(?i)^WITH\s", corpo):
        return f"WITH {prefixo},\n{corpo[4:].lstrip()}"
    return f"WITH {prefixo}\n{corpo}"


class CteReader(Reader):
    def __init__(self, cfg: dict, prefixo: str):
        super().__init__(cfg["warehouse_id"], cfg.get("llm_endpoint", ""))
        self.prefixo = prefixo
        self.ref = f"`{cfg['catalogo_app']}`.`{cfg['schema_fontes']}`."

    def sql(self, statement, params=None, timeout_s=400):
        assert re.match(r"(?is)^\s*(--[^\n]*\n\s*)*(WITH|SELECT|\()", statement), "só leitura"
        return super().sql(inline(statement, self.prefixo, self.ref), params, timeout_s)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--checks", default="")
    ap.add_argument("--dias", type=int, default=30)
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    os.environ["LES_PROFILE"] = a.profile
    cfg = config.load(os.path.join(ROOT, "config", "lakehouse-efficiency-studio.yaml"))
    th = config.thresholds_com(cfg)
    _, p = gen.carregar_preset(cfg)
    p = gen.resolve(p, estado_demo())
    d = gen.DestinoCte()
    gen.gerar(d, p, cfg)
    r = CteReader(cfg, d.prefixo())
    ws = {str(w["id"]): {"workspace_name": w["nome"], "workspace_url": w.get("url") or "",
                         "hub": str(w["id"]) == str(p["ws_ids"]["hub"])} for w in p["workspaces"]}
    ctx = rules.Ctx(cfg, th, adapters.para(cfg["cloud"]), ws, a.dias, "sintetico")
    filtro = {c.strip().upper() for c in a.checks.split(",") if c.strip()}
    regras = [x for x in rules.ALL_RULES if not filtro or x.id in filtro]
    t0 = time.time()
    res = rules.run_rules(r, ctx, regras)
    print(f"preset {p['nome']}: {len(ws)} workspaces, {a.dias} dias, {len(regras)} regras, {time.time() - t0:.0f}s")
    for cid, st in sorted(res["status"].items()):
        linhas = f" ({st['linhas']} linhas)" if "linhas" in st else ""
        print(f"  {cid}: {st['status']:<10} {st['achados']:>4} achados{linhas} {st['seg']:>6}s {st.get('erro', '')[:300]}")
    by: dict[str, list] = {}
    for f in res["findings"]:
        by.setdefault(f["check_id"], []).append(f)
    for cid, fs in sorted(by.items()):
        print(f"  {cid}: {len(fs)} achado(s)")
        for f in sorted(fs, key=lambda x: -x["economia_mensal"])[:6]:
            print(f"      - [{f['severidade']}] {f['titulo']['pt-BR'][:100]} · {f['economia_mensal']:.0f} {cfg['moeda']}/mês")
    for x in (ctx.saidas.get("C45") or {}).get("fluxos") or []:
        b = x.get("binding") or {}
        print(f"  C45 fluxo [{x['status']}] {x['produtor_nome']}: atual {x['cad_atual_min']} · necessária {x['necessaria_min']} · "
              f"sugestão {x['sugestao_min']} · {x['economia_mensal']:.0f} {cfg['moeda']}/mês · {x['confianca']} · "
              f"limita: {b.get('subtipo', '—')} {b.get('nome', '—')}")
    n = rules.checks5.conciliar(res["findings"], (ctx.saidas.get("C45") or {}).get("fluxos") or [])
    print(f"  C45 conciliou {n} achado(s) de C06/C07/C22 que quebrariam um consumidor")
    n = rules.checks6.conciliar_c61(res["findings"])
    print(f"  C61 conciliou {n} achado(s) do C02 (jobs curtos saem do C02)")
    cas = cascata(res["findings"])
    print(f"  cascata: somado {cas['bruto']:.0f} · líquido {cas['liquido']:.0f} · sobreposição {cas['sobreposicao']:.0f} {cfg['moeda']}/mês")
    for passo in cas["passos"]:
        print(f"      {passo['check_id']}: {passo['bruto']:.0f} -> {passo['liquido']:.0f} ({passo['achados']})")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"status": res["status"], "findings": res["findings"], "cascata": cas,
                       "raw": {k: {q: v[:200] for q, v in rows.items()} for k, rows in res["raw"].items()}},
                      f, ensure_ascii=False, default=str, indent=1)
    return 0 if all(s["status"] == "ok" for s in res["status"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
