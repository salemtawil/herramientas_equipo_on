import io
import unittest
from unittest.mock import patch

from app import app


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
        respuesta = '{"resumen": "Todo bien", "hallazgos": ["Ana lidera"]}'
        with patch("tools.analisis_datos.generar_texto_ia", return_value=respuesta):
            html = self.post(self.csv())
        self.assertIn("Todo bien", html)
        self.assertIn("Ana lidera", html)
        self.assertIn("table-wrap", html)

    def test_ia_con_error_muestra_perfil_y_aviso(self):
        with patch(
            "tools.analisis_datos.generar_texto_ia",
            side_effect=ValueError("Gemini respondió límite de uso o cuota insuficiente."),
        ):
            html = self.post(self.csv())
        self.assertIn("límite de uso", html)
        self.assertIn("agente", html)

    def test_post_sin_archivos_avisa(self):
        self.assertIn("Sube al menos un archivo", self.post({}))

    def test_ia_con_timeout_menor_al_limite_de_vercel(self):
        from unittest.mock import MagicMock

        import tools.analisis_datos as ad

        generador = MagicMock(return_value="{}")
        with patch.object(ad, "obtener_ia_config", return_value={"provider": "gemini"}), \
                patch.dict(ad.GENERADORES, {"gemini": generador}):
            ad.generar_texto_ia("p", segundos_usados=12)
        kwargs = generador.call_args.kwargs
        self.assertLessEqual(kwargs["timeout"], 50 - 12)
        self.assertEqual(kwargs["sistema"], ad.SISTEMA_ANALISTA)

    def test_ia_sin_contenido_avisa_y_no_muestra_tarjeta_vacia(self):
        with patch("tools.analisis_datos.generar_texto_ia", return_value="{}"):
            html = self.post(self.csv())
        self.assertNotIn("Copiar análisis", html)
        self.assertIn("La IA respondió sin contenido", html)

    def test_errores_de_ia_hablan_de_analisis(self):
        import tools.analisis_datos as ad

        def falla(*args, **kwargs):
            raise ValueError("Gemini no devolvió texto para el informe.")

        with patch.object(ad, "obtener_ia_config", return_value={"provider": "gemini"}), \
                patch.dict(ad.GENERADORES, {"gemini": falla}):
            with self.assertRaises(ValueError) as error:
                ad.generar_texto_ia("p")
        self.assertEqual(str(error.exception), "Gemini no devolvió texto para el análisis.")

    def test_formulario_valida_tamano_en_el_navegador(self):
        html = self.client.get("/analisis-datos").get_data(as_text=True)
        self.assertIn(f'data-max-bytes="{4 * 1024 * 1024}"', html)
        self.assertIn('data-max-archivos="5"', html)

    def test_aparece_en_navegacion(self):
        self.assertIn("/analisis-datos", self.client.get("/").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
