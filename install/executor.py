"""
SP executor (design, seções 4.4, 4.5 e install/executor.md).

Cria (ou reaproveita) o service principal de execução, gera um segredo OAuth de validade
curta, guarda no secret scope do app e grava o application ID na configuração. O SP fica
como usuário comum do workspace (sem admin) e recebe CAN_MANAGE só nos objetos aprovados:
no demo, apenas nos recursos criados pelo próprio demo (tag les_demo=true).

Uso:
  python install/executor.py --profile <perfil> [--dias-segredo 30] [--rotacionar]
  python install/executor.py --profile <perfil> --validar     # só emite o token e confere
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

import requests
import yaml

from comum import APP_CONFIG, ATIVO, ROOT, client, info, load_cfg, ok, warn


def find_sp(w, nome: str):
    out = w.api_client.do("GET", "/api/2.0/preview/scim/v2/ServicePrincipals", query={"filter": f'displayName eq "{nome}"'})
    res = out.get("Resources") or []
    return res[0] if res else None


def gravar_client_id(cid: str) -> None:
    """Application ID do executor (não é segredo) no arquivo de configuração em uso e no app/les_config.yaml."""
    with open(ATIVO["config"], encoding="utf-8") as f:
        raw = f.read()
    with open(ATIVO["config"], "w", encoding="utf-8") as f:
        f.write(re.sub(r'(\n  client_id: )"[^"]*"', rf'\g<1>"{cid}"', raw))
    if os.path.exists(APP_CONFIG):
        with open(APP_CONFIG, encoding="utf-8") as f:
            cab, data = f.readline(), yaml.safe_load(f)
        data["executor"]["client_id"] = cid
        with open(APP_CONFIG, "w", encoding="utf-8") as f:
            f.write(cab)
            yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)


def validar(host: str, cid: str, secret: str) -> bool:
    r = requests.post(f"{host}/oidc/v1/token", auth=(cid, secret),
                      data={"grant_type": "client_credentials", "scope": "all-apis"}, timeout=30)
    if r.status_code >= 400:
        warn(f"token em {host}: {r.status_code} {r.text[:200]}")
        return False
    tok = r.json()["access_token"]
    me = requests.get(f"{host}/api/2.0/preview/scim/v2/Me", headers={"Authorization": f"Bearer {tok}"}, timeout=30).json()
    grupos = [g.get("display") for g in me.get("groups", [])]
    if "admins" in grupos:
        warn(f"o SP executor é admin em {host}: remova do grupo admins (o design exige usuário comum)")
        return False
    ok(f"token emitido em {host}; SP executor sem perfil de admin (grupos: {grupos or '—'})")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile")
    ap.add_argument("--config", help="arquivo de configuração (padrão: config/lakehouse-efficiency-studio.yaml)")
    ap.add_argument("--dias-segredo", type=int, default=30)
    ap.add_argument("--rotacionar", action="store_true", help="gera um segredo novo mesmo que já exista")
    ap.add_argument("--validar", action="store_true")
    a = ap.parse_args()
    cfg = load_cfg(a.config)
    w = client(a.profile)
    host = w.config.host.rstrip("/")
    ex = cfg["executor"]
    scope, key = ex["secret_scope"], ex["secret_key"]

    print(f"\nSP executor {ex['nome']} em {host}")
    sp = find_sp(w, ex["nome"])
    if not sp:
        sp = w.api_client.do("POST", "/api/2.0/preview/scim/v2/ServicePrincipals", body={
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServicePrincipal"], "displayName": ex["nome"], "active": True,
            "entitlements": [{"value": "workspace-access"}, {"value": "databricks-sql-access"}]})
        ok(f"service principal criado: {sp['applicationId']}")
    else:
        ok(f"service principal já existe: {sp['applicationId']}")
    cid = sp["applicationId"]
    # databricks-sql-access: exigido pelas APIs de warehouse e de SQL (auto-stop e quarentena). Sem acesso ao console.
    ents = {e["value"] for e in sp.get("entitlements") or []}
    if "databricks-sql-access" not in ents:
        w.api_client.do("PATCH", f"/api/2.0/preview/scim/v2/ServicePrincipals/{sp['id']}", body={
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "add", "path": "entitlements", "value": [{"value": "databricks-sql-access"}]}]})
        ok("entitlement databricks-sql-access concedido ao executor")
    gravar_client_id(cid)
    ok("application ID gravado na configuração e no app/les_config.yaml (não é segredo; vale no próximo bundle deploy)")

    tem_segredo = any(k.key == key for k in w.secrets.list_secrets(scope)) if scope in {s.name for s in w.secrets.list_scopes()} else False
    if tem_segredo and not a.validar:
        import base64
        from prereqs import SEGREDO_RESERVADO
        atual = w.api_client.do("GET", "/api/2.0/secrets/get", query={"scope": scope, "key": key}).get("value", "")
        if base64.b64decode(atual).decode(errors="ignore") == SEGREDO_RESERVADO:
            info(f"{scope}/{key} tinha só o valor reservado pelo prereqs (modo automático desligado): gerando o segredo real")
            tem_segredo = False
    if a.validar:
        info("modo --validar: lê o segredo do scope só para emitir o token")
        import base64
        val = w.api_client.do("GET", "/api/2.0/secrets/get", query={"scope": scope, "key": key})["value"]
        return 0 if validar(host, cid, base64.b64decode(val).decode()) else 1

    if tem_segredo and not a.rotacionar:
        ok(f"segredo já guardado em {scope}/{key} (use --rotacionar para trocar)")
        permissoes_demo(w, cid, cfg)
        return 0
    out = w.api_client.do("POST", f"/api/2.0/accounts/servicePrincipals/{sp['id']}/credentials/secrets",
                          body={"lifetime": f"{a.dias_segredo * 86400}s"})
    secret = out["secret"]
    if scope not in {s.name for s in w.secrets.list_scopes()}:
        w.secrets.create_scope(scope)
    w.secrets.put_secret(scope, key, string_value=secret)
    ok(f"segredo OAuth gerado (validade {a.dias_segredo} dias, expira {out.get('expire_time', '?')}) e guardado em {scope}/{key}")
    validar(host, cid, secret)

    permissoes_demo(w, cid, cfg)
    return 0


def permissoes_demo(w, cid: str, cfg: dict) -> None:
    """Em demo, o executor recebe o mínimo e só nos recursos criados pelo demo (tag les_demo=true)."""
    estado = os.path.join(ROOT, "demo", "estado_demo.json")
    if cfg["modo"] != "demo" or not os.path.exists(estado):
        info("produção: conceda CAN_MANAGE só nos clusters, jobs, warehouses e schemas aprovados (ver install/executor.md)")
        return
    with open(estado, encoding="utf-8") as f:
        e = json.load(f)
    acl = lambda nivel: {"access_control_list": [{"service_principal_name": cid, "permission_level": nivel}]}
    w.api_client.do("PATCH", f"/api/2.0/permissions/clusters/{e['cluster_id']}", body=acl("CAN_MANAGE"))
    w.api_client.do("PATCH", f"/api/2.0/permissions/jobs/{e['job_id']}", body=acl("CAN_MANAGE"))
    ok(f"CAN_MANAGE no cluster {e['cluster_id']} e no job {e['job_id']} do demo")
    if e.get("warehouse_id"):
        w.api_client.do("PATCH", f"/api/2.0/permissions/warehouses/{e['warehouse_id']}", body=acl("CAN_MANAGE"))
        ok(f"CAN_MANAGE no warehouse do demo {e['warehouse_id']}")
    # SQL do executor (tags e comentário da quarentena) roda no warehouse do app.
    w.api_client.do("PATCH", f"/api/2.0/permissions/warehouses/{cfg['warehouse_id']}", body=acl("CAN_USE"))
    ok(f"CAN_USE no warehouse do app {cfg['warehouse_id']} (só para executar o SQL das ações)")
    from comum import Sql
    sql, sp, cat = Sql(w, cfg["warehouse_id"]), f"`{cid}`", f"`{cfg['catalogo_app']}`"
    grants = [f"GRANT USE CATALOG ON CATALOG {cat} TO {sp}"]
    if e.get("tabela_quarentena"):
        c, sc, t = e["tabela_quarentena"].split(".")
        grants += [f"GRANT USE SCHEMA ON SCHEMA `{c}`.`{sc}` TO {sp}",
                   f"GRANT SELECT, MODIFY, APPLY TAG ON TABLE `{c}`.`{sc}`.`{t}` TO {sp}"]
    if e.get("schema_po"):
        c, sc = e["schema_po"].split(".")
        grants += [f"GRANT USE SCHEMA, MANAGE ON SCHEMA `{c}`.`{sc}` TO {sp}"]
    for g in grants:
        good, err = sql.try_(g)
        (ok if good else warn)(g.replace(sp, cfg["executor"]["nome"]) + ("" if good else f": {err}"))


if __name__ == "__main__":
    sys.exit(main())
