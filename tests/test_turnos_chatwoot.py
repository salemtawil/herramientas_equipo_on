"""Turnos de trabajo con agentes de Chatwoot (spec 2026-12-05)."""

import pytest

import utils.turnos_trabajo_store as store
from utils.turnos import obtener_turno

SHIFTS = [
    {"id": "madrugada", "name": "Madrugada", "order": 0, "active": True},
    {"id": "admin", "name": "Admin", "order": 1, "active": True},
    {"id": "oficina", "name": "Oficina", "order": 2, "active": False},
    {"id": "sin-turno", "name": "Sin turno", "order": 3, "active": True},
]


def _agente_v2(cw_id, name, email="", role="agent", active=True, in_chatwoot=True):
    partes = name.split(" ", 1)
    return {
        "user_id": f"cw:{cw_id}",
        "chatwoot_id": cw_id,
        "name": name,
        "first_name": partes[0],
        "last_name": partes[1] if len(partes) > 1 else "",
        "email": email,
        "role": role,
        "in_chatwoot": in_chatwoot,
        "active": active,
        "nuevo": False,
        "source": "chatwoot",
        "created_at": "2026-12-01T00:00:00",
        "updated_at": "2026-12-01T00:00:00",
    }


def _estado_v2():
    return {
        "version": 2,
        "shifts": [dict(s) for s in SHIFTS],
        "agents": {
            "cw:1": _agente_v2(1, "Diego B", "a@x.com"),
            "cw:2": _agente_v2(2, "Maria Rivas", "m@x.com"),
            "cw:3": _agente_v2(3, "Diego Cova", "dc@x.com"),
            "cw:4": _agente_v2(4, "Ana Ofi", "ana@x.com"),
        },
        "assignments": {"cw:1": "madrugada", "cw:2": "madrugada", "cw:3": "sin-turno", "cw:4": "oficina"},
        "history": [],
    }


@pytest.fixture
def estado_v2():
    store.guardar_estado_archivo(_estado_v2())
    return store.cargar_estado()


# ---------- Task 1: resolución de turno ----------


def test_config_expone_conocidos_sin_turno(estado_v2):
    cfg = store.obtener_turnos_configurados()
    assert cfg["Madrugada"] == ["Diego B", "Maria Rivas"]
    assert "Oficina" not in cfg
    assert {"diego cova", "ana ofi"} <= cfg.sin_turno


def test_conocido_sin_turno_no_hereda_turno_por_primer_nombre(estado_v2):
    cfg = store.obtener_turnos_configurados()
    assert obtener_turno("Diego Cova", cfg) == "Sin asignar"
    assert obtener_turno("Diego B", cfg) == "Madrugada"


def test_desconocido_conserva_respaldo_por_primer_nombre(estado_v2):
    cfg = store.obtener_turnos_configurados()
    assert obtener_turno("Diego", cfg) == "Madrugada"


def test_nombre_completo_prefiere_name():
    assert store.nombre_completo({"name": "Maria Rivas", "first_name": "X", "last_name": "Y"}) == "Maria Rivas"
    assert store.nombre_completo({"first_name": "X", "last_name": "Y"}) == "X Y"


def test_historial_se_recorta_a_200(estado_v2):
    estado = store.cargar_estado()
    estado["history"] = [{"id": str(i)} for i in range(250)]
    store.guardar_estado(estado)
    assert len(store.cargar_estado()["history"]) == 200
