"""Feedback da sessão de 02/12: sinal dos últimos 7 dias, "Já resolvido" para correções feitas fora do app e filtro
para abrir análises anteriores sem rodar de novo (somente leitura)."""

import datetime as dt

import pytest
from fastapi import HTTPException

import rules
from rules import recente
from test_filtro_workspace import DADOS, WS, _analisar, _app


def _ctx(cfg, th, dias):
    return rules.Ctx(cfg, th, None, {"111": {}}, dias)


def _achado(tipo="cluster", oid="k1"):
    return {"id": "a", "workspace_id": "111", "objeto_tipo": tipo, "objeto_id": oid}


def test_queda_na_semana_marca_o_achado(cfg, th):
    hoje = dt.date(2026, 12, 2)
    rows = [{"workspace_id": "111", "tipo": "cluster", "objeto_id": "k1", "custo_usd": 9000, "custo_7d_usd": 0, "ultimo_dia": "2026-11-18"},
            {"workspace_id": "111", "tipo": "job", "objeto_id": "j1", "custo_usd": 900, "custo_7d_usd": 70, "ultimo_dia": "2026-12-01"}]
    migrado, ativo, sem_custo = _achado(), _achado("job", "j1"), _achado("tabela", "cat.s.t")
    assert recente.aplicar([migrado, ativo, sem_custo], rows, _ctx(cfg, th, 90), hoje) == 1
    assert migrado["recente"]["queda"] and not migrado["recente"]["ativo"] and migrado["recente"]["desde"] == "2026-11-25"
    assert ativo["recente"]["ativo"] and not ativo["recente"]["queda"]
    assert "recente" not in sem_custo
    curto = _achado()
    assert recente.aplicar([curto], rows, _ctx(cfg, th, 7), hoje) == 0 and "recente" not in curto, \
        "período de 7 dias: a semana é o próprio período"


@pytest.fixture
def app(monkeypatch):
    A, st = _app(monkeypatch)
    monkeypatch.setitem(DADOS, "recente.sql", [
        {"workspace_id": "111", "tipo": "cluster", "objeto_id": "k1-111", "custo_usd": 8000, "custo_7d_usd": 0, "ultimo_dia": "2026-11-18"},
        {"workspace_id": "111", "tipo": "job", "objeto_id": "9111", "custo_usd": 300, "custo_7d_usd": 70, "ultimo_dia": "2026-12-01"}])
    return A


def _por(scan, check, ws="111"):
    return next(f for f in scan["findings"] if f["check_id"] == check and f["workspace_id"] == ws)


def test_analise_grava_o_sinal_dos_ultimos_7_dias(app):
    s = _analisar(app, ["111", "222"])
    assert _por(s, "C02")["recente"]["queda"] and _por(s, "C14")["recente"]["ativo"]
    assert s["status"]["RECENTE"]["status"] == "ok" and s["status"]["RECENTE"]["achados"] >= 1


def test_ja_resolvido_sai_da_economia_e_reabre(app):
    _analisar(app, ["111", "222"])
    antes = app.latest(None, "sintetico")["scan"]
    alvo = _por(antes, "C14")
    app.marcar_resolvido(alvo["id"], app.ResolvidoIn(motivo="job corrigido pelo time"), None)
    depois = app.latest(None, "sintetico")["scan"]
    f = next(x for x in depois["findings"] if x["id"] == alvo["id"])
    assert f["status"] == "resolvido_manual" and f["resolucao"]["motivo"] == "job corrigido pelo time"
    assert depois["overview"]["economia_mensal"] < antes["overview"]["economia_mensal"]
    assert alvo["id"] not in {p["id"] for p in depois["matriz"]["pontos"]}
    assert any(a["evento"] == "marcado_resolvido" and a["finding_id"] == alvo["id"] for a in app.STORE.list_audit())
    assert app.get_finding(alvo["id"], None)["finding"]["status"] == "resolvido_manual"

    app.marcar_resolvido(alvo["id"], app.ResolvidoIn(reabrir=True), None)
    assert next(x for x in app.latest(None, "sintetico")["scan"]["findings"] if x["id"] == alvo["id"])["status"] == "aberto"


