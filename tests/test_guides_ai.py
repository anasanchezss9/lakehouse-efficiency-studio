"""Guias de passo a passo (templates nos dois idiomas, comandos validados) e saída do LLM."""

import os

import pytest

import ai
import guides

BASE = {"id": "x", "check_id": "C03", "categoria": "custo", "workspace_id": "1", "workspace_nome": "ws",
        "workspace_url": "https://ws", "objeto_tipo": "cluster", "objeto_id": "c-1", "objeto_nome": "ap-1",
        "titulo": {"pt-BR": "Título", "en": "Title"}, "resumo": {"pt-BR": "Resumo", "en": "Summary"},
        "economia_mensal": 1234.0, "confianca": "media", "amostra": "30 dias", "link": "",
        "evidencia": [{"k": k, "v": v} for k, v in {
            "execucoes": 10, "pct_sucesso": 0, "ultimo_resultado": "FAILED", "ultimo_codigo": "X", "dono": "d",
            "jobs_distintos": 2, "execucoes_jobs": 10, "horas_tarefa": 5, "fracao_atribuida": 40, "execucoes_externas": 3,
            "dags_externos": 1, "dias_com_escrita": 9, "produtor": "job x", "escritas_dia": 288, "leituras_dia": 3,
            "custo_mensal": 100.0, "custo_mensal_30min": 40.0, "custo_mensal_60min": 30.0, "pct_sem_tag": 40,
            "pct_all_purpose": 67, "duracao_media": 12.5}.items()],
        "acao": {"tipo": "definir_auto_termination", "params": {"minutos": 30, "atual": 0}},
        "extra": {"owned_by": "o", "exemplos_jobs": ["1"], "exemplos_dags": ["dag"], "dono": "d", "fator": 2.9, "equilibrio": 0.655}}

TEMPLATES = sorted(n[:-6] for n in os.listdir(os.path.join(guides.GUIDES_DIR, "pt-BR")) if not n.startswith("_"))


def test_templates_existem_nos_dois_idiomas():
    en = sorted(n[:-6] for n in os.listdir(os.path.join(guides.GUIDES_DIR, "en")) if not n.startswith("_"))
    assert TEMPLATES == en


@pytest.mark.parametrize("nome", TEMPLATES)
@pytest.mark.parametrize("lang", ["pt-BR", "en"])
def test_template_renderiza_com_comandos_permitidos(cfg, nome, lang):
    f = {**BASE, "recomendacao": nome}
    if nome == "aplicar_tag":
        f["objeto_tipo"] = "job"
    g = guides.render(f, lang, cfg, {"por_que": "porque", "impacto": "impacto", "observacoes": "obs"})
    md = g["markdown"]
    assert g["template"] == nome
    for secao in (["## 1.", "## 2.", "## 3.", "## 4.", "## 5."]):
        assert secao in md
    assert "porque" in md and "obs" in md
    assert guides.validate_commands(md) == []


def test_guia_com_campos_faltando_nao_quebra(cfg):
    f = {**BASE, "recomendacao": "migrar_job_compute", "evidencia": [], "extra": {}}
    assert "—" in guides.render(f, "pt-BR", cfg)["markdown"]


def test_guia_sem_ia_sai_so_com_template(cfg):
    g = guides.render({**BASE, "recomendacao": "definir_auto_termination"}, "pt-BR", cfg, None)
    assert not g["ia"] and "autotermination_minutes" in g["markdown"]


def test_validacao_barra_comando_destrutivo():
    md = "```sql\nDROP TABLE x;\nSELECT 1\n```"
    assert guides.validate_commands(md) == ["DROP TABLE x"]
    assert guides.validate_commands("```sql\nGRANT SELECT ON TABLE t TO `users`\n```")


def test_ia_nao_escolhe_acao_fora_do_catalogo():
    out = ai.validate_explain({"explicacao": "x", "acao": {"tipo": "drop_table"}, "confianca": "certeza"}, BASE)
    assert out["acao_ia"] == "nenhuma" and out["confianca"] == "media" and not out["acao_confere_com_regra"]
    out = ai.validate_explain({"acao": {"tipo": "definir_auto_termination"}}, BASE)
    assert out["acao_confere_com_regra"]


def test_json_do_llm_tolerante_a_corte():
    assert ai._json('```json\n{"explicacao": "ok", "riscos": ["a"]}\n```')["riscos"] == ["a"]
    out = ai._json('```json\n{"explicacao": "texto \\"citado\\" até aqui", "riscos": ["cortado')
    assert out["_parcial"] and out["explicacao"] == 'texto "citado" até aqui'


def test_prompt_so_com_metadados():
    d = ai._digest({**BASE, "extra": {"amostra_linhas": [1, 2]}}, "pt-BR")
    assert "extra" not in d and "amostra_linhas" not in str(d)


def test_comandos_de_conversao_e_clustering_permitidos_so_na_forma_exata():
    ok = "```sql\nALTER TABLE cat.raw.t SET MANAGED;\nALTER TABLE cat.raw.t UNSET MANAGED;\nALTER TABLE c.s.t CLUSTER BY AUTO;\n" \
         "ALTER TABLE c.s.t CLUSTER BY (data, loja);\nOPTIMIZE c.s.t FULL\n```"
    assert guides.validate_commands(ok) == []
    assert guides.validate_commands("```sql\nALTER TABLE c.s.t SET OWNER TO `x`\n```")
    assert guides.validate_commands("```sql\nALTER TABLE c.s.t SET MANAGED; DROP TABLE c.s.t\n```")


def test_guia_do_c12_usa_set_managed(cfg):
    f = {**BASE, "check_id": "C12", "recomendacao": "tabelas_externas", "objeto_tipo": "schema", "objeto_nome": "cat.raw",
         "extra": {"schema": "cat.raw"}}
    md = guides.render(f, "pt-BR", cfg)["markdown"]
    assert "ALTER TABLE cat.raw.<tabela> SET MANAGED" in md and "UNSET MANAGED" in md and "17.3" in md
