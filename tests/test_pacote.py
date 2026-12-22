"""Pacote "Exportar para análise": conteúdo, anonimização (nenhum identificador original no ZIP), mapeamento fora do ZIP,
auditoria e importação como análise somente leitura."""

import io
import json
import zipfile

import pytest

import pacote
from store import MemoryStore

# Identificadores distintivos espalhados pela análise: nenhum pode sobrar no pacote anonimizado.
ORIGINAIS = ["8812345678901234", "ws-producao-varejo-sul", "445566778899", "etl_vendas_diario", "0412-112233-abcd99",
             "cluster-ingestao-kafka", "5a6b7c8d9e0f1a2b", "warehouse-bi-financeiro", "9f8e7d6c-1111-2222-3333-444455556666",
             "pipeline_pedidos_cdc", "catalogo_varejo_prd", "vendas_gold", "fato_pedidos_hora", "maria.silva@cliente.com.br",
             "joao.souza@cliente.com.br", "https://adb-8812345678901234.11.azuredatabricks.net", "Cliente Varejo SA",
             "dash-0001-receita", "consulta_monitor_ruptura"]


def _scan():
    ws, ws_nome = "8812345678901234", "ws-producao-varejo-sul"
    f1 = {"id": "f-job", "check_id": "C06", "categoria": "custo", "severidade": "alta", "workspace_id": ws, "workspace_nome": ws_nome,
          "workspace_url": "https://adb-8812345678901234.11.azuredatabricks.net", "workspace_proposito": "producao",
          "objeto_tipo": "job", "objeto_id": "445566778899", "objeto_nome": "etl_vendas_diario",
          "titulo": {"pt-BR": "Job etl_vendas_diario roda a cada 5 min", "en": "Job etl_vendas_diario runs every 5 min"},
          "resumo": {"pt-BR": "O job etl_vendas_diario (445566778899) de maria.silva@cliente.com.br escreve em "
                              "catalogo_varejo_prd.vendas_gold.fato_pedidos_hora no ws-producao-varejo-sul.",
                     "en": "Job etl_vendas_diario owned by maria.silva@cliente.com.br writes to catalogo_varejo_prd.vendas_gold.fato_pedidos_hora."},
          "evidencia": [{"k": "execucoes_dia", "v": 288, "u": ""}, {"k": "custo_mensal", "v": 12345.67, "u": "BRL"}],
          "economia_mensal": 4000.0, "economia_mensal_usd": 740.0, "confianca": "media", "amostra": "30 dias", "esforco": "medio",
          "prioridade": 1000, "acao": {"tipo": "ajustar_agendamento", "params": {"job_id": "445566778899", "cron": "0 0 * * * ?"}},
          "recomendacao": "reduzir_frequencia", "travas": [], "link": "https://adb-8812345678901234.11.azuredatabricks.net/jobs/445566778899",
          "extra": {"job_id": "445566778899", "dono": "maria.silva@cliente.com.br",
                    "link_produtor": "https://adb-8812345678901234.11.azuredatabricks.net/jobs/445566778899", "tags": {"area": "vendas", "squad": "consulta_monitor_ruptura"},
                    "tabela": "catalogo_varejo_prd.vendas_gold.fato_pedidos_hora", "node_type": "n2-highmem-8", "runtime": "15.4.x-scala2.12"},
          "origem": "real", "status": "aberto", "custo_base_mensal": 12345.67, "custo_ref": "job:445566778899", "area": "vendas"}
    f2 = {**f1, "id": "f-cl", "check_id": "C03", "objeto_tipo": "cluster", "objeto_id": "0412-112233-abcd99", "objeto_nome": "cluster-ingestao-kafka",
          "titulo": {"pt-BR": "cluster-ingestao-kafka sem auto-termination", "en": "cluster-ingestao-kafka without auto-termination"},
          "resumo": {"pt-BR": "Criado por joao.souza@cliente.com.br.", "en": "Created by joao.souza@cliente.com.br."},
          "acao": {"tipo": "definir_auto_termination", "params": {"cluster_id": "0412-112233-abcd99", "minutos": 30}},
          "extra": {"cluster_id": "0412-112233-abcd99", "owned_by": "joao.souza@cliente.com.br", "worker_node_type": "n2-standard-4"},
          "custo_ref": "cluster:0412-112233-abcd99", "economia_mensal": 900.0}
    f3 = {**f1, "id": "f-wh", "check_id": "C05", "objeto_tipo": "warehouse", "objeto_id": "5a6b7c8d9e0f1a2b", "objeto_nome": "warehouse-bi-financeiro",
          "titulo": {"pt-BR": "warehouse-bi-financeiro com auto-stop alto", "en": "warehouse-bi-financeiro with high auto-stop"},
          "resumo": {"pt-BR": "Endpoint 9f8e7d6c-1111-2222-3333-444455556666 e pipeline_pedidos_cdc.", "en": "x"},
          "acao": None, "extra": {"warehouse_id": "5a6b7c8d9e0f1a2b", "pipeline_id": "pipeline_pedidos_cdc", "catalog_id": "9f8e7d6c-1111-2222-3333-444455556666"},
          "custo_ref": "warehouse:5a6b7c8d9e0f1a2b", "economia_mensal": 300.0}
    nos = {"job:445566778899": {"id": "job:445566778899", "tipo": "produtor", "nome": "etl_vendas_diario", "objeto_id": "445566778899"},
           "tabela:catalogo_varejo_prd.vendas_gold.fato_pedidos_hora": {"id": "tabela:catalogo_varejo_prd.vendas_gold.fato_pedidos_hora",
                                                                        "tipo": "tabela", "nome": "catalogo_varejo_prd.vendas_gold.fato_pedidos_hora"},
           "consumidor:dash-0001-receita": {"id": "consumidor:dash-0001-receita", "tipo": "consumidor", "subtipo": "DASHBOARD",
                                            "nome": "dash-0001-receita", "objeto_id": "dash-0001-receita"}}
    return {"scan_id": "scan-abc", "iniciado_em": "2026-11-30T10:00:00", "pessoa_email": "maria.silva@cliente.com.br",
            "workspaces": [ws], "dias": 30, "fonte": "real", "elapsed_s": 120.0,
            "status": {"C06": {"status": "ok", "achados": 1, "seg": 10.0, "nome": {"pt-BR": "x", "en": "x"}, "categoria": "custo"},
                       "C09": {"status": "ok", "achados": 0, "seg": 220.0, "parcial": ["c09_data_classification.sql (lote 1/1)"],
                               "erro": "lote 1/1: Consulta excedeu o tempo limite (240 s).", "nome": {"pt-BR": "y", "en": "y"}},
                       "PRECOS": {"status": "ok", "desconto": 0.2, "fonte_desconto": "account_prices", "fonte_vm": "preco_vm"}},
            "overview": {"gasto_mensal": 99999.0, "por_workspace": {ws_nome: 99999.0}, "economia_mensal": 5200.0, "achados": 3},
            "findings": [f1, f2, f3],
            "tabelas": [{"tabela": "catalogo_varejo_prd.vendas_gold.fato_pedidos_hora", "workspace_id": ws, "workspace_nome": ws_nome,
                         "produtor_id": "445566778899", "produtor_nome": "etl_vendas_diario", "escritas_dia": 288, "leituras_dia": 4}],
            "tempestividade": {"fluxos": [{"chave": "job:445566778899", "raiz": "job:445566778899", "produtor_nome": "etl_vendas_diario",
                                           "workspace_id": ws, "workspace_nome": ws_nome, "origem": "real", "finding_id": "f-job",
                                           "ids": list(nos), "caminho": list(nos)[:2],
                                           "explicacao": {"pt-BR": "limitado por dash-0001-receita", "en": "limited by dash-0001-receita"}}],
                               "nos": {"real": nos}, "arestas": {"real": [list(nos)[:2], list(nos)[1:]]}, "truncado": {"real": False}},
            "inventario": [{"origem": "real", "workspace_id": ws, "workspace": ws_nome, "cluster_id": "0412-112233-abcd99",
                            "cluster": "cluster-ingestao-kafka", "dono": "joao.souza@cliente.com.br", "tipo_no_worker": "n2-standard-4",
                            "runtime": "15.4.x-scala2.12", "exemplos_jobs": ["etl_vendas_diario"], "custo_dbu_mensal": 5000.0}],
            "ao_vivo": {"ativo": False}}


