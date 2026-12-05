import os
import unittest
from unittest.mock import patch

from utils.chatwoot_reportes import (
    ChatwootClient,
    construir_rango_chatwoot_fechas,
    construir_rango_chatwoot,
    construir_rango_diario,
    construir_rango_media_noche,
    obtener_dataframe_reporte_chatwoot,
    resolver_fechas_periodo,
)


TURNOS_TEST = {
    "Oficina": ["Ana Perez"],
    "Tarde/Noche": ["Luis Gomez"],
    "Media noche": [],
}

TURNOS_MEDIA_NOCHE_TEST = {
    "Media noche": ["Ana Perez"],
}


class FakeChatwootClient:
    def __init__(self):
        self.rangos = []

    def listar_agentes(self):
        return [
            {"id": 10, "name": "Ana Perez"},
            {"id": 20, "name": "Luis Gomez"},
        ]

    def resumen_por_agente(self, rango):
        self.rangos.append(rango)
        return []

    def mensajes_salientes_por_agente(self, rango):
        self.rangos.append(rango)
        return []

    def estadisticas_llamadas(self, rango, group_by="agent"):
        self.rangos.append(rango)
        return {
            "rows": [
                {
                    "id": 10,
                    "name": "Ana Perez",
                    "callsAnswered": 8,
                    "missedCalls": 2,
                    "callMinutes": 30.5,
                    "outboundCalls": 5,
                    "outboundCallMinutes": 12.25,
                    "notes": 4,
                    "resolvedConversations": 6,
                },
                {
                    "id": 20,
                    "name": "Luis Gomez",
                    "callsAnswered": 0,
                    "missedCalls": 0,
                    "callMinutes": 0,
                    "outboundCalls": 3,
                    "outboundCallMinutes": 2.5,
                    "notes": 1,
                    "resolvedConversations": 0,
                },
            ],
            "totals": {
                "receivedCalls": 10,
                "callsAnswered": 8,
                "missedCalls": 2,
                "outboundCalls": 8,
            },
        }


class FakeSnakeCaseChatwootClient(FakeChatwootClient):
    def estadisticas_llamadas(self, rango, group_by="agent"):
        self.rangos.append(rango)
        return {
            "rows": [
                {
                    "agent_id": 10,
                    "name": "Ana Perez",
                    "calls_answered": 4,
                    "missed_calls": 1,
                    "call_minutes": 9.5,
                    "outbound_calls": 2,
                    "outbound_call_minutes": 3.25,
                }
            ],
            "totals": {
                "received_calls": 5,
                "calls_answered": 4,
                "missed_calls": 1,
                "outbound_calls": 2,
            },
        }


class FakeAlternateMissedChatwootClient(FakeChatwootClient):
    def estadisticas_llamadas(self, rango, group_by="agent"):
        self.rangos.append(rango)
        return {
            "rows": [
                {
                    "agent_id": 10,
                    "name": "Ana Perez",
                    "calls_answered": 4,
                    "calls_missed": 2,
                    "call_minutes": 9.5,
                    "outbound_calls": 2,
                    "outbound_call_minutes": 3.25,
                },
                {
                    "agent_id": 20,
                    "name": "Luis Gomez",
                    "calls_answered": 3,
                    "unattended_calls": 1,
                    "call_minutes": 8,
                    "outbound_calls": 1,
                    "outbound_call_minutes": 1.5,
                },
            ],
        }


