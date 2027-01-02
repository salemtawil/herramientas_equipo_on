import unittest
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch

from openpyxl import load_workbook

from utils.chatwoot_reportes import ChatwootClient, construir_rango_chatwoot_fechas
from utils.sla_agentes import (
    MAX_CASOS,
    TODOS,
    crear_excel,
    formatear_duracion,
    obtener_sla,
    ponderar,
    resolver_rango,
)


TURNOS_TEST = {"Mañana": ["Ana Perez"], "Tarde": ["Luis Gomez"]}
RANGO = construir_rango_chatwoot_fechas("2026-03-01", "2026-03-02")
CREADO = 1772391600  # 2026-03-01 15:00 en Caracas


def chat(numero, agente="", eventos=("frt",), creado=CREADO, bandeja="WhatsApp"):
    return {"conversacion": 1000 + numero, "agente": agente, "eventos": set(eventos), "creado": creado, "bandeja": bandeja}


ANA = "Ana Perez"
LUIS = "Luis Gomez"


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
        return {"total_applied_slas": total, "number_of_sla_misses": len(self.chats)}

    def sla_incumplidos(self, rango):
        self.tramos_pedidos.append((rango.since, rango.until))
        return [
            {clave: c[clave] for clave in ("conversacion", "agente", "bandeja", "eventos")}
            for c in self.chats
            if rango.since <= c["creado"] <= rango.until
        ]

    def url_conversacion(self, conversation_id):
        return f"https://chat.test/app/accounts/2/conversations/{conversation_id}"


