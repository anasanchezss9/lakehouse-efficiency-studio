import copy
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
os.environ.setdefault("LES_STORE", "memory")
os.environ.pop("DATABRICKS_APP_NAME", None)

import config  # noqa: E402

HUB = "https://hub.example.cloud.databricks.com"


@pytest.fixture
def cfg():
    c = copy.deepcopy(config.load(os.path.join(ROOT, "config", "lakehouse-efficiency-studio.yaml")))
    c["workspace_hub"] = HUB
    c["executor"]["workspaces"] = [HUB]
    c["executor"]["client_id"] = "exec-app-id"
    return c


@pytest.fixture
def th():
    return config.thresholds()
