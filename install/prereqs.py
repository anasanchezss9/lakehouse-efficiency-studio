"""
Pré-requisitos, grants e relatório de permissões efetivas (design, seções 5A.2, 5A.4 e 11).

Uso:
  python install/prereqs.py --profile <perfil> [--yes] [--adicionar-me]   # antes do deploy
  python install/prereqs.py --profile <perfil> --pos-deploy [--yes]       # depois do bundle deploy

Antes do deploy: confere system tables, warehouse, endpoint de LLM e Apps; cria os schemas
(app, controle, fontes e, no demo, sintético), os grupos do produto e as views da camada de
fontes; cria o secret scope do executor; grava app/les_config.yaml.

Depois do deploy: dá ao SP do app (SP leitor) só o mínimo (SELECT nas views de fontes;
USE/SELECT/MODIFY no schema do app e de controle), concede CAN_USE no app só ao grupo de
usuários e CAN_MANAGE ao de admins, e gera o relatório de permissões. Para com código 2 se
achar grant amplo (users / account users) ou escritor inesperado no schema de controle.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

from comum import ROOT, Sql, client, gravar_chave, info, load_cfg, ok, warn, write_app_config

import sources  # noqa: E402 (módulo do app, via sys.path de comum)

AMPLOS = {"users", "account users", "all users"}
SYSTEM_CHECK = ["billing_usage", "list_prices", "clusters", "node_timeline", "jobs", "job_run_timeline",
                "job_task_run_timeline", "pipelines", "table_lineage", "workspaces_latest", "audit", "query_history",
                "served_entities", "endpoint_usage"]
# Sem estas, os checks rodam em modo reduzido (C18/C40 só pelo billing): aviso, não erro.
SYSTEM_OPCIONAIS = {"served_entities", "endpoint_usage"}
# Valor guardado no secret scope quando o modo automático está desligado: o bundle declara o recurso do segredo do
# executor e precisa que a chave exista; sem client_id do executor, o app não usa o segredo.
SEGREDO_RESERVADO = "nao-configurado"


def confirm(msg: str, yes: bool) -> bool:
    if yes:
        return True
    return input(f"  ?  {msg} [s/N] ").strip().lower() in ("s", "sim", "y", "yes")


def fq(cfg: dict, key: str) -> str:
    return f"`{cfg['catalogo_app']}`.`{cfg[key]}`"


def sp_do_app_se_existir(w, cfg: dict) -> str | None:
    try:
        return w.apps.get(cfg["app_nome"]).service_principal_client_id
    except Exception:  # noqa: BLE001 - app ainda não foi criado (antes do primeiro deploy)
        return None


def pre(w, sql: Sql, cfg: dict, yes: bool, add_me: bool) -> None:
    me = w.current_user.me()
    print(f"\nInstalador: {me.user_name} · workspace {w.config.host} · modo {cfg['modo']} · app {cfg['app_nome']}")

    print("\n1. System tables (lidas pelas views de fontes)")
    for nome in SYSTEM_CHECK:
        good, err = sql.try_(f"SELECT 1 FROM {sources.SYSTEM[nome]} LIMIT 1")
        nota = " (opcional: C18/C40 rodam só pelo billing; habilite o schema system.serving)" if nome in SYSTEM_OPCIONAIS else ""
        (ok if good else warn)(f"{sources.SYSTEM[nome]}" + ("" if good else f": {err}{nota}"))

    print("\n2. Warehouse, modelo e Apps")
    try:
        wh = w.warehouses.get(cfg["warehouse_id"])
        ok(f"warehouse {wh.name} ({wh.warehouse_type}, auto-stop {wh.auto_stop_mins} min)")
    except Exception as e:  # noqa: BLE001
        warn(f"warehouse {cfg['warehouse_id']}: {e}")
    try:
        ep = w.serving_endpoints.get(cfg["llm_endpoint"])
        ok(f"endpoint de LLM {ep.name} ({ep.state.ready if ep.state else '?'})")
    except Exception as e:  # noqa: BLE001
        warn(f"endpoint {cfg['llm_endpoint']}: {e} (o app funciona sem IA, com guias só de template)")
    try:
        next(iter(w.apps.list()), None)
        ok("Databricks Apps disponível no workspace")
    except Exception as e:  # noqa: BLE001
        warn(f"Databricks Apps: {e}")

    print("\n3. Schemas do produto")
    keys = ["schema_app", "schema_controle", "schema_fontes"] + (["schema_sintetico"] if cfg["modo"] == "demo" else []) \
        + (["schema_fontes_real"] if cfg["modo"] == "demo" and cfg.get("schema_fontes_real") else [])
    for k in keys:
        good, err = sql.try_(f"DESCRIBE SCHEMA {fq(cfg, k)}")
        if good:
            ok(f"{fq(cfg, k)} já existe")
        elif confirm(f"criar {fq(cfg, k)}?", yes):
            sql(f"CREATE SCHEMA IF NOT EXISTS {fq(cfg, k)} COMMENT 'Lakehouse Efficiency Studio ({k})'")
            ok(f"{fq(cfg, k)} criado")

    print("\n4. Grupos do produto (workspace)")
    for papel, nome in cfg["grupos"].items():
        found = list(w.groups.list(filter=f'displayName eq "{nome}"'))
        g = found[0] if found else None
        if not g and confirm(f"criar o grupo {nome} ({papel})?", yes):
            g = w.groups.create(display_name=nome)
            ok(f"grupo {nome} criado")
        elif g:
            ok(f"grupo {nome} já existe")
        if g and add_me:
            members = {m.value for m in (w.groups.get(g.id).members or [])}
            if me.id not in members:
                w.api_client.do("PATCH", f"/api/2.0/preview/scim/v2/Groups/{g.id}", body={
                    "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                    "Operations": [{"op": "add", "value": {"members": [{"value": me.id}]}}]})
                ok(f"{me.user_name} adicionado a {nome}")

    print("\n5. Camada de fontes (views)")
    origem = "system tables" if cfg["modo"] == "producao" else f"tabelas sintéticas em {fq(cfg, 'schema_sintetico')}"
    info(f"as views apontam para: {origem}")
    for nome in sources.SYSTEM:
        if cfg["modo"] == "demo" and nome not in sources.DEMO_GERADAS:
            continue
        if cfg["modo"] == "demo":
            exists, _ = sql.try_(f"DESCRIBE TABLE {fq(cfg, 'schema_sintetico')}.`{nome}`")
            if not exists:
                warn(f"{nome}: tabela sintética ainda não existe (rode demo/gerar_sintetico.py e repita)")
                continue
        good, err = sql.try_(sources.view_ddl(cfg, nome, leitores=leitores_fontes(w, cfg, me.user_name)))
        (ok if good else warn)(f"view {nome}" + ("" if good else f": {err}"))
    if cfg["modo"] == "producao" and cfg.get("restringir_fontes"):
        info(f"restringir_fontes: as views só devolvem linhas para {', '.join(leitores_fontes(w, cfg, me.user_name))} "
             "(o --pos-deploy inclui o SP do app)")
    if cfg["modo"] == "demo" and cfg.get("schema_fontes_real"):
        views_reais(sql, cfg, [me.user_name])

    print("\n6. Secret scope do SP executor")
    scope, key = cfg["executor"]["secret_scope"], cfg["executor"]["secret_key"]
    if not scope or not key:
        warn("executor.secret_scope e executor.secret_key são obrigatórios (o bundle declara o recurso do segredo)")
    elif scope in {s.name for s in w.secrets.list_scopes()}:
        ok(f"secret scope {scope} já existe")
    elif confirm(f"criar o secret scope {scope}?", yes):
        w.secrets.create_scope(scope)
        ok(f"secret scope {scope} criado (só o instalador lê; o app recebe READ pelo recurso do bundle)")
    if scope and key and cfg["modo_automatico"]["global"] != "ligado":
        chaves = {k.key for k in w.secrets.list_secrets(scope)} if scope in {s.name for s in w.secrets.list_scopes()} else set()
        if key not in chaves:
            w.secrets.put_secret(scope, key, string_value=SEGREDO_RESERVADO)
            ok(f"modo automático desligado: {scope}/{key} reservado com '{SEGREDO_RESERVADO}' (o bundle exige a chave; "
               "o install/executor.py troca pelo segredo real quando o automático for ligado)")
        else:
            ok(f"{scope}/{key} já existe")

    print("\n7. Experimento do MLflow Tracing")
    eid = cfg.get("mlflow_experimento_id") or None
    try:
        eid = mlflow_experimento(w, cfg)
        ok(f"experimento {eid} ({nome_experimento(w, cfg)}); o --pos-deploy dá CAN_EDIT ao SP do app")
    except Exception as e:  # noqa: BLE001 - sem experimento, o app roda sem tracing
        warn(f"experimento do MLflow: {e} (o app funciona sem tracing)")

    write_app_config(cfg, **({"mlflow_experimento_id": str(eid)} if eid else {}))
    ok(f"app/les_config.yaml gravado (modo {cfg['modo']}, app {cfg['app_nome']})")
    print("\nPróximos passos: install/executor.py (se o modo automático estiver ligado), "
          f"bundle deploy (--var app_name={cfg['app_nome']}) e --pos-deploy.")


def leitores_fontes(w, cfg: dict, instalador: str) -> list[str] | None:
    """Com restringir_fontes em produção, as views só devolvem linhas para o instalador e o SP do app (se já existir)."""
    if cfg["modo"] != "producao" or not cfg.get("restringir_fontes"):
        return None
    cid = sp_do_app_se_existir(w, cfg)
    return [instalador] + ([cid] if cid else [])


def views_reais(sql: Sql, cfg: dict, leitores: list[str]) -> None:
    """Demo: views sobre as system tables reais, para validação. Só devolvem linhas para as
    identidades listadas (o catálogo pode herdar SELECT amplo; a view lê com os privilégios do dono)."""
    info(f"views reais em {fq(cfg, 'schema_fontes_real')} (linhas só para: {', '.join(leitores)})")
    for nome in list(sources.CONTRATO) + sources.EXTRAS_REAL:
        good, err = sql.try_(sources.view_ddl(cfg, nome, "real", leitores))
        (ok if good else warn)(f"view real {nome}" + ("" if good else f": {err}"))


def app_sp(w, nome: str) -> tuple[str, str]:
    try:
        app = w.apps.get(nome)
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"  [!!] app {nome} não encontrado ({e}). Confira app_nome na configuração e o --var app_name "
                         "do bundle deploy (os dois precisam ser iguais) e rode o deploy antes do --pos-deploy.") from None
    return app.service_principal_client_id, app.service_principal_name or app.service_principal_client_id


def recriar_views(sql: Sql, cfg: dict, eu: str, cid: str, sp_nome: str) -> list[str]:
    """Produção: recria sempre as views de fontes. Uma versão nova do app pode mudar o DDL (ex.: WITH SCHEMA EVOLUTION) e
    uma mudança nas system tables pode deixar as views antigas sem ler. Devolve as que falharam."""
    restrito = bool(cfg.get("restringir_fontes"))
    leitores = [eu, cid] if restrito else None
    falhas = [n for n in sources.SYSTEM if not sql.try_(sources.view_ddl(cfg, n, leitores=leitores))[0]]
    (warn if falhas else ok)("views de fontes recriadas" + (f", com linhas só para o instalador e {sp_nome}" if restrito else "")
                             + (f" (falharam: {', '.join(falhas)})" if falhas else ""))
    return falhas


def pos(w, sql: Sql, cfg: dict, yes: bool) -> int:
    nome_app = cfg["app_nome"]
    cid, sp_nome = app_sp(w, nome_app)
    print(f"\nSP do app (identidade de leitura): {sp_nome} ({cid})")
    sp = f"`{cid}`"
    cat = f"`{cfg['catalogo_app']}`"

    print("\n1. Grants mínimos do SP leitor no Unity Catalog")
    grants = [f"GRANT USE CATALOG ON CATALOG {cat} TO {sp}",
              f"GRANT USE SCHEMA, SELECT ON SCHEMA {fq(cfg, 'schema_fontes')} TO {sp}",
              *([f"GRANT USE SCHEMA, SELECT ON SCHEMA {fq(cfg, 'schema_fontes_real')} TO {sp}"]
                if cfg["modo"] == "demo" and cfg.get("schema_fontes_real") else []),
              f"GRANT USE SCHEMA, SELECT, MODIFY, CREATE TABLE ON SCHEMA {fq(cfg, 'schema_app')} TO {sp}",
              f"GRANT USE SCHEMA, SELECT, MODIFY, CREATE TABLE ON SCHEMA {fq(cfg, 'schema_controle')} TO {sp}"]
    for g in grants:
        good, err = sql.try_(g)
        (ok if good else warn)(g.replace(sp, sp_nome) + ("" if good else f": {err}"))
    if cfg["modo"] == "demo" and cfg.get("schema_fontes_real"):
        views_reais(sql, cfg, [w.current_user.me().user_name, cid])
    if cfg["modo"] == "producao":
        recriar_views(sql, cfg, w.current_user.me().user_name, cid, sp_nome)

    print("\n2. Acesso ao app (CAN_USE só para o grupo de usuários)")
    acl = w.api_client.do("GET", f"/api/2.0/permissions/apps/{nome_app}")
    amplos = [a.get("group_name") for a in acl.get("access_control_list", []) if (a.get("group_name") or "").lower() in AMPLOS]
    if amplos:
        warn(f"o app tem permissão para {amplos}: o instalador recusa grant amplo; remova antes de continuar")
    w.api_client.do("PATCH", f"/api/2.0/permissions/apps/{nome_app}", body={"access_control_list": [
        {"group_name": cfg["grupos"]["usuarios"], "permission_level": "CAN_USE"},
        {"group_name": cfg["grupos"]["admins"], "permission_level": "CAN_MANAGE"}]})
    ok(f"CAN_USE para {cfg['grupos']['usuarios']}; CAN_MANAGE para {cfg['grupos']['admins']}")

    estado = os.path.join(ROOT, "demo", "estado_demo.json")
    if cfg["modo"] == "demo" and os.path.exists(estado):
        print("\n3. Leitura dos recursos reais do demo (para o dry-run)")
        with open(estado, encoding="utf-8") as f:
            e = json.load(f)
        w.api_client.do("PATCH", f"/api/2.0/permissions/clusters/{e['cluster_id']}", body={
            "access_control_list": [{"service_principal_name": cid, "permission_level": "CAN_ATTACH_TO"}]})
        w.api_client.do("PATCH", f"/api/2.0/permissions/jobs/{e['job_id']}", body={
            "access_control_list": [{"service_principal_name": cid, "permission_level": "CAN_VIEW"}]})
        ok(f"SP leitor: CAN_ATTACH_TO no cluster {e['cluster_id']} e CAN_VIEW no job {e['job_id']} (os menores níveis)")
        if e.get("warehouse_id"):
            w.api_client.do("PATCH", f"/api/2.0/permissions/warehouses/{e['warehouse_id']}", body={
                "access_control_list": [{"service_principal_name": cid, "permission_level": "CAN_VIEW"}]})
            ok(f"SP leitor: CAN_VIEW no warehouse do demo {e['warehouse_id']}")
        uc = []
        if e.get("tabela_quarentena"):
            c, sc, t = e["tabela_quarentena"].split(".")
            uc += [f"GRANT USE SCHEMA ON SCHEMA `{c}`.`{sc}` TO {sp}", f"GRANT SELECT ON TABLE `{c}`.`{sc}`.`{t}` TO {sp}"]
        if e.get("schema_po"):
            c, sc = e["schema_po"].split(".")
            uc += [f"GRANT USE SCHEMA ON SCHEMA `{c}`.`{sc}` TO {sp}"]
        for g in uc:
            good, err = sql.try_(g)
            (ok if good else warn)(g.replace(sp, sp_nome) + ("" if good else f": {err}"))

    print("\n3b. Experimento do MLflow Tracing")
    try:
        exp = mlflow_experimento(w, cfg, cid)
        ok(f"experimento {exp} com CAN_EDIT para o SP do app")
        if str(exp) != str(cfg.get("mlflow_experimento_id") or ""):
            gravar_chave("mlflow_experimento_id", exp)
            warn("mlflow_experimento_id mudou: rode o prereqs (sem --pos-deploy), o bundle deploy e o bundle run de novo")
    except Exception as e:  # noqa: BLE001
        warn(f"experimento do MLflow: {e} (o app funciona sem tracing)")

    return relatorio(w, sql, cfg, cid, sp_nome, nome_app)


def nome_experimento(w, cfg: dict) -> str:
    me = w.current_user.me().user_name
    if cfg.get("mlflow_experimento"):
        return cfg["mlflow_experimento"]
    if cfg["app_nome"] == "lakehouse-efficiency-studio" and cfg["modo"] == "demo":
        return f"/Users/{me}/les_demo/lakehouse-efficiency-studio-traces"
    return f"/Users/{me}/{cfg['app_nome']}/traces"


def mlflow_experimento(w, cfg: dict, cid: str | None = None) -> str:
    """Cria (se faltar) o experimento dos traces de IA e, com o SP do app, dá CAN_EDIT só a ele."""
    nome = nome_experimento(w, cfg)
    try:
        exp = w.api_client.do("GET", "/api/2.0/mlflow/experiments/get-by-name", query={"experiment_name": nome})["experiment"]
        eid = exp["experiment_id"]
    except Exception:  # noqa: BLE001 - não existe ainda
        w.workspace.mkdirs(nome.rsplit("/", 1)[0])
        eid = w.api_client.do("POST", "/api/2.0/mlflow/experiments/create", body={
            "name": nome, "tags": [{"key": "les_demo", "value": "true"}] if cfg["modo"] == "demo" else []})["experiment_id"]
    if cid:
        w.api_client.do("PATCH", f"/api/2.0/permissions/experiments/{eid}", body={
            "access_control_list": [{"service_principal_name": cid, "permission_level": "CAN_EDIT"}]})
    return str(eid)


def relatorio(w, sql: Sql, cfg: dict, cid: str, sp_nome: str, nome_app: str) -> int:
    print("\n4. Relatório de permissões efetivas")
    me = w.current_user.me().user_name
    linhas = [f"# Relatório de permissões · Lakehouse Efficiency Studio", "",
              f"Gerado em {dt.datetime.now().isoformat(timespec='seconds')} por {me} · workspace {w.config.host} · modo {cfg['modo']}", ""]
    problemas: list[str] = []
    herdados: list[str] = []
    for k in ("schema_fontes", "schema_app", "schema_controle") + (("schema_fontes_real",) if cfg.get("schema_fontes_real") else ()):
        rows = sql(f"SHOW GRANTS ON SCHEMA {fq(cfg, k)}")
        linhas += [f"## {fq(cfg, k)}", "", "| Principal | Privilégio | Origem |", "|---|---|---|"]
        for r in rows:
            p, priv = r.get("Principal") or r.get("principal"), r.get("ActionType") or r.get("action_type")
            otipo, okey = r.get("ObjectType", "SCHEMA"), r.get("ObjectKey", "")
            direto = otipo == "SCHEMA"
            linhas.append(f"| {p} | {priv} | {'direto' if direto else f'herdado de {otipo.lower()} {okey}'} |")
            if priv == "READ METADATA" or p in (cid, me):
                continue
            alvo = problemas if direto else herdados
            origem = "" if direto else f" (herdado de {otipo.lower()} {okey})"
            if str(p).lower() in AMPLOS:
                alvo.append(f"grant amplo em {k}: {p} {priv}{origem}")
            elif k in ("schema_fontes", "schema_fontes_real") and priv in ("SELECT", "ALL PRIVILEGES"):
                alvo.append(f"SELECT nas views de fontes para {p}{origem}: só o SP leitor deveria ler (as views leem system.*)")
            elif k == "schema_controle" and priv in ("MODIFY", "ALL PRIVILEGES") and p != cfg["grupos"]["admins"]:
                alvo.append(f"escritor inesperado no schema de controle: {p} {priv}{origem}")
        linhas.append("")
    acl = w.api_client.do("GET", f"/api/2.0/permissions/apps/{nome_app}")
    linhas += ["## App", "", "| Principal | Nível |", "|---|---|"]
    for a in acl.get("access_control_list", []):
        p = a.get("group_name") or a.get("user_name") or a.get("service_principal_name")
        nivel = ",".join(x["permission_level"] for x in a.get("all_permissions", []))
        linhas.append(f"| {p} | {nivel} |")
        if (a.get("group_name") or "").lower() in AMPLOS:
            problemas.append(f"app acessível a {p}")
    linhas += ["", "## Identidades", "", f"- SP leitor (SP do app): {sp_nome} ({cid})",
               f"- SP executor: {cfg['executor'].get('nome')} ({cfg['executor'].get('client_id') or 'não configurado'}) · "
               f"workspaces: {', '.join(cfg['executor'].get('workspaces', [])) or '—'}",
               f"- Modo automático: {cfg['modo_automatico']['global']} · por ação: {json.dumps(cfg['modo_automatico']['por_acao'])}", "",
               "## Problemas (grants diretos; a instalação para)", ""] + ([f"- {p}" for p in problemas] or ["- nenhum"])
    linhas += ["", "## Avisos (grants herdados do catálogo ou do metastore)", ""] + ([f"- {p}" for p in herdados] or ["- nenhum"])
    if herdados:
        linhas += ["", "Recomendação: instalar o produto num catálogo dedicado, sem grants amplos, porque as views de "
                       "fontes leem system.* com os privilégios do dono. Em modo demo as views leem só dados sintéticos."]
        if cfg["modo"] == "producao" and cfg.get("restringir_fontes"):
            linhas += ["", "Mitigação em vigor (restringir_fontes): as views de fontes só devolvem linhas para o instalador e o "
                           "SP do app (filtro por current_user()); o SELECT herdado não dá acesso às system tables."]
    out = os.path.join(ROOT, "install", f"relatorio-permissoes-{dt.date.today():%Y%m%d}.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(linhas) + "\n")
    for p in problemas:
        warn(p)
    for p in herdados:
        info(f"aviso: {p}")
    ok(f"relatório gravado em {os.path.relpath(out, ROOT)}")
    return 2 if problemas else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile")
    ap.add_argument("--config")
    ap.add_argument("--pos-deploy", action="store_true")
    ap.add_argument("--yes", action="store_true", help="não pergunta antes de criar")
    ap.add_argument("--adicionar-me", action="store_true", help="coloca o instalador nos três grupos (demo)")
    a = ap.parse_args()
    cfg = load_cfg(a.config)
    w = client(a.profile)
    sql = Sql(w, cfg["warehouse_id"])
    if a.pos_deploy:
        return pos(w, sql, cfg, a.yes)
    pre(w, sql, cfg, a.yes, a.adicionar_me)
    return 0


if __name__ == "__main__":
    sys.exit(main())