def _app(monkeypatch, cfg_extra=None):
    import app as A
    from roles import Pessoa
    st = MemoryStore()
    st.scans.append(_scan())
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": Pessoa(email="ana@x.com", id="1", papeis={"admin", "usuario"}))
    monkeypatch.setattr(A, "_fonte", lambda v: v or "real")
    monkeypatch.setitem(A.CFG, "organizacao", {**A.CFG["organizacao"], "nome": "Cliente Varejo SA"})
    monkeypatch.setattr(A, "STATE", {**A.STATE, "propositos": {"real": {"8812345678901234": {"proposito": "producao"}}}})
    return A, st


def _zip(resp) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(resp.body)) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist()}


def test_pacote_anonimizado_nao_tem_nenhum_identificador_original(monkeypatch):
    A, st = _app(monkeypatch)
    r = A.export_pacote(None, fonte="real", anonimizar=True, lang="pt-BR")
    arqs = _zip(r)
    assert set(arqs) == set(pacote.ARQUIVOS)
    for nome, texto in arqs.items():
        for o in ORIGINAIS:
            assert o.lower() not in texto.lower(), f"{o} apareceu em {nome}"
    # Custos, contagens, tipos de nó, runtime, SKUs, limiares e a área de chargeback ficam.
    achados = json.loads(arqs["achados.json"])
    job = next(f for f in achados if f["check_id"] == "C06")
    assert job["economia_mensal"] == 4000.0 and job["evidencia"][0]["v"] == 288 and job["area"] == "vendas"
    assert job["extra"]["node_type"] == "n2-highmem-8" and job["extra"]["runtime"] == "15.4.x-scala2.12"
    assert job["acao"]["params"]["cron"] == "0 0 * * * ?" and job["acao"]["params"]["job_id"].startswith("job-")
    assert job["workspace_id"].startswith("ws-") and "link" not in job and "workspace_url" not in job
    man = json.loads(arqs["manifesto.json"])
    assert man["anonimizado"] and man["limiares"]["C09"]["timeout_lote_s"] > 0 and man["ambiente"]["desconto_usado"] == 0.2
    assert man["workspaces"]["por_proposito"] == {"producao": 1}


