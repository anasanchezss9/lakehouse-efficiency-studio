"""
Camada ao vivo: estado ATUAL dos clusters e jobs pela API do workspace hub, com a identidade de
leitura (só enxerga o que tem permissão de ver). Serve para duas coisas:

1. Achados de configuração sem esperar as system tables (que têm atraso): job usando cluster
   all-purpose (C02), cluster sem auto-termination (C03) e job sem Photon (C16).
2. Resolução no re-scan: um achado de configuração cujo objeto já está corrigido aparece como
   "Resolvido". O impacto em custo continua vindo do billing, com horas de atraso.

As estimativas daqui usam premissas explícitas (DBU/h por vCPU, partida do job cluster), sempre
mostradas na evidência; quando o billing do objeto chega, o check das system tables passa a valer.
"""

from __future__ import annotations

import concurrent.futures as cf
import re
import time
from typing import Any

from core import DatabricksError
from rules.checks import limite_c03, photon_finding
from rules.engine import Ctx, ev, finding, money, tx

DBU_POR_VCPU_H = 0.25      # premissa para estimar DBU/h de nós classic sem billing ainda
PARTIDA_MIN = 5            # partida de um job cluster por execução


def _paginar(api, host: str, path: str, chave: str, params: dict) -> list[dict]:
    out, token = [], None
    for _ in range(50):
        p = dict(params, **({"page_token": token} if token else {}))
        r = api(host, "GET", path, params=p)
        out.extend(r.get(chave) or [])
        token = r.get("next_page_token")
        if not token:
            break
    return out


def execucoes_por_dia(schedule: dict | None) -> float | None:
    """Execuções/dia a partir de uma expressão quartz simples (seg min hora ...)."""
    if not schedule or not schedule.get("quartz_cron_expression"):
        return None
    partes = schedule["quartz_cron_expression"].split()
    if len(partes) < 3:
        return None

    def n(campo: str, total: int) -> float:
        if campo in ("*", "?"):
            return total
        m = re.match(r"^(\*|\d+)/(\d+)$", campo)
        if m:
            return total / int(m.group(2))
        return len(campo.split(","))
    return n(partes[2], 24) * (n(partes[1], 60) if partes[1] not in ("0",) and not partes[1].isdigit() else 1)


def _agenda_ativa(s: dict) -> dict | None:
    sch = s.get("schedule")
    return sch if sch and sch.get("pause_status") != "PAUSED" else None


