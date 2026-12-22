"""
Checks do marco 2: C04, C05, C06, C09, C12, C15, C19 (detecção), C21, C24. O C22 sai do C07
(mesma análise de tabelas). Premissas de estimativa ficam nos limiares e na evidência.
"""

from __future__ import annotations

import time

from .checks import _como_codigo, _f, _sev, _tags, simula_frequencia
from .engine import Ctx, Rule, ev, finding, fmt_money, money, rx, tx

_agora = time.time  # relógio do orçamento do C09 (trocado nos testes)


class C04(Rule):
    id, categoria = "C04", "custo"
    nome = tx("Clusters com CPU baixa (rightsizing)", "Low-CPU clusters (rightsizing)")
    sql = ["c04_cpu_baixa.sql", "c04_memoria.sql"]
    sql_opcional = ("c04_memoria.sql",)

    def params(self, ctx: Ctx):
        th = ctx.th["C04"]
        return ctx.params(cpu_p95_max=int(th["cpu_p95_max"]), amostras_min=int(th["amostras_min"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C04"]
        mem = {(str(m["workspace_id"]), str(m["cluster_id"])): m for m in rows.get("c04_memoria.sql") or []}
        out = []
        for r in rows["c04_cpu_baixa.sql"]:
            m = mem.get((str(r["workspace_id"]), str(r["cluster_id"]))) or {}
            mem_p95, swap = r.get("mem_p95"), m.get("swap_media")
            # Memória cheia ou swap: a CPU baixa não é folga (o gargalo é memória, comum em streaming com estado).
            if (mem_p95 is not None and _f(mem_p95) > th.get("mem_p95_max", 70)) or (swap is not None and _f(swap) > th.get("swap_max", 0)):
                continue
            p95, custo = _f(r["cpu_p95"]), _f(r.get("custo_usd"))
            red = min(th["reducao_max"], max(0.0, 1 - max(p95, 10) / th["alvo_p95"]))
            econ = custo * red
            nome = r.get("cluster_name") or r["cluster_id"]
            out.append(finding(
                ctx, check_id="C04", categoria="custo", severidade=_sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])),
                ws=r["workspace_id"], objeto_tipo="cluster", objeto_id=r["cluster_id"], objeto_nome=nome,
                titulo=tx(f"CPU p95 de {p95:.0f}% em {nome}", f"CPU p95 of {p95:.0f}% on {nome}"),
                resumo=tx(f"Em {int(_f(r['dias']))} dias, a CPU média foi {_f(r['cpu_media']):.0f}% e a p95 {p95:.0f}%. Dá para reduzir "
                          f"nós ou o tipo de nó em ~{red:.0%} mantendo a p95 perto de {th['alvo_p95']}%. Em streaming, teste a latência.",
                          f"Over {int(_f(r['dias']))} days, average CPU was {_f(r['cpu_media']):.0f}% and p95 {p95:.0f}%. Nodes or node "
                          f"type can shrink ~{red:.0%} while keeping p95 near {th['alvo_p95']}%. For streaming, test latency."),
                evidencia=[ev("cpu_media", _f(r["cpu_media"]), "%"), ev("cpu_p95", p95, "%"), ev("mem_media", _f(r.get("mem_media")), "%"),
                           ev("mem_p95", round(_f(mem_p95), 1) if mem_p95 is not None else "—", "%"),
                           ev("swap_medio", round(_f(swap), 2) if swap is not None else "—", "%"),
                           ev("tipo_no", r.get("worker_node_type") or "—"), ev("reducao_estimada", round(100 * red), "%"),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=econ, confianca="baixa" if mem_p95 is None else "media",
                amostra=f"{int(_f(r['amostras']))} amostras", esforco="medio",
                recomendacao="rightsizing", custo_base_usd=custo, custo_ref=f"cluster:{r['cluster_id']}",
                extra={"tags": _tags(r.get("tags"))}))
        return out


class C05(Rule):
    id, categoria = "C05", "custo"
    nome = tx("Warehouses com auto-stop alto ou classic", "Warehouses with high auto-stop or classic")
    sql = ["c05_warehouses.sql", "c05_ociosidade.sql"]
    sql_opcional = ("c05_ociosidade.sql",)

    def params(self, ctx: Ctx):
        return ctx.params(auto_stop_max=int(ctx.th["C05"]["auto_stop_max"]))

    def evaluate(self, ctx: Ctx, rows):
        """Auto-stop: economia pela espera ociosa medida no histórico de consultas (sem medida, sem valor). Classic para
        serverless: só informativo, porque o DBU serverless custa mais (a economia vem de parar mais rápido, e isso
        depende do padrão de uso); o texto mostra os preços do tier."""
        th = ctx.th["C05"]
        ocio = {(str(o["workspace_id"]), str(o["warehouse_id"])): o for o in rows.get("c05_ociosidade.sql") or []}
        p_sls = ctx.preco("SERVERLESS_SQL", 0.70)
        p_pro, p_cls = ctx.preco("SQL_PRO", 0.55), ctx.preco("SQL_COMPUTE", 0.22)
        out = []
        for r in rows["c05_warehouses.sql"]:
            custo, at = _f(r.get("custo_usd")), int(_f(r.get("auto_stop_minutes")))
            classic = r.get("warehouse_type") != "SERVERLESS"
            alto = at == 0 or at > th["auto_stop_max"]
            o = ocio.get((str(r["workspace_id"]), str(r["warehouse_id"]))) or {}
            poupado, ligado = _f(o.get("minutos_poupados")), _f(o.get("minutos_ligado_est"))
            medido = alto and ligado > 0
            frac = min(1.0, poupado / ligado) if medido else 0.0
            econ = custo * frac
            nome = r.get("warehouse_name") or r["warehouse_id"]
            at_txt = tx("auto-stop desligado" if at == 0 else f"auto-stop de {at} min", "auto-stop off" if at == 0 else f"auto-stop of {at} min")
            motivo = tx((at_txt["pt-BR"] if alto else "") + (" e " if alto and classic else "") + ("classic" if classic else ""),
                        (at_txt["en"] if alto else "") + (" and " if alto and classic else "") + ("classic" if classic else ""))
            espera = tx(f" Pelo histórico de consultas, a espera ociosa até o auto-stop é {frac:.0%} do tempo ligado; com "
                        f"{th['auto_stop_max']} min, {poupado / 60:.0f} h a menos no período." if medido else
                        (" Sem histórico de consultas para medir a espera ociosa: economia sem valor até medir." if alto else ""),
                        f" From query history, idle wait until auto-stop is {frac:.0%} of uptime; with {th['auto_stop_max']} min, "
                        f"{poupado / 60:.0f} h fewer in the period." if medido else
                        (" No query history to measure idle wait: savings unvalued until measured." if alto else ""))
            sls = tx(f" Para serverless: o DBU custa {p_sls:.2f} contra {p_pro:.2f} no Pro e {p_cls:.2f} no classic (lista); o ganho vem "
                     f"de ligar em segundos e parar em 5 min, e só compensa com uso esparso. Meça antes." if classic else "",
                     f" For serverless: the DBU costs {p_sls:.2f} vs {p_pro:.2f} on Pro and {p_cls:.2f} on classic (list); the gain comes "
                     f"from starting in seconds and stopping in 5 min, and only pays off with sparse use. Measure first." if classic else "")
            out.append(finding(
                ctx, check_id="C05", categoria="custo", severidade="media" if econ else "baixa", ws=r["workspace_id"],
                objeto_tipo="warehouse", objeto_id=r["warehouse_id"], objeto_nome=nome,
                titulo=tx(f"Warehouse {nome}: {motivo['pt-BR']}", f"Warehouse {nome}: {motivo['en']}"),
                resumo=tx(f"{at_txt['pt-BR'].capitalize()}{' em warehouse ' + str(r.get('warehouse_type')) if classic else ''}." + espera["pt-BR"] + sls["pt-BR"],
                          f"{at_txt['en'].capitalize()}{' on a ' + str(r.get('warehouse_type')) + ' warehouse' if classic else ''}." + espera["en"] + sls["en"]),
                evidencia=[ev("auto_stop_atual", at or "—", "min"), ev("auto_stop_proposto", th["auto_stop_max"], "min"),
                           ev("tipo_warehouse", r.get("warehouse_type")), ev("tamanho", r.get("warehouse_size")),
                           ev("espera_ociosa", round(100 * frac) if medido else "—", "%"),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=econ, confianca="media" if medido else "baixa", amostra=f"{int(_f(o.get('consultas')))} consultas",
                esforco="trivial",
                acao={"tipo": "auto_stop_warehouse", "params": {"minutos": th["auto_stop_max"], "atual": at}} if alto else None,
                recomendacao="auto_stop_warehouse", custo_base_usd=custo, custo_ref=f"warehouse:{r['warehouse_id']}",
                extra={"tags": _tags(r.get("tags")), "les_demo": str(_tags(r.get("tags")).get("les_demo", "")).lower() == "true"}))
        return out


class C06(Rule):
    id, categoria = "C06", "custo"
    nome = tx("Custo do near real time (frequência)", "Cost of near real time (frequency)")
    sql = ["c06_frequencia.sql"]

    # Cadências simuladas, da mais frequente para a menos: a economia usa a primeira que fica abaixo
    # da frequência atual e reduz o custo (com a partida por execução, 29 → 24 por dia não reduz).
    CADENCIAS = ((30, 48), (60, 24), (120, 12))

    def params(self, ctx: Ctx):
        th = ctx.th["C06"]
        return ctx.params(execucoes_min=int(th["execucoes_min"]), execucoes_min_caro=int(th["execucoes_min_caro"]),
                          custo_minimo_usd=float(th["custo_minimo_usd"]))

    def evaluate(self, ctx: Ctx, rows):
        fator = ctx.th["C07"]["fator_partida"]
        razao = ctx.razao_jobs_ap()
        out = []
        for r in rows["c06_frequencia.sql"]:
            direto, ap = _f(r["custo_direto_usd"]), _f(r["custo_ap_usd"])
            # Cascata: a parte em all-purpose já é do C02; a frequência atua sobre o que sobra.
            base = direto + ap * razao
            por_dia = _f(r["execucoes_dia"])
            # Contínuo só pelo gatilho: um lote diário longo (20 h+) não é near real time de 288 execuções/dia.
            cont = r.get("trigger_type") == "CONTINUOUS"
            efetivo = max(por_dia, 288.0) if cont else por_dia
            if base <= 0:
                continue
            sim = {m: simula_frequencia(base / ctx.dias, efetivo, n, fator) * ctx.dias for m, n in self.CADENCIAS}
            alvo = next((m for m, n in self.CADENCIAS if n < efetivo and base - sim[m] > 0), None)
            econ = max(0.0, base - sim[alvo]) if alvo else 0.0
            media = not cont and por_dia < ctx.th["C06"]["execucoes_min"]
            nome = r.get("name") or r["job_id"]
            intervalo = round(1440 / por_dia) if por_dia else 0
            freq = tx("contínuo (24/7)" if cont else f"{por_dia:.0f} execuções/dia", "continuous (24/7)" if cont else f"{por_dia:.0f} runs/day")
            titulo = (tx(f"Job caro a cada ~{intervalo} min: {nome}", f"Costly job every ~{intervalo} min: {nome}") if media
                      else tx(f"Job {freq['pt-BR']}: {nome}", f"Job {freq['en']}: {nome}"))
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            alvo_pt = (f" A economia considera a cadência de {alvo} min, a primeira que reduz o custo." if alvo and alvo != 30 else
                       "" if alvo else " Nenhuma das cadências simuladas reduz o custo com a partida por execução.")
            alvo_en = (f" Savings use the {alvo}-min cadence, the first one that lowers cost." if alvo and alvo != 30 else
                       "" if alvo else " None of the simulated cadences lowers cost once startup per run is counted.")
            perf_pt = (" Se a cadência for requisito, as alavancas são de performance: SDP incremental (C19), Photon (C16) e "
                       "liquid clustering nas tabelas lidas (C25).") if media else ""
            perf_en = (" If the cadence is a requirement, the levers are performance ones: incremental SDP (C19), Photon (C16) and "
                       "liquid clustering on the tables it reads (C25).") if media else ""
            trava = _como_codigo({}, r.get("deployment_kind"))
            out.append(finding(
                ctx, check_id="C06", categoria="custo", severidade=_sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])),
                ws=r["workspace_id"], objeto_tipo="job", objeto_id=r["job_id"], objeto_nome=nome, titulo=titulo,
                resumo=tx(f"Custo do job (já descontada a migração do C02): {m(base)}/mês com {freq['pt-BR']}. A cada 30 min: ~{m(sim[30])}; "
                          f"a cada 60 min: ~{m(sim[60])}; a cada 120 min: ~{m(sim[120])} (estimativa com partida por execução)."
                          f"{alvo_pt} A frequência é decisão de negócio.{perf_pt}",
                          f"Job cost (net of the C02 migration): {m(base)}/month at {freq['en']}. Every 30 min: ~{m(sim[30])}; "
                          f"every 60 min: ~{m(sim[60])}; every 120 min: ~{m(sim[120])} (estimate including startup per run)."
                          f"{alvo_en} Frequency is a business decision.{perf_en}"),
                evidencia=[ev("execucoes_dia", por_dia), ev("horas_dia", _f(r["horas_dia"]), "h"),
                           ev("custo_mensal", money(base, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_mensal_30min", money(sim[30], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_mensal_60min", money(sim[60], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_mensal_120min", money(sim[120], ctx.dias, ctx.cfg), ctx.cfg["moeda"])],
                economia_usd_periodo=econ, confianca="media", amostra=f"{ctx.dias} dias", esforco="medio",
                recomendacao="reduzir_frequencia", travas=[trava] if trava else [], custo_base_usd=base, custo_ref=f"job:{r['job_id']}",
                extra={"cadencia_alvo_min": alvo, "media_frequencia": media}))
        return out


class C09(Rule):
    """Data Classification por catálogo. A classificação reaproveita o resultado quando a tabela é
    recriada com o mesmo nome e as mesmas colunas; o custo vem de nomes novos (safras) e de colunas
    que mudam. Por isso a alavanca é o escopo (excluded_schemas), não a forma de recriar."""
    id, categoria = "C09", "custo"
    nome = tx("Data Classification por catálogo", "Data Classification by catalog")
    # Passo 1 (billing) decide onde o audit precisa ser lido; passo 2 dá o nome dos catálogos; passo 3 conta as criações.
    sql = ["c09_dc_custo.sql", "c09_dc_nomes.sql", "c09_data_classification.sql"]

    def params(self, ctx: Ctx):
        pad = ctx.cfg["padroes"]
        return ctx.params(regex_sandbox=rx(pad.get("regex_sandbox")), regex_safra=rx(pad.get("regex_safra")))

    def run(self, runner, ctx: Ctx):
        """Passo 1 barato no billing; sem custo, o audit nem é lido. Passo 2: nomes dos catálogos com custo pelo getCatalog
        numa janela curta. Passo 3: criações só nos workspaces e catálogos com custo, numa janela própria, em lotes com tempo
        limite e um orçamento total. O que falhar ou não couber vira achado só com o custo do billing (parcial, confiança
        baixa), sem derrubar o check nem a análise."""
        import re as _re
        from .engine import render
        th = ctx.th["C09"]
        p = self.params(ctx)
        limite = int(th["timeout_lote_s"])
        custo = [r for r in runner.sql(render("c09_dc_custo.sql", ctx.cfg, ctx.origem), ctx.params(), timeout_s=limite)
                 if _f(r.get("custo_usd")) >= th["custo_minimo_usd"]]
        rows: dict[str, list[dict]] = {"c09_dc_custo.sql": custo, "c09_dc_nomes.sql": [], "c09_data_classification.sql": [],
                                       "c09_catalogos": []}
        if not custo:
            return self.evaluate(ctx, rows), rows
        t0, orcamento = _agora(), float(th["orcamento_s"])
        falta = rows.setdefault("_faltando", [])
        ids = sorted({str(r["catalog_id"]) for r in custo if r.get("catalog_id")})
        nomes: dict[str, str] = {}
        try:
            rows["c09_dc_nomes.sql"] = runner.sql(render("c09_dc_nomes.sql", ctx.cfg, ctx.origem),
                                                  {"catalog_ids": ",".join(ids), "dias_nomes": min(int(th["dias_nomes_catalogo"]), ctx.dias)},
                                                  timeout_s=limite)
            nomes = {str(r["catalog_id"]): r["catalogo"] for r in rows["c09_dc_nomes.sql"] if r.get("catalogo")}
        except Exception as e:  # noqa: BLE001 - sem nomes, os catálogos saem pelo id e sem as criações
            falta.append({"sql": "c09_dc_nomes.sql", "erro": getattr(e, "message", str(e))[:160]})
        por_ws: dict[str, list[dict]] = {}
        for r in custo:
            if nomes.get(str(r.get("catalog_id") or "")):
                por_ws.setdefault(str(r["workspace_id"]), []).append(r)
        ordem = sorted(por_ws, key=lambda w: -sum(_f(r["custo_usd"]) for r in por_ws[w]))   # mais caros primeiro
        tam = max(int(th["lote_workspaces"]), 1)
        lotes = [ordem[i:i + tam] for i in range(0, len(ordem), tam)]
        stats: dict[tuple[str, str], dict] = {}
        ws_ok: set[str] = set()
        for n, lote in enumerate(lotes, 1):
            rotulo = f"c09_data_classification.sql (lote {n}/{len(lotes)}, {len(lote)} workspaces)"
            restante = orcamento - (_agora() - t0)
            if restante < 15:
                falta.append({"sql": rotulo, "erro": f"orçamento de {int(orcamento)} s do check esgotado"})
                continue
            cats = sorted({nomes[str(r["catalog_id"])] for w in lote for r in por_ws[w]})
            try:
                res = runner.sql(render("c09_data_classification.sql", ctx.cfg, ctx.origem),
                                 {**p, "workspaces": ",".join(lote), "catalogos": ",".join(cats),
                                  "dias_criacoes": min(int(th["dias_criacoes"]), ctx.dias)},
                                 timeout_s=int(min(limite, restante)))
            except Exception as e:  # noqa: BLE001 - lote sem audit: fica o custo do billing
                falta.append({"sql": rotulo, "erro": getattr(e, "message", str(e))[:160]})
                continue
            rows["c09_data_classification.sql"] += res
            stats.update({(str(r["workspace_id"]), str(r["catalogo"])): r for r in res})
            ws_ok |= set(lote)
        sandbox = _re.compile(pad) if (pad := ctx.cfg["padroes"].get("regex_sandbox")) else None
        for r in custo:
            ws, cid = str(r["workspace_id"]), str(r.get("catalog_id") or "")
            cat = nomes.get(cid)
            base = {"workspace_id": ws, "catalog_id": cid, "catalogo": cat, "custo_usd": r["custo_usd"], "dias": r.get("dias"),
                    "catalogo_sandbox": bool(cat and sandbox and sandbox.search(cat))}
            if cat and ws in ws_ok:
                s = stats.get((ws, cat)) or {}
                base.update({k: s.get(k) for k in ("criacoes", "nomes_distintos", "nomes_safra", "exclusoes", "schemas_safra")})
            else:
                base["_sem_audit"] = True
            rows["c09_catalogos"].append(base)
        if not falta:
            rows.pop("_faltando")
        return self.evaluate(ctx, rows), rows

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C09"]
        out = []
        for r in rows["c09_catalogos"]:
            custo = _f(r["custo_usd"])
            if custo < th["custo_minimo_usd"]:
                continue
            ws, cid, cat = str(r["workspace_id"]), r.get("catalog_id") or "", r.get("catalogo") or ""
            criacoes, nomes, safra = int(_f(r.get("criacoes"))), int(_f(r.get("nomes_distintos"))), int(_f(r.get("nomes_safra")))
            exclusoes = int(_f(r.get("exclusoes")))
            frac_safra = safra / nomes if nomes else 0.0
            por_nome = criacoes / nomes if nomes else 0.0
            sandbox = bool(r.get("catalogo_sandbox"))
            safras = frac_safra >= th["fracao_safra_alta"]
            recria = por_nome >= th["recriacoes_por_nome"]
            sem_audit = bool(r.get("_sem_audit"))
            if sem_audit:
                econ, conf = 0.0, "baixa"
            elif sandbox:
                econ, conf = custo, "media"
            elif safras:
                econ, conf = custo * frac_safra, "baixa"
            else:
                econ, conf = 0.0, "media"
            mes = fmt_money(money(custo, ctx.dias, ctx.cfg), ctx.cfg)
            nome, nome_en = cat or "não identificado", cat or "unidentified"
            schemas = [s for s in (r.get("schemas_safra") or []) if s]
            if sem_audit:
                nome, nome_en = cat or cid or "não identificado", cat or cid or "unidentified"
                acao_pt = ("Análise parcial: os eventos do Unity Catalog deste catálogo não foram lidos (tempo limite, orçamento "
                           "do check ou nome do catálogo não encontrado no audit), então o custo vem só do billing e não há sinal de sandbox, safras nem recriação. Rode a "
                           "análise só deste workspace para completar.")
                acao_en = ("Partial analysis: this catalog's Unity Catalog events were not read (timeout, the check's time "
                           "budget or the catalog name was not found in the audit), so the cost comes from billing only, without sandbox, snapshot or recreation signals. Run the "
                           "analysis for this workspace alone to complete it.")
            elif sandbox:
                acao_pt = ("O catálogo casa com o padrão de sandbox da instalação: exclua os schemas de exploração do escopo da "
                           "classificação (excluded_schemas). Premissa: o custo do catálogo some ao tirá-lo do escopo; o dos "
                           "catálogos curados se mantém.")
                acao_en = ("The catalog matches the installation's sandbox pattern: exclude its exploration schemas from the "
                           "classification scope (excluded_schemas). Assumption: the catalog's cost goes away once it is out of "
                           "scope; curated catalogs keep theirs.")
            elif safras:
                acao_pt = (f"{frac_safra:.0%} dos nomes criados têm data no nome (safras): cada safra é uma tabela nova para a "
                           f"classificação. Troque as safras por uma tabela com coluna de data ou exclua esses schemas"
                           + (f" ({', '.join(schemas[:3])})" if schemas else "") + f" do escopo. Premissa: {frac_safra:.0%} do custo "
                           f"vem das safras (o billing só atribui custo por catálogo).")
                acao_en = (f"{frac_safra:.0%} of the created names carry a date (snapshot tables): each one is a new table to "
                           f"classify. Replace them with one table and a date column, or exclude those schemas"
                           + (f" ({', '.join(schemas[:3])})" if schemas else "") + f" from scope. Assumption: {frac_safra:.0%} of the "
                           f"cost comes from them (billing only attributes cost per catalog).")
            else:
                acao_pt = ("Sem sinal de sandbox nem de safras: o custo é da classificação do catálogo curado. Revise o escopo se o "
                           "catálogo não tiver dado sensível.")
                acao_en = ("No sandbox or snapshot-table signal: the cost is the classification of a curated catalog. Review the "
                           "scope if the catalog holds no sensitive data.")
            recria_pt = (f" Há {por_nome:.1f} criações por nome: recriar com o mesmo nome e as mesmas colunas (inclusive CREATE OR "
                         f"REPLACE) normalmente reaproveita a classificação; se o custo seguir alto, confira se as colunas mudam a cada "
                         f"recriação.") if recria else ""
            recria_en = (f" There are {por_nome:.1f} creations per name: recreating with the same name and columns (CREATE OR "
                         f"REPLACE included) normally reuses the classification; if the cost stays high, check whether the columns "
                         f"change on each recreation.") if recria else ""
            if sem_audit:
                resumo = tx(f"Custo de Data Classification no catálogo {nome} pelo billing. {acao_pt}",
                            f"Data Classification cost on catalog {nome_en} from billing. {acao_en}")
            else:
                resumo = tx(f"No período: {criacoes} tabelas criadas ({nomes} nomes distintos, {safra} com data no nome) e {exclusoes} "
                            f"excluídas no catálogo {nome}. {acao_pt}{recria_pt}",
                            f"In the period: {criacoes} tables created ({nomes} distinct names, {safra} with a date in the name) and "
                            f"{exclusoes} dropped on catalog {nome_en}. {acao_en}{recria_en}")
            evidencia = [ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]), ev("criacoes", criacoes),
                         ev("nomes_distintos", nomes), ev("nomes_safra", safra), ev("fracao_safra", round(100 * frac_safra), "%"),
                         ev("criacoes_por_nome", round(por_nome, 1)), ev("exclusoes", exclusoes),
                         ev("catalogo_sandbox", tx("sim", "yes") if sandbox else tx("não", "no"))]
            if sem_audit:
                evidencia.append(ev("analise_parcial", tx("sim: sem eventos do Unity Catalog", "yes: no Unity Catalog events")))
            out.append(finding(
                ctx, check_id="C09", categoria="custo",
                severidade="media" if sem_audit else "alta" if sandbox or safras else "media" if recria else "baixa",
                ws=ws, objeto_tipo="catalogo", objeto_id=cid or cat or ws, objeto_nome=cat or cid or ctx.ws_name(ws),
                titulo=tx(f"Data Classification custa {mes}/mês no catálogo {nome}", f"Data Classification costs {mes}/month on catalog {nome_en}"),
                resumo=resumo, evidencia=evidencia,
                economia_usd_periodo=econ, confianca=conf, amostra=f"{int(_f(r['dias']))} dias", esforco="medio",
                recomendacao="data_classification_escopo", custo_base_usd=custo, custo_ref=f"dc:{ws}:{cid or cat}",
                extra={"catalogo": cat, "catalog_id": cid, "sandbox": sandbox, "safras": safras, "recriacao": recria,
                       "schemas_safra": schemas, "fracao_safra": round(frac_safra, 3), "parcial": sem_audit}))
        return out


class C12(Rule):
    id, categoria = "C12", "performance"
    nome = tx("Tabelas sem Predictive Optimization", "Tables without Predictive Optimization")
    sql = ["c12_po_externas.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C12"]
        return {"gb_minimo": float(th["gb_minimo"]), "limite": int(th.get("limite", 50))}

    def evaluate(self, ctx: Ctx, rows):
        hub = next((w for w, m in ctx.workspaces.items() if (m or {}).get("hub")), next(iter(ctx.workspaces), ""))
        out = []
        for r in rows["c12_po_externas.sql"]:
            schema = f"{r['catalog_name']}.{r['schema_name']}"
            n = int(_f(r["tabelas"]))
            if r["tipo"] == "managed_sem_po":
                out.append(finding(
                    ctx, check_id="C12", categoria="performance", severidade="media", ws=hub, objeto_tipo="schema", objeto_id=schema,
                    objeto_nome=schema,
                    titulo=tx(f"Schema sem Predictive Optimization: {schema}", f"Schema without Predictive Optimization: {schema}"),
                    resumo=tx(f"{n} tabela(s) managed ({_f(r.get('gb')):.0f} GB) sem nenhuma compactação, VACUUM ou estatística automática "
                              f"em 30 dias. Ligar a otimização preditiva no schema resolve sem código.",
                              f"{n} managed table(s) ({_f(r.get('gb')):.0f} GB) without any automatic compaction, VACUUM or statistics in "
                              f"30 days. Turning on predictive optimization on the schema fixes it without code."),
                    evidencia=[ev("tabelas", n), ev("gb_ativos", _f(r.get("gb")), "GB")], confianca="media", amostra="30 dias",
                    esforco="trivial", acao={"tipo": "predictive_optimization", "params": {"schema": schema}},
                    recomendacao="predictive_optimization", custo_ref=f"schema:{schema}"))
            else:
                out.append(finding(
                    ctx, check_id="C12", categoria="performance", severidade="baixa", ws=hub, objeto_tipo="schema", objeto_id=f"{schema}#externas",
                    objeto_nome=schema,
                    titulo=tx(f"{n} tabela(s) externa(s) sem otimização automática: {schema}", f"{n} external table(s) without automatic optimization: {schema}"),
                    resumo=tx("Tabelas externas não recebem Predictive Optimization. Converta para managed com ALTER TABLE … SET MANAGED "
                              "(DBR 17.3 LTS+ ou serverless; reinicia os streams que leem ou escrevem a tabela) e ligue a otimização "
                              "preditiva no schema; até lá, agende OPTIMIZE e VACUUM.",
                              "External tables do not get Predictive Optimization. Convert to managed with ALTER TABLE … SET MANAGED "
                              "(DBR 17.3 LTS+ or serverless; streams reading or writing the table must restart) and turn on predictive "
                              "optimization on the schema; until then, schedule OPTIMIZE and VACUUM."),
                    evidencia=[ev("tabelas", n)], confianca="alta", amostra="information_schema", esforco="medio",
                    recomendacao="tabelas_externas", custo_ref=f"schema:{schema}#ext", extra={"schema": schema}))
        return out


class C15(Rule):
    id, categoria = "C15", "engenharia"
    nome = tx("Execuções externas (SUBMIT_RUN)", "External runs (SUBMIT_RUN)")
    sql = ["c15_submit_run.sql"]

    def params(self, ctx: Ctx):
        return ctx.params(regex_run_name=ctx.cfg["orquestrador_externo"]["regex_run_name"])

    def evaluate(self, ctx: Ctx, rows):
        """Inventário por DAG com o custo (o maior pote de jobs quando a produção é orquestrada de fora) e, como no C14,
        as falhas: DAG sem nenhum sucesso consome o custo inteiro sem entregar dado; com falhas, o custo das execuções
        que falharam (metade, porque parte delas é reexecução necessária). A correção é no DAG: sem ação automática."""
        orq = ctx.cfg["orquestrador_externo"]["nome"] or "orquestrador externo"
        th14 = ctx.th["C14"]
        out = []
        for r in rows["c15_submit_run.sql"]:
            n = int(_f(r["execucoes"]))
            if n < ctx.th["C15"]["execucoes_minimas"]:
                continue
            cls = r.get("clusters") or []
            custo, falhas, sucessos = _f(r.get("custo_usd")), int(_f(r.get("falhas"))), int(_f(r.get("sucessos")))
            custo_falhas = _f(r.get("custo_falhas_usd"))
            pct = round(100 * sucessos / n) if n else 0
            nome = r["dag"]
            if sucessos == 0 and falhas and n >= th14["execucoes_minimas"]:
                economia, sev, conf = custo, "alta", "alta"
                titulo = tx(f"DAG do {orq} com 100% de falha: {nome}", f"{orq} DAG failing 100%: {nome}")
                falha_txt = tx(f" Nenhuma das {n} execuções teve sucesso: o custo inteiro não entrega dado.",
                               f" None of the {n} runs succeeded: the whole cost delivers no data.")
            elif falhas and pct < th14["pct_sucesso_nivel2"]:
                economia, sev, conf = custo_falhas * 0.5, "media", "media"
                titulo = tx(f"DAG do {orq} com {pct}% de sucesso: {nome}", f"{orq} DAG with {pct}% success: {nome}")
                falha_txt = tx(f" {falhas} de {n} execuções falharam ({fmt_money(money(custo_falhas, ctx.dias, ctx.cfg), ctx.cfg)}/mês).",
                               f" {falhas} of {n} runs failed ({fmt_money(money(custo_falhas, ctx.dias, ctx.cfg), ctx.cfg)}/month).")
            else:
                economia, sev, conf = 0.0, "baixa", "alta"
                titulo = tx(f"DAG do {orq} disparando notebook: {nome}", f"{orq} DAG submitting a notebook: {nome}")
                falha_txt = tx("", "")
            out.append(finding(
                ctx, check_id="C15", categoria="engenharia", severidade=sev, ws=r["workspace_id"], objeto_tipo="dag",
                objeto_id=r.get("dag_id") or nome, objeto_nome=nome, titulo=titulo,
                resumo=tx(f"{n} execuções SUBMIT_RUN ({_f(r['horas']):.1f} h) custando {fmt_money(money(custo, ctx.dias, ctx.cfg), ctx.cfg)}/mês, "
                          f"em {len(cls)} cluster(s). Trazer a orquestração para um job do Databricks dá agendamento, alertas, job compute "
                          f"e histórico; o DAG só dispara o job." + falha_txt["pt-BR"],
                          f"{n} SUBMIT_RUN runs ({_f(r['horas']):.1f} h) costing {fmt_money(money(custo, ctx.dias, ctx.cfg), ctx.cfg)}/month "
                          f"on {len(cls)} cluster(s). Moving orchestration to a Databricks job gives scheduling, alerts, job compute and "
                          f"history; the DAG only triggers the job." + falha_txt["en"]),
                evidencia=[ev("execucoes", n), ev("horas_tarefa", _f(r["horas"]), "h"), ev("falhas", falhas), ev("pct_sucesso", pct, "%"),
                           ev("custo_mensal", money(custo, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_falhas_mensal", money(custo_falhas, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("clusters", ", ".join(cls[:3]) or "—")],
                economia_usd_periodo=economia, confianca=conf, amostra=f"{n} execuções", esforco="medio", recomendacao="corrigir_dag",
                travas=[{"k": "submit_run", "msg": tx("Execução externa: a correção é no código do DAG.", "External run: the fix is in the DAG code.")}],
                custo_base_usd=custo, custo_ref=f"dag:{r.get('dag_id') or nome}",
                extra={"exemplos_dags": [nome], "orquestrador": orq, "custo_ap_usd": _f(r.get("custo_ap_usd"))}))
        return out


def custo_reprocessamento(ctx: Ctx, r: dict) -> dict:
    """Custo único de reprocessar o histórico das tabelas que o job escreve: tamanho ÷ throughput
    (crescimento das tabelas por hora de tarefa, ou a premissa) × custo por hora de tarefa do job.
    Payback = custo único ÷ economia mensal nos cenários de redução do custo do job."""
    th = ctx.th["C19"]
    gb, cresc = _f(r.get("gb_alvo")), _f(r.get("gb_crescimento"))
    horas = _f(r.get("horas_30d")) * ctx.dias / 30
    custo = _f(r.get("custo_usd"))
    if not gb or not horas or not custo:
        return {"custo_unico": 0.0, "payback": [], "gb_alvo": gb, "tabelas": int(_f(r.get("tabelas_alvo"))), "gb_h": 0.0, "medido": False}
    # Crescimento por hora de tarefa só mede throughput em batch: em contínuo/24x7 o cluster fica à espera
    # de dados e a taxa de entrada subestima a capacidade. Medido muito abaixo da premissa também fica de fora.
    continuo = (r.get("trigger_type") or "").upper() == "CONTINUOUS" or _f(r.get("horas_30d")) > th["horas_30d"]
    padrao = float(th["gb_por_hora_padrao"])
    medido = cresc > 0 and not continuo and cresc / horas >= padrao / 10
    gb_h = cresc / horas if medido else padrao
    unico_usd = gb / gb_h * (custo / horas)
    unico = money(unico_usd, 30, ctx.cfg)          # valor único: só desconto e câmbio
    mensal = money(custo, ctx.dias, ctx.cfg)
    payback = [{"reducao": x, "meses": unico / (mensal * x)} for x in th["reducao_cenarios"] if mensal]
    return {"custo_unico": unico, "payback": payback, "gb_alvo": round(gb, 1), "tabelas": int(_f(r.get("tabelas_alvo"))),
            "gb_h": round(gb_h, 2), "medido": medido}


class C19(Rule):
    id, categoria = "C19", "engenharia"
    nome = tx("Candidatos a Spark Declarative Pipelines", "Spark Declarative Pipelines candidates")
    sql = ["c19_sdp.sql"]

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C19"]
        out = []
        for r in rows["c19_sdp.sql"]:
            sinais = {
                "all_purpose": int(_f(r["usa_all_purpose"])) == 1,
                "continuo_ou_24x7": r.get("trigger_type") == "CONTINUOUS" or _f(r["horas_30d"]) > th["horas_30d"],
                "cadeia": int(_f(r["com_dependencia"])) >= 3,
                "falhas": int(_f(r["falhas"])) > 0,
            }
            pontos = sum(sinais.values())
            if pontos < th["pontos_minimos"]:
                continue
            nome = r.get("name") or r["job_id"]
            lista_pt = ", ".join(k for k, v in {"all-purpose": sinais["all_purpose"], "contínuo ou 24/7": sinais["continuo_ou_24x7"],
                                                 "cadeia bronze→silver→gold": sinais["cadeia"], "falhas": sinais["falhas"]}.items() if v)
            lista_en = ", ".join(k for k, v in {"all-purpose": sinais["all_purpose"], "continuous or 24/7": sinais["continuo_ou_24x7"],
                                                 "bronze→silver→gold chain": sinais["cadeia"], "failures": sinais["falhas"]}.items() if v)
            rep = custo_reprocessamento(ctx, r)
            rep_pt, rep_en = "", ""
            if rep["custo_unico"]:
                cen_pt = "; ".join(f"{c['reducao']:.0%} de redução: {c['meses']:.1f} meses" for c in rep["payback"])
                cen_en = "; ".join(f"{c['reducao']:.0%} reduction: {c['meses']:.1f} months" for c in rep["payback"])
                rep_pt = (f" Reprocessar o histórico ({rep['gb_alvo']:.0f} GB em {rep['tabelas']} tabela(s), a {rep['gb_h']:.1f} GB/h "
                          f"{'medidos' if rep['medido'] else 'de premissa'}) custa uma vez ~{fmt_money(rep['custo_unico'], ctx.cfg)}: "
                          f"um pico de custo. Payback se o SDP reduzir o custo do job em {cen_pt}. Comece pelos processos novos ou por "
                          f"uma fatia.")
                rep_en = (f" Reprocessing history ({rep['gb_alvo']:.0f} GB over {rep['tabelas']} table(s), at {rep['gb_h']:.1f} GB/h "
                          f"{'measured' if rep['medido'] else 'assumed'}) costs ~{fmt_money(rep['custo_unico'], ctx.cfg)} once: a "
                          f"cost spike. Payback if SDP lowers the job cost by {cen_en}. Start with new processes or one slice.")
            p_jobs, p_core = ctx.preco("JOBS_COMPUTE", 0.15), ctx.preco("DLT_CORE", 0.20)
            p_pro, p_adv = ctx.preco("DLT_PRO", 0.25), ctx.preco("DLT_ADVANCED", 0.36)
            out.append(finding(
                ctx, check_id="C19", categoria="engenharia", severidade="media" if pontos >= 3 else "baixa", ws=r["workspace_id"],
                objeto_tipo="job", objeto_id=r["job_id"], objeto_nome=nome,
                titulo=tx(f"Candidato a Spark Declarative Pipelines ({pontos}/4): {nome}", f"Spark Declarative Pipelines candidate ({pontos}/4): {nome}"),
                resumo=tx(f"Sinais: {lista_pt}. A economia do SDP é incremental: em classic o DBU de SDP custa {p_core:.2f} (Core, igual ao "
                          f"de jobs {p_jobs:.2f}), {p_pro:.2f} (Pro, com AUTO CDC) ou {p_adv:.2f} (Advanced, com qualidade de dados), preço de "
                          f"lista do tier; o ganho vem de rodar menos (triggered), autoscaling e AUTO CDC. SDP serverless não precisa escolher "
                          f"compute, mas para fonte em rede privada (Kafka on-prem) precisa de NCC. Recomendação fixa: piloto medido antes de "
                          f"decidir." + rep_pt,
                          f"Signals: {lista_en}. SDP savings are incremental: on classic the SDP DBU costs {p_core:.2f} (Core, same as jobs "
                          f"{p_jobs:.2f}), {p_pro:.2f} (Pro, with AUTO CDC) or {p_adv:.2f} (Advanced, with data quality), tier list price; gains "
                          f"come from running less (triggered), autoscaling and AUTO CDC. Serverless SDP needs no compute choice, but a source "
                          f"on a private network (on-prem Kafka) needs NCC. Fixed recommendation: a measured pilot before deciding." + rep_en),
                evidencia=[ev("pontos_sdp", pontos), ev("horas_30d", _f(r["horas_30d"]), "h"), ev("tarefas", int(_f(r["tarefas"]))),
                           ev("falhas", int(_f(r["falhas"])))]
                + ([ev("gb_alvo", rep["gb_alvo"], "GB"), ev("custo_reprocessamento", rep["custo_unico"], ctx.cfg["moeda"])]
                   + [ev(f"payback_{int(c['reducao'] * 100)}", round(c["meses"], 1), "meses") for c in rep["payback"]]
                   if rep["custo_unico"] else []),
                confianca="baixa", amostra=f"{ctx.dias} dias", esforco="alto", recomendacao="piloto_sdp",
                custo_ref=f"job:{r['job_id']}", extra={"sinais": sinais, "reprocessamento": rep}))
        return out


class C21(Rule):
    id, categoria = "C21", "custo"
    nome = tx("Pools com instâncias ociosas", "Pools with idle instances")
    sql = ["c21_pools.sql"]

    def evaluate(self, ctx: Ctx, rows):
        out = []
        for r in rows["c21_pools.sql"]:
            minimo = int(_f(r["min_idle_instances"]))
            # A Databricks repõe o mínimo de instâncias ociosas: quando uma é usada, outra sobe. As horas em uso não
            # descontam as ociosas; o pool mantém min_idle × horas o tempo todo.
            ociosas = minimo * 24.0 * ctx.dias
            if ociosas < ctx.th["C21"]["minimo_horas_ociosas"]:
                continue
            preco = ctx.adapter.preco_vm(r.get("node_type") or "", ctx.cfg.get("regiao", "")) or 0.0
            econ = ctx.nuvem(ociosas * preco)
            nome = r.get("instance_pool_name") or r["instance_pool_id"]
            out.append(finding(
                ctx, check_id="C21", categoria="custo", severidade=_sev(money(econ, ctx.dias, ctx.cfg) / float(ctx.cfg["cambio"])),
                ws=r["workspace_id"], objeto_tipo="pool", objeto_id=r["instance_pool_id"], objeto_nome=nome,
                titulo=tx(f"Pool com {minimo} instância(s) ociosa(s) mantida(s): {nome}", f"Pool keeping {minimo} idle instance(s): {nome}"),
                resumo=tx(f"min_idle_instances = {minimo} mantém ~{ociosas:.0f} h de VM sem uso no período ({r.get('node_type')}). É custo de VM "
                          f"da nuvem, não de DBU." + ("" if preco else " Sem preço de VM carregado para este tipo de nó."),
                          f"min_idle_instances = {minimo} keeps ~{ociosas:.0f} h of unused VM in the period ({r.get('node_type')}). It is a cloud VM "
                          f"cost, not DBU." + ("" if preco else " No VM price loaded for this node type.")),
                evidencia=[ev("min_idle", minimo), ev("horas_ociosas", round(ociosas, 0), "h"), ev("tipo_no", r.get("node_type")),
                           ev("preco_vm_h", preco, "USD/h")],
                economia_usd_periodo=econ, confianca="media" if preco else "baixa", amostra=f"{ctx.dias} dias", esforco="baixo",
                recomendacao="pool_ocioso", custo_base_usd=econ, custo_ref=f"pool:{r['instance_pool_id']}"))
        return out


class C24(Rule):
    id, categoria = "C24", "custo"
    nome = tx("MERGE inflando storage", "MERGE inflating storage")
    sql = ["c24_storage.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C24"]
        return {"gb_minimo": int(th["gb_minimo"]), "razao_minima": int(th["razao_minima"])}

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C24"]
        hub = next((w for w, m in ctx.workspaces.items() if (m or {}).get("hub")), next(iter(ctx.workspaces), ""))
        out = []
        for r in rows["c24_storage.sql"]:
            extra_gb = _f(r["gb_time_travel"]) + _f(r["gb_vacuumable"])
            usd_gb = float((th.get("usd_gb_mes_por_cloud") or {}).get(ctx.adapter.cloud, th["usd_gb_mes"]))
            econ_mes = ctx.nuvem(extra_gb * usd_gb * 0.8)
            t = f"{r['catalog_name']}.{r['schema_name']}.{r['table_name']}"
            out.append(finding(
                ctx, check_id="C24", categoria="custo", severidade="media", ws=hub, objeto_tipo="tabela", objeto_id=t, objeto_nome=t,
                titulo=tx(f"Storage {_f(r['razao_inflado']):.1f}x maior que os dados ativos: {t}", f"Storage {_f(r['razao_inflado']):.1f}x the active data: {t}"),
                resumo=tx(f"{_f(r['gb_ativos']):.0f} GB ativos, {_f(r['gb_time_travel']):.0f} GB de time travel e {_f(r['gb_vacuumable']):.0f} GB "
                          f"para VACUUM: sinal de MERGE reescrevendo muitos arquivos. Deletion vectors e liquid clustering reduzem a reescrita; "
                          f"revise a retenção. Premissa: US$ {usd_gb}/GB-mês (object storage padrão da nuvem, sem o desconto da Databricks).",
                          f"{_f(r['gb_ativos']):.0f} GB active, {_f(r['gb_time_travel']):.0f} GB of time travel and {_f(r['gb_vacuumable']):.0f} GB "
                          f"vacuumable: a sign of MERGE rewriting many files. Deletion vectors and liquid clustering reduce rewrites; review "
                          f"retention. Assumption: US$ {usd_gb}/GB-month (the cloud's standard object storage, without the Databricks discount)."),
                evidencia=[ev("gb_ativos", _f(r["gb_ativos"]), "GB"), ev("gb_time_travel", _f(r["gb_time_travel"]), "GB"),
                           ev("gb_vacuumable", _f(r["gb_vacuumable"]), "GB"), ev("razao_inflado", _f(r["razao_inflado"]), "x"),
                           ev("arquivos_ativos", int(_f(r["active_files"])))],
                economia_usd_periodo=econ_mes * ctx.dias / 30, confianca="media", amostra="última foto de storage", esforco="medio",
                recomendacao="storage_inflado", custo_ref=f"tabela:{t}"))
        return out


RULES_M2 = [C04(), C05(), C06(), C09(), C12(), C15(), C19(), C21(), C24()]
