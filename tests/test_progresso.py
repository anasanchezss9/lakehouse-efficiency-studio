"""Progresso da análise: callback por check no motor, estimativa de tempo com e sem histórico e o
progresso estruturado do job do /api/scan."""

import math
import time

import pytest

import progresso
import rules
from rules.engine import Ctx, Rule
from store import MemoryStore

import adapters


class _Lenta(Rule):
    categoria = "custo"
    sql = ["c01_gasto.sql"]

    def __init__(self, cid, seg):
        self.id, self.seg = cid, seg
        self.nome = {"pt-BR": f"Regra {cid}", "en": f"Rule {cid}"}

    def run(self, runner, ctx):
        time.sleep(self.seg)
        return [], {}


def _ctx(cfg, th):
    return Ctx(cfg, th, adapters.para("gcp"), {"1": {"workspace_name": "a"}}, 30)


class _Vazio:
    def sql(self, statement, params=None, **kw):
        return []


def test_on_check_chamado_por_check_na_ordem_de_conclusao(cfg, th):
    regras = [_Lenta("R1", 0.3), _Lenta("R2", 0.0), _Lenta("R3", 0.1)]
    chamadas = []
    res = rules.run_rules(_Vazio(), _ctx(cfg, th), regras, on_check=lambda *a: chamadas.append(a))
    assert [c[0] for c in chamadas] == ["R2", "R3", "R1"], "na ordem em que terminam"
    assert [c[1] for c in chamadas] == [1, 2, 3] and all(c[2] == 3 for c in chamadas)
    assert chamadas[-1][3] >= 0.25
    assert [k for k in res["status"] if k != "PRECOS"] == ["R1", "R2", "R3"], "o resultado segue a ordem das regras"


def test_on_check_com_erro_nao_derruba_a_analise(cfg, th):
    def ruim(*a):
        raise RuntimeError("x")
    res = rules.run_rules(_Vazio(), _ctx(cfg, th), [_Lenta("R1", 0)], on_check=ruim)
    assert res["status"]["R1"]["status"] == "ok"


def test_makespan_simula_o_pool():
    assert progresso.makespan([10, 10, 10], workers=2) == 20
    assert progresso.makespan([30, 1, 1, 1], workers=2) == 30
    assert progresso.makespan([], workers=6) == 0


def _scan(fonte, segs, n_ws=2, dias=30, elapsed=None, vivo=None, origem=None):
    st = {k: {"status": "ok", "seg": v, "origem": origem or fonte} for k, v in segs.items()}
    if vivo is not None:
        st["AO_VIVO"] = {"seg": vivo, "origem": "real"}
    return {"fonte": fonte, "workspaces": [str(i) for i in range(n_ws)], "dias": dias, "status": st,
            "elapsed_s": elapsed if elapsed is not None else sum(segs.values()) + (vivo or 0)}


def test_estimativa_sem_historico_usa_padrao():
    h = progresso.historico([], "sintetico")
    e = progresso.estimar(["C01", "C02"], ["sintetico"], h, 1, 30, ao_vivo=False)
    assert e["base"] == "padrao" and e["n_analises"] == 0 and not e["referencia"]
    assert e["total_s"] == pytest.approx(progresso.makespan([progresso.SEG_PADRAO] * 2) + progresso.RESTO_PADRAO)
    assert e["passos"] == 2 + len(progresso.ETAPAS_FIXAS)


