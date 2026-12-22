"""
Adaptador GCP (primeiro piloto). Preços padrão de VM são valores de referência sob demanda
da lista pública do Compute Engine e servem só até o cliente carregar a própria tabela
preco_vm (fatura GCP, com descontos de uso contínuo). A estimativa mostra a origem do preço.
"""

from __future__ import annotations

import re
from typing import Any

from .base import AdaptadorCloud

# US$/h sob demanda, us-east4/us-central1, ordem de grandeza (referência pública).
_VCPU_H = {"n2": 0.0316, "n2d": 0.0275, "e2": 0.0219, "c2": 0.0339, "n1": 0.0316, "c3": 0.0340, "n4": 0.0300}
_GB_H = {"n2": 0.0042, "n2d": 0.0037, "e2": 0.0029, "c2": 0.0045, "n1": 0.0042, "c3": 0.0046, "n4": 0.0040}
_GB_POR_VCPU = {"standard": 4, "highmem": 8, "highcpu": 1}
_FATOR_REGIAO = {"southamerica-east1": 1.38, "us-east4": 1.12, "us-central1": 1.0}

_NT = re.compile(r"^(?P<fam>[a-z]\d+[a-z]?)-(?P<classe>standard|highmem|highcpu)-(?P<vcpu>\d+)(?P<ssd>-lssd)?$")


class AdaptadorGCP(AdaptadorCloud):
    cloud = "gcp"
    nome = "Google Cloud"

    def classifica_sku(self, sku_name: str, billing_origin_product: str | None = None) -> str:
        # Em GCP os SKUs seguem PREMIUM_<PRODUTO>[_SERVERLESS]_COMPUTE[_<REGIAO>]; o genérico basta,
        # com a ressalva de Jobs Light (classic) que também é job compute.
        s = (sku_name or "").upper()
        if "JOBS_LIGHT" in s:
            return "jobs"
        return super().classifica_sku(sku_name, billing_origin_product)

    def atributos_no(self, node_type: str) -> dict[str, Any]:
        m = _NT.match((node_type or "").lower())
        if not m:
            return {"familia": None, "vcpus": None, "memoria_gb": None, "ssd_local": None}
        vcpu = int(m["vcpu"])
        fam = m["fam"]
        return {"familia": fam, "vcpus": vcpu, "memoria_gb": vcpu * _GB_POR_VCPU[m["classe"]],
                # Databricks em GCP: tipos -lssd e a família n2d/c3 com SSD local habilitam o disk cache.
                "ssd_local": bool(m["ssd"])}

    def _preco_vm_padrao(self, node_type: str, regiao: str) -> float | None:
        a = self.atributos_no(node_type)
        if not a["familia"] or a["familia"] not in _VCPU_H:
            return None
        h = a["vcpus"] * _VCPU_H[a["familia"]] + a["memoria_gb"] * _GB_H[a["familia"]]
        return round(h * _FATOR_REGIAO.get(regiao, 1.1), 4)

    def usa_spot(self, cluster: dict[str, Any]) -> bool:
        g = cluster.get("gcp_attributes") or {}
        return bool(g.get("use_preemptible_executors")) or "PREEMPTIBLE" in str(g.get("availability", "")).upper()

    def links_console(self) -> dict[str, str]:
        return {"billing": "https://console.cloud.google.com/billing",
                "compute": "https://console.cloud.google.com/compute/instances"}

    def texto(self, chave: str, idioma: str) -> str:
        t = {
            "spot": {"pt-BR": "Use executores preemptible (`gcp_attributes.availability = PREEMPTIBLE_WITH_FALLBACK_GCP`).",
                     "en": "Use preemptible executors (`gcp_attributes.availability = PREEMPTIBLE_WITH_FALLBACK_GCP`)."},
            "vm": {"pt-BR": "No GCP, a VM do compute classic é cobrada na fatura do Google Cloud, fora do billing da Databricks.",
                   "en": "On GCP, classic compute VMs are billed on the Google Cloud invoice, outside Databricks billing."},
        }
        return t.get(chave, {}).get(idioma, "")
