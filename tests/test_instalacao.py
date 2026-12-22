"""Instalação: configuração de exemplo de cliente fora do produto, --config de ponta a ponta, nome do app
configurável, desinstalação completa e build do frontend commitado."""

import os
import re
import subprocess
import sys

import pytest

import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "install"))
EXEMPLOS = sorted(f for f in os.listdir(os.path.join(ROOT, "install")) if f.startswith("config-") and f.endswith(".example.yaml"))


def _arquivos_do_produto() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [f for f in out if os.path.exists(os.path.join(ROOT, f)) and not f.startswith(("docs/demos/", "docs/screenshots/", "docs/img/", "tests/")) and not f.endswith(".example.yaml")
            and f.rsplit(".", 1)[-1] in ("py", "sql", "yaml", "yml", "md", "j2", "ts", "tsx", "json", "html", "css", "txt")]


@pytest.mark.parametrize("nome", EXEMPLOS)
def test_exemplo_de_cliente_carrega_em_producao_com_automatico_desligado(nome):
    c = config.load(os.path.join(ROOT, "install", nome))
    assert c["modo"] == "producao" and c["fonte_dados"] == "real"
    assert c["modo_automatico"]["global"] == "desligado"
    assert set(c["modo_automatico"]["por_acao"].values()) == {"desligado"}
    assert set(c["modo_automatico"]["por_acao"]) == set(config.ACOES_BAIXO_RISCO + config.ACOES_RISCO_MEDIO)


def test_exemplo_de_cliente_marca_o_que_confirmar_na_sessao():
    texto = open(os.path.join(ROOT, "install", "config-exemplo.example.yaml"), encoding="utf-8").read()
    linhas = texto.splitlines()
    for campo in ("regiao:", "desconto:", "chave: area", "regex_rede_privada:", "propositos:", "catalogo_app:", "warehouse_id:"):
        i = next(n for n, x in enumerate(linhas) if x.strip().startswith(campo))
        perto = "\n".join(linhas[max(i - 3, 0):i + 1])
        assert "A CONFIRMAR" in perto or "A PREENCHER" in perto, f"{campo} precisa ficar marcado para a sessão"


def test_codigo_do_produto_nao_cita_cliente_nem_o_exemplo():
    achados = []
    for f in _arquivos_do_produto():
        texto = open(os.path.join(ROOT, f), encoding="utf-8", errors="ignore").read()
        if re.search(r"(?i)empresa exemplo|config-exemplo\.example", texto):
            achados.append(f)
    assert achados == [], achados


def test_build_do_frontend_commitado_bate_com_o_index():
    static = os.path.join(ROOT, "app", "static")
    html = open(os.path.join(static, "index.html"), encoding="utf-8").read()
    refs = re.findall(r'(?:src|href)="/static/(assets/[^"]+)"', html)
    assert refs and all(os.path.exists(os.path.join(static, r)) for r in refs), refs
    rastreados = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--cached", "app/static/assets"],
                                cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    assert {f"app/static/{r}" for r in refs} <= set(rastreados), "os assets do index precisam ir para o git"


def test_bundle_usa_o_nome_do_app_da_variavel():
    res = open(os.path.join(ROOT, "resources", "lakehouse_efficiency_studio.app.yml"), encoding="utf-8").read()
    assert "name: ${var.app_name}" in res
    yml = open(os.path.join(ROOT, "databricks.yml"), encoding="utf-8").read()
    assert "app_name:" in yml and "default: lakehouse-efficiency-studio" in yml
    appyaml = open(os.path.join(ROOT, "app", "app.yaml"), encoding="utf-8").read()
    assert "LES_EXECUTOR_CLIENT_ID" not in appyaml and "LES_MLFLOW_EXPERIMENT_ID" not in appyaml, "IDs da instância ficam no les_config"


def test_write_app_config_usa_o_arquivo_do_config(tmp_path, monkeypatch):
    import comum
    origem = tmp_path / "minha.yaml"
    texto = open(os.path.join(ROOT, "install", "config-exemplo.example.yaml"), encoding="utf-8").read()
    origem.write_text(texto, encoding="utf-8")
    destino = tmp_path / "les_config.yaml"
    monkeypatch.setattr(comum, "APP_CONFIG", str(destino))
    monkeypatch.setitem(comum.ATIVO, "config", comum.ATIVO["config"])
    cfg = comum.load_cfg(str(origem))
    comum.write_app_config(cfg, mlflow_experimento_id="123")
    gerado = destino.read_text(encoding="utf-8")
    assert "Empresa Exemplo" in gerado and "minha.yaml" in gerado.splitlines()[0]
    assert config.load(str(destino))["mlflow_experimento_id"] == "123"
    novo = origem.read_text(encoding="utf-8")
    assert 'mlflow_experimento_id: "123"' in novo and "# A CONFIRMAR" in novo, "o arquivo do instalador mantém os comentários"
    comum.gravar_chave("mlflow_experimento_id", "456")
    assert origem.read_text(encoding="utf-8").count("mlflow_experimento_id") == 1


def test_desinstalacao_completa_so_mexe_nos_schemas_da_instalacao(cfg):
    import uninstall
    prod = {**cfg, "modo": "producao"}
    assert uninstall.schemas_produto(prod) == [cfg["schema_fontes"], cfg["schema_app"], cfg["schema_controle"]]
    assert cfg["schema_sintetico"] in uninstall.schemas_produto(cfg)


def test_restringir_fontes_filtra_as_views_em_producao(cfg):
    import sources
    prod = {**cfg, "modo": "producao", "restringir_fontes": True}
    ddl = sources.view_ddl(prod, "audit", leitores=["eu@x.com", "sp-123"])
    assert "system.access.audit WHERE current_user() IN ('eu@x.com', 'sp-123')" in ddl
    assert "WHERE" not in sources.view_ddl({**prod, "restringir_fontes": False}, "audit")


def test_views_de_fontes_acompanham_mudanca_nas_system_tables(cfg):
    import sources
    prod = {**cfg, "modo": "producao"}
    for nome in sources.SYSTEM:
        ddl = sources.view_ddl(prod, nome)
        assert f"`{nome}` WITH SCHEMA EVOLUTION COMMENT" in ddl, nome


def test_pos_deploy_recria_as_views_de_fontes_mesmo_sem_restringir(cfg):
    import prereqs
    import sources

    class Sql:
        def __init__(self):
            self.feitos = []

        def try_(self, s):
            self.feitos.append(s)
            return True, ""

    for restringir, filtro in ((False, False), (True, True)):
        sql = Sql()
        falhas = prereqs.recriar_views(sql, {**cfg, "modo": "producao", "restringir_fontes": restringir}, "eu@x.com", "sp-1", "app-sp")
        assert not falhas and len(sql.feitos) == len(sources.SYSTEM)
        assert all("WITH SCHEMA EVOLUTION" in s for s in sql.feitos)
        assert all(("current_user() IN ('eu@x.com', 'sp-1')" in s) == filtro for s in sql.feitos)


def test_erro_de_view_desatualizada_diz_o_que_rodar():
    from rules.engine import dica_views
    msg = "[DATATYPE_MISMATCH.CAST_WITHOUT_SUGGESTION] Cannot resolve CAST(usage_metadata AS struct<cluster_id:string>)"
    assert "prereqs.py" in dica_views(msg) and msg in dica_views(msg)
    assert dica_views("PERMISSION_DENIED: x") == "PERMISSION_DENIED: x"
