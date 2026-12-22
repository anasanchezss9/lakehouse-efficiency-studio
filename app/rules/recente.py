"""
Sinal dos últimos 7 dias em cada achado de objeto com custo (job, cluster, warehouse, pipeline).

O achado é calculado sobre o período inteiro (até 90 dias). Quando o objeto custa bem menos na última semana
do que na média do período, o problema provavelmente já foi corrigido ou o objeto parou: o achado continua na
lista (o total do período é real), mas leva a marca para a pessoa conferir e marcar como resolvido.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from .engine import Ctx, money

JANELA_DIAS = 7
FRACAO_QUEDA = 0.2  # últimos 7 dias abaixo de 20% da média mensal do período: caiu


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def aplicar(findings: list[dict], rows: list[dict], ctx: Ctx, hoje: dt.date | None = None) -> int:
    """Grava `recente` nos achados com custo medido; devolve quantos caíram na última semana. Períodos curtos
    (menos de duas janelas) não distinguem a semana do período e ficam sem o sinal."""
    if ctx.dias < 2 * JANELA_DIAS:
        return 0
    idx = {(str(r["workspace_id"]), str(r["tipo"]), str(r["objeto_id"])): r for r in rows}
    desde = ((hoje or dt.date.today()) - dt.timedelta(days=JANELA_DIAS)).isoformat()
    n = 0
    for f in findings:
        r = idx.get((str(f["workspace_id"]), f["objeto_tipo"], str(f["objeto_id"])))
        if not r or _f(r.get("custo_usd")) <= 0:
            continue
        media = money(_f(r["custo_usd"]), ctx.dias, ctx.cfg)
        semana = money(_f(r.get("custo_7d_usd")), JANELA_DIAS, ctx.cfg)
        queda = semana <= FRACAO_QUEDA * media
        f["recente"] = {"dias": JANELA_DIAS, "desde": desde, "custo_mensal_periodo": media, "custo_mensal_7d": semana,
                        "queda": queda, "ativo": semana > 0 and not queda, "ultimo_dia": str(r.get("ultimo_dia") or "")}
        n += queda
    return n
