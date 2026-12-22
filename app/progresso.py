"""
Progresso e tempo estimado da análise.

O total de passos é o nº de checks × nº de origens mais as etapas fixas (estado ao vivo, cascata e
gravação). A estimativa usa a duração de cada check nas análises anteriores da mesma fonte
(status[cid].seg), simulando a execução em paralelo do motor (MAX_WORKERS consultas ao mesmo tempo;
os checks que rodam antes do pool, como o C39, somam em série).

Tamanho da análise: o volume das fontes nos workspaces escolhidos (linhas de billing e de audit,
quando o app já mediu) ou, sem volume, o nº de workspaces. Cada análise anterior é escalada do seu
próprio tamanho para o da nova por (tamanho novo ÷ tamanho dela) ^ expoente × raiz da razão de dias,
e as de tamanho parecido pesam mais. O expoente de cada check sai do histórico quando há análises de
tamanhos bem diferentes (os checks que varrem o audit crescem com os workspaces; os outros quase não);
sem isso, vale o expoente global da duração total ou o padrão 0,25 (as consultas varrem as mesmas system
tables e só o filtro muda, então o tempo cresce bem menos que linearmente). Por fim, a
razão real ÷ estimado das últimas análises de tamanho parecido corrige o que o modelo não vê (fila no
warehouse, consultas que disputam o mesmo cluster). Sem histórico, vale a média móvel dos checks já
concluídos na execução em curso (na fonte real, a duração de referência de cada check, medida numa conta real);
durante a análise, o tempo restante acompanha o ritmo real dos checks.
"""

from __future__ import annotations

import heapq
import math
import statistics
import threading
import time
from typing import Any, Callable

from rules.engine import MAX_WORKERS, tx

SEG_PADRAO = 8.0          # duração por check sem histórico (antes do primeiro check terminar)
RESTO_PADRAO = 5.0        # preços, tier, cascata e gravação sem histórico
MAX_ANALISES = 12         # análises anteriores mais recentes consideradas
MAIORES_GUARDADAS = 3     # e as maiores mais antigas, para calibrar as análises grandes
VOLUME_MIN_ANALISES = 3   # análises com volume medido para trocar o nº de workspaces pelo volume
ESCALA_MIN, ESCALA_MAX = 0.3, 40.0
# Padrão sem histórico de tamanhos variados, medido no demo: de 1 para 200 workspaces a análise foi ~3× (com a
# gravação) e os checks que varrem o audit, até 5,5×; 200^0,25 = 3,8.
EXPOENTE_PADRAO, EXPOENTE_MIN, EXPOENTE_MAX = 0.25, 0.1, 1.0
CALIBRACAO_MIN, CALIBRACAO_MAX = 0.8, 2.0
PARECIDO = math.log(4)    # tamanhos até 4× um do outro são "parecidos" para a calibração
MODELO_ETA = 2            # versão do modelo gravada com a estimativa (a calibração só compara a mesma versão)
ANTES = ("C39",)          # checks que o motor roda antes do pool (em série)
# Duração de referência (s) de cada check na fonte real, 1 workspace e 30 dias: mediana das análises reais da
# instância de demonstração (26-30/11/2026, warehouse serverless). Vale na primeira análise de uma instalação, antes
# de haver histórico, escalada pelo nº de workspaces com o expoente padrão. O C25 varre o information_schema inteiro.
REFERENCIA_REAL = {
    "C01": 5, "C02": 16, "C03": 10, "C04": 9, "C05": 8, "C06": 22, "C07": 43, "C09": 8, "C10": 11, "C12": 8, "C13": 39,
    "C14": 12, "C15": 8, "C16": 12, "C18": 18, "C19": 35, "C21": 8, "C24": 4, "C25": 224, "C32": 25, "C33": 24, "C34": 23,
    "C35": 24, "C36": 6, "C38": 14, "C39": 12, "C40": 32, "C41": 35, "C42": 29, "C43": 30, "C44": 13, "C45": 78, "C46": 60, "C61": 33,
}
# Expoente de referência por check na fonte real: ensaio de 30/11 (instalação nova, 1 × 200 workspaces na mesma conta).
# Vale quando o histórico ainda não tem tamanhos variados para aprender o do check; ausente, vale o padrão.
EXPOENTE_REFERENCIA = {
    "C01": 0, "C02": 0, "C03": 0, "C04": 0, "C05": 0, "C06": 0, "C07": 0.05, "C09": 0.7, "C10": 0, "C12": 0, "C13": 0.25,
    "C14": 0, "C15": 0, "C16": 0, "C18": 0.07, "C19": 0.05, "C21": 0.06, "C24": 0, "C25": 0, "C32": 0, "C33": 0, "C34": 0,
    "C35": 0.26, "C36": 0.11, "C38": 0.07, "C39": 0, "C40": 0.09, "C41": 0.1, "C42": 0, "C43": 0.25, "C44": 0.18, "C45": 0.1, "C61": 0,
}
RESTO_REAL = 21.0         # preços, tier, cascata e gravação na fonte real (mediana medida, com a gravação)

