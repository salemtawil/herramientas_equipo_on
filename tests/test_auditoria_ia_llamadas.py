import random

import pytest

from utils import auditoria_ia_llamadas as aia
from utils.multiadmin_llamadas import MultiadminLlamadasError

TZ = "America/Caracas"
DIA_MS = 86400 * 1000


def item(n, duracion=300, creada=1796100000000):
    return {
        "recordKey": f"Agente#c{n}#1",
        "callId": f"c{n}",
        "ticketId": 1000 + n,
        "agentNumber": f"Agente {n}",
        "createdAt": creada + n,
        "durationSec": duracion,
        "metadata": {"callType": "entrante"},
        "analytics": {"issueType": "Pago"},
        "scores": {"overall": 80},
    }


def detalle(criterios=2):
    return {
        "rubric": {
            "items": [
                {"name": f"Criterio {i}", "weightPct": 50, "percentScore": 70 + i, "notes": f"Nota {i}"}
                for i in range(criterios)
            ]
        },
        "coaching": {"topWins": ["Saludo"], "topImprovements": ["Cierre"], "nextActions": ["Practicar"]},
    }


class MultiadminFalso:
    def __init__(self, por_dia, detalles=None):
        self.por_dia = list(por_dia)
        self.detalles = detalles or {}
        self.listados = []

    def listar_llamadas(self, desde_ms, hasta_ms):
        self.listados.append((desde_ms, hasta_ms))
        indice = (desde_ms - self.inicio) // DIA_MS
        return self.por_dia[indice] if indice < len(self.por_dia) else []

    def detalle_llamada(self, call_id, record_key):
        valor = self.detalles.get(call_id, detalle())
        if isinstance(valor, Exception):
            raise valor
        return valor


def falso(por_dia, detalles=None):
    m = MultiadminFalso(por_dia, detalles)
    m.inicio = 1796097600000
    return m


def test_validar_formulario_convierte_fechas_en_ms_de_la_zona():
    assert aia.validar_formulario("2026-12-01", "2026-12-01", "50", TZ) == (1796097600000, 1796183999999, 50)


@pytest.mark.parametrize(
    "desde,hasta,cantidad",
    [
        ("2026-12-05", "2026-12-01", "50"),
        ("2026-11-01", "2026-12-02", "50"),
        ("", "2026-12-01", "50"),
        ("2026-12-01", "2026-12-01", "0"),
        ("2026-12-01", "2026-12-01", "101"),
        ("2026-12-01", "2026-12-01", "abc"),
    ],
)
def test_validar_formulario_rechaza(desde, hasta, cantidad):
    with pytest.raises(aia.FormularioInvalido):
        aia.validar_formulario(desde, hasta, cantidad, TZ)


def test_generar_muestra_pide_dia_por_dia_y_excluye_sin_conversacion():
    dias = [[item(d * 10), item(d * 10 + 1, duracion=30)] for d in range(3)]
    m = falso(dias)
    resultado = aia.generar_muestra(1796097600000, 1796097600000 + 3 * DIA_MS - 1, 50, m, random.Random(1))
    assert resultado["total_rango"] == 6
    assert resultado["elegibles"] == 3
    assert len(m.listados) == 3
    assert len(resultado["llamadas"]) == 3


def test_generar_muestra_toma_cantidad_al_azar():
    m = falso([[item(n) for n in range(10)]])
    resultado = aia.generar_muestra(1796097600000, 1796183999999, 4, m, random.Random(1))
    claves = [l["record_key"] for l in resultado["llamadas"]]
    assert len(claves) == 4 and len(set(claves)) == 4


def test_generar_muestra_con_menos_elegibles_que_cantidad_usa_todas():
    m = falso([[item(n) for n in range(3)]])
    resultado = aia.generar_muestra(1796097600000, 1796183999999, 50, m, random.Random(1))
    assert len(resultado["llamadas"]) == 3


def test_detalle_fallido_o_sin_rubrica_se_omite():
    detalles = {"c0": MultiadminLlamadasError("caído"), "c1": {"rubric": {"items": []}}}
    m = falso([[item(n) for n in range(4)]], detalles)
    resultado = aia.generar_muestra(1796097600000, 1796183999999, 50, m, random.Random(1))
    assert resultado["fallidas"] == 2
    assert {l["linea"] for l in resultado["llamadas"]} == {"c2", "c3"}


def test_filas_tickets_una_fila_por_llamada():
    m = falso([[item(1)]])
    llamadas = aia.generar_muestra(1796097600000, 1796183999999, 5, m, random.Random(1))["llamadas"]
    filas = aia.filas_tickets(llamadas, "María", TZ)
    assert len(filas) == 1
    assert len(filas[0]) == len(aia.ENCABEZADOS)
    fila = dict(zip(aia.ENCABEZADOS, filas[0]))
    assert fila["Ticket"] == 1001
    assert fila["Fecha"] == "01/12/2026 00:40"
    assert fila["Nota IA %"] == 80.0
    assert fila["Valoración IA"] == "Neutral"
    assert "Criterio" not in aia.ENCABEZADOS
    assert aia.ENCABEZADOS[-4:] == ["Valoración revisor", "¿La IA auditó bien?", "Comentario", "Revisor"]
    assert fila["Valoración revisor"] == "" and fila["¿La IA auditó bien?"] == "" and fila["Comentario"] == ""
    assert fila["Revisor"] == "María"


