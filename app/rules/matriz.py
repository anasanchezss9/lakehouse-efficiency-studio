"""
Matriz facilidade × ganho da visão geral: cada achado aberto com economia vira um ponto (esforço no
eixo X, economia mensal na cascata no eixo Y) e cai num de quatro quadrantes. O corte de ganho é a
mediana da economia dos pontos, para a matriz se ajustar ao tamanho do ambiente; o corte de esforço
separa trivial/baixo de médio/alto. A interface e a exportação usam a mesma classificação.
"""

from __future__ import annotations

from statistics import median

from .engine import PESO_ESFORCO

FACEIS = ("trivial", "baixo")
QUADRANTES = ("ganho_rapido", "projeto", "rotina", "evitar")


def quadrante(valor: float, esforco: str, corte: float) -> str:
    alto = valor > 0 and valor >= corte
    facil = esforco in FACEIS
    return ("ganho_rapido" if facil else "projeto") if alto else ("rotina" if facil else "evitar")


def matriz(findings: list[dict], liquido: dict[str, float] | None = None) -> dict:
    liquido = liquido or {}
    abertos = [f for f in findings if f.get("status", "aberto") == "aberto"]
    valor = {f["id"]: float(liquido.get(f["id"], f.get("economia_mensal") or 0) if liquido else f.get("economia_mensal") or 0)
             for f in abertos}
    com_ganho = [v for v in valor.values() if v > 0]
    corte = round(median(com_ganho), 2) if com_ganho else 0.0
    pontos, por_q = [], {q: {"achados": 0, "economia": 0.0} for q in QUADRANTES}
    for f in abertos:
        v = valor[f["id"]]
        q = quadrante(v, f.get("esforco", "medio"), corte)
        f["quadrante"] = q
        if v <= 0:
            continue
        por_q[q]["achados"] += 1
        por_q[q]["economia"] = round(por_q[q]["economia"] + v, 2)
        pontos.append({"id": f["id"], "check_id": f["check_id"], "esforco": f.get("esforco", "medio"),
                       "peso": PESO_ESFORCO.get(f.get("esforco", "medio"), 4), "economia": round(v, 2), "quadrante": q,
                       "workspace_nome": f.get("workspace_nome"), "area": f.get("area"), "titulo": f.get("titulo"),
                       "automatico": bool((f.get("disponibilidade") or {}).get("automatico"))})
    return {"corte_ganho": corte, "faceis": list(FACEIS), "pontos": pontos, "por_quadrante": por_q}