def test_resolvido_antigo_volta_se_o_objeto_continua_custando(app):
    s = _analisar(app, ["111"])
    c14, c02 = _por(s, "C14"), _por(s, "C02")
    for f in (c14, c02):
        app.STORE.resolucoes[f["id"]] = {"finding_id": f["id"], "estado": "resolvido", "pessoa_email": "g@exemplo", "motivo": "",
                                         "ts": "2026-01-10T10:00:00+00:00"}
    fs = {f["id"]: f for f in app.latest(None, "sintetico")["scan"]["findings"]}
    assert fs[c14["id"]]["status"] == "aberto" and fs[c14["id"]]["resolucao"]["reaberto_pela_analise"], \
        "marcado há meses e o job continua custando na semana: voltou"
    assert fs[c02["id"]]["status"] == "resolvido_manual", "o cluster parou de custar: continua resolvido"


def test_filtro_de_historico_abre_analise_anterior_somente_leitura(app):
    primeira = _analisar(app, ["111", "222"])
    ultima = _analisar(app, ["111"])
    lista = app.analises(None, "sintetico")["analises"]
    assert [a["scan_id"] for a in lista] == [ultima["scan_id"], primeira["scan_id"]]
    assert lista[0]["ultima"] and not lista[1]["ultima"] and lista[1]["workspaces"] == 2

    ant = app.latest(None, "sintetico", scan_id=primeira["scan_id"])["scan"]
    assert ant["anterior"] and ant["scan_id"] == primeira["scan_id"] and {f["workspace_id"] for f in ant["findings"]} == {"111", "222"}
    assert all(not f["disponibilidade"]["automatico"] and f["disponibilidade"]["motivos"][0]["k"] == "anterior" for f in ant["findings"])
    assert app.latest(None, "sintetico")["scan"]["scan_id"] == ultima["scan_id"], "abrir uma anterior não muda a última"

    so_na_primeira = _por(primeira, "C14", "222")["id"]
    d = app.get_finding(so_na_primeira, None, scan_id=primeira["scan_id"])["finding"]
    assert d["anterior"] and d["disponibilidade"]["motivos"][0]["k"] == "anterior"
    assert app.tempestividade(None, "sintetico", scan_id=primeira["scan_id"])["scan_id"] == primeira["scan_id"]
    assert WS["222"].encode() in app.export_csv(None, fonte="sintetico", scan_id=primeira["scan_id"]).body

    for ruim in ("scan-nao-existe", "x' OR 1=1"):
        with pytest.raises(HTTPException):
            app.latest(None, "sintetico", scan_id=ruim)


def test_mapa_completo_grande_mostra_primeiro_os_fluxos_com_oportunidade(app, monkeypatch):
    def fluxo(i, status, eco):
        ids = [f"job:{i}"] + [f"tabela:t{i}_{k}" for k in range(9)]
        return {"chave": f"k{i}", "origem": "sintetico", "workspace_id": "111", "workspace_nome": "ws", "status": status,
                "economia_mensal": eco, "ids": ids, "raiz": f"job:{i}", "produtor_nome": f"p{i}", "produtor_tipo": "job"}
    fluxos = [fluxo(i, "sem_consumidor", 0) for i in range(5)] + [fluxo(9, "oportunidade", 500), fluxo(8, "oportunidade", 900)]
    nos = {i: {"id": i, "tipo": "tabela" if i.startswith("tabela") else "produtor", "nome": i} for f in fluxos for i in f["ids"]}
    app.STORE.scans.append({"scan_id": "scan-0000000001", "fonte": "sintetico", "iniciado_em": "2026-12-02T10:00:00",
                            "workspaces": ["111"], "dias": 30, "findings": [],
                            "tempestividade": {"fluxos": fluxos, "nos": {"sintetico": nos}, "arestas": {"sintetico": []}}})
    monkeypatch.setattr(app, "MAX_NOS_MAPA", 25)
    m = app.tempestividade_mapa(None, "sintetico")
    assert m["corte"] == {"fluxos": 2, "total": 7} and {p["chave"] for p in m["produtores"]} == {"k8", "k9"}
    assert len(m["nos"]) == 20
    monkeypatch.setattr(app, "MAX_NOS_MAPA", 1500)
    assert app.tempestividade_mapa(None, "sintetico")["corte"] is None
