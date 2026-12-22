"""
Validação das regras no workspace (só leitura), antes do deploy.

  python scripts/validar_regras.py --profile <perfil>            # roda a análise sobre a camada de fontes
  python scripts/validar_regras.py --profile <perfil> --sistema  # roda o SQL direto nas system tables reais
                                                                  # (confere colunas; não grava nada)
"""

from __future__ import annotations

import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
os.environ.setdefault("LES_STORE", "memory")

import adapters  # noqa: E402
import config  # noqa: E402
import rules  # noqa: E402
from core import Reader  # noqa: E402
from rules import engine  # noqa: E402
from sources import SYSTEM  # noqa: E402


class SistemaReader(Reader):
    """Troca as views da camada de fontes pelas system tables, para validar as colunas reais."""

    def __init__(self, cfg, *a):
        super().__init__(*a)
        self.prefix = f"`{cfg['catalogo_app']}`.`{cfg['schema_fontes']}`."

    def sql(self, statement, params=None, timeout_s=240):
        for nome, tabela in SYSTEM.items():
            statement = statement.replace(f"{self.prefix}`{nome}`", tabela)
        return super().sql(statement, params, timeout_s)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--sistema", action="store_true")
    ap.add_argument("--fonte", choices=["sintetico", "real"], default="sintetico")
    ap.add_argument("--todos", action="store_true", help="na fonte real, todos os workspaces da conta (padrão: só o hub)")
    ap.add_argument("--dias", type=int, default=30)
    ap.add_argument("--workspaces", default="", help="IDs separados por vírgula (padrão: só o hub)")
    ap.add_argument("--checks", default="", help="IDs separados por vírgula (padrão: todos)")
    a = ap.parse_args()
    os.environ["LES_PROFILE"] = a.profile
    cfg = config.load()
    r = (SistemaReader(cfg, cfg["warehouse_id"], cfg["llm_endpoint"]) if a.sistema
         else Reader(cfg["warehouse_id"], cfg["llm_endpoint"]))
    ws_rows = r.sql(engine.render("workspaces.sql", cfg, a.fonte))
    print(f"workspaces na fonte {a.fonte}: {len(ws_rows)}")
    if a.workspaces:
        pedidos = {w.strip() for w in a.workspaces.split(",") if w.strip()}
        ws_rows = [w for w in ws_rows if str(w["workspace_id"]) in pedidos]
    elif a.sistema or (a.fonte == "real" and not a.todos):
        hub = [w for w in ws_rows if (w.get("workspace_url") or "").rstrip("/").replace("https://", "") == cfg["workspace_hub"].replace("https://", "")] or ws_rows[:1]
        ws_rows = hub
    ws = {str(w["workspace_id"]): w for w in ws_rows}
    print(f"{'system tables reais' if a.sistema else 'camada de fontes'}: {len(ws)} workspace(s), {a.dias} dias")
    nuvem = adapters.cloud_do_host(cfg["workspace_hub"]) if a.fonte == "real" else cfg["cloud"]
    ctx = rules.Ctx(cfg, config.thresholds_com(cfg), adapters.para(nuvem), ws, a.dias, a.fonte)
    filtro = {c.strip().upper() for c in a.checks.split(",") if c.strip()}
    t0 = time.time()
    res = rules.run_rules(r, ctx, [x for x in rules.ALL_RULES if not filtro or x.id in filtro])
    for cid, st in res["status"].items():
        linhas = f" ({st['linhas']} linhas)" if "linhas" in st else ""
        print(f"  {cid}: {st['status']:<10} {st['achados']:>4} achados{linhas}  {st['seg']:>5}s  {st.get('erro', '')[:160]}")
    by = {}
    for f in res["findings"]:
        by.setdefault(f["check_id"], []).append(f)
    for cid, fs in sorted(by.items()):
        top = sorted(fs, key=lambda f: -f["economia_mensal"])[:3]
        print(f"  {cid}: {len(fs)} | " + " ; ".join(f"{f['objeto_nome'][:40]} {f['economia_mensal']:.0f}" for f in top))
        if a.fonte == "real":
            for f in fs[:6]:
                print(f"      - {f['titulo']['pt-BR'][:110]} · {f['economia_mensal']:.0f} {cfg['moeda']}/mês")
    auto = [f for f in res["findings"] if f.get("acao")]
    print(f"  com ação no catálogo: {len(auto)} · total {time.time() - t0:.0f}s")
    return 0 if all(s["status"] == "ok" for s in res["status"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
