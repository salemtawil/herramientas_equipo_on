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


# ---------- Task 2: migración v1 -> v2 ----------

import json
from pathlib import Path

from utils.turnos_migracion import previsualizar_migracion


def _agente_v1(user_id, first, last="", email="", source="agents_csv", active=True):
    return {
        "user_id": user_id, "email": email, "first_name": first, "last_name": last,
        "active": active, "source": source, "created_at": "2026-09-16T13:29:31",
    }


V1 = {
    "version": 1,
    "shifts": [dict(s) for s in SHIFTS],
    "agents": {
        "a@x.com": _agente_v1("a@x.com", "Diego", "B", email="a@x.com"),
        "legacy:maria rivas": _agente_v1("legacy:maria rivas", "Maria", "Rivas", source="config", active=False),
        "report:diego cova": _agente_v1("report:diego cova", "Diego", "Cova", source="report_csv"),
        "legacy:jesus maneiro": _agente_v1("legacy:jesus maneiro", "Jesus", "Maneiro", source="config"),
        "b@x.com": _agente_v1("b@x.com", "Simon", email="b@x.com"),
    },
    "assignments": {
        "a@x.com": "madrugada",
        "legacy:maria rivas": "madrugada",
        "report:diego cova": "sin-turno",
        "legacy:jesus maneiro": "admin",
        "b@x.com": "sin-turno",
    },
    "history": [{"id": "h1", "action": "bootstrap"}],
}

CW = [
    {"id": 1, "name": "Diego B", "email": "A@x.com", "role": "agent"},
    {"id": 2, "name": "Maria Rivas", "email": "m@x.com", "role": "agent"},
    {"id": 3, "name": "Diego Cova", "email": "dc@x.com", "role": "administrator"},
]


@pytest.fixture
def estado_v1():
    store.guardar_estado_archivo(json.loads(json.dumps(V1)))
    respaldo = Path(store.obtener_store_path()).with_name("turnos_trabajo.backup-v1.json")
    if respaldo.exists():
        respaldo.unlink()
    return respaldo


def test_previa_cruza_por_email_y_luego_por_nombre():
    resultado = previsualizar_migracion(json.loads(json.dumps(V1)), CW)
    asignaciones = resultado["estado_nuevo"]["assignments"]
    assert asignaciones["cw:1"] == "madrugada"
    assert asignaciones["cw:2"] == "madrugada"
    assert asignaciones["cw:3"] == "sin-turno"
    agentes = resultado["estado_nuevo"]["agents"]
    assert agentes["cw:2"]["active"] is False
    assert agentes["cw:3"]["role"] == "administrator" and agentes["cw:3"]["in_chatwoot"] is True


def test_previa_conserva_manual_y_descarta_resto():
    resultado = previsualizar_migracion(json.loads(json.dumps(V1)), CW)
    agentes = resultado["estado_nuevo"]["agents"]
    assert agentes["legacy:jesus maneiro"]["source"] == "manual"
    assert agentes["legacy:jesus maneiro"]["in_chatwoot"] is False
    assert resultado["estado_nuevo"]["assignments"]["legacy:jesus maneiro"] == "admin"
    assert not any(k.startswith("report:") for k in agentes)
    assert "b@x.com" not in agentes and "a@x.com" not in agentes
    assert resultado["manuales"] == ["Jesus Maneiro"]
    assert resultado["descartados"] == 2
    assert resultado["sin_turno"] == 1
    assert resultado["estado_nuevo"]["version"] == 2


def test_confirmar_guarda_respaldo_y_es_idempotente(estado_v1, monkeypatch):
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    store.confirmar_migracion()
    assert store.es_estado_v2(store.cargar_estado())
    assert json.loads(estado_v1.read_text("utf-8")).get("version") == 1
    assert store.confirmar_migracion() == {"ya_migrado": True}
    assert json.loads(estado_v1.read_text("utf-8")).get("version") == 1


def test_confirmar_con_chatwoot_caido_no_cambia_nada(estado_v1, monkeypatch):
    def falla():
        raise store.TurnosTrabajoStorageError("No se pudo leer la lista de agentes de Chatwoot.")

    monkeypatch.setattr(store, "listar_agentes_chatwoot", falla)
    with pytest.raises(store.TurnosTrabajoStorageError):
        store.confirmar_migracion()
    assert not store.es_estado_v2(store.cargar_estado())
    assert not estado_v1.exists()
