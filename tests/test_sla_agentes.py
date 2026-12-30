import random
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from openpyxl import load_workbook

from utils.chatwoot_reportes import ChatwootClient, construir_rango_chatwoot_fechas
from utils.sla_agentes import (
    SIN_AGENTE,
    TODOS,
    crear_excel,
    formatear_duracion,
    obtener_sla,
    resolver_rango,
    turnos_disponibles,
)


TURNOS_TEST = {"Mañana": ["Ana Perez"], "Tarde": ["Luis Gomez"]}
RANGO = construir_rango_chatwoot_fechas("2026-03-01", "2026-03-02")
CREADO = 1772391600  # 2026-03-01 15:00 en Caracas


def chat(sla_id, agente=None, eventos=("frt",), creado=CREADO):
    conversacion = {"id": 1000 + sla_id, "contact": {"name": "Cliente Secreto", "phone_number": "+580000"}}
    if agente:
        conversacion["assignee"] = {"id": agente[0], "name": agente[1]}
    return {
        "applied_sla": {"id": sla_id, "created_at": creado},
        "conversation": conversacion,
        "sla_events": [{"event_type": evento} for evento in eventos],
    }


ANA = (10, "Ana Perez")
LUIS = (20, "Luis Gomez")


class FakeChatwootClient:
    def __init__(self, chats=None, totales=None, total_cuenta=0, agentes=None, resumen=None):
        self.chats = chats or []
        self.totales = totales or {}
        self.total_cuenta = total_cuenta
        self.agentes = agentes if agentes is not None else [{"id": 10, "name": "Ana Perez"}, {"id": 20, "name": "Luis Gomez"}]
        self.resumen = resumen or []
        self.tramos_pedidos = []
        self.metricas_pedidas = []

    def listar_agentes(self):
        return self.agentes

    def resumen_por_agente(self, rango):
        return self.resumen

    def metricas_sla(self, rango, agente_id=None):
        self.metricas_pedidas.append(agente_id)
        total = self.total_cuenta if agente_id is None else self.totales.get(agente_id, 0)
        return {"total_applied_slas": total, "number_of_sla_misses": 0}

    def sla_incumplidos(self, rango):
        """Como Chatwoot: 25 filas como máximo y sin un orden fijo."""
        self.tramos_pedidos.append((rango.since, rango.until))
        en_rango = [c for c in self.chats if rango.since <= c["applied_sla"]["created_at"] <= rango.until]
        return {"payload": random.sample(en_rango, min(25, len(en_rango))), "meta": {"count": len(en_rango)}}

    def url_conversacion(self, conversation_id):
        return f"https://chat.test/app/accounts/2/conversations/{conversation_id}"


def cliente_base(**extra):
    datos = dict(
        chats=[
            chat(1, ANA, ("frt", "nrt", "nrt")),
            chat(2, ANA, ("rt",)),
            chat(3, LUIS, ("nrt",)),
            chat(4, None, ("frt",)),
        ],
        totales={10: 8, 20: 4},
        total_cuenta=15,
        resumen=[{"id": 10, "avg_first_response_time": 100.0}, {"id": 20, "avg_first_response_time": None}],
    )
    datos.update(extra)
    return FakeChatwootClient(**datos)


def consultar(cliente, turno=TODOS):
    return obtener_sla(RANGO, turno, cliente=cliente, turnos_config=TURNOS_TEST)