ETAPAS_FIXAS = {
    "AO_VIVO": tx("Estado atual pela API", "Current state from the API"),
    "CASCATA": tx("Cascata e matriz", "Cascade and matrix"),
    "GRAVACAO": tx("Gravação da análise", "Saving the scan"),
}


def makespan(duracoes: list[float], workers: int = MAX_WORKERS) -> float:
    """Tempo de parede de checks submetidos em ordem a um pool de `workers` (como o ThreadPoolExecutor)."""
    livres = [0.0] * max(workers, 1)
    for d in duracoes:
        t = heapq.heappop(livres)
        heapq.heappush(livres, t + max(d, 0.0))
    return max(livres) if duracoes else 0.0


def volume_total(volume: dict | None) -> float | None:
    """Índice de tamanho pelo volume medido: linhas de billing + linhas de audit dos workspaces da análise."""
    if not volume:
        return None
    v = float(volume.get("billing") or 0) + float(volume.get("audit") or 0)
    return v if v > 0 else None


def historico(scans: list[dict], fonte: str) -> dict[str, Any]:
    """Durações das análises anteriores da fonte, cada uma com o seu tamanho (nº de workspaces, volume e dias);
    mais as medianas por (check, origem), estado ao vivo e o resto (preços, cascata e a gravação, medida à parte). Entram as últimas
    MAX_ANALISES e, mesmo que mais antigas, as MAIORES_GUARDADAS maiores, que calibram as análises grandes."""
    todas = [s for s in scans if (s.get("fonte") or "sintetico") == fonte and s.get("status")]
    if not todas:
        return {"n": 0}
    recentes = todas[-MAX_ANALISES:]
    teto = max(len(s.get("workspaces") or []) for s in recentes)
    maiores = sorted((s for s in todas[:-MAX_ANALISES] if len(s.get("workspaces") or []) > teto),
                     key=lambda s: -len(s.get("workspaces") or []))[:MAIORES_GUARDADAS]
    analises = []
    for s in maiores + recentes:
        origens: dict[str, list[float]] = {}
        checks: dict[tuple[str, str], float] = {}
        serie = 0.0
        for k, st in s["status"].items():
            cid, origem = k.split("·")[0], st.get("origem") or fonte
            seg = float(st.get("seg") or 0)
            if cid in ("AO_VIVO", "PRECOS"):
                continue
            checks[(cid, origem)] = seg
            if cid in ANTES:
                serie += seg
            else:
                origens.setdefault(origem, []).append(seg)
        paralelo = sum(makespan(v) for v in origens.values()) + serie
        precos = sum(float(st.get("seg") or 0) for k, st in s["status"].items() if k.split("·")[0] == "PRECOS")
        vivo = (s.get("status", {}).get("AO_VIVO") or {}).get("seg")
        elapsed = float(s.get("elapsed_s") or 0)
        resto = max(elapsed - paralelo - float(vivo or 0) - precos, 0.0) + precos + float(s.get("gravacao_s") or 0) if elapsed else None
        analises.append({"checks": checks, "ao_vivo": float(vivo) if vivo is not None else None, "resto": resto,
                         "elapsed": elapsed, "n_ws": len([w for w in (s.get("workspaces") or []) if w]) or 1,
                         "dias": int(s.get("dias") or 30), "volume": s.get("volume"), "estimativa": s.get("estimativa")})
    por_check: dict[tuple[str, str], list[float]] = {}
    for a in analises:
        for k, v in a["checks"].items():
            por_check.setdefault(k, []).append(v)
    vivos = [a["ao_vivo"] for a in analises if a["ao_vivo"] is not None]
    restos = [a["resto"] for a in analises if a["resto"] is not None]
    ultima = recentes[-1]
    return {"n": len(analises), "analises": analises, "checks": {k: statistics.median(v) for k, v in por_check.items()},
            "ao_vivo": statistics.median(vivos) if vivos else None,
            "resto": statistics.median(restos) if restos else RESTO_PADRAO,
            "n_ws": len(ultima.get("workspaces") or []) or 1, "dias": int(ultima.get("dias") or 30)}


