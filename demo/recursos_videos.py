"""
Recursos das demos gravadas (todos com a tag les_demo=true, no workspace de demo):

- Demo 1 "job em all-purpose": cluster all-purpose pequeno com auto-termination de 120 min e um
  job "sem boas práticas" agendado a cada 2 h rodando nele.
- Demo 2 "Photon": tabelas sintéticas em Delta (alguns GB) e um job de joins e agregações em job
  compute sem Photon.

  python demo/recursos_videos.py --profile <perfil> criar        # idempotente; grava demo/estado_videos.json
  python demo/recursos_videos.py --profile <perfil> limpar       # apaga só o que este script criou (tag les_demo)
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "install"))

from comum import client, load_cfg, ok, warn  # noqa: E402

TAGS = {"les_demo": "true", "app": "lakehouse-efficiency-studio"}
ESTADO = os.path.join(ROOT, "demo", "estado_videos.json")
SPARK = "16.4.x-scala2.12"

NB_RELATORIO = """# Databricks notebook source
# Relatório de vendas (demo do Lakehouse Efficiency Studio): agrega vendas sintéticas e grava em Delta.
from pyspark.sql import functions as F
vendas = (spark.range(0, 30_000_000)
          .withColumn("loja", (F.col("id") % 400).cast("int"))
          .withColumn("produto", (F.col("id") % 25_000).cast("int"))
          # Determinístico (hash do id): a mesma entrada dá a mesma saída em qualquer compute (checksum no vídeo).
          .withColumn("valor", ((F.abs(F.hash("id")) % 50_000) / 100).cast("decimal(12,2)")))
rel = vendas.groupBy("loja").agg(F.sum("valor").alias("receita"), F.countDistinct("produto").alias("produtos"))
rel.write.mode("overwrite").saveAsTable("{cat}.{sch}.video_relatorio_vendas")
print(rel.count())
"""

NB_GERAR = """# Databricks notebook source
# Dados sintéticos pesados para a demo de Photon: fato de vendas e dimensões em Delta.
from pyspark.sql import functions as F
T = "{cat}.{sch}"
spark.range(0, 2_000_000).select(F.col("id").cast("int").alias("produto_id"),
    F.concat(F.lit("SKU-"), F.col("id")).alias("sku"), (F.col("id") % 60).cast("int").alias("categoria"),
    (F.rand(1) * 300 + 5).cast("decimal(10,2)").alias("preco_lista")).write.mode("overwrite").saveAsTable(f"{{T}}.video_produtos")
spark.range(0, 5_000).select(F.col("id").cast("int").alias("loja_id"), (F.col("id") % 27).cast("int").alias("uf"),
    F.when(F.col("id") % 3 == 0, "shopping").otherwise("rua").alias("formato")).write.mode("overwrite").saveAsTable(f"{{T}}.video_lojas")
(spark.range(0, 400_000_000, numPartitions=256)
   .select(F.col("id").alias("venda_id"), (F.abs(F.hash("id")) % 2_000_000).cast("int").alias("produto_id"),
           (F.abs(F.hash("id", F.lit(1))) % 5_000).cast("int").alias("loja_id"),
           F.date_add(F.lit("2025-01-01"), (F.abs(F.hash("id", F.lit(2))) % 600).cast("int")).alias("data"),
           (F.abs(F.hash("id", F.lit(3))) % 9 + 1).cast("int").alias("quantidade"),
           (F.rand(5) * 0.3).alias("desconto"),
           F.element_at(F.array(F.lit("app"), F.lit("site"), F.lit("loja"), F.lit("marketplace")),
                        (F.abs(F.hash("id", F.lit(4))) % 4 + 1).cast("int")).alias("canal"))
   .write.mode("overwrite").saveAsTable(f"{{T}}.video_vendas"))
print(spark.table(f"{{T}}.video_vendas").count())
"""

NB_PESADA = """# Databricks notebook source
# Consulta pesada (joins e agregações em Delta) da demo de Photon. Mesma lógica com e sem Photon.
import time
from pyspark.sql import functions as F, Window as W
T = "{cat}.{sch}"
t0 = time.time()
v, p, l = spark.table(f"{{T}}.video_vendas"), spark.table(f"{{T}}.video_produtos"), spark.table(f"{{T}}.video_lojas")
base = (v.join(p, "produto_id").join(l, "loja_id")
          .withColumn("receita", F.col("quantidade") * F.col("preco_lista") * (1 - F.col("desconto"))))
por_dia = base.groupBy("data", "uf", "categoria", "canal").agg(
    F.sum("receita").alias("receita"), F.sum("quantidade").alias("itens"), F.countDistinct("produto_id").alias("skus"),
    F.avg("desconto").alias("desconto_medio"))
