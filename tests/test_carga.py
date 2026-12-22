"""Carga das análises gravadas: resultado grande (EXTERNAL_LINKS), carga por partes, JSON inválido e recarga sob demanda."""

import json

import pytest

import core
from core import DatabricksError, Reader
from store import DeltaStore

COLS = {"schema": {"columns": [{"name": "payload", "type_name": "STRING"}]}}
EXCEDE = {"statement_id": "s1", "status": {"state": "FAILED", "error": {"message": (
    "Inline byte limit exceeded. Statements executed with disposition=INLINE can have a result size of at most 26214400 bytes. "
    "Please execute the statement with disposition=EXTERNAL_LINKS if you want to download the full result.")}}}


def _reader(monkeypatch, respostas, downloads):
    r = Reader("wh", "llm")
    chamadas = []

    def api(method, path, timeout=60, **kw):
        chamadas.append((method, path, (kw.get("json") or {}).get("disposition")))
        return respostas.pop(0)

    class Resp:
        def __init__(self, dados):
            self.status_code, self.text = 200, json.dumps(dados)

    def get(url, timeout=None, headers=None):
        downloads.append((url, headers or {}))
        return Resp([[f"linha de {url[-1]}"]])

    monkeypatch.setattr(r, "api", api)
    monkeypatch.setattr(core.requests, "get", get)
    monkeypatch.setattr(core.time, "sleep", lambda s: None)
    return r, chamadas


LINKS = {"statement_id": "s2", "status": {"state": "SUCCEEDED"}, "manifest": COLS,
         "result": {"external_links": [{"chunk_index": 0, "external_link": "https://storage.example/a",
                                        "next_chunk_internal_link": "/api/2.0/sql/statements/s2/result/chunks/1"}]}}
CHUNK1 = {"external_links": [{"chunk_index": 1, "external_link": "https://storage.example/b"}]}


def test_resultado_acima_do_inline_cai_para_external_links(monkeypatch):
    downloads = []
    r, chamadas = _reader(monkeypatch, [EXCEDE, LINKS, CHUNK1], downloads)
    assert r.sql("SELECT payload FROM achados") == [{"payload": "linha de a"}, {"payload": "linha de b"}]
    assert [c[2] for c in chamadas if c[0] == "POST"] == ["INLINE", "EXTERNAL_LINKS"]
    assert ("GET", "/api/2.0/sql/statements/s2/result/chunks/1", None) in chamadas
    assert [u for u, _ in downloads] == ["https://storage.example/a", "https://storage.example/b"]
    assert all("Authorization" not in h for _, h in downloads), "o link pré-assinado não recebe o token do workspace"


def test_grande_vai_direto_para_external_links_e_outros_erros_nao_mudam_de_disposition(monkeypatch):
    downloads = []
    r, chamadas = _reader(monkeypatch, [{**LINKS, "result": {"external_links": [{"external_link": "https://storage.example/c"}]}}], downloads)
    assert r.sql("SELECT 1", grande=True) == [{"payload": "linha de c"}]
    assert [c[2] for c in chamadas] == ["EXTERNAL_LINKS"]
    r, chamadas = _reader(monkeypatch, [{"status": {"state": "FAILED", "error": {"message": "PERMISSION_DENIED: SELECT"}}}], [])
    with pytest.raises(DatabricksError, match="PERMISSION_DENIED"):
        r.sql("SELECT 1")
    assert len(chamadas) == 1


# ---- carga por partes -----------------------------------------------------------------------

def _achado(i, ws, eco=10.0):
    return {"id": f"f{i}", "check_id": "C03", "workspace_id": ws, "prioridade": 2, "economia_mensal": eco, "titulo": {"pt-BR": "x"}}


class Leitor:
    """Responde pelas tabelas citadas no SQL. `falhas`: trecho do SQL -> exceção."""

    def __init__(self, achados, falhas=None, payload_ruim=False):
        self.achados, self.falhas, self.payload_ruim = achados, falhas or {}, payload_ruim
        self.sqls = []

    def sql(self, stmt, params=None, timeout_s=240, grande=False):
        self.sqls.append(stmt)
        for trecho, e in self.falhas.items():
            if trecho in stmt:
                raise e
        if "`mudancas`" in stmt:
            return [{"payload": json.dumps({"change_id": "c1", "estado": "aplicada"})}] + ([{"payload": "{quebrado"}] if self.payload_ruim else [])
        if "`auditoria`" in stmt:
            return [{"evento_id": "e1", "ts": "2026-12-01T10:00:00", "evento": "scan", "detalhes": "{}"}]
        if "`configuracao`" in stmt or "`resolucoes`" in stmt:
            return []
        if "`scans`" in stmt and "get_json_object(resumo, '$.elapsed_s')" in stmt:
            return []
        if "`scans`" in stmt:
            resumo = {"scan_id": "scan-1", "fonte": "real", "iniciado_em": "2026-12-01T18:27:05", "workspaces": ["1", "2"], "dias": 30}
            return [{"scan_id": "scan-1", "resumo": json.dumps(resumo), "tabelas": "[]", "status": "ok"}]
        if "GROUP BY 1" in stmt:
            ws = sorted({a["workspace_id"] for a in self.achados})
            return [{"ws": w, "n": 1, "b": 9 * 1024 * 1024} for w in ws]
        if "`achados`" in stmt:
            out = [{"payload": json.dumps(a)} for a in self.achados if f"'{a['workspace_id']}'" in stmt]
            return out + ([{"payload": "{quebrado"}] if self.payload_ruim and "'1'" in stmt else [])
        raise AssertionError(stmt)