def _base(hist: dict, n_ws: int, volume: dict | None) -> tuple[list[dict], list[float], float, str]:
    """Análises usadas, o tamanho de cada uma e o da nova, na mesma medida: o volume quando a nova e pelo menos
    VOLUME_MIN_ANALISES anteriores têm volume (só essas entram), senão o nº de workspaces."""
    analises = hist.get("analises") or []
    vt = volume_total(volume)
    com_vol = [a for a in analises if volume_total(a.get("volume"))]
    if vt and len(com_vol) >= VOLUME_MIN_ANALISES:
        return com_vol, [volume_total(a["volume"]) or 1.0 for a in com_vol], vt, "volume"
    return analises, [float(a["n_ws"]) for a in analises], float(max(n_ws, 1)), "workspaces"


def inclinacao(pts: list[tuple[float, float]], minimo: float, maximo: float) -> float | None:
    """Expoente de y ~ tamanho^p por mínimos quadrados em log-log, se os tamanhos variam pelo menos 4×."""
    pts = [(math.log(s), math.log(y)) for s, y in pts if s > 0 and y > 0]
    if len(pts) < 2:
        return None
    xs = [x for x, _ in pts]
    if max(xs) - min(xs) < PARECIDO:
        return None
    mx, my = statistics.fmean(xs), statistics.fmean(y for _, y in pts)
    b = sum((x - mx) * (y - my) for x, y in pts) / sum((x - mx) ** 2 for x in xs)
    return round(min(max(b, minimo), maximo), 3)


def _expoentes(analises: list[dict], tamanhos: list[float]) -> tuple[float, dict[tuple[str, str], float]]:
    """Expoente global (pela duração total) e por check (pela duração do check), normalizados por raiz dos dias.
    Cada check escala do seu jeito: os que varrem o audit crescem com os workspaces, os de configuração quase não."""
    glob = inclinacao([(s, a["elapsed"] / math.sqrt(max(a["dias"], 1))) for a, s in zip(analises, tamanhos) if a["elapsed"]],
                      EXPOENTE_MIN, EXPOENTE_MAX)
    glob = EXPOENTE_PADRAO if glob is None else glob
    pontos: dict[tuple[str, str], list[tuple[float, float]]] = {}
    for a, s in zip(analises, tamanhos):
        for k, seg in a["checks"].items():
            if seg >= 1:
                pontos.setdefault(k, []).append((s, seg / math.sqrt(max(a["dias"], 1))))
    por_check = {k: p for k, v in pontos.items() if (p := inclinacao(v, 0.0, EXPOENTE_MAX)) is not None}
    return glob, por_check


def _fator(s_dela: float, s_alvo: float, dias_dela: int, dias: int, p: float) -> float:
    f = (s_alvo / max(s_dela, 1e-9)) ** p * (max(dias, 1) / max(dias_dela, 1)) ** 0.5
    return min(max(f, ESCALA_MIN), ESCALA_MAX)


def _peso(s_dela: float, s_alvo: float) -> float:
    """Análises de tamanho parecido com a nova pesam mais (1 no mesmo tamanho, ~0,03 a 200×)."""
    return 1.0 / (1.0 + abs(math.log(s_alvo / max(s_dela, 1e-9)))) ** 2


def _media_ponderada(vals: list[tuple[float, float]]) -> float | None:
    tot = sum(w for _, w in vals)
    return sum(v * w for v, w in vals) / tot if tot else None


def escala(hist: dict, n_ws: int, dias: int, volume: dict | None = None) -> float:
    """Fator médio (ponderado pela semelhança, com o expoente global) entre as análises anteriores e a nova."""
    if not hist.get("n"):
        return 1.0
    analises, tam, alvo, _ = _base(hist, n_ws, volume)
    p, _ = _expoentes(analises, tam)
    fw = [(_fator(s, alvo, a["dias"], dias, p), _peso(s, alvo)) for a, s in zip(analises, tam)]
    return round(_media_ponderada(fw) or 1.0, 3)


