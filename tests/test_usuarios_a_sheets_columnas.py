import io
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from utils.archivos import _leer_csv_desde_bytes
from tools.usuarios_a_sheets import preparar_dataframe_usuarios, resolver_columnas


def leer(texto):
    return _leer_csv_desde_bytes(texto.encode("utf-8"), dtype=str)


class ResolverColumnasTests(unittest.TestCase):
    def test_export_promo_actual(self):
        df = leer(
            "Name,Phone Number,Preferred Phone Number,Referral,Region,Country\n"
            "Ana,+15614679953,+15614679953,todemo,Miami,US\n"
        )
        cols, faltantes = resolver_columnas(df)
        self.assertEqual([], faltantes)
        self.assertEqual("Name", cols["usuario"])
        self.assertEqual("Phone Number", cols["telefono"])
        self.assertEqual("Preferred Phone Number", cols["numero_preferencial"])
        self.assertEqual("Region", cols["region"])

    def test_encabezados_no_listados_por_palabras_clave(self):
        df = leer(
            "Customer Full Name,Teléfono del cliente,Alternate Mobile,City\n"
            "Ana,+13055550000,,Miami\n"
        )
        cols, faltantes = resolver_columnas(df)
        self.assertEqual([], faltantes)
        self.assertEqual("Customer Full Name", cols["usuario"])
        self.assertEqual("Teléfono del cliente", cols["telefono"])
        self.assertEqual("Alternate Mobile", cols["numero_preferencial"])
        self.assertEqual("City", cols["region"])

    def test_solo_telefono_es_obligatorio(self):
        df = leer("Phone,Nota\n+13055550000,x\n")
        cols, faltantes = resolver_columnas(df)
        self.assertEqual([], faltantes)
        self.assertIsNone(cols["region"])

    def test_sin_telefono_falla_con_nombre_de_archivo(self):
        df = leer("Nombre,Region\nAna,Miami\n")
        with self.assertRaises(ValueError) as ctx:
            preparar_dataframe_usuarios([df], nombres_archivos=["malo.csv"])
        self.assertIn("malo.csv", str(ctx.exception))


class LinkPerfilTests(unittest.TestCase):
    def test_link_multiadmin_por_sistema(self):
        from tools.usuarios_a_sheets import SISTEMAS_PERFIL, construir_link_perfil

        self.assertEqual(
            ["compinche", "paripe", "ready4drive", "complice", "camarada", "secuaz", "chispita", "offersflow"],
            list(SISTEMAS_PERFIL),
        )
        self.assertEqual(
            "https://admin.compi.sh/paripe/users/%2B15614679953",
            construir_link_perfil("+1 (561) 467-9953", "paripe"),
        )
        self.assertEqual(
            "https://admin.compi.sh/offersflow/users/%2B15614679953",
            construir_link_perfil("+15614679953", "offersflow"),
        )
        self.assertEqual("", construir_link_perfil("", "secuaz"))


class UnificarCsvTests(unittest.TestCase):
    def test_preferido_vacio_no_agrega_cero(self):
        df = leer(
            "Name,Phone Number,Preferred Phone Number,Region\n"
            "Ana,+15614679953,+15614679953,Miami\n"
            "Bea,+18015090707,,Salt Lake City\n"
        )
        final, _, _ = preparar_dataframe_usuarios(df)
        self.assertEqual("15614679953", final.loc[0, "Preferido"])
        self.assertEqual("", final.loc[1, "Preferido"])
        self.assertEqual(
            "https://admin.compi.sh/compinche/users/%2B15614679953",
            final.loc[0, "Perfil"],
        )

    def test_varios_csv_se_unifican_y_deduplican(self):
        a = leer(
            "Name,Phone Number,Preferred Phone Number,Region\n"
            "Ana,+15614679953,,Miami\n"
            "Bea,+18015090707,,Salt Lake City\n"
        )
        b = leer(
            "nombre;telefono;region\n"
            "Ana repetida;15614679953;Miami\n"
            "Caro;+13125550000;Chicago\n"
        )
        final, resumen, _ = preparar_dataframe_usuarios([a, b], nombres_archivos=["a.csv", "b.csv"])
        self.assertEqual(["Ana", "Bea", "Caro"], list(final["Nombre"]))
        self.assertEqual(2, resumen["Archivos procesados"])
        self.assertEqual(4, resumen["Filas originales"])
        self.assertEqual(1, resumen["Duplicados eliminados"])
        self.assertEqual(["ET", "MT", "CT"], list(final["TZ"]))


if __name__ == "__main__":
    unittest.main()
