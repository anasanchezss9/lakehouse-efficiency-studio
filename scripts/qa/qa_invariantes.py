"""
QA do LES: invariantes sobre uma análise servida pelo app local (LES_STORE=memory), pela API, como a tela usa.
Só leitura: GET em todas as telas e a exportação em segundo plano (POST iniciar, que só gera o ZIP em memória).
Nunca chama rotas que mudam algo (done, resolvido, dryrun, changes, admin).

  python scripts/qa/qa_invariantes.py --base http://localhost:8765 --fonte sintetico --saida /tmp/qa
  python scripts/qa/qa_invariantes.py --fonte real --fluxos 60 --saida /tmp/qa

Sai com código 1 quando há achado de severidade alta. Grava qa-<fonte>.json e qa-<fonte>.md em --saida.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "app"))

# Limites que já viraram bug quando um número da tela bateu exatamente neles (corte de gravação ou de consulta).
LIMITES = {300, 500, 1000, 1500, 2000, 3000, 5000, 10000, 20000, 100000}
LENTO_S, MUITO_LENTO_S = 10.0, 30.0          # o proxy do Databricks Apps corta requisições longas (~60 s)
TEXTO_RUIM = re.compile(r"\bNone\b(?! of)|\bnan\b|\bNaN\b|undefined|\[object |\{[a-z_]+\}|\binf\b|R\$ ?-\d|BRL -\d|US\$ ?-\d")
# Faixa de economia que cruza o zero ("de BRL -3.067 a +BRL 4.090") é intencional: o número negativo é o extremo da faixa.
FAIXA = re.compile(r"(?:de|from) (?:R\$|BRL|US\$) ?-[\d.,]+ (?:a|to) \+")
STATUS_FLUXO = {"oportunidade", "limitado", "sem_consumidor", "ok", "parado"}
CONFIANCAS = {"alta", "media", "baixa"}

achados: list[dict] = []
tempos: list[tuple[str, float]] = []


def falha(sev: str, area: str, msg: str, **evid) -> None:
    achados.append({"sev": sev, "area": area, "msg": msg, "evid": evid})


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def req(self, metodo: str, path: str, timeout: float = 600) -> tuple[int, bytes, float, dict]:
        t0 = time.time()
        r = urllib.request.Request(self.base + path, method=metodo)
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                corpo, st, hd = resp.read(), resp.status, dict(resp.headers)
        except urllib.error.HTTPError as e:
            corpo, st, hd = e.read(), e.code, dict(e.headers or {})
        dt = time.time() - t0
        tempos.append((f"{metodo} {path.split('?')[0]}", dt))
        if dt > MUITO_LENTO_S:
            falha("alta", "desempenho", f"{metodo} {path} levou {dt:.0f} s (o proxy do Apps corta perto de 60 s)")
        elif dt > LENTO_S:
            falha("media", "desempenho", f"{metodo} {path} levou {dt:.0f} s")
        return st, corpo, dt, hd

    def json(self, path: str, esperado: int = 200) -> dict | list | None:
        st, corpo, _, _ = self.req("GET", path)
        if st != esperado:
            falha("alta", "api", f"GET {path} respondeu {st}", corpo=corpo[:300].decode("utf-8", "replace"))
            return None
        return json.loads(corpo)


def num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def textos(f: dict) -> list[str]:
    out = []
    for k in ("titulo", "resumo"):
        v = f.get(k) or {}
        out += [v.get("pt-BR") or "", v.get("en") or ""] if isinstance(v, dict) else [str(v)]
    return out


def i18n() -> tuple[dict, dict]:
    base = os.path.join(ROOT, "frontend", "src", "i18n")
    return (json.load(open(os.path.join(base, "pt-BR.json"))), json.load(open(os.path.join(base, "en.json"))))


# --------------------------------------------------------------------------- checagens

def checar_achados(scan: dict) -> None:
    pt, en = i18n()
    fs = scan.get("findings") or []
    ids = [f.get("id") for f in fs]
    if len(ids) != len(set(ids)):
        falha("alta", "achados", "ids de achado repetidos", repetidos=len(ids) - len(set(ids)))
    por_check: dict[str, int] = {}
    sem_rotulo: set[str] = set()
    for f in fs:
        por_check[f["check_id"]] = por_check.get(f["check_id"], 0) + 1
        e, base = num(f.get("economia_mensal")), num(f.get("custo_base_mensal"))
        if e is None or e < 0:
            falha("alta", "achados", "economia negativa ou inválida", id=f["id"], check=f["check_id"], v=f.get("economia_mensal"))
        elif base and e > base * 1.01 + 1:
            falha("alta", "achados", "economia maior que o custo do objeto", id=f["id"], check=f["check_id"], economia=e, base=base)
        if f.get("confianca") not in CONFIANCAS:
            falha("media", "achados", "confiança fora de alta/media/baixa", id=f["id"], v=f.get("confianca"))
        for tx_ in textos(f):
            faixas = [r.span() for r in FAIXA.finditer(tx_)]
            m = next((x for x in TEXTO_RUIM.finditer(tx_) if not any(a <= x.start() < b for a, b in faixas)), None)
            if m:
                falha("media", "texto", f"texto do achado com '{m.group(0)}'", id=f["id"], check=f["check_id"], trecho=tx_[max(0, m.start() - 60):m.end() + 60])
                break
        if (f.get("titulo") or {}).get("pt-BR") and (f.get("titulo") or {}).get("pt-BR") == (f.get("titulo") or {}).get("en"):
            falha("baixa", "texto", "título igual em pt-BR e en (tradução faltando?)", id=f["id"], check=f["check_id"])
        wn, wid = str(f.get("workspace_nome") or ""), str(f.get("workspace_id") or "")
        if wid and wn == wid:
            falha("baixa", "achados", "workspace sem nome (mostra o id)", id=f["id"], ws=wid)
        for ev_ in f.get("evidencia") or []:
            k = ev_.get("k")
            if k and (f"ev.{k}" not in pt or f"ev.{k}" not in en):
                sem_rotulo.add(k)
            if isinstance(ev_.get("v"), float) and not math.isfinite(ev_["v"]):
                falha("alta", "achados", "evidência com valor infinito/NaN", id=f["id"], k=k)
        link = f.get("link") or ""
        if link and not link.startswith("https://"):
            falha("media", "achados", "link do objeto sem https", id=f["id"], link=link[:80])
    if sem_rotulo:
        falha("media", "i18n", "evidências sem rótulo ev.<chave> no pt-BR ou en", chaves=sorted(sem_rotulo))
    for c, n in por_check.items():
        if n in LIMITES:
            falha("media", "corte", f"{c} tem exatamente {n} achados: é um limite de consulta/gravação?", check=c)


def checar_cascata(scan: dict) -> None:
    cas = scan.get("cascata") or {}
    liq, bruto = num(cas.get("liquido")) or 0, num(cas.get("bruto")) or 0
    if liq > bruto + 0.01:
        falha("alta", "cascata", "líquido maior que o bruto", liquido=liq, bruto=bruto)
    soma = sum(num(f.get("economia_liquida")) or 0 for f in scan.get("findings") or [])
    if abs(soma - liq) > max(1.0, liq * 0.001):
        falha("alta", "cascata", "soma da economia líquida dos achados difere do total da cascata", soma=round(soma, 2), liquido=liq)
    passos = sum(num(p.get("liquido")) or 0 for p in cas.get("passos") or [])
    if cas.get("passos") and abs(passos - liq) > max(1.0, liq * 0.001):
        falha("media", "cascata", "soma dos passos da cascata difere do total", passos=round(passos, 2), liquido=liq)


def checar_matriz(scan: dict) -> None:
    mz = scan.get("matriz") or {}
    fs = {f["id"]: f for f in scan.get("findings") or []}
    for p in mz.get("pontos") or []:
        f = fs.get(p["id"])
        if not f:
            falha("alta", "matriz", "ponto da matriz sem achado", id=p["id"])
            continue
        if abs((num(p.get("economia")) or 0) - (num(f.get("economia_liquida")) or 0)) > 0.02:
            falha("media", "matriz", "economia do ponto difere da líquida do achado", id=p["id"], ponto=p.get("economia"),
                  achado=f.get("economia_liquida"))
    soma_q = sum(v.get("economia", 0) for v in (mz.get("por_quadrante") or {}).values())
    soma_p = sum(p.get("economia", 0) for p in mz.get("pontos") or [])
    if abs(soma_q - soma_p) > 1:
        falha("media", "matriz", "tabela de quadrantes não soma os pontos", quadrantes=round(soma_q, 2), pontos=round(soma_p, 2))


def checar_tabelas(scan: dict) -> None:
    tabs = scan.get("tabelas") or []
    tot = (scan.get("tabelas_totais") or {}).get("total")
    if not tot:
        falha("baixa", "tabelas", "análise sem tabelas_totais (anterior à 0.2.2?): indicadores contam só a lista guardada")
        return
    if tot["tabelas"] < len(tabs):
        falha("alta", "tabelas", "total de tabelas menor que a lista guardada", total=tot["tabelas"], lista=len(tabs))
    s = tot["sem_leitura"]
    if not (s["30"]["n"] >= s["60"]["n"] >= s["90"]["n"]):
        falha("alta", "tabelas", "sem leitura há 30 ≥ 60 ≥ 90 dias não vale", sem_leitura=s)
    sem90_lista = sum(1 for t in tabs if not t.get("leituras_janela"))
    if sem90_lista > s["90"]["n"]:
        falha("alta", "tabelas", "a lista tem mais não lidas do que o total", lista=sem90_lista, total=s["90"]["n"])
    for k, v in s.items():
        if v["n"] in LIMITES:
            falha("media", "corte", f"sem leitura há mais de {k} dias = {v['n']} exatos", total=v)
    internas = [t["tabela"] for t in tabs if t["tabela"].split(".")[-1].startswith("__") or t["tabela"].startswith(("__databricks_internal", "system."))
                or any(p.startswith("__") for p in t["tabela"].split(".")[1:2])]
    if internas:
        falha("media", "tabelas", "tabelas internas na aba Tabelas", exemplos=internas[:5])


def checar_tempestividade(api: Api, fonte: str, scan: dict, n_fluxos: int, qs: str) -> None:
    lista = api.json(f"/api/tempestividade?fonte={fonte}{qs}")
    if not lista:
        return
    fl = lista.get("fluxos") or []
    fs = {f["id"]: f for f in scan.get("findings") or []}
    for f in fl:
        if f.get("status") not in STATUS_FLUXO:
            falha("alta", "tempestividade", "status de fluxo desconhecido", chave=f["chave"], status=f.get("status"))
        e, base = num(f.get("economia_mensal")) or 0, num(f.get("base_mensal")) or 0
        if base and e > base * 1.01 + 1:
            falha("alta", "tempestividade", "economia do fluxo maior que o custo do produtor", produtor=f.get("produtor_nome"), e=e, base=base)
        if f.get("status") == "oportunidade":
            at, sug = num(f.get("cad_atual_min")), num(f.get("sugestao_min"))
            if not sug or (at and not f.get("continuo") and sug <= at):
                falha("alta", "tempestividade", "oportunidade com sugestão que não espaça a cadência", produtor=f.get("produtor_nome"), atual=at, sugestao=sug)
            if not f.get("binding"):
                falha("media", "tempestividade", "oportunidade sem consumidor limitante", produtor=f.get("produtor_nome"))
        if f.get("status") == "parado" and f.get("finding_id"):
            falha("alta", "tempestividade", "produtor parado virou achado", produtor=f.get("produtor_nome"))
        if f.get("finding_id") and f["finding_id"] not in fs:
            falha("media", "tempestividade", "fluxo aponta para achado que não está na análise", produtor=f.get("produtor_nome"))
        b = f.get("binding") or {}
        exp = (f.get("explicacao") or {}).get("pt-BR") or ""
        esp = b.get("esporadico", f.get("esporadico"))
        if b and f.get("status") in ("oportunidade", "limitado"):
            if esp and "esporádico" not in exp:
                falha("media", "tempestividade", "limitante esporádico, mas a explicação não diz", produtor=f.get("produtor_nome"))
            if not esp and "esporádico" in exp:
                falha("media", "tempestividade", "explicação diz esporádico e o limitante não é", produtor=f.get("produtor_nome"))
        m = TEXTO_RUIM.search(exp)
        if m:
            falha("media", "texto", f"explicação do fluxo com '{m.group(0)}'", produtor=f.get("produtor_nome"), trecho=exp[:200])
    if len(fl) in LIMITES:
        falha("media", "corte", f"tempestividade com exatamente {len(fl)} fluxos")
    # Detalhe de uma amostra: os de oportunidade e limitados primeiro, depois aleatórios.
    prio = [f for f in fl if f.get("status") in ("oportunidade", "limitado")]
    resto = [f for f in fl if f not in prio]
    random.Random(7).shuffle(resto)
    for f in (prio + resto)[:n_fluxos]:
        g = api.json(f"/api/tempestividade/{f['chave']}?fonte={fonte}{qs}")
        if not g:
            continue
        nos = {n["id"]: n for n in g.get("nos") or []}
        for a in g.get("arestas") or []:
            if a["de"] not in nos or a["para"] not in nos:
                falha("alta", "tempestividade", "aresta para nó que não veio no grafo", produtor=f.get("produtor_nome"), aresta=a)
                break
        for n in nos.values():
            nome = str(n.get("nome") or "")
            if n.get("tipo") == "tabela":
                curto = nome.split(".")[-1]
                if curto.startswith("__") or curto.startswith("event_log_") or nome.startswith("__databricks_internal"):
                    falha("media", "tempestividade", "tabela interna no grafo", produtor=f.get("produtor_nome"), tabela=nome)
                tem_cad = n.get("cad_atual_min") is not None or n.get("continuo")
                desenhado = any(a["para"] == n["id"] and nos[a["de"]].get("tipo") == "produtor" for a in g.get("arestas") or [])
                if tem_cad and not desenhado and not n.get("escritores"):
                    falha("media", "tempestividade", "tabela com cadência e sem escritor (cartão diria 'sem job')", tabela=nome)
                if (n.get("leitores_linhagem") or 0) < (n.get("leitores") or 0):
                    falha("media", "tempestividade", "leitores na linhagem menor que no grafo", tabela=nome)
        bid = (g.get("binding") or {}).get("id")
        if bid:
            nb = nos.get(bid)
            if not nb or not nb.get("binding"):
                falha("alta", "tempestividade", "consumidor limitante não marcado no grafo", produtor=f.get("produtor_nome"))
            elif nb.get("esporadico") != bool((g.get("binding") or {}).get("esporadico", g.get("esporadico"))):
                falha("media", "tempestividade", "cartão do limitante e fluxo divergem em 'esporádico'", produtor=f.get("produtor_nome"))
    if fl:
        ws = fl[0]["workspace_id"]
        m = api.json(f"/api/tempestividade/mapa?fonte={fonte}&workspace={ws}{qs}")
        if m:
            ids = {n["id"] for n in m.get("nos") or []}
            if len(ids) > 1500:
                falha("media", "tempestividade", "mapa com mais de 1.500 nós (trava o navegador)", nos=len(ids))
            if any(a["de"] not in ids or a["para"] not in ids for a in m.get("arestas") or []):
                falha("alta", "tempestividade", "mapa com aresta para nó ausente")


def checar_detalhes(api: Api, fonte: str, scan: dict, n: int, qs: str) -> None:
    fs = scan.get("findings") or []
    por_check: dict[str, list] = {}
    for f in fs:
        por_check.setdefault(f["check_id"], []).append(f)
    amostra = [x for v in por_check.values() for x in v[:2]][:n]
    for f in amostra:
        d = api.json(f"/api/findings/{f['id']}?fonte={fonte}{qs}")
        if d is None:
            continue
        det = d.get("finding") or d
        if det.get("id") != f["id"]:
            falha("alta", "detalhe", "detalhe devolveu outro achado", pedido=f["id"], veio=det.get("id"))
        ex = det.get("extra") or {}
        if f["check_id"] == "C08" and ex.get("tabela", {}).get("produtor_tipo") in ("JOB", "PIPELINE") and not ex.get("link_produtor"):
            falha("media", "detalhe", "C08 sem link do produtor", id=f["id"])


def checar_csvs(api: Api, fonte: str, scan: dict, qs: str) -> None:
    st, corpo, _, _ = api.req("GET", f"/api/export.csv?fonte={fonte}&lang=pt-BR{qs}")
    if st != 200:
        falha("alta", "csv", f"CSV de achados respondeu {st}")
    else:
        linhas = list(csv.reader(io.StringIO(corpo.decode("utf-8-sig"))))
        if len(linhas) - 1 != len(scan.get("findings") or []):
            falha("alta", "csv", "CSV de achados com número de linhas diferente da análise", csv=len(linhas) - 1, analise=len(scan.get("findings") or []))
    for path in (f"/api/export/inventario.csv?fonte={fonte}{qs}", f"/api/export/tempestividade.csv?fonte={fonte}{qs}"):
        st, corpo, _, _ = api.req("GET", path)
        if st != 200:
            falha("alta", "csv", f"{path} respondeu {st}")
            continue
        try:
            list(csv.reader(io.StringIO(corpo.decode("utf-8-sig"))))
        except csv.Error as e:
            falha("alta", "csv", f"{path} não é um CSV válido: {e}")


def checar_exportacao(api: Api, fonte: str, scan: dict, qs: str) -> None:
    st, corpo, _, _ = api.req("POST", f"/api/export/pacote/iniciar?fonte={fonte}&anonimizar=true&lang=pt-BR{qs}")
    if st != 200:
        falha("alta", "exportar", f"iniciar a exportação respondeu {st}", corpo=corpo[:300].decode("utf-8", "replace"))
        return
    job, t0, fim = json.loads(corpo)["job_id"], time.time(), None
    while time.time() - t0 < 900:
        time.sleep(1)
        s = api.json(f"/api/export/pacote/status/{job}")
        if not s or s.get("erro"):
            falha("alta", "exportar", "exportação falhou", erro=(s or {}).get("erro"))
            return
        if s.get("pronto"):
            fim = s
            break
    dur = time.time() - t0
    if not fim:
        falha("alta", "exportar", "exportação não terminou em 15 min")
        return
    tempos.append(("exportar ZIP (segundo plano)", dur))
    if dur > 300:
        falha("media", "exportar", f"exportação levou {dur:.0f} s")
    st, corpo, _, _ = api.req("GET", f"/api/export/pacote/baixar/{job}")
    if st != 200:
        falha("alta", "exportar", f"baixar respondeu {st}")
        return
    import pacote
    z = zipfile.ZipFile(io.BytesIO(corpo))
    faltam = set(pacote.ARQUIVOS) - set(z.namelist())
    if faltam:
        falha("alta", "exportar", "ZIP sem arquivos obrigatórios", faltam=sorted(faltam))
    tudo = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist()).lower()
    originais = {str(f.get("workspace_nome")) for f in scan.get("findings") or [] if f.get("workspace_nome")}
    originais |= {t["tabela"] for t in (scan.get("tabelas") or [])[:80]}
    originais |= set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", json.dumps(scan.get("findings") or [])[:400000]))
    vazou = sorted(o for o in originais if len(o) >= 6 and o.lower() in tudo)
    if vazou:
        falha("alta", "exportar", "ZIP anonimizado contém identificadores originais", exemplos=vazou[:8], total=len(vazou))


# --------------------------------------------------------------------------- execução

def rodar(api: Api, fonte: str, n_fluxos: int, n_detalhes: int, qs: str, rotulo: str) -> None:
    lat = api.json(f"/api/scan/latest?fonte={fonte}{qs}")
    scan = (lat or {}).get("scan")
    if not scan:
        falha("alta", "api", f"sem análise na fonte {fonte} ({rotulo})")
        return
    print(f"[{rotulo}] {scan['scan_id']}: {len(scan.get('findings') or [])} achados, {len(scan.get('tabelas') or [])} tabelas")
    checar_achados(scan)
    checar_cascata(scan)
    checar_matriz(scan)
    checar_tabelas(scan)
    checar_tempestividade(api, fonte, scan, n_fluxos, qs)
    checar_detalhes(api, fonte, scan, n_detalhes, qs)
    checar_csvs(api, fonte, scan, qs)
    return scan


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8765")
    ap.add_argument("--fonte", default="sintetico")
    ap.add_argument("--fluxos", type=int, default=40, help="fluxos da tempestividade abertos no detalhe")
    ap.add_argument("--detalhes", type=int, default=60, help="achados abertos no detalhe")
    ap.add_argument("--sem-exportar", action="store_true")
    ap.add_argument("--saida", default="/tmp/qa-les")
    a = ap.parse_args()
    api = Api(a.base)
    os.makedirs(a.saida, exist_ok=True)
    importado = a.fonte == "importado"   # análise de um pacote do cliente: sem workspaces da conta nem histórico
    for path in ("/api/config", f"/api/catalogo-tecnico?fonte={a.fonte}", "/api/audit", "/api/changes",
                 *(() if importado else ("/api/health", f"/api/workspaces?fonte={a.fonte}", f"/api/scans?fonte={a.fonte}"))):
        api.json(path)
    scan = rodar(api, a.fonte, a.fluxos, a.detalhes, "", "análise inteira")
    if scan and len(scan.get("workspaces") or []) > 1:
        ws = sorted(scan["workspaces"])[0]
        rodar(api, a.fonte, max(5, a.fluxos // 4), 10, f"&workspaces={ws}", f"filtro 1 workspace ({ws})")
    hist = {} if importado else (api.json(f"/api/scans?fonte={a.fonte}") or {})
    antigas = [x for x in (hist.get("analises") if isinstance(hist, dict) else hist) or [] if not x.get("ultima")]
    if antigas:
        rodar(api, a.fonte, 5, 10, f"&scan_id={antigas[0]['scan_id']}", f"análise anterior ({antigas[0]['scan_id']})")
    if scan and not a.sem_exportar:
        checar_exportacao(api, a.fonte, scan, "")
    ordem = {"alta": 0, "media": 1, "baixa": 2}
    achados.sort(key=lambda x: (ordem[x["sev"]], x["area"]))
    json.dump({"fonte": a.fonte, "achados": achados, "tempos": tempos}, open(os.path.join(a.saida, f"qa-{a.fonte}.json"), "w"),
              ensure_ascii=False, indent=1, default=str)
    linhas = [f"# QA invariantes · fonte {a.fonte}", "", f"{sum(x['sev'] == 'alta' for x in achados)} alta · "
              f"{sum(x['sev'] == 'media' for x in achados)} média · {sum(x['sev'] == 'baixa' for x in achados)} baixa", ""]
    vistos: dict[tuple, int] = {}
    for x in achados:
        k = (x["sev"], x["area"], x["msg"])
        vistos[k] = vistos.get(k, 0) + 1
        if vistos[k] <= 3:
            linhas.append(f"- **{x['sev']}** [{x['area']}] {x['msg']} · `{json.dumps(x['evid'], ensure_ascii=False, default=str)[:300]}`")
    extras = {k: n - 3 for k, n in vistos.items() if n > 3}
    for (sev, area, msg), n in extras.items():
        linhas.append(f"- ({sev}) [{area}] {msg}: mais {n} ocorrência(s)")
    lentos = sorted(tempos, key=lambda x: -x[1])[:8]
    linhas += ["", "## Mais lentos", *[f"- {p}: {d:.1f} s" for p, d in lentos]]
    open(os.path.join(a.saida, f"qa-{a.fonte}.md"), "w").write("\n".join(linhas) + "\n")
    print("\n".join(linhas))
    return 1 if any(x["sev"] == "alta" for x in achados) else 0


if __name__ == "__main__":
    sys.exit(main())
