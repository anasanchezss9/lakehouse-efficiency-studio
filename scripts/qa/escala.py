"""
QA do LES em escala de cliente grande: multiplica uma análise real (do app local) até o volume do maior cliente
(~10 mil achados, 16 workspaces, 3 mil tabelas, milhares de nós na tempestividade) e mede, dentro do processo, as
rotas que a tela chama. O que passa de ~30 s no contêiner do Apps (CPU menor que a do Mac) cai no tempo limite do proxy.

  # pacote SEM anonimização do app local (traz achados, tabelas e a tempestividade inteira):
  curl -s -o /tmp/pacote.zip "localhost:8765/api/export/pacote?fonte=sintetico&anonimizar=false"
  python scripts/qa/escala.py --pacote /tmp/pacote.zip --achados 10000 --workspaces 16

Imprime o tempo de cada rota e o fator de segurança: o tempo local × --fator-cpu (padrão 3) tem que ficar abaixo de 30 s.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))
os.environ["LES_STORE"] = "memory"
os.environ.pop("DATABRICKS_APP_NAME", None)


def ampliar(scan: dict, n_achados: int, n_ws: int, n_tabelas: int) -> dict:
    s = copy.deepcopy(scan)
    base_ws = list(dict.fromkeys(str(f["workspace_id"]) for f in s["findings"])) or ["1"]
    wss = [str(9000000000000000 + i) for i in range(n_ws)]
    fs, i = [], 0
    while len(fs) < n_achados:
        for f in scan["findings"]:
            if len(fs) >= n_achados:
                break
            g = copy.deepcopy(f)
            w = wss[i % n_ws]
            g["id"] = f"{f['id'][:8]}{i:08x}"
            g["workspace_id"], g["workspace_nome"] = w, f"ws-escala-{i % n_ws:02d}"
            g["objeto_id"] = f"{f.get('objeto_id')}_{i}"
            g["objeto_nome"] = f"{f.get('objeto_nome')}_{i}"
            for k in ("titulo", "resumo"):
                if isinstance(g.get(k), dict):
                    g[k] = {lg: f"{v} [{i}]" for lg, v in g[k].items()}
            fs.append(g)
            i += 1
    s["findings"] = fs
    s["workspaces"] = wss
    tabs, j = [], 0
    while scan.get("tabelas") and len(tabs) < n_tabelas:
        for t in scan["tabelas"]:
            if len(tabs) >= n_tabelas:
                break
            tabs.append({**t, "tabela": f"{t['tabela']}_{j}", "workspace_id": wss[j % n_ws], "workspace_nome": f"ws-escala-{j % n_ws:02d}"})
            j += 1
    s["tabelas"] = tabs
    from store import somar_totais, totais_tabelas
    tt = totais_tabelas(tabs)
    s["tabelas_totais"] = {"por_ws": tt, "total": somar_totais(tt)}
    t = s.get("tempestividade") or {}
    fluxos = []
    for k in range(max(1, n_ws // max(1, len(base_ws)))):
        for f in t.get("fluxos") or []:
            fluxos.append({**f, "chave": f"{f['chave']}{k:02d}", "workspace_id": wss[k % n_ws], "workspace_nome": f"ws-escala-{k % n_ws:02d}"})
    s["tempestividade"] = {**t, "fluxos": fluxos}
    s["overview"] = {k: v for k, v in (s.get("overview") or {}).items() if k != "gasto_ws"}
    s["scan_id"] = "scan-e5ca1a0000"
    return s


def do_pacote(caminho: str) -> dict:
    """Análise remontada a partir do pacote sem anonimização (achados.json + resumo.json + manifesto.json)."""
    z = zipfile.ZipFile(caminho)
    man, res = json.loads(z.read("manifesto.json")), json.loads(z.read("resumo.json"))
    an = man.get("analise") or {}
    achados = json.loads(z.read("achados.json"))
    for f in achados:  # o pacote tira links e URLs; as rotas da tela esperam os campos
        f.setdefault("link", "")
        f.setdefault("workspace_url", "")
    return {"scan_id": an.get("scan_id") or "scan-pacote", "fonte": an.get("fonte") or "sintetico", "iniciado_em": an.get("iniciado_em"),
            "dias": an.get("dias") or 30, "pessoa_email": "qa@local", "status": res.get("status") or {}, "overview": res.get("overview") or {},
            "findings": achados, "tabelas": res.get("tabelas") or [],
            "tempestividade": res.get("tempestividade") or {}, "inventario": res.get("inventario") or [],
            "workspaces": sorted({str(f["workspace_id"]) for f in achados})}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pacote", help="ZIP de /api/export/pacote?anonimizar=false (recomendado: traz a tempestividade)")
    ap.add_argument("--scan", help="JSON de /api/scan/latest (sem a tempestividade completa)")
    ap.add_argument("--achados", type=int, default=10000)
    ap.add_argument("--workspaces", type=int, default=16)
    ap.add_argument("--tabelas", type=int, default=3000)
    ap.add_argument("--fator-cpu", type=float, default=3.0)
    a = ap.parse_args()
    if a.pacote:
        scan = do_pacote(a.pacote)
    else:
        bruto = json.load(open(a.scan))
        scan = bruto.get("scan") or bruto
    if not scan.get("tempestividade"):
        print("aviso: o /api/scan/latest não traz a tempestividade; o volume do C45 fica de fora")
    import app as A
    from roles import Pessoa
    from store import MemoryStore
    s = ampliar(scan, a.achados, a.workspaces, a.tabelas)
    fonte = s.get("fonte") or "sintetico"
    st = MemoryStore()
    st.scans.append(s)
    A.STORE = st
    A.pessoa = lambda request, papel="usuario": Pessoa(email="qa@local", id="1", papeis={"admin", "usuario"})
    A._fonte = lambda v: v or fonte
    ws1 = s["workspaces"][0]
    rotas = [
        ("visão geral (latest)", lambda: A.latest(None, fonte)),
        ("latest com filtro de 1 workspace", lambda: A.latest(None, fonte, ws1)),
        ("tempestividade (lista)", lambda: A.tempestividade(None, fonte)),
        ("CSV de achados", lambda: A.export_csv(None, "pt-BR", fonte)),
        ("CSV da tempestividade", lambda: A.export_tempestividade(None, fonte)),
        ("CSV do inventário", lambda: A.export_inventario(None, fonte)),
        ("pacote ZIP anonimizado (geração)", lambda: A.export_pacote(None, fonte=fonte, anonimizar=True, lang="pt-BR")),
    ]
    print(f"escala: {len(s['findings'])} achados, {len(s['workspaces'])} workspaces, {len(s['tabelas'])} tabelas, "
          f"{len(s['tempestividade'].get('fluxos') or [])} fluxos")
    pior = 0
    for nome, fn in rotas:
        t0 = time.time()
        try:
            r = fn()
            tam = len(getattr(r, "body", b"") or json.dumps(r, default=str).encode())
            ok = "ok"
        except Exception as e:  # noqa: BLE001
            tam, ok = 0, f"ERRO {type(e).__name__}: {e}"
        dt = time.time() - t0
        est = dt * a.fator_cpu
        pior = max(pior, est)
        sinal = "ALTA" if est > 30 else ("media" if est > 10 else "ok")
        print(f"  {nome:38s} {dt:6.1f} s local · ~{est:5.0f} s no Apps · {tam / 1e6:6.1f} MB · {sinal} · {ok}")
    return 1 if pior > 30 else 0


if __name__ == "__main__":
    sys.exit(main())
