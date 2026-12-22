"""Filtro global por workspace: o recorte da última análise bate com uma análise feita só daquele workspace, os achados
são só dele, workspace fora da análise vira estado próprio e as exportações (CSV, inventário e pacote) seguem o filtro."""

import copy
import io
import json
import time
import zipfile

import pytest

import rules
from store import MemoryStore, cortar_por_ws

WS = {"111": "varejo-prod-ingestao", "222": "exploracao-sandbox"}


def _linhas(ws: str, peso: float) -> dict[str, list[dict]]:
    """Linhas de exemplo por consulta para um workspace (custos proporcionais a `peso`)."""
    k, job = f"k1-{ws}", f"9{ws}"
    return {
        "c01_gasto.sql": [
            {"workspace_id": ws, "sku_name": "PREMIUM_ALL_PURPOSE_COMPUTE", "billing_origin_product": "ALL_PURPOSE", "custo_usd": 9000 * peso},
            {"workspace_id": ws, "sku_name": "PREMIUM_JOBS_COMPUTE", "billing_origin_product": "JOBS", "custo_usd": 3000 * peso},
            {"workspace_id": ws, "sku_name": "PREMIUM_SQL_PRO_COMPUTE", "billing_origin_product": "SQL", "custo_usd": 1000 * peso}],
        "c02_producao_all_purpose.sql": [
            {"workspace_id": ws, "cluster_id": k, "cluster_name": f"ap-ingestao-{ws}", "owned_by": "x", "jobs_distintos": 4,
             "execucoes_jobs": 120, "execucoes_externas": 0, "dags_externos": 0, "horas_jobs": 300, "horas_externas": 0,
             "exemplos_jobs": ["1"], "exemplos_dags": [], "horas_ligado": 720, "dias_observados": 30, "custo_cluster_usd": 8000 * peso}],
        # Mesmo cluster do C02: a cascata desconta a sobreposição dentro do workspace.
        "c03_auto_termination.sql": [
            {"workspace_id": ws, "cluster_id": k, "cluster_name": f"ap-ingestao-{ws}", "owned_by": "x", "auto_termination_minutes": 0,
             "horas_ligado": 720, "horas_ociosas": 400, "custo_usd": 8000 * peso, "tags": {}, "dias_observados": 30}],
        "c14_jobs_falhando.sql": [
            {"workspace_id": ws, "job_id": job, "name": f"job_falha_{ws}", "trigger_type": "CRON", "paused": False, "tags": {},
             "deployment_kind": None, "creator_user_name": "dono@x", "run_as_user_name": "dono@x", "execucoes": 120, "sucessos": 0,
             "pct_sucesso": 0, "ultimo_resultado": "FAILED", "ultimo_codigo": "RUN_EXECUTION_ERROR", "custo_usd": 300 * peso}],
        "c07_tabelas.sql": [
            {"workspace_id": ws, "produtor_tipo": "JOB", "produtor_id": f"7{ws}", "produtor_nome": f"stream_{ws}", "ultima_escrita": None,
             "ultima_leitura": None, "leitores_distintos": 0, "ativos_bi_e_genie": 0, "pipelines_consumidores": 0,
             "custo_produtor_usd": 900 * peso, "tabelas_do_produtor": 1, "tabela": f"cat.silver.nao_lida_{ws}", "escritas_janela": 90,
             "escritas_periodo": 30, "dias_com_escrita": 90, "leituras_janela": 0, "leituras_periodo": 0}],
        "c38_inventario_compute.sql": [
            {"workspace_id": ws, "cluster_id": k, "cluster_name": f"ap-ingestao-{ws}", "cluster_source": "UI", "owned_by": "x",
             "worker_count": 2, "custo_dbu_usd": 8000 * peso, "horas_ligado": 720}],
    }


DADOS: dict[str, list[dict]] = {"precos.sql": [{"sku_name": "PREMIUM_ALL_PURPOSE_COMPUTE", "preco_usd": 0.55},
                                               {"sku_name": "PREMIUM_JOBS_COMPUTE", "preco_usd": 0.15}]}
for _ws, _peso in (("111", 1.0), ("222", 2.5)):
    for _n, _rows in _linhas(_ws, _peso).items():
        DADOS.setdefault(_n, []).extend(_rows)