def calibracao(hist: dict, n_ws: int, volume: dict | None) -> tuple[float, int]:
    """Razão real ÷ estimado (mediana) das análises anteriores de tamanho parecido estimadas com este modelo."""
    analises, tam, alvo, _ = _base(hist, n_ws, volume)
    razoes = []
    for a, s in zip(analises, tam):
        e = a.get("estimativa") or {}
        if e.get("modelo") != MODELO_ETA or not e.get("total_s") or not a["elapsed"]:
            continue
        if abs(math.log(alvo / max(s, 1e-9))) <= PARECIDO:
            razoes.append(a["elapsed"] / float(e["total_s"]))
    if not razoes:
        return 1.0, 0
    return round(min(max(statistics.median(razoes), CALIBRACAO_MIN), CALIBRACAO_MAX), 3), len(razoes)


def estimar(check_ids: list[str], origens: list[str], hist: dict, n_ws: int, dias: int, ao_vivo: bool,
            desligados: dict[str, list[str]] | None = None, volume: dict | None = None) -> dict[str, Any]:
    """Tempo total estimado (s) de uma análise, antes de rodar."""
    desligados = desligados or {}
    analises, tam, alvo, base_tam = _base(hist, n_ws, volume)
    p, p_check = _expoentes(analises, tam)
    pesos = [_peso(s, alvo) for s in tam]
    por_origem: dict[str, float] = {}
    por_check: dict[str, float] = {}
    com_hist, com_ref = 0, 0
    for o in origens:
        durs, serie = [], 0.0
        for cid in check_ids:
            if cid in (desligados.get(o) or []):
                d = 0.0
            else:
                pc = p_check.get((cid, o), EXPOENTE_REFERENCIA.get(cid, p) if o == "real" else p)
                obs = [(a["checks"][(cid, o)] * _fator(s, alvo, a["dias"], dias, pc), w)
                       for a, s, w in zip(analises, tam, pesos) if (cid, o) in a["checks"]]
                d = _media_ponderada(obs) if obs else None
                com_hist += d is not None
                if d is None:
                    ref = REFERENCIA_REAL.get(cid) if o == "real" else None
                    d = ref * _fator(1, max(n_ws, 1), 30, dias, EXPOENTE_REFERENCIA.get(cid, p)) if ref else SEG_PADRAO
                    com_ref += bool(ref)
            por_check[f"{cid}·{o}" if len(origens) > 1 else cid] = round(d, 1)
            if cid in ANTES:
                serie += d
            else:
                durs.append(d)
        por_origem[o] = makespan(durs) + serie
    vivos = [(a["ao_vivo"], w) for a, w in zip(analises, pesos) if a["ao_vivo"] is not None]
    vivo = ((_media_ponderada(vivos) or SEG_PADRAO) if ao_vivo else 0.0)
    restos = [(a["resto"] * _fator(s, alvo, a["dias"], dias, p), w) for a, s, w in zip(analises, tam, pesos) if a["resto"] is not None]
    resto = _media_ponderada(restos) if restos else (RESTO_REAL if "real" in origens else RESTO_PADRAO)
    k, n_cal = calibracao(hist, n_ws, volume)
    total = (sum(por_origem.values()) + vivo + resto) * k
    return {"total_s": round(total, 1), "por_origem": {kk: round(v, 1) for kk, v in por_origem.items()},
            "ao_vivo_s": round(vivo, 1), "resto_s": round(resto, 1), "base": "historico" if hist.get("n") else "padrao",
            "n_analises": hist.get("n", 0), "escala": escala(hist, n_ws, dias, volume), "expoente": p,
            "expoentes_check": len(p_check), "calibracao": k, "n_calibracao": n_cal, "tamanho": base_tam,
            "volume": volume, "por_check": por_check, "modelo": MODELO_ETA, "referencia": com_ref > 0,
            "cobertura": round(com_hist / max(len(check_ids) * len(origens), 1), 2),
            "passos": len(check_ids) * len(origens) + len(ETAPAS_FIXAS)}


