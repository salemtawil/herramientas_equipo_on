import io
from datetime import datetime, timedelta, timezone

import pytest

import tools.sla_agentes as ruta_sla
from app import app

CARACAS = timezone(timedelta(hours=-4))


def _fila(agente, turno, total, incumplidos, cumplimiento, promedio_frt):
    return {
        "agente": agente,
        "turno": turno,
        "total": total,
        "incumplidos": incumplidos,
        "cumplimiento": cumplimiento,
        "frt": incumplidos,
        "nrt": 0,
        "rt": 0,
        "promedio_frt": promedio_frt,
    }


def _resultado():
    return {
        "filas": [
            _fila("Ana", "Sin asignar", 1500, 60, 96.0, 100),
            _fila("Chats sin agente asignado", "", 0, 0, None, None),
        ],
        "totales": {"total": 1500, "incumplidos": 60, "cumplimiento": 96.0, "frt": 60, "nrt": 0, "rt": 0},
        "incumplidos": [
            {
                "conversacion": 7,
                "url": "https://chatwoot.example/conversations/7",
                "agente": "Ana",
                "turno": "Sin asignar",
                "fecha": datetime(2026, 12, 1, 10, 0, tzinfo=CARACAS),
                "frt": True,
                "nrt": False,
                "rt": False,
            }
        ],
    }


@pytest.fixture
def consultas(monkeypatch):
    llamadas = []

    def falso(rango, turno="", cliente=None, turnos_config=None):
        llamadas.append((rango, turno))
        return _resultado()

    monkeypatch.setattr(ruta_sla, "obtener_sla", falso)
    return llamadas


def _consultar(**campos):
    datos = {"accion": "consultar", "periodo": "rango", "fecha_inicio": "2026-12-01", "fecha_fin": "2026-12-03", "turno": ""}
    datos.update(campos)
    return app.test_client().post("/sla-agentes", data=datos)


def test_get_no_consulta(consultas):
    respuesta = app.test_client().get("/sla-agentes")

    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 200
    assert 'value="ayer" checked' in html
    assert "Todos los turnos" in html and "Sin turno" in html
    assert consultas == []


def test_consultar_muestra_filas_y_kpis(consultas):
    html = _consultar().get_data(as_text=True)

    assert len(consultas) == 1
    assert "Ana" in html and "Chats sin agente asignado" in html
    assert "<dd>96,0 %</dd>" in html and "<dd>1500</dd>" in html
    assert 'data-orden="96.0">96,0 %<' in html
    assert 'data-orden="100">1 min 40 s<' in html
    assert 'data-orden="-1">—<' in html
    assert 'value="rango" checked' in html
    assert 'name="fecha_inicio" value="2026-12-01"' in html
    assert 'name="accion" value="descargar"' in html


def test_periodo_sin_datos(monkeypatch):
    vacio = {
        "filas": [],
        "totales": {"total": 0, "incumplidos": 0, "cumplimiento": None, "frt": 0, "nrt": 0, "rt": 0},
        "incumplidos": [],
    }
    monkeypatch.setattr(ruta_sla, "obtener_sla", lambda rango, turno="": vacio)

    html = _consultar().get_data(as_text=True)

    assert "No hay chats con SLA" in html
    assert "<dd>0</dd>" in html and "<dd>—</dd>" in html


def test_turno_desconocido_no_consulta(consultas):
    html = _consultar(turno="Inventado").get_data(as_text=True)

    assert "El turno elegido no existe" in html
    assert consultas == []


@pytest.mark.parametrize("accion", ["consultar", "descargar"])
def test_error_visible(monkeypatch, accion):
    def falla(rango, turno=""):
        raise KeyError("secreto")

    monkeypatch.setattr(ruta_sla, "obtener_sla", falla)

    respuesta = _consultar(accion=accion)

    html = respuesta.get_data(as_text=True)
    assert respuesta.status_code == 200
    assert "No se pudo consultar el SLA." in html
    assert "secreto" not in html


def test_descargar_excel(consultas):
    respuesta = _consultar(accion="descargar")

    assert respuesta.status_code == 200
    assert respuesta.mimetype == ruta_sla.MIMETYPE_EXCEL
    assert "SLA_agentes_2026-12-01_2026-12-03.xlsx" in respuesta.headers["Content-Disposition"]
    assert io.BytesIO(respuesta.data).read(2) == b"PK"


@pytest.mark.parametrize("ruta", ["/", "/sla-agentes"])
def test_aparece_en_navegacion_e_inicio(ruta):
    html = app.test_client().get(ruta).get_data(as_text=True)

    assert 'href="/sla-agentes"' in html
    assert "SLA de agentes" in html