class Leitor:
    """Devolve as linhas de exemplo da consulta, só dos workspaces do parâmetro `workspaces` (como o SQL real)."""

    def sql(self, statement, params=None, **kw):
        ws = set(str((params or {}).get("workspaces") or "").split(",")) if (params or {}).get("workspaces") else None
        return [dict(r) for r in DADOS.get(statement.strip("-"), []) if ws is None or str(r.get("workspace_id")) in ws]


def _app(monkeypatch):
    import app as A
    from roles import Pessoa

    st = MemoryStore()
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "READER", Leitor())
    monkeypatch.setattr(rules.engine, "render", lambda name, cfg, origem="sintetico": f"--{name}")
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": Pessoa(email="t@x", id="1", papeis={"admin", "usuario"}))
    monkeypatch.setattr(A, "_fonte", lambda v: v or "sintetico")
    monkeypatch.setattr(A, "_tier", lambda origem: "PREMIUM")
    monkeypatch.setitem(A.STATE, "ws_por_fonte", {"sintetico": {w: {
        "workspace_id": w, "workspace_name": n, "workspace_url": "", "hub": False, "executor": False, "origens": ["sintetico"]}
        for w, n in WS.items()}})
    return A, st


def _analisar(A, ws: list[str]) -> dict:
    jid = A.scan(A.ScanIn(workspaces=ws, dias=30, fonte="sintetico"), None)["job_id"]
    for _ in range(400):
        if A._jobs[jid]["state"] != "running":
            break
        time.sleep(0.05)
    assert A._jobs[jid]["state"] == "done", A._jobs[jid].get("error")
    return A.STORE.latest_scan("sintetico")


def test_recorte_bate_com_analise_feita_so_do_workspace(monkeypatch):
    A, _ = _app(monkeypatch)
    todos = _analisar(A, ["111", "222"])
    assert set(todos["overview"]["gasto_ws"]) == {"111", "222"}, "gasto guardado por workspace a partir de agora"
    cheia = A.latest(None, "sintetico")["scan"]
    recorte = A.latest(None, "sintetico", workspaces="111")["scan"]

    monkeypatch.setattr(A, "STORE", MemoryStore())
    _analisar(A, ["111"])
    so = A.latest(None, "sintetico")["scan"]

    assert recorte["filtro"]["presentes"] == ["111"] and recorte["filtro"]["total"] == 2 and not recorte["filtro"]["completo"]
    assert {f["workspace_id"] for f in recorte["findings"]} == {"111"}
    assert {f["id"] for f in recorte["findings"]} == {f["id"] for f in so["findings"]}
    o, e = recorte["overview"], so["overview"]
    for k in ("gasto_mensal", "economia_mensal", "pct_all_purpose"):
        assert o[k] == pytest.approx(e[k], abs=0.05), k
    assert o["por_tipo"] == pytest.approx(e["por_tipo"], abs=0.05) and list(o["por_workspace"]) == [WS["111"]]
    assert (o["achados"], o["acionaveis"]) == (e["achados"], e["acionaveis"])
    assert o["gasto_mensal"] < cheia["overview"]["gasto_mensal"]
    # Cascata e matriz recalculadas para o recorte, sem dupla contagem (C02 e C03 no mesmo cluster).
    assert recorte["cascata"]["liquido"] == pytest.approx(so["cascata"]["liquido"], abs=0.05)
    assert recorte["cascata"]["liquido"] < recorte["cascata"]["bruto"]
    assert recorte["matriz"]["por_quadrante"] == so["matriz"]["por_quadrante"]
    assert {p["id"] for p in recorte["matriz"]["pontos"]} <= {f["id"] for f in recorte["findings"]}
    assert recorte["tabelas"] == so["tabelas"] and recorte["inventario"] == so["inventario"]
    assert recorte["workspaces"] == ["111"]
    # A soma dos recortes é a análise inteira.
    monkeypatch.setattr(A, "STORE", MemoryStore())
    A.STORE.scans.append(todos)
    r2 = A.latest(None, "sintetico", workspaces="222")["scan"]["overview"]
    assert o["gasto_mensal"] + r2["gasto_mensal"] == pytest.approx(cheia["overview"]["gasto_mensal"], abs=0.05)
    assert o["economia_mensal"] + r2["economia_mensal"] == pytest.approx(cheia["overview"]["economia_mensal"], abs=0.05)