class ChatwootReportesTests(unittest.TestCase):
    def test_construye_dataframe_compatible_con_reporte_agentes(self):
        cliente = FakeChatwootClient()
        df, metadata = obtener_dataframe_reporte_chatwoot(
            "2026-09-15",
            cliente=cliente,
            turnos_config=TURNOS_TEST,
        )

        self.assertEqual("2026-09-15", metadata["fecha"])
        self.assertEqual("Chatwoot", metadata["fuente"])
        self.assertEqual("2026-09-15 00:00:00", metadata["inicio_local"])
        self.assertEqual("2026-09-15 23:59:59", metadata["fin_local"])
        self.assertEqual(1, len(cliente.rangos))
        self.assertEqual("periodo_completo", metadata["modo_consulta"])
        self.assertEqual(2, len(df))

        ana = df[df["First Name"] == "Ana"].iloc[0]
        self.assertEqual("Perez", ana["Last Name"])
        self.assertEqual(8, ana["Calls"])
        self.assertEqual(5, ana["Outgoing calls"])
        self.assertEqual(2, ana["Missed calls"])
        self.assertEqual(1830, ana["Call seconds"])
        self.assertEqual(735, ana["Outgoing call seconds"])
        self.assertEqual("00:00:01", ana["Worktime"])

        luis = df[df["First Name"] == "Luis"].iloc[0]
        self.assertEqual(0, luis["Calls"])
        self.assertEqual(3, luis["Outgoing calls"])
        self.assertEqual(150, luis["Outgoing call seconds"])

    def test_construye_dataframe_con_respuesta_snake_case_de_chatwoot(self):
        cliente = FakeSnakeCaseChatwootClient()
        df, _metadata = obtener_dataframe_reporte_chatwoot(
            "2026-09-15",
            cliente=cliente,
            turnos_config=TURNOS_TEST,
        )

        self.assertEqual(1, len(df))
        ana = df.iloc[0]
        self.assertEqual("Ana", ana["First Name"])
        self.assertEqual("Perez", ana["Last Name"])
        self.assertEqual(4, ana["Calls"])
        self.assertEqual(2, ana["Outgoing calls"])
        self.assertEqual(1, ana["Missed calls"])
        self.assertEqual(570, ana["Call seconds"])
        self.assertEqual(195, ana["Outgoing call seconds"])

    def test_dataframe_chatwoot_reconoce_variantes_de_perdidas_sin_sumarlas_a_llamadas(self):
        cliente = FakeAlternateMissedChatwootClient()
        df, _metadata = obtener_dataframe_reporte_chatwoot(
            "2026-09-15",
            cliente=cliente,
            turnos_config=TURNOS_TEST,
        )

        ana = df[df["First Name"] == "Ana"].iloc[0]
        self.assertEqual(4, ana["Calls"])
        self.assertEqual(2, ana["Missed calls"])

        luis = df[df["First Name"] == "Luis"].iloc[0]
        self.assertEqual(3, luis["Calls"])
        self.assertEqual(1, luis["Missed calls"])

    def test_rango_diario_usa_timezone_venezuela(self):
        with patch.dict(os.environ, {"CHATWOOT_TIMEZONE": "UTC"}):
            rango = construir_rango_diario("2026-09-14")

        self.assertEqual((24 * 60 * 60) - 1, rango.until - rango.since)
        self.assertEqual("America/Caracas", rango.timezone)

    def test_rango_respeta_horas_especificas(self):
        with patch.dict(os.environ, {"CHATWOOT_TIMEZONE": "UTC"}):
            rango = construir_rango_chatwoot("2026-09-15", "08:30", "16:45")

        self.assertEqual("2026-09-15 08:30:00", rango.inicio_local)
        self.assertEqual("2026-09-15 16:45:59", rango.fin_local)
        self.assertEqual((8 * 60 * 60) + (15 * 60) + 59, rango.until - rango.since)

    def test_rango_fechas_diario_usa_inicio_y_fin(self):
        with patch.dict(os.environ, {"CHATWOOT_TIMEZONE": "UTC"}):
            rango = construir_rango_chatwoot_fechas(
                "2026-09-14",
                "2026-09-16",
                "08:00",
                "17:00",
            )

        self.assertEqual("2026-09-14 08:00:00", rango.inicio_local)
        self.assertEqual("2026-09-16 17:00:59", rango.fin_local)

    def test_periodo_rango_respeta_fechas_elegidas(self):
        inicio, fin = resolver_fechas_periodo("rango", "2026-09-10", "2026-09-12")

        self.assertEqual("2026-09-10", inicio)
        self.assertEqual("2026-09-12", fin)

    def test_rango_media_noche_usa_ventana_del_turno(self):
        with patch.dict(os.environ, {"CHATWOOT_TIMEZONE": "UTC"}):
            rango = construir_rango_media_noche("2026-09-15")

        self.assertEqual("2026-09-14 21:00:00", rango.inicio_local)
        self.assertEqual("2026-09-15 06:30:59", rango.fin_local)
        self.assertEqual((9 * 60 * 60) + (30 * 60) + 59, rango.until - rango.since)

    def test_rango_media_noche_permite_fin_corto(self):
        with patch.dict(os.environ, {"CHATWOOT_TIMEZONE": "UTC"}):
            rango = construir_rango_media_noche("2026-09-15", "05:30")

        self.assertEqual("2026-09-14 21:00:00", rango.inicio_local)
        self.assertEqual("2026-09-15 05:30:59", rango.fin_local)

    def test_dataframe_chatwoot_puede_usar_rango_media_noche(self):
        cliente = FakeChatwootClient()
        _df, metadata = obtener_dataframe_reporte_chatwoot(
            "2026-09-15",
            cliente=cliente,
            tipo_rango="media_noche",
            turnos_config=TURNOS_MEDIA_NOCHE_TEST,
        )

        self.assertEqual("media_noche", metadata["tipo_rango"])
        self.assertEqual("2026-09-14 21:00:00", cliente.rangos[0].inicio_local)
        self.assertEqual("2026-09-14 23:59:59", cliente.rangos[0].fin_local)
        self.assertEqual("2026-09-15 00:00:00", cliente.rangos[1].inicio_local)
        self.assertEqual("2026-09-15 06:30:59", cliente.rangos[1].fin_local)

    def test_dataframe_diario_ignora_hora_fin_de_media_noche(self):
        cliente = FakeChatwootClient()
        _df, _metadata = obtener_dataframe_reporte_chatwoot(
            "2026-09-14",
            cliente=cliente,
            tipo_rango="diario",
            periodo_fechas="rango",
            fecha_fin_texto="2026-09-14",
            hora_fin_texto="05:30",
            turnos_config=TURNOS_TEST,
        )

        self.assertEqual("2026-09-14 00:00:00", cliente.rangos[0].inicio_local)
        self.assertEqual("2026-09-14 23:59:59", cliente.rangos[0].fin_local)

    def test_dataframe_chatwoot_rango_media_noche_consulta_cada_fecha(self):
        cliente = FakeChatwootClient()
        df, metadata = obtener_dataframe_reporte_chatwoot(
            "2026-09-14",
            cliente=cliente,
            tipo_rango="media_noche",
            fecha_fin_texto="2026-09-15",
            turnos_config=TURNOS_MEDIA_NOCHE_TEST,
        )

        self.assertEqual(4, len(cliente.rangos))
        self.assertEqual(4, metadata["cantidad_rangos"])
        self.assertEqual("2026-09-13 21:00:00", cliente.rangos[0].inicio_local)
        self.assertEqual("2026-09-15 06:30:59", cliente.rangos[3].fin_local)
        self.assertEqual(4, len(df))

    def test_rango_rechaza_fin_antes_de_inicio(self):
        with patch.dict(os.environ, {"CHATWOOT_TIMEZONE": "UTC"}):
            with self.assertRaises(ValueError):
                construir_rango_chatwoot("2026-09-15", "18:00", "08:00")

    def test_call_stats_usa_endpoint_custom(self):
        class CapturingClient(ChatwootClient):
            def __init__(self):
                super().__init__(
                    base_url="https://chat.mybrandpatch.com",
                    account_id="2",
                    api_token="token",
                )
                self.path = None

            def get(self, path, params=None):
                self.path = path
                return {"rows": []}

        cliente = CapturingClient()
        rango = construir_rango_chatwoot("2026-09-14", "08:00", "09:00")
        cliente.estadisticas_llamadas(rango)

        self.assertEqual("/custom/api/v1/accounts/2/call_stats", cliente.path)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Auditoría de chats: conversaciones y mensajes
