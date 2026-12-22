"""
Pacote "Exportar para análise": os resultados de uma análise num ZIP para um especialista da Databricks avaliar se
as recomendações fazem sentido, e a importação do mesmo ZIP como análise somente leitura (fonte "importado").

Conteúdo: manifesto.json (versão, quem, quando, fonte, período, workspaces, cloud, moeda, desconto, limiares e a
configuração relevante, sem segredos, IDs de SP nem URLs internas), achados.json e achados.csv, resumo.json (visão
geral, cascata, matriz, status dos checks, tempestividade, inventário e tabelas), catalogo_tecnico.json, relatorio.html
e LEIAME.txt.

Anonimização (padrão ligada): nomes e IDs de workspaces, jobs, clusters, warehouses, pipelines, endpoints, policies,
catálogos, schemas, tabelas, e-mails e pessoas viram pseudônimos estáveis dentro do pacote (HMAC com sal aleatório por
exportação). Primeiro os campos estruturados, pelo nome da chave; depois cada texto (títulos, resumos, SQL, nós do
grafo) passa pela troca dos identificadores conhecidos, delimitada por fronteira de identificador, e por regex de e-mail
e de URL. Custos, contagens, tipos de nó, runtime, SKUs e limiares ficam. O mapeamento não vai no ZIP.
"""

from __future__ import annotations

import copy
import csv
import datetime as dt
import hashlib
import hmac
import html
import io
import json
import os
import re
import secrets
import zipfile
from typing import Any, Callable, Iterable

FORMATO = "les-pacote-analise"
VERSAO_PACOTE = 1
VERSOES_ACEITAS = (1,)
MAX_BYTES = 50 * 1024 * 1024           # ZIP importado
MAX_DESCOMPACTADO = 300 * 1024 * 1024  # soma dos arquivos dentro do ZIP (contra zip bomb)
ARQUIVOS = ("manifesto.json", "achados.json", "achados.csv", "resumo.json", "catalogo_tecnico.json", "relatorio.html", "LEIAME.txt")
OBRIGATORIOS = ("manifesto.json", "achados.json", "resumo.json")

# Chave do campo -> tipo do identificador (prefixo do pseudônimo). A chave casa por igualdade ou pelo sufixo.
_TIPO_POR_CHAVE: list[tuple[str, str]] = [
    ("workspace_id", "ws"), ("workspace_nome", "ws"), ("workspace_name", "ws"), ("workspace", "ws"),
    ("job_id", "job"), ("job_nome", "job"), ("job_name", "job"), ("jobs_ids", "job"), ("exemplos_jobs", "job"),
    ("cluster_id", "cl"), ("cluster_nome", "cl"), ("cluster_name", "cl"), ("cluster", "cl"),
    ("warehouse_id", "wh"), ("warehouse_nome", "wh"), ("warehouse_name", "wh"),
    ("pipeline_id", "pl"), ("pipeline_nome", "pl"), ("pipeline_name", "pl"),
    ("endpoint_id", "ep"), ("endpoint_nome", "ep"), ("endpoint_name", "ep"), ("served_entity_id", "ep"),
    ("policy_id", "pol"), ("policy_nome", "pol"), ("policy_name", "pol"), ("instance_pool_id", "pool"), ("pool_id", "pool"),
    ("catalog_id", "cat"), ("catalogo", "cat"), ("catalog_name", "cat"),
    ("schema", "sc"), ("schema_name", "sc"), ("schemas_safra", "sc"),
    ("tabela", "tb"), ("table_name", "tb"), ("tabela_alvo", "tb"), ("tabelas", "tb"),
    ("produtor_id", "obj"), ("produtor_nome", "obj"), ("objeto_id", "obj"), ("objeto_nome", "obj"), ("consumidor", "obj"),
    ("dono", "pessoa"), ("owner", "pessoa"), ("owned_by", "pessoa"), ("creator_user_name", "pessoa"), ("run_as", "pessoa"),
    ("run_as_user_name", "pessoa"), ("criado_por", "pessoa"), ("usuario", "pessoa"), ("usuarios", "pessoa"),
    ("pessoa_email", "pessoa"), ("email", "pessoa"), ("leitores", "pessoa"), ("quem", "pessoa"), ("executed_by", "pessoa"),
    ("dashboard_id", "dash"), ("genie_space_id", "genie"),
]
# Campos que saem do pacote anonimizado (URLs e links para o workspace, textos que só repetem nomes).
_REMOVER = {"workspace_url", "link", "url", "host", "hostname"}
# Valores que não são identificadores (camadas, tipos, estados): não viram pseudônimo nem trocam no texto.
_NAO_IDENTIFICADORES = {"", "—", "-", "none", "null", "desconhecido", "default", "main", "raw", "bronze", "silver", "gold",
                        "prata", "ouro", "system", "samples", "hive_metastore", "information_schema", "true", "false",
                        "job", "pipeline", "cluster", "warehouse", "notebook", "dashboard", "genie", "query", "tabela",
                        # palavras genéricas que aparecem nos textos do app e não identificam o cliente
                        "workspace", "workspaces", "tables", "tabelas", "jobs", "clusters", "pipelines", "warehouses",
                        "catalog", "catalogs", "catalogos", "schemas", "dados", "data", "users", "usuarios", "admin",
                        "admins", "test", "teste", "demo", "prod", "dev", "sandbox", "analytics", "events", "logs",
                        "status", "overview", "findings", "resumo", "achados"}
