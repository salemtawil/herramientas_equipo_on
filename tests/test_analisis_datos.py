import io
import json
import unittest
import zipfile
from unittest.mock import patch

import pandas as pd
from werkzeug.datastructures import FileStorage

from utils.analisis_datos import leer_archivos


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


if __name__ == "__main__":
    unittest.main()