rank = por_dia.withColumn("pos", F.row_number().over(W.partitionBy("data", "uf").orderBy(F.desc("receita"))))
top = rank.where("pos <= 5")
top.write.mode("overwrite").saveAsTable(f"{{T}}.video_top_categorias")
por_loja = base.groupBy("loja_id", "formato").agg(F.sum("receita").alias("receita"), F.approx_count_distinct("venda_id").alias("vendas"))
por_loja.write.mode("overwrite").saveAsTable(f"{{T}}.video_receita_lojas")
print(f"linhas: {{spark.table(f'{{T}}.video_top_categorias').count()}} · {{time.time() - t0:.0f}} s")
"""


NB_PRODUTOR = """# Databricks notebook source
# Produtor da tabela da demo de quarentena: acrescenta um lote de linhas (a quarentena não para o pipeline).
T = "{tabela}"
n = spark.sql(f"SELECT coalesce(max(id), -1) + 1 AS n FROM {{T}}").first().n
spark.sql(f"INSERT INTO {{T}} SELECT id + {{n}} AS id, (id + {{n}}) * 2 AS valor FROM range(100)")
print(spark.sql(f"SELECT count(*) AS c FROM {{T}}").first().c)
"""


NB_CONFERIR = """# Databricks notebook source
# Conferência dos dados das demos (antes e depois de cada ação): versão da tabela, linhas e checksum, numa linha por tabela.
dbutils.widgets.text("demo", "1")
T, Q = "{cat}.{sch}", "{tabela_q}"
CONSULTAS = {{
    "1": [(f"{{T}}.video_relatorio_vendas", "count(*) AS linhas, sum(receita) AS receita_total, bit_xor(xxhash64(*)) AS checksum")],
    "2": [(f"{{T}}.video_top_categorias", "count(*) AS linhas, sum(itens) AS itens, round(sum(receita), 0) AS receita"),
          (f"{{T}}.video_receita_lojas", "count(*) AS lojas, round(sum(receita), 0) AS receita")],
    "5": [(Q, "count(*) AS linhas, max(id) AS ultimo_id")],
}}
for tabela, metricas in CONSULTAS[dbutils.widgets.get("demo")]:
    h = spark.sql(f"DESCRIBE HISTORY {{tabela}} LIMIT 1").first()
    display(spark.sql(f"SELECT '{{tabela.split('.')[-1]}}' AS tabela, {{metricas}}, {{h.version}} AS versao, "
                      f"'{{h.timestamp:%d/%m %H:%M}} UTC' AS gravada_em FROM {{tabela}}"))