def test_primeira_analise_real_usa_a_duracao_de_referencia():
    """Ensaio de 30/11 (instalação nova, 1 workspace, C25 ligado): a estimativa padrão dava 69 s e a análise levou 317 s."""
    ids = list(progresso.REFERENCIA_REAL)
    um = progresso.estimar(ids, ["real"], progresso.historico([], "real"), 1, 30, ao_vivo=True)
    assert um["referencia"] and um["por_check"]["C25"] == progresso.REFERENCIA_REAL["C25"]
    assert um["total_s"] == pytest.approx(317, rel=0.25)
    sem_c25 = progresso.estimar(ids, ["real"], progresso.historico([], "real"), 1, 30, True, desligados={"real": ["C25"]})
    assert 100 < sem_c25["total_s"] < 230, "sem o C25: as análises reais de 1 a 3 workspaces levaram 80 a 217 s"
    todos = progresso.estimar(ids, ["real"], progresso.historico([], "real"), 200, 30, True, desligados={"real": ["C25"]})
    # Ensaio de 30/11: "todos" (200 workspaces, com o C25) levou 354 s; sem o C25, o makespan cai pouco (C09, C13).
    assert sem_c25["total_s"] < todos["total_s"] < 2.5 * sem_c25["total_s"]
    com_c25 = progresso.estimar(ids, ["real"], progresso.historico([], "real"), 200, 30, True)
    assert com_c25["total_s"] == pytest.approx(354 + 10, rel=0.25)
    for cid in progresso.REFERENCIA_REAL:
        assert cid in {r.id for r in rules.ALL_RULES}


def test_estimativa_com_historico_da_mesma_fonte_e_escala_por_workspaces():
    scans = [_scan("real", {"C01": 40, "C02": 10, "PRECOS": 2}, n_ws=1, elapsed=60, vivo=5),
             _scan("sintetico", {"C01": 1, "C02": 1}),          # outra fonte: ignorada
             _scan("real", {"C01": 60, "C02": 10, "PRECOS": 2}, n_ws=1, elapsed=80, vivo=5)]
    h = progresso.historico(scans, "real")
    assert h["n"] == 2 and h["checks"][("C01", "real")] == 50 and h["ao_vivo"] == 5
    mesmo = progresso.estimar(["C01", "C02"], ["real"], h, 1, 30, ao_vivo=True)
    assert mesmo["base"] == "historico" and mesmo["escala"] == 1
    assert mesmo["total_s"] == pytest.approx(50 + 5 + h["resto"])
    quatro = progresso.estimar(["C01", "C02"], ["real"], h, 4, 30, ao_vivo=True)
    f = 4 ** progresso.EXPOENTE_PADRAO
    assert quatro["escala"] == pytest.approx(f, abs=1e-3), "sem tamanhos variados no histórico vale o expoente padrão"
    assert quatro["por_origem"]["real"] == pytest.approx(50, rel=1e-3), "C01 e C02 têm expoente de referência 0 na fonte real"
    outro = progresso.estimar(["C99"], ["real"], progresso.historico([_scan("real", {"C99": 40}, n_ws=1)], "real"), 4, 30, False)
    assert outro["por_origem"]["real"] == pytest.approx(40 * f, rel=1e-3), "check sem referência: expoente padrão"
    assert progresso.escala(h, 10**9, 90) == progresso.ESCALA_MAX
    desl = progresso.estimar(["C01", "C02"], ["real"], h, 1, 30, ao_vivo=False, desligados={"real": ["C01"]})
    assert desl["por_origem"]["real"] == pytest.approx(10)


def test_historico_misto_por_origem():
    s = {"fonte": "misto", "workspaces": ["1"], "dias": 30, "elapsed_s": 30,
         "status": {"C01·sintetico": {"seg": 2, "origem": "sintetico"}, "C01·real": {"seg": 20, "origem": "real"}}}
    h = progresso.historico([s], "misto")
    assert h["checks"] == {("C01", "sintetico"): 2, ("C01", "real"): 20}


class _Relogio:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_eta_com_historico_desconta_o_decorrido():
    r = _Relogio()
    regras = [_Lenta("C01", 0), _Lenta("C02", 0)]
    pub = []
    p = progresso.Progresso(regras, ["real"], {"base": "historico", "total_s": 120}, pub.append, relogio=r)
    p.inicio_origem("real")
    assert pub[-1]["etapa"]["id"] == "C01" and pub[-1]["total"] == 5 and pub[-1]["feitos"] == 0
    r.t += 30
    p.check("C02", 1, 2, 30)
    snap = pub[-1]
    assert snap["feitos"] == 1 and snap["pct"] == 20 and snap["eta_s"] == 90 and snap["decorrido_s"] == 30
    assert snap["etapa"]["id"] == "C01", "o primeiro check ainda não concluído é o que está rodando"