# Dicionários cujas chaves são dados (e não estrutura): as chaves passam pela troca de identificadores.
_CHAVES_DADO = {"por_workspace", "por_area_workspace", "por_achado_nome"}
_CHAVES_DADO_NETO = {"nos"}          # tempestividade.nos.<origem>.<id do nó>
_CHAVES_ID_WS = {"gasto_ws"}         # overview.gasto_ws.<workspace_id>: a chave é o ID do workspace
_RX_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_RX_URL = re.compile(r"https?://[^\s\"'<>)]+")
_TIPOS_ID = {"ws", "job", "cl", "wh", "pl", "ep", "pol", "pool", "obj", "dash", "genie", "cat"}
_RX_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)


def _tipo(chave: str) -> str | None:
    c = chave.lower()
    for k, t in _TIPO_POR_CHAVE:
        if c == k or c.endswith("_" + k):
            return t
    return None


_RX_TOKEN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")


class _Troca:
    def __init__(self, alvos: dict[str, str], rx_especiais: re.Pattern | None):
        self.alvos, self.rx = alvos, rx_especiais

    def _token(self, m: re.Match) -> str:
        t, fim = m.group(0), ""
        while t and t[-1] in ".-" and t not in self.alvos:   # ponto final de frase, hífen solto
            t, fim = t[:-1], t[-1] + fim
        if t not in self.alvos and "." in t:        # schema.tabela sem o catálogo: troca parte a parte
            return ".".join(self.alvos.get(x, x) for x in t.split(".")) + fim
        return self.alvos.get(t, t) + fim

    def trocar(self, s: str) -> str:
        if self.rx:
            s = self.rx.sub(lambda m: self.alvos.get(m.group(0), m.group(0)), s)
        return _RX_TOKEN.sub(self._token, s)


class Anonimizador:
    """Pseudônimos estáveis numa exportação: o mesmo valor vira o mesmo pseudônimo em todos os arquivos do pacote."""

    def __init__(self, sal: bytes | None = None):
        self.sal = sal or secrets.token_bytes(16)
        self.mapa: dict[str, str] = {}      # original -> pseudônimo
        self.tipos: dict[str, str] = {}     # original -> tipo

    def pseudo(self, tipo: str, valor: Any) -> Any:
        if valor is None or isinstance(valor, (bool, float)) or (isinstance(valor, int) and tipo not in _TIPOS_ID):
            return valor
        v = str(valor).strip()
        if v.lower() in _NAO_IDENTIFICADORES:
            return valor
        if v in self.mapa:
            return self.mapa[v]
        if v in self.mapa.values():                       # já é pseudônimo
            return v
        # Nome completo de tabela/schema (cat.schema.tabela): cada parte vira o pseudônimo do seu tipo.
        partes = v.split(".")
        if tipo in ("tb", "sc", "obj") and 2 <= len(partes) <= 3 and all(partes) and not _RX_EMAIL.fullmatch(v):
            tipos = ["cat", "sc", "tb"] if len(partes) == 3 else ["cat", "sc"] if tipo == "sc" else ["sc", "tb"]
            novo = ".".join(str(self.pseudo(t, p)) for t, p in zip(tipos, partes))
        else:
            if _RX_EMAIL.fullmatch(v):
                tipo = "pessoa"
            h = hmac.new(self.sal, f"{tipo}|{v}".encode(), hashlib.sha256).hexdigest()[:8]
            novo = f"{tipo}-{h}"
        self.mapa[v], self.tipos[v] = novo, tipo
        return novo

    def estruturado(self, obj: Any, chave: str = "") -> Any:
        """Troca os valores dos campos identificadores, pelo nome da chave, em toda a estrutura."""
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if str(k).lower() in _REMOVER:
                    continue
                out[self.pseudo("ws", k) if chave in _CHAVES_ID_WS else k] = self.estruturado(v, str(k))
            return out
        if isinstance(obj, list):
            return [self.estruturado(x, chave) for x in obj]
        t = _tipo(chave)
        if t and isinstance(obj, (str, int)) and not isinstance(obj, bool):
            return self.pseudo(t, obj)
        return obj

    def _rx_conhecidos(self) -> "_Troca | None":
        """Troca em texto livre: os identificadores com cara de identificador (números curtos e palavras de até 3 letras
        dariam falso positivo em custos e frases). Tokens ([A-Za-z0-9_.-]) são trocados por consulta ao dicionário, em
        tempo linear; só os identificadores com espaço ou outros caracteres vão numa regex (poucos)."""
        alvos = {o: p for o, p in self.mapa.items() if (len(o) >= 4 and not o.isdigit()) or (o.isdigit() and len(o) >= 6)}
        if not alvos:
            return None
        especiais = sorted((o for o in alvos if not _RX_TOKEN.fullmatch(o)), key=len, reverse=True)
        rx = re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(a) for a in especiais) + r")(?![\w-])") if especiais else None
        return _Troca(alvos, rx)

    def texto(self, s: str, rx: "_Troca | None" = None) -> str:
        if not s:
            return s
        s = _RX_URL.sub("<url>", s)
        s = _RX_EMAIL.sub(lambda m: self.pseudo("pessoa", m.group(0)), s)
        rx = rx if rx is not None else self._rx_conhecidos()
        if rx:
            s = rx.trocar(s)
        s = _RX_UUID.sub(lambda m: self.pseudo("id", m.group(0)), s)   # ids de catálogo, endpoint, identidades
        return s

    def textos(self, obj: Any, rx: re.Pattern | None = None, chave: str = "", pai: str = "") -> Any:
        """Troca, em todos os textos, os identificadores já conhecidos. Chaves de dicionário só mudam onde a chave é dado
        (nomes de workspace em por_workspace, ids de nó do grafo); as chaves de estrutura nunca mudam, mesmo que algum
        objeto do cliente tenha o mesmo nome (ex.: uma tabela "workspaces")."""
        if isinstance(obj, dict):
            dado = chave in _CHAVES_DADO or pai in _CHAVES_DADO_NETO
            return {(self.texto(k, rx) if dado and isinstance(k, str) else k): self.textos(v, rx, str(k), chave)
                    for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.textos(x, rx, chave, pai) for x in obj]
        if isinstance(obj, str):
            return self.texto(obj, rx)
        return obj

    def tudo(self, *objs: Any, progresso: Callable[[float], None] | None = None) -> list[Any]:
        """Anonimiza vários objetos juntos: todos os identificadores estruturados primeiro, depois os textos. Listas
        (os achados) andam item a item, para a barra da exportação não ficar parada com milhares de achados."""
        total = 2 * sum(len(o) if isinstance(o, list) else 1 for o in objs) or 1
        feito = [0]

        def item(fn: Callable[[Any], Any], o: Any) -> Any:
            if not isinstance(o, list):
                r = fn(o)
                feito[0] += 1
            else:
                r = []
                for x in o:
                    r.append(fn(x))
                    feito[0] += 1
                    if progresso and feito[0] % 200 == 0:
                        progresso(feito[0] / total)
            if progresso:
                progresso(feito[0] / total)
            return r

        est = [item(self.estruturado, o) for o in objs]
        rx = self._rx_conhecidos()
        return [item(lambda x: self.textos(x, rx), o) for o in est]