class ObtenerSlaTests(unittest.TestCase):
    def test_cifras_por_agente_y_tipos(self):
        ana, luis, sin_agente = consultar(cliente_base())["filas"]

        self.assertEqual(
            ana,
            {
                "agente": "Ana Perez",
                "turno": "Mañana",
                "total": 8,
                "incumplidos": 2,
                "cumplimiento": 75.0,
                "frt": 1,
                "nrt": 1,
                "rt": 1,
                "promedio_frt": 100.0,
            },
        )
        self.assertEqual((luis["agente"], luis["turno"], luis["incumplidos"]), ("Luis Gomez", "Tarde", 1))
        self.assertIsNone(luis["promedio_frt"])
        self.assertEqual(sin_agente["agente"], SIN_AGENTE)

    def test_total_cuadra_con_la_cuenta_y_sin_agente_al_final(self):
        resultado = consultar(cliente_base())
        sin_agente = resultado["filas"][-1]

        self.assertEqual((sin_agente["turno"], sin_agente["total"], sin_agente["incumplidos"]), ("", 3, 1))
        self.assertEqual(
            resultado["totales"],
            {"total": 15, "incumplidos": 4, "cumplimiento": (15 - 4) / 15 * 100, "frt": 2, "nrt": 2, "rt": 1},
        )

    def test_detalle_de_incumplidos(self):
        item = consultar(cliente_base())["incumplidos"][0]

        self.assertEqual(item["conversacion"], 1001)
        self.assertEqual(item["url"], "https://chat.test/app/accounts/2/conversations/1001")
        self.assertEqual((item["agente"], item["turno"]), ("Ana Perez", "Mañana"))
        self.assertEqual(item["fecha"].strftime("%Y-%m-%d %H:%M"), "2026-03-01 15:00")
        self.assertEqual(item["fecha"].utcoffset(), timedelta(hours=-4))
        self.assertEqual((item["frt"], item["nrt"], item["rt"]), (True, True, False))
        self.assertNotIn("contact", item)

    def test_filtro_por_turno_sin_fila_de_sin_agente(self):
        cliente = cliente_base()
        resultado = consultar(cliente, "Tarde")

        self.assertEqual([f["agente"] for f in resultado["filas"]], ["Luis Gomez"])
        self.assertEqual([i["agente"] for i in resultado["incumplidos"]], ["Luis Gomez"])
        self.assertEqual(resultado["totales"]["total"], 4)
        self.assertEqual(cliente.metricas_pedidas, [20])

    def test_mas_de_25_no_pierde_ni_repite_aunque_chatwoot_no_ordene(self):
        # Casi todos en una hora: obliga a partir más de una vez el mismo tramo.
        chats = [chat(i, ANA, creado=CREADO + i * 10) for i in range(1, 301)]
        chats += [chat(1000 + i, ANA, creado=RANGO.since + i * 3000) for i in range(20)]
        cliente = FakeChatwootClient(chats=chats, totales={10: 400}, total_cuenta=400)
        resultado = consultar(cliente)

        self.assertEqual(len({i["conversacion"] for i in resultado["incumplidos"]}), 320)
        self.assertEqual(resultado["filas"][0]["incumplidos"], 320)

    def test_lista_incompleta_es_error(self):
        # Más de 25 en el mismo segundo no se pueden separar: mejor un error que cifras parciales.
        cliente = FakeChatwootClient(chats=[chat(i, ANA) for i in range(1, 41)], totales={10: 40}, total_cuenta=40)
        with self.assertRaisesRegex(RuntimeError, "incompleta"):
            consultar(cliente)

    def test_agente_borrado_usa_el_nombre_del_chat(self):
        cliente = FakeChatwootClient(chats=[chat(1, (99, "Marta Borrada"))], totales={99: 2}, total_cuenta=2)
        filas = consultar(cliente)["filas"]

        self.assertEqual([(f["agente"], f["turno"], f["total"]) for f in filas], [("Marta Borrada", "Sin asignar", 2)])

    def test_sin_agente_nunca_menor_que_sus_incumplidos(self):
        cliente = FakeChatwootClient(chats=[chat(1), chat(2)], totales={10: 3}, total_cuenta=3)
        sin_agente = consultar(cliente)["filas"][-1]

        self.assertEqual((sin_agente["total"], sin_agente["incumplidos"], sin_agente["cumplimiento"]), (2, 2, 0.0))

    def test_periodo_sin_chats(self):
        resultado = consultar(FakeChatwootClient())

        self.assertEqual(resultado["filas"], [])
        self.assertEqual(resultado["incumplidos"], [])
        self.assertEqual(
            resultado["totales"],
            {"total": 0, "incumplidos": 0, "cumplimiento": None, "frt": 0, "nrt": 0, "rt": 0},
        )

    def test_un_error_se_propaga(self):
        cliente = cliente_base()
        with patch.object(cliente, "metricas_sla", side_effect=RuntimeError("caido")):
            with self.assertRaises(RuntimeError):
                consultar(cliente)

    def test_turnos_disponibles(self):
        self.assertEqual(turnos_disponibles(TURNOS_TEST), ["Mañana", "Tarde", "Sin asignar"])


class ResolverRangoTests(unittest.TestCase):
    def test_31_dias_pasa_y_32_falla(self):
        rango = resolver_rango("rango", "2026-03-01", "2026-03-31")
        self.assertEqual(rango.inicio_local, "2026-03-01 00:00:00")
        self.assertEqual(rango.fin_local, "2026-03-31 23:59:59")
        with self.assertRaisesRegex(ValueError, "31 días"):
            resolver_rango("rango", "2026-03-01", "2026-04-01")

    def test_hoy_y_ayer_no_piden_fechas(self):
        self.assertEqual(resolver_rango("ayer", "", "").fecha, resolver_rango("hoy", "", "").fecha - timedelta(days=1))

    def test_validaciones(self):
        casos = [
            (("rango", "2026-03-01", ""), "fecha"),
            (("rango", "", "2026-03-01"), "fecha"),
            (("rango", "01/03/2026", "2026-03-02"), "formato"),
            (("rango", "2026-03-02", "2026-03-01"), "posterior"),
        ]
        manana = (datetime.now().date() + timedelta(days=2)).isoformat()
        casos.append((("rango", manana, manana), "futur"))
        for argumentos, mensaje in casos:
            with self.subTest(argumentos=argumentos), self.assertRaisesRegex(ValueError, mensaje):
                resolver_rango(*argumentos)


