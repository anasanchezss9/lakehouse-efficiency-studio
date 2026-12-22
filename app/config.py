"""
Configuração da instalação.

O app lê app/les_config.yaml (gravado pelo install/prereqs.py a partir de
config/lakehouse-efficiency-studio.yaml). Rodando localmente sem esse arquivo, cai para
o arquivo de configuração do repositório. Nada de cliente fica no código: tudo vem daqui.
"""

from __future__ import annotations

import copy
import os
import re
from functools import lru_cache
from typing import Any

import yaml

APP_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_CONFIG = os.path.join(APP_DIR, "..", "config", "lakehouse-efficiency-studio.yaml")
APP_CONFIG = os.path.join(APP_DIR, "les_config.yaml")
THRESHOLDS = os.path.join(APP_DIR, "rules", "thresholds.yaml")

ACOES_BAIXO_RISCO = (
    "definir_auto_termination", "auto_stop_warehouse", "aplicar_tag",
    "quarentena_tabela", "predictive_optimization", "pausar_job", "min_clusters_warehouse",
)
ACOES_RISCO_MEDIO = ("migrar_job_compute", "ligar_photon", "modo_performance_standard", "ajustar_agendamento")
FONTES = ("sintetico", "real", "misto")
# Propósito do workspace (C39). "automatico" na tela Admin volta para o inferido.
PROPOSITOS = ("producao", "desenvolvimento", "sandbox", "bi", "ia_apps", "misto")
_RX_PROPOSITO = re.compile(r"^propositos\.(\d{1,20})$")

