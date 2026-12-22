"""
Cascata de economia (design 6.3.3). Achados sobre o mesmo custo não somam: a segunda alavanca
atua sobre o que sobra depois da primeira. Agrupa por `custo_ref` (o objeto que carrega o custo),
aplica as alavancas na ordem abaixo e, dentro da mesma alavanca, fica com a maior.

Alguns checks já entregam a economia líquida da alavanca anterior (C06, C07, C08 e C22 descontam
a migração do C02); para eles a cascata só evita somar duas vezes a mesma alavanca.
"""

from __future__ import annotations

from collections import defaultdict

# Desligar vem antes de redimensionar: C18/C40 (escala a zero) antes de C44 e C05 no mesmo warehouse ou endpoint.
ORDEM = ["C32", "C02", "C61", "C13", "C03", "C21", "C18", "C40", "C04", "C43", "C34", "C41", "C44", "C05", "C08", "C06", "C45", "C07",
         "C22", "C16", "C09", "C24", "C46", "C01"]
# C61 vem logo depois do C02 no mesmo cluster: o C02 já cedeu a parte dos jobs curtos (checks6.conciliar_c61),
# então os dois somam, limitados ao que sobra do cluster (a base do C61 é o cluster inteiro, DBU + VM).
# Checks cuja economia já sai líquida das alavancas anteriores do mesmo objeto.
LIQUIDOS = {"C06", "C07", "C08", "C22", "C45", "C61"}
# Mesma alavanca no mesmo objeto: só a maior conta (C32 e C02 trocam o all-purpose por job compute; C18 e C40
# desligam o mesmo endpoint quando não há demanda; C06, C07, C22 e C45 espaçam as execuções do mesmo produtor).
ALAVANCA = {"C06": "frequencia", "C07": "frequencia", "C22": "frequencia", "C45": "frequencia", "C32": "job_compute",
            "C02": "job_compute", "C18": "escala_zero", "C40": "escala_zero"}
# Vários achados do mesmo check no mesmo objeto que não se sobrepõem (C61: um por job, horas de tarefa distintas; C08: uma
# tabela por achado, cada uma com a sua parte do custo do produtor).
POR_JOB = {"C61", "C08"}
# Prefixo do custo de VM (C43) e as alavancas que eliminam a VM do mesmo objeto.
VM = "vm:"
VM_SUBSTITUI = {"C13", "C34"}
# Alavancas que tiram o objeto inteiro de cena: depois delas, as seguintes do mesmo objeto não têm mais o que poupar
# (C13 com a carga SQL inteira indo para um warehouse: C03 e C04 do mesmo cluster não somam).
SUBSTITUI_OBJETO = {"C13"}


def _ordem(cid: str) -> int:
    return ORDEM.index(cid) if cid in ORDEM else len(ORDEM)


def cascata(findings: list[dict]) -> dict:
    candidatos = [f for f in findings if f.get("status", "aberto") == "aberto" and (f.get("economia_mensal") or 0) > 0]
    # Confiança baixa é hipótese a confirmar (premissa não medida, consumidor desconhecido): fica na lista, com o
    # valor bruto, mas fora do KPI de economia potencial até alguém confirmar.
    abertos = [f for f in candidatos if f.get("confianca") != "baixa"]
    fora_baixa = sum(f["economia_mensal"] for f in candidatos if f.get("confianca") == "baixa")
    bruto = sum(f["economia_mensal"] for f in abertos)
    grupos: dict[str, list[dict]] = defaultdict(list)
    for f in abertos:
        grupos[f.get("custo_ref") or f["id"]].append(f)

    por_check: dict[str, dict] = defaultdict(lambda: {"bruto": 0.0, "liquido": 0.0, "achados": 0})
    liquido_por_achado: dict[str, float] = {}
    for ref, fs in grupos.items():
        if ref.startswith(VM):
            continue
        # Mesma alavanca no mesmo objeto: só a maior conta.
        melhor: dict[str, dict] = {}
        for f in fs:
            k = ALAVANCA.get(f["check_id"], f["check_id"])
            if f["check_id"] in POR_JOB:
                k = f"{k}:{f['objeto_id']}"
            if k not in melhor or f["economia_mensal"] > melhor[k]["economia_mensal"]:
                melhor[k] = f
        base = max((f.get("custo_base_mensal") or 0) for f in fs)
        restante = base
        for f in sorted(melhor.values(), key=lambda x: _ordem(x["check_id"])):
            e = f["economia_mensal"]
            if base > 0 and f["check_id"] not in LIQUIDOS and f.get("custo_base_mensal"):
                # Bases diferentes no mesmo objeto (ex.: C13 conta DBU + VM, C04 só DBU): nunca mais que o bruto.
                e = min(e, restante * min(1.0, e / f["custo_base_mensal"]))
            if base > 0:
                e = min(e, restante)
                restante -= e
            liquido_por_achado[f["id"]] = round(e, 2)
            if f["check_id"] in SUBSTITUI_OBJETO and e > 0 and (f.get("extra") or {}).get("modo") == "substituir":
                restante = 0.0
        for f in fs:
            liquido_por_achado.setdefault(f["id"], 0.0)
            c = por_check[f["check_id"]]
            c["bruto"] += f["economia_mensal"]
            c["liquido"] += liquido_por_achado.get(f["id"], 0.0)
            c["achados"] += 1

    # Custo de VM (C43) é outro pote: não reduz o DBU do objeto, mas some se uma alavanca anterior tira a VM
    # (C13 troca o cluster por warehouse, C34 vai para serverless) e encolhe com o rightsizing (C04).
    for ref, fs in grupos.items():
        if not ref.startswith(VM):
            continue
        dbu = grupos.get(ref[len(VM):], [])
        sem_vm = any(o["check_id"] in VM_SUBSTITUI and liquido_por_achado.get(o["id"], 0) > 0 for o in dbu)
        c04 = [o for o in dbu if o["check_id"] == "C04" and o.get("custo_base_mensal")]
        reducao = min(1.0, sum(liquido_por_achado.get(o["id"], 0) for o in c04) / max(o["custo_base_mensal"] for o in c04)) if c04 else 0.0
        # Jobs do C61 que vão para serverless levam a parte deles da VM do cluster.
        reducao = min(1.0, reducao + sum(float((o.get("extra") or {}).get("fracao_cluster") or 0) for o in dbu
                                         if o["check_id"] == "C61" and (o.get("extra") or {}).get("caminho") == "serverless"
                                         and liquido_por_achado.get(o["id"], 0) > 0))
        for f in fs:
            liquido_por_achado[f["id"]] = 0.0 if sem_vm else round(f["economia_mensal"] * (1 - reducao), 2)
            c = por_check[f["check_id"]]
            c["bruto"] += f["economia_mensal"]
            c["liquido"] += liquido_por_achado[f["id"]]
            c["achados"] += 1

    for f in candidatos:
        liquido_por_achado.setdefault(f["id"], 0.0)
    liquido = sum(liquido_por_achado.values())
    passos = [{"check_id": k, "bruto": round(v["bruto"], 2), "liquido": round(v["liquido"], 2), "achados": v["achados"]}
              for k, v in sorted(por_check.items(), key=lambda kv: _ordem(kv[0]))]
    return {"bruto": round(bruto, 2), "liquido": round(liquido, 2), "sobreposicao": round(bruto - liquido, 2),
            "fora_confianca_baixa": round(fora_baixa, 2), "passos": passos, "por_achado": liquido_por_achado}