def test_filtro_com_todos_os_workspaces_devolve_a_analise_inteira(monkeypatch):
    A, _ = _app(monkeypatch)
    _analisar(A, ["111", "222"])
    cheia = A.latest(None, "sintetico")["scan"]
    r = A.latest(None, "sintetico", workspaces="222,111,333")["scan"]
    assert r["filtro"]["completo"] and r["filtro"]["ausentes"] == ["333"]
    assert r["overview"] == cheia["overview"] and len(r["findings"]) == len(cheia["findings"])


def test_workspace_fora_da_analise_nao_mostra_dados_de_outros(monkeypatch):
    A, _ = _app(monkeypatch)
    _analisar(A, ["111"])
    r = A.latest(None, "sintetico", workspaces="222")["scan"]
    assert r["filtro"]["presentes"] == [] and r["filtro"]["ausentes"] == ["222"] and r["filtro"]["total"] == 1
    assert r["findings"] == [] and r["tabelas"] == [] and r["inventario"] == []
    assert r["overview"]["gasto_mensal"] == 0 and r["overview"]["achados"] == 0 and r["overview"]["por_workspace"] == {}
    assert A.tempestividade(None, "sintetico", workspaces="222")["fluxos"] == []
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        A.export_pacote(None, fonte="sintetico", workspaces="222")
    with pytest.raises(HTTPException):
        A.latest(None, "sintetico", workspaces="1;DROP")


def test_exportacoes_seguem_o_filtro(monkeypatch):
    A, _ = _app(monkeypatch)
    _analisar(A, ["111", "222"])
    csv = A.export_csv(None, "pt-BR", "sintetico", workspaces="111")
    corpo = csv.body.decode()
    assert "k1-111" in corpo and "k1-222" not in corpo and WS["222"] not in corpo
    assert "-1-de-2-ws.csv" in csv.headers["content-disposition"]
    assert "k1-222" in A.export_csv(None, "pt-BR", "sintetico").body.decode(), "sem filtro, tudo"
    inv = A.export_inventario(None, "sintetico", workspaces="222").body.decode()
    assert "k1-222" in inv and "k1-111" not in inv

    recorte = A.latest(None, "sintetico", workspaces="111")["scan"]
    for anon in (False, True):
        r = A.export_pacote(None, fonte="sintetico", anonimizar=anon, workspaces="111")
        assert "-1-de-2-ws" in r.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(r.body)) as z:
            arqs = {n: z.read(n).decode() for n in z.namelist()}
        achados, resumo, man = (json.loads(arqs[n]) for n in ("achados.json", "resumo.json", "manifesto.json"))
        assert len(achados) == len(recorte["findings"]) and man["analise"]["recorte"] == {"workspaces": 1, "workspaces_analise": 2}
        assert man["workspaces"]["n"] == 1 and len(resumo["inventario"]) == 1
        assert resumo["overview"]["gasto_mensal"] == recorte["overview"]["gasto_mensal"]
        assert resumo["cascata"]["liquido"] == pytest.approx(recorte["cascata"]["liquido"], abs=0.01)
        if anon:
            tudo = json.dumps(arqs)
            assert "k1-111" not in tudo and WS["111"] not in tudo and '"111"' not in json.dumps(resumo["overview"])
            assert list(resumo["overview"]["gasto_ws"]) == [achados[0]["workspace_id"]], "chave do gasto por ws com o mesmo pseudônimo"
        else:
            assert "k1-111" in arqs["achados.json"] and "k1-222" not in json.dumps(arqs)


def test_analise_antiga_sem_gasto_por_workspace_avisa(monkeypatch):
    A, _ = _app(monkeypatch)
    s = copy.deepcopy(_analisar(A, ["111", "222"]))
    s["overview"].pop("gasto_ws")
    A.STORE.scans.append(s)
    r = A.latest(None, "sintetico", workspaces="111")["scan"]
    assert r["filtro"]["gasto_por_ws"] is False
    o = r["overview"]
    assert o["por_tipo"] == {} and o["pct_all_purpose"] is None
    assert o["gasto_mensal"] == s["overview"]["por_workspace"][WS["111"]], "o total por nome da análise antiga ainda vale"
    assert {f["workspace_id"] for f in r["findings"]} == {"111"} and o["economia_mensal"] > 0


