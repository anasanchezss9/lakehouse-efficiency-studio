"""
C61 (01/12/2026, pedido do piloto): jobs curtos e frequentes em all-purpose compartilhado, onde a
partida de um job cluster pesa mais que a execução. Compara quatro caminhos por job e recomenda um
pela regra de decisão da Ana: serverless por padrão (a partida pesa ou o job não acessa a rede
interna); pool ou all-purpose dimensionado só quando o job precisa da rede interna e o serverless
não tem NCC. O C02 do mesmo cluster cede a parte desses jobs (conciliar_c61), sem dupla contagem.
"""

from __future__ import annotations

from .checks import _f, _sev, _tags, rede_interna
from .engine import Ctx, Rule, ev, finding, fmt_money, money, rx, tx

CAMINHOS = ("serverless", "pool", "job_compute", "all_purpose")


def partida(ctx: Ctx, r: dict) -> tuple[float, str]:
    """Partida de um job cluster sem pool: a medida no workspace (mediana de 1º nó − início da 1ª tarefa
    nos job clusters) quando há amostras e ela é positiva; senão o parâmetro da instalação."""
    th = ctx.th["C61"]
    medida, n = _f(r.get("partida_p50_min")), int(_f(r.get("partida_amostras")))
    if n >= int(th["partida_amostras_min"]) and medida > 0:
        return round(medida, 2), "medida"
    return float(th["partida_job_cluster_min"]), "parametro"


def caminhos(ctx: Ctx, r: dict, partida_min: float) -> dict:
    """Custo do período (USD de lista) de cada caminho para o job, com as premissas explícitas."""
    th = ctx.th["C61"]
    n = max(int(_f(r.get("execucoes"))), 1)
    h_tarefa = _f(r.get("horas_tarefa"))
    h_lig = _f(r.get("horas_ligado")) or _f(r.get("horas_tarefa_cluster")) or ctx.dias * 24.0
    nos = 1 + _f(r.get("workers"))
    dbu_ap = _f(r.get("custo_cluster_usd"))
    vm, fonte_vm = ctx.vm_usd(r["cluster_id"], r.get("worker_node_type"), h_lig, nos)
    frac = min(1.0, h_tarefa / h_lig) if h_lig else 0.5
    atual = (dbu_ap + vm) * frac
    dbu_h_jobs = dbu_ap / h_lig * ctx.razao_jobs_ap() if h_lig else 0.0
    vm_h = vm / h_lig if h_lig else 0.0
    dur_h = h_tarefa / n
    lo, mid, hi = (float(x) for x in th["serverless_fator"])
    sls = n * dur_h * (dbu_h_jobs + vm_h)
    pool_h = n * (dur_h + float(th["partida_pool_min"]) / 60)
    pool = pool_h * (dbu_h_jobs + vm_h) + vm_h / nos * float(th["pool_instancias_ociosas"]) * ctx.dias * 24
    sem_pool = n * (dur_h + partida_min / 60) * (dbu_h_jobs + vm_h)
    return {
        "atual": atual, "cluster": dbu_ap + vm, "fonte_vm": fonte_vm, "fracao": frac,
        "serverless": {"custo": sls * mid, "min": sls * lo, "max": sls * hi, "espera_min": 0.0},
        "pool": {"custo": pool, "espera_min": float(th["partida_pool_min"])},
        "job_compute": {"custo": sem_pool, "espera_min": partida_min},
        "all_purpose": {"custo": atual, "espera_min": 0.0},
    }


def escolher(rede: dict, cm: dict) -> tuple[str, str]:
    """Regra de decisão de 01/12: serverless sempre que a rede não bloqueia; com rede interna e sem NCC,
    o mais barato entre pool e all-purpose dimensionado."""
    if not rede["bloqueia_serverless"]:
        return "serverless", "ncc" if rede["precisa"] else "sem_rede"
    return ("pool" if cm["pool"]["custo"] < cm["all_purpose"]["custo"] else "all_purpose"), "rede_sem_ncc"