def registrar_identificadores(anon: Anonimizador, scan: dict, cfg: dict) -> None:
    """Identificadores que aparecem fora de campos com nome conhecido (nós do grafo, tags, SQL do catálogo técnico)."""
    for w in scan.get("workspaces") or []:
        anon.pseudo("ws", w)
    gasto_ws = (scan.get("overview") or {}).get("gasto_ws") or {}
    for f in list(scan.get("findings") or []) + [{"workspace_id": w, "workspace_nome": g.get("workspace_nome")} for w, g in gasto_ws.items()]:
        ps = anon.pseudo("ws", f.get("workspace_id"))
        # Nome e id do workspace viram o mesmo pseudônimo: o especialista vê um "ws-..." só por workspace.
        nome = str(f.get("workspace_nome") or "").strip()
        if nome and nome not in anon.mapa and nome.lower() not in _NAO_IDENTIFICADORES and nome != str(f.get("workspace_id")):
            anon.mapa[nome], anon.tipos[nome] = ps, "ws"
        tags = (f.get("extra") or {}).get("tags")
        if isinstance(tags, dict):
            for k, v in tags.items():
                if k != cfg["tag_chargeback"]["chave"] and isinstance(v, str):
                    anon.pseudo("tag", v)
    t = scan.get("tempestividade") or {}
    tipo_no = {"tabela": "tb", "job": "job", "pipeline": "pl", "cluster": "cl", "warehouse": "wh"}
    for nos in (t.get("nos") or {}).values():
        for k, n in (nos or {}).items():
            tp = tipo_no.get(str(n.get("id") or k).partition(":")[0], "obj")
            _, _, resto = str(n.get("id") or k).partition(":")
            if resto:
                anon.pseudo(tp, resto)
            if n.get("objeto_id"):
                anon.pseudo(tp, n["objeto_id"])
            if n.get("nome"):
                anon.pseudo(tp, n["nome"])
    for k in ("catalogo_app", "schema_app", "schema_controle", "schema_fontes", "schema_fontes_real", "schema_sintetico"):
        if cfg.get(k):
            anon.pseudo("cat" if k == "catalogo_app" else "sc", cfg[k])
    if (cfg.get("organizacao") or {}).get("nome"):
        anon.pseudo("org", cfg["organizacao"]["nome"])
    if (cfg.get("organizacao") or {}).get("nome_real"):
        anon.pseudo("org", cfg["organizacao"]["nome_real"])


def _versao_codigo() -> str:
    """Impressão digital do código do app (sem git no Databricks Apps): SHA-256 dos .py e .sql do app."""
    raiz = os.path.dirname(os.path.abspath(__file__))
    h = hashlib.sha256()
    for base, _, arqs in sorted(os.walk(raiz)):
        if "static" in base or "__pycache__" in base:
            continue
        for a in sorted(arqs):
            if a.endswith((".py", ".sql", ".yaml")) and a != "les_config.yaml":
                with open(os.path.join(base, a), "rb") as f:
                    h.update(a.encode() + f.read())
    return h.hexdigest()[:12]


