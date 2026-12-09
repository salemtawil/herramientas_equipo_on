import os
import sys
import unittest
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import app
from tools import usuarios_a_sheets
from utils import ia_chat, regiones_timezone as rt

CONFIG_IA = {"activa": True, "api_key": "k", "model": "m", "base_url": "http://ia.local"}


class CompletarRegionesTests(unittest.TestCase):
    def setUp(self):
        self.store = rt.MemoriaRegionesStore()

    def test_ia_resuelve_guarda_y_no_repite(self):
        respuesta = {"regiones": [
            {"region": "Twin Falls", "tz": "MT"},
            {"region": "Nowhere Land", "tz": "desconocida"},
        ]}
        with patch.object(ia_chat, "completar_json", return_value=respuesta) as ia:
            resultado = rt.completar_regiones_desconocidas(
                ["Twin Falls", "Nowhere Land", "157dd4bd-6c0c-4583-be70-07082b91578b", "12"],
                store=self.store, config_ia=CONFIG_IA,
            )
        self.assertEqual({"Twin Falls": "MT"}, resultado)
        self.assertEqual(1, ia.call_count)
        enviado = ia.call_args[0][0][1]["content"]
        self.assertNotIn("157dd4bd", enviado)  # IDs y números no se mandan a la IA
        self.assertEqual({"twin falls", "nowhere land"}, set(self.store.filas))
        self.assertFalse(self.store.filas["twin falls"]["revisada"])

        with patch.object(ia_chat, "completar_json") as ia:
            resultado = rt.completar_regiones_desconocidas(["twin falls", "Nowhere Land"], store=self.store, config_ia=CONFIG_IA)
        ia.assert_not_called()
        self.assertEqual({"twin falls": "MT"}, resultado)

    def test_correccion_manual_no_la_pisa_la_ia(self):
        self.store.guardar_nuevas([{"region": "twin falls", "region_original": "Twin Falls", "tz": "PT",
                                    "origen": "ia", "revisada": False}])
        self.store.actualizar("twin falls", "MT")
        self.store.guardar_nuevas([{"region": "twin falls", "region_original": "Twin Falls", "tz": "ET",
                                    "origen": "ia", "revisada": False}])
        self.assertEqual("MT", self.store.filas["twin falls"]["tz"])
        self.assertTrue(self.store.filas["twin falls"]["revisada"])

    def test_tz_invalida_de_la_ia_queda_desconocida(self):
        with patch.object(ia_chat, "completar_json", return_value={"regiones": [{"region": "Twin Falls", "tz": "GMT"}]}):
            resultado = rt.completar_regiones_desconocidas(["Twin Falls"], store=self.store, config_ia=CONFIG_IA)
        self.assertEqual({}, resultado)
        self.assertEqual("desconocida", self.store.filas["twin falls"]["tz"])

    def test_fallos_no_rompen(self):
        with patch.object(ia_chat, "completar_json", side_effect=ia_chat.IARateLimitError("limite")):
            self.assertEqual({}, rt.completar_regiones_desconocidas(["Twin Falls"], store=self.store, config_ia=CONFIG_IA))
        self.assertEqual({}, rt.completar_regiones_desconocidas(["Twin Falls"], store=self.store, config_ia={"activa": False}))
        # Sin Supabase configurado (la suite borra las variables): no lanza.
        self.assertEqual({}, rt.completar_regiones_desconocidas(["Twin Falls"]))


class IntegracionUsuariosASheetsTests(unittest.TestCase):
    def test_preparar_usa_regiones_aprendidas(self):
        df = pd.DataFrame({"Phone Number": ["+15550000001", "+15550000002"], "Region": ["Miami", "Twin Falls"]})
        final, resumen, sin_tz = usuarios_a_sheets.preparar_dataframe_usuarios(
            df, resolver_regiones=lambda regiones: {"Twin Falls": "MT"} if "Twin Falls" in regiones else {}
        )
        self.assertEqual(["ET", "MT"], list(final["TZ"]))
        self.assertEqual([], sin_tz)
        self.assertEqual(1, resumen["Regiones aprendidas"])

    def test_pantalla_regiones(self):
        store = rt.MemoriaRegionesStore()
        store.guardar_nuevas([{"region": "twin falls", "region_original": "Twin Falls", "tz": "PT",
                               "origen": "ia", "revisada": False}])
        cliente = app.test_client()
        with patch.object(rt, "obtener_store", return_value=store):
            html = cliente.get("/usuarios-a-sheets/regiones").get_data(as_text=True)
            self.assertIn("Twin Falls", html)
            self.assertIn("1 pendientes", html)
            r = cliente.post("/usuarios-a-sheets/regiones", data={"region": "twin falls", "tz": "MT"})
            self.assertEqual(302, r.status_code)
            r = cliente.post("/usuarios-a-sheets/regiones", data={"region": "twin falls", "tz": "XX"})
        self.assertEqual("MT", store.filas["twin falls"]["tz"])
        self.assertTrue(store.filas["twin falls"]["revisada"])

    def test_pantalla_sin_supabase_muestra_aviso(self):
        html = app.test_client().get("/usuarios-a-sheets/regiones").get_data(as_text=True)
        self.assertIn("supabase_regiones_timezone.sql", html)


if __name__ == "__main__":
    unittest.main()
