"""
Pessoa e papéis (design, seções 4.2 e 4.5). Os headers de identidade só são confiáveis
dentro do Databricks Apps. Os grupos vêm do SCIM Me com o token de identidade da pessoa;
os papéis são decididos aqui, no servidor, a cada requisição (a interface só esconde botões).
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from dataclasses import dataclass, field

import requests

from core import USER_AGENT, DatabricksError, hub_host, in_databricks_app

_cache: dict[str, tuple[float, list[str]]] = {}
_lock = threading.Lock()


@dataclass
class Pessoa:
    email: str
    id: str = ""
    grupos: list[str] = field(default_factory=list)
    papeis: set[str] = field(default_factory=set)
    origem: str = ""

    def as_dict(self) -> dict:
        return {"email": self.email, "id": self.id}

    def public(self) -> dict:
        return {"email": self.email, "papeis": sorted(self.papeis), "origem_grupos": self.origem}


def _papeis(grupos: list[str], cfg: dict) -> set[str]:
    g = cfg["grupos"]
    p: set[str] = set()
    if g["usuarios"] in grupos:
        p.add("usuario")
    if g["aprovadores"] in grupos:
        p |= {"usuario", "aprovador"}
    if g["admins"] in grupos:
        p |= {"usuario", "aprovador", "admin"}
    return p


def _grupos_me(token: str) -> list[str]:
    key = hashlib.sha256(token.encode()).hexdigest()
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
    r = requests.get(f"{hub_host()}/api/2.0/preview/scim/v2/Me", headers={"Authorization": f"Bearer {token}",
                                                                        "User-Agent": USER_AGENT}, timeout=20)
    if r.status_code >= 400:
        raise DatabricksError(r.status_code, f"SCIM Me: {r.text[:200]}")
    grupos = [g.get("display", "") for g in r.json().get("groups", [])]
    with _lock:
        _cache[key] = (time.time() + 300, grupos)
    return grupos


def _grupos_por_email(reader, email: str) -> list[str]:
    out = reader.api("GET", "/api/2.0/preview/scim/v2/Users",
                     params={"filter": f'userName eq "{email}"', "attributes": "groups"})
    res = out.get("Resources") or []
    return [g.get("display", "") for g in (res[0].get("groups", []) if res else [])]


def resolve(headers, cfg: dict, reader) -> Pessoa:
    if not in_databricks_app():
        email = os.getenv("LOCAL_DEV_EMAIL", "dev@local")
        grupos = [g.strip() for g in os.getenv("LOCAL_DEV_GROUPS", ",".join(cfg["grupos"].values())).split(",") if g.strip()]
        return Pessoa(email=email, id="local", grupos=grupos, papeis=_papeis(grupos, cfg), origem="local")
    email = headers.get("X-Forwarded-Email", "")
    uid = headers.get("X-Forwarded-User", "")
    token = headers.get("X-Forwarded-Access-Token", "")
    grupos: list[str] = []
    origem = ""
    if token:
        try:
            grupos, origem = _grupos_me(token), "scim_me"
        except (DatabricksError, requests.RequestException):
            grupos = []
    if not origem and email:
        try:
            grupos, origem = _grupos_por_email(reader, email), "scim_users_sp"
        except DatabricksError:
            origem = "indisponivel"
    return Pessoa(email=email, id=uid, grupos=grupos, papeis=_papeis(grupos, cfg), origem=origem)
