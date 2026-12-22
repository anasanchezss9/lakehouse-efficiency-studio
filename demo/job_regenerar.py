"""
Job diário do demo: regenera os dados sintéticos (janela móvel de 90 dias até ontem) para que a
análise do demo nunca fique com dados velhos. Roda em serverless com a identidade do job; usa o
mesmo gerador da instalação (demo/gerar_sintetico.py) e o warehouse do app.

Parâmetro: --raiz <pasta dos arquivos do bundle> (o bundle passa ${workspace.file_path}).
"""

import argparse
import os
import sys

ap = argparse.ArgumentParser()
ap.add_argument("--raiz", required=True)
ap.add_argument("--preset", default=None)
a, _ = ap.parse_known_args()
raiz = a.raiz.removeprefix("/Workspace") if not os.path.exists(a.raiz) else a.raiz
raiz = raiz if os.path.exists(raiz) else "/Workspace" + raiz
sys.path.insert(0, os.path.join(raiz, "demo"))

import gerar_sintetico  # noqa: E402

sys.argv = ["gerar_sintetico.py"] + (["--preset", a.preset] if a.preset else [])
codigo = gerar_sintetico.main()
if codigo:
    raise SystemExit(f"gerador terminou com código {codigo}")
