"""Turnos de trabajo con agentes de Chatwoot (spec 2026-12-05)."""

import pytest

import utils.turnos_trabajo_store as store
from utils.turnos import obtener_turno

SHIFTS = [
    {"id": "madrugada", "name": "Mañana", "order": 0, "active": True},
    {"id": "admin", "name": "Admin", "order": 1, "active": True},
    {"id": "ventas", "name": "Ventas", "order": 2, "active": False},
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
        "assignments": {"cw:1": "madrugada", "cw:2": "madrugada", "cw:3": "sin-turno", "cw:4": "ventas"},
        "history": [],
    }


@pytest.fixture
def estado_v2():
    store.guardar_estado_archivo(_estado_v2())
    return store.cargar_estado()


# ---------- Task 1: resolución de turno ----------


def test_config_expone_conocidos_sin_turno(estado_v2):
    cfg = store.obtener_turnos_configurados()
    assert cfg["Mañana"] == ["Diego B", "Maria Rivas"]
    assert "Ventas" not in cfg
    assert {"diego cova", "ana ofi"} <= cfg.sin_turno


def test_conocido_sin_turno_no_hereda_turno_por_primer_nombre(estado_v2):
    cfg = store.obtener_turnos_configurados()
    assert obtener_turno("Diego Cova", cfg) == "Sin asignar"
    assert obtener_turno("Diego B", cfg) == "Mañana"


def test_desconocido_conserva_respaldo_por_primer_nombre(estado_v2):
    cfg = store.obtener_turnos_configurados()
    assert obtener_turno("Diego", cfg) == "Mañana"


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


# ---------- Task 3: sincronización, guardado en lote, visibilidad ----------


def test_sync_agrega_actualiza_y_marca_salidos(estado_v2, monkeypatch):
    monkeypatch.setattr(
        store,
        "listar_agentes_chatwoot",
        lambda: [
            {"id": 1, "name": "Diego Bravo", "email": "a@x.com", "role": "agent"},
            {"id": 3, "name": "Diego Cova", "email": "dc@x.com", "role": "agent"},
            {"id": 4, "name": "Ana Ofi", "email": "ana@x.com", "role": "agent"},
            {"id": 9, "name": "Nueva", "email": "n@x.com", "role": "agent"},
        ],
    )
    assert store.sincronizar_con_chatwoot() == {"nuevos": 1, "actualizados": 3, "salieron": 1}
    estado = store.cargar_estado()
    assert estado["agents"]["cw:1"]["name"] == "Diego Bravo"
    assert estado["assignments"]["cw:1"] == "madrugada"
    assert estado["agents"]["cw:9"]["nuevo"] is True
    assert estado["assignments"]["cw:9"] == "sin-turno"
    assert estado["agents"]["cw:2"]["in_chatwoot"] is False
    assert estado["assignments"]["cw:2"] == "madrugada"
    assert estado["last_sync_at"]


def test_sync_exige_migracion(estado_v1, monkeypatch):
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    with pytest.raises(ValueError):
        store.sincronizar_con_chatwoot()


def test_sync_vuelve_a_marcar_agente_que_regresa(estado_v2, monkeypatch):
    estado = store.cargar_estado()
    estado["agents"]["cw:2"]["in_chatwoot"] = False
    store.guardar_estado(estado)
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: [{"id": 2, "name": "Maria Rivas", "email": "m@x.com"}])
    store.sincronizar_con_chatwoot()
    assert store.cargar_estado()["agents"]["cw:2"]["in_chatwoot"] is True


def test_guardar_cambios_ignora_filas_invalidas(estado_v2):
    cambios = store.guardar_cambios_agentes(
        [("cw:99", "madrugada", True), ("cw:1", "nope", True), ("cw:3", "madrugada", False), ("cw:2", "madrugada", True)]
    )
    assert cambios == 1
    estado = store.cargar_estado()
    assert estado["assignments"]["cw:3"] == "madrugada"
    assert estado["agents"]["cw:3"]["active"] is False
    assert estado["history"][0]["action"] == "bulk_update_agents"


def test_guardar_cambios_quita_marca_de_nuevo(estado_v2):
    estado = store.cargar_estado()
    estado["agents"]["cw:3"]["nuevo"] = True
    store.guardar_estado(estado)
    store.guardar_cambios_agentes([("cw:3", "admin", True)])
    assert store.cargar_estado()["agents"]["cw:3"]["nuevo"] is False


def test_ocultar_y_mostrar_turno(estado_v2):
    store.set_turno_visible("madrugada", False)
    assert "Mañana" not in store.obtener_turnos_configurados()
    store.set_turno_visible("madrugada", True)
    assert "Mañana" in store.obtener_turnos_configurados()


def test_no_se_puede_ocultar_sin_turno(estado_v2):
    with pytest.raises(ValueError):
        store.set_turno_visible("sin-turno", False)


