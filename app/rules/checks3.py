"""
Checks da revisão de 25/11/2026: C32 (streaming em all-purpose compartilhado) e os seguintes.
Mesmo padrão dos marcos anteriores: o SQL acha, o Python decide e precifica; premissas na
evidência e nos limiares (rules/thresholds.yaml).
"""

from __future__ import annotations

import json

from .checks import _como_codigo, _f, _sev, _tags, rede_interna
from .engine import Ctx, Rule, ev, finding, fmt_money, money, rx, tx


def _vcpus(ctx: Ctx, node_type: str | None) -> int:
    return int((ctx.adapter.atributos_no(node_type or "") or {}).get("vcpus") or 0)


def _area(ctx: Ctx, tags) -> str | None:
    return _tags(tags).get(ctx.cfg["tag_chargeback"]["chave"]) or None


# --------------------------------------------------------------------------- C32

class C32(Rule):
    id, categoria = "C32", "custo"
    nome = tx("Streaming em all-purpose compartilhado", "Streaming on a shared all-purpose cluster")
    sql = ["c32_streaming_all_purpose.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C32"]
        return ctx.params(fracao_ligado_min=float(th["fracao_ligado_min"]), streams_min=int(th["streams_min"]),
                          escritas_dia_min=int(th["escritas_dia_min"]), fracao_job_max=float(th["fracao_job_max"]))

    @staticmethod
    def job_json(r: dict) -> dict:
        """Definição sugerida: job contínuo, uma tarefa por notebook de stream, job cluster
        compartilhado com a especificação do all-purpose atual."""
        notebooks = [n for n in (r.get("exemplos_notebooks") or []) if n] or ["<notebook>"]
        cluster = {"spark_version": r.get("dbr_version") or "<runtime atual>", "node_type_id": r.get("worker_node_type"),
                   "driver_node_type_id": r.get("driver_node_type") or r.get("worker_node_type"),
                   "num_workers": int(_f(r.get("workers_max"))) or 1}
        if r.get("policy_id"):
            cluster["policy_id"] = r["policy_id"]
        return {
            "name": f"streams-{r.get('cluster_name') or r['cluster_id']}",
            "continuous": {"pause_status": "UNPAUSED"},
            "job_clusters": [{"job_cluster_key": "streams", "new_cluster": cluster}],
            "tasks": [{"task_key": f"stream_{i + 1}", "notebook_task": {"notebook_path": f"<caminho do notebook {n}>"},
                       "job_cluster_key": "streams"}
                      for i, n in enumerate(notebooks)],
        }

    def evaluate(self, ctx: Ctx, rows):
        razao = ctx.razao_jobs_ap()
        out = []
        for r in rows["c32_streaming_all_purpose.sql"]:
            custo = _f(r.get("custo_dbu_usd"))
            econ = _f(r.get("economia_dbu_usd")) if r.get("economia_dbu_usd") is not None else custo * (1 - razao)
            n = int(_f(r.get("notebooks_streaming")))
            nome = r.get("cluster_name") or r["cluster_id"]
            vcpus = _vcpus(ctx, r.get("worker_node_type")) * int(_f(r.get("workers_max"))) + _vcpus(ctx, r.get("driver_node_type") or r.get("worker_node_type"))
            ap, jobs = _f(r.get("usd_dbu_ap")), _f(r.get("usd_dbu_jobs"))
            preco_txt = (tx(f"US$ {ap:.2f} → {jobs:.2f} por DBU".replace(".", ","), f"US$ {ap:.2f} → {jobs:.2f} per DBU") if ap and jobs
                         else tx(f"o DBU de jobs custa ~{razao:.0%} do all-purpose", f"the jobs DBU costs ~{razao:.0%} of all-purpose"))
            mes = money(econ, ctx.dias, ctx.cfg)
            out.append(finding(
                ctx, check_id="C32", categoria="custo", severidade=_sev(mes / float(ctx.cfg["cambio"])), ws=r["workspace_id"],
                objeto_tipo="cluster", objeto_id=r["cluster_id"], objeto_nome=nome,
                titulo=tx(f"{n} streams em all-purpose compartilhado: {nome}", f"{n} streams on a shared all-purpose cluster: {nome}"),
                resumo=tx(f"O cluster {nome} ficou ligado {_f(r.get('fracao_ligado')):.0%} do período servindo {n} streams iniciados de "
                          f"notebook, sem tarefas de job ({_f(r.get('horas_job')):.0f} h de job em {_f(r.get('horas_ligado')):.0f} h ligado). "
                          f"Um job contínuo com uma tarefa por stream num job cluster com a mesma especificação mantém o hardware e o "
                          f"agrupamento por criticidade e troca o preço do DBU ({preco_txt['pt-BR']}). Cada tarefa pode ser pausada "
                          f"sozinha (tasks[].disabled) sem derrubar as outras. Premissa: mesmo tamanho e mesma VM; o tempo de "
                          f"processamento não muda.",
                          f"Cluster {nome} was up {_f(r.get('fracao_ligado')):.0%} of the period serving {n} notebook-started streams with "
                          f"no job tasks ({_f(r.get('horas_job')):.0f} job hours out of {_f(r.get('horas_ligado')):.0f} h up). A continuous job "
                          f"with one task per stream on a job cluster with the same spec keeps the hardware and the criticality grouping "
                          f"and changes the DBU price ({preco_txt['en']}). Each task can be paused on its own (tasks[].disabled) "
                          f"without stopping the others. Assumption: same size and same VM; processing time does not change."),
                evidencia=[ev("notebooks_streaming", n), ev("tabelas", int(_f(r.get("tabelas_streaming")))),
                           ev("horas_ligado", _f(r.get("horas_ligado")), "h"), ev("fracao_ligado", round(100 * _f(r.get("fracao_ligado"))), "%"),
                           ev("horas_job", _f(r.get("horas_job")), "h"), ev("cpu_media", _f(r.get("cpu_media")), "%"),
                           ev("tipo_no", r.get("worker_node_type") or "—"), ev("workers_max", int(_f(r.get("workers_max")))),
                           ev("vcpus_cluster", vcpus or "—"),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_mensal_job_compute", money(custo - econ, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=econ, confianca="media", amostra=f"{ctx.dias} dias", esforco="medio",
                recomendacao="streaming_job_continuo",
                travas=[{"k": "reinicia_streams", "msg": tx(
                    "Migrar para o job contínuo para e reinicia os streams: combine a janela e mantenha os mesmos checkpoints.",
                    "Moving to the continuous job stops and restarts the streams: agree on a window and keep the same checkpoints.")}],
                custo_base_usd=custo, custo_ref=f"cluster:{r['cluster_id']}", area=_area(ctx, r.get("tags")),
                extra={"exemplos_notebooks": r.get("exemplos_notebooks") or [], "owned_by": r.get("owned_by"),
                       "policy_id": r.get("policy_id"), "vcpus": vcpus, "tags": _tags(r.get("tags")),
                       "job_json": json.dumps(self.job_json(r), indent=2, ensure_ascii=False)}))
        return out


# --------------------------------------------------------------------------- C13

class C13(Rule):
    """Carga só SQL em all-purpose: o DBU do SQL Serverless é mais alto que o do all-purpose, mas não
    tem VM à parte nem cluster ocioso; o achado mostra a conta inteira (DBU + VM contra o warehouse)."""
    id, categoria = "C13", "custo"
    nome = tx("Carga só SQL em all-purpose → SQL Warehouse", "SQL-only load on all-purpose → SQL warehouse")
    sql = ["c13_sql_em_all_purpose.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C13"]
        return ctx.params(comandos_min=int(th["comandos_min"]), fracao_sql_min=float(th["fracao_sql_min"]),
                          usuarios_so_sql_min=int(th["usuarios_so_sql_min"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C13"]
        preco_sql = ctx.preco("SERVERLESS_SQL", 0.70)
        out = []
        for r in rows["c13_sql_em_all_purpose.sql"]:
            dbu = _f(r.get("custo_dbu_usd"))
            horas_lig = _f(r.get("horas_ligado"))
            nos = 1 + _f(r.get("workers_min"))
            vm, fonte_vm = ctx.vm_usd(r["cluster_id"], r.get("worker_node_type"), horas_lig, nos)
            atual = dbu + vm
            ativas = _f(r.get("horas_ativas_sql"))
            wh = ativas * (1 + th["folga_auto_stop"]) * th["dbu_h_warehouse"] * preco_sql
            frac = _f(r.get("fracao_sql"))
            so_sql = int(_f(r.get("usuarios_so_sql")))
            inteiro = frac >= th["fracao_sql_min"]
            if inteiro:
                econ, faixa_max, conf = max(0.0, atual - wh), max(0.0, atual - wh), "media" if vm or fonte_vm != "sem_preco" else "baixa"
            else:
                faixa_max = max(0.0, atual * frac - wh)
                econ, conf = max(0.0, atual * frac * th["reducao_parcial"] - wh), "baixa"
            nome = r.get("cluster_name") or r["cluster_id"]
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            usuarios = [u for u in (r.get("exemplos_so_sql") or []) if u]
            if inteiro:
                corpo_pt = (f"{frac:.0%} do tempo executado no cluster é SQL ({int(_f(r.get('usuarios_sql')))} de "
                            f"{int(_f(r.get('usuarios')))} usuários usam SQL). Um SQL Warehouse serverless com auto-stop pode substituir o cluster.")
                corpo_en = (f"{frac:.0%} of the time executed on the cluster is SQL ({int(_f(r.get('usuarios_sql')))} of "
                            f"{int(_f(r.get('usuarios')))} users run SQL). A serverless SQL warehouse with auto-stop can replace the cluster.")
            else:
                corpo_pt = (f"{so_sql} usuários só usam SQL no cluster ({frac:.0%} do tempo executado é SQL). Movê-los para um SQL "
                            f"Warehouse serverless permite reduzir o cluster, não desligá-lo: economia em faixa, de zero a {m(faixa_max)}/mês "
                            f"(premissa central: o cluster encolhe {th['reducao_parcial']:.0%} da parte SQL).")
                corpo_en = (f"{so_sql} users only run SQL on the cluster ({frac:.0%} of executed time is SQL). Moving them to a serverless "
                            f"SQL warehouse lets the cluster shrink, not shut down: savings range from zero to {m(faixa_max)}/month "
                            f"(central assumption: the cluster shrinks by {th['reducao_parcial']:.0%} of the SQL share).")
            vm_pt = "" if fonte_vm != "sem_preco" else " Sem preço de VM carregado: o custo atual considera só o DBU, então é conservador."
            vm_en = "" if fonte_vm != "sem_preco" else " No VM price loaded: current cost counts DBU only, so this is conservative."
            out.append(finding(
                ctx, check_id="C13", categoria="custo", severidade=_sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])) if econ else "baixa",
                ws=r["workspace_id"], objeto_tipo="cluster", objeto_id=r["cluster_id"], objeto_nome=nome,
                titulo=tx(f"{'Carga SQL' if inteiro else f'{so_sql} usuários só SQL'} em all-purpose: {nome}",
                          f"{'SQL load' if inteiro else f'{so_sql} SQL-only users'} on all-purpose: {nome}"),
                resumo=tx(f"{corpo_pt} Custo atual do cluster (DBU + VM): {m(atual)}/mês. Warehouse estimado: {ativas:.0f} h ativas de SQL × "
                          f"(1 + {th['folga_auto_stop']:.0%} de auto-stop) × {th['dbu_h_warehouse']} DBU/h × US$ {preco_sql:.2f} = {m(wh)}/mês. "
                          f"O DBU do SQL Serverless é mais alto que o do all-purpose, mas não há VM à parte nem cluster ocioso.{vm_pt}",
                          f"{corpo_en} Current cluster cost (DBU + VM): {m(atual)}/month. Estimated warehouse: {ativas:.0f} active SQL hours × "
                          f"(1 + {th['folga_auto_stop']:.0%} auto-stop) × {th['dbu_h_warehouse']} DBU/h × US$ {preco_sql:.2f} = {m(wh)}/month. "
                          f"The SQL Serverless DBU costs more than all-purpose, but there is no separate VM and no idle cluster.{vm_en}"),
                evidencia=[ev("comandos", int(_f(r.get("comandos")))), ev("usuarios", int(_f(r.get("usuarios")))),
                           ev("usuarios_so_sql", so_sql), ev("fracao_sql", round(100 * frac), "%"),
                           ev("horas_exec_sql", _f(r.get("horas_exec_sql")), "h"), ev("horas_ativas_sql", ativas, "h"),
                           ev("horas_ligado", horas_lig, "h"),
                           ev("custo_mensal", money(atual, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_vm_mensal", money(vm, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_warehouse_mensal", money(wh, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("economia_max_mensal", money(faixa_max, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=econ, confianca=conf, amostra=f"{int(_f(r.get('comandos')))} comandos", esforco="medio",
                recomendacao="sql_warehouse_serverless", custo_base_usd=atual, custo_ref=f"cluster:{r['cluster_id']}",
                area=_area(ctx, r.get("tags")),
                extra={"usuarios_so_sql": usuarios, "modo": "substituir" if inteiro else "reduzir", "tags": _tags(r.get("tags")),
                       "dbu_h_warehouse": th["dbu_h_warehouse"], "fonte_vm": fonte_vm}))
        return out


# --------------------------------------------------------------------------- C33

class C33(Rule):
    """Guard-rails de jobs para o autoatendimento. Não estima economia: o custo das horas acima do
    normal aparece como custo em risco. Correção só no passo a passo; a "regra de saúde de duração"
    (só notifica) é candidata a ação automática de baixo risco na Fase 2."""
    id, categoria = "C33", "governanca"
    nome = tx("Jobs sem guard-rails (timeout, duração, tamanho)", "Jobs without guard-rails (timeout, duration, size)")
    sql = ["c33_guardrails_jobs.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C33"]
        return ctx.params(tag_chave=ctx.cfg["tag_chargeback"]["chave"], horas_max_alerta=float(th["horas_max_alerta"]),
                          fator_mediana=float(th["fator_mediana"]), execucoes_min=int(th["execucoes_min"]),
                          workers_alerta=int(th["workers_alerta"]))

    @staticmethod
    def sugestoes(ctx: Ctx, r: dict) -> dict:
        th = ctx.th["C33"]
        p50 = _f(r.get("horas_p50"))
        bruto = max(3600.0, min(th["horas_max_alerta"], th["fator_mediana"] * p50) * 3600) if p50 else th["horas_max_alerta"] * 3600
        limite_s = int(-(-bruto // 600) * 600)  # arredonda para cima em 10 min
        dono = r.get("creator_user_name") or r.get("run_as_user_name") or "<dono>"
        job = {"timeout_seconds": limite_s * 2,
               "health": {"rules": [{"metric": "RUN_DURATION_SECONDS", "op": "GREATER_THAN", "value": limite_s}]},
               "email_notifications": {"on_duration_warning_threshold_exceeded": [dono], "on_failure": [dono]}}
        chave = ctx.cfg["tag_chargeback"]["chave"]
        valores = ctx.cfg["tag_chargeback"]["valores"]
        # A policy é para o autoatendimento novo: o teto nunca fica abaixo do que o próprio job já usa (senão ela quebraria
        # o job que gerou o achado).
        teto = max(int(th["workers_alerta"]) - 1, int(_f(r.get("workers_max"))))
        policy = {"num_workers": {"type": "range", "maxValue": teto, "defaultValue": 2},
                  "autoscale.max_workers": {"type": "range", "maxValue": teto, "defaultValue": 4},
                  "node_type_id": {"type": "allowlist", "values": [r.get("tipo_no") or "<tipo de nó padrão>"]},
                  f"custom_tags.{chave}": ({"type": "allowlist", "values": valores} if valores else {"type": "unlimited", "isOptional": False})}
        return {"limite_s": limite_s, "job": job, "policy": policy}

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C33"]
        out = []
        for r in rows["c33_guardrails_jobs.sql"]:
            custo = _f(r.get("custo_usd"))
            tot, exc = _f(r.get("horas_total")), _f(r.get("horas_excesso"))
            risco = custo * exc / tot if tot else 0.0
            anomala, grande = bool(r.get("execucao_anomala")), bool(r.get("cluster_grande"))
            continuo = (r.get("trigger_type") or "").upper() == "CONTINUOUS"
            anomala = anomala and not continuo
            nome = r.get("name") or r["job_id"]
            sug = self.sugestoes(ctx, r)
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            motivos_pt, motivos_en = [], []
            if anomala:
                motivos_pt.append(f"execução de {_f(r.get('horas_max')):.1f} h com mediana de {_f(r.get('horas_p50')):.1f} h")
                motivos_en.append(f"a {_f(r.get('horas_max')):.1f} h run against a {_f(r.get('horas_p50')):.1f} h median")
            if grande:
                motivos_pt.append(f"job cluster de até {int(_f(r.get('workers_max')))} workers ({r.get('tipo_no') or '—'})")
                motivos_en.append(f"job cluster of up to {int(_f(r.get('workers_max')))} workers ({r.get('tipo_no') or '—'})")
            sev = _sev(money(risco, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"]))
            sev = "media" if sev == "baixa" and (anomala or grande) else sev
            trava = _como_codigo(_tags(r.get("tags")), r.get("deployment_kind"))
            out.append(finding(
                ctx, check_id="C33", categoria="governanca", severidade=sev, ws=r["workspace_id"], objeto_tipo="job",
                objeto_id=r["job_id"], objeto_nome=nome,
                titulo=tx(f"Job sem timeout nem alerta de duração: {nome}", f"Job without timeout or duration alert: {nome}"),
                resumo=tx(f"Sem timeout_seconds e sem regra de saúde RUN_DURATION_SECONDS; {' e '.join(motivos_pt)}. "
                          f"Custo do job no período: {m(custo)}/mês, dos quais {m(risco)}/mês nas horas acima de "
                          f"{th['fator_mediana']:.0f}× a mediana (custo em risco, não economia garantida). Sugestão: regra de saúde de "
                          f"{sug['limite_s'] // 60} min com aviso ao dono, timeout no dobro disso e uma compute policy para o "
                          f"autoatendimento novo (não muda este job).",
                          f"No timeout_seconds and no RUN_DURATION_SECONDS health rule; {' and '.join(motivos_en)}. "
                          f"Job cost in the period: {m(custo)}/month, of which {m(risco)}/month in hours above "
                          f"{th['fator_mediana']:.0f}× the median (cost at risk, not guaranteed savings). Suggestion: a "
                          f"{sug['limite_s'] // 60}-min health rule notifying the owner, a timeout at twice that and a compute policy "
                          f"for new self-service (it does not change this job)."),
                evidencia=[ev("execucoes", int(_f(r.get("execucoes")))), ev("horas_p50", _f(r.get("horas_p50")), "h"),
                           ev("horas_max", _f(r.get("horas_max")), "h"), ev("execucoes_longas", int(_f(r.get("execucoes_longas")))),
                           ev("workers_max", int(_f(r.get("workers_max"))) or "—"), ev("tarefas_sem_timeout", int(_f(r.get("tarefas_sem_timeout")))),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_em_risco_mensal", money(risco, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("dono", r.get("creator_user_name") or r.get("run_as_user_name") or "—")],
                economia_usd_periodo=0.0, confianca="media", amostra=f"{int(_f(r.get('execucoes')))} execuções", esforco="baixo",
                recomendacao="guard_rails_job", travas=[trava] if trava else [], custo_ref=f"job:{r['job_id']}",
                area=r.get("area") or _area(ctx, r.get("tags")),
                extra={"tags": _tags(r.get("tags")), "dono": r.get("creator_user_name"), "custo_em_risco_usd": round(risco, 2),
                       "anomala": anomala, "cluster_grande": grande, "limite_s": sug["limite_s"],
                       "job_json": json.dumps(sug["job"], indent=2, ensure_ascii=False),
                       "policy_json": json.dumps(sug["policy"], indent=2, ensure_ascii=False)}))
        return out


# --------------------------------------------------------------------------- C34

class C34(Rule):
    """Job compute classic → serverless, por job. Sempre faixa: o serverless elimina a partida e o tempo
    pago sem tarefa, mas o DBU é mais caro e já inclui a infraestrutura; a recomendação é um A/B."""
    id, categoria = "C34", "custo"
    nome = tx("Jobs classic candidatos a serverless", "Classic jobs that are serverless candidates")
    sql = ["c34_serverless_jobs.sql"]

    def params(self, ctx: Ctx):
        th, pad = ctx.th["C34"], ctx.cfg["padroes"]
        return ctx.params(execucoes_min=int(th["execucoes_min"]), min_execucao_max=float(th["min_execucao_max"]),
                          cpu_p50_max=float(th["cpu_p50_max"]), fracao_sem_tarefa_min=float(th["fracao_sem_tarefa_min"]),
                          regex_rede_privada=rx(pad.get("regex_rede_privada")), tag_rede_privada=pad.get("tag_rede_privada") or "")

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C34"]
        out = []
        p_cls, p_sls = ctx.preco("JOBS_COMPUTE", 0.15), ctx.preco("JOBS_SERVERLESS", 0.35)
        for r in rows["c34_serverless_jobs.sql"]:
            dbu = _f(r.get("custo_dbu_usd"))
            vm, fonte_vm = ctx.vm_usd("", r.get("worker_node_type"), _f(r.get("horas_cluster")), 1 + _f(r.get("workers")))
            classic = dbu + vm
            frac, minutos, cpu = _f(r.get("fracao_sem_tarefa")), _f(r.get("min_cluster_por_execucao")), _f(r.get("cpu_p50"))
            # Streaming e contínuo ficam de fora: o serverless não roda trigger infinito (só availableNow).
            if (r.get("trigger_type") or "").upper() == "CONTINUOUS" or minutos >= 720:
                continue
            sinais = {"sem_tarefa": frac >= th["fracao_sem_tarefa_min"], "curta": 0 < minutos <= th["min_execucao_max"],
                      "cpu_baixa": 0 < cpu <= th["cpu_p50_max"]}
            n = sum(sinais.values())
            # Ponto de equilíbrio com o preço do tier: o serverless cobra só o tempo de tarefa (sem partida nem tempo ocioso
            # do cluster), mas o DBU custa p_sls/p_cls do classic e já inclui a VM.
            sls_est = dbu * (p_sls / p_cls if p_cls else 1) * (1 - min(frac, 0.9))
            ponto = 1 - sls_est / classic if classic else 0.0
            info_rede = rede_interna(ctx.cfg, configuracao=bool(r.get("precisa_rede_privada")))
            rede = info_rede["bloqueia_serverless"]
            econ = 0.0 if rede else max(0.0, ponto) * classic
            nome = r.get("name") or r["job_id"]
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            lista_pt = ", ".join(k for k, v in {f"{frac:.0%} do tempo pago sem tarefa": sinais["sem_tarefa"],
                                                f"{minutos:.0f} min de cluster por execução": sinais["curta"],
                                                f"CPU p50 de {cpu:.0f}%": sinais["cpu_baixa"]}.items() if v)
            lista_en = ", ".join(k for k, v in {f"{frac:.0%} of paid time without a task": sinais["sem_tarefa"],
                                                f"{minutos:.0f} cluster minutes per run": sinais["curta"],
                                                f"CPU p50 of {cpu:.0f}%": sinais["cpu_baixa"]}.items() if v)
            travas = []
            if rede:
                travas.append({"k": "rede_privada", "msg": tx(
                    "O job precisa de rede privada e o serverless ainda não tem conectividade configurada (NCC com Private Link/PSC): "
                    "fica em classic até a rede existir.",
                    "The job needs private networking and serverless has no connectivity configured yet (NCC with Private Link/PSC): "
                    "it stays on classic until the network exists.")})
                if sinais["curta"] or sinais["sem_tarefa"]:
                    travas.append({"k": "pool", "msg": tx(
                        "Enquanto fica em classic, um pool de instâncias com uma instância ociosa corta a partida de minutos para "
                        "segundos (a VM ociosa do pool é paga, sem DBU): veja o passo a passo do C61 para pool.",
                        "While it stays on classic, an instance pool with one idle instance cuts startup from minutes to seconds "
                        "(the pool's idle VM is paid, with no DBU): see the C61 step-by-step for pools.")})
            t = _como_codigo(_tags(r.get("tags")), r.get("deployment_kind"))
            if t:
                travas.append(t)
            faixa_pt = f"de {m(-th['perda_max'] * classic)} a +{m(th['ganho_max'] * classic)}/mês"
            faixa_en = f"from {m(-th['perda_max'] * classic)} to +{m(th['ganho_max'] * classic)}/month"
            out.append(finding(
                ctx, check_id="C34", categoria="custo", severidade="info" if rede else ("media" if n >= 2 else "baixa"),
                ws=r["workspace_id"], objeto_tipo="job", objeto_id=r["job_id"], objeto_nome=nome,
                titulo=tx(f"{'Bloqueado por rede privada: ' if rede else ''}job classic candidato a serverless: {nome}",
                          f"{'Blocked by private networking: ' if rede else ''}classic job that is a serverless candidate: {nome}"),
                resumo=tx(f"{int(_f(r.get('execucoes')))} execuções em job compute classic; sinais: {lista_pt}. Custo classic (DBU + VM): "
                          f"{m(classic)}/mês. No serverless não há partida nem cluster pago sem tarefa, mas o DBU custa mais e já inclui a "
                          f"infraestrutura: a economia é uma faixa, {faixa_pt}; o ponto central usa {n} de 3 sinais. Estimativa: meça com "
                          f"um A/B de uma ou duas execuções antes de mover." + (" Sem preço de VM: o custo classic é só DBU." if fonte_vm == "sem_preco" else ""),
                          f"{int(_f(r.get('execucoes')))} runs on classic job compute; signals: {lista_en}. Classic cost (DBU + VM): "
                          f"{m(classic)}/month. Serverless has no startup and no cluster paid without a task, but its DBU costs more and "
                          f"already includes infrastructure: savings are a range, {faixa_en}; the central point uses {n} of 3 signals. "
                          f"Estimate: measure with an A/B of one or two runs before moving." + (" No VM price: classic cost is DBU only." if fonte_vm == "sem_preco" else "")),
                evidencia=[ev("execucoes", int(_f(r.get("execucoes")))), ev("fracao_sem_tarefa", round(100 * frac), "%"),
                           ev("min_cluster_por_execucao", minutos, "min"), ev("cpu_p50", cpu, "%"),
                           ev("horas_cluster", _f(r.get("horas_cluster")), "h"), ev("horas_tarefa", _f(r.get("horas_tarefa")), "h"),
                           ev("custo_mensal", money(classic, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("faixa_min_mensal", money(-th["perda_max"] * classic, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("faixa_max_mensal", money(th["ganho_max"] * classic, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("rede_privada", tx("sim", "yes") if rede else tx("não", "no"))],
                economia_usd_periodo=econ, confianca="baixa", amostra=f"{int(_f(r.get('execucoes')))} execuções", esforco="baixo",
                recomendacao="mover_serverless", travas=travas, custo_base_usd=classic, custo_ref=f"job:{r['job_id']}",
                area=_area(ctx, r.get("tags")),
                extra={"sinais": sinais, "ponto": round(ponto, 3), "rede_privada": rede, "tags": _tags(r.get("tags")), "fonte_vm": fonte_vm,
                       "destino": "pool" if rede and (sinais["curta"] or sinais["sem_tarefa"]) else "job_compute" if rede else "serverless",
                       "rede": {k: info_rede[k] for k in ("precisa", "sinal", "ncc")}}))
        return out


# --------------------------------------------------------------------------- C36

class C36(Rule):
    """Orçamento por área (mês corrente) e serverless sem budget policy. Não estima economia: evita
    estouro. Cortar o gasto ao atingir o orçamento não é recurso nativo; o guia deixa isso claro."""
    id, categoria = "C36", "governanca"
    nome = tx("Orçamento por área e serverless sem budget policy", "Budget per area and serverless without budget policy")
    sql = ["c36_budget_area.sql"]

    def params(self, ctx: Ctx):
        return ctx.params(tag_chave=ctx.cfg["tag_chargeback"]["chave"])

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C36"]
        cfg = ctx.cfg
        conv = (1 - float(cfg["desconto"])) * float(cfg["cambio"])
        orcamentos = {str(k): float(v) for k, v in (cfg.get("orcamentos") or {}).items()}
        out = []
        for r in rows["c36_budget_area.sql"]:
            area = r.get("area") or "(sem tag)"
            mtd = round(_f(r.get("mtd_usd")) * conv, 2)
            if mtd <= 0:
                continue
            decorridos, dias_mes = max(int(_f(r.get("dias_decorridos"))), 1), int(_f(r.get("dias_mes"))) or 30
            proj = round(mtd / decorridos * dias_mes, 2)
            sls, sem = _f(r.get("mtd_serverless_usd")) * conv, _f(r.get("serverless_sem_policy_usd")) * conv
            frac_sem = sem / sls if sls else 0.0
            orc = orcamentos.get(area)
            consumo, projecao = (mtd / orc, proj / orc) if orc else (0.0, 0.0)
            estouro = consumo >= th["consumo_critico"]
            alerta = bool(orc) and projecao >= th["projecao_alerta"]
            # Serverless sem policy cai em "(sem tag)": é justamente o caso que precisa aparecer (achado da conta).
            governanca = sls > 0 and frac_sem >= th["fracao_sem_policy_min"]
            if not (alerta or governanca):
                continue
            moeda = cfg["moeda"]
            f_ = lambda v: fmt_money(v, cfg)  # noqa: E731
            if orc:
                orc_pt = (f"Gasto do mês até ontem: {f_(mtd)} ({consumo:.0%} do orçamento de {f_(orc)}); projeção linear até o fim do "
                          f"mês: {f_(proj)} ({projecao:.0%}).")
                orc_en = (f"Month-to-date spend through yesterday: {f_(mtd)} ({consumo:.0%} of the {f_(orc)} budget); linear projection "
                          f"to month end: {f_(proj)} ({projecao:.0%}).")
            else:
                orc_pt = f"Gasto do mês até ontem: {f_(mtd)}; projeção até o fim do mês: {f_(proj)}. A área não tem orçamento configurado."
                orc_en = f"Month-to-date spend through yesterday: {f_(mtd)}; projection to month end: {f_(proj)}. The area has no budget configured."
            sem_pt = (f" {frac_sem:.0%} do serverless da área ({f_(sem)}) não tem budget policy e não aparece por área nos orçamentos "
                      f"da conta.") if governanca else ""
            sem_en = (f" {frac_sem:.0%} of the area's serverless spend ({f_(sem)}) has no budget policy and does not show per area in "
                      f"account budgets.") if governanca else ""
            acima = max(0.0, proj - orc) if orc else 0.0
            sev = "alta" if estouro else "media" if alerta else "baixa"
            titulo = (tx(f"Área {area} estourou o orçamento do mês", f"Area {area} exceeded its monthly budget") if estouro else
                      tx(f"Área {area}: projeção de {projecao:.0%} do orçamento do mês", f"Area {area}: projected at {projecao:.0%} of the monthly budget") if alerta else
                      tx(f"Serverless sem budget policy na área {area}", f"Serverless without budget policy in area {area}"))
            out.append(finding(
                ctx, check_id="C36", categoria="governanca", severidade=sev, ws=r.get("workspace_principal") or next(iter(ctx.workspaces), ""),
                objeto_tipo="area", objeto_id=area, objeto_nome=area, titulo=titulo,
                resumo=tx(orc_pt + sem_pt + " O alerta é informativo: cortar o gasto ao atingir o orçamento não é recurso nativo.",
                          orc_en + sem_en + " The alert is informative: cutting spend when the budget is reached is not a native feature."),
                evidencia=[ev("gasto_mes", mtd, moeda), ev("projecao_mes", proj, moeda), ev("orcamento", orc or "—", moeda if orc else ""),
                           ev("consumo_orcamento", round(100 * consumo) if orc else "—", "%" if orc else ""),
                           ev("projecao_orcamento", round(100 * projecao) if orc else "—", "%" if orc else ""),
                           ev("acima_orcamento", round(acima, 2), moeda),
                           ev("serverless_mes", round(sls, 2), moeda), ev("serverless_sem_policy", round(sem, 2), moeda),
                           ev("workspaces", int(_f(r.get("workspaces"))))],
                economia_usd_periodo=0.0, confianca="alta", amostra=f"{decorridos} dias do mês", esforco="baixo",
                recomendacao="orcamento_area", custo_ref=f"area:{area}", area=None if area == "(sem tag)" else area,
                extra={"area": area, "orcamento": orc, "projecao": proj, "fracao_sem_policy": round(frac_sem, 3),
                       "acima": round(acima, 2)}))
        return out


# --------------------------------------------------------------------------- C35

class C35(Rule):
    """Custo da ingestão por streaming e simulação de Zerobus e Lakeflow Connect, por tabela da camada
    de entrada. Mostra três colunas e nunca uma economia única: Kafka, Debezium e o gateway são
    parâmetros da instalação (zero até alguém informar)."""
    id, categoria = "C35", "custo"
    nome = tx("Custo da ingestão por streaming (Zerobus × Lakeflow Connect)", "Streaming ingestion cost (Zerobus × Lakeflow Connect)")
    sql = ["c35_ingestao_streaming.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C35"]
        return ctx.params(regex_camada_ingestao=rx(ctx.cfg["padroes"].get("regex_camada_ingestao")),
                          escritas_dia_min=int(th["escritas_dia_min"]), dbu_por_gb=float(th["dbu_por_gb"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C35"]
        linhas = rows["c35_ingestao_streaming.sql"]
        gb_total = sum(max(0.0, _f(r.get("gb_dia"))) for r in linhas) or 0.0
        n_tab = max(len(linhas), 1)
        per = ctx.dias / 30
        # O gateway roda com cluster_type dlt (preço de pipeline) e é um por pipeline; a Databricks recomenda até 250
        # tabelas por pipeline (recomendação, não limite). Sem o número informado, sai dessa conta.
        preco_gw = ctx.preco("DLT_CORE", ctx.preco("JOBS_COMPUTE", 0.15))
        gateways = int(th.get("gateways") or 0) or max(1, -(-n_tab // int(th.get("tabelas_por_pipeline", 250))))
        gateway_total = (th["gateway_dbu_h"] * preco_gw + ctx.nuvem(th["gateway_vm_usd_h"])) * 24 * ctx.dias * gateways
        out = []
        for r in linhas:
            gb = max(0.0, _f(r.get("gb_dia"))) if r.get("gb_dia") is not None else None
            share = (gb / gb_total) if gb and gb_total else 1 / n_tab
            kafka = th["kafka_usd_mes"] * per * share
            debezium = th["debezium_usd_mes"] * per * share
            produtor = _f(r.get("custo_produtor_rateado_usd"))
            preco_sls = _f(r.get("usd_dbu_serverless")) or ctx.preco("JOBS_SERVERLESS", 0.35)
            atual = produtor + kafka + debezium
            zerobus = (gb or 0) * ctx.dias * th["dbu_por_gb"] * preco_sls + debezium
            lfc = gateway_total * share + (gb or 0) * ctx.dias * th["lfc_dbu_por_gb"] * preco_sls
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            tabela = r["tabela"]
            externos = th["kafka_usd_mes"] or th["debezium_usd_mes"]
            sem_gb_pt = "" if gb is not None else " Sem GB/dia (tabela externa ou sem histórico de tamanho): a simulação fica sem valor."
            sem_gb_en = "" if gb is not None else " No GB/day (external table or no size history): the simulation has no value."
            ext_pt = "" if externos else " Kafka e Debezium estão zerados: informe os custos em limiares.C35 para a comparação fechar."
            ext_en = "" if externos else " Kafka and Debezium are zero: set their costs in limiares.C35 for the comparison to add up."
            produtor_txt = f"{(r.get('produtor_tipo') or '').lower()} {r.get('produtor_id') or '—'}"
            if not produtor and (r.get("produtor_tipo") or "").upper() == "NOTEBOOK":
                sem_gb_pt += " O produtor é um notebook em all-purpose: o custo dele não sai por tabela (veja o C32 do cluster)."
                sem_gb_en += " The producer is a notebook on all-purpose: its cost is not split per table (see the cluster's C32)."
            out.append(finding(
                ctx, check_id="C35", categoria="custo", severidade="info", ws=r["workspace_id"], objeto_tipo="tabela",
                objeto_id=tabela, objeto_nome=tabela,
                titulo=tx(f"Ingestão por streaming: {tabela}", f"Streaming ingestion: {tabela}"),
                resumo=tx(f"{_f(r.get('escritas_dia')):.0f} escritas/dia por {produtor_txt}"
                          + (f", ~{gb:.2f} GB/dia" if gb is not None else "") + f". Atual (produtor rateado + Kafka + Debezium): "
                          f"{m(atual)}/mês. Zerobus Ingest simulado ({str(th['dbu_por_gb']).replace('.', ',')} DBU/GB no Jobs Serverless, mantendo o Debezium): "
                          f"{m(zerobus)}/mês. Lakeflow Connect simulado (gateway 24/7 rateado + pipeline serverless): {m(lfc)}/mês. "
                          f"São três colunas para comparar numa POC, não uma economia.{sem_gb_pt}{ext_pt}",
                          f"{_f(r.get('escritas_dia')):.0f} writes/day by {produtor_txt}"
                          + (f", ~{gb:.2f} GB/day" if gb is not None else "") + f". Current (allocated producer + Kafka + Debezium): "
                          f"{m(atual)}/month. Simulated Zerobus Ingest ({th['dbu_por_gb']} DBU/GB on Jobs Serverless, keeping Debezium): "
                          f"{m(zerobus)}/month. Simulated Lakeflow Connect (allocated 24/7 gateway + serverless pipeline): {m(lfc)}/month. "
                          f"These are three columns to compare in a POC, not savings.{sem_gb_en}{ext_en}"),
                evidencia=[ev("escritas_dia", _f(r.get("escritas_dia"))), ev("gb_dia", round(gb, 3) if gb is not None else "—", "GB" if gb is not None else ""),
                           ev("produtor", produtor_txt), ev("custo_produtor_mensal", money(produtor, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_atual_mensal", money(atual, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("zerobus_mensal", money(zerobus, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("lakeflow_connect_mensal", money(lfc, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=0.0, confianca="baixa", amostra=f"{ctx.dias} dias", esforco="alto",
                recomendacao="ingestao_zerobus", custo_ref=f"tabela:{tabela}",
                extra={"gb_dia": gb, "colunas_usd": {"atual": round(atual, 2), "zerobus": round(zerobus, 2), "lakeflow_connect": round(lfc, 2)},
                       "produtor_tipo": r.get("produtor_tipo"), "produtor_id": r.get("produtor_id")}))
        return out


# --------------------------------------------------------------------------- C25

class C25(Rule):
    """Particionamento pequeno → Liquid Clustering. Economia qualitativa (leitura e arquivos); o
    rewrite tem custo único, descrito no guia. Ordenado pelas leituras: as fatias mais lidas primeiro."""
    id, categoria = "C25", "performance"
    nome = tx("Particionamento pequeno → Liquid Clustering", "Small partitioning → Liquid Clustering")
    sql = ["c25_particionamento.sql"]
    timeout_s = 600

    def params(self, ctx: Ctx):
        th = ctx.th["C25"]
        return ctx.params(mb_por_arquivo_max=float(th["mb_por_arquivo_max"]), gb_min_particionar=float(th["gb_min_particionar"]),
                          limite=int(th["limite"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C25"]
        hub = next((w for w, m in ctx.workspaces.items() if (m or {}).get("hub")), next(iter(ctx.workspaces), ""))
        out = []
        for r in rows["c25_particionamento.sql"]:
            t, cols = r["tabela"], [c for c in (r.get("colunas_particao") or []) if c]
            gb, mb, arq, lei = _f(r.get("gb")), _f(r.get("mb_por_arquivo")), int(_f(r.get("arquivos"))), int(_f(r.get("leituras")))
            pequena = gb < th["gb_min_particionar"]
            motivo_pt = (f"{gb:.2f} GB, pequena demais para particionar" if pequena else f"arquivos médios de {mb:.0f} MB ({arq} arquivos)")
            motivo_en = (f"{gb:.2f} GB, too small to partition" if pequena else f"average files of {mb:.0f} MB ({arq} files)")
            out.append(finding(
                ctx, check_id="C25", categoria="performance", severidade="media" if lei and not pequena else "baixa", ws=hub,
                objeto_tipo="tabela", objeto_id=t, objeto_nome=t,
                titulo=tx(f"Particionada por {', '.join(cols) or '—'} com {motivo_pt}: {t}", f"Partitioned by {', '.join(cols) or '—'} with {motivo_en}: {t}"),
                resumo=tx(f"Tabela particionada por {', '.join(cols) or '—'}: {motivo_pt}; {lei} leituras no período. Liquid Clustering "
                          f"(CLUSTER BY nas mesmas colunas ou AUTO em managed) evita partições pequenas e arquivos fragmentados. Ganho de "
                          f"performance de leitura, sem economia estimada; o rewrite (OPTIMIZE FULL) tem custo único.",
                          f"Table partitioned by {', '.join(cols) or '—'}: {motivo_en}; {lei} reads in the period. Liquid Clustering "
                          f"(CLUSTER BY on the same columns or AUTO on managed) avoids small partitions and fragmented files. A read "
                          f"performance gain, with no estimated savings; the rewrite (OPTIMIZE FULL) has a one-off cost."),
                evidencia=[ev("colunas_particao", ", ".join(cols) or "—"), ev("gb_ativos", gb, "GB"), ev("arquivos_ativos", arq),
                           ev("mb_por_arquivo", mb, "MB"), ev("leituras_periodo", lei)],
                economia_usd_periodo=0.0, confianca="baixa", amostra="última foto de storage", esforco="medio",
                recomendacao="liquid_clustering", custo_ref=f"tabela:{t}",
                extra={"colunas_particao": cols, "tabela": t, "pequena": pequena}))
        return out


# --------------------------------------------------------------------------- C38

MAX_INVENTARIO = 2000
COLUNAS_INVENTARIO = ["origem", "workspace", "cluster_id", "cluster", "tipo", "dono", "driver", "workers", "tipo_no_driver",
                      "tipo_no_worker", "runtime", "policy_id", "modo_acesso", "auto_termination_min", "horas_ligado",
                      "cpu_media", "cpu_p95", "mem_media", "workers_vistos", "jobs", "exemplos_jobs", "area",
                      "custo_dbu_mensal"]


def _workers(r: dict) -> str:
    mn, mx = r.get("min_autoscale_workers"), r.get("max_autoscale_workers")
    if mx not in (None, ""):
        return f"{int(_f(mn))}-{int(_f(mx))}"
    return str(int(_f(r.get("worker_count"))))


def inventario(ctx: Ctx, rows: list[dict]) -> list[dict]:
    """Linhas do inventário de compute (C38) já com nomes, tamanho legível e custo mensal na moeda."""
    out = []
    for r in rows:
        out.append({
            "origem": ctx.origem, "workspace_id": str(r["workspace_id"]), "workspace": ctx.ws_name(r["workspace_id"]),
            "cluster_id": r["cluster_id"], "cluster": r.get("cluster_name") or r["cluster_id"],
            "tipo": "job" if r.get("cluster_source") == "JOB" else "all-purpose" if r.get("cluster_source") in ("UI", "API") else (r.get("cluster_source") or "—").lower(),
            "dono": r.get("owned_by") or "", "driver": 1, "workers": _workers(r),
            "tipo_no_driver": r.get("driver_node_type") or r.get("worker_node_type") or "", "tipo_no_worker": r.get("worker_node_type") or "",
            "runtime": r.get("dbr_version") or "", "policy_id": r.get("policy_id") or "", "modo_acesso": r.get("data_security_mode") or "",
            "auto_termination_min": int(_f(r.get("auto_termination_minutes"))), "horas_ligado": round(_f(r.get("horas_ligado")), 1),
            "cpu_media": r.get("cpu_media"), "cpu_p95": r.get("cpu_p95"), "mem_media": r.get("mem_media"),
            "workers_vistos": int(_f(r.get("workers_vistos"))), "jobs": int(_f(r.get("jobs"))),
            "exemplos_jobs": [str(j) for j in (r.get("exemplos_jobs") or [])], "area": _area(ctx, r.get("tags")) or "",
            "custo_dbu_mensal": money(r.get("custo_dbu_usd"), ctx.dias, ctx.cfg),
        })
    return out


class C38(Rule):
    """Informativo: não gera achados; as linhas viram o inventário exportável da análise."""
    id, categoria = "C38", "engenharia"
    nome = tx("Inventário de compute por cluster e job", "Compute inventory by cluster and job")
    sql = ["c38_inventario_compute.sql"]
    informativo = True

    def params(self, ctx: Ctx):
        return ctx.params(custo_minimo_job_usd=float(ctx.th["C38"]["custo_minimo_job_usd"]))

    def evaluate(self, ctx: Ctx, rows):
        return []


RULES_ATA = [C32(), C13(), C33(), C34(), C36(), C35(), C25(), C38()]
