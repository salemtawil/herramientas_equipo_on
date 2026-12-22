import io
import unittest
from unittest.mock import patch

from app import app
import tools.analisis_datos as ad
from utils.ia_chat import IAConfigError, IARateLimitError, IATemporalError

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
