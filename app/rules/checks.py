"""
Checks do primeiro marco: C01, C02, C03, C07/C08 (uso de tabelas), C10 e C14.
Regras escritas do zero a partir do design (seção 6) e da documentação pública das
system tables. Limiares em rules/thresholds.yaml.
"""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

from .engine import Ctx, Rule, ev, fid, finding, fmt_money, money, rx, tx


def _dias_desde(ts: Any, hoje: _dt.date | None = None) -> int | None:
    """Dias inteiros desde uma data/timestamp das system tables (texto ISO ou datetime); None sem valor válido."""
    if not ts:
        return None
    try:
        d = ts.date() if isinstance(ts, _dt.datetime) else _dt.date.fromisoformat(str(ts)[:10])
    except ValueError:
        return None
    return ((hoje or _dt.date.today()) - d).days


def recorte_c02(findings: list[dict], cfg: dict) -> list[dict]:
    """Produção em all-purpose agrupada por policy e área (C02), com a policy de workflows marcada
    pelo padrão da instalação (nome da policy quando a API o trouxe, senão o id)."""
    rx_wf = (cfg.get("padroes") or {}).get("regex_policy_jobs") or ""
    grupos: dict[tuple, dict] = {}
    for f in findings:
        if f.get("check_id") != "C02" or f.get("status", "aberto") != "aberto" or f.get("objeto_tipo") != "cluster":
            continue
        x = f.get("extra") or {}
        pid, nome = x.get("policy_id") or "", x.get("policy_nome") or ""
        g = grupos.setdefault((f.get("origem"), pid, f.get("area") or ""), {
            "origem": f.get("origem"), "policy_id": pid, "policy_nome": nome, "area": f.get("area") or "",
            "workflows": bool(rx_wf and (re.search(rx_wf, nome) or re.search(rx_wf, pid))),
            "clusters": 0, "custo_mensal": 0.0, "economia_mensal": 0.0, "jobs": 0})
        g["clusters"] += 1
        g["custo_mensal"] = round(g["custo_mensal"] + (f.get("custo_base_mensal") or 0), 2)
        g["economia_mensal"] = round(g["economia_mensal"] + (f.get("economia_mensal") or 0), 2)
        g["jobs"] += int(next((e["v"] for e in f.get("evidencia") or [] if e["k"] == "jobs_distintos"), 0) or 0)
    return sorted(grupos.values(), key=lambda g: -g["custo_mensal"])

def rede_interna(cfg: dict, *, configuracao: bool, leituras_path: float = 0, leituras_uc: float = 0) -> dict:
    """Se o job precisa da rede interna do cliente e se isso bloqueia o serverless (regra de decisão de
    01/12, C02, C34 e C61). Sinais, do mais forte ao mais fraco: nome ou tag da instalação
    (padroes.regex_rede_privada / tag_rede_privada), leitura de path fora do Unity Catalog na linhagem,
    leitura só de tabelas do Unity Catalog. JDBC, Kafka e APIs não aparecem na linhagem: sem sinal,
    o job conta como sem rede interna, com confiança baixa."""
    ncc = bool((cfg.get("padroes") or {}).get("ncc_serverless"))
    if configuracao:
        precisa, sinal, conf = True, "configuracao", "alta"
    elif _f(leituras_path) > 0:
        precisa, sinal, conf = True, "linhagem_path", "media"
    elif _f(leituras_uc) > 0:
        precisa, sinal, conf = False, "linhagem_uc", "media"
    else:
        precisa, sinal, conf = False, "sem_sinal", "baixa"
    txt = {
        "configuracao": tx("o nome ou a tag do job marca rede interna (configuração da instalação)",
                           "the job's name or tag marks internal network (installation settings)"),
        "linhagem_path": tx(f"a linhagem mostra leitura de path fora do Unity Catalog ({int(_f(leituras_path))} leituras)",
                            f"lineage shows reads from paths outside Unity Catalog ({int(_f(leituras_path))} reads)"),
        "linhagem_uc": tx(f"a linhagem mostra leitura só de tabelas do Unity Catalog ({int(_f(leituras_uc))} leituras)",
                          f"lineage shows reads only from Unity Catalog tables ({int(_f(leituras_uc))} reads)"),
        "sem_sinal": tx("sem marca na configuração nem leitura na linhagem (JDBC, Kafka e APIs não aparecem nela): confirme com o dono",
                        "no mark in the settings and no reads in lineage (JDBC, Kafka and APIs do not show there): confirm with the owner"),
    }[sinal]
    return {"precisa": precisa, "sinal": sinal, "confianca": conf, "ncc": ncc, "bloqueia_serverless": precisa and not ncc, "msg": txt}


TF_TAG = re.compile(r"(?i)^(terraform|managed[_-]?by|tf[_-])")


