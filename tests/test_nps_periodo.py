from datetime import date

import pytest
from werkzeug.datastructures import MultiDict

from utils import multiadmin_nps, nps_periodo

HOY = date(2026, 11, 30)  # lunes


def _leer(**valores):
    datos = MultiDict()
    for k, v in valores.items():
        for x in (v if isinstance(v, list) else [v]):
            datos.add(k, x)
    return nps_periodo.leer(datos, hoy=HOY)


def test_por_defecto_ultimas_8_semanas_y_todos_los_sistemas():
    p = _leer()
    assert (p["desde"], p["hasta"]) == (date(2026, 10, 12), HOY)
    assert p["todos"] and len(p["sistemas"]) == 8 and p["atajo"] == "8s"


def test_rango_libre_y_varios_sistemas_en_orden_del_multiadmin():
    p = _leer(desde="2026-11-03", hasta="2026-11-20", sistemas=["chispita", "paripe", "inventado"])
    assert (p["desde"], p["hasta"]) == (date(2026, 11, 3), date(2026, 11, 20))
    assert p["sistemas"] == ["paripe", "chispita"] and not p["todos"]


def test_fechas_invertidas_futuras_y_rango_maximo():
    p = _leer(desde="2026-11-20", hasta="2026-11-03")
    assert (p["desde"], p["hasta"]) == (date(2026, 11, 3), date(2026, 11, 20))
    assert _leer(desde="2026-11-01", hasta="2027-01-01")["hasta"] == HOY
    largo = _leer(desde="2025-01-01", hasta="2026-11-30")
    assert (largo["hasta"] - largo["desde"]).days + 1 == nps_periodo.MAX_DIAS and largo["aviso"]


@pytest.mark.parametrize("atajo, esperado", [
    ("4s", (date(2026, 11, 9), HOY)),  # incluye la semana en curso, como antes
    ("mes", (date(2026, 11, 1), HOY)),
    ("mes_anterior", (date(2026, 10, 1), date(2026, 10, 31))),
])
def test_atajos(atajo, esperado):
    p = _leer(atajo=atajo)
    assert (p["desde"], p["hasta"]) == esperado and p["atajo"] == atajo


def test_enlaces_viejos_semanas_y_sistema():
    p = _leer(semanas="4", sistema="paripe")
    assert p["desde"] == date(2026, 11, 9) and p["sistemas"] == ["paripe"]


def test_params_reproducen_el_periodo():
    p = _leer(desde="2026-11-03", hasta="2026-11-20", sistemas=["paripe"])
    assert nps_periodo.params(p) == {"desde": "2026-11-03", "hasta": "2026-11-20", "sistemas": ["paripe"]}
    assert "sistemas" not in nps_periodo.params(_leer())


def test_semanas_del_rango_y_parciales():
    lunes = nps_periodo.lunes_del_rango(date(2026, 11, 5), date(2026, 11, 20))
    assert lunes == [date(2026, 11, 2), date(2026, 11, 9), date(2026, 11, 16)]
    parciales = [nps_periodo.es_semana_parcial(l, date(2026, 11, 5), date(2026, 11, 20), hoy=HOY) for l in lunes]
    assert parciales == [True, False, True]


def test_listar_todos_solo_consulta_los_sistemas_pedidos(monkeypatch):
    pedidos = []

    def falso(clave, d, h, sesion=None):
        pedidos.append(clave)
        return []

    monkeypatch.setattr(multiadmin_nps, "listar_nps", falso)
    assert set(multiadmin_nps.listar_todos(1, 2, claves=["paripe", "veho"])) == {"paripe", "veho"}
    assert sorted(pedidos) == ["paripe", "veho"]