def test_pseudonimos_estaveis_no_pacote_e_diferentes_entre_exportacoes(monkeypatch):
    A, _ = _app(monkeypatch)
    a1, a2 = _zip(A.export_pacote(None, fonte="real", anonimizar=True)), _zip(A.export_pacote(None, fonte="real", anonimizar=True))
    j1 = json.loads(a1["achados.json"])
    ws = j1[0]["workspace_id"]
    resumo = json.loads(a1["resumo.json"])
    assert all(f["workspace_id"] == ws for f in j1) and resumo["tabelas"][0]["workspace_id"] == ws
    assert resumo["tempestividade"]["fluxos"][0]["workspace_id"] == ws and ws in a1["achados.csv"] and ws in a1["relatorio.html"]
    tabela = resumo["tabelas"][0]["tabela"]
    assert f"tabela:{tabela}" in resumo["tempestividade"]["nos"]["real"], "o nó do grafo usa o mesmo pseudônimo da tabela"
    assert json.loads(a2["achados.json"])[0]["workspace_id"] != ws, "sal novo a cada exportação"


def test_mapeamento_fica_fora_do_zip_e_sai_so_pelo_endpoint(monkeypatch):
    A, st = _app(monkeypatch)
    r = A.export_pacote(None, fonte="real", anonimizar=True)
    eid = r.headers["x-les-export-id"]
    assert "pseudonimo_para_original" not in json.dumps(_zip(r))
    m = json.loads(A.export_mapa(eid, None).body)["pseudonimo_para_original"]
    ws = json.loads(_zip(r)["achados.json"])[0]["workspace_id"]
    assert m[ws] == "8812345678901234 | ws-producao-varejo-sul", "id e nome do workspace no mesmo pseudônimo"
    eventos = [a["evento"] for a in st.list_audit(10)]
    assert "pacote_exportado" in eventos and "pacote_mapa_baixado" in eventos
    ev = next(a for a in st.list_audit(10) if a["evento"] == "pacote_exportado")
    assert ev["pessoa_email"] == "ana@x.com" and ev["detalhes"]["anonimizado"] is True and ev["detalhes"]["scan_id"] == "scan-abc"
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        A.export_mapa("nao-existe", None)


