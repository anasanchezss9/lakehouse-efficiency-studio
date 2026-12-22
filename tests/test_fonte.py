"""Fonte de dados: cada fonte mostra só a própria análise, e o nome da organização segue a fonte."""

import copy

import config
from store import MemoryStore


def _scan(i, fonte):
    return {"scan_id": f"s{i}", "fonte": fonte, "workspaces": ["1"], "dias": 30, "findings": [{"id": f"f{i}", "origem": fonte}]}


def test_ultima_analise_por_fonte_nunca_mistura():
    st = MemoryStore()
    st.save_scan(_scan(1, "real"))
    st.save_scan(_scan(2, "misto"))
    assert st.latest_scan("real")["scan_id"] == "s1"
    assert st.latest_scan("misto")["scan_id"] == "s2"
    assert st.latest_scan("sintetico") is None, "sem análise sintética: estado vazio, não a de outra fonte"
    st.save_scan(_scan(3, "real"))
    assert st.latest_scan("real")["scan_id"] == "s3" and st.latest_scan()["scan_id"] == "s3"
    assert [s["scan_id"] for s in st.latest_scans()] == ["s3", "s2"]


def test_analise_antiga_sem_fonte_conta_como_sintetica():
    st = MemoryStore()
    st.save_scan({"scan_id": "velho", "workspaces": [], "dias": 30, "findings": []})
    assert st.latest_scan("sintetico")["scan_id"] == "velho" and st.latest_scan("real") is None


def test_historico_por_fonte_sobrevive_a_muitas_analises_de_outra():
    st = MemoryStore()
    st.save_scan(_scan(0, "real"))
    for i in range(1, 12):
        st.save_scan(_scan(i, "misto"))
    assert st.latest_scan("real")["scan_id"] == "s0"


def test_nome_da_organizacao_por_origem(cfg):
    c = copy.deepcopy(cfg)
    c["organizacao"] = {"nome": "Aurora Varejo (empresa fictícia)", "nome_real": "Databricks · demo", "logo": ""}
    assert config.org_nome(c, "sintetico") == "Aurora Varejo (empresa fictícia)"
    assert config.org_nome(c, "real") == "Databricks · demo"
    c["organizacao"]["nome_real"] = ""
    assert "Aurora" not in config.org_nome(c, "real")
    c["modo"] = "producao"
    c["organizacao"]["nome"] = "Cliente SA"
    assert config.org_nome(c, "real") == "Cliente SA"


def test_guia_de_achado_real_nao_usa_nome_ficticio(cfg):
    import guides
    c = copy.deepcopy(cfg)
    c["organizacao"] = {"nome": "Aurora Varejo (empresa fictícia)", "nome_real": "Databricks · demo", "logo": ""}
    f = {"id": "x", "check_id": "C03", "categoria": "custo", "severidade": "media", "workspace_id": "1", "workspace_nome": "hub",
         "workspace_url": "https://h", "objeto_tipo": "cluster", "objeto_id": "c1", "objeto_nome": "c1", "origem": "real",
         "titulo": {"pt-BR": "t", "en": "t"}, "resumo": {"pt-BR": "r", "en": "r"}, "evidencia": [], "economia_mensal": 0,
         "confianca": "baixa", "esforco": "trivial", "acao": {"tipo": "definir_auto_termination", "params": {"minutos": 60}},
         "travas": [], "extra": {}, "link": "", "recomendacao": "definir_auto_termination", "amostra": ""}
    md = guides.render(f, "pt-BR", c)["markdown"]
    assert "Aurora" not in md and "Databricks · demo" in md


def _achado(fid, check, origem, economia, objeto_tipo="cluster", extra=None):
    return {"id": fid, "check_id": check, "categoria": "custo", "severidade": "media", "workspace_id": "1", "workspace_nome": "hub",
            "workspace_url": "https://h", "objeto_tipo": objeto_tipo, "objeto_id": f"o-{fid}", "objeto_nome": f"o-{fid}",
            "origem": origem, "status": "aberto", "area": "vendas", "titulo": {"pt-BR": "t", "en": "t"}, "resumo": {"pt-BR": "r", "en": "r"},
            "evidencia": [], "economia_mensal": economia, "custo_base_mensal": economia * 2, "confianca": "media", "esforco": "baixo",
            "acao": None, "travas": [], "extra": extra or {}, "link": "", "recomendacao": "", "amostra": ""}


def _scan_analises_novas(i, fonte, origem):
    return {"scan_id": f"n{i}", "fonte": fonte, "workspaces": ["1"], "dias": 30, "status": {},
            "findings": [_achado(f"{fonte}-c02", "C02", origem, 100.0, extra={"policy_id": f"pol-{fonte}"}),
                         _achado(f"{fonte}-c32", "C32", origem, 50.0),
                         _achado(f"{fonte}-c09", "C09", origem, 0.0, objeto_tipo="catalogo")],
            "inventario": [{"origem": origem, "workspace": "hub", "cluster_id": f"cl-{fonte}", "cluster": f"cl-{fonte}", "jobs": ["j1"]}]}


def test_analises_novas_seguem_a_fonte(monkeypatch):
    """Matriz, recorte do C02, checks novos (C32, C09) e inventário de compute (C38) vêm só da análise da fonte pedida."""
    import app as A

    st = MemoryStore()
    st.save_scan(_scan_analises_novas(1, "real", "real"))
    st.save_scan(_scan_analises_novas(2, "misto", "sintetico"))
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    monkeypatch.setattr(A, "_fonte", lambda v: v)

    r = A.latest(None, "real")["scan"]
    assert {f["id"] for f in r["findings"]} == {"real-c02", "real-c32", "real-c09"}
    assert r["matriz"]["pontos"] and "misto" not in str(r["matriz"]["pontos"])
    assert [g["policy_id"] for g in r["recorte_c02"]] == ["pol-real"]
    assert r["inventario"][0]["cluster_id"] == "cl-real"
    assert A.latest(None, "sintetico")["scan"] is None, "sem análise sintética: estado vazio"

    csv_real = A.export_inventario(None, "real").body.decode()
    assert "cl-real" in csv_real and "cl-misto" not in csv_real
    assert "cl-misto" in A.export_inventario(None, "misto").body.decode()
    csv_achados = A.export_csv(None, "pt-BR", "misto").body.decode()
    assert "o-misto-c32" in csv_achados and "o-misto-c09" in csv_achados and "o-real" not in csv_achados


def test_gravacao_de_analise_grande_nao_usa_parametros(cfg):
    from store import DeltaStore

    class Leitor:
        def __init__(self):
            self.chamadas = []

        def sql(self, stmt, params=None):
            self.chamadas.append((stmt, params))
            assert sum(len(str(v)) for v in (params or {}).values()) < 1_000_000, "parâmetros passam do limite de 1 MB"
            return []

    r = Leitor()
    st = DeltaStore(r, cfg)
    grande = [{"tabela": f"cat.s.t{i}", "descricao": "x" * 500} for i in range(5000)]
    achado = {"id": "f9", "check_id": "C03", "workspace_id": "1", "objeto_tipo": "cluster", "objeto_id": "c'1", "economia_mensal": 1.5,
              "origem": "real"}
    st.save_scan({**_scan(9, "real"), "findings": [achado], "pessoa_email": "a@b", "tabelas": grande})
    assert not st.persist_errors
    insercoes = [s for s, _ in r.chamadas if s.startswith("INSERT")]
    assert "achados" in insercoes[0] and "scans" in insercoes[-1], "achados antes do registro da análise"
    assert "'real'" not in insercoes[-1] or '"fonte": "real"' in insercoes[-1]
