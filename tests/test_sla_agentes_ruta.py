import io
import re
from datetime import date

import pytest

import tools.sla_agentes as ruta_sla
from app import app


CAUSAS = {
    "motivos": [{"nombre": "1.ª respuesta tardía", "chats": 60, "porcentaje": 100.0}],
    "bandejas": [{"nombre": "WhatsApp", "chats": 45, "porcentaje": 75.0}],
    "fechas": [{"nombre": "2026-12-01", "chats": 30, "porcentaje": 50.0}],
}


def _fila(agente, turno, total, incumplidos, cumplimiento, ponderacion, promedio_frt):
    return {
        "agente": agente,
        "turno": turno,
        "total": total,
        "incumplidos": incumplidos,
        "cumplimiento": cumplimiento,
        "ponderacion": ponderacion,
        "frt": incumplidos,
        "nrt": 0,
        "rt": 0,
        "promedio_frt": promedio_frt,
    }


def _resultado():
    return {
        "filas": [
            _fila("Ana", "Shift Leaders", 1500, 60, 96.0, 4.5, 100),
            _fila("Luis", "Tarde", 0, 0, None, None, None),
        ],
        "totales": {"total": 1500, "incumplidos": 60, "cumplimiento": 96.0, "ponderacion": 4.5, "frt": 60, "nrt": 0, "rt": 0},
        "incumplidos": [
            {
                "conversacion": 7,
                "url": "https://chatwoot.example/conversations/7",
                "agente": "Ana",
                "turno": "Shift Leaders",
                "fecha": date(2026, 12, 1),
                "frt": True,
                "nrt": False,
                "rt": False,
                "bandeja": "WhatsApp",
            }
        ],
        "por_semana": False,
        "causas": CAUSAS,
        "agentes": [
            {
                "agente": "Ana",
                "turno": "Shift Leaders",
                "total": 1500,
                "incumplidos": 60,
                "cumplimiento": 96.0,
                "ponderacion": 4.5,
                "siguiente_nota": 5,
                "faltan": 22,
                "causas": CAUSAS,
                "casos": [
                    {
                        "conversacion": 7,
                        "url": "https://chatwoot.example/conversations/7",
                        "fecha": date(2026, 12, 1),
                        "bandeja": "WhatsApp",
                        "motivos": ["1.ª respuesta tardía"],
                    }
                ],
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
    assert re.findall(r'<option value="([^"]*)"', html) == ["", "Mañana", "Tarde", "Noche", "Shift Leaders"]
    assert consultas == []


def test_consultar_muestra_filas_y_kpis(consultas):
    html = _consultar().get_data(as_text=True)

    assert len(consultas) == 1
    assert "Ana" in html and "Luis" in html
    assert "<dd>96,0 %</dd>" in html and "<dd>1500</dd>" in html
    assert 'data-orden="96.0">96,0 %<' in html
    assert "<dd>4,5</dd>" in html and 'data-orden="4.5">4,5<' in html
    assert 'data-orden="100">1 min 40 s<' in html
    assert 'data-orden="-1">—<' in html
    assert 'value="rango" checked' in html
    assert 'name="fecha_inicio" value="2026-12-01"' in html
    assert 'name="accion" value="descargar"' in html


def test_ultimos_6_meses(consultas):
    html = _consultar(periodo="6meses", fecha_inicio="", fecha_fin="").get_data(as_text=True)

    rango, _ = consultas[0]
    assert 181 <= (rango.until - rango.since) / 86400 <= 185
    assert 'value="6meses" checked' in html
    assert html.count(" checked>") == 1
    # La descarga repite las fechas ya resueltas.
    assert f'name="fecha_inicio" value="{rango.fecha.isoformat()}"' in html


def test_explica_por_que_baja_la_ponderacion(consultas):
    html = " ".join(_consultar().get_data(as_text=True).split())

    assert "Por qué baja la ponderación" in html
    assert "Le faltaron 22 chats a tiempo para subir a 5,0" in html
    assert 'href="https://chatwoot.example/conversations/7" target="_blank" rel="noopener noreferrer"' in html
    assert "Se muestran 1 de 60" in html


def test_periodo_sin_datos(monkeypatch):
    vacio = {
        "filas": [],
        "totales": {"total": 0, "incumplidos": 0, "cumplimiento": None, "ponderacion": None, "frt": 0, "nrt": 0, "rt": 0},
        "incumplidos": [],
        "por_semana": False,
        "causas": {"motivos": [], "bandejas": [], "fechas": []},
        "agentes": [],
    }
    monkeypatch.setattr(ruta_sla, "obtener_sla", lambda rango, turno="": vacio)

    html = _consultar().get_data(as_text=True)

    assert "No hay chats con SLA" in html
    assert "Por qué baja la ponderación" not in html
    assert "<dd>0</dd>" in html and "<dd>—</dd>" in html


@pytest.mark.parametrize("turno", ["Inventado", "Admin"])
def test_turno_desconocido_no_consulta(consultas, turno):
    html = _consultar(turno=turno).get_data(as_text=True)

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
