"""
Interface AdaptadorCloud (design, seção 5B). Concentra o que depende da cloud: classificação
de SKU, preço de VM por tipo de nó, atributos do nó, spot/preemptible, links e trechos de
texto dos guias. As regras chamam só esta interface.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Any

TIPOS_SKU = ("all-purpose", "jobs", "sql", "pipelines", "serverless", "outros")


class AdaptadorCloud(ABC):
    cloud: str = "generic"
    nome: str = "Genérico"

    def __init__(self, preco_vm_tabela: dict[str, float] | None = None):
        # Tabela US$/h carregada pelo cliente (CSV). Sobrepõe os padrões do adaptador.
        self._preco_vm = {k.lower(): float(v) for k, v in (preco_vm_tabela or {}).items()}

    # ---- SKU ---------------------------------------------------------------
    def classifica_sku(self, sku_name: str, billing_origin_product: str | None = None) -> str:
        s = (sku_name or "").upper()
        origem = (billing_origin_product or "").upper()
        # Databricks Apps fatura no SKU ALL_PURPOSE_SERVERLESS: pelo produto de origem, não conta como all-purpose.
        if origem == "APPS":
            return "apps"
        if "SERVERLESS" in s and "JOBS" not in s and "SQL" not in s and "DLT" not in s:
            return "serverless"
        if "ALL_PURPOSE" in s:
            return "all-purpose"
        if "DLT" in s or (billing_origin_product or "").upper() in ("DLT", "LAKEFLOW_PIPELINES"):
            return "pipelines"
        if "JOBS" in s:
            return "jobs"
        if "SQL" in s:
            return "sql"
        return "outros"

    # Multiplicador de DBU/h com Photon sobre o mesmo tipo de nó (página pública de preços de Jobs:
    # AWS Jobs 2,9x; Azure e GCP Jobs 2,5x; All-Purpose 2x). É consumo de DBU, não preço por DBU.
    FATOR_PHOTON = {"jobs": 2.5, "all-purpose": 2.0}

    def fator_dbu_photon(self, tipo: str = "jobs") -> float:
        return self.FATOR_PHOTON.get(tipo, 2.5)

    def is_serverless_sku(self, sku_name: str) -> bool:
        return "SERVERLESS" in (sku_name or "").upper()

    # ---- VM ------------------------------------------------------------------
    def preco_vm(self, node_type: str, regiao: str = "") -> float | None:
        """US$/hora da VM; None quando não há preço (o check mostra só DBU, com aviso)."""
        nt = (node_type or "").lower()
        if nt in self._preco_vm:
            return self._preco_vm[nt]
        return self._preco_vm_padrao(nt, regiao)

    def _preco_vm_padrao(self, node_type: str, regiao: str) -> float | None:
        return None

    @abstractmethod
    def atributos_no(self, node_type: str) -> dict[str, Any]:
        ...

    @abstractmethod
    def usa_spot(self, cluster: dict[str, Any]) -> bool:
        ...

    # Workers spot/preemptible com fallback para on-demand (driver on-demand), por cloud. A cloud sai do valor
    # de availability do cluster (o sufixo _AZURE/_GCP), não da instalação: o demo mistura sintético GCP e real AWS.
    # GCP não foi exercitado em conta real (validado=False): conferir no piloto.
    SPOT = {
        "aws": {"campo": "aws_attributes", "availability": "SPOT_WITH_FALLBACK", "first_on_demand": 1, "validado": True},
        "azure": {"campo": "azure_attributes", "availability": "SPOT_WITH_FALLBACK_AZURE", "first_on_demand": 1, "validado": True},
        "gcp": {"campo": "gcp_attributes", "availability": "PREEMPTIBLE_WITH_FALLBACK_GCP", "first_on_demand": 1, "validado": False},
    }

    def spot_sugerido(self, availability: str | None = None) -> dict[str, Any]:
        a = (availability or "").upper()
        cloud = "gcp" if a.endswith("_GCP") else "azure" if a.endswith("_AZURE") else "aws" if a else self.cloud
        return {"cloud": cloud, **self.SPOT.get(cloud, self.SPOT["aws"])}

    # ---- links e textos ----------------------------------------------------
    def link_objeto(self, workspace_url: str, tipo: str, objeto_id: str) -> str:
        base = (workspace_url or "").rstrip("/")
        if not base or not objeto_id:
            return ""
        caminhos = {"cluster": f"/compute/clusters/{objeto_id}", "job": f"/jobs/{objeto_id}",
                    "pipeline": f"/pipelines/{objeto_id}", "warehouse": f"/sql/warehouses/{objeto_id}"}
        if tipo == "tabela":
            return f"{base}/explore/data/" + "/".join(objeto_id.split("."))
        return base + caminhos[tipo] if tipo in caminhos else ""

    def links_console(self) -> dict[str, str]:
        return {}

    def texto(self, chave: str, idioma: str) -> str:
        return ""


def tipo_spot_generico(cluster: dict[str, Any]) -> bool:
    attrs = {k: v for k, v in cluster.items() if k.endswith("_attributes") and isinstance(v, dict)}
    return any(re.search(r"SPOT|PREEMPTIBLE", str(v.get("availability", "")), re.I) for v in attrs.values())
