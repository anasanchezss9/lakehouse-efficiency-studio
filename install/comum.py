"""Utilitários dos scripts de instalação (rodam na máquina do instalador, com o profile da CLI)."""

from __future__ import annotations

import os
import sys
import time
from typing import Any

import yaml
from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import StatementState

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

CONFIG = os.path.join(ROOT, "config", "lakehouse-efficiency-studio.yaml")
APP_CONFIG = os.path.join(ROOT, "app", "les_config.yaml")
# Arquivo de configuração em uso (--config); é dele que sai o app/les_config.yaml.
ATIVO = {"config": CONFIG}


def load_cfg(path: str | None = None) -> dict:
    import config as config_mod  # noqa: E402 (módulo do app)
    ATIVO["config"] = os.path.abspath(path) if path else CONFIG
    return config_mod.load(ATIVO["config"])


def client(profile: str | None) -> WorkspaceClient:
    return WorkspaceClient(profile=profile) if profile else WorkspaceClient()


class Sql:
    def __init__(self, w: WorkspaceClient, warehouse_id: str):
        self.w, self.wh = w, warehouse_id

    def __call__(self, statement: str) -> list[dict[str, Any]]:
        r = self.w.statement_execution.execute_statement(statement=statement, warehouse_id=self.wh, wait_timeout="50s")
        while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
            time.sleep(2)
            r = self.w.statement_execution.get_statement(r.statement_id)
        if r.status.state != StatementState.SUCCEEDED:
            msg = r.status.error.message if r.status.error else str(r.status.state)
            raise RuntimeError(f"{msg}\n--- SQL ---\n{statement[:600]}")
        cols = [c.name for c in r.manifest.schema.columns] if r.manifest and r.manifest.schema else []
        rows = (r.result.data_array if r.result else None) or []
        return [dict(zip(cols, x)) for x in rows]

    def try_(self, statement: str) -> tuple[bool, str]:
        try:
            self(statement)
            return True, ""
        except RuntimeError as e:
            return False, str(e).split("\n")[0][:300]


def write_app_config(cfg: dict, **over: Any) -> None:
    """Grava app/les_config.yaml a partir do arquivo de configuração em uso, com `over` (chaves com ponto) por cima.
    O arquivo do instalador também recebe `over` (IDs gerados na instalação, que não são segredo)."""
    with open(ATIVO["config"], encoding="utf-8") as f:
        texto = f.read()
    raw = yaml.safe_load(texto)
    for k, v in over.items():
        cur = raw
        parts = k.split(".")
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = v
    with open(APP_CONFIG, "w", encoding="utf-8") as f:
        f.write(f"# Gerado pelo install/prereqs.py a partir de {os.path.relpath(ATIVO['config'], ROOT)}. Não edite à mão.\n")
        yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
    for k, v in over.items():
        if "." not in k:
            gravar_chave(k, v)


def gravar_chave(chave: str, valor: Any) -> None:
    """Grava (ou troca) uma chave de primeiro nível no arquivo de configuração em uso, preservando os comentários."""
    import re
    with open(ATIVO["config"], encoding="utf-8") as f:
        texto = f.read()
    linha = f'{chave}: "{valor}"'
    rx = re.compile(rf"^{re.escape(chave)}:.*$", re.M)
    texto = rx.sub(linha, texto, count=1) if rx.search(texto) else texto.rstrip("\n") + f"\n{linha}\n"
    with open(ATIVO["config"], "w", encoding="utf-8") as f:
        f.write(texto)


def ok(msg: str) -> None:
    print(f"  [ok] {msg}")


def warn(msg: str) -> None:
    print(f"  [!!] {msg}")


def info(msg: str) -> None:
    print(f"  ...  {msg}")
