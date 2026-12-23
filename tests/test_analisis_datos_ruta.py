import io
import json
import re
import unittest
from datetime import datetime, timedelta
from html import unescape
from unittest.mock import patch

from app import app
import tools.analisis_datos as ad
from utils.ia_chat import IAConfigError, IARateLimitError, IARespuestaError, IATemporalError

CONFIG_IA = {
    "base_url": "https://api.groq.com/openai/v1",
    "model": "principal",
    "model_respaldo": "respaldo",
    "razonamiento": "low",
    "razonamiento_por_defecto": True,
    "api_key": "clave",
    "activa": True,
}


class AnalisisDatosRutaTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def post(self, data):
        r = self.client.post("/analisis-datos", data=data, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def csv(self):
        return {"archivos": [(io.BytesIO(b"agente,nota\nAna,5\nLuis,3\n"), "a.csv")], "pregunta": ""}

    def test_get_muestra_formulario(self):
        r = self.client.get("/analisis-datos")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Analizar", r.get_data(as_text=True))

    def test_post_muestra_secciones_y_perfil(self):
        respuesta = {"resumen": "Todo bien", "hallazgos": ["Ana lidera"]}
        with patch("tools.analisis_datos.generar_analisis_ia", return_value=respuesta):
            html = self.post(self.csv())
        self.assertIn("Todo bien", html)
        self.assertIn("Ana lidera", html)
        self.assertIn("table-wrap", html)

    def test_ia_con_error_muestra_perfil_y_aviso(self):
        with patch(
            "tools.analisis_datos.generar_analisis_ia",
            side_effect=ValueError("Límite diario de la IA alcanzado; retoma mañana."),
        ):
            html = self.post(self.csv())
        self.assertIn("Límite diario", html)
        self.assertIn("agente", html)

    def test_post_sin_archivos_avisa(self):
        self.assertIn("Sube al menos un archivo", self.post({}))

    def test_ia_sin_contenido_avisa_y_no_muestra_tarjeta_vacia(self):
        with patch("tools.analisis_datos.generar_analisis_ia", return_value={}):
            html = self.post(self.csv())
        self.assertNotIn("Copiar análisis", html)
        self.assertIn("La IA respondió sin contenido", html)

    def test_formulario_valida_tamano_en_el_navegador(self):
        html = self.client.get("/analisis-datos").get_data(as_text=True)
        self.assertIn(f'data-max-bytes="{4 * 1024 * 1024}"', html)
        self.assertIn('data-max-archivos="5"', html)

    def test_aparece_en_navegacion(self):
        self.assertIn("/analisis-datos", self.client.get("/").get_data(as_text=True))


PERFIL = {
    "nombre": "a.csv", "filas": 2, "columnas": 2, "duplicados": 0,
    "detalle": [
        {"nombre": "agente", "tipo": "texto", "vacios": 0, "vacios_pct": 0.0, "unicos": 2, "min": None,
         "max": None, "promedio": None, "mediana": None, "suma": None, "top": [["Ana", 1]]},
        {"nombre": "nota", "tipo": "número", "vacios": 1, "vacios_pct": 50.0, "unicos": 1, "min": 5.0,
         "max": 5.0, "promedio": 5.0, "mediana": 5.0, "suma": 5.0, "top": [["5", 1]]},
    ],
}


def datos(analisis, perfiles=None, archivos=("a.csv",)):
    return json.dumps({
        "analisis": analisis, "perfiles": [PERFIL] if perfiles is None else perfiles,
        "archivos": list(archivos), "pregunta": "¿Quién lidera?", "contexto": "Chats de diciembre",
    })


class InformeEjecutivoTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def informe(self, valor):
        return self.client.post("/analisis-datos/informe", data={"datos": valor})

    def test_resultado_trae_boton_de_informe(self):
        with patch("tools.analisis_datos.generar_analisis_ia", return_value={"resumen": "R", "conclusion_ejecutiva": "C"}):
            html = AnalisisDatosRutaTests.post(self, AnalisisDatosRutaTests.csv(self))
        self.assertIn('action="/analisis-datos/informe"', html)
        self.assertIn('name="datos"', html)
        self.assertIn("Ver informe ejecutivo", html)

    def test_sin_analisis_no_hay_boton(self):
        with patch("tools.analisis_datos.generar_analisis_ia", side_effect=ValueError("falló")):
            html = AnalisisDatosRutaTests.post(self, AnalisisDatosRutaTests.csv(self))
        self.assertNotIn("Ver informe ejecutivo", html)

    def test_informe_muestra_conclusion_y_kpis(self):
        r = self.informe(datos({"resumen": "R", "conclusion_ejecutiva": "Conclusión para gerencia", "hallazgos": ["Ana lidera"]}))
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        for texto in ("Conclusión para gerencia", "Descargar PDF", "Indicadores clave", "a.csv", "Ana lidera", "Chats de diciembre"):
            self.assertIn(texto, html)
        self.assertIn("25,0 %", html)  # 1 vacío de 4 celdas

    def test_informe_usa_resumen_si_falta_conclusion(self):
        html = self.informe(datos({"resumen": "Solo resumen"})).get_data(as_text=True)
        self.assertIn("Solo resumen", html)

    def test_informe_con_texto_libre(self):
        html = self.informe(datos({"texto_libre": "La IA escribió prosa"})).get_data(as_text=True)
        self.assertIn("La IA escribió prosa", html)

    def test_informe_json_invalido_da_400(self):
        for valor in ("no json", '{"analisis": {}}', "", "[1, 2]"):
            r = self.informe(valor)
            self.assertEqual(r.status_code, 400, valor)
            self.assertIn("no tiene un análisis válido", r.get_data(as_text=True))

    def test_informe_perfil_manipulado_no_falla(self):
        perfiles = [{"nombre": "x", "detalle": [{"nombre": "c"}, "basura"]}, "otro", {"filas": "mucho"}]
        r = self.informe(datos({"resumen": "R"}, perfiles=perfiles))
        self.assertEqual(r.status_code, 200)

    def test_informe_sin_columnas_vacias_ni_min_max_promedio(self):
        vacia = dict(PERFIL["detalle"][0], nombre="Columna fantasma", tipo="vacía", vacios=2, vacios_pct=100.0, unicos=0, top=[])
        perfil = dict(PERFIL, columnas=3, detalle=PERFIL["detalle"] + [vacia])
        html = self.informe(datos({"resumen": "R"}, perfiles=[perfil])).get_data(as_text=True)
        for texto in ("Columna fantasma", "Mín", "Máx", "Promedio"):
            self.assertNotIn(texto, html)
        self.assertIn("agente", html)
        self.assertIn("25,0 %", html)  # la columna vacía tampoco infla las celdas vacías

    def test_informe_muestra_notas_e_indicadores(self):
        analisis = {
            "resumen": "R", "alcance_notas": "Alcance de prueba",
            "indicadores": [{"etiqueta": "Contestaron", "cantidad": 24, "pct": 24.0}],
            "notas": [{"titulo": "Usuarios que contestaron", "criterio": "Contestó: Sí", "base": 24,
                       "temas": [{"tema": "Sin cuenta activa", "detalle": "En lista de espera", "cantidad": 10, "pct": 41.7}]}],
        }
        html = self.informe(datos(analisis)).get_data(as_text=True)
        for texto in ("Usuarios que contestaron", "Sin cuenta activa", "41,7 %", "En lista de espera", "Contestaron", "Alcance de prueba"):
            self.assertIn(texto, html)

    def test_informe_notas_manipuladas_no_falla(self):
        for notas in ("x", [1, {"temas": 3}, {"base": "x", "temas": [{"pct": "x"}, 4]}], {"a": 1}):
            r = self.informe(datos({"resumen": "R", "notas": notas, "indicadores": notas}))
            self.assertEqual(r.status_code, 200)

    def test_anexo_muestra_si_no_en_espanol(self):
        col = dict(PERFIL["detalle"][0], nombre="Contesto", tipo="sí/no", unicos=2, top=[["False", 149], ["True", 24]])
        html = self.informe(datos({"resumen": "R"}, perfiles=[dict(PERFIL, filas=173, detalle=[col])])).get_data(as_text=True)
        self.assertIn("No (149) · Sí (24)", html)

    def test_nombre_de_archivo_unico_y_valido(self):
        ahora = datetime(2026, 12, 22, 20, 22, 5)
        nombre = ad.nombre_informe(["seguimiento: feedback 22/12.csv"], ahora)
        self.assertEqual(nombre, "Informe ejecutivo - seguimiento feedback 22 12 - 2026-12-22 20.22.05")
        self.assertNotEqual(nombre, ad.nombre_informe(["seguimiento: feedback 22/12.csv"], ahora + timedelta(seconds=1)))
        self.assertIn("a y 2 más", ad.nombre_informe(["a.csv", "b.csv", "c.csv"], ahora))
        self.assertLess(len(ad.nombre_informe(["x" * 300 + ".csv"], ahora)), 130)
        # El navegador usa el título de la página como nombre del PDF.
        html = self.informe(datos({"resumen": "R"})).get_data(as_text=True)
        self.assertRegex(html, r"<title>Informe ejecutivo - a - \d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d</title>")

    ARCHIVO = "contesto,notas\nSí,En lista de espera\nSí,Perdió el enlace\nNo,No contesta\n"
    CLASIFICACION = {"notas": [
        {"titulo": "Contestaron", "columna": "contesto", "valor": "Sí", "temas": [
            {"id": "T1", "tema": "En espera", "detalle": "Sin cuenta", "notas": ["N1"]},
            {"id": "T3", "tema": "Recuperar enlace", "detalle": "Pide el enlace", "notas": ["N2"]}]},
        {"titulo": "Sin respuesta", "columna": "contesto", "valor": "No", "temas": [{"id": "T2", "tema": "No atendió", "notas": ["N3"]}]}]}
    INCOMPLETA = {"notas": [dict(CLASIFICACION["notas"][0], temas=CLASIFICACION["notas"][0]["temas"][:1]), CLASIFICACION["notas"][1]]}
    TEXTO = {"conclusion_ejecutiva": "De 3 usuarios, 1 (50,0 %) está en espera."}

    def flujo(self, *respuestas):
        archivo = {"archivos": [(io.BytesIO(self.ARCHIVO.encode()), "c.csv")]}
        with patch("tools.analisis_datos.generar_analisis_ia", side_effect=respuestas) as ia:
            return AnalisisDatosRutaTests.post(self, archivo), ia

    def test_primero_clasifica_y_luego_redacta_con_los_totales(self):
        html, ia = self.flujo(self.CLASIFICACION, self.TEXTO)
        clasificar, redactar = (c.args[0] for c in ia.call_args_list)
        self.assertIn("En lista de espera", clasificar)
        self.assertNotIn("En lista de espera", redactar)
        self.assertIn('"tema": "En espera"', redactar)
        self.assertIn("1 (50,0 %) está en espera", html)
        self.assertIn("**En espera**: 1 (50,0 %)", html)  # también en el .md
        self.assertNotIn("Revisa estas cifras", html)

    def test_anexo_no_cita_frases_sueltas_de_las_notas(self):
        self.ARCHIVO = "contesto,notas\nSí,En lista de espera\nSí,Perdió el enlace\n" + "No,No contesta\n" * 9
        html, _ = self.flujo(self.CLASIFICACION, self.TEXTO)
        informe = self.informe(unescape(re.search(r'name="datos" value="([^"]*)"', html).group(1))).get_data(as_text=True)
        self.assertIn("No (9) · Sí (2)", informe)
        self.assertNotIn("No contesta (9)", informe)
        self.assertIn("Total de registros", informe)

    def test_avisa_de_cifras_que_no_salen_de_los_datos(self):
        html, _ = self.flujo(self.CLASIFICACION, {"conclusion_ejecutiva": "Hubo 27 usuarios sin respuesta."})
        self.assertIn("Revisa estas cifras", html)
        self.assertIn("Hubo 27 usuarios sin respuesta.", html)

    def test_segunda_pasada_a_la_ia_por_lo_que_falto(self):
        html, ia = self.flujo(self.INCOMPLETA, {"temas": [
            {"grupo": 1, "id": "", "tema": "Enlace perdido", "detalle": "Pide el enlace", "notas": ["N2"]}]}, self.TEXTO)
        self.assertEqual(ia.call_count, 3)
        self.assertIn("Enlace perdido", html)
        self.assertNotIn("Situaciones puntuales", html)

    def test_si_falla_la_segunda_pasada_el_analisis_sale_igual(self):
        html, _ = self.flujo(self.INCOMPLETA, ValueError("Límite por minuto"), self.TEXTO)
        self.assertIn("Situaciones puntuales", html)
        self.assertIn("Perdió el enlace", html)
        self.assertNotIn("Límite por minuto", html)

    def test_si_falla_la_redaccion_quedan_las_notas_y_se_avisa(self):
        html, _ = self.flujo(self.CLASIFICACION, ValueError("Límite por minuto"))
        self.assertIn("En espera", html)
        self.assertIn("no alcanzó a redactar", html)
        self.assertNotIn("Ver informe ejecutivo", html)

    def con_reloj(self, segundos_por_llamada):
        """IA simulada que tarda; anota el tiempo máximo que recibe cada llamada."""
        reloj, tiempos = [0.0], []

        def completar(mensajes, cfg, timeout):
            tiempos.append(timeout)
            if segundos_por_llamada > timeout:
                reloj[0] += timeout
                raise IATemporalError("no respondió a tiempo")
            reloj[0] += segundos_por_llamada
            return self.CLASIFICACION if "Clasifica por tema" in mensajes[1]["content"] else self.TEXTO

        for objetivo in (patch.object(ad, "obtener_config_ia", return_value=dict(CONFIG_IA, model_respaldo="")),
                         patch.object(ad, "completar_json", side_effect=completar),
                         patch.object(ad.time, "monotonic", side_effect=lambda: reloj[0])):
            objetivo.start()
            self.addCleanup(objetivo.stop)
        return tiempos

    def archivo(self, **campos):
        return dict(campos, archivos=[(io.BytesIO(self.ARCHIVO.encode()), "c.csv")])

    def clasificar(self, **campos):
        return self.client.post("/analisis-datos/clasificar", data=self.archivo(**campos), content_type="multipart/form-data")

    def test_cada_paso_tiene_su_propio_tiempo(self):
        """Caso real: clasificar se comía los 50 s y a la redacción no le alcanzaba."""
        tiempos = self.con_reloj(35)
        paso1 = self.clasificar()
        self.assertEqual(paso1.status_code, 200)
        html = AnalisisDatosRutaTests.post(self, self.archivo(clasificacion=paso1.get_data(as_text=True)))
        self.assertEqual(tiempos, [50, 50])
        self.assertIn("1 (50,0 %) está en espera", html)
        self.assertIn("Ver informe ejecutivo", html)
        self.assertNotIn("no alcanzó a redactar", html)

    def redactar(self, **campos):
        return self.client.post("/analisis-datos/redactar", data=self.archivo(**campos), content_type="multipart/form-data")

    def test_los_pasos_ya_hechos_no_se_repiten(self):
        with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), \
                patch.object(ad, "generar_analisis_ia", side_effect=[self.CLASIFICACION, self.TEXTO]) as ia:
            clasificacion = self.clasificar().get_data(as_text=True)
            redaccion = self.redactar(clasificacion=clasificacion).get_data(as_text=True)
            html = AnalisisDatosRutaTests.post(self, self.archivo(clasificacion=clasificacion, redaccion=redaccion))
        self.assertEqual(ia.call_count, 2)
        self.assertEqual(json.loads(redaccion), {"respuesta": self.TEXTO})
        self.assertIn("1 (50,0 %) está en espera", html)
        self.assertIn("Ver informe ejecutivo", html)

    def test_un_fallo_pasajero_pide_reintentar(self):
        clasificacion = json.dumps({"respuesta": self.CLASIFICACION})
        with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), \
                patch.object(ad, "completar_json", side_effect=IATemporalError("está saturado o con fallos (503)")):
            primero = self.redactar(clasificacion=clasificacion).get_json()
            tercero = self.redactar(clasificacion=clasificacion, intento="3").get_json()
        self.assertIn("principal: saturado (503) · respaldo: saturado (503)", primero["error"])
        self.assertEqual((primero["reintentar"], tercero["reintentar"]), (10, 30))

    def test_limite_por_minuto_espera_lo_que_pide_el_proveedor(self):
        with patch.object(ad, "obtener_config_ia", return_value=dict(CONFIG_IA, model_respaldo="")), \
                patch.object(ad, "completar_json", side_effect=IARateLimitError("x", esperar_segundos=42)):
            self.assertEqual(self.clasificar().get_json()["reintentar"], 42)

    def test_lo_que_no_se_arregla_esperando_no_se_reintenta(self):
        for error in (IARateLimitError("x", diario=True), IAConfigError("El proveedor de IA rechazó la clave.")):
            with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), \
                    patch.object(ad, "completar_json", side_effect=error):
                self.assertFalse(self.clasificar().get_json().get("reintentar"))

    def test_respuesta_vacia_o_mal_formada_se_reintenta(self):
        clasificacion = json.dumps({"respuesta": self.CLASIFICACION})
        for efecto in ([{}], IARespuestaError("La IA no devolvió un JSON válido.")):
            with patch.object(ad, "obtener_config_ia", return_value=dict(CONFIG_IA, model_respaldo="")), \
                    patch.object(ad, "completar_json", side_effect=efecto):
                self.assertTrue(self.redactar(clasificacion=clasificacion).get_json()["reintentar"])

    def test_clasificar_sin_notas_no_gasta_ia(self):
        self.ARCHIVO = "agente,nota\nAna,5\nLuis,3\n"
        with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), patch.object(ad, "generar_analisis_ia") as ia:
            self.assertEqual(self.clasificar().get_json(), {})
        ia.assert_not_called()

    def test_si_falla_el_primer_paso_se_ve_el_motivo_y_el_perfil(self):
        with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), \
                patch.object(ad, "generar_analisis_ia", side_effect=ValueError("Límite diario de la IA alcanzado")) as ia:
            paso1 = self.clasificar().get_data(as_text=True)
            html = AnalisisDatosRutaTests.post(self, self.archivo(clasificacion=paso1))
        self.assertEqual(ia.call_count, 1)  # el segundo paso no repite la consulta que ya falló
        self.assertIn("Límite diario", html)
        self.assertIn("contesto", html)

    def test_clasificacion_rara_del_navegador_no_rompe(self):
        for valor in ("no es json", "[]", '{"respuesta": 5, "extra": "x"}', "[" * 5000):
            with patch.object(ad, "generar_analisis_ia", side_effect=[self.CLASIFICACION, self.TEXTO]):
                html = AnalisisDatosRutaTests.post(self, self.archivo(clasificacion=valor))
            self.assertIn("está en espera", html)

    def test_informe_desglosa_los_numeros_de_cada_motivo(self):
        self.ARCHIVO = ("contesto,telefono,notas\nSí,+61400000001,En lista de espera\nSí,0412345678,Perdió el enlace\n"
                        "No,+61400000003,No contesta\nNo,+61400000003,No contesta\nNo,,No contesta\n")
        html, _ = self.flujo(self.CLASIFICACION, self.TEXTO)
        informe = self.informe(unescape(re.search(r'name="datos" value="([^"]*)"', html).group(1))).get_data(as_text=True)
        desglose = informe[informe.index("Desglose de números por motivo"):informe.index("Anexo: perfil")]
        self.assertLess(desglose.index("En espera"), desglose.index("+61400000001"))
        self.assertIn("0412345678", desglose)  # tal como está en el archivo, con su cero
        self.assertIn("+61400000003 (×2)", desglose)
        self.assertIn("1 registro sin número en el archivo", desglose)

    def test_informe_sin_telefonos_no_muestra_desglose(self):
        html, _ = self.flujo(self.CLASIFICACION, self.TEXTO)
        informe = self.informe(unescape(re.search(r'name="datos" value="([^"]*)"', html).group(1))).get_data(as_text=True)
        self.assertNotIn("Desglose de números", informe)

    def test_desglose_manipulado_no_falla(self):
        for numeros in ("x", 5, [{"a": 1}, None, "<b>1</b>"]):
            notas = [{"titulo": "G", "base": 1, "temas": [{"tema": "T", "cantidad": 1, "pct": 1, "numeros": numeros}]}]
            r = self.informe(datos({"resumen": "R", "notas": notas}))
            self.assertEqual(r.status_code, 200)
            self.assertNotIn("<b>1</b>", r.get_data(as_text=True))

    def test_indicador_sin_porcentaje(self):
        analisis = {"resumen": "R", "indicadores": [{"etiqueta": "Interesados", "cantidad": 4, "pct": None}]}
        html = self.informe(datos(analisis)).get_data(as_text=True)
        self.assertRegex(html, r'kpi__valor">4</span>')

    def test_get_informe_redirige(self):
        r = self.client.get("/analisis-datos/informe")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/analisis-datos"))