def test_tempestividade_e_mapa_filtrados(monkeypatch):
    A, st = _app(monkeypatch)
    def fluxo(ws, chave):
        return {"chave": chave, "raiz": chave, "produtor_nome": chave, "workspace_id": ws, "workspace_nome": WS[ws], "origem": "sintetico",
                "finding_id": None, "ids": [chave, f"tabela:t{ws}"], "caminho": [], "status": "oportunidade", "economia_mensal": 10.0}
    nos = {f"job:{w}": {"id": f"job:{w}", "tipo": "produtor", "nome": w} for w in WS} | \
          {f"tabela:t{w}": {"id": f"tabela:t{w}", "tipo": "tabela", "nome": f"t{w}"} for w in WS}
    st.scans.append({"scan_id": "s", "fonte": "sintetico", "workspaces": list(WS), "dias": 30, "findings": [], "overview": {"gasto_ws": {}},
                     "tempestividade": {"fluxos": [fluxo(w, f"job:{w}") for w in WS], "nos": {"sintetico": nos},
                                        "arestas": {"sintetico": [[f"job:{w}", f"tabela:t{w}"] for w in WS]}}})
    assert [f["chave"] for f in A.tempestividade(None, "sintetico", workspaces="222")["fluxos"]] == ["job:222"]
    m = A.tempestividade_mapa(None, "sintetico", workspaces="222")
    assert {n["id"] for n in m["nos"]} == {"job:222", "tabela:t222"} and len(m["arestas"]) == 1
    assert len(A.tempestividade_mapa(None, "sintetico")["nos"]) == 4
    assert A.latest(None, "sintetico", workspaces="222")["scan"]["tempestividade_n"] == 1
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        A.tempestividade_grafo("job:111", None, "sintetico", workspaces="222")


def test_tempestividade_recorta_produtores_mas_mantem_consumidores_de_outros_workspaces(monkeypatch):
    """Tabela escrita no 111 e lida por um dashboard do 222 (o consumidor que limita): com o filtro no 111, o fluxo continua
    com o dashboard, a cadência limitante e o workspace de origem marcado no nó."""
    A, st = _app(monkeypatch)
    nos = {"job:1": {"id": "job:1", "tipo": "produtor", "subtipo": "JOB", "nome": "etl_111", "workspace_id": "111"},
           "tabela:t1": {"id": "tabela:t1", "tipo": "tabela", "subtipo": "TABELA", "nome": "t1"},
           "dashboard:d222": {"id": "dashboard:d222", "tipo": "consumidor", "subtipo": "DASHBOARD", "nome": "painel", "workspace_id": "222"},
           "genie:g111": {"id": "genie:g111", "tipo": "consumidor", "subtipo": "GENIE", "nome": "genie", "workspace_id": "111"},
           "job:2": {"id": "job:2", "tipo": "produtor", "subtipo": "JOB", "nome": "etl_222", "workspace_id": "222"},
           "tabela:t2": {"id": "tabela:t2", "tipo": "tabela", "subtipo": "TABELA", "nome": "t2"},
           "dashboard:so222": {"id": "dashboard:so222", "tipo": "consumidor", "subtipo": "DASHBOARD", "nome": "outro", "workspace_id": "222"}}
    binding = {"id": "dashboard:d222", "nome": "painel", "subtipo": "DASHBOARD", "consumida_min": 60, "p90_min": 90, "horas": {}}
    f1 = {"chave": "job:1", "raiz": "job:1", "produtor_nome": "etl_111", "workspace_id": "111", "workspace_nome": WS["111"],
          "origem": "sintetico", "finding_id": None, "status": "limitado", "economia_mensal": 0.0, "necessaria_min": 60,
          "ids": ["job:1", "tabela:t1", "dashboard:d222", "genie:g111"], "caminho": ["job:1", "tabela:t1", "dashboard:d222"],
          "binding": binding}
    f2 = {"chave": "job:2", "raiz": "job:2", "produtor_nome": "etl_222", "workspace_id": "222", "workspace_nome": WS["222"],
          "origem": "sintetico", "finding_id": None, "status": "ok", "economia_mensal": 0.0,
          "ids": ["job:2", "tabela:t2", "dashboard:so222"], "caminho": [], "binding": None}
    ars = [["job:1", "tabela:t1"], ["tabela:t1", "dashboard:d222"], ["tabela:t1", "genie:g111"], ["job:2", "tabela:t2"],
           ["tabela:t2", "dashboard:so222"]]
    st.scans.append({"scan_id": "s", "fonte": "sintetico", "workspaces": list(WS), "dias": 30, "findings": [], "overview": {"gasto_ws": {}},
                     "tempestividade": {"fluxos": [f1, f2], "nos": {"sintetico": nos}, "arestas": {"sintetico": ars}}})

    lista = A.tempestividade(None, "sintetico", workspaces="111")["fluxos"]
    assert [f["chave"] for f in lista] == ["job:1"]
    assert lista[0]["binding"]["id"] == "dashboard:d222" and lista[0]["necessaria_min"] == 60, "a cadência limitante vem do 222"
    g = A.tempestividade_grafo("job:1", None, "sintetico", workspaces="111")
    por_id = {n["id"]: n for n in g["nos"]}
    assert set(por_id) == {"job:1", "tabela:t1", "dashboard:d222", "genie:g111"}
    assert por_id["dashboard:d222"]["status"] == "limitado" and por_id["dashboard:d222"]["workspace_externo"]
    assert por_id["dashboard:d222"]["workspace_nome"] == WS["222"]
    assert "workspace_externo" not in por_id["genie:g111"], "consumidor do mesmo workspace não leva marca"
    assert {(a["de"], a["para"]) for a in g["arestas"]} >= {("tabela:t1", "dashboard:d222")}
    m = A.tempestividade_mapa(None, "sintetico", workspaces="111")
    ids = {n["id"] for n in m["nos"]}
    assert "dashboard:d222" in ids and not ids & {"job:2", "tabela:t2", "dashboard:so222"}, "produtores do 222 ficam de fora"
    assert next(n for n in m["nos"] if n["id"] == "dashboard:d222")["workspace_externo"]
    # O mesmo dado no pacote exportado com o filtro: o consumidor do 222 continua no grafo do fluxo do 111.
    resumo = json.loads(zipfile.ZipFile(io.BytesIO(A.export_pacote(None, fonte="sintetico", anonimizar=False, workspaces="111").body))
                        .read("resumo.json"))
    assert "dashboard:d222" in resumo["tempestividade"]["nos"]["sintetico"]
    assert "dashboard:so222" not in resumo["tempestividade"]["nos"]["sintetico"]


