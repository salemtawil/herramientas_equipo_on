import io
import json
import unittest
import zipfile
from unittest.mock import patch

import pandas as pd
from werkzeug.datastructures import FileStorage

from utils.analisis_datos import (
    MAX_PROMPT_CHARS,
    SECCIONES,
    analisis_a_markdown,
    construir_prompt,
    leer_archivos,
    muestra_texto,
    parsear_analisis,
    perfilar_tabla,
)


def fs(nombre, contenido):
    return FileStorage(stream=io.BytesIO(contenido), filename=nombre)


def xlsx_dos_hojas():
    salida = io.BytesIO()
    with pd.ExcelWriter(salida, engine="openpyxl") as writer:
        pd.DataFrame({"a": [1, 2]}).to_excel(writer, sheet_name="Ene", index=False)
        pd.DataFrame({"b": [3]}).to_excel(writer, sheet_name="Feb", index=False)
    return salida.getvalue()


def docx_minimo(parrafos):
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    cuerpo = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in parrafos)
    xml = f'<?xml version="1.0"?><w:document xmlns:w="{ns}"><w:body>{cuerpo}</w:body></w:document>'
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return salida.getvalue()


class AnalisisLecturaTests(unittest.TestCase):
    def test_csv_con_punto_y_coma_es_tabla(self):
        r = leer_archivos([fs("a.csv", "agente;nota\nAna;5\nLuis;3\n".encode("latin-1"))])
        self.assertEqual(r["tablas"][0]["nombre"], "a.csv")
        self.assertEqual(list(r["tablas"][0]["df"].columns), ["agente", "nota"])

    def test_xlsx_cada_hoja_es_una_tabla(self):
        nombres = [t["nombre"] for t in leer_archivos([fs("b.xlsx", xlsx_dos_hojas())])["tablas"]]
        self.assertEqual(nombres, ["b.xlsx · Ene", "b.xlsx · Feb"])

    def test_docx_extrae_parrafos(self):
        r = leer_archivos([fs("c.docx", docx_minimo(["Hola", "Mundo"]))])
        self.assertIn("Hola", r["textos"][0]["texto"])
        self.assertIn("Mundo", r["textos"][0]["texto"])

    def test_doc_viejo_da_aviso(self):
        r = leer_archivos([fs("d.doc", b"\xd0\xcf")])
        self.assertIn("guárdalo como .docx", r["avisos"][0])

    def test_pdf_sin_texto_da_aviso(self):
        with patch(
            "utils.analisis_datos.extract_text_from_pdf",
            return_value=("", "e.pdf: no se pudo extraer texto del PDF."),
        ):
            r = leer_archivos([fs("e.pdf", b"%PDF")])
        self.assertEqual(r["textos"], [])
        self.assertIn("no se pudo extraer texto", r["avisos"][0])

    def test_supera_limite_total_omite_archivo(self):
        r = leer_archivos([fs("x.txt", b"a" * 3_000_000), fs("y.txt", b"b" * 3_000_000)])
        self.assertEqual(len(r["textos"]), 1)
        self.assertIn("4 MB", r["avisos"][0])

    def test_sin_archivos_lanza_error(self):
        with self.assertRaises(ValueError):
            leer_archivos([])