class Progresso:
    """Estado do job de análise: passos feitos, etapa atual e tempo restante."""

    def __init__(self, rules: list, origens: list[str], estimativa: dict, publicar: Callable[[dict], None],
                 relogio: Callable[[], float] = time.time):
        self.rules, self.origens, self.est, self.publicar, self.relogio = rules, origens, estimativa, publicar, relogio
        self.t0 = relogio()
        self.total = len(rules) * len(origens) + len(ETAPAS_FIXAS)
        self.feitos = 0
        self.segs: list[float] = []
        self.origem: str | None = None
        self.feitos_origem: set[str] = set()
        # Ritmo: duração real ÷ estimada dos checks já concluídos (corrige o restante durante a análise).
        self.real_feito, self.esperado_feito, self.n_ritmo = 0.0, 0.0, 0
        self.etapa: dict | None = None
        self._lock = threading.Lock()
        if hasattr(publicar, "ao_vivo"):
            publicar.ao_vivo(self.snapshot)

    def inicio_origem(self, origem: str) -> None:
        with self._lock:
            self.origem, self.feitos_origem = origem, set()
            self._etapa_check()
        self._publicar()

    def pular_origem(self) -> None:
        """Origem sem workspaces na seleção: os checks dela não rodam."""
        with self._lock:
            self.feitos += len(self.rules)
        self._publicar()

    def check(self, cid: str, idx: int, total: int, seg: float) -> None:
        with self._lock:
            self.feitos += 1
            self.feitos_origem.add(cid)
            if seg > 0:
                self.segs.append(seg)
            pc = self.est.get("por_check") or {}
            esperado = pc.get(f"{cid}·{self.origem}", pc.get(cid))
            if esperado and esperado > 0:
                self.real_feito += max(seg, 0.0)
                self.esperado_feito += esperado
                self.n_ritmo += 1
            self._etapa_check()
        self._publicar()

    RITMO_MIN, RITMO_MAX, RITMO_CHECKS = 0.7, 3.0, 3

    def ritmo(self) -> float:
        """Real ÷ estimado dos checks concluídos, depois de alguns checks e de ~15% da duração esperada."""
        soma = sum((self.est.get("por_check") or {}).values())
        if self.n_ritmo < self.RITMO_CHECKS or not soma or self.esperado_feito < 0.15 * soma:
            return 1.0
        return min(max(self.real_feito / self.esperado_feito, self.RITMO_MIN), self.RITMO_MAX)

    def fixa(self, etapa: str, concluir_anterior: bool = True) -> None:
        with self._lock:
            if concluir_anterior and self.etapa and self.etapa["id"] in ETAPAS_FIXAS:
                self.feitos += 1
            self.etapa = {"id": etapa, "nome": ETAPAS_FIXAS[etapa], "origem": None}
        self._publicar()

    def pular(self, n: int = 1) -> None:
        with self._lock:
            self.feitos += n
        self._publicar()

    def _etapa_check(self) -> None:
        # O pool recebe os checks em ordem: o primeiro ainda não concluído está rodando.
        r = next((r for r in self.rules if r.id not in self.feitos_origem), None)
        self.etapa = {"id": r.id, "nome": r.nome, "origem": self.origem} if r else None

    def eta(self, decorrido: float) -> float:
        faltam = self.total - self.feitos
        if faltam <= 0:
            return 0.0
        if self.est.get("base") == "historico" or self.est.get("referencia"):
            restante = self.est["total_s"] * self.ritmo() - decorrido
            if restante > 0:
                return restante
        # Média móvel desta execução: checks que faltam × duração média ÷ paralelismo, mais o resto fixo.
        media = statistics.fmean(self.segs[-12:]) if self.segs else SEG_PADRAO
        checks_faltando = max(faltam - len(ETAPAS_FIXAS), 0)
        return checks_faltando * media / MAX_WORKERS + min(faltam, len(ETAPAS_FIXAS)) * 2.0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            decorrido = self.relogio() - self.t0
            feitos = min(self.feitos, self.total)
            return {"feitos": feitos, "total": self.total, "etapa": self.etapa,
                    "pct": round(100 * feitos / self.total, 1) if self.total else 0.0,
                    "eta_s": round(self.eta(decorrido), 1), "decorrido_s": round(decorrido, 1),
                    "estimativa_s": self.est.get("total_s"), "base": self.est.get("base")}

    def _publicar(self) -> None:
        self.publicar(self.snapshot())
