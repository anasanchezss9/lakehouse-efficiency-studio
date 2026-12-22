"""Testes do frontend que rodam no Node (node --test), sem dependências extras: estado da tela ao trocar de fonte."""

import os
import shutil
import subprocess

import pytest

from conftest import ROOT

FRONT = os.path.join(ROOT, "frontend")


@pytest.mark.skipif(not shutil.which("node"), reason="node não instalado")
def test_frontend_node():
    r = subprocess.run(["npm", "test", "--silent"], cwd=FRONT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
