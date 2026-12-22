"""Matriz facilidade × ganho: quadrantes pelo esforço e pela mediana da economia na cascata."""

from rules.matriz import matriz, quadrante


def _f(i, econ, esforco, status="aberto", area=None):
    return {"id": i, "check_id": "C03", "economia_mensal": econ, "esforco": esforco, "status": status, "area": area,
            "titulo": {"pt-BR": i, "en": i}, "workspace_nome": "ws"}


def test_quadrantes_pela_mediana_e_pelo_esforco():
    fs = [_f("a", 1000, "trivial"), _f("b", 900, "alto"), _f("c", 10, "baixo"), _f("d", 5, "medio"), _f("e", 0, "alto"),
          _f("z", 5000, "trivial", status="resolvido")]
    m = matriz(fs)
    q = {p["id"]: p["quadrante"] for p in m["pontos"]}
    assert m["corte_ganho"] == (900 + 10) / 2
    assert q == {"a": "ganho_rapido", "b": "projeto", "c": "rotina", "d": "evitar"}
    assert "e" not in q and "z" not in q, "sem economia ou resolvido não vira ponto"
    assert fs[4]["quadrante"] == "evitar" and m["por_quadrante"]["ganho_rapido"] == {"achados": 1, "economia": 1000}


def test_matriz_usa_a_economia_da_cascata():
    fs = [_f("a", 1000, "trivial"), _f("b", 800, "baixo")]
    m = matriz(fs, {"a": 100, "b": 800})
    assert {p["id"]: p["economia"] for p in m["pontos"]} == {"a": 100, "b": 800}
    assert quadrante(0, "trivial", 0) == "rotina" and quadrante(50, "alto", 10) == "projeto"


def test_mesma_alavanca_no_mesmo_objeto_entra_uma_vez_na_matriz():
    from rules.cascata import cascata

    fs = [{**_f("c18", 500, "baixo"), "check_id": "C18", "custo_ref": "ep", "custo_base_mensal": 500},
          {**_f("c40", 500, "baixo"), "check_id": "C40", "custo_ref": "ep", "custo_base_mensal": 500}]
    cas = cascata(fs)
    m = matriz(fs, cas["por_achado"])
    assert cas["por_achado"] == {"c18": 500, "c40": 0.0}
    assert sum(p["economia"] for p in m["pontos"]) == cas["liquido"] == 500