def manifesto(scan: dict, cfg: dict, th: dict, versao: str, quem: str, anonimizado: bool, propositos: dict[str, str],
              lang: str) -> dict:
    precos = next((v for k, v in (scan.get("status") or {}).items() if k.split("·")[0] == "PRECOS"), {}) or {}
    contagem: dict[str, int] = {}
    for w in scan.get("workspaces") or []:
        p = propositos.get(str(w)) or "desconhecido"
        contagem[p] = contagem.get(p, 0) + 1
    padroes = {k: (("<definido>" if v else "") if anonimizado else v) for k, v in (cfg.get("padroes") or {}).items()}
    return {
        "formato": FORMATO, "versao_pacote": VERSAO_PACOTE,
        "app": {"nome": "Lakehouse Efficiency Studio", "versao": versao, "codigo_sha256": _versao_codigo(),
                "commit": os.getenv("LES_COMMIT", "")},
        "exportado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "exportado_por": quem,
        "anonimizado": anonimizado, "idioma_relatorio": lang,
        "analise": {"scan_id": scan.get("scan_id"), "fonte": scan.get("fonte") or "sintetico", "iniciado_em": scan.get("iniciado_em"),
                    "dias": scan.get("dias"), "duracao_s": scan.get("elapsed_s"), "pessoa": scan.get("pessoa_email", ""),
                    "achados": len(scan.get("findings") or []),
                    # Exportado com o filtro de workspaces da tela: o pacote traz só o recorte, com a visão geral recalculada.
                    "recorte": {"workspaces": len((scan.get("filtro") or {}).get("presentes") or []),
                                "workspaces_analise": (scan.get("filtro") or {}).get("total")}
                    if scan.get("filtro") and not scan["filtro"].get("completo") else None},
        "workspaces": {"n": len(scan.get("workspaces") or []), "por_proposito": contagem,
                       "lista": [{"workspace_id": w, "proposito": propositos.get(str(w)) or "desconhecido"}
                                 for w in scan.get("workspaces") or []]},
        "ambiente": {"modo": cfg["modo"], "cloud": cfg["cloud"], "regiao": cfg.get("regiao", ""), "moeda": cfg["moeda"],
                     "cambio": cfg["cambio"], "desconto_parametro": cfg["desconto"],
                     "desconto_usado": precos.get("desconto", cfg["desconto"]), "fonte_desconto": precos.get("fonte_desconto", "parametro"),
                     "fonte_vm": precos.get("fonte_vm", "preco_vm"), "fuso_horario": cfg.get("fuso_horario")},
        "configuracao": {
            "tag_chargeback": {"chave": cfg["tag_chargeback"]["chave"], "n_valores": len(cfg["tag_chargeback"].get("valores") or [])},
            "orquestrador_externo": cfg["orquestrador_externo"].get("nome", ""), "fontes_streaming": cfg.get("fontes_streaming", []),
            "padroes": padroes, "orcamentos_areas": len(cfg.get("orcamentos") or {}),
            "modo_automatico": cfg["modo_automatico"], "aprovacao": cfg["aprovacao"],
            "periodo_padrao_dias": cfg.get("periodo_padrao_dias"), "checks_desligados": cfg.get("checks_desligados") or {},
        },
        "limiares": th,
        "fora_do_pacote": ["segredos e tokens", "IDs de service principals", "URLs do workspace", "warehouse e endpoint de IA",
                           "grupos"] + (["catálogo e schemas do app", "nomes e IDs de objetos e pessoas",
                                         "mapeamento pseudônimo -> original"] if anonimizado else []),
    }


COLUNAS_CSV = ["id", "origem", "check", "categoria", "severidade", "workspace_id", "workspace", "proposito", "area", "objeto_tipo",
               "objeto_id", "objeto", "titulo", "resumo", "economia_mensal_bruta", "economia_mensal_liquida", "esforco", "confianca",
               "quadrante", "status", "recomendacao", "acao", "acao_params", "evidencias", "extra"]


def achados_csv(findings: list[dict], lang: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUNAS_CSV)
    for f in findings:
        w.writerow([f["id"], f.get("origem"), f["check_id"], f["categoria"], f["severidade"], f["workspace_id"], f.get("workspace_nome"),
                    f.get("workspace_proposito") or "", f.get("area") or "", f["objeto_tipo"], f["objeto_id"], f["objeto_nome"],
                    (f.get("titulo") or {}).get(lang, ""), (f.get("resumo") or {}).get(lang, ""), f["economia_mensal"],
                    f.get("economia_liquida", 0.0), f["esforco"], f["confianca"], f.get("quadrante", ""), f.get("status", "aberto"),
                    f.get("recomendacao", ""), (f.get("acao") or {}).get("tipo", ""),
                    json.dumps((f.get("acao") or {}).get("params") or {}, ensure_ascii=False),
                    json.dumps(f.get("evidencia") or [], ensure_ascii=False), json.dumps(f.get("extra") or {}, ensure_ascii=False)])
    return buf.getvalue()


