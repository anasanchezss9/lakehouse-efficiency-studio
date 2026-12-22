"""
Desinstalação: remove as views da camada de fontes e, no demo, os recursos reais criados pelo
demo (só os que têm a tag les_demo=true). Mantém a trilha de auditoria por padrão.
O app em si sai com `databricks bundle destroy -t <alvo>`.

Com --tudo, remove também o que a instalação criou: os schemas do produto (só os que têm o comentário
"Lakehouse Efficiency Studio" que o prereqs grava, com tudo dentro, inclusive a auditoria), os grupos do
produto, o secret scope do executor, o SP executor e o experimento do MLflow. --conferir só lista o que
ainda existe (app, schemas, grupos, secret scope, SPs e experimento) e sai com código 1 se sobrar algo.

Uso: python install/uninstall.py --profile <perfil> [--config <arquivo>] [--apagar-auditoria | --tudo] [--yes]
     python install/uninstall.py --profile <perfil> [--config <arquivo>] --conferir
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from comum import ROOT, Sql, client, info, load_cfg, ok, warn

import sources  # noqa: E402

COMENTARIO = "Lakehouse Efficiency Studio"


def schemas_produto(cfg: dict) -> list[str]:
    keys = ["schema_fontes", "schema_app", "schema_controle"]
    if cfg["modo"] == "demo":
        keys += ["schema_fontes_real", "schema_sintetico"]
    return [cfg[k] for k in keys if cfg.get(k)]


def _schema_existe(sql: Sql, cfg: dict, sc: str) -> tuple[bool, str]:
    try:
        rows = sql(f"DESCRIBE SCHEMA EXTENDED `{cfg['catalogo_app']}`.`{sc}`")
    except RuntimeError:
        return False, ""
    d = {(r.get("database_description_item") or r.get("info_name") or ""): (r.get("database_description_value") or r.get("info_value") or "")
         for r in rows}
    return True, d.get("Comment") or d.get("Description") or ""


def _grupo(w, nome: str):
    found = list(w.groups.list(filter=f'displayName eq "{nome}"'))
    return found[0] if found else None


def _sp(w, nome: str):
    out = w.api_client.do("GET", "/api/2.0/preview/scim/v2/ServicePrincipals", query={"filter": f'displayName eq "{nome}"'})
    res = out.get("Resources") or []
    return res[0] if res else None


def _experimento(w, cfg: dict) -> str | None:
    eid = str(cfg.get("mlflow_experimento_id") or "")
    if not eid:
        return None
    try:
        exp = w.api_client.do("GET", "/api/2.0/mlflow/experiments/get", query={"experiment_id": eid})["experiment"]
        return eid if exp.get("lifecycle_stage") != "deleted" else None
    except Exception:  # noqa: BLE001 - não existe mais
        return None


def _pasta_experimento(w, cfg: dict) -> str | None:
    """Pasta padrão do experimento criada pelo prereqs (/Users/<instalador>/<app_nome>), quando existe."""
    if cfg.get("mlflow_experimento") or cfg["app_nome"] == "lakehouse-efficiency-studio":
        return None
    pasta = f"/Users/{w.current_user.me().user_name}/{cfg['app_nome']}"
    try:
        w.workspace.get_status(pasta)
        return pasta
    except Exception:  # noqa: BLE001
        return None


def conferir(w, sql: Sql, cfg: dict) -> int:
    """O que a instalação criou e ainda existe."""
    sobra: list[str] = []
    try:
        app = w.apps.get(cfg["app_nome"])
        sobra.append(f"app {app.name} ({app.service_principal_name or app.service_principal_client_id}): "
                     "rode `databricks bundle destroy`")
    except Exception:  # noqa: BLE001
        ok(f"app {cfg['app_nome']}: não existe")
    for sc in schemas_produto(cfg):
        existe, _ = _schema_existe(sql, cfg, sc)
        (sobra.append(f"schema {cfg['catalogo_app']}.{sc}") if existe else ok(f"schema {cfg['catalogo_app']}.{sc}: não existe"))
    for nome in cfg["grupos"].values():
        (sobra.append(f"grupo {nome}") if _grupo(w, nome) else ok(f"grupo {nome}: não existe"))
    scope = cfg["executor"].get("secret_scope")
    if scope:
        (sobra.append(f"secret scope {scope}") if scope in {s.name for s in w.secrets.list_scopes()}
         else ok(f"secret scope {scope}: não existe"))
    nome_sp = cfg["executor"].get("nome")
    if nome_sp:
        (sobra.append(f"SP executor {nome_sp}") if _sp(w, nome_sp) else ok(f"SP executor {nome_sp}: não existe"))
    eid = _experimento(w, cfg)
    if cfg.get("mlflow_experimento_id"):
        (sobra.append(f"experimento do MLflow {eid}") if eid else ok(f"experimento {cfg['mlflow_experimento_id']}: removido"))
    pasta = _pasta_experimento(w, cfg)
    if pasta:
        sobra.append(f"pasta {pasta}")
    for s in sobra:
        warn(f"ainda existe: {s}")
    if not sobra:
        ok("nada da instalação ficou para trás")
    return 1 if sobra else 0


def tudo(w, sql: Sql, cfg: dict) -> None:
    for sc in schemas_produto(cfg):
        existe, comentario = _schema_existe(sql, cfg, sc)
        if not existe:
            continue
        if COMENTARIO not in comentario:
            warn(f"{cfg['catalogo_app']}.{sc} não tem o comentário '{COMENTARIO}' do prereqs: não foi criado pelo instalador, "
                 "fica (remova à mão se for do produto)")
            continue
        sql(f"DROP SCHEMA IF EXISTS `{cfg['catalogo_app']}`.`{sc}` CASCADE")
        ok(f"schema {cfg['catalogo_app']}.{sc} removido (com as tabelas, inclusive a auditoria)")
    for papel, nome in cfg["grupos"].items():
        g = _grupo(w, nome)
        if g:
            w.groups.delete(g.id)
            ok(f"grupo {nome} ({papel}) removido")
    scope = cfg["executor"].get("secret_scope")
    if scope and scope in {s.name for s in w.secrets.list_scopes()}:
        w.secrets.delete_scope(scope)
        ok(f"secret scope {scope} removido")
    nome_sp = cfg["executor"].get("nome")
    sp = _sp(w, nome_sp) if nome_sp else None
    if sp:
        w.api_client.do("DELETE", f"/api/2.0/preview/scim/v2/ServicePrincipals/{sp['id']}")
        ok(f"SP executor {nome_sp} removido do workspace (em workspaces remotos e na conta, remova pelo console da conta)")
    eid = _experimento(w, cfg)
    if eid:
        w.api_client.do("POST", "/api/2.0/mlflow/experiments/delete", body={"experiment_id": eid})
        ok(f"experimento do MLflow {eid} removido")
    pasta = _pasta_experimento(w, cfg)
    if pasta and not [o for o in w.workspace.list(pasta) if not str(o.path).endswith("/traces")]:
        w.workspace.delete(pasta, recursive=True)
        ok(f"pasta {pasta} removida")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile")
    ap.add_argument("--config", help="arquivo de configuração (padrão: config/lakehouse-efficiency-studio.yaml)")
    ap.add_argument("--apagar-auditoria", action="store_true")
    ap.add_argument("--tudo", action="store_true", help="remove também schemas, grupos, secret scope, SP executor e experimento")
    ap.add_argument("--conferir", action="store_true", help="só lista o que a instalação criou e ainda existe")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    cfg = load_cfg(a.config)
    w = client(a.profile)
    sql = Sql(w, cfg["warehouse_id"])
    if a.conferir:
        return conferir(w, sql, cfg)
    if a.tudo and cfg["modo"] == "demo":
        warn("--tudo não roda em modo demo (os schemas les_demo* e os grupos são compartilhados pela instância de demonstração)")
        return 2
    alvo = ("as views de fontes, os schemas do produto (com a auditoria), os grupos, o secret scope, o SP executor e o "
            "experimento do MLflow") if a.tudo else "as views de fontes e os recursos do demo"
    if not a.yes and input(f"Remover {alvo} de {w.config.host}? [s/N] ").lower() not in ("s", "sim"):
        return 1
    for k in ("schema_fontes", "schema_fontes_real"):
        if not cfg.get(k) or (k == "schema_fontes_real" and cfg["modo"] != "demo"):
            continue
        for nome in sources.SYSTEM:
            sql.try_(f"DROP VIEW IF EXISTS `{cfg['catalogo_app']}`.`{cfg[k]}`.`{nome}`")
    ok("views de fontes removidas")
    estado = os.path.join(ROOT, "demo", "estado_demo.json")
    if cfg["modo"] == "demo" and os.path.exists(estado):
        with open(estado, encoding="utf-8") as f:
            e = json.load(f)
        c = w.clusters.get(e["cluster_id"])
        if (c.custom_tags or {}).get("les_demo") == "true":
            w.clusters.permanent_delete(e["cluster_id"])
            ok(f"cluster do demo {e['cluster_id']} removido")
        j = w.jobs.get(int(e["job_id"]))
        if (j.settings.tags or {}).get("les_demo") == "true":
            w.jobs.delete(int(e["job_id"]))
            ok(f"job do demo {e['job_id']} removido")
        if e.get("warehouse_id"):
            wh = w.api_client.do("GET", f"/api/2.0/sql/warehouses/{e['warehouse_id']}")
            if {t["key"]: t.get("value") for t in (wh.get("tags") or {}).get("custom_tags", [])}.get("les_demo") == "true":
                w.api_client.do("DELETE", f"/api/2.0/sql/warehouses/{e['warehouse_id']}")
                ok(f"warehouse do demo {e['warehouse_id']} removido")
        # Tabela e schema do demo: só se ainda tiverem a tag les_demo (conferida no information_schema).
        if e.get("tabela_quarentena"):
            c, sc, t = e["tabela_quarentena"].split(".")
            tag = sql(f"SELECT tag_value FROM `{c}`.information_schema.table_tags WHERE schema_name = '{sc}' "
                      f"AND table_name = '{t}' AND tag_name = 'les_demo'")
            if tag and tag[0]["tag_value"] == "true":
                sql(f"DROP TABLE IF EXISTS `{c}`.`{sc}`.`{t}`")
                ok(f"tabela do demo {e['tabela_quarentena']} removida")
        if e.get("schema_po"):
            c, sc = e["schema_po"].split(".")
            tag = sql(f"SELECT tag_value FROM `{c}`.information_schema.schema_tags WHERE schema_name = '{sc}' AND tag_name = 'les_demo'")
            if tag and tag[0]["tag_value"] == "true":
                sql(f"DROP SCHEMA IF EXISTS `{c}`.`{sc}` CASCADE")
                ok(f"schema do demo {e['schema_po']} removido")
        info("o job de regeneração e o app saem com `databricks bundle destroy`")
    if a.tudo:
        tudo(w, sql, cfg)
        info("o app e os jobs do bundle saem com `databricks bundle destroy`; confira com --conferir")
        return 0
    if a.apagar_auditoria:
        for t in ("auditoria", "mudancas", "achados", "scans"):
            sql.try_(f"DROP TABLE IF EXISTS `{cfg['catalogo_app']}`.`{cfg['schema_app']}`.`{t}`")
        warn("tabelas de auditoria e snapshots removidas")
    else:
        ok("auditoria mantida")
    return 0


if __name__ == "__main__":
    sys.exit(main())
