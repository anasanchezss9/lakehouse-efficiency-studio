"""
Persistência em Delta no schema do app (snapshots, achados, mudanças e auditoria).

MemoryStore guarda tudo em memória (testes e cache). DeltaStore grava cada evento em Delta
com o SP leitor (MODIFY só no schema do app). Mudanças são append-only: cada transição
de estado é uma nova versão da linha, o que preserva o histórico para a auditoria.
A gravação da auditoria é obrigatória antes de executar uma mudança: se falhar, nada roda.
"""

from __future__ import annotations

from itertools import zip_longest
import datetime as dt
import json
import threading
import time
import uuid
from typing import Any

from core import DatabricksError, q

SCHEMA_VERSION = 3  # 2: controle.configuracao; 3: resolucoes
MAX_TABELAS_GRAVADAS = 3000  # análise de tabelas guardada por análise (as maiores, mais as de cada workspace)
MAX_POR_WS = 50              # linhas garantidas por workspace além do corte geral (o filtro por workspace usa)
MAX_HISTORICO_ETA = 30       # análises guardadas (só durações e tamanho) para o tempo estimado
CHAVES_ETA = ("fonte", "workspaces", "dias", "elapsed_s", "gravacao_s", "status", "volume", "estimativa")
BYTES_POR_LOTE = 12 * 1024 * 1024  # achados lidos por lote de workspaces na carga (o INLINE aceita até 25 MiB)
MAX_ANTERIORES = 2     # análises antigas em memória ao mesmo tempo (cada uma pode ter milhares de achados)
MAX_LISTA_ANALISES = 30
_INVALIDO = object()  # marcador de JSON inválido numa linha gravada (a linha é pulada)


def _lista(vals: list[str]) -> str:
    return ", ".join("'" + q(v) + "'" for v in vals)


def _curto(e: Exception) -> str:
    return (getattr(e, "message", None) or str(e) or type(e).__name__)[:240]


def ordem_tabelas(tabelas: list[dict], n: int = MAX_TABELAS_GRAVADAS) -> list[dict]:
    """Ordem do corte de gravação da aba Tabelas: primeiro as mais caras sem leitura em 90 dias (até 2/3 do limite), depois
    alterna as mais lidas, as não lidas restantes e as de leitura mais antiga. Os indicadores usam os totais de antes do
    corte (totais_tabelas); a lista guardada serve a visão "sem leitura" e o CSV."""
    lidas = sorted(tabelas, key=lambda t: -(t.get("leituras_dia") or 0))
    sem = sorted((t for t in tabelas if not t.get("leituras_janela")), key=lambda t: -(t.get("custo_mensal") or 0))
    antigas = sorted((t for t in tabelas if t.get("leituras_janela")), key=lambda t: str(t.get("ultima_leitura") or ""))
    k = n * 2 // 3
    out, vistos = list(sem[:k]), {id(t) for t in sem[:k]}
    for grupo in zip_longest(lidas, sem[k:], antigas):
        for t in grupo:
            if t is not None and id(t) not in vistos:
                vistos.add(id(t))
                out.append(t)
    return out


DIAS_SEM_LEITURA = (30, 60, 90)