def test_sem_anonimizacao_mantem_nomes_mas_nunca_segredos(monkeypatch):
    A, _ = _app(monkeypatch)
    arqs = _zip(A.export_pacote(None, fonte="real", anonimizar=False, lang="en"))
    assert "etl_vendas_diario" in arqs["achados.json"] and "Summed savings" in arqs["relatorio.html"]
    tudo = json.dumps(arqs)
    for proibido in (A.CFG["executor"].get("client_id") or "exec-x", A.CFG.get("warehouse_id") or "wh-x",
                     A.CFG.get("workspace_hub") or "hub-x", A.CFG["executor"]["secret_scope"] + "/"):
        assert proibido not in tudo
    man = json.loads(arqs["manifesto.json"])
    assert "executor" not in man["configuracao"] and "grupos" not in man["configuracao"] and not man["anonimizado"]
    assert "link_produtor" not in arqs["achados.json"] and "azuredatabricks.net" not in arqs["achados.json"], "links não saem"


def test_csv_e_relatorio_tem_os_campos_pedidos(monkeypatch):
    A, _ = _app(monkeypatch)
    arqs = _zip(A.export_pacote(None, fonte="real", anonimizar=True))
    cab = arqs["achados.csv"].splitlines()[0].split(",")
    for c in ("check", "titulo", "objeto", "workspace", "economia_mensal_bruta", "economia_mensal_liquida", "esforco", "confianca",
              "quadrante", "evidencias", "extra", "status", "recomendacao", "acao"):
        assert c in cab
    resumo = json.loads(arqs["resumo.json"])
    assert {"overview", "cascata", "matriz", "status", "tempestividade", "inventario", "tabelas"} <= set(resumo)
    assert resumo["status"]["C09"]["parcial"], "aviso de timeout parcial no status"
    assert "<html" in arqs["relatorio.html"] and "http" not in arqs["relatorio.html"].replace("<url>", "")
    bruto = sum(f["economia_mensal"] for f in json.loads(arqs["achados.json"]))
    assert f"BRL {bruto:,.0f}".replace(",", ".") in arqs["relatorio.html"], "economia somada = soma bruta dos achados"
    cat = json.loads(arqs["catalogo_tecnico.json"])
    assert "checks" in cat and "system_tables" in cat and "componentes" not in cat


