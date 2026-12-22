"""
Lakehouse Efficiency Studio: análise de custo, performance, governança e engenharia do
ambiente Databricks a partir das system tables, com explicação por IA e dois modos de
correção (passo a passo ou aplicar automaticamente com dry-run, aprovação e reversão).

Trabalhos demorados (scan, IA, guias) rodam em thread e a interface consulta /api/jobs/{id}.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import time
import uuid
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import actions
import adapters
import ai
import catalogo
import config as config_mod
import custo_app
import guides
import roles
import rules
from rules.cascata import cascata
from rules.matriz import matriz
from rules import recente as recente_mod
import live
import pacote
import progresso
import tracing
import sources
from core import VERSION, DatabricksError, Reader, executor_from_env, hub_host, norm_host
from store import MAX_TABELAS_GRAVADAS, DeltaStore, MemoryStore, cortar_por_ws, ordem_tabelas, somar_totais, totais_tabelas

APP_DIR = os.path.dirname(os.path.abspath(__file__))

CFG = config_mod.get()
TH = config_mod.thresholds_com(CFG)
ADAPTER = adapters.para(CFG["cloud"])
# Dados reais (system tables e API do hub) seguem a cloud real do workspace, não a do preset de demo.
ADAPTER_REAL = adapters.para(adapters.cloud_do_host(CFG.get("workspace_hub", "")) if CFG["modo"] == "demo" else CFG["cloud"])
READER = Reader(CFG.get("warehouse_id", ""), CFG.get("llm_endpoint", ""))
EXECUTOR = executor_from_env(CFG)
STORE: MemoryStore = DeltaStore(READER, CFG) if os.getenv("LES_STORE", "delta") == "delta" else MemoryStore()
STATE: dict[str, Any] = {"store_ok": False, "store_erro": "", "ws_por_fonte": {}}
MOTOR = actions.Motor(CFG, STORE, READER.api_at, EXECUTOR, hub_host() or CFG.get("workspace_hub", ""))

app = FastAPI(title="Lakehouse Efficiency Studio", version=VERSION)
_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()
_cache_ia: dict[tuple[str, ...], dict] = {}


CARGA_PRONTA = threading.Event()
RECARGA_INTERVALO_S = 60  # recarga sob demanda: no máximo uma tentativa por fonte nesse intervalo
_recarga_lock = threading.Lock()
_ultima_recarga: dict[str, float] = {}


def _init_store() -> None:
    if not isinstance(STORE, DeltaStore):
        STATE["store_ok"] = True
        CARGA_PRONTA.set()
        return
    try:
        STORE.migrate()
        STATE["store_ok"] = True
    except Exception as e:  # noqa: BLE001 - a interface mostra o erro na Saúde
        STATE["store_erro"] = getattr(e, "message", str(e))[:400]
    try:
        # Uma parte que falha (mudanças, auditoria, análises, achados...) não impede as outras: ver STORE.carga.
        STORE.load()
        _aplicar_ajustes()
        if STATE["store_ok"]:
            STATE["store_erro"] = STORE.erro_carga()
    except Exception as e:  # noqa: BLE001
        STATE["store_erro"] = getattr(e, "message", str(e))[:400]
    finally:
        CARGA_PRONTA.set()


def _recarregar_fonte(fonte: str) -> None:
    """Sem análise da fonte em memória e com a carga na partida incompleta: tenta de novo só aquela fonte.
    Uma tentativa por vez (as outras requisições esperam a mesma) e no máximo uma por minuto por fonte."""
    if not isinstance(STORE, DeltaStore) or fonte == pacote.FONTE_IMPORTADO:
        return
    if not CARGA_PRONTA.wait(timeout=25) or STORE.carga.get("ok"):
        return
    with _recarga_lock:
        if STORE.latest_scan(fonte) or time.time() - _ultima_recarga.get(fonte, 0) < RECARGA_INTERVALO_S:
            return
        _ultima_recarga[fonte] = time.time()
        STORE.load([fonte])
        STATE["store_erro"] = STORE.erro_carga() if STATE["store_ok"] else STATE["store_erro"]


def _carga_info() -> dict[str, Any]:
    if not isinstance(STORE, DeltaStore):
        return {"feita": True, "ok": True, "erros": {}}
    return {**STORE.carga, "feita": CARGA_PRONTA.is_set(), "erro": STORE.erro_carga() or (STATE["store_erro"] if not STATE["store_ok"] else "")}


def _aplicar_ajustes() -> None:
    for chave, valor in STORE.config_atual().items():
        try:
            config_mod.aplicar_ajuste(CFG, TH, chave, config_mod.validar(CFG, TH, chave, valor))
        except (ValueError, KeyError) as e:
            STATE.setdefault("ajustes_ignorados", []).append(f"{chave}: {e}")


threading.Thread(target=_init_store, daemon=True).start()


@app.middleware("http")
async def headers_seguranca(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Cache-Control"] = resp.headers.get("Cache-Control", "no-store") if request.url.path.startswith("/api") else \
        resp.headers.get("Cache-Control", "")
    return resp


# --------------------------------------------------------------------------- identidade

def pessoa(request: Request, papel: str = "usuario") -> roles.Pessoa:
    p = roles.resolve(request.headers, CFG, READER)
    if papel not in p.papeis:
        grupo = {"usuario": CFG["grupos"]["usuarios"], "aprovador": CFG["grupos"]["aprovadores"],
                 "admin": CFG["grupos"]["admins"]}[papel]
        raise HTTPException(403, f"Acesso restrito ao grupo {grupo}.")
    return p


def _start(fn: Callable[..., Any], com_progresso: bool = False) -> dict[str, str]:
    """Roda `fn` em thread. Com `com_progresso`, `fn` recebe `publicar(dict)`, que grava o progresso
    estruturado em `progresso` e o texto "feitos/total" em `progress` (compatibilidade)."""
    jid = uuid.uuid4().hex[:12]
    with _jobs_lock:
        if len(_jobs) > 200:
            for k in sorted(_jobs, key=lambda k: _jobs[k]["t"])[:50]:
                _jobs.pop(k, None)
        _jobs[jid] = {"state": "running", "t": time.time(), "progress": ""}

    def publicar(p: dict) -> None:
        _jobs[jid].update(progresso=p, progress=f"{p['feitos']}/{p['total']}")

    # Leitura ao vivo do progresso (decorrido e tempo restante andam entre um check e outro).
    publicar.ao_vivo = lambda snap: _jobs[jid].__setitem__("_vivo", snap)  # type: ignore[attr-defined]

    def run():
        try:
            _jobs[jid].update(state="done", result=fn(publicar) if com_progresso else fn())
        except (DatabricksError, ValueError, KeyError) as e:
            _jobs[jid].update(state="error", error=getattr(e, "message", str(e)))
        except Exception as e:  # noqa: BLE001
            _jobs[jid].update(state="error", error=f"{type(e).__name__}: {e}")

    threading.Thread(target=run, daemon=True).start()
    return {"job_id": jid}


@app.get("/api/jobs/{jid}")
def job(jid: str, request: Request):
    pessoa(request)
    j = _jobs.get(jid)
    if not j:
        raise HTTPException(404, "Trabalho não encontrado (o app pode ter reiniciado).")
    out = {k: v for k, v in j.items() if k != "t" and not k.startswith("_")}
    if j.get("state") == "running" and j.get("_vivo"):
        out["progresso"] = j["_vivo"]()
    return out


# --------------------------------------------------------------------------- configuração

@app.get("/api/config")
def get_config(request: Request):
    p = roles.resolve(request.headers, CFG, READER)
    ultimas = [{"ts": a["ts"], "evento": a["evento"], "change_id": a["change_id"], "pessoa": a["pessoa_email"]}
               for a in STORE.list_audit(50) if a["evento"] in ("aplicada", "revertida", "falhou", "bloqueada")][:5]
    scan = STORE.latest_scan()
    return {
        "versao": VERSION, "config": {**config_mod.public_view(CFG), "fontes_disponiveis": _fontes()}, "pessoa": p.public(),
        "importado": (STATE.get("importado") or {}).get("meta"),
        "adaptador": {"cloud": ADAPTER.cloud, "nome": ADAPTER.nome},
        "status": {"sp_leitor": READER.identity, "sp_executor": EXECUTOR.client_id or "",
                   "executor_configurado": EXECUTOR.configured, "store_ok": STATE["store_ok"],
                   "n_workspaces": len(scan["workspaces"]) if scan else None, "ultimas_acoes": ultimas,
                   "escopos": ["iam.current-user:read", "iam.access-control:read"],
                   "token_identidade": bool(request.headers.get("X-Forwarded-Access-Token"))},
    }


def _ws_conhecidos() -> dict[str, dict]:
    """Workspaces com propósito editável no Admin: os da última análise de cada fonte e os já confirmados
    (a conta pode ter milhares de workspaces), com nome e propósito inferido."""
    ids = {str(w) for w in (CFG.get("propositos") or {})}
    for f in config_mod.public_view(CFG)["fontes_disponiveis"]:
        ids |= {str(w) for w in ((STORE.latest_scan(f) or {}).get("workspaces") or [])}
    out: dict[str, dict] = {}
    for por_ws in (STATE.get("ws_por_fonte") or {}).values():
        for wid, w in por_ws.items():
            if wid in ids and (wid not in out or w.get("proposito_sugerido")):
                out[wid] = w
    for wid in ids:
        out.setdefault(wid, {"workspace_id": wid})
    return out


@app.get("/api/admin/config")
def admin_config(request: Request):
    pessoa(request, "admin")
    conhecidos = _ws_conhecidos()
    ed = config_mod.editaveis(CFG, TH, list(conhecidos))

    def extra(k: str) -> dict:
        if not k.startswith("propositos."):
            return {}
        w = conhecidos.get(k.split(".", 1)[1]) or {}
        return {"rotulo": w.get("workspace_name") or "", "sugerido": w.get("proposito_sugerido")}

    return {"editaveis": [{"chave": k, **v, "valor": config_mod.valor_atual(CFG, TH, k), **extra(k)} for k, v in ed.items()],
            "historico": STORE.list_config(100), "ignorados": STATE.get("ajustes_ignorados", []),
            "fixos": {"modo": CFG["modo"], "trava_demo": "les_demo=true" if CFG["modo"] == "demo" else None,
                      "catalogo": CFG["catalogo_app"], "schema_app": CFG["schema_app"], "fonte_dados": CFG["fonte_dados"]}}


class AjusteBody(BaseModel):
    chave: str
    valor: Any
    motivo: str = Field(min_length=3, max_length=500)


@app.post("/api/admin/config")
def admin_config_set(body: AjusteBody, request: Request):
    p = pessoa(request, "admin")
    try:
        valor = config_mod.validar(CFG, TH, body.chave, body.valor)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    anterior = config_mod.valor_atual(CFG, TH, body.chave)
    if anterior == valor:
        return {"ok": True, "sem_mudanca": True}
    # Auditoria e registro antes de aplicar: se a gravação falhar, nada muda.
    STORE.audit("config_alterada", pessoa=p.as_dict(), detalhes={"chave": body.chave, "anterior": anterior, "valor": valor,
                                                                "motivo": body.motivo})
    STORE.save_config(body.chave, valor, anterior, p.as_dict(), body.motivo)
    config_mod.aplicar_ajuste(CFG, TH, body.chave, valor)
    return {"ok": True, "chave": body.chave, "valor": valor, "anterior": anterior}


def _fontes() -> list[str]:
    """Fontes da instalação e, com um pacote importado, a fonte "importado" (somente leitura)."""
    return config_mod.public_view(CFG)["fontes_disponiveis"] + ([pacote.FONTE_IMPORTADO] if STATE.get("importado") else [])


def _fonte(v: str | None) -> str:
    v = v or CFG["fonte_dados"]
    if v not in _fontes():
        raise HTTPException(400, f"Fonte indisponível nesta instalação: {v}")
    return v


def _nao_importado(fonte: str) -> None:
    if fonte == pacote.FONTE_IMPORTADO:
        raise HTTPException(400, "Análise importada: somente leitura (sem nova análise, ações de correção nem custo do app).")


def _workspaces(fonte: str) -> list[dict]:
    hub = norm_host(CFG.get("workspace_hub", ""))
    por_id: dict[str, dict] = {}
    for origem in sources.origens(CFG, fonte):
        for r in READER.sql(rules.render("workspaces.sql", CFG, origem)):
            url = norm_host(r.get("workspace_url") or "")
            if url and not url.startswith("http"):
                url = norm_host(url)
            w = por_id.setdefault(str(r["workspace_id"]), {
                "workspace_id": str(r["workspace_id"]), "workspace_name": r["workspace_name"], "workspace_url": url,
                "hub": url == hub, "executor": EXECUTOR.enabled_for(url), "origens": []})
            w["origens"].append(origem)
    out = sorted(por_id.values(), key=lambda w: (not w["hub"], not w["executor"], "sintetico" not in w["origens"], w["workspace_name"] or ""))
    _com_proposito(out[:MAX_WS_SELETOR])
    STATE.setdefault("ws_por_fonte", {})[fonte] = {w["workspace_id"]: w for w in out}
    for origem in sources.origens(CFG, fonte):
        _volume_ws(origem)   # mede em segundo plano o volume usado pelo tempo estimado
    # Contas grandes têm milhares de workspaces: a lista do seletor fica com os primeiros (hub,
    # executor, sintéticos e depois por nome); a análise aceita qualquer ID válido da fonte.
    return out[:MAX_WS_SELETOR]


_VOL_EM_CURSO: set[str] = set()
VOLUME_TTL_S = 6 * 3600


def _medir_volume(origem: str) -> None:
    try:
        rows = READER.sql(rules.render("volume_ws.sql", CFG, origem), timeout_s=120)
        STATE.setdefault("volume", {})[origem] = {"em": time.time(), "ws": {
            str(r["workspace_id"]): (int(r.get("billing") or 0), int(r.get("audit") or 0)) for r in rows}}
    except Exception as e:  # noqa: BLE001 - sem volume, o tempo estimado escala pelo nº de workspaces
        STATE["volume_erro"] = getattr(e, "message", str(e))[:200]
    finally:
        _VOL_EM_CURSO.discard(origem)


def _volume_ws(origem: str) -> dict | None:
    """Linhas de billing (30 dias) e de audit (último dia) por workspace, medidas em segundo plano e guardadas por 6 h."""
    v = (STATE.get("volume") or {}).get(origem)
    if (not v or time.time() - v["em"] > VOLUME_TTL_S) and origem not in _VOL_EM_CURSO:
        _VOL_EM_CURSO.add(origem)
        threading.Thread(target=_medir_volume, args=(origem,), daemon=True).start()
    return v["ws"] if v else None


def _volume(fonte: str, ws_ids: list[str], meta_all: dict) -> dict | None:
    """Volume da seleção (soma dos workspaces em cada origem); None enquanto alguma origem não foi medida."""
    billing = audit = 0
    for origem in sources.origens(CFG, fonte):
        ids = [w for w in ws_ids if origem in ((meta_all.get(w) or {}).get("origens") or [origem])]
        if not ids:
            continue
        v = _volume_ws(origem)
        if v is None:
            return None
        for w in ids:
            b, a = v.get(w, (0, 0))
            billing, audit = billing + b, audit + a
    return {"billing": billing, "audit": audit} if billing + audit else None


_PROP_EM_CURSO: set[str] = set()


def _inferir_propositos(origem: str, ids: list[str]) -> None:
    """C39 em segundo plano para os workspaces do seletor (uma consulta), quando ainda não houve análise."""
    try:
        meta = {w: {"workspace_name": ((STATE.get("ws_por_fonte") or {}).get(origem) or {}).get(w, {}).get("workspace_name") or w}
                for w in ids}
        ctx = rules.Ctx(CFG, TH, ADAPTER if origem == "sintetico" else ADAPTER_REAL, meta, 30, origem)
        rules.checks4.C39().run(READER, ctx)
        STATE.setdefault("propositos", {}).setdefault(origem, {}).update(ctx.propositos)
    except Exception as e:  # noqa: BLE001 - sem propósito, o seletor mostra só o nome
        STATE["propositos_erro"] = getattr(e, "message", str(e))[:200]
    finally:
        _PROP_EM_CURSO.discard(origem)


def _com_proposito(lista: list[dict]) -> None:
    """Propósito de cada workspace (C39): o do admin, senão o inferido na última análise ou em segundo plano."""
    cache = STATE.setdefault("propositos", {})
    faltando: dict[str, list[str]] = {}
    for w in lista:
        info = next((cache[o][w["workspace_id"]] for o in w["origens"] if w["workspace_id"] in cache.get(o, {})), None)
        admin = (CFG.get("propositos") or {}).get(w["workspace_id"])
        w["proposito"] = admin or (info or {}).get("proposito")
        w["proposito_sugerido"] = (info or {}).get("sugerido")
        w["proposito_fonte"] = "admin" if admin else "inferido" if info else None
        if not info:
            faltando.setdefault(w["origens"][0], []).append(w["workspace_id"])
    for origem, ids in faltando.items():
        # Com o store em memória (testes e scripts) não dispara consultas em segundo plano.
        if origem not in _PROP_EM_CURSO and (isinstance(STORE, DeltaStore) or os.getenv("LES_INFERIR_PROPOSITO") == "1"):
            _PROP_EM_CURSO.add(origem)
            threading.Thread(target=_inferir_propositos, args=(origem, ids), daemon=True).start()


@app.get("/api/workspaces")
def workspaces(request: Request, fonte: str | None = None):
    pessoa(request)
    if fonte == pacote.FONTE_IMPORTADO:
        imp = STORE.latest_scan(pacote.FONTE_IMPORTADO) or {}
        props = {str(f["workspace_id"]): f.get("workspace_proposito") for f in imp.get("findings") or []}
        nomes = {str(f["workspace_id"]): f.get("workspace_nome") for f in imp.get("findings") or []}
        return [{"workspace_id": w, "workspace_name": nomes.get(w) or w, "workspace_url": "", "hub": False, "executor": False,
                 "origens": [pacote.FONTE_IMPORTADO], "proposito": props.get(w)} for w in imp.get("workspaces") or []]
    try:
        return _workspaces(_fonte(fonte))
    except DatabricksError as e:
        raise HTTPException(e.status if e.status < 500 else 502, e.message)


# --------------------------------------------------------------------------- scan

class ScanIn(BaseModel):
    workspaces: list[str]
    dias: int = Field(default=30, ge=7, le=90)
    fonte: str | None = None


def _gasto_ws(raw_c01: list[dict], ctx: rules.Ctx) -> dict[str, dict]:
    """Gasto mensal por workspace e tipo de compute (C01), guardado na análise para o filtro por workspace."""
    out: dict[str, dict] = {}
    for r in raw_c01:
        v = rules.engine.money(r["custo_usd"], ctx.dias, {**CFG, "desconto": r.get("_desconto", CFG["desconto"])})
        t = ADAPTER.classifica_sku(r["sku_name"], r.get("billing_origin_product"))
        w = out.setdefault(str(r["workspace_id"]), {"workspace_nome": ctx.ws_name(r["workspace_id"]), "por_tipo": {}})
        w["por_tipo"][t] = w["por_tipo"].get(t, 0) + v
    for w in out.values():
        w["por_tipo"] = {k: round(v, 4) for k, v in w["por_tipo"].items()}
    return out


def _resumo_overview(gasto_ws: dict[str, dict], findings: list[dict]) -> dict:
    """KPIs da visão geral a partir do gasto por workspace e dos achados: o mesmo cálculo para a análise inteira e
    para o recorte de alguns workspaces (economia pela cascata dos achados do recorte, sem dupla contagem)."""
    por_tipo: dict[str, float] = {}
    por_ws: dict[str, float] = {}
    for w in gasto_ws.values():
        for t, v in w["por_tipo"].items():
            por_tipo[t] = por_tipo.get(t, 0) + v
        por_ws[w["workspace_nome"]] = por_ws.get(w["workspace_nome"], 0) + sum(w["por_tipo"].values())
    cas = cascata(findings)
    por_cat: dict[str, float] = {}
    for f in findings:
        if f["id"] in cas["por_achado"]:
            por_cat[f["categoria"]] = por_cat.get(f["categoria"], 0) + cas["por_achado"][f["id"]]
    total = sum(por_tipo.values())
    return {"gasto_mensal": round(total, 2), "por_tipo": {k: round(v, 2) for k, v in por_tipo.items()},
            "por_workspace": {k: round(v, 2) for k, v in sorted(por_ws.items(), key=lambda x: -x[1])},
            "economia_mensal": round(sum(por_cat.values()), 2), "economia_por_categoria": {k: round(v, 2) for k, v in por_cat.items()},
            "pct_all_purpose": round(100 * por_tipo.get("all-purpose", 0) / total, 1) if total else 0,
            "achados": len([f for f in findings if f.get("status", "aberto") == "aberto"]),
            "resolvidos": len([f for f in findings if f.get("status", "aberto") != "aberto"]),
            "acionaveis": len([f for f in findings if f.get("acao") and f.get("status", "aberto") == "aberto"]),
            "gasto_ws": gasto_ws}


def _overview(res: dict, ctx: rules.Ctx) -> dict:
    return _resumo_overview(_gasto_ws(res["raw"].get("C01", {}).get("c01_gasto.sql", []), ctx), res["findings"])


_ID_IMPORTADO = re.compile(r"^[\w\-]{1,40}$")


def _ids_filtro(workspaces: str, fonte: str) -> list[str] | None:
    """Workspaces do filtro global da tela (vazio: todos). Pacotes importados anonimizados têm pseudônimos no lugar dos IDs."""
    ids = [w.strip() for w in (workspaces or "").split(",") if w.strip()]
    if not ids:
        return None
    if fonte == pacote.FONTE_IMPORTADO:
        if not all(_ID_IMPORTADO.match(w) for w in ids):
            raise HTTPException(400, "IDs de workspace inválidos.")
        return list(dict.fromkeys(ids))
    try:
        return list(dict.fromkeys(rules.validate_workspaces(ids)))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


def _recortar(s: dict, ids: list[str] | None, fonte: str) -> dict:
    """A análise restrita aos workspaces do filtro, sem rodar de novo: achados, tabelas, inventário, fluxos do C45 e
    visão geral recalculada (gasto guardado por workspace e cascata só dos achados do recorte). Sem filtro, ou com o
    filtro cobrindo todos os workspaces da análise, devolve a análise inteira. Workspaces fora da análise ficam em
    `filtro.ausentes`; sem nenhum presente, a tela mostra que é preciso analisar."""
    if ids is None:
        return s
    na = [str(w) for w in s.get("workspaces") or []]
    presentes = [w for w in ids if w in set(na)]
    ov = s.get("overview") or {}
    cortes = s.get("cortes") or {}
    filtro = {"pedidos": ids, "presentes": presentes, "ausentes": [w for w in ids if w not in set(na)], "total": len(na),
              "analise_ws": na, "completo": set(presentes) == set(na), "gasto_por_ws": "gasto_ws" in ov,
              "incompletos": sorted(k for k, por in cortes.items() if any(w in por for w in presentes))}
    if filtro["completo"]:
        return {**s, "filtro": {**filtro, "gasto_por_ws": True, "incompletos": []}}
    keep = set(presentes)

    def em(x: dict) -> bool:
        return str(x.get("workspace_id") or "") in keep

    fs = [f for f in s.get("findings") or [] if em(f)]
    t = s.get("tempestividade") or {}
    # C45: o recorte é dos produtores (e das tabelas que escrevem). Os nós de cada fluxo ficam pela lista do fluxo, sem
    # olhar o workspace do nó: consumidores de outros workspaces (e a cadência limitante que vem deles) continuam.
    fluxos = [f for f in t.get("fluxos") or [] if em(f)]
    nos_ok: dict[str, set] = {}
    for f in fluxos:
        nos_ok.setdefault(f.get("origem") or "", set()).update(f.get("ids") or [])
    tempest = {**t, "fluxos": fluxos,
               "nos": {o: {k: v for k, v in (nos or {}).items() if k in nos_ok.get(o, set())} for o, nos in (t.get("nos") or {}).items()},
               "arestas": {o: [a for a in ars or [] if a[0] in nos_ok.get(o, set()) and a[1] in nos_ok.get(o, set())]
                           for o, ars in (t.get("arestas") or {}).items()}}
    if "gasto_ws" in ov:
        overview = _resumo_overview({w: g for w, g in ov["gasto_ws"].items() if w in keep}, fs)
    else:
        # Análise anterior ao gasto por workspace: só o total por nome; tipo de compute e % all-purpose ficam sem valor.
        nomes = {str(f["workspace_id"]): f.get("workspace_nome") for f in s.get("findings") or []}
        nomes.update({w: m.get("workspace_name") for w, m in ((STATE.get("ws_por_fonte") or {}).get(fonte) or {}).items()})
        pw = ov.get("por_workspace") or {}
        por_ws = {nomes[w]: pw[nomes[w]] for w in presentes if nomes.get(w) in pw}
        overview = {**_resumo_overview({}, fs), "gasto_mensal": round(sum(por_ws.values()), 2) if por_ws else None,
                    "por_tipo": {}, "por_workspace": por_ws, "pct_all_purpose": None}
        overview.pop("gasto_ws", None)
    tt = s.get("tabelas_totais")
    return {**s, "workspaces": presentes, "findings": fs, "overview": overview, "tempestividade": tempest,
            "tabelas": [x for x in s.get("tabelas") or [] if em(x)], "inventario": [x for x in s.get("inventario") or [] if em(x)],
            "tabelas_totais": {"por_ws": {w: v for w, v in tt["por_ws"].items() if w in keep},
                               "total": somar_totais(tt["por_ws"], keep)} if tt else None,
            "filtro": filtro}


_TIER: dict[str, str] = {}


def _tier(origem: str) -> str:
    """Tier da conta pelo prefixo mais frequente dos SKUs classic de Jobs e All-Purpose no billing."""
    if origem not in _TIER:
        try:
            u = sources.Sources(CFG, origem).billing_usage
            r = READER.sql(f"SELECT upper(split(sku_name, '_')[0]) AS t, count(*) AS n FROM {u} "
                           "WHERE usage_date >= date_sub(current_date(), 30) "
                           "AND (sku_name LIKE '%JOBS_COMPUTE%' OR sku_name LIKE '%ALL_PURPOSE_COMPUTE%') "
                           "AND sku_name NOT LIKE '%SERVERLESS%' GROUP BY 1 ORDER BY n DESC LIMIT 1")
            _TIER[origem] = (r[0]["t"] if r else None) or str(CFG.get("tier") or "PREMIUM").upper()
        except DatabricksError:
            return str(CFG.get("tier") or "PREMIUM").upper()
    return _TIER[origem]


PREFERENCIA = {"real": 0, "sintetico": 1}
MAX_WS_SELETOR = 200


def _mesclar(findings: list[dict]) -> list[dict]:
    """Mesmo objeto vindo de mais de uma origem: fica o real (ao vivo ou system tables)."""
    melhor: dict[str, dict] = {}
    for f in findings:
        atual = melhor.get(f["id"])
        if not atual or PREFERENCIA.get(f["origem"], 9) < PREFERENCIA.get(atual["origem"], 9):
            melhor[f["id"]] = f
    return list(melhor.values())


def _simulados_resolvidos(findings: list[dict]) -> None:
    for f in findings:
        if f.get("status") != "aberto":
            continue
        chs = STORE.list_changes(f["id"])
        if chs and chs[0]["estado"] == "aplicada" and chs[0].get("simulado"):
            f["status"] = "resolvido_simulado"


def _recente(ctx: rules.Ctx, findings: list[dict]) -> dict:
    """Custo de cada objeto nos últimos 7 dias contra a média do período: marca os achados que caíram na semana."""
    t = time.time()
    st: dict[str, Any] = {"status": "ok", "achados": 0, "categoria": "configuracao", "origem": ctx.origem,
                          "nome": {"pt-BR": "Últimos 7 dias (o problema ainda acontece?)", "en": "Last 7 days (is it still happening?)"}}
    try:
        rows = READER.sql(rules.engine.render("recente.sql", ctx.cfg, ctx.origem), ctx.params())
        st["achados"] = recente_mod.aplicar(findings, rows, ctx)
    except Exception as e:  # noqa: BLE001 - sem o sinal, os achados ficam como estão
        st.update(status="erro", erro=getattr(e, "message", str(e))[:400])
    st["seg"] = round(time.time() - t, 1)
    return st


def _estimativa(fonte: str, ws_ids: list[str], dias: int, meta_all: dict) -> dict:
    origens = [o for o in sources.origens(CFG, fonte) if any(o in (meta_all.get(w) or {}).get("origens", []) for w in ws_ids)] \
        or sources.origens(CFG, fonte)
    hub = any((meta_all.get(w) or {}).get("hub") for w in ws_ids)
    hist = progresso.historico(list(getattr(STORE, "historico", None) or STORE.scans), fonte)
    est = progresso.estimar([r.id for r in rules.ALL_RULES], origens, hist, len(ws_ids), dias, hub,
                            CFG.get("checks_desligados") or {}, volume=_volume(fonte, ws_ids, meta_all))
    return {**est, "origens": origens, "workspaces": len(ws_ids), "dias": dias, "fonte": fonte}


@app.get("/api/scan/estimativa")
def scan_estimativa(request: Request, workspaces: str = "", fonte: str | None = None, dias: int = 30):
    """Tempo estimado da análise antes de rodar, pela duração dos checks nas análises anteriores da fonte."""
    pessoa(request)
    fonte = _fonte(fonte)
    _nao_importado(fonte)
    try:
        ws_ids = rules.validate_workspaces(workspaces.split(","))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    meta_all = STATE.get("ws_por_fonte", {}).get(fonte) or {}
    return _estimativa(fonte, ws_ids, max(7, min(int(dias), 90)), meta_all)


@app.post("/api/scan")
def scan(body: ScanIn, request: Request):
    p = pessoa(request)
    fonte = _fonte(body.fonte)
    _nao_importado(fonte)
    ws_ids = rules.validate_workspaces(body.workspaces)
    # _workspaces devolve só o topo do seletor, mas guarda todos os workspaces da fonte em STATE.
    meta_all = STATE.get("ws_por_fonte", {}).get(fonte) or (_workspaces(fonte) and STATE["ws_por_fonte"][fonte])
    estim = _estimativa(fonte, ws_ids, body.dias, meta_all)

    def run(publicar):
        t0 = time.time()
        prog = progresso.Progresso(rules.ALL_RULES, sources.origens(CFG, fonte), estim, publicar)
        prog.inicio_origem(sources.origens(CFG, fonte)[0])
        status: dict[str, Any] = {}
        findings: list[dict] = []
        raw_c01, raw_c07, inventario = [], [], []
        tempest: dict[str, Any] = {"fluxos": [], "nos": {}, "arestas": {}, "truncado": {}, "dags": {}}
        ctxs = []
        for origem in sources.origens(CFG, fonte):
            meta = {w: meta_all[w] for w in ws_ids if w in meta_all and origem in meta_all[w]["origens"]}
            if not meta:
                prog.pular_origem()
                continue
            prog.inicio_origem(origem)
            adapter = ADAPTER if origem == "sintetico" else ADAPTER_REAL
            ctx = rules.Ctx(CFG, TH, adapter, meta, body.dias, origem)
            ctx.tier = _tier(origem)
            res = rules.run_rules(READER, ctx, rules.ALL_RULES, on_check=prog.check)
            STATE.setdefault("propositos", {}).setdefault(origem, {}).update(ctx.propositos)
            for cid, st in res["status"].items():
                status[cid if len(sources.origens(CFG, fonte)) == 1 else f"{cid}·{origem}"] = {**st, "origem": origem}
            status["RECENTE" if len(sources.origens(CFG, fonte)) == 1 else f"RECENTE·{origem}"] = _recente(ctx, res["findings"])
            findings.extend(res["findings"])
            # Desconto efetivo da origem (contrato em account_prices, quando houver) para o gasto da visão geral.
            raw_c01 += [{**r, "_desconto": ctx.cfg["desconto"]} for r in res["raw"].get("C01", {}).get("c01_gasto.sql", [])]
            raw_c07.append((ctx, res["raw"].get("C07", {}).get("c07_tabelas.sql", [])))
            inventario += rules.inventario(ctx, res["raw"].get("C38", {}).get("c38_inventario_compute.sql", []))
            t45 = ctx.saidas.get("C45") or {}
            tempest["fluxos"] += t45.get("fluxos") or []
            tempest["nos"][origem], tempest["arestas"][origem] = t45.get("nos") or {}, t45.get("arestas") or []
            tempest["truncado"][origem] = bool(t45.get("truncado"))
            tempest["dags"][origem] = t45.get("dags")
            ctxs.append(ctx)
        hub = next((w for w in ws_ids if meta_all.get(w, {}).get("hub")), None)
        ao_vivo: dict[str, Any] = {"ativo": False}
        prog.fixa("AO_VIVO", concluir_anterior=False)
        if hub and ctxs:
            ctx_real = next((c for c in ctxs if c.origem == "real"), None) or rules.Ctx(
                CFG, TH, ADAPTER_REAL, {hub: meta_all[hub]}, body.dias, "real")
            ctx_real.tier = _tier("real")
            ctx_real.precos = ctx_real.precos or ctxs[0].precos
            host = meta_all[hub]["workspace_url"] or CFG.get("workspace_hub")
            est = live.coletar(READER.api_at, host)
            for f in findings:
                pid = (f.get("extra") or {}).get("policy_id")
                if f["check_id"] == "C02" and str(f["workspace_id"]) == hub and pid in est.get("politicas", {}):
                    f["extra"]["policy_nome"] = est["politicas"][pid]
            existentes = {(f["check_id"], f["objeto_tipo"], f["objeto_id"]) for f in findings}
            novos = live.achados(est, ctx_real, READER.api_at, host, hub, existentes)
            # Achados de configuração da análise anterior que não foram detectados de novo: se o
            # objeto ainda existe, entram para a conferência do estado atual (e aparecem como Resolvido).
            ids = {f["id"] for f in findings + novos}
            anteriores = [dict(f) for f in ((STORE.latest_scan(fonte) or {}).get("findings") or [])
                          if f["id"] not in ids and str(f["workspace_id"]) == hub and f.get("status", "aberto") == "aberto"
                          and f["check_id"] in ("C02", "C03", "C14", "C16", "C05", "C08", "C12")
                          and (f["objeto_id"] in est["jobs"] or f["objeto_id"] in est["clusters"]
                               or f["objeto_id"] in est.get("warehouses", {}) or (f.get("extra") or {}).get("les_demo"))]
            findings = _mesclar(findings + novos + anteriores)
            resolvidos = live.resolver(findings, est, hub, TH["C03"]["limite_padrao_min"], api=READER.api_at, host=host,
                                       uc_tags=lambda nome, tipo: actions._uc_tags(READER.api_at, host, nome, tipo),
                                       limite_c05=TH["C05"]["auto_stop_max"],
                                       alvos={c["objeto_id"] for c in STORE.list_changes()
                                              if c.get("estado") == "aplicada" and not c.get("simulado")})
            findings = [f for f in findings if f not in anteriores or f["status"] != "aberto"]
            ao_vivo = {"ativo": True, "lido_em": est["lido_em"], "clusters": len(est["clusters"]), "jobs": len(est["jobs"]),
                       "achados": len(novos), "resolvidos": resolvidos, "erros": est["erros"], "seg": est["seg"]}
            status["AO_VIVO"] = {"status": "ok" if not est["erros"] else "erro", "achados": len(novos), "seg": est["seg"],
                                 "erro": "; ".join(est["erros"])[:400], "origem": "real",
                                 "nome": {"pt-BR": "Estado atual pela API (clusters e jobs)", "en": "Current state from the API (clusters and jobs)"},
                                 "categoria": "configuracao"}
        else:
            findings = _mesclar(findings)
        if any(f.get("origem") == "real" for f in findings):
            conf = live.conferir_estado(findings, READER.api_at)
            status["ESTADO_ATUAL"] = {"status": "ok", "achados": conf["em_execucao"] + conf["apagados"] + conf["pausados"],
                                      "seg": conf["seg"],
                                      "origem": "real", "categoria": "configuracao", "detalhe": conf,
                                      "nome": {"pt-BR": "Último estado de jobs e clusters (API, todos os workspaces)",
                                               "en": "Latest state of jobs and clusters (API, all workspaces)"}}
        prog.fixa("CASCATA")
        rules.checks5.conciliar(findings, tempest["fluxos"])
        rules.checks6.conciliar_c61(findings)
        _simulados_resolvidos(findings)
        findings.sort(key=lambda x: (x.get("status") != "aberto", -x["prioridade"], -x["economia_mensal"]))
        ctx0 = ctxs[0] if ctxs else rules.Ctx(CFG, TH, ADAPTER, {}, body.dias)
        tabelas = []
        for c, rows in raw_c07:
            tabelas += [{**t, "origem": c.origem} for t in rules.tabelas_analise(c, rows)]
        res_all = {"raw": {"C01": {"c01_gasto.sql": raw_c01}}, "findings": findings}
        allmeta = {w: meta_all[w] for w in ws_ids if w in meta_all}
        ctx0.workspaces = allmeta
        # Corte de gravação com linhas garantidas por workspace: o filtro por workspace da tela continua completo.
        tot_tab = totais_tabelas(tabelas)
        tabelas, corte_tab = cortar_por_ws(ordem_tabelas(tabelas), MAX_TABELAS_GRAVADAS)
        inventario, corte_inv = cortar_por_ws(sorted(inventario, key=lambda r: -(r["custo_dbu_mensal"] or 0)),
                                              rules.checks3.MAX_INVENTARIO)
        out = {"scan_id": "scan-" + uuid.uuid4().hex[:10], "iniciado_em": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "pessoa_email": p.email, "workspaces": ws_ids, "dias": body.dias, "fonte": fonte, "status": status,
               "elapsed_s": round(time.time() - t0, 1), "overview": _overview(res_all, ctx0), "findings": findings,
               "volume": estim.get("volume"),
               "estimativa": {k: estim.get(k) for k in ("total_s", "modelo", "base", "escala", "expoente", "calibracao", "tamanho")},
               "ao_vivo": ao_vivo, "tabelas": tabelas, "tempestividade": tempest, "inventario": inventario,
               "tabelas_totais": {"por_ws": tot_tab, "total": somar_totais(tot_tab)},
               "cortes": {k: v for k, v in (("tabelas", corte_tab), ("inventario", corte_inv)) if v}}
        prog.fixa("GRAVACAO")
        STORE.save_scan(out)
        prog.pular()
        STORE.audit("scan", pessoa=p.as_dict(), detalhes={"scan_id": out["scan_id"], "workspaces": ws_ids, "dias": body.dias,
                                                          "fonte": fonte, "achados": len(findings), "ao_vivo": ao_vivo})
        return {"scan_id": out["scan_id"], "achados": len(findings), "elapsed_s": out["elapsed_s"],
                "resolvidos": ao_vivo.get("resolvidos", 0), "estimativa_s": estim["total_s"]}

    return _start(run, com_progresso=True)


_DISP_IMPORTADO = {"passo_a_passo": True, "automatico": False, "acao": None, "risco": None, "titulo": None, "simulado_provavel": False,
                   "motivos": [{"k": "importado", "msg": {"pt-BR": "Análise importada de um pacote: somente leitura, sem ações de correção.",
                                                         "en": "Analysis imported from a package: read-only, no fix actions."}}]}


_DISP_ANTERIOR = {**_DISP_IMPORTADO, "motivos": [{"k": "anterior", "msg": {
    "pt-BR": "Análise anterior (filtro de histórico): somente leitura. Para corrigir ou marcar como resolvido, volte para a última análise.",
    "en": "Earlier analysis (history filter): read-only. To fix or mark as resolved, go back to the latest analysis."}}]}


def _com_resolucao(f: dict) -> dict:
    """Marcação manual de resolvido. Volta a ficar aberto (com o aviso) se foi marcado antes da janela dos últimos 7
    dias da análise e o objeto continua custando no mesmo ritmo nessa semana: o problema voltou ou não foi resolvido."""
    r = STORE.resolucoes.get(f["id"])
    if not r or r.get("estado") != "resolvido" or f.get("status", "aberto") != "aberto":
        return f
    rec = f.get("recente") or {}
    if rec.get("ativo") and str(r.get("ts", ""))[:10] < str(rec.get("desde", "")):
        return {**f, "resolucao": {**r, "reaberto_pela_analise": True}}
    return {**f, "status": "resolvido_manual", "resolucao": r}


def _with_disp(f: dict) -> dict:
    f = {"status": "aberto", "origem": "sintetico", **f}  # achados de versões anteriores não tinham esses campos
    if f.get("importado"):
        return {**f, "disponibilidade": _DISP_IMPORTADO}
    f = _com_resolucao(f)
    if f.get("anterior"):
        return {**f, "disponibilidade": _DISP_ANTERIOR}
    return {**f, "disponibilidade": MOTOR.disponibilidade(f)}


def _finding_acionavel(fid: str) -> dict:
    f = _finding(fid)
    if f.get("importado"):
        raise HTTPException(400, "Achado de análise importada: somente leitura.")
    return f


_SCAN_ID = re.compile(r"^scan-[0-9a-f]{10}$")


def _scan_por_id(scan_id: str) -> dict:
    """Análise gravada pelo id (em memória ou lida da tabela). `anterior` quando não é a última da fonte dela."""
    if not _SCAN_ID.match(scan_id):
        raise HTTPException(400, "Id de análise inválido.")
    try:
        s = STORE.get_scan(scan_id)
    except DatabricksError as e:
        raise HTTPException(502, f"Não foi possível ler a análise gravada: {e.message[:200]}")
    if not s:
        raise HTTPException(404, "Análise não encontrada.")
    return {**s, "anterior": True} if scan_id not in {x.get("scan_id") for x in STORE.latest_scans()} else s


def _analise(fonte: str, scan_id: str = "") -> dict | None:
    """A última análise da fonte ou, com `scan_id`, uma anterior dela (filtro de histórico, somente leitura)."""
    if not scan_id:
        return STORE.latest_scan(fonte)
    s = _scan_por_id(scan_id)
    if (s.get("fonte") or "sintetico") != fonte:
        raise HTTPException(404, "Análise não encontrada nesta fonte.")
    return s


@app.get("/api/scans")
def analises(request: Request, fonte: str | None = None):
    """Análises gravadas da fonte para o filtro de histórico (a última vem marcada)."""
    pessoa(request)
    fonte = _fonte(fonte)
    if fonte == pacote.FONTE_IMPORTADO:
        return {"analises": [], "erro": ""}
    erro = ""
    try:
        lst = STORE.list_scans(fonte)
    except DatabricksError as e:
        lst, erro = MemoryStore.list_scans(STORE, fonte), e.message[:200]
    ultima = (STORE.latest_scan(fonte) or {}).get("scan_id")
    return {"analises": [{**a, "ultima": a["scan_id"] == ultima} for a in lst], "erro": erro}


@app.get("/api/scan/latest")
def latest(request: Request, fonte: str | None = None, workspaces: str = "", escopo: bool = False, scan_id: str = ""):
    """A última análise feita na fonte pedida. Nunca devolve análise de outra fonte: sem análise
    naquela fonte, a tela mostra o estado vazio. Com `workspaces`, só o recorte daqueles workspaces
    (filtro global da tela); com `escopo`, só os workspaces e a data da análise (seleção inicial);
    com `scan_id`, uma análise anterior da mesma fonte (somente leitura)."""
    pessoa(request)
    fonte = _fonte(fonte)
    s = _analise(fonte, scan_id)
    if not s and not scan_id:
        _recarregar_fonte(fonte)
        s = STORE.latest_scan(fonte)
    if escopo:
        return {"fonte": fonte, "escopo": {k: s.get(k) for k in ("scan_id", "iniciado_em", "workspaces")} if s else None}
    if not s:
        c = _carga_info()
        return {"scan": None, "fonte": fonte, "store_ok": STATE["store_ok"], "carga_erro": c["erro"] if not c.get("ok") else "",
                "carga_pendente": not c["feita"]}
    s = _recortar(s, _ids_filtro(workspaces, fonte), fonte)
    fs = [_with_disp({**f, "anterior": True} if s.get("anterior") else f) for f in s["findings"]]
    cas = cascata(fs)
    for f in fs:
        f["economia_liquida"] = cas["por_achado"].get(f["id"], 0.0)
    ov = s.get("overview") or {}
    if "gasto_ws" in ov and any(f["status"] == "resolvido_manual" for f in fs):
        s = {**s, "overview": _resumo_overview(ov["gasto_ws"], fs)}
    t45 = s.get("tempestividade") or {}
    return {"scan": {**{k: v for k, v in s.items() if k not in ("findings", "tempestividade")}, "findings": fs,
                     "tempestividade_n": len(t45.get("fluxos") or []),
                     "cascata": {k: v for k, v in cas.items() if k != "por_achado"},
                     "matriz": matriz(fs, cas["por_achado"]),
                     "recorte_c02": rules.checks.recorte_c02(fs, CFG)}}


_FID = re.compile(r"^[0-9a-f]{16}$")
_GRAVADOS: dict[str, tuple[float, dict]] = {}
GRAVADO_TTL_S = 300


def _na_memoria(fid: str) -> dict | None:
    return next((x for s in STORE.latest_scans() for x in s.get("findings", []) if x["id"] == fid), None)


def _finding(fid: str, scan_id: str = "") -> dict:
    """Achado da última análise em memória; sem ele (carga na partida em andamento, outra réplica ou processo que
    reiniciou), espera a carga e procura direto na tabela de achados. Com `scan_id`, o achado daquela análise."""
    if scan_id:
        s = _scan_por_id(scan_id)
        f = next((x for x in s.get("findings") or [] if x["id"] == fid), None)
        if not f:
            raise HTTPException(404, "Achado não encontrado nessa análise.")
        return {**f, "anterior": True} if s.get("anterior") else f
    f = _na_memoria(fid)
    if f:
        return f
    if not _FID.match(fid):
        raise HTTPException(404, "Achado não encontrado na última análise.")
    CARGA_PRONTA.wait(timeout=25)
    f = _na_memoria(fid)
    if f:
        return f
    hit = _GRAVADOS.get(fid)
    if hit and time.time() - hit[0] < GRAVADO_TTL_S:
        return hit[1]
    try:
        f = STORE.find_finding(fid)
    except DatabricksError as e:
        raise HTTPException(502, f"Achado fora da memória e a leitura da tabela de achados falhou: {e.message[:200]}")
    if not f:
        if not CARGA_PRONTA.is_set():
            raise HTTPException(503, "O app ainda está carregando as análises gravadas; tente de novo em alguns segundos.")
        raise HTTPException(404, "Achado não encontrado na última análise.")
    _GRAVADOS[fid] = (time.time(), f)
    return f


_DONOS: dict[tuple[str, str], str | None] = {}
_API_DONO = {"job": ("/api/2.2/jobs/get", "job_id", ("creator_user_name", "run_as_user_name")),
             "cluster": ("/api/2.1/clusters/get", "cluster_id", ("creator_user_name", "single_user_name")),
             "warehouse": ("/api/2.0/sql/warehouses/{}", None, ("creator_name",)),
             "pipeline": ("/api/2.0/pipelines/{}", None, ("creator_user_name", "run_as_user_name"))}


def _com_dono(f: dict) -> dict:
    """Dono do objeto: o das system tables quando veio; senão o criador pela API do workspace (as system tables
    deixam creator_user_name vazio em parte dos jobs e clusters). Sem acesso ao workspace, fica sem dono."""
    ev_dono = next((e for e in f.get("evidencia") or [] if e["k"] == "dono"), None)
    extra = f.get("extra") or {}
    atual = (ev_dono or {}).get("v") if (ev_dono or {}).get("v") not in (None, "", "—") else \
        extra.get("dono") or extra.get("owned_by")
    if atual or f.get("importado") or f.get("origem") != "real" or f["objeto_tipo"] not in _API_DONO:
        if atual and not ev_dono:
            return {**f, "evidencia": [*(f.get("evidencia") or []), {"k": "dono", "v": atual, "u": ""}]}
        return f
    chave = (f["objeto_tipo"], f["objeto_id"])
    if chave not in _DONOS:
        path, param, campos = _API_DONO[f["objeto_tipo"]]
        try:
            o = READER.api_at(f.get("workspace_url") or CFG.get("workspace_hub", ""), "GET",
                              path.format(f["objeto_id"]), **({"params": {param: f["objeto_id"]}} if param else {}))
            _DONOS[chave] = next((o.get(c) or (o.get("spec") or {}).get(c) for c in campos
                                  if o.get(c) or (o.get("spec") or {}).get(c)), None)
        except Exception:  # noqa: BLE001 - sem permissão, outro workspace ou objeto apagado
            _DONOS[chave] = None
    dono = _DONOS[chave]
    if not dono:
        return f
    evid = [e for e in f.get("evidencia") or [] if e["k"] != "dono"] + [{"k": "dono", "v": dono, "u": ""}]
    return {**f, "evidencia": evid, "extra": {**extra, "dono": dono}}


@app.get("/api/findings/{fid}")
def get_finding(fid: str, request: Request, scan_id: str = ""):
    pessoa(request)
    f = _com_dono(_finding(fid, scan_id))
    return {"finding": _with_disp(f), "changes": STORE.list_changes(fid),
            "historico": [a for a in STORE.list_audit(500) if a["finding_id"] == fid]}


_CACHE_RUNS: dict[str, Any] = {}


@app.get("/api/findings/{fid}/execucoes")
def finding_runs(fid: str, request: Request, scan_id: str = ""):
    """Execuções recentes do job do achado (estado atual pela API) e, se o billing já chegou, o
    DBU medido por execução (system tables reais)."""
    pessoa(request)
    f = _finding(fid, scan_id)
    if f["objeto_tipo"] != "job" or f.get("importado"):
        return {"execucoes": []}
    host = f.get("workspace_url") or CFG.get("workspace_hub", "")
    try:
        if time.time() - _CACHE_RUNS.get("t", 0) > 600:
            _CACHE_RUNS["tipos"] = {t["node_type_id"]: t for t in READER.api_at(host, "GET", "/api/2.1/clusters/list-node-types").get("node_types", [])}
            _CACHE_RUNS["precos"] = {r["sku_name"]: float(r["preco_usd"] or 0) for r in READER.sql(
                rules.render("precos.sql", CFG, "real"), {"cloud": ADAPTER_REAL.cloud})}
            _CACHE_RUNS["t"] = time.time()
        runs = live.execucoes(READER.api_at, host, f["objeto_id"], _CACHE_RUNS["tipos"], _CACHE_RUNS["precos"],
                              ADAPTER_REAL.fator_dbu_photon("jobs"), adapter=ADAPTER_REAL, tier=_tier("real"))
    except DatabricksError as e:
        raise HTTPException(502, e.message)
    medido: dict[str, dict] = {}
    ids = [r["run_id"] for r in runs if r["run_id"].isdigit()]
    if ids and "real" in sources.origens(CFG, "misto"):
        s = sources.Sources(CFG, "real")
        try:
            for r in READER.sql(
                    f"SELECT u.usage_metadata.job_run_id AS run_id, sum(u.usage_quantity) AS dbus, "
                    f"sum(u.usage_quantity * lp.pricing.effective_list.default) AS usd, max(u.product_features.is_photon) AS photon "
                    f"FROM {s.billing_usage} u JOIN {s.list_prices} lp ON u.sku_name = lp.sku_name AND u.cloud = lp.cloud "
                    f"AND u.usage_unit = lp.usage_unit AND lp.price_end_time IS NULL AND lp.currency_code = 'USD' "
                    f"WHERE u.usage_date >= current_date() - 7 AND u.usage_metadata.job_run_id IN ({','.join(repr(i) for i in ids)}) "
                    f"GROUP BY 1"):
                medido[str(r["run_id"])] = {"dbus": r["dbus"], "usd": r["usd"], "photon": r["photon"]}
        except DatabricksError:
            pass
    for r in runs:
        r["billing"] = medido.get(r["run_id"])
    return {"execucoes": runs, "moeda": CFG["moeda"], "cambio": CFG["cambio"], "desconto": CFG["desconto"],
            "premissa_dbu_por_vcpu_h": live.DBU_POR_VCPU_H, "fator_photon": ADAPTER_REAL.fator_dbu_photon("jobs")}


class LangIn(BaseModel):
    lang: str = "pt-BR"
    scan_id: str = ""


def _lang(v: str) -> str:
    return v if v in ("pt-BR", "en") else CFG["idioma_padrao"]


@app.post("/api/findings/{fid}/explain")
def explain(fid: str, body: LangIn, request: Request):
    pessoa(request)
    f, lang = _finding(fid, body.scan_id), _lang(body.lang)

    def run():
        key = (fid, lang, body.scan_id)
        if key not in _cache_ia:
            _cache_ia[key] = ai.explain(READER, f, lang, CFG)
        return _cache_ia[key]

    return _start(run)


@app.post("/api/findings/{fid}/guide")
def guide(fid: str, body: LangIn, request: Request):
    p = pessoa(request)
    f, lang = _finding(fid, body.scan_id), _lang(body.lang)

    def run():
        try:
            prose = ai.guide_prose(READER, f, lang, CFG)
            erro_ia = ""
        except Exception as e:  # noqa: BLE001 - sem LLM, o guia sai só com o template
            prose, erro_ia = None, getattr(e, "message", str(e))[:200]
        g = guides.render(f, lang, CFG, prose)
        STORE.audit("guia_gerado", pessoa=p.as_dict(), finding_id=fid, modo="passo_a_passo",
                    detalhes={"template": g["template"], "versao": g["versao"], "idioma": lang, "ia": g["ia"]})
        return {**g, "erro_ia": erro_ia}

    return _start(run)


@app.post("/api/findings/{fid}/done")
def marcar_feito(fid: str, request: Request):
    p = pessoa(request)
    _finding_acionavel(fid)
    STORE.audit("marcado_como_feito", pessoa=p.as_dict(), finding_id=fid, modo="passo_a_passo")
    return {"ok": True}


class ResolvidoIn(BaseModel):
    motivo: str = Field(default="", max_length=500)
    reabrir: bool = False


@app.post("/api/findings/{fid}/resolvido")
def marcar_resolvido(fid: str, body: ResolvidoIn, request: Request):
    """Correção feita fora do app (pelo time, por bundle, por outro caminho): o achado sai da matriz e da economia.
    Vale para as próximas análises enquanto o objeto não voltar a custar no mesmo ritmo (ver _com_resolucao)."""
    p = pessoa(request)
    f = _finding_acionavel(fid)
    estado = "reaberto" if body.reabrir else "resolvido"
    try:
        reg = STORE.save_resolucao({"finding_id": fid, "estado": estado, "check_id": f["check_id"],
                                    "workspace_id": str(f["workspace_id"]), "objeto_tipo": f["objeto_tipo"],
                                    "objeto_id": f["objeto_id"], "objeto_nome": f.get("objeto_nome"),
                                    "pessoa_email": p.email, "motivo": body.motivo.strip()})
        STORE.audit("marcado_resolvido" if estado == "resolvido" else "reaberto", pessoa=p.as_dict(), finding_id=fid,
                    modo="manual", detalhes={"motivo": body.motivo.strip(), "check_id": f["check_id"], "objeto_id": f["objeto_id"]})
    except DatabricksError as e:
        raise HTTPException(502, f"Não foi possível gravar: {e.message[:200]}")
    return {"ok": True, "resolucao": reg}


# --------------------------------------------------------------------------- aplicar

class DryRunIn(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


def _err(e: Exception):
    if isinstance(e, actions.Blocked):
        return JSONResponse(status_code=409, content={"detail": str(e), "motivos": e.motivos})
    if isinstance(e, PermissionError):
        raise HTTPException(403, str(e))
    if isinstance(e, KeyError):
        raise HTTPException(404, str(e).strip("'"))
    if isinstance(e, DatabricksError):
        raise HTTPException(502, e.message)
    raise HTTPException(400, str(e))


@app.post("/api/findings/{fid}/dryrun")
def dry_run(fid: str, body: DryRunIn, request: Request):
    p = pessoa(request)
    try:
        return MOTOR.dry_run(_finding_acionavel(fid), body.params, p.as_dict())
    except (actions.Blocked, ValueError, DatabricksError, PermissionError, KeyError) as e:
        return _err(e)


class ConfirmIn(BaseModel):
    numero_mudanca: str = ""
    aceite_reinicio: bool = False


@app.post("/api/changes/{cid}/confirm")
def confirm(cid: str, body: ConfirmIn, request: Request):
    p = pessoa(request)
    try:
        return MOTOR.confirmar(cid, p.as_dict(), body.numero_mudanca, body.aceite_reinicio)
    except (actions.Blocked, ValueError, DatabricksError, PermissionError, KeyError) as e:
        return _err(e)


@app.post("/api/changes/{cid}/approve")
def approve(cid: str, request: Request):
    p = pessoa(request, "aprovador")
    try:
        return MOTOR.aprovar(cid, p.as_dict(), p.papeis)
    except (actions.Blocked, ValueError, DatabricksError, PermissionError, KeyError) as e:
        return _err(e)


@app.post("/api/changes/{cid}/reject")
def reject(cid: str, request: Request):
    p = pessoa(request)
    try:
        return MOTOR.rejeitar(cid, p.as_dict())
    except (ValueError, KeyError) as e:
        return _err(e)


@app.post("/api/changes/{cid}/revert")
def revert(cid: str, request: Request):
    p = pessoa(request)
    try:
        return MOTOR.reverter(cid, p.as_dict(), p.papeis)
    except (ValueError, KeyError, DatabricksError, PermissionError) as e:
        return _err(e)


@app.get("/api/changes")
def list_changes(request: Request, finding_id: str | None = None):
    pessoa(request)
    return STORE.list_changes(finding_id)


@app.get("/api/audit")
def audit(request: Request, limit: int = 200):
    pessoa(request)
    return STORE.list_audit(min(limit, 500))


# --------------------------------------------------------------------------- tempestividade (C45)

def _tempestividade(fonte: str, workspaces: str = "", scan_id: str = "") -> tuple[dict, dict, dict]:
    """Grafos do C45 da última análise da fonte (ou da anterior do filtro de histórico; só os workspaces do filtro, se
    houver), com a economia de cada achado na cascata."""
    s = _analise(fonte, scan_id)
    if not s:
        raise HTTPException(404, "Nenhuma análise nesta fonte.")
    s = _recortar(s, _ids_filtro(workspaces, fonte), fonte)
    t = s.get("tempestividade") or {"fluxos": [], "nos": {}, "arestas": {}}
    fs = {f["id"]: f for f in s.get("findings") or []}
    cas = cascata([_with_disp(f) for f in fs.values()])
    return s, t, {fid: {"economia_cascata": cas["por_achado"].get(fid, 0.0), "achado_status": f.get("status", "aberto"),
                        "automatico": MOTOR.disponibilidade(f)["automatico"]} for fid, f in fs.items() if f["check_id"] == "C45"}


@app.get("/api/tempestividade")
def tempestividade(request: Request, fonte: str | None = None, workspaces: str = "", scan_id: str = ""):
    """Produtores (jobs e pipelines) com a cadência atual, a necessária pelos consumidores, a sugestão, a
    economia, a confiança e o consumidor que limita. Sem os nós: o grafo de cada um sai no detalhe."""
    pessoa(request)
    fonte = _fonte(fonte)
    s, t, achados = _tempestividade(fonte, workspaces, scan_id)
    fluxos = [{**{k: v for k, v in f.items() if k != "ids"}, "nos_no_fluxo": len(f.get("ids") or []),
               **(achados.get(f.get("finding_id")) or {})} for f in t.get("fluxos") or []]
    for f in fluxos:  # nomes já resolvidos no detalhe ou no mapa (sem chamar a API aqui)
        b = f.get("binding") or {}
        nome = _NOMES_CONSUMIDOR.get(str(b.get("id", "")).split(":", 1)[-1]) if b else None
        if nome:
            f["binding"] = {**b, "nome": nome}
    c45 = [{"origem": st.get("origem") or k.partition("·")[2] or None, "status": st.get("status"), "erro": st.get("erro") or "",
            "parcial": st.get("parcial") or [], "seg": st.get("seg")}
           for k, st in (s.get("status") or {}).items() if k.split("·")[0] == "C45"]
    return {"scan_id": s["scan_id"], "fonte": fonte, "iniciado_em": s.get("iniciado_em"), "moeda": CFG["moeda"],
            "fuso_horario": CFG["fuso_horario"], "truncado": t.get("truncado") or {}, "fluxos": fluxos,
            "limiares": {k: v for k, v in TH["C45"].items()}, "c45": c45, "dags": t.get("dags") or {},
            "orquestrador": CFG["orquestrador_externo"]["nome"] or ""}


@app.get("/api/export/tempestividade.csv")
def export_tempestividade(request: Request, fonte: str | None = None, workspaces: str = "", scan_id: str = "", lang: str = "pt-BR"):
    """Uma linha por fluxo (produtor): cadência atual, necessária e sugerida, consumidor que limita e a tabela onde ele
    lê, economia, confiança e status. O relatório para decidir sem abrir o diagrama de cada fluxo."""
    pessoa(request)
    fonte, lang = _fonte(fonte), _lang(lang)
    s, t, achados = _tempestividade(fonte, workspaces, scan_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["status", "produtor_tipo", "produtor_id", "produtor", "workspace", "cadencia_atual_min", "continuo", "necessaria_min",
                "sugestao_min", "consumidor_limitante_tipo", "consumidor_limitante", "tabela_do_limitante", "limitante_esporadico",
                "economia_mensal", "economia_na_cascata", "custo_mensal_produtor", "moeda", "confianca", "tabelas_no_fluxo",
                "consumidores_no_fluxo", "ramos_sem_consumidor", "ultima_atividade", "achado_id", "explicacao"])
    for f in t.get("fluxos") or []:
        b = f.get("binding") or {}
        a = achados.get(f.get("finding_id")) or {}
        w.writerow([f.get("status"), f.get("produtor_tipo"), f.get("produtor_id"), f.get("produtor_nome"), f.get("workspace_nome"),
                    f.get("cad_atual_min"), f.get("continuo"), f.get("necessaria_min"), f.get("sugestao_min"), b.get("subtipo"),
                    _NOMES_CONSUMIDOR.get(str(b.get("id", "")).split(":", 1)[-1]) or b.get("nome"), b.get("tabela"),
                    b.get("esporadico", f.get("esporadico")), f.get("economia_mensal"), a.get("economia_cascata"), f.get("base_mensal"),
                    CFG["moeda"], f.get("confianca"), f.get("tabelas"), f.get("consumidores"), f.get("ramos_sem_consumidor"),
                    f.get("ultima_atividade"), f.get("finding_id"), (f.get("explicacao") or {}).get(lang, "")])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f"attachment; filename=lakehouse-efficiency-studio-tempestividade-{fonte}{_sufixo_recorte(s)}.csv"})


MAX_NOS_MAPA = 1500  # nós do mapa completo numa resposta (acima disso o desenho trava o navegador)
_NOMES_CONSUMIDOR: dict[str, str | None] = {}
_API_NOME = {"DASHBOARD": ("/api/2.0/lakeview/dashboards/{}", "display_name"), "GENIE": ("/api/2.0/genie/spaces/{}", "title")}


def _nomear_consumidores(nos: list[dict], origem: str, orcamento_s: float = 8.0) -> None:
    """Fonte real: nome de apps, dashboards e Genie spaces pela API do workspace hub (a linhagem só traz o id). Sem acesso
    ou fora do hub, fica o id; o resultado (inclusive a falha) fica em cache."""
    if origem != "real":
        return
    hub_ws = next((w for w, m in ((STATE.get("ws_por_fonte") or {}).get("real") or {}).items() if m.get("hub")), None)
    t0 = time.time()
    apps = _apps_por_id()
    for n in nos:
        oid = str(n.get("objeto_id") or "")
        app = apps.get(oid.lower()) if n.get("subtipo") in ("APP", "USUARIO") else None
        if app:
            n["nome"] = app if n.get("subtipo") == "APP" else f"App {app}"
            continue
        api = _API_NOME.get(n.get("subtipo") or "")
        if not api or not oid or (hub_ws and str(n.get("workspace_id") or "") not in ("", hub_ws)):
            continue
        if oid not in _NOMES_CONSUMIDOR:
            if time.time() - t0 > orcamento_s:
                continue
            try:
                _NOMES_CONSUMIDOR[oid] = READER.api("GET", api[0].format(oid)).get(api[1]) or None
            except Exception:  # noqa: BLE001 - sem permissão ou objeto apagado: fica o id
                _NOMES_CONSUMIDOR[oid] = None
        if _NOMES_CONSUMIDOR.get(oid):
            n["nome"] = _NOMES_CONSUMIDOR[oid]


_APPS: dict[str, Any] = {"t": 0.0, "mapa": {}}


def _apps_por_id() -> dict[str, str]:
    """Databricks Apps do workspace hub: id do app e client id do SP do app -> nome do app. A linhagem mostra a
    leitura de um app pelo app_id ou, quando o app consulta pelo warehouse, pelo SP dele (um UUID sem nome)."""
    if time.time() - _APPS["t"] < 900:
        return _APPS["mapa"]
    mapa: dict[str, str] = {}
    try:
        token = None
        for _ in range(20):
            r = READER.api("GET", "/api/2.0/apps", params={"page_size": 100, **({"page_token": token} if token else {})})
            for a in r.get("apps") or []:
                for k in ("id", "service_principal_client_id"):
                    if a.get(k) and a.get("name"):
                        mapa[str(a[k]).lower()] = a["name"]
            token = r.get("next_page_token")
            if not token:
                break
    except Exception:  # noqa: BLE001 - sem permissão de listar apps: ficam os ids
        pass
    _APPS.update(t=time.time(), mapa=mapa)
    return mapa


def _nomes_ws(fonte: str) -> dict[str, str]:
    """Nome de cada workspace da fonte (seletor, fluxos e achados da análise inteira, não só do recorte)."""
    s = STORE.latest_scan(fonte) or {}
    out = {str(x["workspace_id"]): x.get("workspace_nome") for x in list((s.get("tempestividade") or {}).get("fluxos") or [])
           + list(s.get("findings") or []) if x.get("workspace_nome")}
    out.update({w: m["workspace_name"] for w, m in ((STATE.get("ws_por_fonte") or {}).get(fonte) or {}).items() if m.get("workspace_name")})
    return out


def _grafo_ids(t: dict, origem: str, ids: list[str], caminho: list[str], raiz: str | None, binding: str | None,
               ws_produtor: set[str] | None = None, nomes_ws: dict[str, str] | None = None, fluxo: dict | None = None) -> dict:
    """Nós e arestas do fluxo. Consumidores vêm de qualquer workspace (a linhagem não filtra as leituras por workspace,
    nem o filtro da tela): os de workspace diferente do produtor levam `workspace_externo` e o nome do workspace."""
    base = (t.get("nos") or {}).get(origem) or {}
    ids = [i for i in dict.fromkeys(ids) if i in base]
    dentro, pares = set(ids), set(zip(caminho, caminho[1:]))
    nos = []
    for i in ids:
        n = {**base[i], "raiz": i == raiz, "caminho": i in caminho, "binding": i == binding}
        if n["tipo"] == "consumidor":
            n["status"] = "limitado" if i == binding else "ok"
            if i == binding and fluxo:
                n.update(_estat_binding(fluxo))
            wid = str(n.get("workspace_id") or "")
            if ws_produtor and wid and wid not in ws_produtor:
                n["workspace_externo"], n["workspace_nome"] = True, (nomes_ws or {}).get(wid) or wid
        nos.append(n)
    arestas = [{"de": a, "para": b, "tipo": "escrita" if b.startswith("tabela:") else "leitura", "caminho": (a, b) in pares}
               for a, b in (t.get("arestas") or {}).get(origem) or [] if a in dentro and b in dentro]
    _nomear_consumidores(nos, origem)
    return {"nos": nos, "arestas": arestas}


def _estat_binding(f: dict) -> dict:
    """O consumidor que limita mostra a leitura na tabela deste fluxo: o nó guarda a do consumidor em todas as tabelas
    (o mesmo usuário pode ler outra tabela a cada 4 min e esta só de vez em quando). Análises antigas não têm sessões e
    dias da aresta; o esporádico do fluxo é o da aresta que limita."""
    b = f.get("binding") or {}
    out = {"consumida_min": b.get("consumida_min"), "p90_min": b.get("p90_min"),
           "esporadico": bool(b["esporadico"] if "esporadico" in b else f.get("esporadico")), "tabela_binding": b.get("tabela")}
    if b.get("necessaria_min") is not None or f.get("necessaria_min") is not None:
        out["necessaria_min"] = b.get("necessaria_min", f.get("necessaria_min"))
    if b.get("sessoes") is not None:
        out.update(sessoes_binding=b["sessoes"], dias_binding=b.get("dias"))
    if b.get("horas"):
        out["horas"] = b["horas"]
    return out


@app.get("/api/tempestividade/mapa")
def tempestividade_mapa(request: Request, fonte: str | None = None, workspace: str = "", origem: str = "", workspaces: str = "",
                        scan_id: str = ""):
    """Mapa completo: todos os fluxos guardados da última análise da fonte (ou só os de um workspace), com nós,
    arestas e os produtores para o filtro. `workspaces` é o filtro global da tela."""
    pessoa(request)
    fonte = _fonte(fonte)
    _, t, achados = _tempestividade(fonte, workspaces, scan_id)
    fluxos = [f for f in t.get("fluxos") or [] if (not workspace or f["workspace_id"] == workspace) and (not origem or f["origem"] == origem)]
    # O navegador não desenha milhares de nós: acima do limite entram os fluxos com oportunidade primeiro (maior
    # economia), até o limite, e a tela pede para filtrar por workspace ou abrir o fluxo pelo produtor.
    prio = {"oportunidade": 0, "limitado": 1, "sem_consumidor": 2, "ok": 3}
    total_fluxos, ids_vistos, escolhidos = len(fluxos), set(), []
    for f in sorted(fluxos, key=lambda x: (prio.get(x.get("status"), 9), -(x.get("economia_mensal") or 0))):
        novos = {(f["origem"], i) for i in f.get("ids") or []} - ids_vistos
        if escolhidos and len(ids_vistos) + len(novos) > MAX_NOS_MAPA:
            continue
        ids_vistos |= novos
        escolhidos.append(f)
    fluxos = escolhidos
    origens = sorted({f["origem"] for f in fluxos})
    out: dict[str, Any] = {"fonte": fonte, "workspace": workspace, "moeda": CFG["moeda"], "fuso_horario": CFG["fuso_horario"],
                           "nos": [], "arestas": [], "produtores": [],
                           "corte": {"fluxos": len(fluxos), "total": total_fluxos} if len(fluxos) < total_fluxos else None}
    nomes = _nomes_ws(fonte)
    for o in origens:
        fo = [f for f in fluxos if f["origem"] == o]
        g = _grafo_ids(t, o, [i for f in fo for i in f.get("ids") or []], [], None, None,
                       {str(f["workspace_id"]) for f in fo}, nomes)
        out["nos"] += [{**n, "origem": o} for n in g["nos"]]
        out["arestas"] += g["arestas"]
        out["produtores"] += [{k: f.get(k) for k in ("chave", "raiz", "produtor_nome", "produtor_tipo", "status", "workspace_nome",
                                                   "economia_mensal", "origem")} for f in fo]
    return out


@app.get("/api/tempestividade/{chave}")
def tempestividade_grafo(chave: str, request: Request, fonte: str | None = None, workspaces: str = "", scan_id: str = ""):
    """Grafo do fluxo de um produtor: nós (tipo, nome, cadência atual, consumida, necessária e status) e arestas,
    com o caminho até o consumidor que limita a cadência."""
    pessoa(request)
    fonte = _fonte(fonte)
    _, t, achados = _tempestividade(fonte, workspaces, scan_id)
    f = next((x for x in t.get("fluxos") or [] if x["chave"] == chave), None)
    if not f:
        raise HTTPException(404, "Fluxo não encontrado na última análise desta fonte.")
    binding = (f.get("binding") or {}).get("id")
    g = _grafo_ids(t, f["origem"], f.get("ids") or [], f.get("caminho") or [], f["raiz"], binding,
                   {str(f["workspace_id"])}, _nomes_ws(fonte), f)
    out = {**{k: v for k, v in f.items() if k != "ids"}, **(achados.get(f.get("finding_id")) or {}), **g,
           "moeda": CFG["moeda"], "fuso_horario": CFG["fuso_horario"]}
    nb = next((n for n in g["nos"] if n["id"] == binding), None)
    if nb and out.get("binding") and nb["nome"] != out["binding"]["nome"]:
        velho = out["binding"]["nome"]
        out["binding"] = {**out["binding"], "nome": nb["nome"]}
        out["explicacao"] = {k: v.replace(velho, f"“{nb['nome']}”") for k, v in (out.get("explicacao") or {}).items()}
    return out


# --------------------------------------------------------------------------- o que roda por trás

@app.get("/api/catalogo-tecnico")
def catalogo_tecnico(request: Request, fonte: str | None = None):
    """Checks do registro de regras com SQL, system tables, APIs, limiares, gravação, ação e duração
    média nas últimas análises da fonte; e os componentes de execução desta instalação."""
    pessoa(request)
    fonte = _fonte(fonte)
    if fonte == pacote.FONTE_IMPORTADO:
        cat = (STATE.get("importado") or {}).get("catalogo") or {}
        checks = cat.get("checks") or []
        return {"system_tables": sorted({t for c in checks for t in c.get("system_tables") or []}), "schema_fontes": "—",
                "sintetico": False, "paralelismo": rules.engine.MAX_WORKERS, **cat, "checks": checks, "componentes": [],
                "fonte": fonte, "importado": True}
    return catalogo.catalogo(CFG, TH, list(STORE.scans), fonte, READER.identity, EXECUTOR.client_id or "",
                             EXECUTOR.configured, tracing.ESTADO)


# --------------------------------------------------------------------------- custo de rodar o app

_CUSTO_APP: dict[tuple, dict] = {}
CUSTO_APP_TTL_S = 6 * 3600


def _identidade_app() -> dict:
    """Nome do app, SP do app (client id) e jobs do bundle: no Databricks Apps vêm do ambiente; local,
    o SP é lido da API do app (só leitura)."""
    nome = os.getenv("DATABRICKS_APP_NAME") or CFG.get("app_nome") or "lakehouse-efficiency-studio"
    sp = os.getenv("DATABRICKS_CLIENT_ID") or STATE.get("sp_app") or ""
    if not sp:
        try:
            sp = READER.api("GET", f"/api/2.0/apps/{nome}").get("service_principal_client_id") or ""
            STATE["sp_app"] = sp
        except DatabricksError:
            sp = ""
    return {"app": nome, "sp": sp, "jobs": catalogo.jobs_app(CFG)}


def _ws_meta(fonte: str) -> dict:
    try:
        return STATE.get("ws_por_fonte", {}).get(fonte) or {w["workspace_id"]: w for w in _workspaces(fonte)}
    except DatabricksError:
        return {}


@app.get("/api/custo-app")
def custo_app_get(request: Request, fonte: str | None = None, dias: int = 30, atualizar: bool = False):
    """Custo de rodar o app: medido nas system tables reais e projeção para o ambiente da fonte. O cálculo
    leva minutos (volumes de todos os workspaces): sem resultado recente, devolve um job_id para acompanhar."""
    pessoa(request)
    fonte = _fonte(fonte)
    _nao_importado(fonte)
    dias = max(7, min(int(dias), 90))
    chave = (fonte, dias)
    atual = _CUSTO_APP.get(chave) or {}
    if atual.get("resultado") and not atualizar and time.time() - atual["t"] < CUSTO_APP_TTL_S:
        return atual["resultado"]
    jid = atual.get("job")
    if jid and (_jobs.get(jid) or {}).get("state") == "running":
        return {"job_id": jid}

    def run():
        meta_real = _ws_meta("real") if "real" in sources.origens(CFG, "misto") or CFG["modo"] == "producao" else {}
        meta = {**_ws_meta(fonte), **meta_real} if fonte != "sintetico" else {**meta_real, **_ws_meta("sintetico")}
        hub = next((w for w, m in meta.items() if m.get("hub")), None)
        limite = time.strftime("%Y-%m-%d", time.gmtime(time.time() - dias * 86400))
        aud = [a for a in STORE.list_audit(500) if str(a.get("ts", ""))[:10] >= limite]
        res = custo_app.coletar(
            READER, CFG, fonte=fonte, dias=dias, identidade=_identidade_app(), ws_hub=hub, scans=list(STORE.scans),
            n_analises=sum(1 for a in aud if a["evento"] == "scan"),
            n_chamadas_ia=sum(1 for a in aud if a["evento"] == "guia_gerado") + len(_cache_ia),
            tier=_tier("real") if meta_real else str(CFG.get("tier") or "PREMIUM").upper(), cloud=ADAPTER_REAL.cloud,
            nomes={w: m.get("workspace_name") or w for w, m in meta.items()})
        res.update(fonte=fonte, calculado_em=time.strftime("%Y-%m-%dT%H:%M:%S"), identidade=_identidade_app())
        _CUSTO_APP.setdefault(chave, {}).update(t=time.time(), resultado=res)
        return res

    # Atualiza no lugar: o cálculo pode terminar antes desta linha, e substituir o dicionário perderia o resultado.
    out = _start(run)
    _CUSTO_APP.setdefault(chave, {})["job"] = out["job_id"]
    return out


# --------------------------------------------------------------------------- exportar e saúde

def _sufixo_recorte(s: dict) -> str:
    f = s.get("filtro") or {}
    return f"-{len(f['presentes'])}-de-{f['total']}-ws" if f and not f.get("completo") else ""


@app.get("/api/export.csv")
def export_csv(request: Request, lang: str = "pt-BR", fonte: str | None = None, workspaces: str = "", scan_id: str = ""):
    pessoa(request)
    lang = _lang(lang)
    fonte = _fonte(fonte)
    s = _recortar(_analise(fonte, scan_id) or {"findings": []}, _ids_filtro(workspaces, fonte), fonte)
    fs = [_with_disp(f) for f in s["findings"]]
    cas = cascata(fs)
    matriz(fs, cas["por_achado"])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["origem", "check", "categoria", "severidade", "workspace", "area", "objeto_tipo", "objeto_id", "objeto", "titulo",
                f"economia_mensal_{CFG['moeda']}", f"economia_cascata_{CFG['moeda']}", "confianca", "esforco", "quadrante",
                "acao", "link"])
    for f in fs:
        w.writerow([f.get("origem", "sintetico"), f["check_id"], f["categoria"], f["severidade"], f["workspace_nome"], f.get("area") or "",
                    f["objeto_tipo"], f["objeto_id"], f["objeto_nome"], f["titulo"][lang], f["economia_mensal"],
                    cas["por_achado"].get(f["id"], 0.0), f["confianca"], f["esforco"], f.get("quadrante", ""),
                    (f.get("acao") or {}).get("tipo", ""), f["link"]])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=lakehouse-efficiency-studio-achados-{fonte}{_sufixo_recorte(s)}.csv"})


@app.get("/api/export/inventario.csv")
def export_inventario(request: Request, fonte: str | None = None, workspaces: str = "", scan_id: str = ""):
    """Inventário de compute (C38) da última análise da fonte, para levar ao time de plataforma."""
    pessoa(request)
    fonte = _fonte(fonte)
    s = _recortar(_analise(fonte, scan_id) or {}, _ids_filtro(workspaces, fonte), fonte)
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = rules.COLUNAS_INVENTARIO
    w.writerow([c if c != "custo_dbu_mensal" else f"custo_dbu_mensal_{CFG['moeda']}" for c in cols])
    for r in s.get("inventario") or []:
        w.writerow([" ".join(r[c]) if isinstance(r.get(c), list) else r.get(c, "") for c in cols])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=lakehouse-efficiency-studio-inventario-{fonte}{_sufixo_recorte(s)}.csv"})


# --------------------------------------------------------------------------- pacote "Exportar para análise"

_MAPAS: dict[str, dict] = {}       # export_id -> mapeamento pseudônimo -> original (só em memória, 24 h)
MAPA_TTL_S = 24 * 3600


def _scan_da_fonte(fonte: str, scan_id: str = "") -> dict:
    s = (_scan_por_id(scan_id) if fonte != pacote.FONTE_IMPORTADO else
         next((x for x in reversed(STORE.scans) if x.get("scan_id") == scan_id), None)) if scan_id else STORE.latest_scan(fonte)
    if not s or (s.get("fonte") or "sintetico") != fonte:
        raise HTTPException(404, "Análise não encontrada nesta fonte.")
    return s


def _resumo_pacote(s: dict) -> tuple[list[dict], dict]:
    fs = [_with_disp(f) for f in s.get("findings") or []]
    cas = cascata(fs)
    mz = matriz(fs, cas["por_achado"])
    for f in fs:
        f["economia_liquida"] = cas["por_achado"].get(f["id"], 0.0)
        f.pop("disponibilidade", None)
    resumo = {"overview": s.get("overview") or {}, "cascata": cas, "matriz": mz, "status": s.get("status") or {},
              "tempestividade": s.get("tempestividade") or {}, "inventario": s.get("inventario") or [],
              "tabelas": s.get("tabelas") or [], "ao_vivo": s.get("ao_vivo") or {},
              "recorte_c02": rules.checks.recorte_c02(fs, CFG)}
    return fs, resumo


def _gerar_pacote(p, fonte: str, scan_id: str, anonimizar: bool, lang: str, workspaces: str,
                  progresso: Callable[[str, float], None] | None = None) -> tuple[bytes, str, str]:
    """Monta o pacote (ver pacote.py), registra na auditoria e guarda o mapeamento. Devolve ZIP, nome e export_id."""
    s = _recortar(_scan_da_fonte(fonte, scan_id), _ids_filtro(workspaces, fonte), fonte)
    if s.get("filtro") and not s["filtro"]["presentes"]:
        raise HTTPException(404, "Nenhum dos workspaces selecionados está nesta análise.")
    fs, resumo = _resumo_pacote(s)
    # Catálogo técnico sem os componentes da instalação (identidades, warehouse, endpoint, experimento).
    cat = {k: v for k, v in catalogo.catalogo(CFG, TH, list(STORE.scans), fonte, "", "", False, tracing.ESTADO).items()
           if k not in ("componentes", "schema_fontes")} if fonte != pacote.FONTE_IMPORTADO else \
        {k: v for k, v in ((STATE.get("importado") or {}).get("catalogo") or {}).items() if k != "componentes"}
    origem = sources.origens(CFG, fonte)[0] if fonte != pacote.FONTE_IMPORTADO else fonte
    props = {**{str(w): (v or {}).get("proposito") for w, v in ((STATE.get("propositos") or {}).get(origem) or {}).items()},
             **{str(f["workspace_id"]): f.get("workspace_proposito") for f in fs if f.get("workspace_proposito")}}
    dados, mapa, man = pacote.exportar(s, fs, resumo, cat, CFG, TH, VERSION, p.email, anonimizar, props, lang, progresso)
    eid = uuid.uuid4().hex[:12]
    STORE.audit("pacote_exportado", pessoa=p.as_dict(), detalhes={
        "export_id": eid, "scan_id": s.get("scan_id"), "fonte": fonte, "anonimizado": anonimizar, "lang": lang,
        "achados": len(fs), "bytes": len(dados), "recorte": _sufixo_recorte(s).strip("-") or None})
    for k in [k for k, v in _MAPAS.items() if time.time() - v["t"] > MAPA_TTL_S]:
        _MAPAS.pop(k, None)
    if anonimizar:
        _MAPAS[eid] = {"t": time.time(), "email": p.email, "scan_id": s.get("scan_id"), "mapa": mapa}
    nome = f"les-analise-{fonte}-{(s.get('iniciado_em') or '')[:10]}{_sufixo_recorte(s)}{'-anonimizada' if anonimizar else ''}.zip"
    return dados, nome, eid


def _resposta_pacote(dados: bytes, nome: str, eid: str, anonimizar: bool) -> Response:
    return Response(dados, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename={nome}", "X-LES-Export-Id": eid, "X-LES-Anonimizado": str(anonimizar).lower(),
        "Access-Control-Expose-Headers": "X-LES-Export-Id, X-LES-Anonimizado, Content-Disposition"})


@app.get("/api/export/pacote")
def export_pacote(request: Request, fonte: str | None = None, scan_id: str = "", anonimizar: bool = True, lang: str = "pt-BR",
                  workspaces: str = ""):
    """ZIP para um especialista da Databricks avaliar as recomendações (ver pacote.py). Com anonimização (padrão), o
    mapeamento fica no servidor por 24 h e sai só pelo /api/export/mapa/{export_id}, para quem exportou.
    Com `workspaces` (filtro global da tela), o pacote leva só o recorte, com a visão geral recalculada.
    Síncrono: análises grandes passam do tempo limite do proxy; a tela usa /api/export/pacote/iniciar."""
    p = pessoa(request)
    dados, nome, eid = _gerar_pacote(p, _fonte(fonte), scan_id, anonimizar, _lang(lang), workspaces)
    return _resposta_pacote(dados, nome, eid, anonimizar)


_EXPORTS: dict[str, dict] = {}     # job_id -> geração do pacote em segundo plano (ZIP em memória por EXPORT_TTL_S)
EXPORT_TTL_S = 30 * 60


def _export_do_job(job_id: str, p) -> dict:
    j = _EXPORTS.get(job_id)
    if not j or time.time() - j["t"] > EXPORT_TTL_S:
        raise HTTPException(404, "Exportação não encontrada ou expirada (o ZIP fica 30 min no servidor).")
    if j["email"] != p.email and "admin" not in p.papeis:
        raise HTTPException(403, "Só quem exportou (ou um admin) acompanha e baixa esta exportação.")
    return j


@app.post("/api/export/pacote/iniciar")
def export_pacote_iniciar(request: Request, fonte: str | None = None, scan_id: str = "", anonimizar: bool = True,
                          lang: str = "pt-BR", workspaces: str = ""):
    """Gera o pacote em segundo plano: devolve o job_id na hora; a tela acompanha pelo status e baixa quando fica pronto."""
    p = pessoa(request)
    fonte, lang = _fonte(fonte), _lang(lang)
    _scan_da_fonte(fonte, scan_id)
    for k in [k for k, v in _EXPORTS.items() if time.time() - v["t"] > EXPORT_TTL_S]:
        _EXPORTS.pop(k, None)
    job_id = uuid.uuid4().hex[:12]
    j = {"t": time.time(), "email": p.email, "etapa": "fila", "pct": 0, "pronto": False, "erro": "", "anonimizar": anonimizar,
         "dados": None, "nome": "", "export_id": "", "bytes": 0}
    _EXPORTS[job_id] = j

    def avanco(etapa: str, fracao: float) -> None:
        j.update(etapa=etapa, pct=round(100 * fracao))

    def rodar() -> None:
        try:
            dados, nome, eid = _gerar_pacote(p, fonte, scan_id, anonimizar, lang, workspaces, avanco)
            j.update(dados=dados, nome=nome, export_id=eid, bytes=len(dados), etapa="pronto", pct=100, pronto=True)
        except HTTPException as e:
            j.update(erro=str(e.detail), etapa="erro")
        except Exception as e:  # noqa: BLE001
            j.update(erro=f"{type(e).__name__}: {e}", etapa="erro")

    threading.Thread(target=rodar, name=f"export-{job_id}", daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/export/pacote/status/{job_id}")
def export_pacote_status(job_id: str, request: Request):
    j = _export_do_job(job_id, pessoa(request))
    return {k: j[k] for k in ("etapa", "pct", "pronto", "erro", "bytes", "nome", "export_id", "anonimizar")}


@app.get("/api/export/pacote/baixar/{job_id}")
def export_pacote_baixar(job_id: str, request: Request):
    j = _export_do_job(job_id, pessoa(request))
    if not j["pronto"]:
        raise HTTPException(409, j["erro"] or "O pacote ainda está sendo gerado.")
    return _resposta_pacote(j["dados"], j["nome"], j["export_id"], j["anonimizar"])


@app.get("/api/export/mapa/{export_id}")
def export_mapa(export_id: str, request: Request):
    """Mapeamento pseudônimo -> original de uma exportação anonimizada, só para quem exportou (ou admin), por 24 h."""
    p = pessoa(request)
    m = _MAPAS.get(export_id)
    if not m or time.time() - m["t"] > MAPA_TTL_S:
        raise HTTPException(404, "Mapeamento não encontrado ou expirado (fica 24 h no servidor, só em memória).")
    if m["email"] != p.email and "admin" not in p.papeis:
        raise HTTPException(403, "Só quem exportou (ou um admin) baixa o mapeamento.")
    STORE.audit("pacote_mapa_baixado", pessoa=p.as_dict(), detalhes={"export_id": export_id, "scan_id": m["scan_id"]})
    corpo = json.dumps({"export_id": export_id, "scan_id": m["scan_id"], "pseudonimo_para_original": m["mapa"]},
                       ensure_ascii=False, indent=1)
    return Response(corpo, media_type="application/json",
                    headers={"Content-Disposition": f"attachment; filename=les-mapeamento-{export_id}.json"})


@app.post("/api/import/pacote")
async def import_pacote(request: Request):
    """Carrega um ZIP exportado como análise somente leitura (fonte "importado"), só em memória. Admin."""
    p = pessoa(request, "admin")
    if int(request.headers.get("content-length") or 0) > pacote.MAX_BYTES:
        raise HTTPException(413, f"Pacote maior que {pacote.MAX_BYTES // (1024 * 1024)} MB.")
    dados = await request.body()
    try:
        lido = pacote.ler(dados)
    except pacote.PacoteInvalido as e:
        raise HTTPException(e.status, str(e)) from None
    scan = pacote.como_analise(lido)
    with STORE._lock:
        STORE.scans = [x for x in STORE.scans if x.get("fonte") != pacote.FONTE_IMPORTADO] + [scan]
    meta = {**scan["importado"], "scan_id": scan["scan_id"], "achados": len(scan["findings"]),
            "workspaces": len(scan["workspaces"]), "importado_por": p.email, "importado_em": time.strftime("%Y-%m-%dT%H:%M:%S")}
    STATE["importado"] = {"meta": meta, "catalogo": lido.get("catalogo_tecnico") or {}}
    STORE.audit("pacote_importado", pessoa=p.as_dict(), detalhes={"scan_id": scan["scan_id"], "bytes": len(dados),
                                                                 "anonimizado": meta.get("anonimizado"), "achados": meta["achados"]})
    return {"ok": True, "fonte": pacote.FONTE_IMPORTADO, **meta}


@app.delete("/api/import/pacote")
def import_remover(request: Request):
    p = pessoa(request, "admin")
    with STORE._lock:
        STORE.scans = [x for x in STORE.scans if x.get("fonte") != pacote.FONTE_IMPORTADO]
    STATE.pop("importado", None)
    STORE.audit("pacote_removido", pessoa=p.as_dict(), detalhes={})
    return {"ok": True}


@app.post("/api/admin/recarregar")
def recarregar(request: Request):
    """Relê do Delta o que não está em memória (análises de todas as fontes, mudanças, auditoria, configuração)."""
    p = pessoa(request, "admin")
    if not isinstance(STORE, DeltaStore):
        return {"carga": _carga_info(), "analises": []}
    with _recarga_lock:
        STORE.load()
        _aplicar_ajustes()
        if STATE["store_ok"]:
            STATE["store_erro"] = STORE.erro_carga()
    try:
        STORE.audit("analises_recarregadas", pessoa=p.as_dict(), detalhes={"ok": STORE.carga["ok"], "erros": STORE.carga["erros"]})
    except DatabricksError:
        pass
    return {"carga": _carga_info(), "analises": [{k: s.get(k) for k in ("scan_id", "fonte", "iniciado_em", "aviso_carga")}
                                                 | {"achados": len(s.get("findings", []))} for s in STORE.latest_scans()]}


@app.get("/api/health")
def health(request: Request):
    """Síncrona: com muitas fontes leva minutos (uma consulta por view, em série). A tela usa /api/health/iniciar."""
    pessoa(request, "admin")
    return _saude()


@app.post("/api/health/iniciar")
def health_iniciar(request: Request):
    """Verificação de saúde em segundo plano: o proxy do Databricks Apps corta requisições perto de 60 s."""
    pessoa(request, "admin")
    return _start(_saude)


def _saude() -> dict[str, Any]:
    out: dict[str, Any] = {"versao": VERSION, "modo": CFG["modo"], "fontes": {}, "store": {"ok": STATE["store_ok"],
                                                                                        "erro": STATE["store_erro"],
                                                                                        "carga": _carga_info(),
                                                                                        "gravacao_erros": getattr(STORE, "persist_errors", [])[-5:]}}
    for origem in sources.origens(CFG, "misto"):
        s = sources.Sources(CFG, origem)
        chave = "fontes" if origem == "sintetico" or CFG["modo"] == "producao" else "fontes_real"
        out.setdefault(chave, {})
        for nome in sources.CONTRATO:
            try:
                desc = READER.sql(f"DESCRIBE {getattr(s, nome)}")
                falta = sources.missing_columns(desc, nome)
                linhas = READER.sql(f"SELECT count(*) AS n FROM (SELECT 1 FROM {getattr(s, nome)} LIMIT 1)")[0]["n"]
                out[chave][nome] = {"ok": not falta and bool(linhas), "faltando": falta, "vazia": not linhas}
            except DatabricksError as e:
                out[chave][nome] = {"ok": False, "erro": e.message[:200]}
    # Acesso direto do SP leitor às system tables (sem a camada de views): mostra os grants que
    # faltariam se as views não fossem usadas. Conceder SELECT em system.* é com o admin do metastore.
    out["acesso_direto"] = {}
    for nome in sources.CONTRATO:
        try:
            READER.sql(f"SELECT 1 FROM {sources.SYSTEM[nome]} LIMIT 1")
            out["acesso_direto"][sources.SYSTEM[nome]] = {"ok": True}
        except DatabricksError as e:
            out["acesso_direto"][sources.SYSTEM[nome]] = {"ok": False, "erro": e.message[:160]}
    # Leitura de configuração (dry-run e camada ao vivo): o que a identidade de leitura enxerga.
    try:
        est = live.coletar(READER.api_at, CFG.get("workspace_hub", ""))
        out["leitura_api"] = {"ok": not est["erros"], "clusters_visiveis": len(est["clusters"]), "jobs_visiveis": len(est["jobs"]),
                              "erros": est["erros"]}
    except DatabricksError as e:
        out["leitura_api"] = {"ok": False, "erro": e.message[:200]}
    try:
        READER.llm([{"role": "user", "content": "Responda só: ok"}], max_tokens=5)
        out["llm"] = {"ok": True, "endpoint": CFG["llm_endpoint"]}
    except DatabricksError as e:
        out["llm"] = {"ok": False, "erro": e.message[:200]}
    out["tracing"] = {"ok": tracing.ESTADO["ativo"], "experimento": tracing.ESTADO["experimento"], "erro": tracing.ESTADO["erro"]}
    out["executor"] = {}
    for h in CFG["executor"].get("workspaces", []):
        try:
            if not EXECUTOR.configured:
                raise DatabricksError(500, "segredo do SP executor não configurado")
            EXECUTOR.token_check(h)
            out["executor"][h] = {"ok": True}
        except DatabricksError as e:
            out["executor"][h] = {"ok": False, "erro": e.message[:200]}
    if isinstance(STORE, DeltaStore):
        t = f"`{CFG['catalogo_app']}`.`{CFG['schema_controle']}`.`saude_teste`"
        try:
            READER.sql(f"CREATE TABLE IF NOT EXISTS {t} (id STRING, ts TIMESTAMP)")
            tid = uuid.uuid4().hex[:8]
            READER.sql(f"INSERT INTO {t} VALUES ('{tid}', current_timestamp())")
            READER.sql(f"DELETE FROM {t} WHERE id = '{tid}'")
            out["gravacao"] = {"ok": True}
        except DatabricksError as e:
            out["gravacao"] = {"ok": False, "erro": e.message[:200]}
    return out


# --------------------------------------------------------------------------- estáticos

app.mount("/static", StaticFiles(directory=os.path.join(APP_DIR, "static")), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(APP_DIR, "static", "index.html"))