_T = {
    "pt-BR": {"titulo": "Pacote de análise", "sub": "Exportado para avaliação por um especialista da Databricks", "gasto": "Gasto mensal",
              "bruta": "Economia somada", "liquida": "Economia líquida (cascata)", "achados": "Achados", "acionaveis": "Com ação",
              "matriz": "Matriz facilidade × ganho", "quadrante": "Quadrante", "economia": "Economia", "top": "Maiores achados (líquido)",
              "check": "Check", "objeto": "Objeto", "esforco": "Esforço", "confianca": "Confiança", "status": "Status dos checks",
              "premissas": "Premissas", "anon": "Anonimizado: nomes e IDs viraram pseudônimos estáveis dentro do pacote.",
              "nao_anon": "Não anonimizado: nomes e IDs originais.", "periodo": "Período", "dias": "dias", "workspaces": "workspaces",
              "fonte": "Fonte", "desconto": "Desconto usado", "ganho_rapido": "Ganho rápido", "projeto": "Projeto", "rotina": "Rotina",
              "evitar": "Evitar", "duracao": "Duração", "erro": "Aviso",
              "p1": "Valores mensais na moeda da instalação, com o desconto usado e o câmbio do manifesto; preço de lista em USD.",
              "p2": "A economia líquida aplica as alavancas em cascata sobre o mesmo custo (não soma achados do mesmo objeto).",
              "p3": "Economias marcadas com confiança baixa dependem de premissa (ver a evidência e os limiares no manifesto).",
              "p4": "Checks 'parcial' ou com erro têm o motivo na tabela de status; os achados deles podem estar incompletos."},
    "en": {"titulo": "Analysis package", "sub": "Exported for review by a Databricks specialist", "gasto": "Monthly spend",
           "bruta": "Summed savings", "liquida": "Net savings (cascade)", "achados": "Findings", "acionaveis": "Actionable",
           "matriz": "Ease × gain matrix", "quadrante": "Quadrant", "economia": "Savings", "top": "Top findings (net)",
           "check": "Check", "objeto": "Object", "esforco": "Effort", "confianca": "Confidence", "status": "Check status",
           "premissas": "Assumptions", "anon": "Anonymized: names and IDs became stable pseudonyms within the package.",
           "nao_anon": "Not anonymized: original names and IDs.", "periodo": "Period", "dias": "days", "workspaces": "workspaces",
           "fonte": "Source", "desconto": "Discount used", "ganho_rapido": "Quick win", "projeto": "Project", "rotina": "Routine",
           "evitar": "Avoid", "duracao": "Duration", "erro": "Notice",
           "p1": "Monthly values in the installation currency, with the discount used and the exchange rate in the manifest; list price in USD.",
           "p2": "Net savings apply the levers in cascade over the same cost (findings on the same object are not added up).",
           "p3": "Low-confidence savings depend on assumptions (see the evidence and the thresholds in the manifest).",
           "p4": "'Partial' or failed checks show the reason in the status table; their findings may be incomplete."},
}


def _moeda(v: Any, moeda: str) -> str:
    try:
        n = float(v or 0)
    except (TypeError, ValueError):
        return str(v)
    s = f"{n:,.0f}"
    return f"{moeda} {s.replace(',', '.') if moeda in ('BRL', 'EUR') else s}"