def test_uma_parte_que_falha_nao_derruba_as_outras(cfg):
    st = DeltaStore(Leitor([_achado(1, "1"), _achado(2, "2")], {"`auditoria`": DatabricksError(403, "PERMISSION_DENIED: auditoria")}), cfg)
    c = st.load()
    assert not c["ok"] and list(c["erros"]) == ["auditoria"] and "PERMISSION_DENIED" in c["erros"]["auditoria"]
    s = st.latest_scan("real")
    assert s and {f["id"] for f in s["findings"]} == {"f1", "f2"} and not s.get("aviso_carga")
    assert "c1" in st.changes
    assert "auditoria" in st.erro_carga()


def test_achados_em_lotes_e_lote_que_falha_deixa_a_analise_com_aviso(cfg):
    r = Leitor([_achado(1, "1"), _achado(2, "2")], {"IN ('2')": DatabricksError(504, "Consulta excedeu o tempo limite (240 s).")})
    st = DeltaStore(r, cfg)
    c = st.load()
    lotes = [s for s in r.sqls if "SELECT payload FROM" in s and "`achados`" in s]
    assert len(lotes) == 2, "9 MiB por workspace: um lote por workspace (limite de 12 MiB por lote)"
    s = st.latest_scan("real")
    assert [f["id"] for f in s["findings"]] == ["f1"]
    assert "tempo limite" in s["aviso_carga"] and not c["ok"] and "achados scan-1" in c["erros"]


def test_json_invalido_pula_so_a_linha(cfg):
    st = DeltaStore(Leitor([_achado(1, "1")], payload_ruim=True), cfg)
    c = st.load()
    assert c["ok"] and c["linhas_invalidas"] == 2
    assert [f["id"] for f in st.latest_scan("real")["findings"]] == ["f1"] and list(st.changes) == ["c1"]


def test_resumo_invalido_vira_erro_da_parte_analises(cfg):
    class Ruim(Leitor):
        def sql(self, stmt, params=None, timeout_s=240, grande=False):
            if "`scans`" in stmt and "QUALIFY" in stmt:
                return [{"scan_id": "scan-1", "resumo": "{nao e json", "tabelas": "[]", "status": "ok"}]
            return super().sql(stmt, params, timeout_s, grande)

    st = DeltaStore(Ruim([]), cfg)
    c = st.load()
    assert "analises" in c["erros"] and st.latest_scan("real") is None and "c1" in st.changes


def test_recarga_nao_duplica_e_preserva_analise_nova(cfg):
    st = DeltaStore(Leitor([_achado(1, "1")]), cfg)
    st.load()
    st.scans.append({"scan_id": "scan-nova", "fonte": "real", "iniciado_em": "2026-12-02T09:00:00", "findings": []})
    st.load()
    assert [s["scan_id"] for s in st.scans] == ["scan-1", "scan-nova"] and len(st.audit_log) == 1
    assert st.latest_scan("real")["scan_id"] == "scan-nova"


# ---- recarga sob demanda no /api/scan/latest ---------------------------------------------------

def test_latest_recarrega_a_fonte_quando_a_carga_falhou(cfg, monkeypatch):
    import app as A

    falhas = {"`scans`": DatabricksError(400, "Inline byte limit exceeded.")}
    r = Leitor([_achado(1, "1")], falhas)
    st = DeltaStore(r, cfg)
    st.load()
    assert st.latest_scan("real") is None and "analises" in st.carga["erros"]
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    monkeypatch.setattr(A, "_fonte", lambda v: v)
    monkeypatch.setattr(A, "_ultima_recarga", {})
    monkeypatch.setitem(A.STATE, "store_ok", True)
    A.CARGA_PRONTA.set()

    vazio = A.latest(None, "real")
    assert vazio["scan"] is None and "Inline byte limit" in vazio["carga_erro"], "a tela diz que há análise que não carregou"
    consultas = len(r.sqls)
    assert A.latest(None, "real")["scan"] is None and len(r.sqls) == consultas, "throttle: não tenta de novo em seguida"

    falhas.clear()
    A._ultima_recarga.clear()
    s = A.latest(None, "real")["scan"]
    assert s["scan_id"] == "scan-1" and [f["id"] for f in s["findings"]] == ["f1"]
    assert st.carga["ok"] and not A.STATE["store_erro"]
    assert any("IN ('real')" in x for x in r.sqls), "a recarga sob demanda lê só a fonte pedida"