# ---------------------------------------------------------------------------


class _RespuestaJson:
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code
        self.text = ""
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._data


def _cliente_prueba():
    return ChatwootClient(base_url="https://chat.test", account_id="2", api_token="token")


def test_conversaciones_de_agente_usa_filter_y_filtra_rango():
    llamadas = []
    since, until = 1762747200, 1763351999  # 2025-11-10 00:00 a 2025-11-16 23:59 (UTC-4)
    respuesta = {
        "meta": {"all_count": 3},
        "payload": [
            {"id": 11, "created_at": since + 100},
            {"id": 12, "created_at": until + 10},
            {"id": 13, "created_at": until - 100},
        ],
    }

    def post_falso(url, headers=None, json=None, params=None, timeout=None):
        llamadas.append({"url": url, "json": json, "params": params})
        return _RespuestaJson(respuesta)

    with patch("utils.chatwoot_reportes.requests.post", post_falso):
        conversaciones = _cliente_prueba().conversaciones_de_agente(7, since, until, page=2)

    # El filtro de fechas de Chatwoot es estricto y por día: se amplía un día por lado
    # y el recorte exacto por epoch lo hace el motor.
    assert [c["id"] for c in conversaciones] == [11, 12, 13]
    assert llamadas[0]["url"] == "https://chat.test/api/v1/accounts/2/conversations/filter"
    assert llamadas[0]["params"] == {"page": 2}
    filtros = llamadas[0]["json"]["payload"]
    assert filtros[0]["attribute_key"] == "assignee_id"
    assert filtros[0]["values"] == [7]
    assert [f["attribute_key"] for f in filtros[1:]] == ["created_at", "created_at"]
    assert filtros[1]["values"] == ["2025-11-09"]
    assert filtros[2]["values"] == ["2025-11-18"]


