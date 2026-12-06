"""Incidencias del sistema: store, validación, día local y filtro por fecha."""

import datetime

import pytest

from utils import auditoria_incidencias as inc
from utils.auditoria_chats_store import AuditoriaChatsError, MemoriaAuditoriaStore
from utils.chatwoot_reportes import _obtener_timezone


def _form(**cambios):
    datos = {"fecha_inicio": "2026-12-03", "hora_inicio": "10:00", "fecha_fin": "", "hora_fin": "14:00",
             "sistema": "He llegado", "descripcion": "No se podía marcar la llegada."}
    datos.update(cambios)
    return datos


def test_crear_listar_y_borrar():
    store = MemoriaAuditoriaStore()
    creada = store.crear_incidencia(inc.validar(_form()))
    assert creada["id"] and creada["sistema"] == "He llegado"
    store.crear_incidencia(inc.validar(_form(fecha_inicio="2026-10-01")))
    assert [i["id"] for i in store.listar_incidencias("2026-11-01")] == [creada["id"]]
    store.borrar_incidencia(creada["id"])
    assert store.listar_incidencias("2026-11-01") == []


def test_validar_rechaza_fin_antes_de_inicio():
    with pytest.raises(ValueError, match="La fecha de fin no puede ser anterior al inicio."):
        inc.validar(_form(fecha_fin="2026-12-02"))


def test_validar_exige_sistema_y_descripcion():
    for campo in ("sistema", "descripcion", "fecha_inicio"):
        with pytest.raises(ValueError):
            inc.validar(_form(**{campo: "  "}))
    with pytest.raises(ValueError):
        inc.validar(_form(descripcion="x" * 501))
    with pytest.raises(ValueError):
        inc.validar(_form(hora_inicio="25:00"))


def test_validar_fin_por_defecto_igual_inicio():
    datos = inc.validar(_form(hora_fin=""))
    assert datos == {"fecha_inicio": "2026-12-03", "fecha_fin": "2026-12-03", "hora_inicio": "10:00",
                     "hora_fin": None, "sistema": "He llegado", "descripcion": "No se podía marcar la llegada."}


def test_para_fecha_un_dia_y_varios_dias():
    incidencias = [
        {"id": "a", "fecha_inicio": "2026-12-02", "fecha_fin": "2026-12-03", "hora_inicio": "22:00:00",
         "hora_fin": "02:00:00", "sistema": "Pagos", "descripcion": "x", "creado_en": "z"},
        {"id": "b", "fecha_inicio": "2026-12-05", "fecha_fin": "2026-12-05", "hora_inicio": None, "hora_fin": None,
         "sistema": "Captcha", "descripcion": "y"},
    ]
    assert [i["id"] for i in inc.para_fecha(incidencias, datetime.date(2026, 12, 2))] == ["a"]
    tercero = inc.para_fecha(incidencias, datetime.date(2026, 12, 3))
    assert tercero == [{"id": "a", "sistema": "Pagos", "descripcion": "x", "fecha_inicio": "2026-12-02",
                        "fecha_fin": "2026-12-03", "hora_inicio": "22:00", "hora_fin": "02:00"}]
    assert inc.para_fecha(incidencias, datetime.date(2026, 12, 4)) == []
    assert inc.para_fecha(incidencias, None) == []


def test_dia_local_usa_zona_del_equipo():
    tz = _obtener_timezone("America/Caracas")
    assert inc.dia_local("2026-12-04T02:30:00+00:00", tz) == datetime.date(2026, 12, 3)
    assert inc.dia_local("2026-12-03T11:00:00", tz) == datetime.date(2026, 12, 3)
    assert inc.dia_local(None, tz) is None and inc.dia_local("basura", tz) is None


def test_leer_si_supabase_falla_devuelve_vacio():
    class Roto:
        def listar_incidencias(self, desde):
            raise AuditoriaChatsError("sin tabla")

    assert inc.leer(Roto()) == []
    assert inc.leer(None) == []


def test_etiqueta():
    assert inc.etiqueta({"fecha_inicio": "2026-12-03", "fecha_fin": "2026-12-03", "hora_inicio": "10:00:00",
                         "hora_fin": "14:00", "sistema": "He llegado"}) == "He llegado (03/12, 10:00–14:00)"
    assert inc.etiqueta({"fecha_inicio": "2026-12-02", "fecha_fin": "2026-12-03", "hora_inicio": None,
                         "hora_fin": None, "sistema": "Pagos"}) == "Pagos (02/12 – 03/12)"
    assert inc.etiqueta({"fecha_inicio": "2026-12-03", "fecha_fin": "2026-12-03", "hora_inicio": "10:00",
                         "hora_fin": None, "sistema": "Pagos"}) == "Pagos (03/12, desde 10:00)"
