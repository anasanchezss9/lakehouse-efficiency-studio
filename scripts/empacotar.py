"""
Pacote de instalação para um cliente: zip do bundle a partir dos arquivos do git, sem a instância de demonstração.

Fica de fora: demo/ (gerador e presets sintéticos), vídeos e screenshots, testes e scripts de desenvolvimento,
relatórios de permissões, o pedido interno de catálogo e os exemplos de outros clientes. A configuração vira o
modelo de produção (config/exemplo-producao.yaml), o databricks.yml perde o alvo demo e o README e os guias de
instalação perdem as seções do demo. No fim, confere que nenhum termo proibido aparece fora do exemplo do cliente.

Uso: python scripts/empacotar.py --saida <arquivo.zip> [--exemplo install/config-<cliente>.example.yaml]
                                 [--proibido "texto" ...] [--so-no-exemplo "texto" ...]
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import os
import re
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASTA = "lakehouse-efficiency-studio"
FORA = ("demo/", "docs/demos/", "docs/screenshots/", "docs/img/", "tests/", "scripts/", ".databricks/", "frontend/node_modules/")
FORA_ARQUIVOS = ("install/pedido-catalogo-dedicado.md",)
SECOES_DEMO = {
    "README.md": (r"Rodar o demo", r"Vídeos de demonstração", r"Desenvolvimento"),
    "docs/pt-BR/INSTALACAO.md": (r"\d+\. Instalação de demonstração",),
    "docs/en/INSTALLATION.md": (r"\d+\. Demo installation",),
}
TEXTO = ("py", "sql", "yaml", "yml", "md", "j2", "ts", "tsx", "json", "html", "css", "txt", "mjs", "sh", "toml")


def arquivos() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.splitlines()
    return sorted(f for f in set(out) if os.path.isfile(os.path.join(ROOT, f)))


def sem_secoes(texto: str, titulos: tuple[str, ...]) -> str:
    """Remove as seções de nível 2 cujos títulos casam com `titulos` (até o próximo título de nível 2)."""
    blocos = re.split(r"(?m)^(?=## )", texto)
    return "".join(b for b in blocos if not any(re.match(rf"## {t}\s*$", b.splitlines()[0]) for t in titulos if b.startswith("## ")))


def databricks_yml(texto: str) -> str:
    """Sem o alvo demo (instância de demonstração da Databricks) nem os arquivos que só ele usa."""
    texto = re.sub(r"(?m)^  # Instância de demonstração.*\n  demo:\n(?:(?:    .*)?\n)*", "", texto)
    texto = re.sub(r"(?m)^    - demo/estado_demo\.json.*\n", "", texto)
    texto = re.sub(r"(?m)^  exclude:\n    - docs/demos/\*\*.*\n", "", texto)   # sem vídeos no pacote
    return texto.rstrip() + "\n"


def conteudo(f: str, exemplo: str | None) -> bytes | None:
    if f.startswith(FORA) or f in FORA_ARQUIVOS or re.match(r"install/relatorio-permissoes-", f):
        return None
    if re.match(r"install/config-.*\.example\.yaml$", f) and f != exemplo:
        return None
    caminho = os.path.join(ROOT, f)
    if f == "config/lakehouse-efficiency-studio.yaml":
        caminho = os.path.join(ROOT, "config", "exemplo-producao.yaml")
    with open(caminho, "rb") as fh:
        dados = fh.read()
    if f == "databricks.yml":
        return databricks_yml(dados.decode("utf-8")).encode("utf-8")
    if f in SECOES_DEMO:
        return sem_secoes(dados.decode("utf-8"), SECOES_DEMO[f]).encode("utf-8")
    return dados


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", required=True)
    ap.add_argument("--exemplo", help="configuração de exemplo do cliente que vai no pacote (install/config-*.example.yaml)")
    ap.add_argument("--proibido", action="append", default=[], help="texto que não pode aparecer em nenhum arquivo")
    ap.add_argument("--so-no-exemplo", action="append", default=[], help="texto que só pode aparecer no exemplo do cliente")
    a = ap.parse_args()
    exemplo = os.path.relpath(os.path.abspath(a.exemplo), ROOT) if a.exemplo else None
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    sujo = bool(subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip())
    incluidos: dict[str, bytes] = {}
    for f in arquivos():
        c = conteudo(f, exemplo)
        if c is not None:
            incluidos[f] = c
    problemas: list[str] = []
    for f, c in incluidos.items():
        if f.rsplit(".", 1)[-1] not in TEXTO:
            continue
        t = c.decode("utf-8", errors="ignore")
        for p in a.proibido:
            if re.search(re.escape(p), t, re.I):
                problemas.append(f"{f}: '{p}'")
        for p in a.so_no_exemplo:
            if f != exemplo and re.search(re.escape(p), t, re.I):
                problemas.append(f"{f}: '{p}' fora do exemplo do cliente")
    if problemas:
        print("Termos proibidos no pacote:\n  " + "\n  ".join(problemas))
        return 2
    manifesto = io.StringIO()
    manifesto.write(f"Lakehouse Efficiency Studio · pacote de instalação\nGerado em {dt.datetime.now():%Y-%m-%d %H:%M} · "
                    f"commit {commit}{' (com alterações não commitadas)' if sujo else ''} · {len(incluidos)} arquivos\n\n")
    for f, c in incluidos.items():
        manifesto.write(f"{hashlib.sha256(c).hexdigest()}  {f}\n")
    os.makedirs(os.path.dirname(os.path.abspath(a.saida)), exist_ok=True)
    with zipfile.ZipFile(a.saida, "w", zipfile.ZIP_DEFLATED) as z:
        for f, c in incluidos.items():
            z.writestr(f"{PASTA}/{f}", c)
        z.writestr(f"{PASTA}/MANIFESTO.txt", manifesto.getvalue())
    print(f"{a.saida}: {len(incluidos)} arquivos, commit {commit}{' (sujo)' if sujo else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