def relatorio_html(man: dict, resumo: dict, findings: list[dict], lang: str) -> str:
    """Relatório autocontido (sem recursos externos), no tema do app."""
    T = _T.get(lang, _T["pt-BR"])
    e = html.escape
    moeda = man["ambiente"]["moeda"]
    ov = resumo.get("overview") or {}
    cas = resumo.get("cascata") or {}
    mz = resumo.get("matriz") or {}
    pq = mz.get("por_quadrante") or {}
    top = sorted(findings, key=lambda f: -float(f.get("economia_liquida") or 0))[:20]
    kpis = [(T["gasto"], _moeda(ov.get("gasto_mensal"), moeda)), (T["bruta"], _moeda(cas.get("bruto", sum(float(f.get("economia_mensal") or 0) for f in findings)), moeda)),
            (T["liquida"], _moeda(cas.get("liquido", ov.get("economia_mensal")), moeda)), (T["achados"], str(len(findings))),
            (T["acionaveis"], str(ov.get("acionaveis", sum(1 for f in findings if f.get("acao")))))]
    linhas_q = "".join(f"<tr><td>{e(T.get(q, q))}</td><td class=n>{v.get('achados', 0)}</td><td class=n>{e(_moeda(v.get('economia'), moeda))}</td></tr>"
                       for q, v in pq.items())
    linhas_top = "".join(
        f"<tr><td><code>{e(f['check_id'])}</code></td><td>{e((f.get('titulo') or {}).get(lang, ''))}<div class=m>{e(f.get('objeto_nome') or '')}"
        f" · {e(f.get('workspace_nome') or '')}</div></td><td>{e(T.get(f.get('quadrante') or '', f.get('quadrante') or ''))}</td>"
        f"<td>{e(f.get('esforco', ''))}</td><td>{e(f.get('confianca', ''))}</td><td class=n>{e(_moeda(f.get('economia_liquida'), moeda))}</td></tr>"
        for f in top)
    linhas_st = "".join(
        f"<tr><td><code>{e(k)}</code></td><td>{e((v.get('nome') or {}).get(lang, '') if isinstance(v.get('nome'), dict) else '')}</td>"
        f"<td>{e(v.get('status', ''))}{' · parcial' if v.get('parcial') else ''}</td><td class=n>{v.get('seg', '')}</td>"
        f"<td class=m>{e(str(v.get('erro') or ''))[:200]}</td></tr>"
        for k, v in (resumo.get("status") or {}).items())
    a = man["analise"]
    return f"""<!DOCTYPE html><html lang="{e(lang)}"><head><meta charset="utf-8"><title>{e(T['titulo'])}</title>
<style>
body{{font-family:"DM Sans",-apple-system,Segoe UI,Roboto,sans-serif;color:#1B3139;margin:0;background:#F9F7F4}}
header{{background:#1B3139;color:#fff;padding:18px 28px}} header h1{{margin:0;font-size:22px}} header p{{margin:4px 0 0;color:#FF8A73}}
main{{padding:18px 28px;max-width:1200px}} .kpis{{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:12px 0}}
.k{{background:#fff;border-radius:8px;padding:12px;border:1px solid #e5e2dc}} .k b{{display:block;font-size:20px}} .k span{{color:#5a6f77;font-size:12px}}
h2{{font-size:16px;border-bottom:2px solid #FF3621;padding-bottom:4px;margin-top:22px}}
table{{width:100%;border-collapse:collapse;background:#fff;font-size:13px}} th{{background:#1B3139;color:#fff;text-align:left;padding:6px 8px}}
td{{padding:5px 8px;border-bottom:1px solid #eee;vertical-align:top}} .n{{text-align:right;white-space:nowrap}} .m{{color:#5a6f77;font-size:11px}}
code{{background:#EEEDE9;padding:0 4px;border-radius:3px}} .meta{{color:#5a6f77;font-size:12px}}
</style></head><body>
<header><h1>Lakehouse Efficiency Studio · {e(T['titulo'])}</h1><p>{e(T['sub'])}</p></header><main>
<p class=meta>{e(T['fonte'])}: <b>{e(a['fonte'])}</b> · {e(T['periodo'])}: {a.get('dias')} {e(T['dias'])} ({e(str(a.get('iniciado_em') or ''))}) ·
{man['workspaces']['n']} {e(T['workspaces'])} · {e(man['ambiente']['cloud'])} {e(man['ambiente'].get('regiao') or '')} ·
{e(T['desconto'])}: {float(man['ambiente']['desconto_usado'] or 0):.0%} ({e(man['ambiente']['fonte_desconto'])}) ·
{e(T['anon'] if man['anonimizado'] else T['nao_anon'])}</p>
<div class=kpis>{''.join(f'<div class=k><span>{e(n)}</span><b>{e(v)}</b></div>' for n, v in kpis)}</div>
<h2>{e(T['matriz'])}</h2><table><tr><th>{e(T['quadrante'])}</th><th class=n>{e(T['achados'])}</th><th class=n>{e(T['economia'])}</th></tr>{linhas_q}</table>
<h2>{e(T['top'])}</h2><table><tr><th>{e(T['check'])}</th><th>{e(T['objeto'])}</th><th>{e(T['quadrante'])}</th><th>{e(T['esforco'])}</th>
<th>{e(T['confianca'])}</th><th class=n>{e(T['liquida'])}</th></tr>{linhas_top}</table>
<h2>{e(T['premissas'])}</h2><ul><li>{e(T['p1'])}</li><li>{e(T['p2'])}</li><li>{e(T['p3'])}</li><li>{e(T['p4'])}</li></ul>
<h2>{e(T['status'])}</h2><table><tr><th>{e(T['check'])}</th><th></th><th>Status</th><th class=n>{e(T['duracao'])} (s)</th><th>{e(T['erro'])}</th></tr>{linhas_st}</table>
</main></body></html>"""


