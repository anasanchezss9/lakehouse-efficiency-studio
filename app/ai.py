"""
Camada de IA (design, seção 7). O LLM recebe só metadados e métricas do achado (nomes,
configurações, custos, contagens), nunca linhas de dados de negócio. Ele explica, aponta
riscos e o que validar, e pode escolher uma ação do catálogo fechado; a escolha final e a
execução são do motor de correções. Se o LLM falhar, o app segue sem a explicação.
"""

from __future__ import annotations

import config as config_mod

import json
import re
from typing import Any

from actions import CATALOGO
from tracing import marcar, trace

LANG_NAME = {"pt-BR": "português do Brasil", "en": "English"}


def _digest(f: dict, lang: str) -> dict:
    return {
        "check": f["check_id"], "categoria": f["categoria"], "titulo": f["titulo"].get(lang),
        "resumo": f["resumo"].get(lang), "objeto": {"tipo": f["objeto_tipo"], "id": f["objeto_id"], "nome": f["objeto_nome"]},
        "workspace": f["workspace_nome"], "evidencia": {e["k"]: e["v"] for e in f["evidencia"]},
        "economia_mensal_estimada": f["economia_mensal"], "confianca": f["confianca"], "amostra": f["amostra"],
        "acao_sugerida_pela_regra": (f.get("acao") or {}).get("tipo"),
        "travas": [t["msg"].get(lang) for t in f.get("travas") or []],
    }


def _json(text: str) -> dict:
    body = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip())
    start = body.find("{")
    try:
        return json.loads(body[start: body.rfind("}") + 1])
    except ValueError:
        # Resposta cortada ou fora do formato: aproveita o texto da explicação, sem inventar o resto.
        m = re.search(r'"(?:explicacao|por_que)"\s*:\s*"((?:[^"\\]|\\.)*)', body)
        return {"explicacao": json.loads(f'"{m.group(1)}"') if m else body[:1500], "_parcial": True}


@trace("explicar_achado")
def explain(reader, f: dict, lang: str, cfg: dict) -> dict:
    marcar(check=f["check_id"], acao=(f.get("acao") or {}).get("tipo") or "nenhuma", idioma=lang, app="lakehouse-efficiency-studio")
    org = config_mod.org_nome(cfg, f.get("origem", "sintetico"), lang)
    tipos = sorted(k for k, a in CATALOGO.items())
    prompt = (
        f"Você é especialista em otimização de custo e operação na plataforma Databricks e explica achados de uma análise "
        f"automática para o time de plataforma de {org}. Responda em {LANG_NAME[lang]}.\n"
        "Use só os dados abaixo; não invente números. Linguagem de negócio na explicação e técnica nos riscos.\n\n"
        f"ACHADO (metadados e métricas, sem dados de negócio):\n{json.dumps(_digest(f, lang), ensure_ascii=False)}\n\n"
        f"Catálogo fechado de ações automáticas: {tipos}. Se nenhuma servir, use \"nenhuma\".\n"
        "Seja conciso: explicação com até 4 frases; até 3 riscos e até 3 itens a validar, cada um com uma frase.\n"
        'Responda só JSON: {"explicacao": "o que é, por que custa, como resolver", '
        '"riscos": ["..."], "validar_com_negocio": ["..."], '
        '"acao": {"tipo": "<do catálogo ou nenhuma>", "parametros": {}}, "confianca": "alta|media|baixa"}'
    )
    out = _json(_llm(reader, prompt, 2500))
    return validate_explain(out, f)


@trace("llm", "CHAT_MODEL")
def _llm(reader, prompt: str, max_tokens: int) -> str:
    return reader.llm([{"role": "user", "content": prompt}], max_tokens=max_tokens)


def validate_explain(out: dict, f: dict) -> dict:
    """Valida a saída do LLM contra o esquema e o catálogo. A IA não muda a ação da regra."""
    tipo = str((out.get("acao") or {}).get("tipo") or "nenhuma")
    if tipo not in CATALOGO:
        tipo = "nenhuma"
    regra = (f.get("acao") or {}).get("tipo")
    return {
        "explicacao": str(out.get("explicacao") or "")[:2000],
        "riscos": [str(x)[:400] for x in (out.get("riscos") or [])][:6],
        "validar_com_negocio": [str(x)[:400] for x in (out.get("validar_com_negocio") or [])][:6],
        "acao_ia": tipo,
        "acao_confere_com_regra": (tipo == regra) if regra else tipo == "nenhuma",
        "confianca": out.get("confianca") if out.get("confianca") in ("alta", "media", "baixa") else "media",
    }


@trace("guia_achado")
def guide_prose(reader, f: dict, lang: str, cfg: dict) -> dict[str, Any]:
    marcar(check=f["check_id"], idioma=lang, app="lakehouse-efficiency-studio")
    """Só os trechos em texto do guia. Comandos vêm do template, nunca do LLM."""
    org = config_mod.org_nome(cfg, f.get("origem", "sintetico"), lang)
    prompt = (
        f"Escreva trechos curtos de um guia de correção manual para o time de plataforma de {org}, em {LANG_NAME[lang]}. "
        "Não escreva comandos, SQL nem código: eles já estão no template. Não invente números além dos dados.\n"
        f"ACHADO:\n{json.dumps(_digest(f, lang), ensure_ascii=False)}\n"
        'Responda só JSON: {"por_que": "2 a 3 frases sobre por que vale corrigir", '
        '"impacto": "1 a 2 frases sobre quem é afetado e quando", "observacoes": "1 a 3 frases de cuidado ou dica"}'
    )
    out = _json(_llm(reader, prompt, 1500))
    out.setdefault("por_que", out.pop("explicacao", "") if out.get("_parcial") else "")
    return {k: str(out.get(k) or "")[:800] for k in ("por_que", "impacto", "observacoes")}