def test_mensajes_de_conversacion_pagina_con_before():
    paginas = [
        {"payload": [{"id": 30, "created_at": 3}, {"id": 31, "created_at": 4}]},
        {"payload": [{"id": 10, "created_at": 1}, {"id": 11, "created_at": 2}]},
        {"payload": []},
    ]
    llamadas = []

    def get_falso(url, headers=None, params=None, timeout=None):
        llamadas.append(dict(params or {}))
        return _RespuestaJson(paginas[len(llamadas) - 1])

    with patch("utils.chatwoot_reportes.requests.get", get_falso):
        mensajes = _cliente_prueba().mensajes_de_conversacion(99)

    assert [m["id"] for m in mensajes] == [10, 11, 30, 31]
    assert llamadas == [{}, {"before": 30}, {"before": 10}]


def test_conversacion_lee_el_detalle():
    urls = []

    def get_falso(url, headers=None, params=None, timeout=None):
        urls.append(url)
        return _RespuestaJson({"id": 99, "meta": {"assignee": {"id": 20, "name": "Ana"}}})

    with patch("utils.chatwoot_reportes.requests.get", get_falso):
        conversacion = _cliente_prueba().conversacion(99)

    assert conversacion["meta"]["assignee"]["id"] == 20
    assert urls == ["https://chat.test/api/v1/accounts/2/conversations/99"]


def test_url_conversacion():
    assert _cliente_prueba().url_conversacion(5) == "https://chat.test/app/accounts/2/conversations/5"


def test_listar_bandejas():
    def get_falso(url, headers=None, params=None, timeout=None):
        assert url == "https://chat.test/api/v1/accounts/2/inboxes"
        return _RespuestaJson({"payload": [{"id": 3, "name": "WhatsApp", "channel_type": "Channel::Whatsapp"}]})

    with patch("utils.chatwoot_reportes.requests.get", get_falso):
        assert _cliente_prueba().listar_bandejas() == [{"id": 3, "name": "WhatsApp", "channel_type": "Channel::Whatsapp"}]


def test_conversaciones_de_agente_filtra_por_bandejas():
    llamadas = []

    def post_falso(url, headers=None, json=None, params=None, timeout=None):
        llamadas.append(json)
        return _RespuestaJson({"payload": []})

    with patch("utils.chatwoot_reportes.requests.post", post_falso):
        _cliente_prueba().conversaciones_de_agente(7, 1762747200, 1763351999, inbox_ids=[3, 5])

    filtros = llamadas[0]["payload"]
    bandeja = [f for f in filtros if f["attribute_key"] == "inbox_id"]
    assert bandeja and bandeja[0]["values"] == [3, 5] and bandeja[0]["filter_operator"] == "equal_to"
    assert "query_operator" not in filtros[-1]
    assert all("query_operator" in f for f in filtros[:-1])


def test_conversaciones_en_rango_sin_assignee():
    llamadas = []

    def post_falso(url, headers=None, json=None, params=None, timeout=None):
        llamadas.append({"url": url, "json": json, "params": params})
        return _RespuestaJson({"payload": [{"id": 1}]})

    with patch("utils.chatwoot_reportes.requests.post", post_falso):
        conversaciones = _cliente_prueba().conversaciones_en_rango(1762747200, 1763351999, page=3)

    assert conversaciones == [{"id": 1}]
    assert llamadas[0]["params"] == {"page": 3}
    filtros = llamadas[0]["json"]["payload"]
    assert all(f["attribute_key"] != "assignee_id" for f in filtros)
    assert [f["values"] for f in filtros] == [["2025-11-09"], ["2025-11-18"]]
    assert "query_operator" not in filtros[-1]