class AnalisisDatosIATests(unittest.TestCase):
    """La herramienta usa la misma IA que la Auditoría de chats (AUDITORIA_CHATS_AI_*)."""

    def test_usa_la_conexion_de_auditoria_de_chats(self):
        with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA) as config, \
                patch.object(ad, "completar_json", return_value={"resumen": "R"}) as completar:
            self.assertEqual(ad.generar_analisis_ia("p", segundos_usados=12), {"resumen": "R"})
        config.assert_called_once_with(razonamiento_defecto="low")
        mensajes, cfg = completar.call_args.args
        self.assertEqual(cfg["model"], "principal")
        self.assertEqual(mensajes[0], {"role": "system", "content": ad.SISTEMA_ANALISTA})
        self.assertEqual(mensajes[1], {"role": "user", "content": "p"})
        self.assertLessEqual(completar.call_args.kwargs["timeout"], 50 - 12)

    def test_sin_clave_pide_la_de_auditoria_de_chats(self):
        with patch.object(ad, "obtener_config_ia", return_value=dict(CONFIG_IA, api_key="", activa=False)):
            with self.assertRaises(ValueError) as error:
                ad.generar_analisis_ia("p")
        self.assertIn("AUDITORIA_CHATS_AI_API_KEY", str(error.exception))

    def test_sin_cupo_prueba_el_modelo_de_respaldo(self):
        modelos = []

        def completar(mensajes, cfg, timeout):
            modelos.append(cfg["model"])
            if cfg["model"] == "principal":
                raise IARateLimitError("Límite diario de la IA alcanzado; retoma mañana.", diario=True)
            return {"resumen": "del respaldo"}

        with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), \
                patch.object(ad, "completar_json", side_effect=completar):
            self.assertEqual(ad.generar_analisis_ia("p"), {"resumen": "del respaldo"})
        self.assertEqual(modelos, ["principal", "respaldo"])

    def test_si_el_principal_se_cuelga_queda_tiempo_para_el_respaldo(self):
        reloj, usados = [0.0], []

        def completar(mensajes, cfg, timeout):
            usados.append((cfg["model"], timeout))
            if cfg["model"] == "principal":
                reloj[0] += timeout
                raise IATemporalError("no respondió a tiempo")
            return {"resumen": "del respaldo"}

        with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), \
                patch.object(ad, "completar_json", side_effect=completar), \
                patch.object(ad.time, "monotonic", side_effect=lambda: reloj[0]):
            self.assertEqual(ad.generar_analisis_ia("p"), {"resumen": "del respaldo"})
        self.assertEqual(usados, [("principal", 30), ("respaldo", 20)])

    def test_al_reintentar_un_modelo_recibe_todo_el_tiempo(self):
        for intento, modelo in ((2, "principal"), (3, "respaldo"), (4, "principal")):
            with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), \
                    patch.object(ad, "completar_json", return_value={"resumen": "R"}) as completar:
                ad.generar_analisis_ia("p", intento=intento)
            self.assertEqual(completar.call_args.args[1]["model"], modelo)
            self.assertGreaterEqual(completar.call_args.kwargs["timeout"], 49)

    def test_saturado_da_mensaje_para_reintentar_a_mano(self):
        error_temporal = IATemporalError("se reintentará en 30 s.")
        with patch.object(ad, "obtener_config_ia", return_value=dict(CONFIG_IA, model_respaldo="")), \
                patch.object(ad, "completar_json", side_effect=error_temporal):
            with self.assertRaises(ValueError) as error:
                ad.generar_analisis_ia("p")
        self.assertNotIn("se reintentará", str(error.exception))
        self.assertIn("Intenta de nuevo", str(error.exception))

    def test_error_de_configuracion_se_muestra_tal_cual(self):
        with patch.object(ad, "obtener_config_ia", return_value=CONFIG_IA), \
                patch.object(ad, "completar_json", side_effect=IAConfigError("El proveedor de IA rechazó la clave.")):
            with self.assertRaises(ValueError) as error:
                ad.generar_analisis_ia("p")
        self.assertEqual(str(error.exception), "El proveedor de IA rechazó la clave.")


if __name__ == "__main__":
    unittest.main()