LEIAME = {
    "pt-BR": """Lakehouse Efficiency Studio - pacote de análise
================================================

Este ZIP traz os resultados de uma análise do Lakehouse Efficiency Studio para um especialista da Databricks
avaliar se as recomendações fazem sentido. Nada aqui altera o ambiente.

Arquivos
- relatorio.html ........ abra no navegador: KPIs, matriz facilidade x ganho, maiores achados, premissas e status dos checks.
- achados.csv ........... todos os achados (abre no Excel/Sheets): check, objeto, workspace, economia bruta e líquida,
                          esforço, confiança, quadrante, status, correção sugerida, evidências.
- achados.json .......... os mesmos achados com todos os campos.
- resumo.json ........... visão geral, cascata, matriz, status de cada check (duração, avisos), tempestividade,
                          inventário de compute e uso de tabelas.
- catalogo_tecnico.json . o SQL e as regras de cada check (o que o app roda por trás).
- manifesto.json ........ versão do app, quando e quem exportou, fonte, período, workspaces (nº e propósito), cloud,
                          moeda, desconto usado, limiares e a configuração relevante (sem segredos, tokens, IDs de
                          service principals nem URLs do workspace).

Anonimização
- {anon}

Como abrir no app
- No Lakehouse Efficiency Studio (por exemplo, a instância de demonstração da Databricks), um admin abre
  Admin e saúde -> Importar pacote e escolhe este ZIP. A análise aparece na fonte "Importado", somente leitura,
  com todas as abas e sem ações de correção.
""",
    "en": """Lakehouse Efficiency Studio - analysis package
===============================================

This ZIP holds the results of a Lakehouse Efficiency Studio analysis for a Databricks specialist to review whether
the recommendations make sense. Nothing in it changes the environment.

Files
- relatorio.html ........ open in a browser: KPIs, ease x gain matrix, top findings, assumptions and check status.
- achados.csv ........... every finding (opens in Excel/Sheets): check, object, workspace, gross and net savings,
                          effort, confidence, quadrant, status, suggested fix, evidence.
- achados.json .......... the same findings with every field.
- resumo.json ........... overview, cascade, matrix, status of each check (duration, notices), freshness,
                          compute inventory and table usage.
- catalogo_tecnico.json . the SQL and rules of each check (what the app runs behind the scenes).
- manifesto.json ........ app version, when and who exported, source, period, workspaces (count and purpose), cloud,
                          currency, discount used, thresholds and the relevant configuration (no secrets, tokens,
                          service principal IDs or workspace URLs).

Anonymization
- {anon}

How to open it in the app
- In Lakehouse Efficiency Studio (for example, the Databricks demo instance), an admin opens
  Admin & health -> Import package and picks this ZIP. The analysis shows up under the "Imported" source, read-only,
  with every tab and no fix actions.
""",
}
_ANON_TXT = {
    "pt-BR": ("Ligada: nomes e IDs de workspaces, jobs, clusters, warehouses, pipelines, tabelas, schemas, catálogos, e-mails e "
              "pessoas viraram pseudônimos estáveis dentro do pacote (ex.: ws-1a2b3c4d). Custos, contagens, tipos de nó, runtime, "
              "SKUs e limiares ficaram. O mapeamento para os nomes reais NÃO está no ZIP: ficou com quem exportou.",
              "Desligada: o pacote tem os nomes e IDs originais."),
    "en": ("On: names and IDs of workspaces, jobs, clusters, warehouses, pipelines, tables, schemas, catalogs, emails and people "
           "became stable pseudonyms within the package (e.g. ws-1a2b3c4d). Costs, counts, node types, runtime, SKUs and "
           "thresholds were kept. The mapping back to real names is NOT in the ZIP: it stayed with whoever exported it.",
           "Off: the package holds the original names and IDs."),
}


def exportar(scan: dict, findings: list[dict], resumo: dict, catalogo_tec: dict, cfg: dict, th: dict, versao: str, quem: str,
             anonimizar: bool, propositos: dict[str, str], lang: str,
             progresso: Callable[[str, float], None] | None = None) -> tuple[bytes, dict[str, str], dict]:
    """ZIP do pacote, o mapeamento original -> pseudônimo (vazio sem anonimização) e o manifesto. `progresso(etapa, fração)`
    recebe o avanço total (0 a 1) nas etapas preparar, anonimizar, arquivos e compactar."""
    avisar = progresso or (lambda etapa, fracao: None)
    avisar("preparar", 0.02)
    man = manifesto(scan, cfg, th, versao, quem, anonimizar, propositos, lang)
    achados = copy.deepcopy(findings)
    resumo = copy.deepcopy(resumo)
    cat = copy.deepcopy(catalogo_tec)
    mapa: dict[str, str] = {}
    if anonimizar:
        anon = Anonimizador()
        registrar_identificadores(anon, scan, cfg)
        man["exportado_por"] = anon.pseudo("pessoa", quem) if quem else ""
        man["analise"]["pessoa"] = anon.pseudo("pessoa", man["analise"]["pessoa"]) if man["analise"]["pessoa"] else ""
        man["workspaces"]["lista"] = [{"workspace_id": anon.pseudo("ws", w["workspace_id"]), "proposito": w["proposito"]}
                                      for w in man["workspaces"]["lista"]]
        avisar("anonimizar", 0.1)
        achados, resumo, cat = anon.tudo(achados, resumo, cat, progresso=lambda x: avisar("anonimizar", 0.1 + 0.6 * x))
        man = anon.textos(man, anon._rx_conhecidos())
        mapa = {}
        for k, v in anon.mapa.items():
            mapa[v] = k if v not in mapa else f"{mapa[v]} | {k}"
    for f in achados:
        f.pop("link", None)
        f.pop("workspace_url", None)
        if isinstance(f.get("extra"), dict):
            f["extra"].pop("link_produtor", None)
    avisar("arquivos", 0.72)
    arquivos = {
        "manifesto.json": json.dumps(man, ensure_ascii=False, indent=2, default=str),
        "achados.json": json.dumps(achados, ensure_ascii=False, indent=1, default=str),
        "achados.csv": achados_csv(achados, lang),
        "resumo.json": json.dumps(resumo, ensure_ascii=False, indent=1, default=str),
        "catalogo_tecnico.json": json.dumps(cat, ensure_ascii=False, indent=1, default=str),
        "relatorio.html": relatorio_html(man, resumo, achados, lang),
        "LEIAME.txt": LEIAME.get(lang, LEIAME["pt-BR"]).replace("{anon}", _ANON_TXT.get(lang, _ANON_TXT["pt-BR"])[0 if anonimizar else 1]),
    }
    avisar("compactar", 0.9)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for nome in ARQUIVOS:
            z.writestr(nome, arquivos[nome])
    avisar("pronto", 1.0)
    return buf.getvalue(), mapa, man


