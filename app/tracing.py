"""
MLflow Tracing das chamadas de IA. Opcional: só liga com o pacote mlflow-skinny instalado e o
experimento definido (mlflow_experimento_id na configuração, gravado pelo install/prereqs.py, ou
LES_MLFLOW_EXPERIMENT_ID no ambiente); sem isso, os decoradores não fazem nada e o app segue igual.
Os traces guardam o prompt (metadados do achado, nunca dados de negócio) e a resposta.
"""

from __future__ import annotations

import os
from typing import Any, Callable


def _experimento() -> str:
    if os.getenv("LES_MLFLOW_EXPERIMENT_ID"):
        return os.environ["LES_MLFLOW_EXPERIMENT_ID"]
    if not os.getenv("DATABRICKS_APP_NAME"):   # rodando local (desenvolvimento, testes): só com a variável
        return ""
    try:
        import config
        return str(config.get().get("mlflow_experimento_id") or "")
    except Exception:  # noqa: BLE001 - sem configuração legível, tracing desligado
        return ""


ESTADO: dict[str, Any] = {"ativo": False, "experimento": _experimento(), "erro": ""}

try:
    import mlflow  # type: ignore
except Exception as e:  # noqa: BLE001 - pacote ausente ou incompatível: tracing desligado
    mlflow = None
    ESTADO["erro"] = f"mlflow indisponível: {type(e).__name__}: {e}"[:300]

if mlflow is not None and ESTADO["experimento"]:
    try:
        mlflow.set_tracking_uri("databricks")
        mlflow.set_experiment(experiment_id=ESTADO["experimento"])
        ESTADO["ativo"] = True
    except Exception as e:  # noqa: BLE001
        ESTADO["erro"] = str(e)[:300]
elif mlflow is not None:
    ESTADO["erro"] = "experimento do MLflow não definido (mlflow_experimento_id)"


def trace(nome: str, tipo: str = "CHAIN") -> Callable:
    def deco(fn: Callable) -> Callable:
        if not ESTADO["ativo"]:
            return fn
        return mlflow.trace(name=nome, span_type=tipo)(fn)
    return deco


def marcar(**tags: str) -> None:
    if ESTADO["ativo"]:
        try:
            mlflow.update_current_trace(tags={k: str(v) for k, v in tags.items()})
        except Exception:  # noqa: BLE001 - tracing nunca derruba a chamada
            pass