def test_eta_sem_historico_usa_media_movel_da_execucao():
    r = _Relogio()
    regras = [_Lenta(f"C{i:02d}", 0) for i in range(13)]
    pub = []
    p = progresso.Progresso(regras, ["real"], {"base": "padrao", "total_s": 50}, pub.append, relogio=r)
    p.inicio_origem("real")
    for i in range(1, 7):
        r.t += 12
        p.check(f"C{i:02d}", i, 13, 12.0)
    snap = pub[-1]
    # 7 checks faltando × 12 s ÷ 6 em paralelo + 3 etapas fixas × 2 s
    assert snap["eta_s"] == pytest.approx(7 * 12 / 6 + 3 * 2)
    for i in (0, *range(7, 13)):
        p.check(f"C{i:02d}", 0, 13, 12.0)
    p.fixa("AO_VIVO", concluir_anterior=False)
    p.fixa("CASCATA")
    p.fixa("GRAVACAO")
    p.pular()
    assert pub[-1]["feitos"] == pub[-1]["total"] and pub[-1]["pct"] == 100 and pub[-1]["eta_s"] == 0


def _app(monkeypatch):
    import app as A
    from roles import Pessoa

    st = MemoryStore()
    monkeypatch.setattr(A, "STORE", st)
    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": Pessoa(email="t@x", id="1"))
    monkeypatch.setattr(A, "_fonte", lambda v: v or "sintetico")
    monkeypatch.setattr(A, "_tier", lambda origem: "PREMIUM")
    monkeypatch.setitem(A.STATE, "ws_por_fonte", {"sintetico": {"11": {
        "workspace_id": "11", "workspace_name": "a", "workspace_url": "", "hub": False, "executor": False, "origens": ["sintetico"]}}})
    return A, st


def test_endpoint_estimativa_e_job_publica_progresso(monkeypatch):
    A, st = _app(monkeypatch)
    e = A.scan_estimativa(None, workspaces="11", fonte="sintetico", dias=30)
    assert e["base"] == "padrao" and e["workspaces"] == 1 and e["origens"] == ["sintetico"] and e["ao_vivo_s"] == 0
    with pytest.raises(A.HTTPException):
        A.scan_estimativa(None, workspaces="abc", fonte="sintetico", dias=30)

    monkeypatch.setattr(A, "READER", _Vazio())
    jid = A.scan(A.ScanIn(workspaces=["11"], dias=30, fonte="sintetico"), None)["job_id"]
    for _ in range(200):
        if A._jobs[jid]["state"] != "running":
            break
        time.sleep(0.05)
    j = A._jobs[jid]
    assert j["state"] == "done", j.get("error")
    p = j["progresso"]
    assert p["feitos"] == p["total"] == len(rules.ALL_RULES) + 3 and p["pct"] == 100
    assert j["progress"] == f"{p['total']}/{p['total']}", "texto mantido para compatibilidade"
    assert {"feitos", "total", "etapa", "pct", "eta_s", "decorrido_s"} <= set(p)

    # Com a análise gravada, a próxima estimativa usa o histórico da fonte.
    e2 = A.scan_estimativa(None, workspaces="11", fonte="sintetico", dias=30)
    assert e2["base"] == "historico" and e2["n_analises"] == 1 and e2["cobertura"] == 1
    assert A.scan_estimativa(None, workspaces="11", fonte="real", dias=30)["base"] == "padrao", "histórico é por fonte"


