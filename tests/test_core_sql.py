"""Leitor SQL: nova tentativa em falha transitória ao submeter e cancelamento da consulta no tempo limite."""

import pytest

import core
from core import DatabricksError, Reader


def _reader(monkeypatch, respostas):
    r = Reader("wh", "llm")
    chamadas = []

    def api(method, path, timeout=60, **kw):
        chamadas.append((method, path))
        x = respostas.pop(0)
        if isinstance(x, Exception):
            raise x
        return x
    monkeypatch.setattr(r, "api", api)
    monkeypatch.setattr(core, "SQL_ESPERA_S", 0)
    monkeypatch.setattr(core.time, "sleep", lambda s: None)
    return r, chamadas


OK = {"status": {"state": "SUCCEEDED"}, "manifest": {"schema": {"columns": [{"name": "n", "type_name": "INT"}]}},
      "result": {"data_array": [["7"]]}}


def test_submissao_com_falha_transitoria_tenta_de_novo(monkeypatch):
    r, chamadas = _reader(monkeypatch, [DatabricksError(504, '{"error_code":"DEADLINE_EXCEEDED"}'), OK])
    assert r.sql("SELECT 7 AS n") == [{"n": 7}]
    assert [c[0] for c in chamadas] == ["POST", "POST"]


def test_erro_que_nao_e_transitorio_nao_repete(monkeypatch):
    r, chamadas = _reader(monkeypatch, [DatabricksError(403, "PERMISSION_DENIED")])
    with pytest.raises(DatabricksError):
        r.sql("SELECT 1")
    assert len(chamadas) == 1


def test_tempo_limite_cancela_a_consulta_no_warehouse(monkeypatch):
    rodando = {"statement_id": "s1", "status": {"state": "RUNNING"}}
    r, chamadas = _reader(monkeypatch, [rodando, rodando, {}])
    relogio = iter([0.0, 1000.0, 1000.0, 1000.0])
    monkeypatch.setattr(core.time, "time", lambda: next(relogio, 1000.0))
    with pytest.raises(DatabricksError, match="tempo limite"):
        r.sql("SELECT 1", timeout_s=5)
    assert ("POST", "/api/2.0/sql/statements/s1/cancel") in chamadas