def coletar(api, host: str) -> dict[str, Any]:
    t0 = time.time()
    estado: dict[str, Any] = {"clusters": {}, "jobs": {}, "erros": [], "lido_em": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        for c in _paginar(api, host, "/api/2.1/clusters/list", "clusters", {"page_size": 100}):
            estado["clusters"][c["cluster_id"]] = c
    except DatabricksError as e:
        estado["erros"].append(f"clusters/list: {e.message[:200]}")
    try:
        for j in _paginar(api, host, "/api/2.2/jobs/list", "jobs", {"expand_tasks": "true", "limit": 100}):
            estado["jobs"][str(j["job_id"])] = j
    except DatabricksError as e:
        estado["erros"].append(f"jobs/list: {e.message[:200]}")
    estado["warehouses"] = {}
    try:
        for x in api(host, "GET", "/api/2.0/sql/warehouses").get("warehouses") or []:
            estado["warehouses"][x["id"]] = x
    except DatabricksError as e:
        estado["erros"].append(f"sql/warehouses: {e.message[:200]}")
    tipos = {}
    try:
        tipos = {t["node_type_id"]: t for t in api(host, "GET", "/api/2.1/clusters/list-node-types").get("node_types", [])}
    except DatabricksError:
        pass
    estado["node_types"] = tipos
    estado["politicas"] = {}
    try:  # nomes das compute policies (o recorte do C02 casa o padrão de workflows pelo nome)
        for x in api(host, "GET", "/api/2.0/policies/clusters/list").get("policies") or []:
            estado["politicas"][x["policy_id"]] = x.get("name") or ""
    except DatabricksError:
        pass
    estado["seg"] = round(time.time() - t0, 1)
    return estado


def _runs(api, host: str, job_id: str) -> list[dict]:
    try:
        r = api(host, "GET", "/api/2.2/jobs/runs/list", params={"job_id": job_id, "limit": 25, "completed_only": "true",
                                                                "expand_tasks": "true"})
    except DatabricksError:
        return []
    return r.get("runs") or []


def _dur_min(run: dict) -> float:
    """Tempo de execução, sem a espera pelo cluster. Em jobs com várias tarefas a API só preenche
    execution_duration nas tarefas; run_duration (que inclui a partida) fica como último recurso."""
    tarefas = sum(t.get("execution_duration") or 0 for t in run.get("tasks") or [])
    ms = run.get("execution_duration") or tarefas or run.get("run_duration") or 0
    if not ms and run.get("end_time") and run.get("start_time"):
        ms = run["end_time"] - run["start_time"]
    return ms / 60000


def _ok(run: dict) -> bool:
    return (run.get("state") or {}).get("result_state") == "SUCCESS"


def _dbu_h(spec: dict, tipos: dict) -> float:
    t = tipos.get(spec.get("node_type_id") or "", {})
    vcpu = float(t.get("num_cores") or 4)
    drv = tipos.get(spec.get("driver_node_type_id") or spec.get("node_type_id") or "", {})
    workers = (spec.get("autoscale") or {}).get("max_workers") or spec.get("num_workers") or 0
    return round(DBU_POR_VCPU_H * (float(drv.get("num_cores") or vcpu) + vcpu * workers), 3)


def _nos(spec: dict) -> int:
    return 1 + int((spec.get("autoscale") or {}).get("max_workers") or spec.get("num_workers") or 0)


def _vm_h(spec: dict, adapter) -> float:
    """US$/h de VM do cluster (driver + workers) pelo adaptador; 0 sem preço carregado."""
    p = adapter.preco_vm(spec.get("node_type_id") or "") if adapter else None
    return round((p or 0.0) * _nos(spec), 4)


def _preco(ctx: Ctx, tipo: str) -> float:
    ad = ctx.adapter
    nomes = {"all-purpose": f"{ctx.tier}_ALL_PURPOSE_COMPUTE", "jobs": f"{ctx.tier}_JOBS_COMPUTE"}
    if nomes[tipo] in ctx.precos:
        return ctx.precos[nomes[tipo]]
    cands = [p for s, p in ctx.precos.items() if ad.classifica_sku(s) == tipo and not ad.is_serverless_sku(s)
             and "PHOTON" not in s.upper()]
    return min(cands) if cands else (0.55 if tipo == "all-purpose" else 0.15)


def achados(estado: dict, ctx: Ctx, api, host: str, ws_id: str, existentes: set[tuple]) -> list[dict]:
    """Achados ao vivo para o que a identidade de leitura enxerga. `existentes` evita duplicar
    achados que as system tables já trouxeram para o mesmo objeto."""
    th = ctx.th
    tipos = estado.get("node_types") or {}
    clusters, jobs = estado["clusters"], estado["jobs"]
    ap = {cid: c for cid, c in clusters.items() if c.get("cluster_source") in ("UI", "API")}
    out: list[dict] = []
    p_ap, p_job = _preco(ctx, "all-purpose"), _preco(ctx, "jobs")

    for jid, j in jobs.items():
        s = j.get("settings", {})
        tags = s.get("tags") or {}
        demo = str(tags.get("les_demo", "")).lower() == "true"
        usa = sorted({t["existing_cluster_id"] for t in s.get("tasks", []) if t.get("existing_cluster_id") in ap})
        runs = None
        if usa and ("C02", "job", jid) not in existentes:
            runs = runs if runs is not None else _runs(api, host, jid)
            c = ap[usa[0]]
            durs = [_dur_min(r) for r in runs if _ok(r)] or [_dur_min(r) for r in runs]
            dur = sum(durs) / len(durs) if durs else 0.0
            por_dia = execucoes_por_dia(_agenda_ativa(s)) or (len(runs) / 30 if runs else 0)
            autoterm = int(c.get("autotermination_minutes") or 0)
            dbu_h = _dbu_h(c, tipos)
            h_ap = 24.0 if not autoterm else min(24.0, por_dia * (dur + autoterm) / 60)
            h_job = por_dia * (dur + PARTIDA_MIN) / 60
            ap_mes, job_mes = h_ap * 30 * dbu_h * p_ap, h_job * 30 * dbu_h * p_job
            econ_mes = max(0.0, ap_mes - job_mes)
            nome = s.get("name") or jid
            out.append(finding(
                ctx, check_id="C02", categoria="custo", severidade="alta" if econ_mes >= 200 else "media", ws=ws_id,
                objeto_tipo="job", objeto_id=jid, objeto_nome=nome,
                titulo=tx(f"Job agendado em cluster all-purpose: {nome}", f"Scheduled job on an all-purpose cluster: {nome}"),
                resumo=tx(f"As tarefas do job rodam no cluster all-purpose {c.get('cluster_name')} (auto-termination "
                          f"{autoterm or 'desligado'} min), que fica ligado ~{h_ap:.0f} h/dia por causa do job. Em job compute, o "
                          f"cluster sobe só durante a execução (~{h_job:.1f} h/dia) e o DBU custa {p_job / p_ap:.0%} do all-purpose. "
                          f"Estimativa ao vivo; o valor medido vem do billing, com horas de atraso.",
                          f"The job's tasks run on all-purpose cluster {c.get('cluster_name')} (auto-termination "
                          f"{autoterm or 'off'} min), kept up ~{h_ap:.0f} h/day by the job. On job compute the cluster runs only "
                          f"during the run (~{h_job:.1f} h/day) and the DBU costs {p_job / p_ap:.0%} of all-purpose. Live "
                          f"estimate; the measured value comes from billing, hours later."),
                evidencia=[ev("cluster", c.get("cluster_name")), ev("auto_termination_atual", autoterm or "—", "min"),
                           ev("execucoes_dia", round(por_dia, 1)), ev("duracao_media", round(dur, 1), "min"),
                           ev("horas_ligado_dia", round(h_ap, 1), "h"), ev("horas_job_compute_dia", round(h_job, 1), "h"),
                           ev("dbu_h_estimado", dbu_h), ev("custo_mensal", money(ap_mes * ctx.dias / 30, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_mensal_job_compute", money(job_mes * ctx.dias / 30, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=econ_mes * ctx.dias / 30, confianca="baixa",
                amostra=f"{len(runs)} execuções recentes (API)", esforco="baixo",
                acao={"tipo": "migrar_job_compute", "params": {"clusters": usa}}, recomendacao="migrar_job_compute",
                extra={"fonte": "api", "les_demo": demo, "cluster_id": usa[0], "tags": tags, "runs_duracao_min": durs[:10],
                       "premissas": {"dbu_por_vcpu_h": DBU_POR_VCPU_H, "partida_min": PARTIDA_MIN, "preco_ap": p_ap, "preco_jobs": p_job},
                       "exemplos_jobs": [jid]}))
        jcs = [jc["new_cluster"] for jc in s.get("job_clusters", [])] + [t["new_cluster"] for t in s.get("tasks", []) if t.get("new_cluster")]
        sem_photon = jcs and any(x.get("runtime_engine") != "PHOTON" and "photon" not in str(x.get("spark_version", "")) for x in jcs)
        if sem_photon and ("C16", "job", jid) not in existentes:
            runs = runs if runs is not None else _runs(api, host, jid)
            ok = [r for r in runs if _ok(r)]
            if len(ok) >= 1:
                dur = sum(_dur_min(r) for r in ok) / len(ok)
                if dur >= th["C16"]["duracao_minima_min"] or demo:
                    por_dia = execucoes_por_dia(_agenda_ativa(s)) or max(len(ok) / 30, 1 / 30)
                    dbu_h = sum(_dbu_h(x, tipos) for x in jcs)
                    dbu_usd = por_dia * dur / 60 * dbu_h * p_job * ctx.dias
                    vm_usd = por_dia * dur / 60 * sum(_vm_h(x, ctx.adapter) for x in jcs) * ctx.dias
                    f = photon_finding(ctx, ws=ws_id, job_id=jid, nome=s.get("name") or jid, dbu_usd=dbu_usd, vm_usd=vm_usd,
                                       execucoes=len(ok), duracao_min=dur, tags=tags,
                                       deployment_kind=(s.get("deployment") or {}).get("kind"), fonte="api")
                    f["origem"] = "real"
                    f["extra"].update(les_demo=demo, runs_duracao_min=[round(_dur_min(r), 2) for r in ok[:10]], dbu_h_estimado=dbu_h)
                    out.append(f)
    for cid, c in ap.items():
        lim = limite_c03(ctx, ws_id)
        at = int(c.get("autotermination_minutes") or 0)
        if (at == 0 or at > lim) and ("C03", "cluster", cid) not in existentes:
            tags = c.get("custom_tags") or {}
            out.append(finding(
                ctx, check_id="C03", categoria="custo", severidade="media", ws=ws_id, objeto_tipo="cluster", objeto_id=cid,
                objeto_nome=c.get("cluster_name") or cid,
                titulo=tx(f"{c.get('cluster_name')}: " + ("sem auto-termination" if not at else f"auto-termination de {at} min"),
                          f"{c.get('cluster_name')}: " + ("no auto-termination" if not at else f"auto-termination of {at} min")),
                resumo=tx(f"Cluster interativo com auto-termination {at or 'desligado'} (limite recomendado: {lim} min). "
                          f"Estado atual pela API; o custo do tempo ocioso aparece no billing com horas de atraso.",
                          f"Interactive cluster with auto-termination {at or 'off'} (recommended limit: {lim} min). Current state "
                          f"from the API; the idle-time cost shows up in billing hours later."),
                evidencia=[ev("auto_termination_atual", at or "—", "min"), ev("auto_termination_proposto", lim, "min"),
                           ev("estado", c.get("state")), ev("dono", c.get("creator_user_name") or "—")],
                confianca="baixa", amostra="estado atual (API)", esforco="trivial",
                acao={"tipo": "definir_auto_termination", "params": {"minutos": lim, "atual": at}},
                recomendacao="definir_auto_termination",
                extra={"fonte": "api", "les_demo": str(tags.get("les_demo", "")).lower() == "true", "tags": tags}))
    for f in out:
        f["origem"] = "real"
    return out


MAX_UC_LIDOS = 30


def _uc(api, host, f: dict, uc_tags, lidos: list, alvos: set) -> dict | None:
    """Estado atual de tabela (C08) ou schema (C12) no Unity Catalog, com as tags. None se não existir."""
    # Achados sintéticos em geral apontam para objetos que não existem: lê os reais e os que já
    # receberam uma mudança aplicada (`alvos`).
    if not api or (f.get("origem") != "real" and f["objeto_id"] not in alvos) or len(lidos) >= MAX_UC_LIDOS \
            or "#" in f["objeto_id"]:
        return None
    lidos.append(f["objeto_id"])
    tipo = "table" if f["objeto_tipo"] == "tabela" else "schema"
    try:
        o = api(host, "GET", f"/api/2.1/unity-catalog/{'tables' if tipo == 'table' else 'schemas'}/{f['objeto_id']}")
    except DatabricksError:
        return None
    try:
        o["_tags"] = uc_tags(f["objeto_id"], tipo) if uc_tags else {}
    except DatabricksError:
        o["_tags"] = {}
    return o


def resolver(findings: list[dict], estado: dict, ws_id: str, limite_c03: int, api=None, host: str = "", uc_tags=None,
             limite_c05: int = 10, alvos: set | None = None) -> int:
    """Marca como resolvidos os achados de configuração cujo objeto já está corrigido (estado atual)."""
    clusters, jobs, whs = estado["clusters"], estado["jobs"], estado.get("warehouses", {})
    n, lidos = 0, []
    for f in findings:
        if str(f["workspace_id"]) != str(ws_id):
            continue
        if f["check_id"] in ("C08", "C12") and f["objeto_tipo"] in ("tabela", "schema"):
            o = _uc(api, host, f, uc_tags, lidos, alvos or set())
            if o is None:
                continue
            f.setdefault("extra", {})["les_demo"] = str(o["_tags"].get("les_demo", "")).lower() == "true"
            if f["check_id"] == "C08":
                atual = {"comentario": (o.get("comment") or "")[:80], "les_quarentena": o["_tags"].get("les_quarentena")}
                ok = bool(o["_tags"].get("les_quarentena")) or (o.get("comment") or "").startswith("[QUARENTENA")
            else:
                atual = {"enable_predictive_optimization": o.get("enable_predictive_optimization")}
                ok = o.get("enable_predictive_optimization") == "ENABLE"
            f["estado_atual"] = {**atual, "lido_em": estado["lido_em"], "fonte": "api"}
            if ok:
                f["status"] = "resolvido"
                n += 1
            continue
        if f["objeto_tipo"] == "warehouse" and f["objeto_id"] in whs:
            w = whs[f["objeto_id"]]
            tags = {t["key"]: t.get("value") for t in ((w.get("tags") or {}).get("custom_tags") or [])}
            f.setdefault("extra", {})["les_demo"] = str(tags.get("les_demo", "")).lower() == "true"
            if f["check_id"] == "C05" and (f.get("acao") or {}).get("tipo") == "auto_stop_warehouse":
                at = int(w.get("auto_stop_mins") or 0)
                f["estado_atual"] = {"auto_stop_mins": at, "lido_em": estado["lido_em"], "fonte": "api"}
                if 0 < at <= limite_c05:
                    f["status"] = "resolvido"
                    n += 1
            continue
        # A tag les_demo do objeto real vem do estado atual (não das system tables, que atrasam).
        obj = clusters.get(f["objeto_id"]) if f["objeto_tipo"] == "cluster" else \
            (jobs.get(f["objeto_id"]) or {}).get("settings") if f["objeto_tipo"] == "job" else None
        if obj is not None:
            tags = obj.get("custom_tags") if f["objeto_tipo"] == "cluster" else obj.get("tags")
            f.setdefault("extra", {})["les_demo"] = str((tags or {}).get("les_demo", "")).lower() == "true"
        atual = None
        if f["check_id"] == "C03" and f["objeto_id"] in clusters:
            at = int(clusters[f["objeto_id"]].get("autotermination_minutes") or 0)
            atual = {"autotermination_minutes": at}
            ok = 0 < at <= limite_c03
        elif f["objeto_tipo"] == "job" and f["objeto_id"] in jobs:
            s = jobs[f["objeto_id"]].get("settings", {})
            if f["check_id"] == "C02":
                usa = [t.get("existing_cluster_id") for t in s.get("tasks", []) if t.get("existing_cluster_id")]
                atual = {"existing_cluster_id": usa or None, "job_clusters": [jc["job_cluster_key"] for jc in s.get("job_clusters", [])]}
                ok = not usa
            elif f["check_id"] == "C16":
                jcs = [jc["new_cluster"] for jc in s.get("job_clusters", [])] + [t["new_cluster"] for t in s.get("tasks", []) if t.get("new_cluster")]
                atual = {"runtime_engine": sorted({x.get("runtime_engine") or "STANDARD" for x in jcs})}
                ok = bool(jcs) and all(x.get("runtime_engine") == "PHOTON" for x in jcs)
            elif f["check_id"] == "C14":
                trig = s.get("schedule") or s.get("trigger") or s.get("continuous") or {}
                atual = {"pause_status": trig.get("pause_status")}
                ok = trig.get("pause_status") == "PAUSED"
            else:
                continue
        else:
            continue
        f["estado_atual"] = {**atual, "lido_em": estado["lido_em"], "fonte": "api"}
        if ok:
            f["status"] = "resolvido"
            n += 1
    return n



def execucoes(api, host: str, job_id: str, tipos: dict, precos: dict, fator_photon: float, limite: int = 8,
              adapter=None, tier: str = "PREMIUM") -> list[dict]:
    """Últimas execuções do job com o compute usado e o custo estimado por execução (DBU/h por
    premissa × preço de lista). O medido vem do billing quando chegar (ver app: /execucoes)."""
    def detalhe(r):
        try:
            return api(host, "GET", "/api/2.2/jobs/runs/get", params={"run_id": r["run_id"]})
        except DatabricksError:
            return r

    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        detalhes = list(pool.map(detalhe, _runs(api, host, job_id)[:limite]))
    out = []
    for d in detalhes:
        jcs = {jc["job_cluster_key"]: jc["new_cluster"] for jc in d.get("job_clusters", [])}
        computes, photon, dbu_h, vm_h, tipo = set(), False, 0.0, 0.0, "jobs"
        for t in d.get("tasks", []):
            if t.get("existing_cluster_id"):
                computes.add("all-purpose")
                tipo = "all-purpose"
            elif t.get("job_cluster_key") or t.get("new_cluster"):
                spec = t.get("new_cluster") or jcs.get(t.get("job_cluster_key"), {})
                computes.add("job compute")
                photon = photon or spec.get("runtime_engine") == "PHOTON"
                dbu_h = max(dbu_h, _dbu_h(spec, tipos))
                vm_h = max(vm_h, _vm_h(spec, adapter))
            else:
                computes.add("serverless")
        dur = _dur_min(d)
        # Partida do cluster: latência real e também tempo de VM e DBU cobrados (job compute).
        setup_ms = d.get("setup_duration") or sum((t.get("setup_duration") or 0) for t in d.get("tasks", []))
        partida = setup_ms / 60000 if "all-purpose" not in computes else 0.0
        preco = precos.get(f"{tier}_ALL_PURPOSE_COMPUTE" if tipo == "all-purpose" else f"{tier}_JOBS_COMPUTE",
                           0.55 if tipo == "all-purpose" else 0.15)
        fator = fator_photon if photon else 1.0
        custo = (dur + partida) / 60 * dbu_h * fator * preco if dbu_h else None
        vm = (dur + partida) / 60 * vm_h if vm_h else None
        out.append({"run_id": str(d.get("run_id")), "inicio": d.get("start_time"), "duracao_min": round(dur, 2),
                    "partida_min": round(partida, 2),
                    "resultado": (d.get("state") or {}).get("result_state") or (d.get("status") or {}).get("state"),
                    "compute": sorted(computes), "photon": photon, "dbu_h_estimado": dbu_h * fator or None,
                    "custo_estimado_usd": round(custo, 4) if custo is not None else None,
                    "vm_estimado_usd": round(vm, 4) if vm is not None else None})
    return out


_SUMIU = re.compile(r"(?i)does not exist|RESOURCE_DOES_NOT_EXIST|not found")
MAX_CONFERIDOS = 300       # objetos conferidos pela API por análise (os de maior economia primeiro)


def conferir_estado(findings: list[dict], api, orcamento_s: float = 60.0, workers: int = 8) -> dict[str, Any]:
    """Último estado pela API, em qualquer workspace que a identidade de leitura alcança (não só o hub): job com
    execução em andamento (C14 deixa de recomendar pausar), job ou cluster apagado (resolvido). As system tables
    atrasam e só registram a execução quando ela termina. Sem acesso ao workspace, o achado fica como está."""
    t0 = time.time()
    alvos = sorted((f for f in findings if f.get("origem") == "real" and f.get("status", "aberto") == "aberto"
                    and f.get("workspace_url") and (f["check_id"] == "C14" and f["objeto_tipo"] == "job"
                                                    or f["objeto_tipo"] == "cluster")),
                   key=lambda f: -(f.get("economia_mensal") or 0))[:MAX_CONFERIDOS]
    lido_em = time.strftime("%Y-%m-%dT%H:%M:%S")
    sem_acesso: set[str] = set()

    def um(f: dict) -> tuple[dict, dict | None]:
        host = f["workspace_url"]
        if host in sem_acesso or time.time() - t0 > orcamento_s:
            return f, None
        try:
            if f["objeto_tipo"] == "job":
                # jobs/get primeiro: job apagado dá erro aqui (runs/list de job apagado só volta vazio).
                s = api(host, "GET", "/api/2.2/jobs/get", params={"job_id": f["objeto_id"]}).get("settings") or {}
                gatilhos = [s[k] for k in ("schedule", "trigger", "continuous") if s.get(k)]
                if gatilhos and all(g.get("pause_status") == "PAUSED" for g in gatilhos):
                    return f, {"pausado": True}
                runs = api(host, "GET", "/api/2.2/jobs/runs/list", params={"job_id": f["objeto_id"], "active_only": "true", "limit": 1})
                r = (runs.get("runs") or [None])[0]
                return f, {"run_em_andamento": str(r["run_id"]), "desde": r.get("start_time")} if r else {}
            c = api(host, "GET", "/api/2.1/clusters/get", params={"cluster_id": f["objeto_id"]})
            return f, {"estado_cluster": c.get("state")}
        except DatabricksError as e:
            if _SUMIU.search(e.message or ""):
                return f, {"apagado": True}
            if e.status in (401, 403):
                sem_acesso.add(host)
            return f, None

    n = {"conferidos": 0, "em_execucao": 0, "apagados": 0, "pausados": 0}
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        for f, st in pool.map(um, alvos):
            if st is None:
                continue
            n["conferidos"] += 1
            if st.get("apagado"):
                f.update(status="resolvido", estado_atual={"apagado": True, "lido_em": lido_em, "fonte": "api"})
                n["apagados"] += 1
            elif st.get("pausado") and f["check_id"] == "C14":
                f.update(status="resolvido", estado_atual={"pause_status": "PAUSED", "lido_em": lido_em, "fonte": "api"})
                n["pausados"] += 1
            elif st.get("run_em_andamento") and f["check_id"] == "C14":
                f.update(estado_atual={"run_em_andamento": st["run_em_andamento"], "lido_em": lido_em, "fonte": "api"},
                         acao=None, economia_mensal=0.0, economia_mensal_usd=0.0, prioridade=0.0, severidade="media")
                f.setdefault("travas", []).append({"k": "em_execucao", "msg": tx(
                    f"Execução em andamento agora pela API (run {st['run_em_andamento']}): não pausar; confira o resultado dela.",
                    f"A run is in progress now per the API (run {st['run_em_andamento']}): do not pause; check its result.")})
                n["em_execucao"] += 1
    n.update(seg=round(time.time() - t0, 1), sem_acesso=len(sem_acesso), alvos=len(alvos))
    return n
