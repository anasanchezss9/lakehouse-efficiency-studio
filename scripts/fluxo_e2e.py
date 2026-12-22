"""
Teste ponta a ponta contra um app rodando (local ou deployado com um token): análise,
dry-run, aplicar, conferir no workspace e reverter, nos recursos reais do demo.

  python scripts/fluxo_e2e.py --url http://localhost:8765 --profile <perfil>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8765")
    ap.add_argument("--profile", required=True)
    a = ap.parse_args()
    from databricks.sdk import WorkspaceClient
    w = WorkspaceClient(profile=a.profile)
    estado = json.load(open(os.path.join(ROOT, "demo", "estado_demo.json"), encoding="utf-8"))
    s = requests.Session()

    def call(method, path, body=None):
        r = s.request(method, a.url + path, json=body, timeout=120)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:400]}")
        return r.json()

    def job(path, body):
        jid = call("POST", path, body)["job_id"]
        while True:
            time.sleep(1.5)
            j = call("GET", f"/api/jobs/{jid}")
            if j["state"] != "running":
                if j["state"] == "error":
                    raise RuntimeError(j["error"])
                return j["result"]

    ws = [x["workspace_id"] for x in call("GET", "/api/workspaces")]
    print("workspaces:", len(ws))
    print("scan:", job("/api/scan", {"workspaces": ws, "dias": 30}))
    fs = call("GET", "/api/scan/latest")["scan"]["findings"]
    falhas = 0

    def checa(cond, msg):
        nonlocal falhas
        print(("  OK   " if cond else "  FALHA ") + msg)
        falhas += 0 if cond else 1

    # 1. auto-termination no cluster real do demo
    f = next(x for x in fs if x["check_id"] == "C03" and x["objeto_id"] == estado["cluster_id"])
    checa(f["disponibilidade"]["automatico"], "C03 do cluster do demo com automático disponível")
    ch = call("POST", f"/api/findings/{f['id']}/dryrun", {"params": {"minutos": 30}})
    checa(ch["estado"] == "proposta" and not ch["simulado"], f"dry-run real: {ch['diff']}")
    ch = call("POST", f"/api/changes/{ch['change_id']}/confirm", {})
    real = w.clusters.get(estado["cluster_id"])
    checa(ch["estado"] == "aplicada" and real.autotermination_minutes == 30, f"aplicada; no workspace: {real.autotermination_minutes} min, {real.state}")
    ch = call("POST", f"/api/changes/{ch['change_id']}/revert", {})
    real = w.clusters.get(estado["cluster_id"])
    checa(ch["estado"] == "revertida" and real.autotermination_minutes == 0, f"revertida; no workspace: {real.autotermination_minutes} min")

    # 2. pausar o job real que falha
    f = next(x for x in fs if x["check_id"] == "C14" and x["objeto_id"] == estado["job_id"])
    checa(f["disponibilidade"]["automatico"], "C14 nível 1 do job do demo com automático disponível")
    ch = call("POST", f"/api/findings/{f['id']}/dryrun", {})
    checa(ch["estado"] == "proposta" and not ch["simulado"], f"dry-run real do job: {[d['campo'] for d in ch['diff']]}")
    ch = call("POST", f"/api/changes/{ch['change_id']}/confirm", {})
    j = w.jobs.get(int(estado["job_id"]))
    checa(ch["estado"] == "aplicada" and j.settings.schedule.pause_status.value == "PAUSED", f"job pausado: {j.settings.schedule.pause_status}, tags {j.settings.tags}")
    ch = call("POST", f"/api/changes/{ch['change_id']}/revert", {})
    j = w.jobs.get(int(estado["job_id"]))
    checa(ch["estado"] == "revertida" and j.settings.schedule.pause_status.value == "UNPAUSED" and "les-pausado" not in (j.settings.tags or {}),
          f"job reativado: {j.settings.schedule.pause_status}")

    # 3. objeto só sintético: simulado
    f = next(x for x in fs if x["check_id"] == "C03" and x["objeto_id"] != estado["cluster_id"])
    ch = call("POST", f"/api/findings/{f['id']}/dryrun", {"params": {}})
    checa(ch["simulado"], f"C03 sintético ({f['objeto_nome']}) é simulado")
    call("POST", f"/api/changes/{ch['change_id']}/reject", {})

    # 4. bundle: automático indisponível com o motivo
    f = next(x for x in fs if x["check_id"] == "C14" and x["objeto_nome"] == "sync_crm_legado")
    checa(not f["disponibilidade"]["automatico"] and any(m["k"] == "bundle" for m in f["disponibilidade"]["motivos"]),
          "job de bundle só com passo a passo")

    # 5. guia e explicação com IA
    g = job(f"/api/findings/{f['id']}/guide", {"lang": "pt-BR"})
    checa("## 3." in g["markdown"], f"guia gerado (template {g['template']}, IA {g['ia']})")
    e = job(f"/api/findings/{f['id']}/explain", {"lang": "en"})
    checa(bool(e["explicacao"]), f"explicação em inglês: {e['explicacao'][:90]}…")
    aud = call("GET", "/api/audit")
    checa(any(x["evento"] == "aplicada" and x["executor"] for x in aud), f"auditoria com {len(aud)} eventos")
    print("falhas:", falhas)
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
