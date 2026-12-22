"""
Checks da cobertura de 26/11/2026 (Arquitetura/cobertura-otimizacao.md, seção 2.2): C41 (modo de
performance serverless), C42 (anomalia de gasto), C18 + C40 (serving sem demanda e recursos que não
escalam a zero), C43 (spot/preemptible), C44 (dimensionamento de warehouse) e C39 (propósito do
workspace). Mesmo padrão: o SQL acha, o Python decide e precifica; premissas na evidência e nos limiares.
"""

from __future__ import annotations

import re

from config import PROPOSITOS

from .checks import _como_codigo, _f, _sev, _tags
from .engine import Ctx, Rule, ev, finding, fmt_money, money, tx


def _area(ctx: Ctx, tags) -> str | None:
    return _tags(tags).get(ctx.cfg["tag_chargeback"]["chave"]) or None


# --------------------------------------------------------------------------- C41

class C41(Rule):
    """Serverless agendado em "performance optimized". A documentação diz que o standard consome menos
    DBUs, sem número fixo: a economia é uma faixa (premissa) e a recomendação é um A/B antes de mudar."""
    id, categoria = "C41", "custo"
    nome = tx("Serverless agendado em modo performance optimized", "Scheduled serverless in performance optimized mode")
    sql = ["c41_serverless_performance.sql"]

    def params(self, ctx: Ctx):
        return ctx.params(custo_minimo_usd=float(ctx.th["C41"]["custo_minimo_usd"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C41"]
        lo, mid, hi = (float(x) for x in th["economia_standard"])
        ref = float(th["referencia"])
        out = []
        for r in rows["c41_serverless_performance.sql"]:
            custo = _f(r.get("custo_usd"))
            tipo = r["tipo"]
            nome = r.get("nome") or r["objeto_id"]
            tags = _tags(r.get("tags"))
            econ = custo * ref
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            travas = []
            t = _como_codigo(tags, r.get("deployment_kind"))
            if t:
                travas.append(t)
            sla = str(tags.get(th.get("tag_sla") or "sla", "")).lower() in ("true", "sim", "yes", "1")
            if sla:
                travas.append({"k": "sla", "msg": tx(
                    "O job tem a tag de SLA da instalação: a partida mais lenta do modo standard (4 a 6 min) pode quebrar o prazo.",
                    "The job has the installation's SLA tag: the slower standard-mode startup (4 to 6 min) may break the deadline.")})
            gatilho = r.get("trigger_type") or "—"
            if str(gatilho).upper() in ("FILE_ARRIVAL", "TABLE", "TABLE_UPDATE"):
                travas.append({"k": "gatilho_evento", "msg": tx(
                    f"Gatilho por evento ({gatilho}): o dado chega e alguém pode estar esperando o resultado; os 4 a 6 min a mais de "
                    f"partida do standard podem quebrar esse prazo. Confirme com o dono antes.",
                    f"Event trigger ({gatilho}): data arrives and someone may be waiting for the result; standard's extra 4 to 6 min of "
                    f"startup may break that deadline. Check with the owner first.")})
            # Para pipeline a recomendação não se aplica do mesmo jeito (o modo é do pipeline inteiro): só passo a passo.
            acao = ({"tipo": "modo_performance_standard", "params": {"atual": "PERFORMANCE_OPTIMIZED", "novo": "STANDARD"}}
                    if tipo == "job" else None)
            obj_pt = "job" if tipo == "job" else "pipeline triggered"
            out.append(finding(
                ctx, check_id="C41", categoria="custo", severidade=_sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])),
                ws=r["workspace_id"], objeto_tipo=tipo, objeto_id=r["objeto_id"], objeto_nome=nome,
                titulo=tx(f"Serverless agendado em performance optimized: {nome}", f"Scheduled serverless in performance optimized: {nome}"),
                resumo=tx(f"O {obj_pt} {nome} ({gatilho}) roda em serverless no modo performance optimized: {int(_f(r.get('execucoes')))} "
                          f"execuções em {int(_f(r.get('dias')))} dias, {m(custo)}/mês. O modo standard consome menos DBU por execução "
                          f"em troca de uma partida mais lenta (4 a 6 min), o que serve para lote agendado sem prazo de minutos. A "
                          f"documentação não dá um número fixo: a economia é uma faixa de {lo:.0%} a {hi:.0%} ({m(custo * lo)} a "
                          f"{m(custo * hi)}/mês; ponto central {ref:.0%}, premissa). Recomendação: um A/B com uma execução em "
                          f"standard (run-now com performance_target = STANDARD) antes de mudar o job.",
                          f"The {('job' if tipo == 'job' else 'triggered pipeline')} {nome} ({gatilho}) runs on serverless in performance "
                          f"optimized mode: {int(_f(r.get('execucoes')))} runs over {int(_f(r.get('dias')))} days, {m(custo)}/month. "
                          f"Standard mode uses fewer DBUs per run in exchange for a slower start (4 to 6 min), which suits scheduled "
                          f"batch without a minutes-level deadline. The documentation gives no fixed number: savings are a range of "
                          f"{lo:.0%} to {hi:.0%} ({m(custo * lo)} to {m(custo * hi)}/month; central point {ref:.0%}, assumption). "
                          f"Recommendation: an A/B with one run in standard (run-now with performance_target = STANDARD) before "
                          f"changing the job."),
                evidencia=[ev("execucoes", int(_f(r.get("execucoes")))), ev("dias_com_execucao", int(_f(r.get("dias")))),
                           ev("trigger", gatilho), ev("modo_atual", "PERFORMANCE_OPTIMIZED"), ev("modo_proposto", "STANDARD"),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("faixa_min_mensal", money(custo * lo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("faixa_max_mensal", money(custo * hi, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("economia_referencia", round(100 * ref), "%")],
                economia_usd_periodo=econ, confianca="baixa", amostra=f"{int(_f(r.get('execucoes')))} execuções", esforco="baixo",
                acao=acao, recomendacao="serverless_standard", travas=travas, custo_base_usd=custo,
                custo_ref=f"{tipo}:{r['objeto_id']}", area=_area(ctx, tags),
                extra={"tags": tags, "tipo": tipo, "faixa": [lo, mid, hi], "deployment_kind": r.get("deployment_kind"),
                       "les_demo": str(tags.get("les_demo", "")).lower() == "true"}))
        return out


# --------------------------------------------------------------------------- C42

class C42(Rule):
    """Anomalia e pico de gasto por workspace × produto. Só alerta: não entra na cascata nem na matriz;
    mostra o custo acima da base (custo em risco) e os recursos que mais cresceram nos dias do pico."""
    id, categoria = "C42", "governanca"
    nome = tx("Anomalia e pico de gasto por workspace e produto", "Spend anomalies and spikes by workspace and product")
    sql = ["c42_anomalia_gasto.sql", "c42_recursos.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C42"]
        p = ctx.params(janela=int(th["janela"]), dias_base_min=int(th["dias_base_min"]), custo_dia_min_usd=float(th["custo_dia_min_usd"]),
                       fator=float(th["fator"]), desvios_min=float(th["desvios_min"]))
        # A base precisa de dias antes da janela: o período do check é pelo menos `periodo_dias`.
        p["dias"] = max(int(ctx.dias), int(th["periodo_dias"]))
        return p

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C42"]
        conv = (1 - float(ctx.cfg["desconto"])) * float(ctx.cfg["cambio"])
        moeda = ctx.cfg["moeda"]
        grupos: dict[tuple, list[dict]] = {}
        for r in rows["c42_anomalia_gasto.sql"]:
            grupos.setdefault((str(r["workspace_id"]), r["produto"]), []).append(r)
        drill: dict[tuple, list[dict]] = {}
        for r in rows.get("c42_recursos.sql") or []:
            drill.setdefault((str(r["workspace_id"]), r["produto"], str(r["usage_date"])), []).append(r)
        out = []
        for (ws, produto), dias in grupos.items():
            dias.sort(key=lambda r: str(r["usage_date"]))
            pior = max(dias, key=lambda r: _f(r.get("custo_dia_usd")) - _f(r.get("media_base_usd")))
            novo = pior.get("tipo") == "novo"
            media = _f(pior.get("media_base_usd"))
            acima = sum(max(0.0, _f(r.get("custo_dia_usd")) - media) for r in dias)
            pico, razao, desvios = _f(pior.get("custo_dia_usd")), _f(pior.get("razao")), _f(pior.get("desvios"))
            recursos: dict[str, dict] = {}
            for r in dias:
                for x in drill.get((ws, produto, str(r["usage_date"])), []):
                    k = str(x["recurso_id"])
                    a = recursos.setdefault(k, {"recurso_id": k, "recurso_nome": x.get("recurso_nome") or "", "crescimento": 0.0})
                    a["crescimento"] += _f(x.get("crescimento_usd")) * conv
            top = sorted(recursos.values(), key=lambda a: -a["crescimento"])[:5]
            for a in top:
                a["crescimento"] = round(a["crescimento"], 2)
            lista_rec = ", ".join(f"{a['recurso_nome'] or a['recurso_id']} (+{fmt_money(a['crescimento'], ctx.cfg)})" for a in top) or "—"
            datas = [str(r["usage_date"])[:10] for r in dias]
            sev = "alta" if acima * conv / float(ctx.cfg["cambio"]) >= th["alerta_alta_usd"] or razao >= 2 * th["fator"] else "media"
            if novo:
                titulo = tx(f"Produto novo com gasto alto: {produto} em {ctx.ws_name(ws)}", f"New product with high spend: {produto} in {ctx.ws_name(ws)}")
                corpo_pt = (f"{produto} não tinha gasto na base ({int(_f(pior.get('dias_base')))} dias) e passou a custar até "
                            f"{fmt_money(pico * conv, ctx.cfg)}/dia em {len(dias)} dia(s) da janela de {th['janela']} dias ({', '.join(datas)}).")
                corpo_en = (f"{produto} had no spend in the baseline ({int(_f(pior.get('dias_base')))} days) and now costs up to "
                            f"{fmt_money(pico * conv, ctx.cfg)}/day on {len(dias)} day(s) of the {th['janela']}-day window ({', '.join(datas)}).")
            else:
                titulo = tx(f"Pico de gasto de {razao:.1f}× em {produto}: {ctx.ws_name(ws)}", f"{razao:.1f}× spend spike in {produto}: {ctx.ws_name(ws)}")
                corpo_pt = (f"Em {', '.join(datas)}, {produto} custou até {fmt_money(pico * conv, ctx.cfg)}/dia contra uma média de "
                            f"{fmt_money(media * conv, ctx.cfg)}/dia na base ({razao:.1f}× a média, {desvios:.1f} desvios-padrão).")
                corpo_en = (f"On {', '.join(datas)}, {produto} cost up to {fmt_money(pico * conv, ctx.cfg)}/day against a baseline average of "
                            f"{fmt_money(media * conv, ctx.cfg)}/day ({razao:.1f}× the average, {desvios:.1f} standard deviations).")
            out.append(finding(
                ctx, check_id="C42", categoria="governanca", severidade=sev, ws=ws, objeto_tipo="produto",
                objeto_id=f"{ws}:{produto}", objeto_nome=produto, titulo=titulo,
                resumo=tx(f"{corpo_pt} Custo acima da base nesses dias: {fmt_money(acima * conv, ctx.cfg)} (custo em risco, não "
                          f"economia). Recursos que mais cresceram: {lista_rec}. Confirme com os donos se o aumento era esperado "
                          f"(carga nova, reprocessamento) antes de agir.",
                          f"{corpo_en} Cost above the baseline on those days: {fmt_money(acima * conv, ctx.cfg)} (cost at risk, not "
                          f"savings). Resources that grew the most: {lista_rec}. Check with the owners whether the increase was expected "
                          f"(new load, reprocessing) before acting."),
                evidencia=[ev("custo_dia_pico", round(pico * conv, 2), moeda), ev("media_base_dia", round(media * conv, 2), moeda),
                           ev("razao_media", razao or "—", "x" if razao else ""), ev("desvios_padrao", desvios or "—"),
                           ev("dias_com_pico", len(dias)), ev("custo_acima_base", round(acima * conv, 2), moeda),
                           ev("tipo_anomalia", tx("produto novo", "new product") if novo else tx("pico", "spike")),
                           ev("dias_base", int(_f(pior.get("dias_base"))))],
                economia_usd_periodo=0.0, confianca="media" if not novo else "baixa", amostra=f"{th['janela']} + {th['periodo_dias'] - th['janela']} dias",
                esforco="medio", recomendacao="anomalia_gasto", custo_ref=f"anomalia:{ws}:{produto}",
                extra={"produto": produto, "datas": datas, "recursos": top, "tipo": "novo" if novo else "pico",
                       "custo_acima_base": round(acima * conv, 2)}))
        return out


# --------------------------------------------------------------------------- C18 + C40

def _serving(rows: dict) -> tuple[dict, dict, bool, bool]:
    """Configuração e demanda por endpoint, e se cada fonte opcional respondeu."""
    faltando = {x["sql"] for x in rows.get("_faltando") or []}
    cfg_ok, uso_ok = "c18_serving_config.sql" not in faltando, "c18_serving_uso.sql" not in faltando
    conf = {(str(r["workspace_id"]), str(r["endpoint_id"])): r for r in rows.get("c18_serving_config.sql") or []}
    uso = {(str(r["workspace_id"]), str(r["endpoint_id"])): r for r in rows.get("c18_serving_uso.sql") or []}
    return conf, uso, cfg_ok, uso_ok


def premissa_ociosa(ctx: Ctx, ws: str) -> tuple[float, str]:
    """Fração ociosa assumida quando não há medida de demanda, pelo propósito do workspace (C39)."""
    prem = ctx.th["C40"]["premissa_ociosa"]
    p = ctx.proposito(ws)
    return float(prem.get(p, prem.get("desconhecido", 0.0))), p


class C18(Rule):
    """Model Serving de capacidade reservada sem demanda no período. Com o log de requisições provado
    (requisições nos últimos 90 dias), a economia é 100% do custo (apagar ou escalar a zero); sem o log,
    zero requisição não prova nada: o achado é alerta, com confiança baixa e sem valor."""
    id, categoria = "C18", "custo"
    nome = tx("Model Serving de capacidade reservada sem demanda", "Reserved-capacity Model Serving with no demand")
    sql = ["c18_serving_custo.sql", "c18_serving_config.sql", "c18_serving_uso.sql"]
    sql_opcional = ("c18_serving_config.sql", "c18_serving_uso.sql")

    def params(self, ctx: Ctx):
        return ctx.params(custo_minimo_usd=float(ctx.th["C18"]["custo_minimo_usd"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C18"]
        conf, uso, cfg_ok, uso_ok = _serving(rows)
        out = []
        for r in rows["c18_serving_custo.sql"]:
            ws, ep = str(r["workspace_id"]), str(r["endpoint_id"])
            c, u = conf.get((ws, ep)), uso.get((ws, ep)) or {}
            if c and c.get("endpoint_delete_time"):
                continue
            req = int(_f(u.get("requisicoes")))
            if req > int(th["requisicoes_max"]):
                continue
            custo = _f(r.get("custo_usd"))
            log = uso_ok and int(_f(u.get("requisicoes_90d"))) > 0
            nome = r.get("endpoint_name") or (c or {}).get("endpoint_name") or ep
            minimo = int(_f((c or {}).get("min_concurrency"))) or int(_f((c or {}).get("min_pt")))
            oferta = r.get("offering_type") or r.get("serving_type") or "—"
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            if log:
                # Teve requisição nos últimos 90 dias e nenhuma no período: uso periódico (mensal, trimestral). Apagar
                # quebraria o próximo uso; o caminho é scale-to-zero, e a confiança fica baixa até o dono confirmar.
                econ, conf_txt = custo, "baixa"
                prova_pt = (f"O log de requisições está ligado e não houve nenhuma nos últimos {ctx.dias} dias, mas a última foi em "
                            f"{str(u.get('ultima_requisicao'))[:10]}: pode ser uso periódico (mensal, trimestral). Prefira scale-to-zero a "
                            f"apagar, e confirme com o dono.")
                prova_en = (f"The request log is on and there were none in the last {ctx.dias} days, but the last one was on "
                            f"{str(u.get('ultima_requisicao'))[:10]}: it may be periodic use (monthly, quarterly). Prefer scale-to-zero over "
                            f"deleting, and check with the owner.")
            else:
                econ, conf_txt = 0.0, "baixa"
                motivo_pt = ("a conta não tem as tabelas system.serving" if not (cfg_ok and uso_ok)
                             else "o endpoint não tem nenhuma requisição registrada em 90 dias: o usage tracking pode estar desligado")
                motivo_en = ("the account has no system.serving tables" if not (cfg_ok and uso_ok)
                             else "the endpoint has no request logged in 90 days: usage tracking may be off")
                prova_pt = f"Nenhuma requisição registrada, mas {motivo_pt}. Confirme o tráfego no endpoint antes; sem isso, o achado fica sem valor."
                prova_en = f"No request logged, but {motivo_en}. Confirm the endpoint's traffic first; until then the finding has no value."
            escala = (tx(f" A escala mínima é {minimo} (min_concurrency/min_provisioned_throughput > 0): ele cobra mesmo parado.",
                         f" Minimum scale is {minimo} (min_concurrency/min_provisioned_throughput > 0): it bills even when idle.")
                      if minimo else tx("", ""))
            out.append(finding(
                ctx, check_id="C18", categoria="custo", severidade=_sev(money(custo, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])) if log else "media",
                ws=ws, objeto_tipo="serving", objeto_id=ep, objeto_nome=nome,
                titulo=tx(f"{'Serving sem demanda' if log else 'Serving sem requisição registrada'}: {nome}",
                          f"{'Serving with no demand' if log else 'Serving with no logged request'}: {nome}"),
                resumo=tx(f"Endpoint de capacidade reservada ({oferta}) com custo de {m(custo)}/mês em {int(_f(r.get('dias_com_custo')))} dias. "
                          f"{prova_pt}{escala['pt-BR']} Correção, nesta ordem: ligar scale-to-zero (custom model/feature) ou "
                          f"min_provisioned_throughput = 0 (provisioned throughput); apagar só se o dono confirmar que não usa mais. "
                          f"Pay-per-token e batch ficam fora: não cobram parado.",
                          f"Reserved-capacity endpoint ({oferta}) costing {m(custo)}/month over {int(_f(r.get('dias_com_custo')))} days. "
                          f"{prova_en}{escala['en']} Fix, in this order: enable scale-to-zero (custom model/feature) or set "
                          f"min_provisioned_throughput = 0 (provisioned throughput); delete only if the owner confirms it is no longer used. "
                          f"Pay-per-token and batch are excluded: they do not bill idle."),
                evidencia=[ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]), ev("requisicoes_periodo", req),
                           ev("requisicoes_90d", int(_f(u.get("requisicoes_90d"))) if uso_ok else "—"),
                           ev("log_requisicoes", tx("ligado", "on") if log else tx("não confirmado", "not confirmed")),
                           ev("tipo_oferta", oferta), ev("escala_minima", minimo if c else "—"),
                           ev("tipos_entidade", (c or {}).get("tipos") or "—")],
                economia_usd_periodo=econ, confianca=conf_txt, amostra=f"{ctx.dias} dias", esforco="baixo",
                recomendacao="serving_ocioso", custo_base_usd=custo, custo_ref=f"serving:{ep}",
                extra={"log_confirmado": log, "config_conhecida": bool(c), "min_concurrency": int(_f((c or {}).get("min_concurrency"))),
                       "min_pt": int(_f((c or {}).get("min_pt"))), "compute_type": (c or {}).get("compute_type"),
                       "fontes_serving": cfg_ok and uso_ok}))
        return out


class C40(Rule):
    """Recursos que não escalam a zero: warehouse com min_clusters > 1 ou classic sempre ligado, serving
    de capacidade reservada sem scale-to-zero, compute do Lakebase sempre ligado e pools com min_idle > 0.
    A economia é a fração das horas ligadas sem demanda medida; sem medida, a premissa do propósito."""
    id, categoria = "C40", "custo"
    nome = tx("Recursos que não escalam a zero", "Resources that do not scale to zero")
    sql = ["c40_sempre_ligado.sql", "c18_serving_config.sql", "c18_serving_uso.sql", "c40_demanda_warehouse.sql", "c40_pools.sql"]
    sql_opcional = ("c18_serving_config.sql", "c18_serving_uso.sql", "c40_demanda_warehouse.sql")

    def params(self, ctx: Ctx):
        th = ctx.th["C40"]
        return ctx.params(frac_horas=float(th["frac_horas"]), custo_minimo_usd=float(th["custo_minimo_usd"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C40"]
        conf, uso, cfg_ok, uso_ok = _serving(rows)
        dem_ok = "c40_demanda_warehouse.sql" not in {x["sql"] for x in rows.get("_faltando") or []}
        dem = {(str(r["workspace_id"]), str(r["warehouse_id"])): r for r in rows.get("c40_demanda_warehouse.sql") or []}
        m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
        out = []
        for r in rows["c40_sempre_ligado.sql"]:
            ws, rid, tipo = str(r["workspace_id"]), str(r["recurso_id"]), r["tipo"]
            custo, horas, frac = _f(r.get("custo_usd")), _f(r.get("horas_com_custo")), _f(r.get("frac_horas"))
            sempre = frac >= th["frac_horas"]
            prem, prop = premissa_ociosa(ctx, ws)
            medida = None  # horas com demanda medidas
            motivo_pt = motivo_en = correcao_pt = correcao_en = ""
            fator = 1.0
            acao = None
            if tipo == "warehouse":
                if not r.get("warehouse_type"):
                    continue  # sem linha em compute.warehouses: não dá para dizer se escala a zero
                mn = int(_f(r.get("min_clusters"))) or 1
                classic = (r.get("warehouse_type") or "").upper() != "SERVERLESS"
                if mn <= 1 and not (classic and sempre):
                    continue
                if dem_ok and (ws, rid) in dem:
                    medida = min(horas, _f(dem[(ws, rid)].get("horas_com_demanda")))
                elif dem_ok:
                    medida = 0.0
                if mn > 1:
                    fator = (mn - 1) / mn
                    motivo_pt = f"min_num_clusters = {mn}: enquanto ligado, mantém {mn} clusters mesmo sem fila"
                    motivo_en = f"min_num_clusters = {mn}: while running it keeps {mn} clusters even with no queue"
                    correcao_pt, correcao_en = "min_num_clusters = 1 (o autoscaling sobe sob demanda)", "min_num_clusters = 1 (autoscaling adds clusters on demand)"
                    acao = {"tipo": "min_clusters_warehouse", "params": {"atual": mn, "novo": 1}}
                else:
                    motivo_pt = f"warehouse {r.get('warehouse_type')} cobrado em {frac:.0%} das horas (auto-stop {int(_f(r.get('auto_stop_minutes')))} min)"
                    motivo_en = f"{r.get('warehouse_type')} warehouse billed in {frac:.0%} of hours (auto-stop {int(_f(r.get('auto_stop_minutes')))} min)"
                    correcao_pt, correcao_en = "auto-stop curto ou serverless (C05)", "short auto-stop or serverless (C05)"
                nome = r.get("recurso_nome") or rid
            elif tipo == "serving":
                c, u = conf.get((ws, rid)), uso.get((ws, rid)) or {}
                if c and c.get("endpoint_delete_time"):
                    continue
                minimo = int(_f((c or {}).get("min_concurrency"))) or int(_f((c or {}).get("min_pt")))
                if c and not minimo:
                    continue  # escala a zero configurada: o custo é de uso
                if not sempre:
                    continue
                if uso_ok and int(_f(u.get("requisicoes_90d"))) > 0:
                    medida = min(horas, _f(u.get("horas_com_demanda")))
                nome = r.get("recurso_nome") or (c or {}).get("endpoint_name") or rid
                sem_pt = "endpoint sem linha em system.serving.served_entities" if cfg_ok else "a conta não tem as tabelas system.serving"
                sem_en = "endpoint has no row in system.serving.served_entities" if cfg_ok else "the account has no system.serving tables"
                motivo_pt = (f"escala mínima {minimo} (min_concurrency/min_provisioned_throughput > 0)" if c else
                             f"configuração de escala desconhecida ({sem_pt}): a cobrança contínua sugere escala mínima > 0")
                motivo_en = (f"minimum scale {minimo} (min_concurrency/min_provisioned_throughput > 0)" if c else
                             f"unknown scale configuration ({sem_en}): continuous billing suggests a minimum scale > 0")
                correcao_pt = "scale_to_zero_enabled = true (custom model/feature) ou min_provisioned_throughput = 0"
                correcao_en = "scale_to_zero_enabled = true (custom model/feature) or min_provisioned_throughput = 0"
            else:
                if not (sempre or r.get("lakebase_sempre_ligado")):
                    continue
                nome = r.get("recurso_nome") or rid
                motivo_pt = ("compute com mínimo sempre ligado (COMPUTE_NODE_ALWAYS_ON_MIN)" if r.get("lakebase_sempre_ligado")
                             else f"compute cobrado em {frac:.0%} das horas")
                motivo_en = ("compute with an always-on minimum (COMPUTE_NODE_ALWAYS_ON_MIN)" if r.get("lakebase_sempre_ligado")
                             else f"compute billed in {frac:.0%} of hours")
                correcao_pt = "scale-to-zero com tempo de suspensão no endpoint (ou parar a instância fora do horário)"
                correcao_en = "scale-to-zero with a suspend timeout on the endpoint (or stop the instance off-hours)"
            if medida is not None and horas:
                ociosa, fonte = max(0.0, 1 - medida / horas), "medida"
            else:
                ociosa, fonte = prem, "premissa"
            econ = custo * fator * ociosa
            conf_txt = "media" if fonte == "medida" else "baixa"
            dem_pt = (f"{medida:.0f} de {horas:.0f} h ligadas tiveram demanda ({1 - ociosa:.0%}); o resto é custo ocioso" if fonte == "medida" else
                      f"sem medida de demanda: premissa de {ociosa:.0%} ocioso para workspace de propósito {prop}")
            dem_en = (f"{medida:.0f} of {horas:.0f} hours up had demand ({1 - ociosa:.0%}); the rest is idle cost" if fonte == "medida" else
                      f"no demand measure: {ociosa:.0%} idle assumed for a {prop} workspace")
            rotulo = {"warehouse": tx("Warehouse", "Warehouse"), "serving": tx("Serving", "Serving"), "lakebase": tx("Lakebase", "Lakebase")}[tipo]
            out.append(finding(
                ctx, check_id="C40", categoria="custo", severidade=_sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])) if econ else "baixa",
                ws=ws, objeto_tipo=tipo, objeto_id=rid, objeto_nome=nome,
                titulo=tx(f"{rotulo['pt-BR']} que não escala a zero: {nome}", f"{rotulo['en']} that does not scale to zero: {nome}"),
                resumo=tx(f"{motivo_pt}. Cobrança em {horas:.0f} de {_f(r.get('horas_periodo')):.0f} h do período ({frac:.0%}), "
                          f"{m(custo)}/mês; {dem_pt}. Economia estimada: {m(econ)}/mês com {correcao_pt}.",
                          f"{motivo_en}. Billed in {horas:.0f} of {_f(r.get('horas_periodo')):.0f} hours of the period ({frac:.0%}), "
                          f"{m(custo)}/month; {dem_en}. Estimated savings: {m(econ)}/month with {correcao_en}."),
                evidencia=[ev("horas_com_custo", round(horas), "h"), ev("fracao_horas", round(100 * frac), "%"),
                           ev("horas_com_demanda", round(medida) if medida is not None else "—", "h" if medida is not None else ""),
                           ev("fracao_ociosa", round(100 * ociosa), "%"),
                           ev("fonte_demanda", tx("medida", "measured") if fonte == "medida" else tx("premissa", "assumption")),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           *([ev("min_clusters", int(_f(r.get("min_clusters")))), ev("tamanho", r.get("warehouse_size") or "—")]
                             if tipo == "warehouse" else [])],
                economia_usd_periodo=econ, confianca=conf_txt, amostra=f"{ctx.dias} dias", esforco="trivial" if acao else "baixo",
                acao=acao, recomendacao="escala_zero", custo_base_usd=custo, custo_ref=f"{tipo}:{rid}",
                area=_area(ctx, r.get("tags")) if tipo == "warehouse" else None,
                extra={"tipo_recurso": tipo, "fonte_demanda": fonte, "fracao_ociosa": round(ociosa, 3), "fator_clusters": round(fator, 3),
                       "tags": _tags(r.get("tags")), "les_demo": str(_tags(r.get("tags")).get("les_demo", "")).lower() == "true",
                       "projeto": r.get("projeto")}))
        for r in rows.get("c40_pools.sql") or []:
            mn = int(_f(r.get("min_idle_instances")))
            nome = r.get("instance_pool_name") or r["instance_pool_id"]
            out.append(finding(
                ctx, check_id="C40", categoria="custo", severidade="baixa", ws=r["workspace_id"], objeto_tipo="pool",
                objeto_id=r["instance_pool_id"], objeto_nome=nome,
                titulo=tx(f"Pool que não chega a zero (min_idle = {mn}): {nome}", f"Pool that never reaches zero (min_idle = {mn}): {nome}"),
                resumo=tx(f"min_idle_instances = {mn} mantém {mn} VM(s) ({r.get('node_type')}) ligadas o tempo todo. A economia dessas horas "
                          f"está no C21 do mesmo pool (o mesmo custo não conta duas vezes). Correção: min_idle_instances = 0 fora do "
                          f"horário de pico.",
                          f"min_idle_instances = {mn} keeps {mn} VM(s) ({r.get('node_type')}) up all the time. The savings for those hours "
                          f"are in the same pool's C21 (the same cost does not count twice). Fix: min_idle_instances = 0 outside peak hours."),
                evidencia=[ev("min_idle", mn), ev("tipo_no", r.get("node_type") or "—"),
                           ev("auto_termination_atual", int(_f(r.get("idle_instance_autotermination_minutes"))), "min")],
                economia_usd_periodo=0.0, confianca="alta", amostra="configuração atual", esforco="baixo",
                recomendacao="escala_zero", custo_ref=f"pool:{r['instance_pool_id']}",
                extra={"tipo_recurso": "pool", "ver": "C21"}))
        return out


# --------------------------------------------------------------------------- C43

class C43(Rule):
    """Workers on-demand onde spot/preemptible serve. A economia é de VM (não de DBU): VM dos workers ×
    desconto do spot × (1 − perda por preempção). Clusters de jobs contínuos e jobs com a tag de SLA ficam
    fora (a preempção custa mais que a economia). Correção só no passo a passo; o automático fica para a Fase 2."""
    id, categoria = "C43", "custo"
    nome = tx("Workers on-demand onde spot/preemptible serve", "On-demand workers where spot/preemptible fits")
    sql = ["c43_spot.sql"]

    def params(self, ctx: Ctx):
        return ctx.params(custo_minimo_usd=float(ctx.th["C43"]["custo_minimo_usd"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C43"]
        tag_sla = ctx.th["C41"].get("tag_sla") or "sla"
        out = []
        for r in rows["c43_spot.sql"]:
            tags = _tags(r.get("tags"))
            sla = str(tags.get(tag_sla, "")).lower() in ("true", "sim", "yes", "1")
            if r.get("continuo") or (r.get("trigger_type") or "").upper() == "CONTINUOUS" or sla:
                continue
            spot = ctx.adapter.spot_sugerido(r.get("availability"))
            ids = [str(x) for x in (r.get("cluster_ids") or [])]
            n_cl = int(_f(r.get("clusters"))) or len(ids) or 1
            medido = [ctx.vm_cluster[i] for i in ids if i in ctx.vm_cluster]
            wmin, wmax = int(_f(r.get("workers_min"))), int(_f(r.get("workers_max")))
            horas, horas_w = _f(r.get("horas")), _f(r.get("horas_workers"))
            preco = ctx.adapter.preco_vm(r.get("worker_node_type") or "", ctx.cfg.get("regiao", "")) or 0.0
            if medido:
                vm_w, fonte = sum(medido) * n_cl / len(medido) * float(th["fracao_vm_workers"]), "cloud_infra_cost"
            elif preco:
                horas_workers = horas_w or horas * (wmin + wmax) / 2
                vm_w, fonte = preco * horas_workers, "preco_vm"
            else:
                vm_w, fonte = 0.0, "sem_preco"
            on_demand_w = wmax if (r.get("availability") or "").upper().startswith("ON_DEMAND") else max(0, wmax - max(0, int(_f(r.get("first_on_demand"))) - 1))
            vm_w = ctx.nuvem(vm_w)
            econ = vm_w * float(th["desconto_vm_spot"]) * (1 - float(th["perda_preempcao"]))
            nome = r.get("exemplo_cluster") if r["objeto_tipo"] == "cluster" else (r.get("job_nome") or r["objeto_id"])
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            pilotar_pt = (" Valores de GCP (PREEMPTIBLE_WITH_FALLBACK_GCP) ainda não foram exercitados numa conta real: valide no piloto."
                          if not spot["validado"] else "")
            pilotar_en = (" GCP values (PREEMPTIBLE_WITH_FALLBACK_GCP) have not been exercised on a real account yet: validate in the pilot."
                          if not spot["validado"] else "")
            vm_pt = {"cloud_infra_cost": "VM medida (cloud_infra_cost)", "preco_vm": f"VM estimada a US$ {preco:.3f}/h por worker",
                     "sem_preco": "sem preço de VM para o tipo de nó: economia sem valor até carregar a tabela preco_vm"}[fonte]
            vm_en = {"cloud_infra_cost": "measured VM (cloud_infra_cost)", "preco_vm": f"VM estimated at US$ {preco:.3f}/h per worker",
                     "sem_preco": "no VM price for the node type: savings unvalued until the preco_vm table is loaded"}[fonte]
            alvo = f"{spot['campo']}.availability = {spot['availability']}" + (f", first_on_demand = {spot['first_on_demand']}" if spot.get("first_on_demand") else "")
            trava = _como_codigo(tags, r.get("deployment_kind"))
            obj_pt = "job" if r["objeto_tipo"] == "job" else "cluster"
            out.append(finding(
                ctx, check_id="C43", categoria="custo", severidade=_sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])) if econ else "baixa",
                ws=r["workspace_id"], objeto_tipo=r["objeto_tipo"], objeto_id=r["objeto_id"], objeto_nome=nome,
                titulo=tx(f"Workers on-demand no {obj_pt} {nome}", f"On-demand workers on {obj_pt} {nome}"),
                resumo=tx(f"{n_cl} cluster(s) com {on_demand_w} worker(s) on-demand ({r.get('availability') or '—'}, {r.get('worker_node_type') or '—'}), "
                          f"{m(_f(r.get('custo_dbu_usd')))}/mês de DBU. Spot/preemptible com fallback nos workers e driver on-demand "
                          f"({alvo}) corta a VM dos workers em ~{th['desconto_vm_spot']:.0%}, descontada uma perda de {th['perda_preempcao']:.0%} por "
                          f"preempção: {m(econ)}/mês ({vm_pt}). É custo da nuvem, não de DBU. Evite em streaming e em jobs com prazo curto.{pilotar_pt}",
                          f"{n_cl} cluster(s) with {on_demand_w} on-demand worker(s) ({r.get('availability') or '—'}, {r.get('worker_node_type') or '—'}), "
                          f"{m(_f(r.get('custo_dbu_usd')))}/month of DBU. Spot/preemptible with fallback on workers and an on-demand driver "
                          f"({alvo}) cuts worker VM cost by ~{th['desconto_vm_spot']:.0%}, net of a {th['perda_preempcao']:.0%} preemption loss: "
                          f"{m(econ)}/month ({vm_en}). It is a cloud cost, not DBU. Avoid for streaming and tight-deadline jobs.{pilotar_en}"),
                evidencia=[ev("availability_atual", r.get("availability") or "—"), ev("availability_proposta", spot["availability"]),
                           ev("workers_max", wmax), ev("tipo_no", r.get("worker_node_type") or "—"), ev("clusters", n_cl),
                           ev("horas_cluster", round(horas, 1), "h"),
                           ev("custo_dbu_mensal", money(r.get("custo_dbu_usd"), ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_vm_workers_mensal", money(vm_w, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("desconto_spot", round(100 * th["desconto_vm_spot"]), "%"), ev("perda_preempcao", round(100 * th["perda_preempcao"]), "%"),
                           ev("fonte_vm", fonte), ev("validado_na_cloud", tx("sim", "yes") if spot["validado"] else tx("a validar no piloto", "to validate in the pilot"))],
                economia_usd_periodo=econ, confianca="media" if spot["validado"] and fonte != "sem_preco" else "baixa",
                amostra=f"{int(_f(r.get('cluster_dias')))} cluster-dias", esforco="baixo", recomendacao="spot_workers",
                travas=[trava] if trava else [], custo_base_usd=vm_w, custo_ref=f"vm:{r['objeto_tipo']}:{r['objeto_id']}",
                area=_area(ctx, tags),
                extra={"spot": spot, "fonte_vm": fonte, "tags": tags, "owned_by": r.get("owned_by"), "cluster_ids": ids[:10],
                       "custo_vm_workers_usd": round(vm_w, 2)}))
        return out


# --------------------------------------------------------------------------- C44

TAMANHOS = ["2X_SMALL", "X_SMALL", "SMALL", "MEDIUM", "LARGE", "X_LARGE", "2X_LARGE", "3X_LARGE", "4X_LARGE"]


class C44(Rule):
    """Warehouse super ou subdimensionado pelo query.history (completa o C05). Superdimensionado: descer um
    degrau divide o DBU/h por 2, mas a duração pode subir; o ponto central é a premissa conservadora.
    Subdimensionado: é achado de performance (fila e spill), o custo sobe; não soma economia."""
    id, categoria = "C44", "performance"
    nome = tx("Warehouse super ou subdimensionado (histórico de consultas)", "Over- or undersized warehouse (query history)")
    sql = ["c44_warehouse_dimensionamento.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C44"]
        return ctx.params(consultas_min=int(th["consultas_min"]), custo_minimo_usd=float(th["custo_minimo_usd"]),
                          frac_fila_alerta=float(th["frac_fila_alerta"]), frac_spill_alerta=float(th["frac_spill_alerta"]),
                          p95_curta_s=float(th["p95_curta_s"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C44"]
        out = []
        for r in rows["c44_warehouse_dimensionamento.sql"]:
            custo = _f(r.get("custo_usd"))
            tam = (r.get("warehouse_size") or "").upper()
            i = TAMANHOS.index(tam) if tam in TAMANHOS else -1
            super_ = r.get("diagnostico") == "superdimensionado"
            nome = r.get("warehouse_name") or r["warehouse_id"]
            fila, spill = _f(r.get("pct_com_fila")), _f(r.get("pct_com_spill"))
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            base_pt = (f"{int(_f(r.get('consultas')))} consultas de {int(_f(r.get('usuarios')))} usuários no período; p95 de duração de "
                       f"{_f(r.get('p95_duracao_s')):.1f} s, fila (> 1 s) em {fila:.1f}% e spill em {spill:.2f}% das consultas. "
                       f"Custo de {m(custo)}/mês.")
            base_en = (f"{int(_f(r.get('consultas')))} queries from {int(_f(r.get('usuarios')))} users in the period; p95 duration of "
                       f"{_f(r.get('p95_duracao_s')):.1f} s, queue (> 1 s) on {fila:.1f}% and spill on {spill:.2f}% of queries. "
                       f"Cost of {m(custo)}/month.")
            if super_:
                alvo = TAMANHOS[i - 1] if i > 0 else tam
                econ = custo * float(th["premissa_conservadora"])
                titulo = tx(f"Warehouse superdimensionado ({tam} → {alvo}): {nome}", f"Oversized warehouse ({tam} → {alvo}): {nome}")
                resumo = tx(f"{base_pt} Sem fila nem spill e consultas curtas: um degrau abaixo ({alvo}) divide o DBU/h por 2. Como a duração "
                            f"pode subir, a economia central é {th['premissa_conservadora']:.0%} ({m(econ)}/mês) e o teto "
                            f"{th['economia_degrau']:.0%} ({m(custo * th['economia_degrau'])}/mês). Teste por uma semana e compare o p95.",
                            f"{base_en} No queue, no spill and short queries: one size down ({alvo}) halves the DBU/h. Since duration may "
                            f"grow, central savings are {th['premissa_conservadora']:.0%} ({m(econ)}/month) with a ceiling of "
                            f"{th['economia_degrau']:.0%} ({m(custo * th['economia_degrau'])}/month). Test for a week and compare p95.")
                sev = _sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"]))
            else:
                alvo = None
                econ = 0.0
                por_fila = fila / 100 >= th["frac_fila_alerta"]
                acao_pt = ("subir max_num_clusters (a fila é de concorrência)" if por_fila else "") + \
                          (" e " if por_fila and spill / 100 >= th["frac_spill_alerta"] else "") + \
                          ("subir o tamanho (o spill é de memória)" if spill / 100 >= th["frac_spill_alerta"] else "")
                acao_en = ("raise max_num_clusters (the queue is concurrency)" if por_fila else "") + \
                          (" and " if por_fila and spill / 100 >= th["frac_spill_alerta"] else "") + \
                          ("raise the size (spill is memory)" if spill / 100 >= th["frac_spill_alerta"] else "")
                titulo = tx(f"Warehouse subdimensionado (fila ou spill): {nome}", f"Undersized warehouse (queue or spill): {nome}")
                resumo = tx(f"{base_pt} Recomendação: {acao_pt}. É ganho de performance: o custo sobe e o tempo cai; sem economia.",
                            f"{base_en} Recommendation: {acao_en}. It is a performance gain: cost goes up and time goes down; no savings.")
                sev = "media" if fila / 100 < 2 * th["frac_fila_alerta"] else "alta"
            out.append(finding(
                ctx, check_id="C44", categoria="custo" if super_ else "performance", severidade=sev, ws=r["workspace_id"],
                objeto_tipo="warehouse", objeto_id=r["warehouse_id"], objeto_nome=nome, titulo=titulo, resumo=resumo,
                evidencia=[ev("diagnostico", tx("superdimensionado", "oversized") if super_ else tx("subdimensionado", "undersized")),
                           ev("tamanho", tam or "—"), ev("tamanho_proposto", alvo or "—"), ev("consultas", int(_f(r.get("consultas")))),
                           ev("p95_duracao", _f(r.get("p95_duracao_s")), "s"), ev("p95_fila", _f(r.get("p95_fila_s")), "s"),
                           ev("pct_com_fila", fila, "%"), ev("pct_com_spill", spill, "%"), ev("spill_gb", _f(r.get("spill_gb")), "GB"),
                           ev("max_clusters", int(_f(r.get("max_clusters")))),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("economia_max_mensal", money(custo * th["economia_degrau"] if super_ else 0, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=econ, confianca="baixa" if super_ else "media", amostra=f"{int(_f(r.get('consultas')))} consultas",
                esforco="baixo", recomendacao="warehouse_dimensionamento", custo_base_usd=custo if super_ else None,
                custo_ref=f"warehouse:{r['warehouse_id']}", area=_area(ctx, r.get("tags")),
                extra={"diagnostico": r.get("diagnostico"), "tamanho": tam, "tamanho_proposto": alvo, "tags": _tags(r.get("tags"))}))
        return out


# --------------------------------------------------------------------------- C39

def classificar(r: dict, nome: str, th: dict, pad: dict) -> tuple[str, str]:
    """Propósito sugerido e o motivo: o nome primeiro (convenção da instalação), depois o mix de gasto."""
    for prop, chave in (("sandbox", "regex_workspace_sandbox"), ("desenvolvimento", "regex_workspace_desenvolvimento"),
                        ("producao", "regex_workspace_producao")):
        rx_ = pad.get(chave)
        if rx_ and re.search(rx_, nome or ""):
            return prop, "nome"
    dom = float(th["frac_dominante"])
    exe = int(_f(r.get("execucoes")))
    agendado = _f(r.get("execucoes_agendadas")) / exe if exe else 0.0
    if _f(r.get("frac_apps_ia")) >= dom:
        return "ia_apps", "gasto"
    if _f(r.get("frac_bi")) >= dom:
        return "bi", "gasto"
    if _f(r.get("frac_lote")) >= dom and agendado >= float(th["frac_agendado_min"]):
        return "producao", "gasto"
    if _f(r.get("frac_interativo")) >= float(th["frac_interativo_min"]):
        # Muito all-purpose não quer dizer dev: produção rodando em all-purpose (jobs agendados, streams) é comum. Com
        # parte relevante de execuções agendadas, fica "misto" até o admin confirmar (senão herda as premissas de dev).
        if exe and agendado >= float(th.get("frac_agendado_misto", 0.2)):
            return "misto", "gasto"
        return ("sandbox" if int(_f(r.get("usuarios"))) >= int(th["usuarios_sandbox_min"]) else "desenvolvimento"), "gasto"
    return "misto", "gasto"


class C39(Rule):
    """Propósito do workspace como configuração, não achado: sugerido pelo nome, pelo mix de gasto, pelas
    execuções agendadas × manuais e pelas pessoas, confirmado ou trocado pelo admin (propositos.<id>). Roda
    antes dos outros checks: calibra o limite do C03, a premissa do C40 e a severidade (rules/thresholds.yaml)."""
    id, categoria = "C39", "configuracao"
    nome = tx("Propósito do workspace (produção, dev, sandbox, BI, IA/Apps)", "Workspace purpose (production, dev, sandbox, BI, AI/Apps)")
    sql = ["c39_proposito.sql"]
    informativo = True
    antes = True

    def evaluate(self, ctx: Ctx, rows):
        th, pad = ctx.th["C39"], ctx.cfg.get("padroes") or {}
        admin = {str(k): v for k, v in (ctx.cfg.get("propositos") or {}).items() if v in PROPOSITOS}
        out: dict[str, dict] = {}
        for r in rows["c39_proposito.sql"]:
            ws = str(r["workspace_id"])
            sug, motivo = classificar(r, r.get("workspace_name") or ctx.ws_name(ws), th, pad)
            out[ws] = {"proposito": admin.get(ws, sug), "sugerido": sug, "motivo": motivo, "fonte": "admin" if ws in admin else "inferido",
                       "perfil": {k: r.get(k) for k in ("frac_lote", "frac_interativo", "frac_bi", "frac_apps_ia", "usuarios",
                                                        "execucoes_agendadas", "execucoes", "custo_usd")}}
        for ws in ctx.workspaces:
            if ws not in out:
                sug, motivo = classificar({}, ctx.ws_name(ws), th, pad)
                sug = sug if motivo == "nome" else "misto"
                out[ws] = {"proposito": admin.get(ws, sug), "sugerido": sug, "motivo": "nome" if motivo == "nome" else "sem_gasto",
                           "fonte": "admin" if ws in admin else "inferido", "perfil": {}}
        ctx.propositos = {**ctx.propositos, **out}
        return []


RULES_COBERTURA = [C39(), C41(), C42(), C18(), C40(), C43(), C44()]