class FormatearDuracionTests(unittest.TestCase):
    def test_formatos(self):
        self.assertEqual(formatear_duracion(None), "—")
        self.assertEqual(formatear_duracion(45), "45 s")
        self.assertEqual(formatear_duracion(100), "1 min 40 s")
        self.assertEqual(formatear_duracion(3700), "1 h 1 min")


class ExcelTests(unittest.TestCase):
    def test_hojas_valores_y_enlace(self):
        libro = load_workbook(crear_excel(consultar(cliente_base()), RANGO, TODOS))
        resumen, detalle = libro["SLA por agente"], libro["Chats incumplidos"]

        self.assertIn("2026-03-01", resumen["A1"].value)
        self.assertIn("Todos los turnos", resumen["A2"].value)
        self.assertEqual(resumen["A4"].value, "Agente")
        self.assertTrue(resumen["A4"].font.bold)
        self.assertEqual(resumen.freeze_panes, "A5")
        self.assertEqual([c.value for c in resumen[5]][:5], ["Ana Perez", "Mañana", 8, 2, 0.75])
        self.assertEqual(resumen["E5"].number_format, "0.0%")
        self.assertEqual(resumen["I5"].value, timedelta(seconds=100))
        self.assertEqual(resumen["I5"].number_format, "[h]:mm:ss")
        self.assertIsNone(resumen["I6"].value)
        self.assertEqual([c.value for c in resumen[8]][:4], ["TOTAL", None, 15, 4])

        self.assertEqual(
            [c.value for c in detalle[1]],
            ["Chat", "Agente", "Turno", "Fecha", "1.ª respuesta", "Siguientes respuestas", "Resolución", "Enlace"],
        )
        self.assertEqual(detalle.freeze_panes, "A2")
        self.assertEqual(detalle["D2"].value, datetime(2026, 3, 1, 15, 0))
        self.assertEqual([c.value for c in detalle[2]][4:7], ["Sí", "Sí", "No"])
        self.assertEqual(detalle["H2"].hyperlink.target, "https://chat.test/app/accounts/2/conversations/1001")

        textos = " ".join(str(c.value) for hoja in libro for fila in hoja for c in fila)
        self.assertNotIn("Cliente Secreto", textos)
        self.assertNotIn("+580000", textos)

    def test_nombre_que_empieza_por_igual_es_texto(self):
        cliente = FakeChatwootClient(chats=[chat(1, (99, "=1+1"))], totales={99: 1}, total_cuenta=1)
        libro = load_workbook(crear_excel(consultar(cliente), RANGO, TODOS))

        for celda in (libro["SLA por agente"]["A5"], libro["Chats incumplidos"]["B2"]):
            self.assertEqual((celda.value, celda.data_type), ("=1+1", "s"))

    def test_sin_datos(self):
        libro = load_workbook(crear_excel(consultar(FakeChatwootClient()), RANGO, "Tarde"))

        self.assertIn("Tarde", libro["SLA por agente"]["A2"].value)
        self.assertEqual(libro["SLA por agente"]["A5"].value, "TOTAL")
        self.assertEqual(libro["SLA por agente"]["E5"].value, "—")
        self.assertEqual(libro["Chats incumplidos"].max_row, 1)


class ClienteSlaTests(unittest.TestCase):
    def setUp(self):
        self.cliente = ChatwootClient(base_url="https://chat.test", account_id="2", api_token="t")

    def test_metricas_sla(self):
        with patch.object(self.cliente, "get", return_value={}) as get:
            self.cliente.metricas_sla(RANGO)
            self.cliente.metricas_sla(RANGO, agente_id=10)

        ruta = "/api/v1/accounts/2/applied_slas/metrics"
        base = {"since": str(RANGO.since), "until": str(RANGO.until)}
        self.assertEqual(get.call_args_list[0].args, (ruta,))
        self.assertEqual(get.call_args_list[0].kwargs, {"params": base})
        self.assertEqual(get.call_args_list[1].kwargs, {"params": {**base, "assigned_agent_id": "10"}})

    def test_sla_incumplidos(self):
        with patch.object(self.cliente, "get", return_value={"payload": [], "meta": {"count": 0}}) as get:
            respuesta = self.cliente.sla_incumplidos(RANGO)

        self.assertEqual(respuesta, {"payload": [], "meta": {"count": 0}})
        get.assert_called_once_with(
            "/api/v1/accounts/2/applied_slas",
            params={"since": str(RANGO.since), "until": str(RANGO.until)},
        )


if __name__ == "__main__":
    unittest.main()