def cliente_base(**extra):
    datos = dict(
        chats=[
            chat(1, ANA, ("frt", "nrt", "nrt")),
            chat(2, ANA, ("rt",)),
            chat(3, LUIS, ("nrt",)),
            chat(4, "", ("frt",)),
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
        ana, luis = consultar(cliente_base())["filas"]

        self.assertEqual(
            ana,
            {
                "agente": "Ana Perez",
                "turno": "Mañana",
                "total": 8,
                "incumplidos": 2,
                "cumplimiento": 75.0,
                "ponderacion": 1,
                "frt": 1,
                "nrt": 1,
                "rt": 1,
                "promedio_frt": 100.0,
            },
        )
        self.assertEqual((luis["agente"], luis["turno"], luis["incumplidos"]), ("Luis Gomez", "Tarde", 1))
        self.assertIsNone(luis["promedio_frt"])

    def test_solo_cuentan_los_cuatro_turnos(self):
        # Fuera quedan otros turnos, los agentes sin turno y los chats sin agente.
        turnos = {**TURNOS_TEST, "Shift Leaders": ["Vicky Lider"], "Admin": ["Admin Uno"]}
        nombres = {10: ANA, 20: LUIS, 30: "Vicky Lider", 40: "Admin Uno", 50: "Zoe Nueva"}
        cliente = cliente_base(
            agentes=[{"id": i, "name": n} for i, n in nombres.items()],
            chats=[chat(1, ANA), chat(2, "Admin Uno"), chat(3, "Zoe Nueva"), chat(4, "")],
            totales={i: 10 for i in nombres},
            total_cuenta=60,
        )
        resultado = obtener_sla(RANGO, cliente=cliente, turnos_config=turnos)

        self.assertEqual([f["agente"] for f in resultado["filas"]], [ANA, LUIS, "Vicky Lider"])
        self.assertEqual([i["agente"] for i in resultado["incumplidos"]], [ANA])
        self.assertEqual((resultado["totales"]["total"], resultado["totales"]["incumplidos"]), (30, 1))
        self.assertEqual(resultado["totales"]["ponderacion"], 4.5)

    def test_detalle_de_incumplidos(self):
        item = consultar(cliente_base())["incumplidos"][0]

        self.assertEqual(item["conversacion"], 1001)
        self.assertEqual(item["url"], "https://chat.test/app/accounts/2/conversations/1001")
        self.assertEqual((item["agente"], item["turno"]), ("Ana Perez", "Mañana"))
        self.assertEqual(item["fecha"], date(2026, 3, 1))
        self.assertEqual((item["frt"], item["nrt"], item["rt"]), (True, True, False))

    def test_filtro_por_turno_sin_fila_de_sin_agente(self):
        cliente = cliente_base()
        resultado = consultar(cliente, "Tarde")

        self.assertEqual([f["agente"] for f in resultado["filas"]], ["Luis Gomez"])
        self.assertEqual([i["agente"] for i in resultado["incumplidos"]], ["Luis Gomez"])
        self.assertEqual(resultado["totales"]["total"], 4)
        self.assertEqual(cliente.metricas_pedidas, [None, 20])

    def test_pide_por_dias_y_no_repite_el_chat_del_borde(self):
        medianoche = RANGO.since + 86400
        cliente = cliente_base(chats=[chat(1, ANA), chat(2, ANA, creado=medianoche), chat(3, ANA, creado=RANGO.until)])
        resultado = consultar(cliente)

        # Los días comparten el segundo del borde para no perder nada entre uno y otro.
        self.assertEqual(sorted(cliente.tramos_pedidos), [(RANGO.since, medianoche), (medianoche, RANGO.until)])
        self.assertEqual([i["conversacion"] for i in resultado["incumplidos"]], [1001, 1002, 1003])
        self.assertEqual(resultado["incumplidos"][-1]["fecha"], date(2026, 3, 2))

    def test_mas_de_31_dias_se_pide_por_semanas(self):
        rango = construir_rango_chatwoot_fechas("2026-03-01", "2026-04-01")
        cliente = cliente_base(chats=[chat(1, ANA), chat(2, ANA, creado=rango.since + 8 * 86400)])
        resultado = obtener_sla(rango, cliente=cliente, turnos_config=TURNOS_TEST)

        self.assertEqual(len(cliente.tramos_pedidos), 5)
        self.assertEqual([i["fecha"] for i in resultado["incumplidos"]], [date(2026, 3, 1), date(2026, 3, 8)])
        libro = load_workbook(crear_excel(resultado, rango, TODOS))
        self.assertEqual(libro["Chats incumplidos"]["D1"].value, "Semana desde")

    def test_chatwoot_lento_avisa_antes_del_corte_del_servidor(self):
        with patch("utils.sla_agentes.SEGUNDOS_MAXIMOS", -1), self.assertRaisesRegex(RuntimeError, "más corto"):
            consultar(cliente_base())

    def test_reintentar_aprovecha_las_semanas_ya_leidas(self):
        memoria = {}
        cliente = cliente_base()
        primero = obtener_sla(RANGO, cliente=cliente, turnos_config=TURNOS_TEST, memoria=memoria)
        segundo = obtener_sla(RANGO, cliente=cliente, turnos_config=TURNOS_TEST, memoria=memoria)

        self.assertEqual(len(cliente.tramos_pedidos), 2)
        self.assertEqual(segundo, primero)

    def test_lo_leido_caduca(self):
        memoria = {}
        cliente = cliente_base()
        obtener_sla(RANGO, cliente=cliente, turnos_config=TURNOS_TEST, memoria=memoria)
        with patch("utils.sla_agentes.SEGUNDOS_EN_MEMORIA", -1):
            obtener_sla(RANGO, cliente=cliente, turnos_config=TURNOS_TEST, memoria=memoria)

        self.assertEqual(len(cliente.tramos_pedidos), 4)

    def test_si_lo_leido_quedo_incompleto_se_olvida(self):
        memoria = {}
        cliente = cliente_base()
        obtener_sla(RANGO, cliente=cliente, turnos_config=TURNOS_TEST, memoria=memoria)
        cliente.chats.append(chat(9, ANA))
        with self.assertRaisesRegex(RuntimeError, "incompleta"):
            obtener_sla(RANGO, cliente=cliente, turnos_config=TURNOS_TEST, memoria=memoria)

        resultado = obtener_sla(RANGO, cliente=cliente, turnos_config=TURNOS_TEST, memoria=memoria)
        self.assertEqual(resultado["totales"]["incumplidos"], 4)

    def test_lista_incompleta_es_error(self):
        cliente = cliente_base()
        with patch.object(cliente, "sla_incumplidos", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "incompleta"):
                consultar(cliente)

    def test_agente_que_ya_no_esta_en_chatwoot(self):
        # Sin id no se puede pedir su total: cuenta al menos sus incumplidos.
        cliente = FakeChatwootClient(chats=[chat(1, LUIS)], totales={10: 2}, agentes=[{"id": 10, "name": ANA}])
        filas = consultar(cliente)["filas"]

        self.assertEqual([(f["agente"], f["total"], f["incumplidos"]) for f in filas], [(LUIS, 1, 1), (ANA, 2, 0)])

    def test_periodo_sin_chats(self):
        resultado = consultar(FakeChatwootClient())

        self.assertEqual(resultado["filas"], [])
        self.assertEqual(resultado["incumplidos"], [])
        self.assertEqual(
            resultado["totales"],
            {"total": 0, "incumplidos": 0, "cumplimiento": None, "ponderacion": None, "frt": 0, "nrt": 0, "rt": 0},
        )

    def test_un_error_se_propaga(self):
        cliente = cliente_base()
        with patch.object(cliente, "metricas_sla", side_effect=RuntimeError("caido")):
            with self.assertRaises(RuntimeError):
                consultar(cliente)


class CausasTests(unittest.TestCase):
    def setUp(self):
        self.chats = [chat(i, ANA) for i in range(1, 5)]
        self.chats += [chat(5, ANA, ("nrt", "rt"), RANGO.until, bandeja="SMS"), chat(6, LUIS, ("rt",), bandeja="")]

    def test_general(self):
        causas = consultar(FakeChatwootClient(chats=self.chats, totales={10: 50, 20: 50}))["causas"]

        self.assertEqual(
            [(c["nombre"], c["chats"], round(c["porcentaje"], 1)) for c in causas["motivos"]],
            [("1.ª respuesta tardía", 4, 66.7), ("Resolución tardía", 2, 33.3), ("Respuestas siguientes tardías", 1, 16.7)],
        )
        self.assertEqual([(c["nombre"], c["chats"]) for c in causas["bandejas"]], [("WhatsApp", 4), ("SMS", 1), ("Sin bandeja", 1)])
        self.assertEqual([(c["nombre"], c["chats"]) for c in causas["fechas"]], [("2026-03-01", 5), ("2026-03-02", 1)])

    def test_por_agente_de_peor_a_mejor(self):
        agentes = consultar(FakeChatwootClient(chats=self.chats, totales={10: 50, 20: 50}))["agentes"]

        self.assertEqual([(a["agente"], a["ponderacion"]) for a in agentes], [(ANA, 3.5), (LUIS, 5)])
        ana, luis = agentes
        # 45 de 50 a tiempo es 90 %; con 2 más llega a 94 % y pasa a 4 (92,5 %).
        self.assertEqual((ana["siguiente_nota"], ana["faltan"]), (4, 2))
        self.assertEqual((luis["siguiente_nota"], luis["faltan"]), (None, 0))
        self.assertEqual(ana["causas"]["motivos"][0]["nombre"], "1.ª respuesta tardía")
        # Primero los que fallaron en más límites.
        self.assertEqual([c["conversacion"] for c in ana["casos"]], [1005, 1001, 1002, 1003, 1004])
        self.assertEqual(ana["casos"][0]["motivos"], ["Respuestas siguientes tardías", "Resolución tardía"])

    def test_limita_los_casos_por_agente(self):
        chats = [chat(i, ANA) for i in range(1, 41)]
        [ana] = consultar(FakeChatwootClient(chats=chats, totales={10: 100}))["agentes"]

        self.assertEqual((len(ana["casos"]), ana["incumplidos"]), (MAX_CASOS, 40))

    def test_sin_incumplidos(self):
        resultado = consultar(FakeChatwootClient(totales={10: 5}))

        self.assertEqual(resultado["agentes"], [])
        self.assertEqual(resultado["causas"], {"motivos": [], "bandejas": [], "fechas": []})

    def test_hoja_de_causas(self):
        resultado = consultar(FakeChatwootClient(chats=self.chats, totales={10: 50, 20: 50}))
        hoja = load_workbook(crear_excel(resultado, RANGO, TODOS))["Causas por agente"]

        self.assertEqual([c.value for c in hoja[2]][:6], [ANA, "Mañana", 3.5, 5, "1.ª respuesta tardía", 0.8])
        self.assertEqual([c.value for c in hoja[2]][6:], ["WhatsApp", "2026-03-01", 4, 2])
        self.assertEqual([c.value for c in hoja[3]][8:], [None, None])


class PonderacionTests(unittest.TestCase):
    def test_escala(self):
        casos = [
            (100, 5), (97.5, 5), (97.4, 4.5), (95, 4.5), (92.5, 4), (90, 3.5), (87.5, 3), (85, 2.5),
            (82.5, 2), (80, 1.5), (79.9, 1), (0, 1), (None, None),
        ]
        for cumplimiento, esperado in casos:
            with self.subTest(cumplimiento=cumplimiento):
                self.assertEqual(ponderar(cumplimiento), esperado)

    def test_usa_el_porcentaje_que_se_ve_en_pantalla(self):
        self.assertEqual(ponderar(97.46), 5)
        self.assertEqual(ponderar(97.44), 4.5)


class ResolverRangoTests(unittest.TestCase):
    def test_seis_meses_pasan_y_un_dia_mas_falla(self):
        rango = resolver_rango("rango", "2026-03-01", "2026-09-01")
        self.assertEqual(rango.inicio_local, "2026-03-01 00:00:00")
        self.assertEqual(rango.fin_local, "2026-09-01 23:59:59")
        with self.assertRaisesRegex(ValueError, "6 meses"):
            resolver_rango("rango", "2026-03-01", "2026-09-02")

    def test_ultimos_6_meses_llega_hasta_hoy(self):
        casos = {
            date(2027, 1, 2): date(2026, 7, 2),
            date(2026, 8, 31): date(2026, 2, 28),
            date(2026, 9, 1): date(2026, 3, 1),
        }
        for hoy, inicio in casos.items():
            with self.subTest(hoy=hoy), patch("utils.sla_agentes._hoy", return_value=hoy):
                rango = resolver_rango("6meses", "2020-01-01", "")
                self.assertEqual((rango.fecha, rango.fin_local[:10]), (inicio, hoy.isoformat()))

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
        self.assertIn("Mañana, Tarde, Noche, Shift Leaders", resumen["A2"].value)
        self.assertEqual(resumen["A4"].value, "Agente")
        self.assertTrue(resumen["A4"].font.bold)
        self.assertEqual(resumen.freeze_panes, "A5")
        self.assertEqual([c.value for c in resumen[5]][:6], ["Ana Perez", "Mañana", 8, 2, 0.75, 1])
        self.assertEqual(resumen["E5"].number_format, "0.0%")
        self.assertEqual(resumen["J5"].value, timedelta(seconds=100))
        self.assertEqual(resumen["J5"].number_format, "[h]:mm:ss")
        self.assertIsNone(resumen["J6"].value)
        self.assertEqual([c.value for c in resumen[7]][:4], ["TOTAL", None, 12, 3])

        self.assertEqual(
            [c.value for c in detalle[1]],
            ["Chat", "Agente", "Turno", "Fecha", "1.ª respuesta", "Siguientes respuestas", "Resolución", "Bandeja", "Enlace"],
        )
        self.assertEqual(detalle.freeze_panes, "A2")
        self.assertEqual(detalle["D2"].value, datetime(2026, 3, 1))
        self.assertEqual([c.value for c in detalle[2]][4:7], ["Sí", "Sí", "No"])
        self.assertEqual(detalle["I2"].hyperlink.target, "https://chat.test/app/accounts/2/conversations/1001")

    def test_nombre_que_empieza_por_igual_es_texto(self):
        cliente = FakeChatwootClient(chats=[chat(1, "=1+1")], total_cuenta=1)
        resultado = obtener_sla(RANGO, cliente=cliente, turnos_config={"Tarde": ["=1+1"]})
        libro = load_workbook(crear_excel(resultado, RANGO, TODOS))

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

    def _csv(self, texto):
        respuesta = Mock(status_code=200, content=texto.encode("utf-8"), headers={"content-type": "text/csv"})
        return patch("utils.chatwoot_reportes.requests.get", return_value=respuesta)

    def test_sla_incumplidos(self):
        # Chatwoot escapa las comillas como HTML y deja líneas en blanco entre filas.
        texto = (
            "ID,Política,Cesionario,Equipo,Bandeja,Etiquetas,Enlace,Eventos\n\n"
            "  1001,SLA,Ana Pérez,,Chat,&quot;uno, dos&quot;,https://chat.test/1001,&quot;nrt, nrt, rt&quot;\n\n"
            "  1002,SLA,,,Chat,,https://chat.test/1002,frt\n"
        )
        with self._csv(texto) as get:
            filas = self.cliente.sla_incumplidos(RANGO)

        self.assertEqual(
            filas,
            [
                {"conversacion": 1001, "agente": "Ana Pérez", "bandeja": "Chat", "eventos": {"nrt", "rt"}},
                {"conversacion": 1002, "agente": "", "bandeja": "Chat", "eventos": {"frt"}},
            ],
        )
        self.assertEqual(get.call_args.args, ("https://chat.test/api/v1/accounts/2/applied_slas/download",))
        self.assertEqual(get.call_args.kwargs["params"], {"since": str(RANGO.since), "until": str(RANGO.until)})

    def test_sla_incumplidos_con_otro_formato_es_error(self):
        with self._csv("ID,Cesionario\n1001,Ana\n"), self.assertRaisesRegex(RuntimeError, "formato"):
            self.cliente.sla_incumplidos(RANGO)


if __name__ == "__main__":
    unittest.main()
