"""Panel principal: «Requiere atención» (utils/inicio_atencion.py y /inicio/atencion)."""

import threading

from app import app
from utils import inicio_atencion


def test_cada_fuente_falla_por_separado(monkeypatch):
    def rompe():
        raise RuntimeError("caído")

    monkeypatch.setattr(inicio_atencion, "CONSULTAS", {
        "nps": lambda: inicio_atencion._aviso("nps", 3, "x", "aviso"),
        "chats": rompe,
        "csat": lambda: inicio_atencion._aviso("csat", 0, "y", "ok"),
        "usuarios": lambda: inicio_atencion._aviso("usuarios", 1, "z", "alerta"),
    })
    avisos = inicio_atencion.avisos_inicio()
    assert [a["clave"] for a in avisos] == ["nps", "chats", "csat", "usuarios"]
    assert avisos[1]["tono"] == "sin_datos" and avisos[1]["estado"] == "Sin datos"
    assert avisos[0]["estado"] == "Pendiente" and avisos[3]["estado"] == "Atrasado"


def test_una_fuente_lenta_no_bloquea_el_panel(monkeypatch):
    liberar = threading.Event()
    monkeypatch.setattr(inicio_atencion, "ESPERA_MAXIMA", 0.2)
    monkeypatch.setattr(inicio_atencion, "CONSULTAS", {
        "nps": lambda: liberar.wait(5) or inicio_atencion._aviso("nps", 1, "", "aviso"),
        "chats": lambda: inicio_atencion._aviso("chats", 0, "", "ok"),
        "csat": lambda: inicio_atencion._aviso("csat", 0, "", "ok"),
        "usuarios": lambda: inicio_atencion._aviso("usuarios", 0, "", "ok"),
    })
    try:
        avisos = inicio_atencion.avisos_inicio()
    finally:
        liberar.set()
    assert avisos[0]["tono"] == "sin_datos" and "tardó" in avisos[0]["detalle"]
    assert avisos[1]["tono"] == "ok"


def test_nps_marca_atrasado_si_hay_fuera_de_plazo(monkeypatch):
    import tools.nps_sistemas as nps

    monkeypatch.setattr(nps.multiadmin_nps, "listar_todos",
                        lambda desde, hasta, claves=None: {"paripe": {"respuestas": [], "error": "timeout"}})
    monkeypatch.setattr(nps, "_detractores_con_seguimiento",
                        lambda por_sistema, lunes, filtros: ([], {"pendiente": 5, "fuera_plazo": 2}, [], ""))
    aviso = inicio_atencion.aviso_nps()
    assert aviso["valor"] == 5 and aviso["tono"] == "alerta"
    assert aviso["params"] == {"estado": "fuera_plazo"}
    assert "2 fuera de plazo" in aviso["detalle"] and "1 sistema(s) sin responder" in aviso["detalle"]


def test_nps_sin_seguimiento_guardado_es_sin_datos(monkeypatch):
    import tools.nps_sistemas as nps

    monkeypatch.setattr(nps.multiadmin_nps, "listar_todos", lambda desde, hasta, claves=None: {})
    monkeypatch.setattr(nps, "_detractores_con_seguimiento",
                        lambda por_sistema, lunes, filtros: ([], {"pendiente": 9}, [], "Falta configurar"))
    assert inicio_atencion.aviso_nps()["tono"] == "sin_datos"


def test_usuarios_activos_cuenta_sistemas_con_error(monkeypatch):
    import tools.servicios_usuarios_activos as servicio

    monkeypatch.setattr(servicio, "obtener_estado_actual_con_metadata", lambda: {
        "source": "snapshot",
        "updated_at": "09/12/2026 10:00",
        "data": [
            {"system": "Compinche", "error": None, "progress": "Listo"},
            {"system": "Paripe", "error": "timeout", "progress": "Listo"},
            {"system": "Secuaz", "error": None, "progress": "Error"},
        ],
    })
    aviso = inicio_atencion.aviso_usuarios()
    assert aviso["valor"] == 2 and aviso["tono"] == "alerta"
    assert "Paripe, Secuaz" in aviso["detalle"]


def test_usuarios_activos_sin_muestreo_es_sin_datos(monkeypatch):
    import tools.servicios_usuarios_activos as servicio

    monkeypatch.setattr(servicio, "obtener_estado_actual_con_metadata",
                        lambda: {"source": "base", "updated_at": "-", "data": []})
    assert inicio_atencion.aviso_usuarios()["tono"] == "sin_datos"


def test_chats_cuenta_los_marcados_sin_revisar(monkeypatch):
    import utils.auditoria_chats_store as store_chats

    class Store:
        def listar_lotes(self, limite=20):
            return [{"id": "l1", "etiqueta": "Semana 49", "estado": "completado"}]

        def listar_estados_chats(self, lote_id):
            return [
                {"por_revisar": True, "estado": "auditado"},
                {"por_revisar": True, "estado": "revisado"},
                {"por_revisar": True, "estado": "descartado"},
                {"por_revisar": False, "estado": "auditado"},
            ]

    monkeypatch.setattr(store_chats, "obtener_store", lambda: Store())
    aviso = inicio_atencion.aviso_chats()
    assert aviso["valor"] == 1 and aviso["tono"] == "aviso"
    assert aviso["endpoint"] == "auditoria_chats.ver_lote" and aviso["params"] == {"lote_id": "l1"}
    assert "Semana 49" in aviso["detalle"]


def test_csat_toma_la_ultima_auditoria_oficial(monkeypatch):
    import utils.auditoria_csat_store as store_csat

    class Store:
        def listar_periodos(self, limite=20, solo_oficiales=False):
            assert solo_oficiales
            return [{"id": "p1", "fecha_inicio": "2026-11-30", "fecha_fin": "2026-12-06",
                     "negativos_pendientes": 0, "csat_ajustado": 91.5}]

    monkeypatch.setattr(store_csat, "obtener_store_csat", lambda: Store())
    aviso = inicio_atencion.aviso_csat()
    assert aviso["valor"] == 0 and aviso["tono"] == "ok" and aviso["estado"] == "Al día"
    assert aviso["params"] == {"period_id": "p1"} and "91.5%" in aviso["detalle"]


def test_panel_principal_abre_sin_consultar_y_carga_aparte(monkeypatch):
    def no_consultar():
        raise AssertionError("el panel principal no debe consultar al renderizar")

    monkeypatch.setattr(inicio_atencion, "avisos_inicio", no_consultar)
    html = app.test_client().get("/").get_data(as_text=True)
    assert 'data-inicio-atencion data-url="/inicio/atencion"' in html
    assert html.count('class="atencion-card ') == 4
    assert "Cargando…" in html


def test_parcial_de_atencion(monkeypatch):
    monkeypatch.setattr(inicio_atencion, "avisos_inicio", lambda: [
        inicio_atencion._aviso("nps", 7, "2 fuera de plazo", "alerta", estado="fuera_plazo"),
    ])
    respuesta = app.test_client().get("/inicio/atencion")
    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 200
    assert respuesta.headers["Cache-Control"] == "no-store"
    assert "<html" not in html
    assert "atencion-card--alerta" in html and "Atrasado" in html
    assert 'href="/nps-sistemas/detractores?estado=fuera_plazo"' in html