@pytest.mark.parametrize(
    "puntaje, esperado",
    [(100, "Bien"), (85, "Bien"), (84.9, "Neutral"), (75, "Neutral"), (74.9, "Mal"), (0, "Mal"), (None, "")],
)
def test_valoracion_ia_usa_los_rangos(puntaje, esperado):
    assert (aia.BIEN_DESDE, aia.NEUTRAL_DESDE) == (85, 75)
    assert aia.valoracion_ia(puntaje) == esperado


def test_filas_detalle_una_fila_por_criterio():
    m = falso([[item(1)]])
    llamadas = aia.generar_muestra(1796097600000, 1796183999999, 5, m, random.Random(1))["llamadas"]
    filas = aia.filas_detalle(llamadas)
    assert aia.ENCABEZADOS_DETALLE == ["Ticket", "Agente", "Criterio", "Peso %", "Nota IA %", "Justificación IA"]
    assert len(filas) == 2
    assert filas[0][:3] == [1001, "Agente 1", "Criterio 0"]
    assert filas[0][4] == 70


def test_filas_coaching_una_fila_por_llamada():
    m = falso([[item(1)]])
    llamadas = aia.generar_muestra(1796097600000, 1796183999999, 5, m, random.Random(1))["llamadas"]
    filas = aia.filas_coaching(llamadas)
    assert filas == [[1001, "Agente 1", "Saludo", "Cierre", "Practicar"]]


def test_nombre_hoja():
    assert aia.nombre_hoja("2026-12-01", "2026-12-05", "María") == "Auditoría IA llamadas 01/12–05/12 · María"
    assert aia.nombre_hoja("2026-12-01", "2026-12-05", "") == "Auditoría IA llamadas 01/12–05/12"


class RespuestaPost:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("sin json")
        return self._data


URL_WEBHOOK = "https://script.google.com/macros/s/secreto/exec"


def test_enviar_sin_url_lanza_runtimeerror(monkeypatch):
    monkeypatch.delenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL", raising=False)
    assert not aia.webhook_configurado()
    with pytest.raises(RuntimeError, match="AUDITORIA_IA_LLAMADAS_WEBHOOK_URL"):
        aia.enviar_a_sheets("Hoja", [], [], [], [], post=lambda *a, **k: None)


def test_enviar_manda_payload_y_devuelve_url(monkeypatch):
    monkeypatch.setenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL", URL_WEBHOOK)
    monkeypatch.setenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN", "tok")
    enviados = []

    def post(url, json=None, timeout=None):
        enviados.append((url, json))
        return RespuestaPost(200, {"ok": True, "spreadsheet_url": "https://x"})

    assert aia.webhook_configurado()
    assert aia.enviar_a_sheets("Hoja", [[1]], [[3]], [[2]], ["Ana"], post=post) == "https://x"
    url, payload = enviados[0]
    assert url == URL_WEBHOOK
    assert payload["webhook_token"] == "tok"
    assert payload["sheet_name"] == "Hoja"
    assert payload["headers"] == aia.ENCABEZADOS and payload["rows"] == [[1]]
    assert payload["coaching_headers"] == aia.ENCABEZADOS_COACHING and payload["coaching_rows"] == [[2]]
    assert payload["detail_headers"] == aia.ENCABEZADOS_DETALLE and payload["detail_rows"] == [[3]]
    assert payload["thresholds"] == {"bien_desde": 85, "neutral_desde": 75}
    assert "assignment_rows" not in payload
    assert payload["reviewer_options"] == ["Ana"]


@pytest.mark.parametrize(
    "respuesta",
    [RespuestaPost(403), RespuestaPost(404), RespuestaPost(500), RespuestaPost(200), RespuestaPost(200, {"ok": False})],
)
def test_enviar_error_no_expone_url(monkeypatch, respuesta):
    monkeypatch.setenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL", URL_WEBHOOK)
    monkeypatch.setenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN", "tok")
    with pytest.raises(RuntimeError) as error:
        aia.enviar_a_sheets("Hoja", [], [], [], [], post=lambda *a, **k: respuesta)
    assert "secreto" not in str(error.value)


def test_enviar_fallo_de_conexion_no_expone_url(monkeypatch):
    import requests

    monkeypatch.setenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL", URL_WEBHOOK)
    monkeypatch.setenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN", "tok")

    def post(url, **kwargs):
        raise requests.exceptions.ConnectionError(url)

    with pytest.raises(RuntimeError) as error:
        aia.enviar_a_sheets("Hoja", [], [], [], [], post=post)
    assert "secreto" not in str(error.value)


def test_csv_bytes_empieza_con_bom_y_encabezados():
    contenido = aia.csv_bytes([[1, "Ana"] + [""] * (len(aia.ENCABEZADOS) - 2)])
    assert contenido.startswith("\ufeff".encode("utf-8"))
    texto = contenido.decode("utf-8-sig").splitlines()
    assert texto[0] == ",".join(aia.ENCABEZADOS)
    assert texto[1].startswith("1,Ana")


def test_revisores_disponibles_usa_shift_leaders_y_admin_sin_compinche():
    turnos = {
        "Oficina": ["Pedro"],
        "Admin": ["Daniel", "Compinche", "Admin Compinche", "Andrea", "Ronald Admin", "cristhian admin"],
        "Shift Leaders": ["Gaby", "Adriana", "Daniel"],
    }
    assert aia.revisores_disponibles(turnos) == ["Adriana", "Andrea", "Daniel", "Gaby"]
    assert aia.revisores_disponibles({}) == []