def test_quitar_solo_fuera_de_chatwoot(estado_v2):
    with pytest.raises(ValueError):
        store.quitar_agente("cw:1")
    estado = store.cargar_estado()
    estado["agents"]["cw:1"]["in_chatwoot"] = False
    store.guardar_estado(estado)
    store.quitar_agente("cw:1")
    estado = store.cargar_estado()
    assert "cw:1" not in estado["agents"] and "cw:1" not in estado["assignments"]


def test_construir_tabla(estado_v2):
    filas = store.construir_tabla(store.cargar_estado())
    assert [f["name"] for f in filas] == ["Ana Ofi", "Diego B", "Diego Cova", "Maria Rivas"]
    assert filas[1] == {
        "agent_id": "cw:1", "name": "Diego B", "email": "a@x.com", "role": "agent",
        "shift_id": "madrugada", "active": True, "nuevo": False, "in_chatwoot": True,
    }


def test_reporte_agentes_ya_no_crea_agentes(estado_v2):
    import pandas as pd

    from tools.reporte_agentes import construir_contexto_reporte

    df = pd.DataFrame([{"First Name": "Persona", "Last Name": "Nueva", "User ID": "", "Email": ""}])
    try:
        construir_contexto_reporte(df, store.obtener_turnos_configurados())
    except Exception:
        pass  # el resto del reporte no importa aquí
    assert len(store.cargar_estado()["agents"]) == 4


# ---------- Task 4: rutas ----------

from app import app as flask_app


@pytest.fixture
def cliente():
    return flask_app.test_client()


def test_guardar_desde_formulario(cliente, estado_v2):
    respuesta = cliente.post(
        "/turnos-trabajo/guardar",
        data={"agent_id": ["cw:3", "cw:1"], "shift_id": ["madrugada", "madrugada"], "activo": ["cw:1"]},
    )
    assert respuesta.status_code == 302
    estado = store.cargar_estado()
    assert estado["assignments"]["cw:3"] == "madrugada"
    assert estado["agents"]["cw:3"]["active"] is False
    assert estado["agents"]["cw:1"]["active"] is True


def test_sincronizar_con_chatwoot_caido_avisa(cliente, estado_v2, monkeypatch):
    def falla():
        raise store.TurnosTrabajoStorageError("No se pudo leer la lista de agentes de Chatwoot.")

    monkeypatch.setattr(store, "listar_agentes_chatwoot", falla)
    html = cliente.post("/turnos-trabajo/sincronizar", follow_redirects=True).get_data(as_text=True)
    assert "No se pudo leer la lista de agentes de Chatwoot." in html


def test_pagina_v1_muestra_aviso_de_migracion(cliente, estado_v1):
    html = cliente.get("/turnos-trabajo").get_data(as_text=True)
    assert "Migrar a Chatwoot" in html


def test_pagina_v2_muestra_tabla(cliente, estado_v2):
    html = cliente.get("/turnos-trabajo").get_data(as_text=True)
    assert "Sincronizar con Chatwoot" in html
    assert "Diego Cova" in html and "table-wrap" in html
    assert "Mañana (oculto)" not in html and "Ventas (oculto)" in html


def test_vista_previa_muestra_resumen(cliente, estado_v1, monkeypatch):
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    html = cliente.get("/turnos-trabajo/migracion").get_data(as_text=True)
    assert "Confirmar migración" in html and "Jesus Maneiro" in html
    assert not store.es_estado_v2(store.cargar_estado())


def test_confirmar_migracion_dos_veces(cliente, estado_v1, monkeypatch):
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    cliente.post("/turnos-trabajo/migracion")
    respuesta = cliente.post("/turnos-trabajo/migracion", follow_redirects=True)
    assert respuesta.status_code == 200
    assert store.es_estado_v2(store.cargar_estado())


def test_turno_visible_y_quitar_desde_rutas(cliente, estado_v2):
    cliente.post("/turnos-trabajo/turnos/ventas/visible", data={"visible": "1"})
    assert "Ventas" in store.obtener_turnos_configurados()
    html = cliente.post("/turnos-trabajo/agentes/cw:1/quitar", follow_redirects=True).get_data(as_text=True)
    assert "Solo se pueden quitar agentes que ya no están en Chatwoot." in html


def test_rutas_eliminadas(cliente, estado_v2):
    for ruta in ["/turnos-trabajo/importar", "/turnos-trabajo/vaciar-agentes", "/turnos-trabajo/mover-masivo"]:
        assert cliente.post(ruta).status_code == 404


# ---------- Revisión final ----------


def test_migracion_no_usa_lectura_de_respaldo_si_supabase_falla(estado_v1, monkeypatch):
    def lectura_falla():
        raise store.TurnosTrabajoStorageError("No se pudo leer o guardar turnos en Supabase.")

    escrituras = []
    monkeypatch.setattr(store, "usar_supabase", lambda: True)
    monkeypatch.setattr(store, "cargar_estado_supabase", lectura_falla)
    monkeypatch.setattr(store, "guardar_estado_supabase", lambda estado, client=None: escrituras.append(estado))
    monkeypatch.setattr(store, "guardar_respaldo_v1", lambda estado: escrituras.append("respaldo"))
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    with pytest.raises(store.TurnosTrabajoStorageError):
        store.confirmar_migracion()
    with pytest.raises(store.TurnosTrabajoStorageError):
        store.obtener_vista_previa_migracion()
    assert escrituras == []