def test_importa_o_pacote_como_analise_somente_leitura(monkeypatch):
    A, st = _app(monkeypatch)
    dados = A.export_pacote(None, fonte="real", anonimizar=True).body
    monkeypatch.setattr(A, "_fonte", lambda v: v or "real")

    class Req:
        headers = {"content-length": str(len(dados))}

        async def body(self):
            return dados
    import asyncio
    out = asyncio.run(A.import_pacote(Req()))
    assert out["fonte"] == "importado" and out["achados"] == 3 and out["anonimizado"]
    assert "importado" in A._fontes()
    lat = A.latest(None, fonte="importado")["scan"]
    assert lat["fonte"] == "importado" and len(lat["findings"]) == 3
    f = lat["findings"][0]
    assert f["origem"] == "importado" and f["acao"] is None and f["id"].startswith("imp-")
    assert not f["disponibilidade"]["automatico"] and f["disponibilidade"]["motivos"][0]["k"] == "importado"
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        A.dry_run(f["id"], A.DryRunIn(), None)
    with pytest.raises(HTTPException):
        A.scan(A.ScanIn(workspaces=["1"], fonte="importado"), None)
    assert A.workspaces(None, fonte="importado")[0]["origens"] == ["importado"]
    assert A.tempestividade(None, fonte="importado")["fluxos"][0]["finding_id"].startswith("imp-")
    cat = A.catalogo_tecnico(None, fonte="importado")
    assert cat["importado"] and cat["checks"] and cat["componentes"] == [] and "system_tables" in cat and "paralelismo" in cat
    assert "pacote_importado" in [a["evento"] for a in st.list_audit(10)]
    A.import_remover(None)
    assert "importado" not in A._fontes()


def _zip_com(**arquivos) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, c in arquivos.items():
            z.writestr(n, c)
    return buf.getvalue()


def test_importacao_valida_formato_versao_e_tamanho(monkeypatch):
    with pytest.raises(pacote.PacoteInvalido, match="não é um ZIP"):
        pacote.ler(b"isto nao e zip")
    with pytest.raises(pacote.PacoteInvalido, match="faltam"):
        pacote.ler(_zip_com(**{"manifesto.json": "{}"}))
    base = {"achados.json": "[]", "resumo.json": "{}"}
    with pytest.raises(pacote.PacoteInvalido, match="Não é um pacote"):
        pacote.ler(_zip_com(**{"manifesto.json": json.dumps({"formato": "outro"}), **base}))
    with pytest.raises(pacote.PacoteInvalido, match="Versão do pacote 99"):
        pacote.ler(_zip_com(**{"manifesto.json": json.dumps({"formato": pacote.FORMATO, "versao_pacote": 99}), **base}))
    monkeypatch.setattr(pacote, "MAX_BYTES", 10)
    with pytest.raises(pacote.PacoteInvalido) as e:
        pacote.ler(b"x" * 11)
    assert e.value.status == 413


def test_objeto_com_nome_de_chave_de_estrutura_nao_quebra_o_pacote(monkeypatch):
    """Ensaio de 30/11: no workspace de demo um objeto se chamava "workspaces" e a troca em texto renomeava a chave do manifesto."""
    A, st = _app(monkeypatch)
    s = st.scans[0]
    s["findings"][0]["extra"]["tabela"] = "manifesto_cat.analise.ambiente"
    s["findings"][1]["objeto_nome"] = "limiares"
    s["findings"][2]["extra"]["catalogo"] = "configuracao"
    arqs = _zip(A.export_pacote(None, fonte="real", anonimizar=True))
    man = json.loads(arqs["manifesto.json"])
    assert {"workspaces", "analise", "ambiente", "limiares", "configuracao"} <= set(man)
    resumo = json.loads(arqs["resumo.json"])
    assert {"overview", "cascata", "matriz", "status", "tempestividade"} <= set(resumo)
    assert "ws-producao-varejo-sul" not in json.dumps(resumo["overview"]["por_workspace"]), "chave de dado continua anonimizada"
    assert all(k.startswith(("job:job-", "tabela:", "consumidor:")) for k in resumo["tempestividade"]["nos"]["real"])