def test_leitura_do_job_atualiza_decorrido_entre_checks(monkeypatch):
    import app as A

    monkeypatch.setattr(A, "pessoa", lambda request, papel="usuario": None)
    r = _Relogio()
    saida = {}

    def fn(publicar):
        p = progresso.Progresso([_Lenta("C01", 0)], ["real"], {"base": "historico", "total_s": 60}, publicar, relogio=r)
        p.inicio_origem("real")
        saida["pronto"] = True
        while not saida.get("fim"):
            time.sleep(0.01)
        return {}

    jid = A._start(fn, com_progresso=True)["job_id"]
    while not saida.get("pronto"):
        time.sleep(0.01)
    assert A.job(jid, None)["progresso"]["decorrido_s"] == 0
    r.t += 25
    j = A.job(jid, None)
    assert j["progresso"]["decorrido_s"] == 25 and j["progresso"]["eta_s"] == 35
    assert "_vivo" not in j
    saida["fim"] = True


# ----------------------------------------------------------------------------- calibração das análises grandes
# Durações medidas no demo (workspace de demo, fonte real, 26-27/11): 1 workspace ~100 s; "todos" (200) 314 s, com o C13 em
# 248 s, o C41 em 120 s e o C07 em 91 s (o C09 estourou e saiu do exemplo).
PEQUENA = {"C07": 45, "C13": 45, "C19": 35, "C32": 33, "C41": 15, "C06": 28, "C02": 20, "C40": 30}
GRANDE = {"C07": 91, "C13": 248, "C19": 40, "C32": 47, "C41": 120, "C06": 30, "C02": 25, "C40": 53}
CHECKS = list(PEQUENA)


def _real(segs, n_ws, elapsed, **kw):
    return {**_scan("real", segs, n_ws=n_ws, elapsed=elapsed), **kw}


def test_analise_grande_nao_fica_subestimada_so_com_historico_pequeno():
    h = progresso.historico([_real(PEQUENA, 1, 100) for _ in range(5)], "real")
    e = progresso.estimar(CHECKS, ["real"], h, 200, 30, ao_vivo=False)
    antigo = progresso.makespan([v * 3.0 for v in PEQUENA.values()]) + 100 - progresso.makespan(list(PEQUENA.values()))
    assert e["escala"] > 3.0, "sem o teto antigo de 3×"
    assert e["total_s"] > antigo and e["total_s"] >= 0.8 * 314, (e["total_s"], antigo)


def test_analise_grande_no_historico_calibra_a_proxima_grande():
    scans = [_real(GRANDE, 200, 314)] + [_real(PEQUENA, 1, 100) for _ in range(14)]
    h = progresso.historico(scans, "real")
    assert h["n"] == progresso.MAX_ANALISES + 1, "a análise grande mais antiga continua no histórico"
    e = progresso.estimar(CHECKS, ["real"], h, 200, 30, ao_vivo=False)
    assert e["total_s"] == pytest.approx(314, rel=0.15)
    assert e["expoentes_check"] == len(CHECKS), "expoente por check com tamanhos 200× diferentes"
    assert e["por_check"]["C13"] == pytest.approx(248, rel=0.1) and e["por_check"]["C02"] < 40
    um = progresso.estimar(CHECKS, ["real"], h, 1, 30, ao_vivo=False)
    assert um["total_s"] == pytest.approx(100, rel=0.15), "e a de 1 workspace continua certa"


def test_expoente_por_check_sai_do_historico():
    h = progresso.historico([_real({"C13": 45}, 1, 60), _real({"C13": 248}, 200, 260)], "real")
    analises, tam, _, base = progresso._base(h, 200, None)
    _, por_check = progresso._expoentes(analises, tam)
    assert base == "workspaces"
    assert por_check[("C13", "real")] == pytest.approx(math.log(248 / 45) / math.log(200), abs=0.01)