def _sev(usd_mes: float) -> str:
    return "alta" if usd_mes >= 1000 else "media" if usd_mes >= 200 else "baixa"


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _tags(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _como_codigo(tags: dict, deployment_kind: str | None = None) -> dict | None:
    if (deployment_kind or "").upper() == "BUNDLE":
        return {"k": "bundle", "msg": tx("Gerenciado por Asset Bundle: a próxima implantação desfaria a mudança. Corrija no repositório.",
                                         "Managed by an Asset Bundle: the next deployment would undo the change. Fix it in the repository.")}
    if any(TF_TAG.match(k) or str(v).lower() == "terraform" for k, v in tags.items()):
        return {"k": "terraform", "msg": tx("Gerenciado por Terraform: a próxima aplicação desfaria a mudança. Corrija no código.",
                                            "Managed by Terraform: the next apply would undo the change. Fix it in code.")}
    return None


# --------------------------------------------------------------------------- C01

class C01(Rule):
    id, categoria = "C01", "custo"
    nome = tx("Participação de all-purpose no gasto", "All-purpose share of spend")
    sql = ["c01_gasto.sql"]

    def evaluate(self, ctx: Ctx, rows):
        por_ws: dict[str, dict[str, float]] = {}
        for r in rows["c01_gasto.sql"]:
            t = ctx.adapter.classifica_sku(r["sku_name"], r.get("billing_origin_product"))
            d = por_ws.setdefault(str(r["workspace_id"]), {})
            d[t] = d.get(t, 0) + _f(r["custo_usd"])
        out = []
        lim = ctx.th["C01"]["pct_all_purpose_alerta"]
        for ws, d in por_ws.items():
            total = sum(d.values())
            pct = 100 * d.get("all-purpose", 0) / total if total else 0
            if pct < lim:
                continue
            out.append(finding(
                ctx, check_id="C01", categoria="custo", severidade="info", ws=ws, objeto_tipo="workspace",
                objeto_id=ws, objeto_nome=ctx.ws_name(ws),
                titulo=tx(f"{pct:.0f}% do gasto em all-purpose", f"{pct:.0f}% of spend on all-purpose"),
                resumo=tx(f"No workspace {ctx.ws_name(ws)}, {pct:.0f}% do gasto do período está em clusters all-purpose "
                          f"({fmt_money(money(d.get('all-purpose', 0), ctx.dias, ctx.cfg), ctx.cfg)}/mês). Veja o C02 para a parte que é produção.",
                          f"In workspace {ctx.ws_name(ws)}, {pct:.0f}% of the period's spend is on all-purpose clusters "
                          f"({fmt_money(money(d.get('all-purpose', 0), ctx.dias, ctx.cfg), ctx.cfg)}/month). See C02 for the production share."),
                evidencia=[ev("pct_all_purpose", round(pct, 1), "%"),
                           ev("gasto_mensal", money(total, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                confianca="alta", esforco="medio", recomendacao="informativo_all_purpose",
                extra={"por_tipo_usd": d}))
        return out


# --------------------------------------------------------------------------- C02

class C02(Rule):
    id, categoria = "C02", "custo"
    nome = tx("Produção rodando em all-purpose", "Production running on all-purpose")
    sql = ["c02_producao_all_purpose.sql"]

    def params(self, ctx: Ctx):
        pad = ctx.cfg.get("padroes") or {}
        return ctx.params(regex_run_name=ctx.cfg["orquestrador_externo"]["regex_run_name"],
                          tag_chave=ctx.cfg["tag_chargeback"]["chave"],
                          regex_rede_privada=rx(pad.get("regex_rede_privada")), tag_rede_privada=pad.get("tag_rede_privada") or "")

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C02"]
        rx_wf = ctx.cfg.get("padroes", {}).get("regex_policy_jobs") or ""
        razao = ctx.razao_jobs_ap()
        orq = ctx.cfg["orquestrador_externo"]["nome"] or "orquestrador externo"
        out = []
        for r in rows["c02_producao_all_purpose.sql"]:
            h_tarefa = _f(r["horas_jobs"]) + _f(r["horas_externas"])
            n_exec = int(_f(r["execucoes_jobs"]) + _f(r["execucoes_externas"]))
            if h_tarefa < th["horas_tarefa_minimas"] or n_exec < th["execucoes_minimas"]:
                continue
            h_lig = _f(r.get("horas_ligado"))
            frac = min(1.0, h_tarefa / h_lig) if h_lig else 0.5
            custo = _f(r["custo_cluster_usd"])
            atribuido = custo * frac
            dias_obs = int(_f(r.get("dias_observados")))
            conf = "alta" if h_lig and dias_obs >= ctx.th["geral"]["amostra_minima_dias"] else "baixa" if not h_lig else "media"
            # Três saídas (revisão do SSA, L8): tarefas que se sobrepõem viram job contínuo (mesmas horas, SKU de jobs);
            # execuções que não se sobrepõem e duram mais que a partida viram job cluster por execução (pagam a partida);
            # o resto (execuções curtas, que a partida não compensa) é só o teto, fora do total.
            conc = h_tarefa / h_lig if h_lig else 0.0
            dur_min = h_tarefa * 60 / n_exec if n_exec else 0.0
            partida = float(th.get("partida_min", 6))
            custo_h = custo / h_lig if h_lig else 0.0
            teto = atribuido * (1 - razao)
            if conc > float(th.get("concorrencia_continuo", 1.0)):
                caminho, economia = "job_continuo", custo * (1 - razao)
                conf = "media" if conf == "alta" else conf
            elif dur_min > partida:
                caminho = "job_cluster"
                economia = max(0.0, custo_h * (h_tarefa * (1 - razao) - razao * n_exec * partida / 60))
            else:
                caminho, economia, conf = "teto", 0.0, "baixa"
            externo = int(_f(r["execucoes_externas"])) > 0
            travas = []
            if externo:
                travas.append({"k": "submit_run", "msg": tx(
                    f"Parte das execuções vem de fora ({orq}, SUBMIT_RUN): a correção é no código do DAG.",
                    f"Some runs come from outside ({orq}, SUBMIT_RUN): the fix is in the DAG code.")})
            rede = rede_interna(ctx.cfg, configuracao=bool(r.get("rede_configuracao")))
            if rede["bloqueia_serverless"]:
                destino = "job_compute"
                dest_txt = tx(" Destino: job compute classic, porque o job precisa da rede interna e o serverless não tem NCC.",
                              " Target: classic job compute, because the job needs the internal network and serverless has no NCC.")
            else:
                destino = "serverless"
                dest_txt = tx(f" Destino sugerido: serverless, porque {'o serverless alcança a rede interna pelo NCC' if rede['precisa'] else 'não acessa a rede interna'} "
                              f"({rede['msg']['pt-BR']}); job compute classic é a alternativa.",
                              f" Suggested target: serverless, because {'serverless reaches the internal network through NCC' if rede['precisa'] else 'it does not access the internal network'} "
                              f"({rede['msg']['en']}); classic job compute is the alternative.")
            mes = money(economia, ctx.dias, ctx.cfg)
            ap = ctx.preco("ALL_PURPOSE_COMPUTE", 0.55)
            r_sls = ctx.preco("JOBS_SERVERLESS", 0.35) / ap if ap else 0.0
            cam_txt = {"job_continuo": tx(
                f" As tarefas se sobrepõem ({conc:.1f}× as horas ligado): o caminho é um job contínuo com as mesmas horas no SKU de jobs.",
                f" Tasks overlap ({conc:.1f}× the uptime hours): the path is a continuous job with the same hours on the jobs SKU."),
                "job_cluster": tx(
                f" As execuções não se sobrepõem e duram ~{dur_min:.0f} min: o caminho é um job cluster por execução, que paga "
                f"~{partida:.0f} min de partida a cada uma (já descontados).",
                f" Runs do not overlap and last ~{dur_min:.0f} min: the path is a job cluster per run, which pays ~{partida:.0f} min "
                f"of startup each time (already deducted)."),
                "teto": tx(
                f" As execuções são curtas (~{dur_min:.0f} min) e a partida de um job cluster comeria o ganho: o valor de "
                f"{fmt_money(money(teto, ctx.dias, ctx.cfg), ctx.cfg)}/mês é só o teto, fora do total (veja pool ou serverless).",
                f" Runs are short (~{dur_min:.0f} min) and a job cluster startup would eat the gain: "
                f"{fmt_money(money(teto, ctx.dias, ctx.cfg), ctx.cfg)}/month is only the ceiling, out of the total (consider a pool or serverless).")}[caminho]
            jobs_txt = tx(f"{int(_f(r['jobs_distintos']))} job(s) agendado(s) ({int(_f(r['execucoes_jobs']))} execuções)",
                          f"{int(_f(r['jobs_distintos']))} scheduled job(s) ({int(_f(r['execucoes_jobs']))} runs)")
            ext_txt = tx(f" e {int(_f(r['execucoes_externas']))} execuções de {int(_f(r['dags_externos']))} DAG(s) do {orq}" if externo else "",
                         f" and {int(_f(r['execucoes_externas']))} runs from {int(_f(r['dags_externos']))} {orq} DAG(s)" if externo else "")
            sem_job = _dias_desde(r.get("ultima_tarefa"))
            out.append(finding(
                ctx, check_id="C02", categoria="custo", severidade=_sev(mes / float(ctx.cfg["cambio"])), ws=r["workspace_id"],
                objeto_tipo="cluster", objeto_id=r["cluster_id"], objeto_nome=r["cluster_name"],
                titulo=tx(f"Produção em all-purpose: {r['cluster_name']}", f"Production on all-purpose: {r['cluster_name']}"),
                resumo=tx(f"O cluster all-purpose {r['cluster_name']} roda {jobs_txt['pt-BR']}{ext_txt['pt-BR']}: "
                          f"{h_tarefa:.0f} h de tarefa em {ctx.dias} dias. Em job compute classic, o DBU custa cerca de {razao:.0%} do "
                          f"all-purpose; no serverless, cerca de {r_sls:.0%}, sem VM.{cam_txt['pt-BR']}{dest_txt['pt-BR']}",
                          f"All-purpose cluster {r['cluster_name']} runs {jobs_txt['en']}{ext_txt['en']}: "
                          f"{h_tarefa:.0f} task hours in {ctx.dias} days. On classic job compute the DBU costs about {razao:.0%} of "
                          f"all-purpose; on serverless about {r_sls:.0%}, with no VM.{cam_txt['en']}{dest_txt['en']}"),
                evidencia=[ev("jobs_distintos", int(_f(r["jobs_distintos"]))), ev("execucoes_jobs", int(_f(r["execucoes_jobs"]))),
                           ev("execucoes_externas", int(_f(r["execucoes_externas"]))), ev("dags_externos", int(_f(r["dags_externos"]))),
                           ev("horas_tarefa", round(h_tarefa, 1), "h"), ev("horas_ligado", round(h_lig, 1), "h"),
                           ev("fracao_atribuida", round(100 * frac), "%"),
                           ev("custo_cluster_mensal", money(r["custo_cluster_usd"], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("razao_preco_jobs_ap", round(razao, 2)), ev("concorrencia", round(conc, 2), "x"),
                           ev("duracao_media", round(dur_min, 1), "min"), ev("caminho_c02", tx(*{
                               "job_continuo": ("job contínuo", "continuous job"), "job_cluster": ("job cluster por execução", "job cluster per run"),
                               "teto": ("só o teto (fora do total)", "ceiling only (out of the total)")}[caminho])),
                           ev("economia_teto", money(teto, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=economia, confianca=conf, amostra=f"{dias_obs} dias", esforco="medio",
                recomendacao="corrigir_dag" if externo and not int(_f(r["execucoes_jobs"])) else "migrar_job_compute",
                travas=travas, custo_base_usd=_f(r["custo_cluster_usd"]), area=r.get("area"),
                extra={"exemplos_jobs": r.get("exemplos_jobs") or [], "exemplos_dags": r.get("exemplos_dags") or [],
                       "owned_by": r.get("owned_by"), "orquestrador": orq, "externo": externo,
                       "policy_id": r.get("policy_id"), "destino": destino, "rede": {k: rede[k] for k in ("precisa", "sinal", "ncc")},
                       "horas_tarefa": round(h_tarefa, 2), "ultima_tarefa": str(r.get("ultima_tarefa") or "") or None,
                       "caminho": caminho, "concorrencia": round(conc, 2), "teto_mensal": money(teto, ctx.dias, ctx.cfg),
                       "policy_workflows": bool(rx_wf and r.get("policy_id") and re.search(rx_wf, str(r["policy_id"])))}))
            if sem_job is not None and sem_job >= int(th.get("dias_sem_job_migrado", 7)):
                # Último estado: nenhum job roda mais no cluster (migrado para job compute ou serverless). O período ainda
                # tem o custo, mas não há o que fazer: entra como resolvido, com a data da última tarefa.
                out[-1].update(status="resolvido", estado_atual={
                    "ultima_tarefa_de_job": str(r.get("ultima_tarefa"))[:16].replace("T", " "), "dias_sem_job": sem_job,
                    "fonte": "system_tables", "lido_em": _dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
        return out


# --------------------------------------------------------------------------- C03

DEV_SANDBOX = ("desenvolvimento", "sandbox")


def limite_c03(ctx: Ctx, ws: str, dev: re.Pattern | None = None) -> int:
    """Auto-termination recomendado: mais agressivo em dev e sandbox pelo propósito do workspace (C39); sem
    propósito resolvido, o padrão de nome do C03."""
    th = ctx.th["C03"]
    p = ctx.proposito(ws)
    if p == "desconhecido":
        dev = dev or re.compile(th["regex_workspace_dev"])
        return th["limite_dev_min"] if dev.search(ctx.ws_name(ws)) else th["limite_padrao_min"]
    return th["limite_dev_min"] if p in DEV_SANDBOX else th["limite_padrao_min"]


class C03(Rule):
    id, categoria = "C03", "custo"
    nome = tx("All-purpose sem auto-termination", "All-purpose without auto-termination")
    sql = ["c03_auto_termination.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C03"]
        return ctx.params(cpu_ociosa=int(th["cpu_ociosa_pct"]), limite_minimo=int(min(th["limite_dev_min"], th["limite_padrao_min"])),
                          limite_dev=int(th["limite_dev_min"]), limite_padrao=int(th["limite_padrao_min"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C03"]
        dev = re.compile(th["regex_workspace_dev"])
        out = []
        for r in rows["c03_auto_termination.sql"]:
            ws = str(r["workspace_id"])
            limite = limite_c03(ctx, ws, dev)
            atual = r.get("auto_termination_minutes")
            atual = int(atual) if atual not in (None, "") else 0
            if atual and atual <= limite:
                continue
            h_lig, h_oc = _f(r.get("horas_ligado")), _f(r.get("horas_ociosas"))
            custo_h = _f(r.get("custo_usd")) / h_lig if h_lig else 0
            # O que passa do limite em cada trecho contínuo de ociosidade (o auto-termination só desliga depois dele).
            # Sem os trechos (análise antiga), fica a conta conservadora anterior: 80% das horas ociosas.
            alem = r.get("horas_alem_limite_dev") if limite == th["limite_dev_min"] else r.get("horas_alem_limite_padrao")
            economia = (_f(alem) if alem is not None else max(0.0, h_oc * 0.8)) * custo_h
            tags = _tags(r.get("tags"))
            trava = _como_codigo(tags)
            atual_txt = tx("sem auto-termination" if not atual else f"auto-termination de {atual} min",
                           "no auto-termination" if not atual else f"auto-termination of {atual} min")
            esta_pt = atual_txt["pt-BR"] if not atual else f"com {atual_txt['pt-BR']}"
            if h_lig:
                resumo = tx(f"O cluster interativo {r['cluster_name']} está {esta_pt} e ficou {h_oc:.0f} h ocioso "
                            f"(CPU < {th['cpu_ociosa_pct']}%) em {ctx.dias} dias. Limite recomendado neste workspace: {limite} min.",
                            f"Interactive cluster {r['cluster_name']} has {atual_txt['en']} and sat idle for {h_oc:.0f} h "
                            f"(CPU < {th['cpu_ociosa_pct']}%) in {ctx.dias} days. Recommended limit in this workspace: {limite} min.")
                uso = [ev("horas_ligado", round(h_lig, 1), "h"), ev("horas_ociosas", round(h_oc, 1), "h"),
                       ev("horas_alem_limite", round(_f(alem), 1) if alem is not None else "—", "h"),
                       ev("custo_mensal", money(r.get("custo_usd"), ctx.dias, ctx.cfg), ctx.cfg["moeda"])]
            else:
                # Sem horas no node_timeline: cluster recém-criado, que quase não ligou, ou billing ainda não chegou.
                # Não mostra zero como se fosse medido; a economia fica sem valor até haver uso.
                resumo = tx(f"O cluster interativo {r['cluster_name']} está {esta_pt}: se alguém o ligar e esquecer, "
                            f"ele fica ligado até ser desligado à mão. As system tables ainda não têm horas de uso dele "
                            f"(cluster novo ou pouco usado; o billing chega com horas de atraso), então a economia fica sem valor "
                            f"até haver uso medido. Limite recomendado neste workspace: {limite} min.",
                            f"Interactive cluster {r['cluster_name']} has {atual_txt['en']}: if someone starts it and forgets, it stays "
                            f"up until stopped by hand. System tables have no usage hours for it yet (new or rarely used cluster; "
                            f"billing lags by a few hours), so savings stay unvalued until usage is measured. "
                            f"Recommended limit in this workspace: {limite} min.")
                sem = tx("sem dados ainda", "no data yet")
                uso = [ev("horas_ligado", sem), ev("horas_ociosas", sem), ev("custo_mensal", sem)]
            out.append(finding(
                ctx, check_id="C03", categoria="custo", severidade=_sev(money(economia, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])),
                ws=ws, objeto_tipo="cluster", objeto_id=r["cluster_id"], objeto_nome=r["cluster_name"],
                titulo=tx(f"{r['cluster_name']}: {atual_txt['pt-BR']}", f"{r['cluster_name']}: {atual_txt['en']}"),
                resumo=resumo,
                evidencia=[ev("auto_termination_atual", atual or "—", "min"), ev("auto_termination_proposto", limite, "min"),
                           *uso, ev("dono", r.get("owned_by") or "—")],
                economia_usd_periodo=economia, confianca="media" if h_lig else "baixa",
                amostra=f"{int(_f(r.get('dias_observados')))} dias", esforco="trivial",
                acao={"tipo": "definir_auto_termination", "params": {"minutos": limite, "atual": atual}},
                recomendacao="definir_auto_termination", travas=[trava] if trava else [], custo_base_usd=_f(r.get("custo_usd")),
                extra={"owned_by": r.get("owned_by"), "tags": tags, "node_type": r.get("worker_node_type")}))
        return out


# --------------------------------------------------------------------------- C10

class C10(Rule):
    id, categoria = "C10", "governanca"
    nome = tx("Gasto sem a tag de chargeback", "Spend without the chargeback tag")
    sql = ["c10_sem_tag.sql"]

    def params(self, ctx: Ctx):
        return ctx.params(tag_chave=ctx.cfg["tag_chargeback"]["chave"])

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C10"]
        chave = ctx.cfg["tag_chargeback"]["chave"]
        por_ws: dict[str, list[float]] = {}
        recursos = []
        for r in rows["c10_sem_tag.sql"]:
            if r.get("tipo") == "outro":
                # Gasto sem recurso (Data Classification, serviços da conta): não aceita tag, então não entra na conta.
                continue
            d = por_ws.setdefault(str(r["workspace_id"]), [0.0, 0.0])
            d[0] += _f(r["custo_usd"])
            if r["sem_tag"]:
                d[1] += _f(r["custo_usd"])
                recursos.append(r)
        out = []
        for ws, (total, sem) in por_ws.items():
            pct = 100 * sem / total if total else 0
            if pct < float(th.get("pct_min", 5)):
                continue
            out.append(finding(
                ctx, check_id="C10", categoria="governanca", severidade="media" if pct >= float(th.get("pct_media", 20)) else "baixa", ws=ws,
                objeto_tipo="workspace", objeto_id=ws, objeto_nome=ctx.ws_name(ws),
                titulo=tx(f"{pct:.0f}% do gasto sem a tag '{chave}'", f"{pct:.0f}% of spend without the '{chave}' tag"),
                resumo=tx(f"{fmt_money(money(sem, ctx.dias, ctx.cfg), ctx.cfg)}/mês do workspace {ctx.ws_name(ws)} não tem a tag "
                          f"'{chave}': esse gasto não entra no chargeback por área.",
                          f"{fmt_money(money(sem, ctx.dias, ctx.cfg), ctx.cfg)}/month in workspace {ctx.ws_name(ws)} has no "
                          f"'{chave}' tag: that spend is left out of chargeback."),
                evidencia=[ev("pct_sem_tag", round(pct, 1), "%"), ev("gasto_sem_tag_mensal", money(sem, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                confianca="alta", esforco="medio", recomendacao="policy_tag_obrigatoria"))
        recursos.sort(key=lambda r: -_f(r["custo_usd"]))
        for r in [x for x in recursos if _f(x["custo_usd"]) >= th["custo_minimo_recurso_usd"]][: th["max_recursos"]]:
            tipo = r["tipo"]
            if tipo == "outro" or not r.get("recurso"):
                continue
            trava = _como_codigo({}, r.get("deployment_kind"))
            acao = None
            if tipo in ("job", "cluster") and r.get("cluster_source") != "JOB":
                acao = {"tipo": "aplicar_tag", "params": {"chave": chave, "valor": "",
                                                           "valores_permitidos": ctx.cfg["tag_chargeback"]["valores"]}}
            nome = r.get("nome") or r["recurso"]
            out.append(finding(
                ctx, check_id="C10", categoria="governanca", severidade="baixa", ws=r["workspace_id"], objeto_tipo=tipo,
                objeto_id=r["recurso"], objeto_nome=nome,
                titulo=tx(f"{tipo.capitalize()} sem tag '{chave}': {nome}", f"{tipo.capitalize()} without '{chave}' tag: {nome}"),
                resumo=tx(f"{fmt_money(money(r['custo_usd'], ctx.dias, ctx.cfg), ctx.cfg)}/mês sem a tag '{chave}'. "
                          f"Aplicar a tag passa a atribuir esse custo à área dona.",
                          f"{fmt_money(money(r['custo_usd'], ctx.dias, ctx.cfg), ctx.cfg)}/month without the '{chave}' tag. "
                          f"Tagging it assigns this cost to the owning area."),
                evidencia=[ev("custo_mensal", money(r["custo_usd"], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("produto", r.get("produto") or "—")],
                confianca="alta", esforco="trivial", acao=acao, recomendacao="aplicar_tag",
                travas=[trava] if trava else []))
        return out


# --------------------------------------------------------------------------- C14

class C14(Rule):
    id, categoria = "C14", "engenharia"
    nome = tx("Jobs que falham", "Failing jobs")
    sql = ["c14_jobs_falhando.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C14"]
        return ctx.params(pct_sucesso_max=int(th["pct_sucesso_nivel2"]), falhas_consecutivas=int(th.get("falhas_consecutivas") or 0))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C14"]
        fc = int(th.get("falhas_consecutivas") or 0)
        out = []
        for r in rows["c14_jobs_falhando.sql"]:
            n, pct = int(_f(r["execucoes"])), int(_f(r["pct_sucesso"]))
            if n < th["execucoes_minimas"]:
                continue
            seguidas = int(_f(r.get("falhas_seguidas")))
            agendado = (r.get("trigger_type") or "").upper() in th["triggers_agendados"]
            # Último estado do job: uma execução em andamento depois da última terminada. Sem agendamento e rodando
            # (streaming contínuo reiniciado à mão), o histórico de falhas não diz nada sobre agora: sai.
            rodando = bool(r.get("rodando_ate")) and str(r.get("rodando_ate")) > str(r.get("ultima_execucao") or "")
            if rodando and int(_f(r.get("sucessos"))) == 0 and not agendado:
                continue
            falhando = r.get("ultimo_resultado") != "SUCCEEDED" and not rodando
            # Nenhum sucesso, não a porcentagem arredondada: 1 sucesso em 300 dá 0% e não é "100% de falha".
            por_100 = int(_f(r.get("sucessos"))) == 0 and falhando
            por_seguidas = bool(fc) and seguidas >= fc and falhando and not por_100
            nivel1 = por_100 or por_seguidas
            paused = bool(r.get("paused"))
            tags = _tags(r.get("tags"))
            custo = _f(r.get("custo_usd"))
            nome = r.get("name") or r["job_id"]
            if paused and "les-pausado" not in tags:
                # Pausado pelo processo do próprio cliente: não duplica a ação; mostra o custo que a pausa já evita.
                if not nivel1 and pct >= th["pct_sucesso_nivel2"]:
                    continue
                dias_exec = max(int(_f(r.get("dias_com_execucao"))), 1)
                por_dia = custo / dias_exec
                evitado = por_dia * 30
                out.append(finding(
                    ctx, check_id="C14", categoria="engenharia", severidade="info", ws=r["workspace_id"], objeto_tipo="job",
                    objeto_id=r["job_id"], objeto_nome=nome,
                    titulo=tx(f"Job já pausado pelo processo do cliente: {nome}", f"Job already paused by the customer's process: {nome}"),
                    resumo=tx(f"{n} execuções e {seguidas} falhas seguidas antes da pausa; o job está pausado sem a marca do app "
                              f"(tag les-pausado), então a pausa veio do processo da própria instalação. Custo evitado enquanto "
                              f"pausado: ~{fmt_money(money(evitado, 30, ctx.cfg), ctx.cfg)}/mês (custo médio por dia com execução). "
                              f"Falta corrigir a causa da falha.",
                              f"{n} runs and {seguidas} consecutive failures before the pause; the job is paused without the app's "
                              f"mark (les-pausado tag), so the pause came from the installation's own process. Cost avoided while "
                              f"paused: ~{fmt_money(money(evitado, 30, ctx.cfg), ctx.cfg)}/month (average cost per day with runs). "
                              f"The failure cause still needs fixing."),
                    evidencia=[ev("execucoes", n), ev("pct_sucesso", pct, "%"), ev("falhas_seguidas", seguidas),
                               ev("ultimo_codigo", r.get("ultimo_codigo") or "—"),
                               ev("custo_evitado_mensal", money(evitado, 30, ctx.cfg), ctx.cfg["moeda"]),
                               ev("dono", r.get("creator_user_name") or r.get("run_as_user_name") or "—")],
                    economia_usd_periodo=0.0, confianca="media", amostra=f"{n} execuções", esforco="medio",
                    recomendacao="investigar_falhas",
                    extra={"nivel": 0, "pausado_cliente": True, "dono": r.get("creator_user_name"), "run_as": r.get("run_as_user_name"),
                           "ultima_execucao": r.get("ultima_execucao")}))
                continue
            travas = []
            t = _como_codigo(tags, r.get("deployment_kind"))
            if t:
                travas.append(t)
            if nivel1 and not agendado:
                travas.append({"k": "sem_agendamento", "msg": tx(
                    "Sem agendamento no Databricks para pausar (disparo manual ou externo).",
                    "No Databricks schedule to pause (manual or external trigger).")})
            if nivel1 and paused:
                continue
            economia = custo if por_100 else custo * (1 - pct / 100) if por_seguidas else custo * (1 - pct / 100) * 0.5
            if rodando:
                economia = 0.0
                travas.append({"k": "em_execucao", "msg": tx(
                    f"Execução em andamento agora (run {r.get('run_em_andamento') or '—'}): o resultado dela ainda não entrou na conta.",
                    f"A run is in progress now (run {r.get('run_em_andamento') or '—'}): its result is not counted yet.")})
                titulo = tx(f"Job com {pct}% de sucesso no período, em execução agora: {nome}",
                            f"Job with {pct}% success in the period, running now: {nome}")
                resumo = tx(f"{n} execuções terminadas em {ctx.dias} dias, {pct}% com sucesso (último código: {r.get('ultimo_codigo') or '—'}). "
                            f"Há uma execução em andamento agora; confira o resultado dela antes de agir.",
                            f"{n} finished runs in {ctx.dias} days, {pct}% succeeded (last code: {r.get('ultimo_codigo') or '—'}). "
                            f"A run is in progress now; check its result before acting.")
            elif por_100 and not agendado:
                titulo = tx(f"Job com 100% de falha: {nome}", f"Job failing 100%: {nome}")
                resumo = tx(f"{n} execuções em {ctx.dias} dias, nenhuma com sucesso (último código: {r.get('ultimo_codigo') or '—'}). "
                            f"Sem agendamento no Databricks: o disparo é manual ou externo.",
                            f"{n} runs in {ctx.dias} days, none succeeded (last code: {r.get('ultimo_codigo') or '—'}). "
                            f"No Databricks schedule: it is triggered manually or externally.")
            elif por_100:
                titulo = tx(f"Job com 100% de falha ainda agendado: {nome}", f"Job failing 100% and still scheduled: {nome}")
                resumo = tx(f"{n} execuções em {ctx.dias} dias, nenhuma com sucesso (último código: {r.get('ultimo_codigo') or '—'}). "
                            f"Cada execução consome compute sem entregar dado.",
                            f"{n} runs in {ctx.dias} days, none succeeded (last code: {r.get('ultimo_codigo') or '—'}). "
                            f"Every run burns compute without delivering data.")
            elif por_seguidas:
                titulo = tx(f"Job com {seguidas} falhas seguidas ainda agendado: {nome}", f"Job with {seguidas} consecutive failures still scheduled: {nome}")
                resumo = tx(f"{seguidas} falhas seguidas desde o último sucesso ({pct}% de sucesso em {n} execuções no período). A regra "
                            f"da instalação pausa a partir de {fc} falhas seguidas; cada nova execução consome compute sem entregar dado.",
                            f"{seguidas} consecutive failures since the last success ({pct}% success over {n} runs in the period). The "
                            f"installation's rule pauses from {fc} consecutive failures on; each new run burns compute without delivering data.")
            else:
                titulo = tx(f"Job com {pct}% de sucesso: {nome}", f"Job with {pct}% success: {nome}")
                resumo = tx(f"{n} execuções em {ctx.dias} dias, {pct}% com sucesso. Reexecuções e falhas custam compute e atrasam a entrega.",
                            f"{n} runs in {ctx.dias} days, {pct}% succeeded. Retries and failures cost compute and delay delivery.")
            out.append(finding(
                ctx, check_id="C14", categoria="engenharia", severidade="alta" if nivel1 else "media", ws=r["workspace_id"],
                objeto_tipo="job", objeto_id=r["job_id"], objeto_nome=nome, titulo=titulo, resumo=resumo,
                evidencia=[ev("execucoes", n), ev("pct_sucesso", pct, "%"),
                           ev("ultimo_resultado", "RUNNING" if rodando else r.get("ultimo_resultado")),
                           ev("ultimo_codigo", r.get("ultimo_codigo") or "—"), ev("trigger", r.get("trigger_type") or "—"),
                           ev("falhas_seguidas", seguidas),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_por_execucao", money(custo / n * ctx.dias / 30, ctx.dias, ctx.cfg) if n else 0, ctx.cfg["moeda"]),
                           ev("dono", r.get("creator_user_name") or r.get("run_as_user_name") or "—")],
                economia_usd_periodo=economia, confianca="alta" if por_100 else "media",
                amostra=f"{n} execuções", esforco="trivial" if nivel1 else "medio",
                acao={"tipo": "pausar_job", "params": {"falhas": n}} if nivel1 else None,
                recomendacao="pausar_job" if nivel1 else "investigar_falhas", travas=travas,
                extra={"nivel": 1 if nivel1 else 2, "regra": "100%" if por_100 else "seguidas" if por_seguidas else "sucesso_baixo",
                       "dono": r.get("creator_user_name"), "run_as": r.get("run_as_user_name"),
                       "ultima_execucao": r.get("ultima_execucao"), "em_execucao": r.get("run_em_andamento") if rodando else None}))
        return out


# --------------------------------------------------------------------------- C07 / C08

def simula_frequencia(custo_dia: float, escritas_dia: float, novas_dia: float, fator: float, partida_min: float = 4.0) -> float:
    """Custo/dia estimado ao reduzir a frequência. Conservador: mantém a fração proporcional às
    execuções com um fator de partida e soma o tempo de partida de cada execução."""
    if escritas_dia <= novas_dia or not custo_dia:
        return custo_dia
    frac = min(1.0, novas_dia / escritas_dia * fator + novas_dia * partida_min / 60 / 24)
    return custo_dia * frac


def _produtor_c08(ctx: Ctx, t: dict) -> dict:
    """Para desligar o que escreve a tabela: link do job ou pipeline e a chave do fluxo dele na tempestividade (C45)."""
    tipo = (t.get("produtor_tipo") or "").lower()
    if tipo not in ("job", "pipeline") or not t.get("produtor_id"):
        return {}
    pid = str(t["produtor_id"])
    return {"link_produtor": ctx.adapter.link_objeto(ctx.ws_url(t["workspace_id"]), tipo, pid), "produtor_tipo": tipo,
            "fluxo_c45": fid("C45", ctx.origem, t["workspace_id"], tipo, pid)}


def tabelas_analise(ctx: Ctx, rows: list[dict]) -> list[dict]:
    fator = ctx.th["C07"]["fator_partida"]
    razao = ctx.razao_jobs_ap()
    out = []
    for r in rows:
        dias = max(ctx.dias, 1)
        esc_dia = _f(r["escritas_periodo"]) / dias
        lei_dia = _f(r["leituras_periodo"]) / dias
        n_tab = max(int(_f(r.get("tabelas_do_produtor"))), 1)
        rateio = _f(r.get("custo_produtor_usd")) / n_tab if r.get("produtor_id") else 0.0
        # Cascata (design 6.3.3): a parte em all-purpose já é economia do C02; frequência e
        # quarentena contam só sobre o custo que sobra depois de ir para job compute.
        ap = _f(r.get("custo_produtor_ap_usd")) / n_tab if r.get("produtor_id") else 0.0
        base = max(0.0, rateio - ap * (1 - razao))
        c30 = simula_frequencia(rateio / dias, esc_dia, 48, fator) * dias
        c60 = simula_frequencia(rateio / dias, esc_dia, 24, fator) * dias
        base30 = simula_frequencia(base / dias, esc_dia, 48, fator) * dias
        out.append({
            "tabela": r["tabela"], "workspace_id": str(r["workspace_id"]), "workspace_nome": ctx.ws_name(r["workspace_id"]),
            "produtor_tipo": r.get("produtor_tipo"), "produtor_id": r.get("produtor_id"),
            "produtor_nome": r.get("produtor_nome") or r.get("produtor_id"),
            "escritas_dia": round(esc_dia, 1), "leituras_dia": round(lei_dia, 2),
            "escritas_por_leitura": round(_f(r["escritas_periodo"]) / max(_f(r["leituras_periodo"]), 1), 1),
            "leituras_janela": int(_f(r["leituras_janela"])), "dias_com_escrita": int(_f(r["dias_com_escrita"])),
            "leitores_distintos": int(_f(r["leitores_distintos"])), "ativos_bi_e_genie": int(_f(r["ativos_bi_e_genie"])),
            "leituras_por_view": int(_f(r.get("leituras_por_view"))),
            "pipelines_consumidores": int(_f(r["pipelines_consumidores"])),
            "ultima_escrita": r.get("ultima_escrita"), "ultima_leitura": r.get("ultima_leitura"),
            "custo_mensal": money(rateio, ctx.dias, ctx.cfg), "custo_anual": round(money(rateio, ctx.dias, ctx.cfg) * 12, 0),
            "custo_mensal_30min": money(c30, ctx.dias, ctx.cfg), "custo_mensal_60min": money(c60, ctx.dias, ctx.cfg),
            "tabelas_do_produtor": n_tab, "pct_all_purpose_produtor": round(100 * ap / rateio) if rateio else 0,
            "_base_usd": base, "_eco30_usd": max(0.0, base - base30),
        })
    return out


class C07(Rule):
    id, categoria = "C07", "engenharia"
    nome = tx("Uso de tabelas: escritas, leituras e produtor", "Table usage: writes, reads and producer")
    sql = ["c07_tabelas.sql"]

    def params(self, ctx: Ctx):
        return ctx.params(janela=int(ctx.th["C08"]["janela_dias"]))

    def evaluate(self, ctx: Ctx, rows):
        th7, th8 = ctx.th["C07"], ctx.th["C08"]
        out = []
        for t in tabelas_analise(ctx, rows["c07_tabelas.sql"]):
            prod = f"{(t['produtor_tipo'] or '').lower()} {t['produtor_nome'] or '—'}"
            cascata = tx(f" A economia conta só o custo que sobra depois de tirar o produtor do all-purpose (C02), "
                         f"que hoje é {t['pct_all_purpose_produtor']}% do custo dele.",
                         f" Savings count only the cost left after moving the producer off all-purpose (C02), "
                         f"today {t['pct_all_purpose_produtor']}% of its cost.") if t["pct_all_purpose_produtor"] else tx("", "")
            if t["leituras_janela"] == 0 and t["dias_com_escrita"] >= th8["dias_com_escrita_minimos"]:
                out.append(finding(
                    ctx, check_id="C08", categoria="engenharia", severidade="media", ws=t["workspace_id"], objeto_tipo="tabela",
                    objeto_id=t["tabela"], objeto_nome=t["tabela"],
                    titulo=tx(f"Escrita e não lida em {th8['janela_dias']} dias: {t['tabela']}",
                              f"Written and not read in {th8['janela_dias']} days: {t['tabela']}"),
                    resumo=tx(f"Escrita em {t['dias_com_escrita']} dias por {prod}, sem nenhuma leitura na linhagem de nenhum workspace, "
                              f"nem por view. Custo estimado do produtor atribuído a ela: {fmt_money(t['custo_mensal'], ctx.cfg)}/mês. "
                              f"Confiança baixa até o dono confirmar que ninguém lê por fora (Delta Sharing, leitura direta no storage, "
                              f"outra ferramenta), que a linhagem não vê." + cascata["pt-BR"],
                              f"Written on {t['dias_com_escrita']} days by {prod}, with no reads in lineage from any workspace, not even "
                              f"through a view. Estimated producer cost attributed to it: {fmt_money(t['custo_mensal'], ctx.cfg)}/month. "
                              f"Low confidence until the owner confirms nobody reads from outside (Delta Sharing, direct storage reads, "
                              f"another tool), which lineage does not see." + cascata["en"]),
                    evidencia=[ev("dias_com_escrita", t["dias_com_escrita"]), ev("leituras_janela", 0),
                               ev("produtor", prod), ev("custo_mensal", t["custo_mensal"], ctx.cfg["moeda"])],
                    economia_usd_periodo=t["_base_usd"],
                    confianca="baixa", amostra=f"{th8['janela_dias']} dias", esforco="baixo",
                    acao={"tipo": "quarentena_tabela", "params": {"tabela": t["tabela"]}}, recomendacao="quarentena_tabela",
                    custo_base_usd=t["_base_usd"],
                    # Mesmo objeto que carrega o custo do C06, C07 e C45 (o produtor): a cascata não conta o dinheiro duas vezes.
                    custo_ref=f"{(t['produtor_tipo'] or 'job').lower()}:{t['produtor_id']}" if t["produtor_id"] else None,
                    extra={"tabela": t, **_produtor_c08(ctx, t)}))
            elif t["escritas_dia"] >= 48 and t["leituras_dia"] <= th7["leituras_dia_max"] and t["escritas_por_leitura"] >= th7["escritas_por_leitura_alerta"]:
                minutos = round(24 * 60 / t["escritas_dia"]) if t["escritas_dia"] else 0
                econ_mes = money(t["_eco30_usd"], ctx.dias, ctx.cfg)
                # C22: streaming de poucos minutos para uma tabela quase não lida; mesma conta, outra alavanca.
                streaming = t["escritas_dia"] >= ctx.th["C22"]["escritas_dia_min"] and t["leituras_dia"] <= ctx.th["C22"]["leituras_dia_max"]
                out.append(finding(
                    ctx, check_id="C22" if streaming else "C07", categoria="engenharia", severidade="alta" if econ_mes / float(ctx.cfg["cambio"]) >= 1000 else "media",
                    ws=t["workspace_id"], objeto_tipo="tabela", objeto_id=t["tabela"], objeto_nome=t["tabela"],
                    titulo=tx(f"Atualizada a cada ~{minutos} min e lida {t['leituras_dia']:.0f}×/dia: {t['tabela']}",
                              f"Updated every ~{minutes_txt(minutos)} and read {t['leituras_dia']:.0f}×/day: {t['tabela']}"),
                    resumo=tx(f"{t['escritas_dia']:.0f} escritas por dia por {prod} e {t['leituras_dia']:.1f} leituras por dia. "
                              f"Custo do dado: {fmt_money(t['custo_mensal'], ctx.cfg)}/mês; a cada 30 min, cerca de "
                              f"{fmt_money(t['custo_mensal_30min'], ctx.cfg)}; a cada 60 min, {fmt_money(t['custo_mensal_60min'], ctx.cfg)} (estimativa)."
                              + cascata["pt-BR"],
                              f"{t['escritas_dia']:.0f} writes per day by {prod} and {t['leituras_dia']:.1f} reads per day. "
                              f"Data cost: {fmt_money(t['custo_mensal'], ctx.cfg)}/month; every 30 min about "
                              f"{fmt_money(t['custo_mensal_30min'], ctx.cfg)}; every 60 min {fmt_money(t['custo_mensal_60min'], ctx.cfg)} (estimate)."
                              + cascata["en"]),
                    evidencia=[ev("escritas_dia", t["escritas_dia"]), ev("leituras_dia", t["leituras_dia"]),
                               ev("escritas_por_leitura", t["escritas_por_leitura"]), ev("produtor", prod),
                               ev("custo_mensal", t["custo_mensal"], ctx.cfg["moeda"]),
                               ev("custo_mensal_30min", t["custo_mensal_30min"], ctx.cfg["moeda"]),
                               ev("custo_mensal_60min", t["custo_mensal_60min"], ctx.cfg["moeda"])],
                    economia_usd_periodo=t["_eco30_usd"],
                    confianca="media", amostra=f"{ctx.dias} dias", esforco="medio",
                    recomendacao="streaming_para_batch" if streaming else "reduzir_frequencia",
                    custo_base_usd=t["_base_usd"],
                    custo_ref=f"{(t['produtor_tipo'] or 'job').lower()}:{t['produtor_id']}" if t["produtor_id"] else None,
                    extra={"tabela": t, "streaming": streaming}))
        return out


def minutes_txt(m: int) -> str:
    return f"{m} min"


# --------------------------------------------------------------------------- C16 (Photon)

def estimativa_photon(dbu_usd: float, vm_usd: float, fator: float, reducoes: list[float]) -> dict:
    """Custo com Photon por cenário de redução de duração. O DBU/h sobe pelo fator do adaptador
    (consumo, não preço por DBU); a VM cai junto com o tempo. Ponto de equilíbrio: a redução de
    duração a partir da qual o custo total cai."""
    atual = dbu_usd + vm_usd
    cen = []
    for r in reducoes:
        novo = dbu_usd * fator * (1 - r) + vm_usd * (1 - r)
        cen.append({"reducao": r, "custo": novo, "economia": atual - novo})
    equilibrio = 1 - atual / (dbu_usd * fator + vm_usd) if (dbu_usd * fator + vm_usd) else 0.0
    return {"atual": atual, "cenarios": cen, "equilibrio": equilibrio}


def photon_finding(ctx: Ctx, *, ws: str, job_id: str, nome: str, dbu_usd: float, vm_usd: float, execucoes: int,
                   duracao_min: float, tags: dict, deployment_kind: str | None, fonte: str, tipo: str = "job") -> dict:
    th = ctx.th["C16"]
    fator = ctx.adapter.fator_dbu_photon("jobs")
    est = estimativa_photon(dbu_usd, vm_usd, fator, th["reducao_tempo"])
    ref = next((c for c in est["cenarios"] if abs(c["reducao"] - th["reducao_tempo_referencia"]) < 1e-9), est["cenarios"][0])
    eq = est["equilibrio"]
    compensa = ref["economia"] > 0
    cen_txt = "; ".join(f"-{c['reducao']:.0%} de duração: {fmt_money(money(c['custo'], ctx.dias, ctx.cfg), ctx.cfg)}/mês"
                        for c in est["cenarios"])
    cen_en = "; ".join(f"-{c['reducao']:.0%} duration: {fmt_money(money(c['custo'], ctx.dias, ctx.cfg), ctx.cfg)}/month"
                       for c in est["cenarios"])
    vm_pt = "" if vm_usd else " Sem preço de VM carregado: o cálculo considera só o DBU, então é conservador."
    vm_en = "" if vm_usd else " No VM price loaded: only DBU is counted, so this is conservative."
    travas = [t for t in [_como_codigo(tags, deployment_kind)] if t]
    if tipo == "dag":
        orq = ctx.cfg["orquestrador_externo"]["nome"] or "orquestrador externo"
        travas.append({"k": "submit_run", "msg": tx(f"Disparado pelo {orq} (SUBMIT_RUN): o Photon liga no cluster que o DAG envia.",
                                                    f"Triggered by {orq} (SUBMIT_RUN): Photon is turned on in the cluster the DAG submits.")})
    return finding(
        ctx, check_id="C16", categoria="performance", severidade="media" if compensa else "baixa", ws=ws,
        objeto_tipo=tipo, objeto_id=job_id, objeto_nome=nome,
        titulo=tx(f"Job sem Photon: {nome}" + ("" if compensa else f" (só compensa se a duração cair mais de {eq:.0%})"),
                  f"Job without Photon: {nome}" + ("" if compensa else f" (pays off only if duration drops more than {eq:.0%})")),
        resumo=tx(f"{execucoes} execuções de ~{duracao_min:.0f} min em job compute sem Photon. Com Photon o DBU/h fica "
                  f"{fator:.1f}x maior nesta cloud; só reduz o custo se a duração cair mais de {eq:.0%}. "
                  f"Hoje: {fmt_money(money(est['atual'], ctx.dias, ctx.cfg), ctx.cfg)}/mês. Cenários: {cen_txt}.{vm_pt} "
                  f"Meça com uma execução antes de decidir.",
                  f"{execucoes} runs of ~{duracao_min:.0f} min on job compute without Photon. With Photon the DBU/h is "
                  f"{fator:.1f}x higher on this cloud; cost only drops if duration falls more than {eq:.0%}. "
                  f"Today: {fmt_money(money(est['atual'], ctx.dias, ctx.cfg), ctx.cfg)}/month. Scenarios: {cen_en}.{vm_en} "
                  f"Measure one run before deciding."),
        evidencia=[ev("execucoes", execucoes), ev("duracao_media", round(duracao_min, 1), "min"),
                   ev("fator_dbu_photon", fator, "x"), ev("equilibrio_reducao", round(100 * eq), "%"),
                   ev("custo_mensal", money(est["atual"], ctx.dias, ctx.cfg), ctx.cfg["moeda"])]
        + [ev(f"custo_photon_{int(c['reducao'] * 100)}", money(c["custo"], ctx.dias, ctx.cfg), ctx.cfg["moeda"]) for c in est["cenarios"]],
        economia_usd_periodo=max(0.0, ref["economia"]), confianca="baixa", amostra=f"{execucoes} execuções",
        esforco="baixo", acao={"tipo": "ligar_photon", "params": {}} if compensa and tipo == "job" else None,
        recomendacao="ligar_photon", travas=travas, custo_base_usd=est["atual"],
        extra={"fator": fator, "equilibrio": eq, "cenarios": est["cenarios"], "fonte": fonte, "tags": tags})


class C16(Rule):
    id, categoria = "C16", "performance"
    nome = tx("Jobs sem Photon (custo × benefício)", "Jobs without Photon (cost vs. benefit)")
    sql = ["c16_photon.sql"]

    def params(self, ctx: Ctx):
        return ctx.params(regex_run_name=ctx.cfg["orquestrador_externo"]["regex_run_name"])

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C16"]
        out = []
        for r in rows["c16_photon.sql"]:
            if _f(r["duracao_media_min"]) < th["duracao_minima_min"] or int(_f(r["execucoes"])) < th["execucoes_minimas"]:
                continue
            # VM dos job clusters pelas horas de nó: sem ela, o ponto de equilíbrio sai alto demais (~60% contra ~39%).
            vm, _ = ctx.vm_usd("", r.get("worker_node_type"), _f(r.get("horas_no")), 1)
            out.append(photon_finding(ctx, ws=r["workspace_id"], job_id=r["job_id"], nome=r.get("name") or r["job_id"],
                                      dbu_usd=_f(r["custo_usd"]), vm_usd=vm, execucoes=int(_f(r["execucoes"])),
                                      duracao_min=_f(r["duracao_media_min"]), tags=_tags(r.get("tags")),
                                      deployment_kind=r.get("deployment_kind"), fonte="system_tables", tipo=r.get("tipo") or "job"))
        return out


ALL_RULES = [C01(), C02(), C03(), C07(), C10(), C14(), C16()]
