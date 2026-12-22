"""
Modo "Passo a passo" (design, seção 8.5). O guia sai de um template versionado por tipo de
ação ou recomendação (guides/<idioma>/<nome>.md.j2), preenchido com os dados do achado.
O LLM só escreve os trechos em texto; os comandos vêm do template e passam pela mesma lista
de comandos permitidos do motor, embora nunca sejam executados pelo app.
"""

from __future__ import annotations

import config as config_mod

import datetime as dt
import os
import re

from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateNotFound

GUIDES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guides")
VERSAO_TEMPLATES = "1"

# Comandos SQL que um guia pode sugerir (herdado da ideia do ALLOWED do Ontology Workbench).
ALLOWED_SQL = [
    re.compile(r"^SELECT\s", re.I),
    re.compile(r"^WITH\s", re.I),
    re.compile(r"^COMMENT\s+ON\s+TABLE\s", re.I),
    re.compile(r"^ALTER\s+TABLE\s+\S+\s+(SET|UNSET)\s+TAGS\s", re.I),
    re.compile(r"^ALTER\s+SCHEMA\s+\S+\s+(ENABLE|DISABLE|INHERIT)\s+PREDICTIVE\s+OPTIMIZATION", re.I),
    re.compile(r"^DESCRIBE\s+(HISTORY|DETAIL)\s", re.I),
    re.compile(r"^ALTER\s+TABLE\s+\S+\s+(SET|UNSET)\s+MANAGED$", re.I),
    re.compile(r"^ALTER\s+TABLE\s+\S+\s+CLUSTER\s+BY\s+(AUTO|\([\w\s,`<>]+\))$", re.I),
    re.compile(r"^OPTIMIZE\s+\S+(\s+FULL)?$", re.I),
]
FORBIDDEN = re.compile(r"(?i)\b(DROP|DELETE|TRUNCATE|GRANT|REVOKE|VACUUM)\b")

_envs = {lang: Environment(loader=FileSystemLoader([os.path.join(GUIDES_DIR, lang)]), undefined=StrictUndefined,
                           autoescape=False, trim_blocks=True, lstrip_blocks=True) for lang in ("pt-BR", "en")}


def sql_blocks(md: str) -> list[str]:
    stmts = []
    for block in re.findall(r"```sql\n(.*?)```", md, re.S):
        body = "\n".join(line for line in block.splitlines() if not line.strip().startswith("--"))
        stmts.extend(s.strip() for s in body.split(";") if s.strip())
    return stmts


def validate_commands(md: str) -> list[str]:
    erros = []
    for s in sql_blocks(md):
        one = re.sub(r"\s+", " ", s)
        if FORBIDDEN.search(one) or not any(p.match(one) for p in ALLOWED_SQL):
            erros.append(one[:160])
    return erros


class _Campos(dict):
    """Campos opcionais do achado: o que não existir aparece como "—" em vez de quebrar o guia."""

    def __missing__(self, k):
        return "—"


def template_name(f: dict) -> str:
    return f.get("recomendacao") or (f.get("acao") or {}).get("tipo") or "generico"


def render(f: dict, lang: str, cfg: dict, ia: dict | None = None) -> dict:
    env = _envs[lang]
    nome = template_name(f)
    try:
        tpl = env.get_template(f"{nome}.md.j2")
    except TemplateNotFound:
        nome = "generico"
        tpl = env.get_template("generico.md.j2")
    org = config_mod.org_nome(cfg, f.get("origem", "sintetico"), lang)
    moeda = cfg["moeda"]
    md = tpl.render(
        f=f, p=_Campos((f.get("acao") or {}).get("params") or {}), x=_Campos(f.get("extra") or {}), cfg=cfg, org=org, lang=lang,
        ev=_Campos({e["k"]: e["v"] for e in f.get("evidencia") or []}), hoje=dt.date.today().isoformat(),
        econ=f"{moeda} {f.get('economia_mensal', 0):,.0f}", template=nome, versao=VERSAO_TEMPLATES,
        ia={"por_que": "", "impacto": "", "observacoes": "", **(ia or {})},
        host=(f.get("workspace_url") or "https://<workspace>").rstrip("/"), tag=cfg["tag_chargeback"]["chave"],
        tag_valores=", ".join(cfg["tag_chargeback"]["valores"]) or "<valor>",
        orq=cfg["orquestrador_externo"]["nome"] or ("orquestrador externo" if lang == "pt-BR" else "external orchestrator"),
        titulo=f["titulo"][lang], resumo=f["resumo"][lang])
    erros = validate_commands(md)
    if erros:
        raise ValueError(f"Template {nome} com comando fora da lista permitida: {erros}")
    return {"markdown": md, "template": nome, "versao": VERSAO_TEMPLATES, "ia": bool(ia)}
