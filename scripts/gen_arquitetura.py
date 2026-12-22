"""Gera frontend/src/arquitetura.json a partir de docs/arquitetura.yml (fonte de verdade)."""

import json
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    with open(os.path.join(ROOT, "docs", "arquitetura.yml"), encoding="utf-8") as f:
        data = yaml.safe_load(f)
    ids = {n["id"] for n in data["nos"]}
    faixas = {x["id"] for x in data["faixas"]}
    erros = [f"nó {n['id']} em faixa desconhecida" for n in data["nos"] if n["faixa"] not in faixas]
    erros += [f"ligação {e['id']} com nó desconhecido" for e in data["ligacoes"] if e["de"] not in ids or e["para"] not in ids]
    lig = {e["id"] for e in data["ligacoes"]}
    for p in data["passos"]:
        erros += [f"passo {p['id']}: nó {n}" for n in p["nos"] if n not in ids]
        erros += [f"passo {p['id']}: ligação {e}" for e in p["ligacoes"] if e not in lig]
    if erros:
        print("\n".join(erros))
        return 1
    out = os.path.join(ROOT, "frontend", "src", "arquitetura.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"ok: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
