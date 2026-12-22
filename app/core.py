"""
Acesso ao Databricks com as três identidades do design (seção 4.4):

- Pessoa: só identidade. Os headers do Databricks Apps dizem quem é; o token dela serve
  apenas para ler os grupos (SCIM Me) e decidir os papéis. Ela não lê dados nem executa.
- Reader (SP leitor = SP do próprio app): lê as views de fontes, as configurações dos
  objetos para o dry-run, chama o LLM e grava snapshots e auditoria no schema do app.
- Executor (SP executor, separado): só aplica correções aprovadas, com um user agent que
  carrega o change_id, no hub ou num workspace remoto configurado.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable

import requests

VERSION = "0.2.3"
USER_AGENT = f"lakehouse-efficiency-studio/{VERSION}"


class DatabricksError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def in_databricks_app() -> bool:
    return bool(os.getenv("DATABRICKS_APP_NAME"))


def norm_host(h: str) -> str:
    h = (h or "").strip()
    if h and not h.startswith("http"):
        h = f"https://{h}"
    return h.rstrip("/")


def hub_host() -> str:
    return norm_host(os.getenv("DATABRICKS_HOST", ""))


class _M2M:
    """Token OAuth M2M (client credentials) por host, com cache."""

    def __init__(self, client_id: str, secret: str):
        self.client_id, self.secret = client_id, secret
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[str, float]] = {}

    def token(self, host: str) -> str:
        with self._lock:
            tok, exp = self._cache.get(host, ("", 0.0))
            if exp > time.time() + 60:
                return tok
            r = requests.post(f"{host}/oidc/v1/token", auth=(self.client_id, self.secret),
                              data={"grant_type": "client_credentials", "scope": "all-apis"}, timeout=30,
                              headers={"User-Agent": USER_AGENT})
            if r.status_code >= 400:
                raise DatabricksError(r.status_code, f"token OAuth em {host}: {r.text[:300]}")
            p = r.json()
            self._cache[host] = (p["access_token"], time.time() + p.get("expires_in", 3600))
            return p["access_token"]


def _request(method: str, url: str, token: str, ua: str, timeout: int, **kw) -> dict[str, Any]:
    r = requests.request(method, url, headers={"Authorization": f"Bearer {token}", "User-Agent": ua},
                         timeout=timeout, **kw)
    if r.status_code >= 400:
        raise DatabricksError(r.status_code, f"{method} {url.split('.com', 1)[-1]}: {r.text[:400]}")
    return json.loads(r.text, strict=False) if r.text else {}


SQL_TENTATIVAS, SQL_ESPERA_S = 3, 3.0
_RX_TRANSITORIO = ("DEADLINE_EXCEEDED", "TEMPORARILY_UNAVAILABLE", "RESOURCE_EXHAUSTED", "Too Many Requests")


def _transitorio(e: Exception) -> bool:
    if isinstance(e, requests.RequestException):
        return True
    return getattr(e, "status", 0) in (429, 502, 503, 504) or any(m in getattr(e, "message", str(e)) for m in _RX_TRANSITORIO)


class Reader:
    """SP leitor. No Databricks Apps usa a credencial gerenciada do app; localmente, um
    profile da CLI (LES_PROFILE), só para desenvolvimento."""

    def __init__(self, warehouse_id: str, llm_endpoint: str):
        self.warehouse_id = warehouse_id
        self.llm_endpoint = llm_endpoint
        self.host = hub_host()
        self._m2m: _M2M | None = None
        self._local_auth: Callable[[], dict[str, str]] | None = None
        cid, sec = os.getenv("DATABRICKS_CLIENT_ID"), os.getenv("DATABRICKS_CLIENT_SECRET")
        if cid and sec:
            self._m2m = _M2M(cid, sec)
            self.identity = cid
        elif os.getenv("LES_PROFILE"):
            from databricks.sdk.core import Config  # só no desenvolvimento local
            c = Config(profile=os.environ["LES_PROFILE"])
            self.host = norm_host(c.host)
            self._local_auth = c.authenticate
            self.identity = f"perfil local {os.environ['LES_PROFILE']}"
        else:
            self.identity = "não configurado"

    def _token(self) -> str:
        if self._m2m:
            return self._m2m.token(self.host)
        if self._local_auth:
            return self._local_auth()["Authorization"].split(" ", 1)[1]
        raise DatabricksError(500, "SP leitor sem credencial (DATABRICKS_CLIENT_ID/SECRET ou LES_PROFILE).")

    def api(self, method: str, path: str, timeout: int = 60, **kw) -> dict[str, Any]:
        return _request(method, f"{self.host}{path}", self._token(), USER_AGENT, timeout, **kw)

    def api_at(self, host: str, method: str, path: str, **kw) -> dict[str, Any]:
        """Leitura num workspace (hub ou remoto em que o SP do app foi adicionado)."""
        host = norm_host(host)
        if host == self.host:
            return self.api(method, path, **kw)
        if not self._m2m:
            raise DatabricksError(403, f"SP leitor sem acesso a {host}.")
        return _request(method, f"{host}{path}", self._m2m.token(host), USER_AGENT, 60, **kw)

    def sql(self, statement: str, params: dict[str, Any] | None = None, timeout_s: int = 240,
            grande: bool = False) -> list[dict[str, Any]]:
        """INLINE no caminho comum; EXTERNAL_LINKS com `grande` ou quando o resultado passa do limite do INLINE (25 MiB)."""
        if grande:
            return self._sql(statement, params, timeout_s, "EXTERNAL_LINKS")
        try:
            return self._sql(statement, params, timeout_s, "INLINE")
        except DatabricksError as e:
            if not _excede_inline(e):
                raise
            return self._sql(statement, params, timeout_s, "EXTERNAL_LINKS")

    def _sql(self, statement: str, params: dict[str, Any] | None, timeout_s: int, disposition: str) -> list[dict[str, Any]]:
        if not self.warehouse_id:
            raise DatabricksError(500, "warehouse_id não configurado.")
        parameters = []
        for k, v in (params or {}).items():
            t = ("INT" if isinstance(v, int) and not isinstance(v, bool)
                 else "DOUBLE" if isinstance(v, float) else "STRING")
            parameters.append({"name": k, "value": str(v), "type": t})
        corpo = {"warehouse_id": self.warehouse_id, "statement": statement, "parameters": parameters,
                 "wait_timeout": "30s", "on_wait_timeout": "CONTINUE", "disposition": disposition, "format": "JSON_ARRAY"}
        for tentativa in range(SQL_TENTATIVAS):
            try:
                out = self.api("POST", "/api/2.0/sql/statements", json=corpo)
                break
            except (DatabricksError, requests.RequestException) as e:
                # Falha transitória ao submeter (fila da API com muitas consultas em paralelo): tenta de novo. As
                # consultas do app só leem, então repetir a submissão não altera nada.
                if tentativa + 1 >= SQL_TENTATIVAS or not _transitorio(e):
                    raise
                time.sleep(SQL_ESPERA_S * (tentativa + 1))
        deadline = time.time() + timeout_s
        while out.get("status", {}).get("state") in ("PENDING", "RUNNING"):
            if time.time() > deadline:
                # Sem o cancelamento, a consulta continua ocupando o warehouse e atrasa os outros checks.
                try:
                    self.api("POST", f"/api/2.0/sql/statements/{out['statement_id']}/cancel")
                except (DatabricksError, requests.RequestException):
                    pass
                raise DatabricksError(504, f"Consulta excedeu o tempo limite ({timeout_s} s).")
            time.sleep(1.5)
            out = self.api("GET", f"/api/2.0/sql/statements/{out['statement_id']}")
        if out.get("status", {}).get("state") != "SUCCEEDED":
            err = out.get("status", {}).get("error", {}).get("message", out.get("status", {}).get("state"))
            raise DatabricksError(400, str(err)[:600])
        cols = out.get("manifest", {}).get("schema", {}).get("columns", [])
        names = [c["name"] for c in cols]
        types = [c.get("type_name", "") for c in cols]
        rows: list[list] = []
        part = out.get("result") or {}
        while True:
            rows.extend(part.get("data_array") or [])
            links = part.get("external_links") or []
            for ln in links:
                rows.extend(_baixar_chunk(ln["external_link"]))
            nxt = links[-1].get("next_chunk_internal_link") if links else part.get("next_chunk_internal_link")
            if not nxt:
                break
            part = self.api("GET", nxt, timeout=120)
        return [{n: _cast(v, t) for n, v, t in zip(names, r, types)} for r in rows]

    def llm(self, messages: list[dict[str, str]], max_tokens: int = 2500) -> str:
        # Sem temperature: modelos recentes da Foundation Model API recusam o parâmetro.
        out = self.api("POST", f"/serving-endpoints/{self.llm_endpoint}/invocations", timeout=180,
                       json={"messages": messages, "max_tokens": max_tokens})
        content = out["choices"][0]["message"]["content"]
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        return content


def _excede_inline(e: Exception) -> bool:
    m = getattr(e, "message", str(e))
    return "Inline byte limit" in m or "EXTERNAL_LINKS" in m


def _baixar_chunk(url: str) -> list[list]:
    # Link pré-assinado do storage: sem o header de autorização do workspace (o storage recusaria e o token vazaria).
    for tentativa in range(SQL_TENTATIVAS):
        try:
            r = requests.get(url, timeout=300, headers={"User-Agent": USER_AGENT})
            if r.status_code >= 400:
                raise DatabricksError(r.status_code, f"download do resultado: {r.text[:200]}")
            return json.loads(r.text, strict=False) if r.text else []
        except (DatabricksError, requests.RequestException) as e:
            if tentativa + 1 >= SQL_TENTATIVAS or not _transitorio(e):
                raise
            time.sleep(SQL_ESPERA_S * (tentativa + 1))
    return []


def _cast(v: Any, t: str) -> Any:
    if v is None:
        return None
    try:
        if t in ("INT", "LONG", "SHORT", "BYTE"):
            return int(v)
        if t in ("DOUBLE", "FLOAT", "DECIMAL"):
            return float(v)
        if t == "BOOLEAN":
            return str(v).lower() == "true"
        if t in ("ARRAY", "MAP", "STRUCT"):
            return json.loads(v)
    except (ValueError, TypeError):
        return v
    return v


class Executor:
    """SP executor (sp-les-executor). Só é chamado pelo motor de correções, depois de uma
    aprovação registrada, e só nos hosts configurados em executor.workspaces."""

    def __init__(self, client_id: str, secret: str, hosts: list[str]):
        self.client_id = client_id
        self.hosts = {norm_host(h) for h in hosts}
        self._m2m = _M2M(client_id, secret) if client_id and secret else None

    @property
    def configured(self) -> bool:
        return self._m2m is not None

    def enabled_for(self, host: str) -> bool:
        return self.configured and norm_host(host) in self.hosts

    def token_check(self, host: str) -> None:
        """Só emite o token (aba Saúde); não chama nenhuma API."""
        self._m2m.token(norm_host(host))

    def api(self, host: str, method: str, path: str, change_id: str, **kw) -> dict[str, Any]:
        host = norm_host(host)
        if not self.enabled_for(host):
            raise DatabricksError(403, f"SP executor não está configurado para {host}.")
        ua = f"{USER_AGENT} change_id={change_id}"
        return _request(method, f"{host}{path}", self._m2m.token(host), ua, 60, **kw)


def executor_from_env(cfg: dict) -> Executor:
    ex = cfg["executor"]
    return Executor(ex.get("client_id") or os.getenv("LES_EXECUTOR_CLIENT_ID", ""),
                    os.getenv("LES_EXECUTOR_CLIENT_SECRET", ""), ex.get("workspaces", []))


def q(value: Any) -> str:
    """Escapa literal de string SQL."""
    return str(value).replace("\\", "\\\\").replace("'", "\\'")