def test_migracion_falla_si_no_se_puede_guardar_en_supabase(estado_v1, monkeypatch):
    def escritura_falla(estado, client=None):
        raise store.TurnosTrabajoStorageError("No se pudo leer o guardar turnos en Supabase.")

    monkeypatch.setattr(store, "usar_supabase", lambda: True)
    monkeypatch.setattr(store, "cargar_estado_supabase", lambda: json.loads(json.dumps(V1)))
    monkeypatch.setattr(store, "guardar_estado_supabase", escritura_falla)
    monkeypatch.setattr(store, "guardar_respaldo_v1", lambda estado: None)
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    with pytest.raises(store.TurnosTrabajoStorageError):
        store.confirmar_migracion()


def test_respaldo_existente_no_se_sobrescribe(estado_v1, monkeypatch):
    estado_v1.write_text('{"marca": "original"}', encoding="utf-8")
    monkeypatch.setattr(store, "listar_agentes_chatwoot", lambda: CW)
    store.confirmar_migracion()
    assert json.loads(estado_v1.read_text("utf-8")) == {"marca": "original"}
    assert store.es_estado_v2(store.cargar_estado())


def test_formulario_viejo_no_revierte_cambios_de_otros(cliente, estado_v2):
    # Otro admin ya movió a cw:1 a Admin; esta pestaña vieja aún lo muestra en Madrugada.
    store.guardar_cambios_agentes([("cw:1", "admin", True)])
    cliente.post(
        "/turnos-trabajo/guardar",
        data={
            "agent_id": ["cw:1", "cw:3"],
            "shift_id": ["madrugada", "madrugada"],
            "shift_original": ["madrugada", "sin-turno"],
            "activo_original": ["cw:1", "cw:3"],
            "activo": ["cw:1", "cw:3"],
        },
    )
    estado = store.cargar_estado()
    assert estado["assignments"]["cw:1"] == "admin"
    assert estado["assignments"]["cw:3"] == "madrugada"


def test_agente_sin_reportes_no_hereda_turno_por_primer_nombre(estado_v2):
    store.guardar_cambios_agentes([("cw:3", "sin-turno", False)])
    cfg = store.obtener_turnos_configurados()
    assert obtener_turno("Diego Cova", cfg) == "Sin asignar"


def test_chatwoot_sin_agentes_se_rechaza(monkeypatch):
    import utils.chatwoot_reportes as cw

    class ClienteVacio:
        def listar_agentes(self):
            return {"error": "cuenta inválida"}

    monkeypatch.setattr(cw, "ChatwootClient", ClienteVacio)
    with pytest.raises(store.TurnosTrabajoStorageError, match="Chatwoot no devolvió agentes"):
        store.listar_agentes_chatwoot()


# ---------- Renombre de turnos (2026-12-05) ----------


def test_estado_guardado_usa_nombres_nuevos_y_sin_oficina():
    viejo = _estado_v2()
    viejo["shifts"] = [
        {"id": "oficina", "name": "Oficina", "order": 0, "active": True},
        {"id": "madrugada", "name": "Madrugada", "order": 1, "active": True},
        {"id": "media-noche", "name": "Media noche", "order": 2, "active": True},
        {"id": "tarde-noche", "name": "Tarde/Noche", "order": 3, "active": True},
        {"id": "sin-turno", "name": "Sin turno", "order": 4, "active": True},
    ]
    viejo["assignments"]["cw:2"] = "tarde-noche"
    viejo["assignments"]["cw:3"] = "media-noche"
    viejo["assignments"]["cw:4"] = "oficina"
    store.guardar_estado_archivo(viejo)
    estado = store.cargar_estado()
    assert [s["name"] for s in store.obtener_turnos_ordenados(estado)] == ["Mañana", "Tarde", "Noche", "Sin turno"]
    assert estado["assignments"]["cw:4"] == "sin-turno"  # estaba en Oficina
    cfg = store.obtener_turnos_configurados()
    assert cfg["Mañana"] == ["Diego B"] and cfg["Tarde"] == ["Maria Rivas"] and cfg["Noche"] == ["Diego Cova"]


def test_horarios_y_ranking_con_nombres_nuevos():
    from utils.chatwoot_reportes import HORARIOS_TURNOS_CHATWOOT
    from utils.config_ranking import CONFIG_RANKING_TURNOS

    assert HORARIOS_TURNOS_CHATWOOT == {"Mañana": ("04:00", "12:30"), "Noche": ("21:00", "06:30"), "Tarde": ("12:00", "21:30")}
    for viejo in ("Madrugada", "Media noche", "Tarde/Noche", "Oficina"):
        assert viejo not in CONFIG_RANKING_TURNOS
    assert {"Mañana", "Noche", "Tarde"} <= set(CONFIG_RANKING_TURNOS)
