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


def test_filas_criterios_una_fila_por_criterio():
    m = falso([[item(1)]])
    llamadas = aia.generar_muestra(1796097600000, 1796183999999, 5, m, random.Random(1))["llamadas"]
    filas = aia.filas_criterios(llamadas, "María", TZ)
    assert len(filas) == 2
    fila = dict(zip(aia.ENCABEZADOS, filas[0]))
    assert len(filas[0]) == len(aia.ENCABEZADOS)
    assert fila["Ticket"] == 1001
    assert fila["Criterio"] == "Criterio 0"
    assert fila["Nota IA %"] == 70
    assert fila["Fecha"] == "01/12/2026 00:40"
    assert fila["Nota humana %"] == "" and fila["¿De acuerdo con la IA?"] == "" and fila["Comentario"] == ""
    assert fila["Revisor"] == "María"


def test_filas_coaching_una_fila_por_llamada():
    m = falso([[item(1)]])
    llamadas = aia.generar_muestra(1796097600000, 1796183999999, 5, m, random.Random(1))["llamadas"]
    filas = aia.filas_coaching(llamadas)
    assert filas == [[1001, "Agente 1", "Saludo", "Cierre", "Practicar"]]


def test_nombre_hoja():
    assert aia.nombre_hoja("2026-12-01", "2026-12-05", "María") == "Auditoría IA llamadas 01/12–05/12 · María"
    assert aia.nombre_hoja("2026-12-01", "2026-12-05", "") == "Auditoría IA llamadas 01/12–05/12"
