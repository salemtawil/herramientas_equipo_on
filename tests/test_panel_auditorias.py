"""Panel de auditorías: versiones del manual, criterio compartido y uso del manual en CSAT."""

import io

import pytest

import tools.auditoria_csat as csat
import tools.panel_auditorias as panel
from app import app
from utils import auditoria_criterios_equipo as equipo
from utils import auditoria_chats_motor as motor
from utils.auditoria_chats_manual import codigos_faltantes, version_activa
from utils.auditoria_chats_rubrica import PAUTA_VERSION_QA, construir_mensajes_evaluacion
from utils.auditoria_chats_store import MemoriaAuditoriaStore
from utils.auditoria_csat_criterios import construir_instrucciones

SECCIONES = [{"codigo": "1.1.1", "titulo": "Atención por chat", "texto": "Saludar.", "orden": 0},
             {"codigo": "1.6.2", "titulo": "El sistema no rechaza ofertas", "texto": "Validar perfil.", "orden": 1}]


@pytest.fixture
def store(monkeypatch):
    store = MemoriaAuditoriaStore()
    monkeypatch.setattr(panel, "obtener_store", lambda: store)
    monkeypatch.setattr(panel, "_ultimo_periodo_csat", lambda: (None, ""))
    app.config["TESTING"] = True
    return store


def _cargar(store, version, activar=False):
    store.guardar_manual(version, SECCIONES)
    store.registrar_version_manual(version, f"manual-{version}.pdf", len(SECCIONES), 20)
    if activar:
        store.activar_version_manual(version)


def test_version_activa_y_respaldo(store, monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    assert version_activa(store) == "3.0"
    _cargar(store, "3.1", activar=True)
    assert version_activa(store) == "3.1"
    _cargar(store, "3.2", activar=True)
    assert store.version_manual_activa() == "3.2"
    assert [v["activo"] for v in store.listar_versiones_manual() if v["version"] == "3.1"] == [False]


def test_crear_lote_usa_la_version_activa(store):
    _cargar(store, "3.1", activar=True)
    lote = motor.crear_lote(store, since=__import__("datetime").date(2026, 11, 1), until=__import__("datetime").date(2026, 11, 2),
                            alcance="todos", detalle={}, chats_por_agente=1, agentes=[], config_ia={},
                            pauta_version=PAUTA_VERSION_QA)
    assert lote["alcance_detalle"]["manual_version"] == "3.1"


def test_panel_muestra_versiones_y_faltantes(store):
    _cargar(store, "3.1", activar=True)
    html = app.test_client().get("/auditorias/").get_data(as_text=True)
    assert "Panel de auditorías" in html and "3.1" in html and "Activo" in html
    assert "Faltan" in html  # el manual de prueba no trae todas las secciones
    assert equipo.TIEMPOS[0] in html


def test_subir_pdf_queda_como_borrador(store, monkeypatch):
    monkeypatch.setattr(panel, "leer_paginas_pdf", lambda origen: ["pagina"])
    monkeypatch.setattr(panel, "cortar_manual", lambda paginas: SECCIONES)
    datos = {"version": "4.0", "manual": (io.BytesIO(b"%PDF-1.4"), "manual.pdf")}
    respuesta = app.test_client().post("/auditorias/manual", data=datos, content_type="multipart/form-data",
                                       follow_redirects=True)
    assert "guardado como borrador" in respuesta.get_data(as_text=True)
    assert store.version_manual_activa() is None
    assert [v["version"] for v in store.listar_versiones_manual()] == ["4.0"]
    assert len(store.indice_manual("4.0")) == 2

    repetido = app.test_client().post("/auditorias/manual", content_type="multipart/form-data", follow_redirects=True,
                                      data={"version": "4.0", "manual": (io.BytesIO(b"%PDF"), "m.pdf")})
    assert "ya existe" in repetido.get_data(as_text=True)


def test_subir_rechaza_no_pdf_y_version_invalida(store):
    cliente = app.test_client()
    r = cliente.post("/auditorias/manual", content_type="multipart/form-data", follow_redirects=True,
                     data={"version": "4.0", "manual": (io.BytesIO(b"x"), "manual.docx")})
    assert "tiene que ser un PDF" in r.get_data(as_text=True)
    r = cliente.post("/auditorias/manual", content_type="multipart/form-data", follow_redirects=True,
                     data={"version": "../x", "manual": (io.BytesIO(b"x"), "m.pdf")})
    assert "versión válida" in r.get_data(as_text=True)


def test_activar_y_borrar(store):
    _cargar(store, "3.0", activar=True)
    _cargar(store, "3.1")
    cliente = app.test_client()
    r = cliente.post("/auditorias/manual/3.0/borrar", follow_redirects=True)
    assert "No se puede borrar el manual activo" in r.get_data(as_text=True)

    cliente.post("/auditorias/manual/3.1/activar")
    assert store.version_manual_activa() == "3.1"

    r = cliente.post("/auditorias/manual/3.0/borrar", follow_redirects=True)
    assert "borrado" in r.get_data(as_text=True)
    assert not store.indice_manual("3.0")


def test_no_borra_version_de_lote_en_curso(store):
    _cargar(store, "3.0")
    _cargar(store, "3.1", activar=True)
    store.crear_lote({"estado": "auditando", "alcance_detalle": {"manual_version": "3.0"}})
    r = app.test_client().post("/auditorias/manual/3.0/borrar", follow_redirects=True)
    assert "lotes de chats en curso" in r.get_data(as_text=True)
    assert store.indice_manual("3.0")


def test_codigos_faltantes_considera_subsecciones():
    assert codigos_faltantes(["1.7.1", "1.7.2"], ["1.7", "1.8"]) == ["1.8"]


def test_secciones_csat_por_palabras_clave():
    codigos = equipo.secciones_csat(["No me aparecen los rechazados", "tengo un captcha"])
    assert codigos[:3] == equipo.SECCIONES_CSAT_GENERALES
    assert {"1.6.2", "1.6.4", "1.1.6", "1.6.3"} <= set(codigos)
    assert "1.7.1" not in codigos


def test_qa_y_csat_comparten_criterios_del_equipo():
    texto_equipo = equipo.texto_criterios_equipo()
    qa = construir_mensajes_evaluacion(transcripcion="", agente_nombre="A", canal="", clasificacion={},
                                       secciones=[], metricas={}, periodo={})[0]["content"]
    assert texto_equipo in qa and texto_equipo in construir_instrucciones()
    assert f"{equipo.PRIMERA_RESPUESTA_SEG} segundos" in qa


def test_csat_recibe_secciones_del_manual(monkeypatch):
    store = MemoriaAuditoriaStore()
    _cargar(store, "3.1", activar=True)
    monkeypatch.setattr(csat, "obtener_store_manual", lambda: store)
    fila = {"comentario": "no veo los rechazados", "transcripcion_conversacion": ""}
    secciones, version = csat.secciones_manual_para_lote({"prueba": False}, [fila])
    assert version == "3.1" and [s["codigo"] for s in secciones] == ["1.1.1", "1.6.2"]
    assert "Validar perfil." in csat.construir_payload_lote_auditoria_ia([], secciones)

    assert csat.secciones_manual_para_lote({"prueba": True}, [fila]) == ([], "")