class AnalisisPerfilTests(unittest.TestCase):
    def test_perfil_numero_texto_y_duplicados(self):
        df = pd.DataFrame({"agente": ["Ana", "Ana", "Luis", "Ana"], "nota": ["5", "5", "3", "4,5"]})
        p = perfilar_tabla("t", df)
        self.assertEqual((p["filas"], p["columnas"], p["duplicados"]), (4, 2, 1))
        nota = p["detalle"][1]
        self.assertEqual(nota["tipo"], "número")
        self.assertEqual(nota["max"], 5.0)
        self.assertEqual(nota["suma"], 17.5)
        self.assertEqual(p["detalle"][0]["top"][0], ["Ana", 3])

    def test_perfil_fecha(self):
        p = perfilar_tabla("t", pd.DataFrame({"f": ["01/12/2026", "15/12/2026"]}))
        col = p["detalle"][0]
        self.assertEqual((col["tipo"], col["min"], col["max"]), ("fecha", "2026-12-01", "2026-12-15"))

    def test_columna_vacia_y_mezclada_sin_nan(self):
        p = perfilar_tabla("t", pd.DataFrame({"v": [None, None], "m": ["1", "hola"]}))
        self.assertEqual(p["detalle"][0]["tipo"], "vacía")
        self.assertEqual(p["detalle"][1]["tipo"], "texto")
        json.dumps(p, allow_nan=False)

    def test_numeros_nativos_de_pandas(self):
        p = perfilar_tabla("t", pd.DataFrame({"n": [1, 2, 3]}))
        self.assertEqual(p["detalle"][0]["promedio"], 2.0)
        json.dumps(p, allow_nan=False)

    def test_muestra_limita_filas(self):
        texto = muestra_texto(pd.DataFrame({"a": range(100)}), max_filas=30)
        self.assertEqual(len(texto.strip().splitlines()), 31)


class AnalisisPromptTests(unittest.TestCase):
    def setUp(self):
        self.perfil = perfilar_tabla("t", pd.DataFrame({"a": [1], "b": [2]}))

    def test_prompt_pide_json_y_no_inventar(self):
        p = construir_prompt([self.perfil], {"t": "a,b\n1,2"}, [], pregunta="¿quién bajó?")
        for clave, _ in SECCIONES:
            self.assertIn(clave, p)
        self.assertIn("No inventes cifras", p)
        self.assertIn("¿quién bajó?", p)

    def test_prompt_respeta_tope_con_csv_grande(self):
        df = pd.DataFrame({"t": ["x" * 500] * 5000, "n": range(5000)})
        p = construir_prompt(
            [perfilar_tabla("g", df)], {"g": muestra_texto(df)}, [{"nombre": "d", "texto": "y" * 200000}]
        )
        self.assertLessEqual(len(p), MAX_PROMPT_CHARS)
        self.assertIn('"filas": 5000', p)

    def test_parsear_json_con_bloque_de_codigo(self):
        a = parsear_analisis('```json\n{"resumen": "R", "hallazgos": ["h1"]}\n```')
        self.assertEqual(a["resumen"], "R")
        self.assertEqual(a["hallazgos"], ["h1"])
        self.assertEqual(a["conclusiones"], [])

    def test_prompt_pide_conclusion_ejecutiva(self):
        p = construir_prompt([self.perfil], {}, [])
        self.assertIn("conclusion_ejecutiva", p)
        self.assertIn("gerencia", p)

    def test_parsear_conclusion_es_texto(self):
        a = parsear_analisis({"conclusion_ejecutiva": ["a", "b"]})
        self.assertEqual(a["conclusion_ejecutiva"], "a\nb")

    def test_parsear_dict_del_conector(self):
        a = parsear_analisis({"resumen": "R", "conclusiones": "una sola"})
        self.assertEqual(a["resumen"], "R")
        self.assertEqual(a["conclusiones"], ["una sola"])

    def test_parsear_texto_libre(self):
        self.assertEqual(parsear_analisis("no es json"), {"texto_libre": "no es json"})

    def test_markdown_incluye_secciones_y_perfil(self):
        analisis = {
            "resumen": "R", "respuesta_pregunta": "", "hallazgos": ["h1"],
            "calidad_datos": [], "conclusiones": [], "recomendaciones": [],
        }
        md = analisis_a_markdown(analisis, [self.perfil])
        self.assertIn("## Resumen", md)
        self.assertIn("- h1", md)
        self.assertNotIn("Respuesta a tu pregunta", md)
        self.assertIn("## Perfil de los datos", md)


