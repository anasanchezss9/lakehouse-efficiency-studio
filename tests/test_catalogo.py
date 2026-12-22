"""Catálogo técnico ("O que roda por trás"): gerado do registro de regras."""

import os
import re

import actions
import catalogo
import rules
import sources
from rules.engine import SQL_DIR


def _cat(cfg, th, scans=(), fonte="sintetico"):
    return catalogo.catalogo(cfg, th, list(scans), fonte, "sp-leitor", "exec-app-id", True, {"ativo": False, "experimento": ""})


def test_todo_check_do_registro_aparece_com_sql_e_system_tables(cfg, th):
    cat = _cat(cfg, th)
    assert [c["id"] for c in cat["checks"]] == [r.id for r in rules.ALL_RULES]
    for c, r in zip(cat["checks"], rules.ALL_RULES):
        assert [a["nome"] for a in c["arquivos"]] == r.sql
        assert c["nome"] == r.nome and c["categoria"] == r.categoria
        assert c["system_tables"], f"{c['id']} sem system table"
        for a in c["arquivos"]:
            assert a["modelo"] == open(os.path.join(SQL_DIR, a["nome"]), encoding="utf-8").read()
            assert "{{" not in a["sql"] and cfg["catalogo_app"] not in a["sql"], "SQL mostrado com as system tables"


def test_system_tables_extraidas_do_sql_por_regex():
    sql = "SELECT * FROM system.billing.usage u JOIN system.billing.list_prices lp ON 1=1 -- system.access.audit\nJOIN x.y.z"
    assert catalogo.system_tables(sql) == ["system.access.audit", "system.billing.list_prices", "system.billing.usage"]
    c03 = catalogo.sql_sistema("c03_auto_termination.sql")
    assert set(catalogo.system_tables(c03)) == {"system.billing.usage", "system.billing.list_prices", "system.compute.clusters",
                                               "system.compute.node_timeline", "system.lakeflow.job_task_run_timeline"}
    # Toda system table extraída é uma fonte conhecida do contrato (nenhuma consulta fora da camada de fontes).
    todas = {t for r in rules.ALL_RULES for n in r.sql for t in catalogo.system_tables(catalogo.sql_sistema(n))}
    assert todas <= set(sources.SYSTEM.values())


def test_acoes_limiares_audit_verboso_e_gravacao(cfg, th):
    por = {c["id"]: c for c in _cat(cfg, th)["checks"]}
    assert [a["tipo"] for a in por["C03"]["acoes"]] == ["definir_auto_termination"] and por["C03"]["acoes"][0]["risco"] == "baixo"
    assert [a["tipo"] for a in por["C02"]["acoes"]] == ["migrar_job_compute"] and por["C02"]["acoes"][0]["risco"] == "medio"
    assert por["C07"]["emite"] == ["C07", "C08", "C22"] and "C08" in por["C07"]["limiares"]
    assert por["C03"]["limiares"]["C03"]["limite_padrao_min"] == th["C03"]["limite_padrao_min"]
    assert por["C13"]["audit_verboso"] and por["C32"]["audit_verboso"] and not por["C01"]["audit_verboso"]
    assert por["C25"]["desligado_em"] == ["real"]
    assert any(g.endswith(".mudancas") for g in por["C14"]["grava"]) and not any(g.endswith(".mudancas") for g in por["C01"]["grava"])
    assert any("clusters/list" in a for a in por["C03"]["apis"])
    # Toda ação do catálogo de correções está ligada a algum check.
    ligadas = {a["tipo"] for c in por.values() for a in c["acoes"]}
    assert ligadas == set(actions.CATALOGO)


def test_duracao_media_da_fonte_e_componentes(cfg, th):
    scans = [{"fonte": "real", "status": {"C01": {"status": "ok", "seg": 10}}},
             {"fonte": "real", "status": {"C01": {"status": "ok", "seg": 20}}},
             {"fonte": "sintetico", "status": {"C01": {"status": "ok", "seg": 1}}}]
    real = {c["id"]: c for c in _cat(cfg, th, scans, "real")["checks"]}
    assert real["C01"]["duracao"] == {"media_s": 15, "max_s": 20, "analises": 2}
    assert real["C02"]["duracao"] is None
    assert {c["id"]: c for c in _cat(cfg, th, scans, "sintetico")["checks"]}["C01"]["duracao"]["media_s"] == 1
    comp = {c["id"]: c for c in _cat(cfg, th)["componentes"]}
    assert set(comp) == {"app", "warehouse", "sp_leitor", "sp_executor", "ia", "delta", "job", "tracing"}
    assert comp["warehouse"]["valor"] == cfg["warehouse_id"] and comp["ia"]["valor"] == cfg["llm_endpoint"]
    assert f"{cfg['catalogo_app']}.{cfg['schema_app']}.auditoria" in comp["delta"]["valor"]


def test_endpoint_respeita_a_fonte(monkeypatch):
    import app as A
    from store import MemoryStore

    st = MemoryStore()
    st.save_scan({"scan_id": "s1", "fonte": "real", "workspaces": ["1"], "dias": 30, "findings": [],
                  "status": {"C03": {"status": "ok", "seg": 7}}})
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    monkeypatch.setattr(A, "_fonte", lambda v: v)
    r = {c["id"]: c for c in A.catalogo_tecnico(None, "real")["checks"]}
    assert r["C03"]["duracao"]["media_s"] == 7
    assert {c["id"]: c for c in A.catalogo_tecnico(None, "sintetico")["checks"]}["C03"]["duracao"] is None
    assert not re.search(r"(?i)empresa\s*exemplo", str(A.catalogo_tecnico(None, "real")))