def test_calibracao_pela_razao_real_sobre_estimado_das_parecidas():
    est = {"total_s": 200, "modelo": progresso.MODELO_ETA}
    scans = [_real(GRANDE, 200, 300, estimativa=est), _real(GRANDE, 180, 310, estimativa=est),
             _real(PEQUENA, 1, 100, estimativa={"total_s": 50, "modelo": progresso.MODELO_ETA}),   # outro tamanho
             _real(GRANDE, 200, 900, estimativa={"total_s": 100, "modelo": 1})]                    # modelo antigo
    h = progresso.historico(scans, "real")
    k, n = progresso.calibracao(h, 200, None)
    assert n == 2 and k == pytest.approx(1.525, abs=0.01)
    sem = progresso.estimar(CHECKS, ["real"], {**h, "analises": [{**a, "estimativa": None} for a in h["analises"]]}, 200, 30, False)
    com = progresso.estimar(CHECKS, ["real"], h, 200, 30, False)
    assert com["calibracao"] == k and com["total_s"] == pytest.approx(sem["total_s"] * k, rel=1e-3)
    assert progresso.calibracao(h, 200, None)[0] <= progresso.CALIBRACAO_MAX


def test_volume_substitui_o_numero_de_workspaces_quando_medido():
    vol = lambda b, a: {"billing": b, "audit": a}
    scans = [_real(PEQUENA, 1, 100, volume=vol(1_000, 9_000)) for _ in range(3)]
    h = progresso.historico(scans, "real")
    pouco = progresso.estimar(CHECKS, ["real"], h, 50, 30, False, volume=vol(1_000, 9_000))
    muito = progresso.estimar(CHECKS, ["real"], h, 50, 30, False, volume=vol(100_000, 900_000))
    assert pouco["tamanho"] == muito["tamanho"] == "volume"
    assert pouco["escala"] == pytest.approx(1.0), "50 workspaces com o mesmo volume de 1 não escalam"
    assert muito["escala"] == pytest.approx(100 ** progresso.EXPOENTE_PADRAO, rel=1e-3)
    sem = progresso.estimar(CHECKS, ["real"], h, 50, 30, False)
    assert sem["tamanho"] == "workspaces", "sem volume da nova, vale o nº de workspaces"


def test_checks_que_rodam_antes_do_pool_somam_em_serie():
    assert set(progresso.ANTES) == {r.id for r in rules.ALL_RULES if getattr(r, "antes", False)}
    h = progresso.historico([_real({"C39": 30, "C01": 30, "C02": 30}, 1, 70)], "real")
    e = progresso.estimar(["C39", "C01", "C02"], ["real"], h, 1, 30, False)
    assert e["por_origem"]["real"] == pytest.approx(60), "C39 em série + C01 e C02 em paralelo"


def test_eta_acompanha_o_ritmo_real_dos_checks():
    r = _Relogio()
    regras = [_Lenta(f"C{i:02d}", 0) for i in range(6)]
    pc = {f"C{i:02d}": 10.0 for i in range(6)}
    pub = []
    p = progresso.Progresso(regras, ["real"], {"base": "historico", "total_s": 60, "por_check": pc}, pub.append, relogio=r)
    p.inicio_origem("real")
    for i in range(3):
        r.t += 20
        p.check(f"C{i:02d}", i + 1, 6, 20.0)        # cada check levou o dobro do estimado
    assert p.ritmo() == pytest.approx(2.0)
    assert pub[-1]["eta_s"] == pytest.approx(60 * 2 - 60), "o restante sobe com o ritmo, em vez de zerar"


def test_store_guarda_historico_leve_para_o_eta():
    st = MemoryStore()
    for i in range(40):
        st.save_scan({"scan_id": str(i), "fonte": "real", "workspaces": ["1"], "dias": 30, "elapsed_s": 10, "status": {},
                      "findings": [], "estimativa": {"total_s": 9, "modelo": 2}, "volume": None})
    assert len(st.scans) == 15 and len(st.historico) == 30
    assert set(st.historico[0]) == set(__import__("store").CHAVES_ETA) and "findings" not in st.historico[0]