class AnalisisRevisionTests(unittest.TestCase):
    def test_csv_de_una_columna_no_se_parte(self):
        df = leer_archivos([fs("u.csv", b"agente\nAna\nLuis\n")])["tablas"][0]["df"]
        self.assertEqual(list(df.columns), ["agente"])
        self.assertEqual(len(df), 2)

    def test_csv_con_comillas_y_coma(self):
        df = leer_archivos([fs("q.csv", b'a,b\n"1,5",2\n')])["tablas"][0]["df"]
        self.assertEqual(list(df.columns), ["a", "b"])

    def test_duraciones_no_son_fechas(self):
        p = perfilar_tabla("t", pd.DataFrame({"Worktime": ["01:00:00", "07:45:10"]}))
        col = p["detalle"][0]
        self.assertEqual(col["tipo"], "duración")
        self.assertEqual((col["min"], col["max"], col["suma"]), ("1:00:00", "7:45:10", "8:45:10"))

    def test_deteccion_de_fecha_prueba_primero_una_muestra(self):
        import utils.analisis_datos as ad
        llamadas = []
        original = ad._a_fecha

        def espia(serie):
            llamadas.append(len(serie))
            return original(serie)

        df = pd.DataFrame({"ticket": [f"TCK-{i}-abc" for i in range(1000)]})
        with patch.object(ad, "_a_fecha", side_effect=espia):
            perfilar_tabla("t", df)
        self.assertEqual(llamadas, [200])

    def test_tabla_ancha_respeta_tope_y_avisa(self):
        df = pd.DataFrame({f"columna_{i}": ["valor de texto"] * 3 for i in range(300)})
        avisos = []
        p = construir_prompt([perfilar_tabla("ancha", df)], {"ancha": muestra_texto(df)}, [], avisos=avisos)
        self.assertLessEqual(len(p), MAX_PROMPT_CHARS)
        self.assertIn('"filas": 3', p)
        self.assertIn("columna_299", p)
        self.assertTrue(any("ancha" in a and "recort" in a for a in avisos))

    def test_textos_recortados_generan_aviso(self):
        avisos = []
        construir_prompt([], {}, [{"nombre": "largo.pdf", "texto": "y" * 200000}], avisos=avisos)
        self.assertTrue(any("recort" in a for a in avisos))


class AnalisisMenoresTests(unittest.TestCase):
    def test_archivo_grande_no_bloquea_los_siguientes(self):
        r = leer_archivos([
            fs("a.txt", b"a" * 1_000_000), fs("b.txt", b"b" * 3_500_000), fs("c.txt", b"c" * 100_000),
        ])
        self.assertEqual([t["nombre"] for t in r["textos"]], ["a.txt", "c.txt"])
        self.assertEqual(len(r["avisos"]), 1)

    def test_celdas_con_solo_espacios_son_vacias(self):
        col = perfilar_tabla("t", pd.DataFrame({"c": ["  ", "  ", "Ana"]}))["detalle"][0]
        self.assertEqual(col["vacios"], 2)
        self.assertEqual(col["top"], [["Ana", 1]])

    def test_separador_de_miles(self):
        suma = lambda valores: perfilar_tabla("t", pd.DataFrame({"n": valores}))["detalle"][0]["suma"]
        self.assertEqual(suma(["1,234", "2,500"]), 3734.0)
        self.assertEqual(suma(["1.234,50", "100,50"]), 1335.0)
        self.assertEqual(suma(["1,234.50", "100.50"]), 1335.0)
        self.assertEqual(suma(["4,5", "3,25"]), 7.75)

    def test_columna_si_no(self):
        for valores in ([True, False, True], ["Sí", "No", "Sí"]):
            col = perfilar_tabla("t", pd.DataFrame({"b": valores}))["detalle"][0]
            self.assertEqual(col["tipo"], "sí/no")
            self.assertIsNone(col["promedio"])

    def test_nombres_repetidos_se_distinguen(self):
        csv = b"a,b\n1,2\n"
        nombres = [t["nombre"] for t in leer_archivos([fs("a.csv", csv), fs("a.csv", csv)])["tablas"]]
        self.assertEqual(nombres, ["a.csv", "a.csv (2)"])

    def test_docx_que_se_descomprime_enorme_se_rechaza(self):
        salida = io.BytesIO()
        with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("word/document.xml", b" " * (60 * 1024 * 1024))
        r = leer_archivos([fs("bomba.docx", salida.getvalue())])
        self.assertEqual(r["textos"], [])
        self.assertIn("demasiado grande", r["avisos"][0])


if __name__ == "__main__":
    unittest.main()
