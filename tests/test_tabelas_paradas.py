"""C46 (tabelas paradas) e a ordem do corte de gravação da aba Tabelas."""
from __future__ import annotations

from rules import checks6
from rules.engine import render
from store import cortar_por_ws, ordem_tabelas
from test_rules import ctx


def test_c46_valoriza_storage_e_deixa_externa_sem_valor(cfg, th):
    c = ctx(cfg, th)
    rows = [{"tabela": "cat.s.grande", "table_catalog": "cat", "table_schema": "s", "table_type": "MANAGED", "table_owner": "ana",
             "last_altered": "2026-05-01 10:00:00", "data_source_format": "DELTA", "gb": 1000, "total_paradas": 2,
             "gb_total_paradas": 1000},
            {"tabela": "cat.s.externa", "table_catalog": "cat", "table_schema": "s", "table_type": "EXTERNAL", "table_owner": "ana",
             "last_altered": None, "data_source_format": "PARQUET", "gb": None, "total_paradas": 2, "gb_total_paradas": 1000}]
    out = checks6.C46().evaluate(c, {"c46_tabelas_paradas.sql": rows})
    assert [f["objeto_id"] for f in out] == ["cat.s.grande", "cat.s.externa"]
    grande, externa = out
    assert grande["economia_mensal"] > 0 and grande["confianca"] == "baixa"
    assert grande["custo_ref"] == "storage:cat.s.grande" and grande["acao"]["tipo"] == "quarentena_tabela"
    assert externa["economia_mensal"] == 0
    assert "desconhecido" in externa["resumo"]["pt-BR"]


def test_c46_sql_renderiza_para_a_fonte_real(cfg, th):
    sql = render("c46_tabelas_paradas.sql", cfg, "real")
    assert f"`{cfg['schema_fontes_real']}`." in sql and f"`{cfg['schema_fontes']}`." not in sql
    assert "LEFT ANTI JOIN" in sql and "{{" not in sql


def _t(nome, lei_dia, janela, custo, ultima=None, ws="1"):
    return {"tabela": nome, "workspace_id": ws, "leituras_dia": lei_dia, "leituras_janela": janela, "custo_mensal": custo,
            "ultima_leitura": ultima}


def test_corte_guarda_as_nao_lidas_mais_caras():
    lidas = [_t(f"lida{i}", 100 - i * 0.01, 50, 1, "2026-12-01") for i in range(5000)]
    sem = [_t(f"sem{i}", 0, 0, 1000 - i) for i in range(5000)]
    antes, _ = cortar_por_ws(sorted(lidas + sem, key=lambda t: -t["leituras_dia"]), 3000, por_ws=0)
    assert not any(t["leituras_janela"] == 0 for t in antes), "ordem antiga: o corte descartava todas as não lidas"
    depois, _ = cortar_por_ws(ordem_tabelas(lidas + sem), 3000, por_ws=0)
    nomes = {t["tabela"] for t in depois}
    assert "sem0" in nomes and "lida0" in nomes
    assert sum(t["leituras_janela"] == 0 for t in depois) >= 1000


def test_ordem_tabelas_nao_duplica():
    tabs = [_t("a", 5, 3, 1, "2026-10-01"), _t("b", 0, 0, 9), _t("c", 1, 1, 2, "2026-09-01")]
    assert sorted(t["tabela"] for t in ordem_tabelas(tabs)) == ["a", "b", "c"]


def test_totais_da_aba_tabelas_contam_antes_do_corte():
    import datetime as dt
    from store import somar_totais, totais_tabelas
    ref = dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)
    tabs = [_t(f"sem{i}", 0, 0, 10, ws="1") for i in range(5000)]
    tabs += [_t("lida_45d", 1, 3, 7, "2026-10-25T10:00:00Z", ws="2"), _t("lida_ontem", 9, 90, 1, "2026-12-08T10:00:00Z", ws="2")]
    por_ws = totais_tabelas(tabs, ref)
    tot = somar_totais(por_ws)
    assert tot["tabelas"] == 5002
    assert tot["sem_leitura"]["90"] == {"n": 5000, "custo": 50000.0}
    assert tot["sem_leitura"]["30"]["n"] == 5001 and tot["sem_leitura"]["60"]["n"] == 5000
    assert somar_totais(por_ws, {"2"})["sem_leitura"]["30"] == {"n": 1, "custo": 7.0}
    guardadas, _ = cortar_por_ws(ordem_tabelas(tabs), 3000, por_ws=0)
    assert sum(not t["leituras_janela"] for t in guardadas) >= 2000, "até 2/3 do corte para as não lidas mais caras"


def test_recorte_por_workspace_recalcula_os_totais(monkeypatch):
    import app as A
    from store import somar_totais, totais_tabelas
    tabs = [_t("a", 0, 0, 10, ws="1"), _t("b", 0, 0, 5, ws="2")]
    por_ws = totais_tabelas(tabs)
    s = {"scan_id": "scan-x", "workspaces": ["1", "2"], "findings": [], "overview": {}, "tabelas": tabs,
         "tabelas_totais": {"por_ws": por_ws, "total": somar_totais(por_ws)}}
    r = A._recortar(s, ["2"], "real")
    assert r["tabelas_totais"]["total"]["tabelas"] == 1 and r["tabelas_totais"]["total"]["sem_leitura"]["90"]["custo"] == 5
