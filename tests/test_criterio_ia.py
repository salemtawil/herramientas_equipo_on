"""Cada auditoría con IA muestra con qué criterio (versión del manual o pauta) audita."""

from test_auditoria_pauta import MANUAL_MD

from app import app
from utils import auditoria_pauta as pautas
from utils.auditoria_chats_manual import secciones_desde_archivo
from utils.auditoria_chats_store import MemoriaAuditoriaStore


def _store(con_rubrica=True):
    pautas._CACHE_RUBRICAS.clear()
    store = MemoriaAuditoriaStore()
    if con_rubrica:
        store.guardar_manual("1.5", secciones_desde_archivo("m.md", MANUAL_MD.encode("utf-8")))
        store.registrar_version_manual("1.5", "m.md", 20, 2000)
        store.activar_version_manual("1.5")
    else:
        store.guardar_manual("3.0", [{"codigo": "1.1.1", "titulo": "Atención", "texto": "x", "orden": 0}])
        store.registrar_version_manual("3.0", "m.pdf", 1, 1)
        store.activar_version_manual("3.0")
    return store


def test_criterio_vigente_para_chats_y_csat():
    store = _store()
    assert pautas.criterio_vigente(store, "chats") == {
        "nombre": "Manual 1.5", "detalle": "rúbrica del manual (3 criterios, 6 verificaciones)"
    }
    assert pautas.criterio_vigente(store, "csat")["detalle"].startswith("atribución de negativos")
    viejo = _store(con_rubrica=False)
    sin_rubrica = pautas.criterio_vigente(viejo, "chats")
    assert sin_rubrica["nombre"] == "Manual 3.0 sin rúbrica válida" and sin_rubrica["valido"] is False
    assert pautas.criterio_vigente(viejo, "csat")["nombre"] == "Criterios del equipo"
    assert pautas.criterio_vigente(MemoriaAuditoriaStore(), "chats")["nombre"] == "Sin manual activo"


def test_criterio_de_lote():
    rubrica = pautas.rubrica_desde_secciones(secciones_desde_archivo("m.md", MANUAL_MD.encode("utf-8")), "1.5")
    lote = {"pauta_version": "MANUAL", "alcance_detalle": {"manual_version": "1.5", "rubrica": rubrica}}
    assert pautas.criterio_de_lote(lote)["nombre"] == "Manual 1.5"
    assert pautas.criterio_de_lote({"pauta_version": "QA-1.1", "alcance_detalle": {"manual_version": "3.0"}}) == {
        "nombre": "QA-1.1", "detalle": "con secciones del manual 3.0"
    }
    assert pautas.criterio_de_lote({"pauta_version": "1"})["nombre"] == "Pauta v1"


def test_pantalla_csat_en_modo_prueba_muestra_el_criterio_sin_consultar_supabase():
    html = app.test_client().get("/auditoria-csat?prueba=1").get_data(as_text=True)
    assert "Las auditorías nuevas usan" in html and "en Modo prueba la IA no consulta el manual" in html