"""


def importar(w, caminho: str, fonte: str) -> None:
    w.api_client.do("POST", "/api/2.0/workspace/import", body={"path": caminho, "format": "SOURCE", "language": "PYTHON",
                                                               "overwrite": True, "content": base64.b64encode(fonte.encode()).decode()})


def job_por_nome(w, nome: str):
    for j in w.api_client.do("GET", "/api/2.2/jobs/list", query={"name": nome}).get("jobs", []):
        if (j["settings"].get("tags") or {}).get("les_demo") == "true":
            return str(j["job_id"])
    return None


def criar(w, cfg: dict, apenas: str | None = None) -> dict:
    me = w.current_user.me().user_name
    pasta = f"/Users/{me}/lakehouse-efficiency-studio-demo"
    w.workspace.mkdirs(pasta)
    fmt = {"cat": cfg["catalogo_app"], "sch": cfg["schema_sintetico"]}
    importar(w, f"{pasta}/relatorio_vendas", NB_RELATORIO.format(**fmt))
    importar(w, f"{pasta}/gerar_dados_pesados", NB_GERAR.format(**fmt))
    importar(w, f"{pasta}/consulta_pesada", NB_PESADA.format(**fmt))
    e = json.load(open(ESTADO)) if os.path.exists(ESTADO) else {}

    # Demo 1: cluster all-purpose "sem boas práticas" (auto-termination alto, sem tag de área).
    cid = e.get("cluster_ap")
    if not cid or not any(c["cluster_id"] == cid for c in w.api_client.do("GET", "/api/2.1/clusters/list").get("clusters", [])):
        cid = w.api_client.do("POST", "/api/2.1/clusters/create", body={
            "cluster_name": "les-demo-ap-relatorios", "spark_version": SPARK, "node_type_id": "m5d.large", "num_workers": 0,
            "autotermination_minutes": 120, "data_security_mode": "USER_ISOLATION",
            "spark_conf": {"spark.databricks.cluster.profile": "singleNode", "spark.master": "local[*]"},
            "custom_tags": {**TAGS, "ResourceClass": "SingleNode"},
            # On-demand: a especificação equivalente do job cluster herda isso (spot já derrubou um take).
            "aws_attributes": {"availability": "ON_DEMAND", "first_on_demand": 1}})["cluster_id"]
        ok(f"cluster all-purpose criado: {cid} (m5d.large, single node, auto-termination 120 min)")
    e["cluster_ap"] = cid
    nome1 = "les-demo-relatorio-vendas"
    j1 = job_por_nome(w, nome1)
    corpo1 = {"name": nome1, "tags": TAGS, "max_concurrent_runs": 1,
              "description": "Demo do Lakehouse Efficiency Studio: job de produção agendado num cluster all-purpose.",
              "schedule": {"quartz_cron_expression": "0 0 0/2 * * ?", "timezone_id": "America/Sao_Paulo", "pause_status": "UNPAUSED"},
              "tasks": [{"task_key": "relatorio", "existing_cluster_id": cid, "notebook_task": {"notebook_path": f"{pasta}/relatorio_vendas"}}]}
    if j1:
        w.api_client.do("POST", "/api/2.2/jobs/reset", body={"job_id": int(j1), "new_settings": corpo1})
    else:
        j1 = str(w.api_client.do("POST", "/api/2.2/jobs/create", body=corpo1)["job_id"])
    e["job_ap"] = j1
    ok(f"job da demo 1: {j1} (a cada 2 h no cluster all-purpose)")

    if apenas == "demo1":
        _permissoes(w, cfg, [j1], cid)
        json.dump(e, open(ESTADO, "w"), indent=1)
        return e

    # Demo 2: dados pesados e consulta sem Photon em job compute.
    # On-demand: uma interrupção de spot no meio da medição invalidaria a comparação.
    cluster2 = {"spark_version": SPARK, "node_type_id": "r5d.xlarge", "num_workers": 2, "runtime_engine": "STANDARD",
                "data_security_mode": "SINGLE_USER", "custom_tags": TAGS,
                "aws_attributes": {"availability": "ON_DEMAND", "first_on_demand": 100}}
    nome_g = "les-demo-gerar-dados-pesados"
    jg = job_por_nome(w, nome_g) or str(w.api_client.do("POST", "/api/2.2/jobs/create", body={
        "name": nome_g, "tags": TAGS, "job_clusters": [{"job_cluster_key": "gerar", "new_cluster": {**cluster2, "num_workers": 4}}],
        "tasks": [{"task_key": "gerar", "job_cluster_key": "gerar", "notebook_task": {"notebook_path": f"{pasta}/gerar_dados_pesados"}}]})["job_id"])
    e["job_gerar"] = jg
    nome2 = "les-demo-consulta-pesada"
    corpo2 = {"name": nome2, "tags": TAGS, "max_concurrent_runs": 1,
              "description": "Demo do Lakehouse Efficiency Studio: joins e agregações em Delta, sem Photon.",
              "schedule": {"quartz_cron_expression": "0 0 4 * * ?", "timezone_id": "America/Sao_Paulo", "pause_status": "UNPAUSED"},
              "job_clusters": [{"job_cluster_key": "principal", "new_cluster": cluster2}],
              "tasks": [{"task_key": "consulta", "job_cluster_key": "principal", "notebook_task": {"notebook_path": f"{pasta}/consulta_pesada"}}]}
    j2 = job_por_nome(w, nome2)
    if j2:
        w.api_client.do("POST", "/api/2.2/jobs/reset", body={"job_id": int(j2), "new_settings": corpo2})
    else:
        j2 = str(w.api_client.do("POST", "/api/2.2/jobs/create", body=corpo2)["job_id"])
    e["job_pesado"] = j2
    ok(f"job da demo 2: {j2} (r5d.xlarge × 3, runtime STANDARD)")

    # Demo 5: produtor serverless da tabela de quarentena (preset), para provar que o pipeline continua.
    tabela = json.load(open(os.path.join(ROOT, "demo", "estado_demo.json")))["tabela_quarentena"]
    importar(w, f"{pasta}/produtor_tabela", NB_PRODUTOR.format(tabela=tabela))
    nome5 = "les-demo-produtor-tabela-nao-lida"
    corpo5 = {"name": nome5, "tags": TAGS, "max_concurrent_runs": 1,
              "description": "Demo do Lakehouse Efficiency Studio: produtor da tabela escrita e nunca lida (serverless).",
              "tasks": [{"task_key": "produzir", "notebook_task": {"notebook_path": f"{pasta}/produtor_tabela"},
                         "environment_key": "padrao"}],
              "environments": [{"environment_key": "padrao", "spec": {"client": "2"}}]}
    j5 = job_por_nome(w, nome5)
    if j5:
        w.api_client.do("POST", "/api/2.2/jobs/reset", body={"job_id": int(j5), "new_settings": corpo5})
    else:
        j5 = str(w.api_client.do("POST", "/api/2.2/jobs/create", body=corpo5)["job_id"])
    e["job_produtor"] = j5
    ok(f"job da demo 5: {j5} (produtor serverless de {tabela})")

    # Conferência dos dados (serverless): roda antes e depois de cada ação; a saída aparece na página da execução.
    importar(w, f"{pasta}/conferir_dados", NB_CONFERIR.format(**fmt, tabela_q=tabela))
    nome_c = "les-demo-conferencia-dados"
    corpo_c = {"name": nome_c, "tags": TAGS, "max_concurrent_runs": 3,
               "description": "Demo do Lakehouse Efficiency Studio: confere versão, linhas e checksum das tabelas das demos.",
               "parameters": [{"name": "demo", "default": "1"}],
               "tasks": [{"task_key": "conferir", "notebook_task": {"notebook_path": f"{pasta}/conferir_dados"},
                          "environment_key": "padrao"}],
               "environments": [{"environment_key": "padrao", "spec": {"client": "2"}}]}
    jc = job_por_nome(w, nome_c)
    if jc:
        w.api_client.do("POST", "/api/2.2/jobs/reset", body={"job_id": int(jc), "new_settings": corpo_c})
    else:
        jc = str(w.api_client.do("POST", "/api/2.2/jobs/create", body=corpo_c)["job_id"])
    e["job_conferir"] = jc
    ok(f"job de conferência: {jc} (serverless)")

    _permissoes(w, cfg, [j1, j2, j5, jc], cid)
    json.dump(e, open(ESTADO, "w"), indent=1)
    return e


def _permissoes(w, cfg: dict, jobs: list[str], cid: str) -> None:
    """Leitura para o SP do app; gerenciar para o SP executor. Só nestes objetos."""
    app = w.apps.get("lakehouse-efficiency-studio")
    leitor, executor = app.service_principal_client_id, cfg["executor"]["client_id"]
    for jid in jobs:
        w.api_client.do("PATCH", f"/api/2.0/permissions/jobs/{jid}", body={"access_control_list": [
            {"service_principal_name": leitor, "permission_level": "CAN_VIEW"},
            {"service_principal_name": executor, "permission_level": "CAN_MANAGE"}]})
    w.api_client.do("PATCH", f"/api/2.0/permissions/clusters/{cid}", body={"access_control_list": [
        {"service_principal_name": leitor, "permission_level": "CAN_ATTACH_TO"},
        {"service_principal_name": executor, "permission_level": "CAN_MANAGE"}]})
    ok("SP leitor: CAN_VIEW nos jobs e CAN_ATTACH_TO no cluster; SP executor: CAN_MANAGE só nestes objetos")


def limpar(w, cfg: dict) -> None:
    if not os.path.exists(ESTADO):
        warn("nada a limpar (sem demo/estado_videos.json)")
        return
    e = json.load(open(ESTADO))
    for k in ("job_ap", "job_pesado", "job_gerar", "job_produtor", "job_conferir"):
        jid = e.get(k)
        if not jid:
            continue
        try:
            j = w.api_client.do("GET", "/api/2.2/jobs/get", query={"job_id": jid})
        except Exception:  # noqa: BLE001
            continue
        if (j["settings"].get("tags") or {}).get("les_demo") == "true":
            for r in w.api_client.do("GET", "/api/2.2/jobs/runs/list", query={"job_id": jid, "active_only": "true"}).get("runs", []):
                w.api_client.do("POST", "/api/2.2/jobs/runs/cancel", body={"run_id": r["run_id"]})
            w.api_client.do("POST", "/api/2.2/jobs/delete", body={"job_id": int(jid)})
            ok(f"job {jid} ({j['settings']['name']}) apagado")
    cid = e.get("cluster_ap")
    if cid:
        try:
            c = w.api_client.do("GET", "/api/2.1/clusters/get", query={"cluster_id": cid})
            if (c.get("custom_tags") or {}).get("les_demo") == "true":
                w.api_client.do("POST", "/api/2.1/clusters/permanent-delete", body={"cluster_id": cid})
                ok(f"cluster {cid} ({c['cluster_name']}) apagado")
        except Exception as ex:  # noqa: BLE001
            warn(f"cluster {cid}: {ex}")
    os.remove(ESTADO)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile")
    ap.add_argument("acao", choices=["criar", "limpar"])
    ap.add_argument("--apenas", choices=["demo1", "demo2"], help="cria só os recursos de uma demo")
    a = ap.parse_args()
    cfg, w = load_cfg(), client(a.profile)
    if cfg["modo"] != "demo":
        warn("só em modo demo")
        return 1
    print(json.dumps(criar(w, cfg, a.apenas), indent=1) if a.acao == "criar" else limpar(w, cfg) or "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
