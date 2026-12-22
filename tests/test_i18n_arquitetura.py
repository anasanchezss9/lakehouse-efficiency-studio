"""Paridade de idiomas (risco do design: textos desalinhados entre pt-BR e en) e integridade
da aba Arquitetura gerada de docs/arquitetura.yml."""

import json
import os
import re

import yaml

from conftest import ROOT

FRONT = os.path.join(ROOT, "frontend", "src")


def _load(name):
    with open(os.path.join(FRONT, "i18n", name), encoding="utf-8") as f:
        return json.load(f)


def test_mesmas_chaves_nos_dois_idiomas():
    pt, en = _load("pt-BR.json"), _load("en.json")
    assert set(pt) == set(en), set(pt) ^ set(en)
    for k in pt:
        assert set(re.findall(r"\{(\w+)\}", pt[k])) == set(re.findall(r"\{(\w+)\}", en[k])), k


def test_chaves_usadas_no_codigo_existem():
    pt = _load("pt-BR.json")
    faltando = set()
    for dirpath, _, files in os.walk(FRONT):
        for fn in files:
            if fn.endswith(".tsx"):
                src = open(os.path.join(dirpath, fn), encoding="utf-8").read()
                faltando |= {k for k in re.findall(r"\bt\('([\w.\-]+)'", src) if k not in pt}
    assert not faltando, faltando


def test_evidencias_das_regras_tem_rotulo():
    pt = _load("pt-BR.json")
    regras = [f"rules/{f}" for f in sorted(os.listdir(os.path.join(ROOT, "app", "rules"))) if f.startswith("checks")]
    src = "".join(open(os.path.join(ROOT, "app", f), encoding="utf-8").read() for f in regras + ["live.py"])
    for k in re.findall(r'ev\("(\w+)"', src) + ["custo_photon_30", "custo_photon_50", "custo_photon_70"]:
        assert f"ev.{k}" in pt, k


def test_categorias_do_backend_tem_rotulo():
    pt = _load("pt-BR.json")
    src = "".join(open(os.path.join(dp, f), encoding="utf-8").read() for dp, _, fs in os.walk(os.path.join(ROOT, "app"))
                  for f in fs if f.endswith(".py"))
    cats = set(re.findall(r'categoria(?:=|"\s*:\s*)"(\w+)"', src))
    assert "configuracao" in cats and not {c for c in cats if f"cat.{c}" not in pt}, cats


def _walk(x, path=""):
    if isinstance(x, dict):
        # Vírgula sem aspas num mapeamento YAML inline vira chave extra com valor nulo.
        assert all(v is not None for v in x.values()), f"{path}: valor nulo (aspas faltando no YAML?) {x}"
        if "pt-BR" in x or "en" in x:
            assert x.get("pt-BR") and x.get("en"), path
            assert set(re.findall(r"\{(\w+)\}", x["pt-BR"])) == set(re.findall(r"\{(\w+)\}", x["en"])), path
        for k, v in x.items():
            _walk(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            _walk(v, f"{path}[{i}]")


def test_arquitetura_bilingue_e_json_em_dia():
    with open(os.path.join(ROOT, "docs", "arquitetura.yml"), encoding="utf-8") as f:
        yml = yaml.safe_load(f)
    _walk(yml)
    with open(os.path.join(FRONT, "arquitetura.json"), encoding="utf-8") as f:
        assert json.load(f) == yml, "rode scripts/gen_arquitetura.py"
    assert len(yml["passos"]) >= 7 and {t["id"] for t in yml["trilhas"]} == {"leitura", "passo", "auto"}
    ids = {n["id"] for n in yml["nos"]}
    assert set(yml["componentes"]["nos"]) <= ids


def test_texto_sem_nome_de_cliente():
    """Regra de redação (design 6.1): nada de cliente no produto."""
    proibidos = re.compile(r"(?i)empresa\s*exemplo|composer/airflow")
    for base in ("app", "frontend/src", "docs/arquitetura.yml", "config", "demo"):
        p = os.path.join(ROOT, base)
        paths = [p] if os.path.isfile(p) else [os.path.join(d, f) for d, _, fs in os.walk(p) for f in fs
                                               if f.endswith((".py", ".tsx", ".ts", ".json", ".yml", ".yaml", ".j2", ".sql"))]
        for fp in paths:
            if "/static/" in fp:
                continue
            txt = open(fp, encoding="utf-8").read()
            assert not proibidos.search(txt), fp