def test_admin_recarregar(cfg, monkeypatch):
    import app as A

    st = DeltaStore(Leitor([_achado(1, "1")], {"`scans`": DatabricksError(504, "tempo")}), cfg)
    st.load()
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": type("P", (), {"as_dict": lambda self: {"email": "a@b"}})())
    monkeypatch.setattr(st, "_persist_audit", lambda ev: None)
    st.r.falhas.clear()
    out = A.recarregar(None)
    assert out["carga"]["ok"] and out["analises"][0]["scan_id"] == "scan-1" and out["analises"][0]["achados"] == 1


# ---- detalhe do achado fora da memória --------------------------------------------------------

def test_detalhe_do_achado_cai_para_a_tabela_quando_nao_esta_na_memoria(cfg, monkeypatch):
    import app as A

    class Gravado(Leitor):
        def sql(self, stmt, params=None, timeout_s=240, grande=False):
            if "a.finding_id = :fid" in stmt:
                self.sqls.append(stmt)
                return [{"payload": json.dumps({**_achado(9, "1"), "id": params["fid"]}), "scan_id": "scan-0"}] \
                    if params["fid"] == "932a9b3ab269b2d7" else []
            return super().sql(stmt, params, timeout_s, grande)

    st = DeltaStore(Gravado([_achado(1, "1")]), cfg)
    st.load()
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "_GRAVADOS", {})
    A.CARGA_PRONTA.set()
    assert A._finding("f1")["id"] == "f1", "na memória: não consulta a tabela"
    f = A._finding("932a9b3ab269b2d7")
    assert f["id"] == "932a9b3ab269b2d7" and f["_scan_id"] == "scan-0"
    n = len(st.r.sqls)
    A._finding("932a9b3ab269b2d7")
    assert len(st.r.sqls) == n, "cache curto: o drawer chama vários endpoints do mesmo achado"
    with pytest.raises(A.HTTPException) as e:
        A._finding("0000000000000000")
    assert e.value.status_code == 404
    with pytest.raises(A.HTTPException):
        A._finding("x' OR 1=1 --")


def test_dono_vem_da_api_quando_as_system_tables_nao_trazem(monkeypatch):
    import app as A

    chamadas = []

    class R:
        def api_at(self, host, method, path, **kw):
            chamadas.append((path, kw.get("params")))
            return {"creator_user_name": "rodrigo@exemplo.com.br"}

    monkeypatch.setattr(A, "READER", R())
    monkeypatch.setattr(A, "_DONOS", {})
    f = {"id": "a", "origem": "real", "objeto_tipo": "job", "objeto_id": "323676", "workspace_url": "https://x",
         "evidencia": [{"k": "dono", "v": "—", "u": ""}], "extra": {}}
    out = A._com_dono(f)
    assert [e["v"] for e in out["evidencia"] if e["k"] == "dono"] == ["rodrigo@exemplo.com.br"] and out["extra"]["dono"] == "rodrigo@exemplo.com.br"
    assert chamadas == [("/api/2.2/jobs/get", {"job_id": "323676"})]
    A._com_dono(f)
    assert len(chamadas) == 1, "cache por objeto"
    c02 = {**f, "objeto_tipo": "cluster", "evidencia": [], "extra": {"owned_by": "ana@exemplo.com.br"}}
    assert A._com_dono(c02)["evidencia"] == [{"k": "dono", "v": "ana@exemplo.com.br", "u": ""}], "C02: dono das system tables vira evidência"


def test_analise_anterior_carrega_sob_demanda_e_resolucao_grava_na_tabela(cfg):
    r = Leitor([_achado(1, "1"), _achado(2, "2")])
    st = DeltaStore(r, cfg)
    s = st.get_scan("scan-1")
    assert {f["id"] for f in s["findings"]} == {"f1", "f2"} and "scan-1" in st.anteriores and not st.scans
    n = len(r.sqls)
    assert st.get_scan("scan-1") is s and len(r.sqls) == n, "cache: não lê de novo"

    gravados = []
    st.r = type("R", (), {"sql": lambda self, stmt, params=None, **kw: gravados.append((stmt, params)) or []})()
    reg = st.save_resolucao({"finding_id": "f1", "estado": "resolvido", "check_id": "C02", "pessoa_email": "g@exemplo", "motivo": "migrado"})
    assert st.resolucoes["f1"] is reg and reg["ts"]
    stmt, params = gravados[0]
    assert "`resolucoes`" in stmt and params["fid"] == "f1" and json.loads(params["payload"])["motivo"] == "migrado"
