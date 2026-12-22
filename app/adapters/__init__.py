"""Escolha do adaptador pela configuração `cloud`. AWS e Azure usam o genérico no MVP."""

from __future__ import annotations

from typing import Any

from .base import AdaptadorCloud, tipo_spot_generico
from .gcp import AdaptadorGCP


class AdaptadorGenerico(AdaptadorCloud):
    cloud = "generic"
    nome = "Genérico"

    def atributos_no(self, node_type: str) -> dict[str, Any]:
        return {"familia": None, "vcpus": None, "memoria_gb": None, "ssd_local": None}

    def usa_spot(self, cluster: dict[str, Any]) -> bool:
        return tipo_spot_generico(cluster)


def para(cloud: str, preco_vm: dict[str, float] | None = None) -> AdaptadorCloud:
    if (cloud or "").lower() == "gcp":
        return AdaptadorGCP(preco_vm)
    a = AdaptadorGenerico(preco_vm)
    a.cloud = (cloud or "generic").lower()
    if a.cloud == "aws":
        a.FATOR_PHOTON = {"jobs": 2.9, "all-purpose": 2.0}
        # Referência pública on-demand (EC2, us-east-1) só para os tipos mais comuns; a tabela
        # preco_vm carregada da fatura do cliente tem precedência.
        a._preco_vm = {**PRECO_VM_AWS_REF, **a._preco_vm}
    return a


PRECO_VM_AWS_REF = {"m5d.large": 0.113, "m5d.xlarge": 0.226, "m5d.2xlarge": 0.452, "r5d.xlarge": 0.288,
                    "r5d.2xlarge": 0.576, "i3.xlarge": 0.312, "i3.2xlarge": 0.624, "m6id.xlarge": 0.237}


def cloud_do_host(host: str) -> str:
    h = (host or "").lower()
    if "gcp.databricks.com" in h:
        return "gcp"
    if "azuredatabricks.net" in h:
        return "azure"
    return "aws" if "cloud.databricks.com" in h else "generic"


__all__ = ["AdaptadorCloud", "AdaptadorGCP", "AdaptadorGenerico", "cloud_do_host", "para"]