def _dias_sem_leitura(t: dict, ref: dt.datetime) -> float:
    if not t.get("leituras_janela") or not t.get("ultima_leitura"):
        return float("inf")
    v = t["ultima_leitura"]
    try:
        u = v if isinstance(v, dt.datetime) else dt.datetime.fromisoformat(str(v).replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return float("inf")
    u = u if u.tzinfo else u.replace(tzinfo=dt.timezone.utc)
    return (ref - u).total_seconds() / 86400


def totais_tabelas(tabelas: list[dict], ref: dt.datetime | None = None) -> dict[str, dict]:
    """Por workspace, antes do corte de gravação: tabelas com escrita e, para 30, 60 e 90 dias, quantas estão sem leitura
    há mais que isso e o custo atribuído a elas. Sem leitura na janela de 90 dias conta em todas."""
    ref = ref or dt.datetime.now(dt.timezone.utc)
    out: dict[str, dict] = {}
    for t in tabelas:
        w = out.setdefault(str(t.get("workspace_id") or ""), {"tabelas": 0, "sem_leitura": {str(d): [0, 0.0] for d in DIAS_SEM_LEITURA}})
        w["tabelas"] += 1
        dias = _dias_sem_leitura(t, ref)
        for d in DIAS_SEM_LEITURA:
            if dias > d:
                w["sem_leitura"][str(d)][0] += 1
                w["sem_leitura"][str(d)][1] = round(w["sem_leitura"][str(d)][1] + (t.get("custo_mensal") or 0), 2)
    return out


def somar_totais(por_ws: dict[str, dict], keep: set[str] | None = None) -> dict:
    ws = [v for k, v in por_ws.items() if keep is None or k in keep]
    return {"tabelas": sum(v["tabelas"] for v in ws),
            "sem_leitura": {str(d): {"n": sum(v["sem_leitura"][str(d)][0] for v in ws),
                                     "custo": round(sum(v["sem_leitura"][str(d)][1] for v in ws), 2)} for d in DIAS_SEM_LEITURA}}


def cortar_por_ws(rows: list[dict], n: int, por_ws: int = MAX_POR_WS) -> tuple[list[dict], dict[str, int]]:
    """As `n` primeiras linhas (já ordenadas) mais as `por_ws` primeiras de cada workspace, na mesma ordem; e, para
    os workspaces que perderam linhas no corte, quantas tinham. Idempotente."""
    vistos: dict[str, int] = {}
    total: dict[str, int] = {}
    out = []
    for i, r in enumerate(rows):
        w = str(r.get("workspace_id") or "")
        total[w] = total.get(w, 0) + 1
        if i < n or vistos.get(w, 0) < por_ws:
            vistos[w] = vistos.get(w, 0) + 1
            out.append(r)
    return out, {w: t for w, t in total.items() if t > vistos.get(w, 0)}


def resumo_eta(scan: dict) -> dict:
    """O que o tempo estimado usa de uma análise: fonte, tamanho, durações por check e a estimativa feita antes."""
    return {k: scan.get(k) for k in CHAVES_ETA}


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class MemoryStore:
    def __init__(self):
        self._lock = threading.Lock()
        self.changes: dict[str, dict] = {}
        self.audit_log: list[dict] = []
        self.scans: list[dict] = []
        self.historico: list[dict] = []   # resumo_eta das últimas análises (mais antiga primeiro)
        self.config_log: list[dict] = []
        self.resolucoes: dict[str, dict] = {}  # finding_id -> última marcação (resolvido ou reaberto)
        self.anteriores: dict[str, dict] = {}  # análises antigas abertas pelo filtro de histórico (cache pequeno)

    # ---- resolvido à mão -----------------------------------------------------
    def save_resolucao(self, reg: dict) -> dict:
        reg = {**reg, "ts": now()}
        self._persist_resolucao(reg)
        with self._lock:
            self.resolucoes[reg["finding_id"]] = reg
        return reg

    # ---- análises anteriores ---------------------------------------------------
    def list_scans(self, fonte: str) -> list[dict]:
        """Análises da fonte, da mais recente para a mais antiga (resumo, sem achados)."""
        return [{"scan_id": s["scan_id"], "iniciado_em": s.get("iniciado_em"), "dias": s.get("dias"),
                 "workspaces": len(s.get("workspaces") or []), "pessoa_email": s.get("pessoa_email", ""),
                 "achados": len(s.get("findings") or [])}
                for s in reversed(self.scans) if (s.get("fonte") or "sintetico") == fonte]

    def get_scan(self, scan_id: str) -> dict | None:
        s = next((x for x in reversed(self.scans) if x.get("scan_id") == scan_id), None) or self.anteriores.get(scan_id)
        if s:
            return s
        s = self._load_scan(scan_id)
        if s:
            with self._lock:
                self.anteriores = {**dict(list(self.anteriores.items())[-(MAX_ANTERIORES - 1):]), scan_id: s}
        return s

    def _load_scan(self, scan_id: str) -> dict | None:
        return None

    # ---- mudanças -----------------------------------------------------------
    def save_change(self, ch: dict) -> dict:
        with self._lock:
            ch["versao"] = int(ch.get("versao", 0)) + 1
            ch["atualizado_em"] = now()
            self.changes[ch["change_id"]] = json.loads(json.dumps(ch, default=str))
        self._persist_change(ch)
        return ch

    def get_change(self, change_id: str) -> dict | None:
        c = self.changes.get(change_id)
        return json.loads(json.dumps(c)) if c else None

    def list_changes(self, finding_id: str | None = None) -> list[dict]:
        out = [c for c in self.changes.values() if not finding_id or c.get("finding_id") == finding_id]
        return sorted(out, key=lambda c: c.get("criado_em", ""), reverse=True)

    # ---- auditoria ----------------------------------------------------------
    def audit(self, evento: str, *, pessoa: dict | None, change_id: str = "", finding_id: str = "",
              modo: str = "", executor: str = "", detalhes: dict | None = None) -> dict:
        ev = {"evento_id": uuid.uuid4().hex[:16], "ts": now(), "evento": evento, "change_id": change_id,
              "finding_id": finding_id, "modo": modo, "pessoa_email": (pessoa or {}).get("email", ""),
              "pessoa_id": (pessoa or {}).get("id", ""), "executor": executor, "detalhes": detalhes or {}}
        self._persist_audit(ev)  # lança se falhar: quem chama decide se pode seguir
        with self._lock:
            self.audit_log.append(ev)
        return ev

    def list_audit(self, limit: int = 200) -> list[dict]:
        return list(reversed(self.audit_log[-limit:]))

    # ---- snapshots ----------------------------------------------------------
    def save_scan(self, scan: dict) -> None:
        with self._lock:
            self.scans.append(scan)
            self.scans = self.scans[-15:]
        t = time.time()
        self._persist_scan(scan)
        scan.setdefault("gravacao_s", round(time.time() - t, 1))
        with self._lock:
            self.historico = (self.historico + [resumo_eta(scan)])[-MAX_HISTORICO_ETA:]

    def latest_scan(self, fonte: str | None = None) -> dict | None:
        """Última análise; com `fonte`, a última feita naquela fonte (sintetico, real ou misto)."""
        for s in reversed(self.scans):
            if fonte is None or (s.get("fonte") or "sintetico") == fonte:
                return s
        return None

    def latest_scans(self) -> list[dict]:
        """A última análise de cada fonte, da mais recente para a mais antiga."""
        vistos, out = set(), []
        for s in reversed(self.scans):
            f = s.get("fonte") or "sintetico"
            if f not in vistos:
                vistos.add(f)
                out.append(s)
        return out

    def find_finding(self, finding_id: str) -> dict | None:
        """Achado gravado mais recente com esse id (só no DeltaStore)."""
        return None

    # ---- ajustes de configuração (append-only) -------------------------------
    def save_config(self, chave: str, valor: Any, anterior: Any, pessoa: dict, motivo: str) -> dict:
        reg = {"chave": chave, "valor": valor, "anterior": anterior, "versao": 1 + sum(1 for c in self.config_log if c["chave"] == chave),
               "alterado_por": (pessoa or {}).get("email", ""), "alterado_em": now(), "motivo": motivo}
        self._persist_config(reg)
        with self._lock:
            self.config_log.append(reg)
        return reg

    def config_atual(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for c in sorted(self.config_log, key=lambda c: (c["alterado_em"], c["versao"])):
            out[c["chave"]] = c["valor"]
        return out

    def list_config(self, limit: int = 100) -> list[dict]:
        return sorted(self.config_log, key=lambda c: c["alterado_em"], reverse=True)[:limit]

    # ganchos de persistência (no-op em memória)
    def _persist_change(self, ch: dict) -> None: ...
    def _persist_audit(self, ev: dict) -> None: ...
    def _persist_scan(self, scan: dict) -> None: ...
    def _persist_config(self, reg: dict) -> None: ...
    def _persist_resolucao(self, reg: dict) -> None: ...


class DeltaStore(MemoryStore):
    def __init__(self, reader, cfg: dict):
        super().__init__()
        self.r = reader
        c = cfg["catalogo_app"]
        self.t = {k: f"`{c}`.`{cfg['schema_app']}`.`{k}`" for k in ("scans", "achados", "mudancas", "auditoria", "resolucoes")}
        self.t["versao_schema"] = f"`{c}`.`{cfg['schema_controle']}`.`versao_schema`"
        self.t["configuracao"] = f"`{c}`.`{cfg['schema_controle']}`.`configuracao`"
        self.persist_errors: list[str] = []
        self.carga: dict[str, Any] = {"feita": False, "ok": False, "erros": {}}
        self._carga_lock = threading.Lock()
        self._invalidas = 0

    def migrate(self) -> None:
        """Migrações idempotentes, rodadas na partida."""
        ddl = [
            f"CREATE TABLE IF NOT EXISTS {self.t['scans']} (scan_id STRING, iniciado_em TIMESTAMP, pessoa_email STRING, "
            "workspaces STRING, dias INT, resumo STRING, tabelas STRING, status STRING) "
            "COMMENT 'Lakehouse Efficiency Studio: snapshots das análises'",
            f"CREATE TABLE IF NOT EXISTS {self.t['achados']} (scan_id STRING, finding_id STRING, check_id STRING, "
            "workspace_id STRING, objeto_tipo STRING, objeto_id STRING, economia_mensal DOUBLE, payload STRING, "
            "criado_em TIMESTAMP) COMMENT 'Lakehouse Efficiency Studio: achados por análise'",
            f"CREATE TABLE IF NOT EXISTS {self.t['mudancas']} (change_id STRING, versao INT, estado STRING, acao STRING, "
            "finding_id STRING, workspace_id STRING, objeto_id STRING, simulado BOOLEAN, solicitante STRING, aprovador STRING, "
            "executor STRING, payload STRING, atualizado_em TIMESTAMP) "
            "COMMENT 'Lakehouse Efficiency Studio: propostas e mudanças (append-only, uma linha por transição)'",
            f"CREATE TABLE IF NOT EXISTS {self.t['auditoria']} (evento_id STRING, ts TIMESTAMP, evento STRING, change_id STRING, "
            "finding_id STRING, modo STRING, pessoa_email STRING, pessoa_id STRING, executor STRING, detalhes STRING) "
            "COMMENT 'Lakehouse Efficiency Studio: trilha de auditoria (quem pediu, quem aprovou, quem executou)'",
            f"CREATE TABLE IF NOT EXISTS {self.t['versao_schema']} (versao INT, aplicada_em TIMESTAMP)",
            f"CREATE TABLE IF NOT EXISTS {self.t['configuracao']} (chave STRING, valor STRING, anterior STRING, versao INT, "
            "alterado_por STRING, alterado_em TIMESTAMP, motivo STRING) "
            "COMMENT 'Lakehouse Efficiency Studio: ajustes do admin (append-only; vale a última versão de cada chave)'",
            f"CREATE TABLE IF NOT EXISTS {self.t['resolucoes']} (finding_id STRING, estado STRING, check_id STRING, "
            "workspace_id STRING, objeto_id STRING, pessoa_email STRING, motivo STRING, payload STRING, ts TIMESTAMP) "
            "COMMENT 'Lakehouse Efficiency Studio: achados marcados como resolvidos à mão (append-only; vale a última linha)'",
        ]
        for s in ddl:
            self.r.sql(s)
        v = self.r.sql(f"SELECT coalesce(max(versao), 0) AS v FROM {self.t['versao_schema']}")
        if int(v[0]["v"] or 0) < SCHEMA_VERSION:
            self.r.sql(f"INSERT INTO {self.t['versao_schema']} VALUES ({SCHEMA_VERSION}, current_timestamp())")

    # ---- carga na partida (e recarga sob demanda) -----------------------------
    # Cada parte tem o próprio try: uma falha (resultado grande, tempo, grant, JSON inválido) fica registrada em
    # `carga` e não derruba as outras. Linhas com JSON inválido são puladas uma a uma.
    def load(self, fontes: list[str] | None = None) -> dict:
        """Carrega o que está gravado. Com `fontes`, só as análises dessas fontes. Idempotente: rodar de novo
        só acrescenta o que ainda não está em memória."""
        with self._carga_lock:
            todas = [("mudancas", self._load_changes), ("auditoria", self._load_audit), ("configuracao", self._load_config),
                     ("resolucoes", self._load_resolucoes),
                     ("analises", lambda: self._load_scans(fontes)), ("historico", self._load_historico)]
            antes = self.carga.get("erros", {})
            # Recarga de uma fonte: as análises dela e, de novo, as partes que tinham falhado.
            partes = todas if fontes is None else [(n, f) for n, f in todas if n == "analises" or n in antes]
            erros = {} if fontes is None else {k: v for k, v in antes.items()
                                                if k not in dict(partes) and not k.startswith("achados")}
            for nome, f in partes:
                try:
                    f()
                except Exception as e:  # noqa: BLE001 - cada parte falha sozinha; o erro vai para a Saúde
                    erros[nome] = _curto(e)
            for s in self.scans:
                if s.get("aviso_carga"):
                    erros[f"achados {s.get('scan_id')}"] = s["aviso_carga"]
            self.carga = {"feita": True, "ok": not erros, "erros": erros, "em": now(), "linhas_invalidas": self._invalidas}
            return self.carga

    def erro_carga(self, fonte: str | None = None) -> str:
        """Erro curto da carga que pode explicar uma análise ausente (vazio se a carga foi completa)."""
        e = self.carga.get("erros") or {}
        if not e:
            return ""
        chave = next((k for k in e if k.startswith("analises")), None) or next(iter(e))
        return f"{chave}: {e[chave]}"

    def _json(self, v: Any, padrao: Any = None) -> Any:
        if v is None or v == "":
            return padrao
        try:
            return json.loads(v, strict=False)
        except (ValueError, TypeError):
            self._invalidas += 1
            return _INVALIDO

    def _load_changes(self) -> None:
        for r in self.r.sql(f"SELECT payload FROM {self.t['mudancas']} QUALIFY row_number() OVER "
                            "(PARTITION BY change_id ORDER BY versao DESC) = 1"):
            c = self._json(r["payload"])
            if isinstance(c, dict) and c.get("change_id"):
                self.changes.setdefault(c["change_id"], c)

    def _load_audit(self) -> None:
        vistos = {a.get("evento_id") for a in self.audit_log}
        novos = []
        for r in self.r.sql(f"SELECT * FROM {self.t['auditoria']} ORDER BY ts DESC LIMIT 500")[::-1]:
            d = self._json(r.get("detalhes"), {})
            if d is _INVALIDO or r.get("evento_id") in vistos:
                continue
            novos.append({**r, "detalhes": d})
        with self._lock:
            self.audit_log = sorted(novos + self.audit_log, key=lambda a: str(a.get("ts", "")))

    def _load_config(self) -> None:
        vistos = {(c["chave"], c["versao"]) for c in self.config_log}
        for r in self.r.sql(f"SELECT * FROM {self.t['configuracao']} ORDER BY alterado_em"):
            valor, anterior = self._json(r.get("valor")), self._json(r.get("anterior"), None)
            if valor is _INVALIDO or (r["chave"], int(r["versao"])) in vistos:
                continue
            self.config_log.append({**r, "valor": valor, "anterior": None if anterior is _INVALIDO else anterior,
                                    "versao": int(r["versao"]), "alterado_em": str(r["alterado_em"])})

    def _load_scans(self, fontes: list[str] | None) -> None:
        fonte_sql = "coalesce(get_json_object(resumo, '$.fonte'), 'sintetico')"
        filtro = f" AND {fonte_sql} IN ({_lista(fontes)})" if fontes else ""
        ultimas = self.r.sql(
            f"SELECT * FROM {self.t['scans']} WHERE status = 'ok'{filtro} "
            f"QUALIFY row_number() OVER (PARTITION BY {fonte_sql} ORDER BY iniciado_em DESC) = 1 ORDER BY iniciado_em")
        for s in ultimas:
            if any(x.get("scan_id") == s["scan_id"] for x in self.scans):
                continue
            resumo = self._montar(s)
            with self._lock:
                # Uma análise feita depois da partida (já em memória) continua sendo a última da fonte.
                self.scans.append(resumo)
                self.scans.sort(key=lambda x: str(x.get("iniciado_em") or ""))
                self.scans = self.scans[-15:]

    def _montar(self, s: dict) -> dict:
        """Análise gravada: resumo, tabelas e achados."""
        resumo = self._json(s.get("resumo"))
        if not isinstance(resumo, dict):
            raise ValueError(f"resumo da análise {s['scan_id']} com JSON inválido")
        resumo.setdefault("scan_id", s["scan_id"])
        tabelas = self._json(s.get("tabelas"), [])
        resumo["tabelas"] = tabelas if isinstance(tabelas, list) else []
        resumo["findings"], aviso = self._load_achados(s["scan_id"])
        if aviso:
            resumo["aviso_carga"] = aviso
        return resumo

    def _load_scan(self, scan_id: str) -> dict | None:
        rows = self.r.sql(f"SELECT * FROM {self.t['scans']} WHERE scan_id = :id AND status = 'ok' LIMIT 1", {"id": scan_id})
        return self._montar(rows[0]) if rows else None

    def list_scans(self, fonte: str) -> list[dict]:
        """Análises gravadas da fonte (as mais recentes) mais as que só estão em memória (gravação em andamento ou falha)."""
        fonte_sql = "coalesce(get_json_object(resumo, '$.fonte'), 'sintetico')"
        rows = self.r.sql(
            f"SELECT scan_id, get_json_object(resumo, '$.iniciado_em') AS inicio, dias, workspaces, pessoa_email "
            f"FROM {self.t['scans']} WHERE status = 'ok' AND {fonte_sql} = :fonte "
            f"ORDER BY iniciado_em DESC LIMIT {MAX_LISTA_ANALISES}", {"fonte": fonte})
        n: dict[str, int] = {}
        if rows:
            n = {r["scan_id"]: int(r["n"] or 0) for r in self.r.sql(
                f"SELECT scan_id, count(*) AS n FROM {self.t['achados']} WHERE scan_id IN ({_lista([r['scan_id'] for r in rows])}) "
                "GROUP BY 1")}
        out = {r["scan_id"]: {"scan_id": r["scan_id"], "iniciado_em": r.get("inicio"), "dias": int(r.get("dias") or 0),
                              "workspaces": len([w for w in (r.get("workspaces") or "").split(",") if w]),
                              "pessoa_email": r.get("pessoa_email") or "", "achados": n.get(r["scan_id"], 0)} for r in rows}
        for m in super().list_scans(fonte):
            out.setdefault(m["scan_id"], m)
        return sorted(out.values(), key=lambda x: str(x.get("iniciado_em") or ""), reverse=True)

    def _load_resolucoes(self) -> None:
        for r in self.r.sql(f"SELECT payload FROM {self.t['resolucoes']} QUALIFY row_number() OVER "
                            "(PARTITION BY finding_id ORDER BY ts DESC) = 1"):
            reg = self._json(r["payload"])
            if isinstance(reg, dict) and reg.get("finding_id"):
                self.resolucoes.setdefault(reg["finding_id"], reg)

    def _persist_resolucao(self, reg: dict) -> None:
        self.r.sql(
            f"INSERT INTO {self.t['resolucoes']} VALUES (:fid, :estado, :check_id, :ws, :obj, :email, :motivo, :payload, current_timestamp())",
            {"fid": reg["finding_id"], "estado": reg["estado"], "check_id": reg.get("check_id", ""), "ws": reg.get("workspace_id", ""),
             "obj": reg.get("objeto_id", ""), "email": reg.get("pessoa_email", ""), "motivo": reg.get("motivo", ""),
             "payload": json.dumps(reg, ensure_ascii=False, default=str)})

    def _load_achados(self, scan_id: str) -> tuple[list[dict], str]:
        """Achados da análise em lotes de workspaces (cada lote bem abaixo do limite de um resultado). Um lote que
        falha não esconde a análise: os achados que vieram ficam, com um aviso."""
        sid = q(scan_id)
        tam = self.r.sql(f"SELECT coalesce(workspace_id, '') AS ws, count(*) AS n, sum(length(payload)) AS b "
                         f"FROM {self.t['achados']} WHERE scan_id = '{sid}' GROUP BY 1 ORDER BY 1")
        lotes: list[list[str]] = [[]]
        soma = 0
        for t in tam:
            b = int(t.get("b") or 0)
            if lotes[-1] and soma + b > BYTES_POR_LOTE:
                lotes.append([])
                soma = 0
            lotes[-1].append(t["ws"])
            soma += b
        out, falhas = [], []
        for ws in (l for l in lotes if l):
            try:
                rows = self.r.sql(f"SELECT payload FROM {self.t['achados']} WHERE scan_id = '{sid}' "
                                  f"AND coalesce(workspace_id, '') IN ({_lista(ws)})",
                                  grande=sum(int(t.get("b") or 0) for t in tam if t["ws"] in ws) > BYTES_POR_LOTE)
            except Exception as e:  # noqa: BLE001
                falhas.append(f"{len(ws)} workspace(s): {_curto(e)}")
                continue
            for a in rows:
                f = self._json(a.get("payload"))
                if isinstance(f, dict) and f.get("id"):
                    out.append(f)
        out.sort(key=lambda f: (-(f.get("prioridade") or 0), -(f.get("economia_mensal") or 0)))
        return out, ("achados que não carregaram (" + "; ".join(falhas) + ")")[:300] if falhas else ""

    def find_finding(self, finding_id: str) -> dict | None:
        """Achado pelo id direto na tabela, da análise gravada mais recente que o tem. Cobre a memória sem a análise
        (réplica ou processo que não fez a análise, carga parcial, reinício no meio da gravação)."""
        rows = self.r.sql(
            f"SELECT a.payload, a.scan_id FROM {self.t['achados']} a LEFT JOIN {self.t['scans']} s ON s.scan_id = a.scan_id "
            "WHERE a.finding_id = :fid ORDER BY coalesce(s.iniciado_em, a.criado_em) DESC LIMIT 1", {"fid": finding_id})
        if not rows:
            return None
        f = self._json(rows[0].get("payload"))
        return {**f, "_scan_id": rows[0].get("scan_id")} if isinstance(f, dict) and f.get("id") else None

    def _load_historico(self) -> None:
        # Histórico leve para o tempo estimado: as análises grandes anteriores calibram a próxima, mesmo depois do restart.
        if self.historico:
            return
        hist = self.r.sql(
            "SELECT workspaces, dias, get_json_object(resumo, '$.fonte') AS fonte, get_json_object(resumo, '$.elapsed_s') AS elapsed_s, "
            "get_json_object(resumo, '$.status') AS status, get_json_object(resumo, '$.volume') AS volume, "
            "get_json_object(resumo, '$.gravacao_s') AS gravacao_s, "
            f"get_json_object(resumo, '$.estimativa') AS estimativa FROM {self.t['scans']} WHERE status = 'ok' "
            f"ORDER BY iniciado_em DESC LIMIT {MAX_HISTORICO_ETA}")
        for h in reversed(hist):
            st, vol, est = self._json(h.get("status"), {}), self._json(h.get("volume")), self._json(h.get("estimativa"))
            if _INVALIDO in (st, vol, est):
                continue
            self.historico.append({"fonte": h.get("fonte") or "sintetico", "workspaces": (h.get("workspaces") or "").split(","),
                                   "dias": int(h.get("dias") or 30), "elapsed_s": float(h.get("elapsed_s") or 0),
                                   "gravacao_s": float(h["gravacao_s"]) if h.get("gravacao_s") else None,
                                   "status": st, "volume": vol, "estimativa": est})

    def _persist_change(self, ch: dict) -> None:
        p = json.dumps(ch, ensure_ascii=False, default=str)
        self.r.sql(
            f"INSERT INTO {self.t['mudancas']} VALUES (:change_id, :versao, :estado, :acao, :finding_id, :ws, :obj, "
            ":simulado, :solicitante, :aprovador, :executor, :payload, current_timestamp())",
            {"change_id": ch["change_id"], "versao": int(ch["versao"]), "estado": ch["estado"], "acao": ch["acao"],
             "finding_id": ch["finding_id"], "ws": ch["workspace_id"], "obj": ch["objeto_id"],
             "simulado": "true" if ch.get("simulado") else "false",
             "solicitante": (ch.get("solicitante") or {}).get("email", ""),
             "aprovador": (ch.get("aprovador") or {}).get("email", ""), "executor": ch.get("executor") or "",
             "payload": p})

    def _persist_audit(self, ev: dict) -> None:
        self.r.sql(
            f"INSERT INTO {self.t['auditoria']} VALUES (:id, current_timestamp(), :evento, :change_id, :finding_id, :modo, "
            ":email, :pid, :executor, :detalhes)",
            {"id": ev["evento_id"], "evento": ev["evento"], "change_id": ev["change_id"], "finding_id": ev["finding_id"],
             "modo": ev["modo"], "email": ev["pessoa_email"], "pid": ev["pessoa_id"], "executor": ev["executor"],
             "detalhes": json.dumps(ev["detalhes"], ensure_ascii=False, default=str)})

    def _persist_config(self, reg: dict) -> None:
        self.r.sql(
            f"INSERT INTO {self.t['configuracao']} VALUES (:chave, :valor, :anterior, :versao, :por, current_timestamp(), :motivo)",
            {"chave": reg["chave"], "valor": json.dumps(reg["valor"]), "anterior": json.dumps(reg["anterior"]),
             "versao": int(reg["versao"]), "por": reg["alterado_por"], "motivo": reg["motivo"]})

    def _persist_scan(self, scan: dict) -> None:
        try:
            t0 = time.time()
            # Achados antes do registro da análise: a carga na partida só lê análises com o registro gravado.
            fs = scan.get("findings", [])
            for i in range(0, len(fs), 40):
                vals = ",".join(
                    f"('{q(scan['scan_id'])}', '{q(f['id'])}', '{q(f['check_id'])}', '{q(f['workspace_id'])}', "
                    f"'{q(f['objeto_tipo'])}', '{q(f['objeto_id'])}', {float(f['economia_mensal'])}, "
                    f"'{q(json.dumps(f, ensure_ascii=False, default=str))}', current_timestamp())" for f in fs[i:i + 40])
                self.r.sql(f"INSERT INTO {self.t['achados']} VALUES {vals}")
            # Resumo e tabelas como literais: parâmetros da Statement Execution API somam no máximo 1 MB,
            # e a análise de tabelas real passa disso. O comando aceita até 16 MB.
            tabelas = json.dumps(cortar_por_ws(scan.get("tabelas", []), MAX_TABELAS_GRAVADAS)[0], ensure_ascii=False, default=str)
            # Tempo de gravação (achados; o registro da análise é uma instrução só) entra no tempo estimado da próxima.
            scan["gravacao_s"] = round(time.time() - t0 + 1.0, 1)
            resumo = {k: v for k, v in scan.items() if k not in ("findings", "tabelas", "raw")}
            self.r.sql(
                f"INSERT INTO {self.t['scans']} VALUES ('{q(scan['scan_id'])}', current_timestamp(), "
                f"'{q(scan.get('pessoa_email', ''))}', '{q(','.join(scan['workspaces']))}', {int(scan['dias'])}, "
                f"'{q(json.dumps(resumo, ensure_ascii=False, default=str))}', '{q(tabelas)}', 'ok')")
        except DatabricksError as e:
            self.persist_errors.append(f"scan {scan.get('scan_id')}: {e.message[:200]}")