DEFAULTS: dict[str, Any] = {
    "modo": "producao",
    "fonte_dados": "real",
    "schema_fontes_real": "",
    "organizacao": {"nome": "", "nome_real": "", "logo": ""},
    "cloud": "gcp",
    "regiao": "",
    "idioma_padrao": "pt-BR",
    "fuso_horario": "UTC",              # horários de acesso (C45) e agendamentos sugeridos
    "tema": "neutro",
    "moeda": "USD",
    "cambio": 1.0,
    "desconto": 0.0,
    "tag_chargeback": {"chave": "area", "valores": []},
    "orquestrador_externo": {"nome": "", "regex_run_name": r"(#.*|(__|_|-)?\d{4}-?\d{2}-?\d{2}.*)$"},
    "fontes_streaming": [],
    # Padrões de nome da instalação (regex Java/Python). Vazio desliga o recorte correspondente.
    "padroes": {
        "regex_sandbox": "",            # catálogos de exploração/sandbox (C09)
        "regex_safra": r"(?i)(^|_)(19|20)\d{2}[_-]?(0[1-9]|1[0-2])([_-]?(0[1-9]|[12]\d|3[01]))?($|_)",
        "regex_camada_ingestao": r"(?i)(^|[._])(raw|bronze)",
        "regex_camada_silver": r"(?i)(^|[._])(silver|prata|trusted|stg)",   # camadas no diagrama de linhagem (C45)
        "regex_camada_gold": r"(?i)(^|[._])(gold|ouro|refined|curated|mart)",
        "regex_rede_privada": "",       # jobs que precisam de rede privada sem conectividade serverless (C34)
        "tag_rede_privada": "",
        "ncc_serverless": False,        # serverless já alcança a rede interna (NCC com Private Link/PSC): rede não bloqueia
        "regex_policy_jobs": "",        # policies de autoatendimento de workflows (C02)
        # Propósito do workspace pelo nome (C39); o mix de gasto decide quando nenhum casa.
        "regex_workspace_producao": r"(?i)(^|[-_.])(prd|prod|producao|production)([-_.]|$)",
        "regex_workspace_desenvolvimento": r"(?i)(^|[-_.])(dev|desenv|hml|homolog|qa|test|teste|stg|staging)([-_.]|$)",
        "regex_workspace_sandbox": r"(?i)(sandbox|explora|playground|lab|poc)",
    },
    "propositos": {},                   # workspace_id -> propósito confirmado pelo admin (C39); sem entrada, vale o inferido
    "orcamentos": {},                   # área (valor da tag de chargeback) -> orçamento mensal na moeda da instalação (C36)
    "grupos": {"usuarios": "les-usuarios", "aprovadores": "les-aprovadores", "admins": "les-admins"},
    "executor": {"nome": "sp-les-executor", "client_id": "", "secret_scope": "", "secret_key": "", "workspaces": []},
    "modo_automatico": {"global": "desligado", "por_acao": {a: "desligado" for a in ACOES_BAIXO_RISCO + ACOES_RISCO_MEDIO}},
    "aprovacao": {"aprovacao_obrigatoria_riscos": ["medio", "alto"], "duas_pessoas_riscos": ["medio", "alto"],
                  "exigir_numero_mudanca": False},
    "periodo_padrao_dias": 30,
    "checks_desligados": {},            # origem (sintetico | real) -> checks que não rodam (ex.: os que varrem o metastore)
    "app_nome": "lakehouse-efficiency-studio",  # nome do Databricks App (o mesmo de --var app_name no bundle)
    "mlflow_experimento_id": "",        # experimento dos traces de IA (gravado pelo install/prereqs.py); vazio desliga
    # Views de fontes em produção com filtro por current_user() (só o instalador e o SP do app leem linhas). Para
    # quando o catálogo do app herda grants amplos e não há catálogo dedicado; o recomendado continua o dedicado.
    "restringir_fontes": False,
    "jobs_app": [],                     # jobs do bundle do app, por nome (custo do app); vazio em demo: o de regeneração
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


_IDENT = re.compile(r"^[A-Za-z0-9_\-]+$")


def validate(cfg: dict) -> dict:
    if cfg["modo"] not in ("producao", "demo"):
        raise ValueError("modo deve ser 'producao' ou 'demo'")
    if cfg["modo"] == "producao":
        cfg["fonte_dados"] = "real"
    if cfg["fonte_dados"] not in FONTES:
        raise ValueError(f"fonte_dados deve ser um de {FONTES}")
    if cfg["modo"] == "demo" and cfg["fonte_dados"] != "sintetico" and not _IDENT.match(str(cfg.get("schema_fontes_real", ""))):
        raise ValueError("schema_fontes_real é obrigatório para fonte real ou mista em modo demo")
    for k in ("catalogo_app", "schema_app", "schema_controle", "schema_fontes"):
        if not _IDENT.match(str(cfg.get(k, ""))):
            raise ValueError(f"{k} inválido: {cfg.get(k)!r}")
    if not 0 <= float(cfg["desconto"]) < 1:
        raise ValueError("desconto deve estar entre 0 e 1")
    if float(cfg["cambio"]) <= 0:
        raise ValueError("cambio deve ser positivo")
    if cfg["idioma_padrao"] not in ("pt-BR", "en"):
        raise ValueError("idioma_padrao deve ser pt-BR ou en")
    if not re.match(r"^[A-Za-z][A-Za-z0-9_+\-/]{0,40}$", str(cfg.get("fuso_horario") or "")):
        raise ValueError("fuso_horario inválido (use um nome IANA, ex.: America/Sao_Paulo, ou UTC)")
    if not _IDENT.match(cfg["tag_chargeback"]["chave"]):
        raise ValueError("tag_chargeback.chave inválida")
    re.compile(cfg["orquestrador_externo"]["regex_run_name"])
    for k, v in cfg["padroes"].items():
        if k.startswith("regex_") and v:
            re.compile(v)
    if cfg["padroes"].get("tag_rede_privada") and not _IDENT.match(cfg["padroes"]["tag_rede_privada"]):
        raise ValueError("padroes.tag_rede_privada inválida")
    for area, v in (cfg.get("orcamentos") or {}).items():
        if not isinstance(v, (int, float)) or v < 0:
            raise ValueError(f"orcamentos.{area} deve ser um número >= 0")
    return cfg


def load(path: str | None = None) -> dict:
    path = path or os.getenv("LES_CONFIG") or (APP_CONFIG if os.path.exists(APP_CONFIG) else REPO_CONFIG)
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    cfg = _merge(DEFAULTS, raw)
    # Variáveis de ambiente do app.yaml têm precedência (ex.: warehouse do recurso do app).
    if os.getenv("DATABRICKS_WAREHOUSE_ID"):
        cfg["warehouse_id"] = os.environ["DATABRICKS_WAREHOUSE_ID"]
    if os.getenv("LES_EXECUTOR_CLIENT_ID"):
        cfg["executor"]["client_id"] = os.environ["LES_EXECUTOR_CLIENT_ID"]
    return validate(cfg)


@lru_cache(maxsize=1)
def get() -> dict:
    return load()


@lru_cache(maxsize=1)
def thresholds() -> dict:
    with open(THRESHOLDS, encoding="utf-8") as f:
        return yaml.safe_load(f)


def thresholds_com(cfg: dict) -> dict:
    """Limiares padrão com os valores da instalação (`limiares` na configuração) por cima."""
    return _merge(thresholds(), cfg.get("limiares") or {})


def auto_enabled(cfg: dict, acao: str) -> bool:
    ma = cfg["modo_automatico"]
    return ma.get("global") == "ligado" and ma.get("por_acao", {}).get(acao) == "ligado"


def fq(cfg: dict, schema_key: str, table: str) -> str:
    return f"`{cfg['catalogo_app']}`.`{cfg[schema_key]}`.`{table}`"


def public_view(cfg: dict) -> dict:
    """Configuração segura para a interface (sem segredos)."""
    ex = cfg["executor"]
    return {
        "modo": cfg["modo"], "preset_demo": cfg.get("preset_demo"),
        "organizacao": cfg["organizacao"], "cloud": cfg["cloud"], "regiao": cfg["regiao"],
        "idioma_padrao": cfg["idioma_padrao"], "fuso_horario": cfg["fuso_horario"], "tema": cfg["tema"], "moeda": cfg["moeda"],
        "cambio": cfg["cambio"], "desconto": cfg["desconto"], "tag_chargeback": cfg["tag_chargeback"],
        "orquestrador_externo": cfg["orquestrador_externo"]["nome"],
        "grupos": cfg["grupos"], "workspace_hub": cfg.get("workspace_hub", ""),
        "warehouse_id": cfg.get("warehouse_id", ""), "llm_endpoint": cfg.get("llm_endpoint", ""),
        "schema_app": f"{cfg['catalogo_app']}.{cfg['schema_app']}",
        "schema_fontes": f"{cfg['catalogo_app']}.{cfg['schema_fontes']}",
        "fonte_dados": cfg["fonte_dados"],
        "fontes_disponiveis": list(FONTES) if cfg["modo"] == "demo" and cfg.get("schema_fontes_real") else [cfg["fonte_dados"]],
        "executor": {"nome": ex.get("nome"), "configurado": bool(ex.get("client_id")),
                     "workspaces": ex.get("workspaces", [])},
        "modo_automatico": cfg["modo_automatico"], "aprovacao": cfg["aprovacao"],
        "periodo_padrao_dias": cfg["periodo_padrao_dias"],
    }


# --------------------------------------------------------------------------- ajustes do admin
# Chaves que o admin pode mudar em tempo de execução (tela Admin), gravadas em controle.configuracao
# com quem mudou, quando e por quê. Não entram aqui: modo (demo/produção), identidades, catálogos e
# a trava les_demo=true, que só mudam na instalação ou no código.
_LIGA = ("ligado", "desligado")
_RISCOS = ("baixo", "medio", "alto")


def editaveis(cfg: dict, th: dict, workspaces: list[str] | None = None) -> dict[str, dict]:
    out: dict[str, dict] = {"modo_automatico.global": {"tipo": "opcao", "opcoes": _LIGA}}
    # Propósito por workspace (C39): os conhecidos pela interface e os já confirmados.
    for ws in sorted(set(workspaces or []) | {str(k) for k in (cfg.get("propositos") or {})}):
        out[f"propositos.{ws}"] = {"tipo": "opcao", "opcoes": ("automatico",) + PROPOSITOS}
    for a in cfg["modo_automatico"].get("por_acao", {}):
        out[f"modo_automatico.por_acao.{a}"] = {"tipo": "opcao", "opcoes": _LIGA}
    out["aprovacao.aprovacao_obrigatoria_riscos"] = {"tipo": "lista", "opcoes": _RISCOS}
    out["aprovacao.duas_pessoas_riscos"] = {"tipo": "lista", "opcoes": _RISCOS}
    out["aprovacao.exigir_numero_mudanca"] = {"tipo": "bool"}
    out["padroes.ncc_serverless"] = {"tipo": "bool"}
    out["cambio"] = {"tipo": "numero", "min": 0.01, "max": 1000}
    out["desconto"] = {"tipo": "numero", "min": 0, "max": 0.9}
    # Orçamento mensal por área (C36), na moeda da instalação: as áreas da tag de chargeback e as já configuradas.
    for area in sorted(set(cfg["tag_chargeback"].get("valores") or []) | set(cfg.get("orcamentos") or {})):
        if _IDENT.match(str(area)):
            out[f"orcamentos.{area}"] = {"tipo": "numero", "min": 0, "max": 1e10}
    for check, params in th.items():
        for k, v in (params or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[f"limiares.{check}.{k}"] = {"tipo": "numero", "min": 0, "max": max(abs(float(v)) * 100, 1000)}
    return out


def _get_path(raiz: dict, partes: list[str]) -> Any:
    for p in partes:
        raiz = raiz[p]
    return raiz


def valor_atual(cfg: dict, th: dict, chave: str) -> Any:
    partes = chave.split(".")
    if partes[0] == "orcamentos":
        return (cfg.get("orcamentos") or {}).get(partes[1], 0)
    if partes[0] == "propositos":
        return (cfg.get("propositos") or {}).get(partes[1], "automatico")
    return _get_path(th, partes[1:]) if partes[0] == "limiares" else _get_path(cfg, partes)


def validar(cfg: dict, th: dict, chave: str, valor: Any) -> Any:
    m = _RX_PROPOSITO.match(chave)
    spec = editaveis(cfg, th, [m.group(1)] if m else None).get(chave)
    if not spec:
        raise ValueError(f"Chave não editável: {chave}")
    t = spec["tipo"]
    if t == "opcao":
        if valor not in spec["opcoes"]:
            raise ValueError(f"{chave}: use {', '.join(spec['opcoes'])}")
        return valor
    if t == "lista":
        if not isinstance(valor, list) or any(v not in spec["opcoes"] for v in valor):
            raise ValueError(f"{chave}: lista com {', '.join(spec['opcoes'])}")
        # Risco alto nunca sai da aprovação obrigatória nem da regra de duas pessoas; risco médio
        # nunca sai da aprovação obrigatória (pode sair só da regra de duas pessoas).
        if "alto" not in valor:
            raise ValueError("Risco alto continua exigindo aprovação e duas pessoas.")
        if chave.endswith("aprovacao_obrigatoria_riscos") and "medio" not in valor:
            raise ValueError("Risco médio continua exigindo aprovação.")
        return [r for r in _RISCOS if r in valor]
    if t == "bool":
        if not isinstance(valor, bool):
            raise ValueError(f"{chave}: true ou false")
        return valor
    try:
        n = float(valor)
    except (TypeError, ValueError):
        raise ValueError(f"{chave}: número") from None
    if not spec["min"] <= n <= spec["max"]:
        raise ValueError(f"{chave}: entre {spec['min']} e {spec['max']}")
    atual = valor_atual(cfg, th, chave)
    return int(n) if isinstance(atual, int) and n.is_integer() else n


def aplicar_ajuste(cfg: dict, th: dict, chave: str, valor: Any) -> None:
    partes = chave.split(".")
    if partes[0] == "orcamentos":
        cfg.setdefault("orcamentos", {})[partes[1]] = valor
        return
    if partes[0] == "propositos":
        props = cfg.setdefault("propositos", {})
        if valor == "automatico":
            props.pop(partes[1], None)
        else:
            props[partes[1]] = valor
        return
    raiz, partes = (th, partes[1:]) if partes[0] == "limiares" else (cfg, partes)
    _get_path(raiz, partes[:-1])[partes[-1]] = valor


def org_nome(cfg: dict, origem: str, lang: str = "pt-BR") -> str:
    """Nome da organização para textos de um achado. Em demo, `organizacao.nome` é a empresa
    fictícia dos dados sintéticos; achados reais usam `organizacao.nome_real`."""
    o = cfg["organizacao"]
    nome = o.get("nome_real") if cfg["modo"] == "demo" and origem == "real" else o.get("nome")
    return nome or ("sua empresa" if lang == "pt-BR" else "your company")