def test_rotas_do_filtro_apontam_para_os_endpoints_e_aceitam_workspaces():
    """No nível das rotas (os outros testes chamam as funções direto): cada rota GET do filtro é o endpoint certo, sem
    corpo, e tem o parâmetro `workspaces` na query."""
    import app as A
    from fastapi.routing import APIRoute

    rotas = {r.path: r for r in A.app.routes if isinstance(r, APIRoute)}
    esperado = {"/api/scan/latest": "latest", "/api/export.csv": "export_csv", "/api/export/inventario.csv": "export_inventario",
                "/api/export/pacote": "export_pacote", "/api/tempestividade": "tempestividade",
                "/api/tempestividade/mapa": "tempestividade_mapa", "/api/tempestividade/{chave}": "tempestividade_grafo"}
    for path, nome in esperado.items():
        r = rotas[path]
        assert r.endpoint.__name__ == nome, (path, r.endpoint.__name__)
        assert "workspaces" in {p.name for p in r.dependant.query_params}, path
    for r in rotas.values():
        if "GET" in r.methods:
            assert r.body_field is None, f"GET {r.path} ({r.endpoint.__name__}) não pode exigir corpo"


def test_corte_de_gravacao_garante_linhas_de_cada_workspace():
    rows = [{"workspace_id": "1", "i": i} for i in range(10)] + [{"workspace_id": "2", "i": i} for i in range(5)]
    out, cortes = cortar_por_ws(rows, 4, por_ws=2)
    assert [r["workspace_id"] for r in out] == ["1"] * 4 + ["2"] * 2
    assert cortes == {"1": 10, "2": 5}
    assert cortar_por_ws(out, 4, por_ws=2)[0] == out, "idempotente"
    assert cortar_por_ws(rows, 100)[1] == {}


def test_escopo_da_ultima_analise_para_a_selecao_inicial(monkeypatch):
    A, _ = _app(monkeypatch)
    assert A.latest(None, "sintetico", escopo=True)["escopo"] is None
    _analisar(A, ["222"])
    e = A.latest(None, "sintetico", escopo=True)["escopo"]
    assert e["workspaces"] == ["222"] and set(e) == {"scan_id", "iniciado_em", "workspaces"}