def test_exportacao_grande_em_tempo_linear(monkeypatch):
    """Análise real de 200 workspaces no demo: 1.335 achados e milhares de nós; a troca por regex única levava 84 s."""
    import time
    A, st = _app(monkeypatch)
    s = st.scans[0]
    base = s["findings"][0]
    s["findings"] = [{**base, "id": f"f{i}", "objeto_id": str(10**11 + i), "objeto_nome": f"job_cliente_{i:05d}",
                      "workspace_id": str(8 * 10**15 + i % 200), "workspace_nome": f"ws-cliente-{i % 200:03d}",
                      "resumo": {"pt-BR": f"O job job_cliente_{i:05d} escreve em cat_x.sc_y.tab_{i:05d}; ver sc_y.tab_{i:05d}.", "en": "x"},
                      "extra": {"tabela": f"cat_x.sc_y.tab_{i:05d}", "job_id": str(10**11 + i)}} for i in range(2000)]
    s["workspaces"] = sorted({f["workspace_id"] for f in s["findings"]})
    t0 = time.time()
    arqs = _zip(A.export_pacote(None, fonte="real", anonimizar=True))
    assert time.time() - t0 < 20
    texto = "\n".join(arqs.values())
    assert "job_cliente_01234" not in texto and "tab_01234" not in texto and "ws-cliente-007" not in texto


def _esperar(A, job_id, timeout=20.0):
    import time
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = A.export_pacote_status(job_id, None)
        if st["pronto"] or st["erro"]:
            return st
        time.sleep(0.05)
    raise AssertionError("exportação em segundo plano não terminou")


def test_exportacao_em_segundo_plano_com_progresso_e_download(monkeypatch):
    A, st = _app(monkeypatch)
    etapas = []
    original = A.pacote.exportar

    def espiao(*a, **k):
        prog = a[-1]
        return original(*a[:-1], lambda e, f: (etapas.append(e), prog(e, f)))
    monkeypatch.setattr(A.pacote, "exportar", espiao)
    job = A.export_pacote_iniciar(None, fonte="real", anonimizar=True)["job_id"]
    fim = _esperar(A, job)
    assert fim["pronto"] and fim["pct"] == 100 and fim["bytes"] > 0 and fim["nome"].endswith("-anonimizada.zip")
    assert {"preparar", "anonimizar", "arquivos", "compactar"} <= set(etapas)
    arqs = _zip(A.export_pacote_baixar(job, None))
    assert set(arqs) == set(pacote.ARQUIVOS)
    assert "pseudonimo_para_original" in A.export_mapa(fim["export_id"], None).body.decode()
    assert any(a["evento"] == "pacote_exportado" for a in st.list_audit(10))


def test_exportacao_em_segundo_plano_so_para_quem_pediu_e_expira(monkeypatch):
    from fastapi import HTTPException
    from roles import Pessoa
    A, _ = _app(monkeypatch)
    job = A.export_pacote_iniciar(None, fonte="real", anonimizar=False)["job_id"]
    _esperar(A, job)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": Pessoa(email="outro@x.com", id="2", papeis={"usuario"}))
    with pytest.raises(HTTPException) as e:
        A.export_pacote_baixar(job, None)
    assert e.value.status_code == 403
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": Pessoa(email="ana@x.com", id="1", papeis={"usuario"}))
    A._EXPORTS[job]["t"] -= A.EXPORT_TTL_S + 1
    with pytest.raises(HTTPException) as e:
        A.export_pacote_status(job, None)
    assert e.value.status_code == 404


def test_exportacao_em_segundo_plano_sem_analise_falha_na_hora(monkeypatch):
    from fastapi import HTTPException
    A, _ = _app(monkeypatch)
    with pytest.raises(HTTPException) as e:
        A.export_pacote_iniciar(None, fonte="real", scan_id="scan-0000000000")
    assert e.value.status_code == 404


def test_verificacao_de_saude_roda_em_segundo_plano(monkeypatch):
    import time
    A, _ = _app(monkeypatch)
    monkeypatch.setattr(A, "_saude", lambda: {"versao": A.VERSION, "fontes": {"x": {"ok": True}}})
    jid = A.health_iniciar(None)["job_id"]
    for _ in range(100):
        j = A.job(jid, None)
        if j["state"] != "running":
            break
        time.sleep(0.02)
    assert j["state"] == "done" and j["result"]["versao"] == A.VERSION