class PacoteInvalido(ValueError):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def ler(dados: bytes) -> dict[str, Any]:
    """Valida e lê um pacote: tamanho, ZIP, arquivos obrigatórios, formato e versão."""
    if len(dados) > MAX_BYTES:
        raise PacoteInvalido(f"Pacote maior que {MAX_BYTES // (1024 * 1024)} MB.", 413)
    try:
        z = zipfile.ZipFile(io.BytesIO(dados))
    except zipfile.BadZipFile:
        raise PacoteInvalido("O arquivo não é um ZIP.") from None
    nomes = set(z.namelist())
    faltam = [n for n in OBRIGATORIOS if n not in nomes]
    if faltam:
        raise PacoteInvalido(f"Pacote incompleto: faltam {', '.join(faltam)}.")
    if sum(i.file_size for i in z.infolist()) > MAX_DESCOMPACTADO:
        raise PacoteInvalido("Pacote descompactado grande demais.", 413)
    try:
        man = json.loads(z.read("manifesto.json"))
        out = {"manifesto": man, "achados": json.loads(z.read("achados.json")), "resumo": json.loads(z.read("resumo.json")),
               "catalogo_tecnico": json.loads(z.read("catalogo_tecnico.json")) if "catalogo_tecnico.json" in nomes else {}}
    except (ValueError, KeyError) as e:
        raise PacoteInvalido(f"JSON inválido no pacote: {e}") from None
    if man.get("formato") != FORMATO:
        raise PacoteInvalido("Não é um pacote do Lakehouse Efficiency Studio.")
    if man.get("versao_pacote") not in VERSOES_ACEITAS:
        raise PacoteInvalido(f"Versão do pacote {man.get('versao_pacote')} não suportada (aceitas: {', '.join(map(str, VERSOES_ACEITAS))}).")
    if not isinstance(out["achados"], list) or not isinstance(out["resumo"], dict):
        raise PacoteInvalido("Pacote com estrutura inesperada.")
    return out


FONTE_IMPORTADO = "importado"


def _renomear_origem(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: (FONTE_IMPORTADO if k == "origem" else _renomear_origem(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_renomear_origem(x) for x in obj]
    return obj


def como_analise(p: dict) -> dict:
    """Análise somente leitura (fonte "importado") a partir do pacote: sem ações, origem "importado" em tudo."""
    man, resumo = p["manifesto"], p["resumo"]
    a = man.get("analise") or {}
    t = resumo.get("tempestividade") or {}
    tempest = {"fluxos": _renomear_origem(t.get("fluxos") or []),
               "nos": {FONTE_IMPORTADO: {k: v for nos in (t.get("nos") or {}).values() for k, v in (nos or {}).items()}},
               "arestas": {FONTE_IMPORTADO: [a2 for ars in (t.get("arestas") or {}).values() for a2 in (ars or [])]},
               "truncado": {FONTE_IMPORTADO: any((t.get("truncado") or {}).values())}}
    # Ids com prefixo: o pacote pode vir desta mesma instalação (sem anonimização) e não pode colidir com os achados reais.
    findings = [{**f, "id": f"imp-{f['id']}", "origem": FONTE_IMPORTADO, "acao": None, "importado": True} for f in p["achados"]]
    for fl in tempest["fluxos"]:
        if fl.get("finding_id"):
            fl["finding_id"] = f"imp-{fl['finding_id']}"
    return {
        "scan_id": "imp-" + hashlib.sha1(json.dumps(man, sort_keys=True, default=str).encode()).hexdigest()[:10],
        "iniciado_em": a.get("iniciado_em") or man.get("exportado_em"), "pessoa_email": a.get("pessoa") or "",
        "workspaces": [w["workspace_id"] for w in (man.get("workspaces") or {}).get("lista") or []], "dias": a.get("dias") or 30,
        "fonte": FONTE_IMPORTADO, "status": {k: {**v, "origem": FONTE_IMPORTADO} for k, v in (resumo.get("status") or {}).items()},
        "elapsed_s": a.get("duracao_s"), "overview": resumo.get("overview") or {}, "findings": findings,
        "ao_vivo": {"ativo": False}, "tabelas": _renomear_origem(resumo.get("tabelas") or []), "tempestividade": tempest,
        "inventario": _renomear_origem(resumo.get("inventario") or []),
        "importado": {k: man.get(k) for k in ("exportado_em", "exportado_por", "anonimizado", "app", "ambiente", "versao_pacote")}
                     | {"fonte_original": a.get("fonte"), "scan_id_original": a.get("scan_id")},
    }


def iter_textos(dados: bytes) -> Iterable[tuple[str, str]]:
    with zipfile.ZipFile(io.BytesIO(dados)) as z:
        for n in z.namelist():
            yield n, z.read(n).decode("utf-8", errors="ignore")