class C61(Rule):
    id, categoria = "C61", "custo"
    nome = tx("Jobs curtos em all-purpose: a partida pesa", "Short jobs on all-purpose: startup outweighs the run")
    sql = ["c61_jobs_curtos_all_purpose.sql"]

    def params(self, ctx: Ctx):
        th, pad = ctx.th["C61"], ctx.cfg.get("padroes") or {}
        return ctx.params(regex_run_name=ctx.cfg["orquestrador_externo"]["regex_run_name"],
                          tag_chave=ctx.cfg["tag_chargeback"]["chave"],
                          execucoes_min=int(th["execucoes_min"]), execucoes_dia_min=float(th["execucoes_dia_min"]),
                          regex_rede_privada=rx(pad.get("regex_rede_privada")), tag_rede_privada=pad.get("tag_rede_privada") or "")

    def evaluate(self, ctx: Ctx, rows):
        out = []
        for r in rows["c61_jobs_curtos_all_purpose.sql"]:
            p_min, p_fonte = partida(ctx, r)
            dur = _f(r.get("duracao_p50_min"))
            if not dur or dur >= p_min:
                continue
            cm = caminhos(ctx, r, p_min)
            rede = rede_interna(ctx.cfg, configuracao=bool(r.get("rede_configuracao")),
                                leituras_path=r.get("leituras_path"), leituras_uc=r.get("leituras_uc"))
            escolha, motivo = escolher(rede, cm)
            atual = cm["atual"]
            econ = max(0.0, atual - cm[escolha]["custo"])
            m = lambda v: fmt_money(money(v, ctx.dias, ctx.cfg), ctx.cfg)  # noqa: E731
            execs = int(_f(r.get("execucoes")))
            por_dia = execs / max(int(_f(r.get("dias_com_execucao"))), 1)
            nome = r.get("nome") or r.get("job_chave")
            externo = r.get("run_type") == "SUBMIT_RUN"
            jid = r.get("job_id") if not externo and r.get("job_id") else f"submit:{r.get('job_chave')}"
            p_txt = tx(f"{p_min:.1f} min ({'medida nos job clusters do workspace' if p_fonte == 'medida' else 'parâmetro partida_job_cluster_min'})",
                       f"{p_min:.1f} min ({'measured on the workspace job clusters' if p_fonte == 'medida' else 'partida_job_cluster_min parameter'})")
            mot = {
                "sem_rede": tx(f"serverless porque não acessa a rede interna e a partida pesa ({rede['msg']['pt-BR']})",
                               f"serverless because it does not access the internal network and startup outweighs the run ({rede['msg']['en']})"),
                "ncc": tx("serverless porque a partida pesa; a rede interna é alcançada pelo NCC",
                          "serverless because startup outweighs the run; the internal network is reached through NCC"),
                "rede_sem_ncc": tx(f"{'pool' if escolha == 'pool' else 'all-purpose dimensionado'} porque precisa da rede interna e o serverless "
                                   f"não tem NCC ({rede['msg']['pt-BR']})",
                                   f"{'pool' if escolha == 'pool' else 'right-sized all-purpose'} because it needs the internal network and "
                                   f"serverless has no NCC ({rede['msg']['en']})"),
            }[motivo]
            sls = cm["serverless"]
            comp_pt = (f"(a) job compute com pool: {m(cm['pool']['custo'])}/mês, partida de ~{cm['pool']['espera_min']:.1f} min e VM ociosa do pool paga; "
                       f"(b) serverless: {m(sls['custo'])}/mês (faixa {m(sls['min'])} a {m(sls['max'])}), sem partida; "
                       f"(c) job compute sem pool: {m(cm['job_compute']['custo'])}/mês e +{p_min:.1f} min de espera em cada execução; "
                       f"(d) all-purpose compartilhado dimensionado: {m(atual)}/mês (auto-termination curto, job multitask, policy).")
            comp_en = (f"(a) job compute with a pool: {m(cm['pool']['custo'])}/month, ~{cm['pool']['espera_min']:.1f} min startup and the pool's idle VM paid; "
                       f"(b) serverless: {m(sls['custo'])}/month (range {m(sls['min'])} to {m(sls['max'])}), no startup; "
                       f"(c) job compute without a pool: {m(cm['job_compute']['custo'])}/month and +{p_min:.1f} min wait on every run; "
                       f"(d) right-sized shared all-purpose: {m(atual)}/month (short auto-termination, multitask job, policy).")
            conf = "media" if p_fonte == "medida" and rede["confianca"] != "baixa" else "baixa"
            mes = money(econ, ctx.dias, ctx.cfg)
            travas = []
            if externo:
                travas.append({"k": "submit_run", "msg": tx("Execução disparada de fora (SUBMIT_RUN): a mudança de compute é no código do DAG.",
                                                            "Run triggered from outside (SUBMIT_RUN): the compute change is in the DAG code.")})
            if cm["job_compute"]["custo"] >= atual:
                travas.append({"k": "sem_pool_mais_caro", "msg": tx(
                    f"Migrar para job compute sem pool ficaria mais caro ({m(cm['job_compute']['custo'])} × {m(atual)}/mês) e mais lento: "
                    "por isso o C02 não recomenda isso para este job.",
                    f"Moving to job compute without a pool would cost more ({m(cm['job_compute']['custo'])} vs {m(atual)}/month) and be slower: "
                    "that is why C02 does not recommend it for this job.")})
            out.append(finding(
                ctx, check_id="C61", categoria="custo", severidade=_sev(mes / float(ctx.cfg["cambio"])) if econ else "baixa",
                ws=r["workspace_id"], objeto_tipo="job", objeto_id=jid, objeto_nome=nome,
                titulo=tx(f"Job curto em all-purpose, a partida pesa: {nome}", f"Short job on all-purpose, startup outweighs the run: {nome}"),
                resumo=tx(f"O job {nome} roda {por_dia:.0f}×/dia no all-purpose compartilhado {r.get('cluster_name')} com duração mediana de "
                          f"{dur:.1f} min, menor que a partida de um job cluster, {p_txt['pt-BR']}. Custo atribuído hoje: {m(atual)}/mês. "
                          f"Caminhos: {comp_pt} Recomendado: {mot['pt-BR']}. Premissas: mesmo tamanho e VM; serverless = custo por hora de "
                          f"tarefa do job compute × {ctx.th['C61']['serverless_fator'][1]} (faixa {ctx.th['C61']['serverless_fator'][0]} a "
                          f"{ctx.th['C61']['serverless_fator'][2]}); DBU e VM pagos durante a partida.",
                          f"Job {nome} runs {por_dia:.0f}×/day on the shared all-purpose cluster {r.get('cluster_name')} with a median duration of "
                          f"{dur:.1f} min, shorter than a job cluster startup, {p_txt['en']}. Cost attributed today: {m(atual)}/month. "
                          f"Paths: {comp_en} Recommended: {mot['en']}. Assumptions: same size and VM; serverless = job compute cost per task "
                          f"hour × {ctx.th['C61']['serverless_fator'][1]} (range {ctx.th['C61']['serverless_fator'][0]} to "
                          f"{ctx.th['C61']['serverless_fator'][2]}); DBU and VM paid during startup."),
                evidencia=[ev("execucoes", execs), ev("execucoes_dia", round(por_dia, 1)), ev("duracao_p50_min", dur, "min"),
                           ev("partida_min", p_min, "min"), ev("partida_fonte", p_fonte),
                           ev("partida_amostras", int(_f(r.get("partida_amostras"))) if p_fonte == "medida" else 0),
                           ev("custo_atribuido_mensal", money(atual, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_pool_mensal", money(cm["pool"]["custo"], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_serverless_mensal", money(sls["custo"], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("faixa_serverless_min_mensal", money(sls["min"], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("faixa_serverless_max_mensal", money(sls["max"], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("custo_job_compute_mensal", money(cm["job_compute"]["custo"], ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("espera_extra_job_compute_min", p_min, "min"),
                           ev("auto_termination_min", int(_f(r.get("auto_termination_minutes")))),
                           ev("rede_interna", tx("sim", "yes") if rede["precisa"] else tx("não", "no")), ev("sinal_rede", rede["sinal"]),
                           ev("caminho", escolha)],
                economia_usd_periodo=econ, confianca=conf, amostra=f"{execs} execuções",
                esforco="baixo" if escolha == "all_purpose" else "medio", recomendacao="partida_jobs_curtos", travas=travas,
                custo_base_usd=cm["cluster"], custo_ref=f"cluster:{r['cluster_id']}", area=r.get("area"),
                extra={"cluster_id": r["cluster_id"], "cluster_nome": r.get("cluster_name"), "run_type": r.get("run_type"),
                       "horas_tarefa": round(_f(r.get("horas_tarefa")), 2), "fracao_cluster": round(cm["fracao"], 4), "caminho": escolha, "motivo": motivo,
                       "motivo_txt": mot, "rede": {k: rede[k] for k in ("precisa", "sinal", "confianca", "ncc")},
                       "partida_fonte": p_fonte, "partida_min": p_min, "tags": _tags(r.get("job_tags")),
                       "caminhos": {k: {"custo_mensal": money(cm[k]["custo"], ctx.dias, ctx.cfg), "espera_min": cm[k]["espera_min"]}
                                    for k in CAMINHOS},
                       "worker_node_type": r.get("worker_node_type"), "workers": int(_f(r.get("workers"))),
                       "fonte_vm": cm["fonte_vm"]}))
        return out


def conciliar_c61(findings: list[dict]) -> int:
    """O C02 do mesmo cluster cede as horas dos jobs do C61: a economia do C02 cai na fração dessas horas e
    o achado aponta para o C61, em vez de recomendar job compute sem ressalva. Devolve quantos C02 mudaram."""
    por_cluster: dict[tuple, list[dict]] = {}
    for f in findings:
        if f.get("check_id") == "C61" and f.get("status", "aberto") == "aberto":
            por_cluster.setdefault((f.get("origem"), f["workspace_id"], (f.get("extra") or {}).get("cluster_id")), []).append(f)
    n = 0
    for f in findings:
        if f.get("check_id") != "C02" or f.get("objeto_tipo") != "cluster":
            continue
        c61 = por_cluster.get((f.get("origem"), f["workspace_id"], f["objeto_id"]))
        x = f.setdefault("extra", {})
        if not c61 or x.get("c61"):
            continue
        h02 = _f(x.get("horas_tarefa")) or _f(next((e["v"] for e in f.get("evidencia") or [] if e["k"] == "horas_tarefa"), 0))
        h61 = sum(_f((g.get("extra") or {}).get("horas_tarefa")) for g in c61)
        frac = min(1.0, h61 / h02) if h02 else 1.0
        fator = 1 - frac
        f["economia_mensal"] = round(f["economia_mensal"] * fator, 2)
        f["economia_mensal_usd"] = round(f.get("economia_mensal_usd", 0) * fator, 2)
        f["prioridade"] = round(f.get("prioridade", 0) * fator, 2)
        nomes = ", ".join(g["objeto_nome"] for g in c61[:5])
        x["c61"] = {"jobs": [g["id"] for g in c61], "fracao_horas": round(frac, 3)}
        f.setdefault("travas", []).append({"k": "c61", "msg": tx(
            f"{len(c61)} job(s) curto(s) e frequente(s) deste cluster ({nomes}) estão no C61: para eles a partida de um job cluster "
            f"pesa mais que a execução, e migrar para job compute sem pool ficaria mais lento e pode ficar mais caro. A economia "
            f"deles ({frac:.0%} das horas de tarefa) saiu daqui e está no C61.",
            f"{len(c61)} short, frequent job(s) on this cluster ({nomes}) are in C61: for them a job cluster startup outweighs the "
            f"run, and moving to job compute without a pool would be slower and may cost more. Their savings ({frac:.0%} of task "
            f"hours) moved from here to C61.")})
        for lang in ("pt-BR", "en"):
            f["resumo"][lang] += (f" Ressalva: {len(c61)} job(s) curto(s) daqui estão no C61 (veja lá o caminho recomendado)."
                                  if lang == "pt-BR" else f" Caveat: {len(c61)} short job(s) here are in C61 (see the recommended path there).")
        n += 1
    return n


class C46(Rule):
    """Tabelas paradas: sem escrita, sem leitura e sem alteração na janela. Custo de storage pelo tamanho medido
    (gerenciadas); tabela externa sem métrica aparece sem valor. Confiança baixa: arquivo morto, dado regulatório e leitura
    fora do Unity Catalog (Delta Sharing, acesso direto ao storage) não aparecem na linhagem."""
    id, categoria = "C46", "custo"
    nome = tx("Tabelas paradas (sem escrita e sem leitura)", "Idle tables (no writes and no reads)")
    sql = ["c46_tabelas_paradas.sql"]

    def params(self, ctx: Ctx):
        th = ctx.th["C46"]
        return ctx.params(janela=int(th["janela_dias"]), gb_minimo=float(th["gb_minimo"]), max_tabelas=int(th["max_tabelas"]))

    def evaluate(self, ctx: Ctx, rows):
        th = ctx.th["C46"]
        th24 = ctx.th["C24"]
        usd_gb = float((th24.get("usd_gb_mes_por_cloud") or {}).get(ctx.adapter.cloud, th24["usd_gb_mes"]))
        hub = next((w for w, m in ctx.workspaces.items() if (m or {}).get("hub")), next(iter(ctx.workspaces), ""))
        out = []
        for r in rows["c46_tabelas_paradas.sql"]:
            gb = r.get("gb")
            mes = ctx.nuvem(_f(gb) * usd_gb) if gb is not None else 0.0
            t = r["tabela"]
            alterada = str(r.get("last_altered") or "")[:10] or "—"
            tam_pt = (f"{_f(gb):.1f} GB, cerca de {fmt_money(money(mes * ctx.dias / 30, ctx.dias, ctx.cfg), ctx.cfg)}/mês de storage "
                      f"(US$ {usd_gb}/GB-mês, preço de lista do object storage)") if gb is not None else \
                     "tamanho desconhecido (tabela externa: o system.storage não mede), então sem valor"
            tam_en = (f"{_f(gb):.1f} GB, about {fmt_money(money(mes * ctx.dias / 30, ctx.dias, ctx.cfg), ctx.cfg)}/month of storage "
                      f"(US$ {usd_gb}/GB-month, object storage list price)") if gb is not None else \
                     "unknown size (external table: system.storage does not measure it), so unvalued"
            out.append(finding(
                ctx, check_id="C46", categoria="custo", severidade="baixa", ws=hub, objeto_tipo="tabela", objeto_id=t, objeto_nome=t,
                titulo=tx(f"Parada há mais de {th['janela_dias']} dias: {t}", f"Idle for more than {th['janela_dias']} days: {t}"),
                resumo=tx(f"Nenhuma escrita e nenhuma leitura na linhagem de nenhum workspace, nem por view, nos últimos {th['janela_dias']} "
                          f"dias; última alteração em {alterada}. {tam_pt}. Confira com o dono ({r.get('table_owner') or '—'}) se é arquivo, "
                          f"dado regulatório ou lido por fora do Unity Catalog (Delta Sharing, acesso direto ao storage) antes de "
                          f"arquivar ou apagar.",
                          f"No writes and no reads in lineage from any workspace, not even through a view, in the last {th['janela_dias']} "
                          f"days; last altered on {alterada}. {tam_en}. Check with the owner ({r.get('table_owner') or '—'}) whether it is an "
                          f"archive, regulatory data or read outside Unity Catalog (Delta Sharing, direct storage access) before archiving "
                          f"or dropping."),
                evidencia=[ev("gb_tabela", round(_f(gb), 1) if gb is not None else "—", "GB"), ev("tipo_tabela", r.get("table_type") or "—"),
                           ev("ultima_alteracao", alterada), ev("dono", r.get("table_owner") or "—"),
                           ev("custo_mensal", money(mes * ctx.dias / 30, ctx.dias, ctx.cfg), ctx.cfg["moeda"]),
                           ev("tabelas_paradas_total", int(_f(r.get("total_paradas"))))],
                economia_usd_periodo=mes * ctx.dias / 30, confianca="baixa", amostra=f"{th['janela_dias']} dias", esforco="baixo",
                acao={"tipo": "quarentena_tabela", "params": {"tabela": t}}, recomendacao="quarentena_tabela",
                custo_base_usd=mes * ctx.dias / 30, custo_ref=f"storage:{t}",
                extra={"gb": gb, "total_paradas": int(_f(r.get("total_paradas"))), "gb_total_paradas": r.get("gb_total_paradas"),
                       "formato": r.get("data_source_format")}))
        return out


RULES_PARTIDA = [C61(), C46()]
