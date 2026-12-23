import unittest

import pandas as pd

from utils.analisis_datos import MAX_PROMPT_CHARS, construir_prompt, perfilar_tabla
from utils.analisis_notas import IndiceDatos, aplicar_cifras, formato_pct


def tabla_contactos():
    """24 contestaron (10 sin cuenta, 6 cortan, 4 otras notas, 4 sin nota) y 76 no contestaron."""
    notas = (
        ["Está en lista de espera de Amazon Flex"] * 10
        + ["Cortó la llamada"] * 6
        + ["Solo habla inglés", "Pide el enlace de nuevo", "Olvidó la contraseña", "No le interesa"]
        + [None] * 4
        + ["No contesta"] * 76
    )
    return pd.DataFrame({
        "Usuario": [f"Usuario {i}" for i in range(100)],
        "Contestó": [True] * 24 + [False] * 76,
        "Agente": ["Ana", "Luis"] * 50,
        "Vacía": [None] * 100,
        "Notas": notas,
    })


def indice(df=None, nombre="contactos.csv"):
    df = tabla_contactos() if df is None else df
    perfil = perfilar_tabla(nombre, df)
    return IndiceDatos([{"nombre": nombre, "df": df}], [perfil]), perfil


def ids_con(ind, texto):
    return [i for i, g in ind.grupos.items() if texto in g["texto"]]


class NotasPromptTests(unittest.TestCase):
    def test_todas_las_notas_llegan_a_la_ia(self):
        ind, perfil = indice()
        avisos = []
        prompt = construir_prompt([perfil], {}, [], avisos=avisos, indice=ind)
        for nota in ("lista de espera", "Cortó la llamada", "Olvidó la contraseña", "No contesta"):
            self.assertIn(nota, prompt)
        self.assertEqual(avisos, [])
        # Las repetidas viajan una vez con su cantidad y sin el nombre de quien atendió.
        self.assertIn("×76 [Contestó: No] No contesta", prompt)

    def test_cruces_exactos_entre_categorias(self):
        ind, perfil = indice()
        prompt = construir_prompt([perfil], {}, [], indice=ind)
        self.assertIn('"Contestó × Agente"', prompt)
        self.assertIn('"Sí × Ana":12', prompt)

    def test_columnas_vacias_no_van_a_la_ia(self):
        ind, perfil = indice()
        self.assertNotIn("Vacía", construir_prompt([perfil], {}, [], indice=ind))

    def test_pide_tono_que_no_culpe_a_los_agentes(self):
        prompt = construir_prompt([], {}, [])
        self.assertIn("receptividad", prompt)
        self.assertIn("agentes", prompt)

    def test_notas_largas_respetan_tope_y_avisan(self):
        df = pd.DataFrame({"Notas": [f"nota número {i} " + "x" * 200 for i in range(2000)]})
        ind, perfil = indice(df)
        avisos = []
        prompt = construir_prompt([perfil], {}, [], avisos=avisos, indice=ind)
        self.assertLessEqual(len(prompt), MAX_PROMPT_CHARS)
        self.assertTrue(any("notas" in a for a in avisos))
        r = ind.resolver({"notas": [{"titulo": "Todas", "temas": [{"id": "T1", "tema": "A", "notas": ["N1"]}]}]})
        self.assertLess(r["notas"][0]["base"], 2000)  # solo lo que la IA leyó
        self.assertIn("2000", r["alcance_notas"])

    def test_nota_numerica_no_es_columna_de_notas(self):
        ind, _ = indice(pd.DataFrame({"agente": ["Ana", "Luis"], "nota": [5, 3]}))
        self.assertFalse(ind.tiene_notas)

    def test_detecta_texto_largo_sin_nombre_conocido(self):
        df = pd.DataFrame({"Gestión": [f"El usuario {i} dice que volverá a llamar luego" for i in range(10)]})
        self.assertTrue(indice(df)[0].tiene_notas)


class NotasCifrasTests(unittest.TestCase):
    def setUp(self):
        self.ind, perfil = indice()
        construir_prompt([perfil], {}, [], indice=self.ind)

    def resolver(self, **grupo):
        base = {"titulo": "Usuarios que contestaron", "columna": "Contestó", "valor": "TRUE", "temas": [
            {"id": "T2", "tema": "Cortan la llamada", "detalle": "d", "notas": ids_con(self.ind, "Cortó")},
            {"id": "T1", "tema": "Sin cuenta activa", "detalle": "d", "notas": ids_con(self.ind, "espera")},
        ]}
        return self.ind.resolver({"notas": [dict(base, **grupo)]})

    def test_el_servidor_cuenta_y_ordena_los_temas(self):
        grupo = self.resolver()["notas"][0]
        self.assertEqual(grupo["base"], 24)
        self.assertEqual([(t["tema"], t["cantidad"], t["pct"]) for t in grupo["temas"]],
                         [("Sin cuenta activa", 10, 41.7), ("Cortan la llamada", 6, 25.0)])
        self.assertEqual((grupo["otras"], grupo["sin_nota"]), (4, 4))

    def test_una_nota_no_se_cuenta_dos_veces_ni_fuera_de_la_base(self):
        espera, ajenas = ids_con(self.ind, "espera"), ids_con(self.ind, "No contesta")
        grupo = self.resolver(temas=[
            {"id": "T1", "tema": "A", "notas": espera + ajenas + ["N999", None]},
            {"id": "T2", "tema": "B", "notas": espera},
        ])["notas"][0]
        self.assertEqual([(t["tema"], t["cantidad"]) for t in grupo["temas"]], [("A", 10)])

    def test_columna_inventada_usa_las_filas_con_nota_y_no_el_titulo(self):
        grupo = self.resolver(columna="No existe")["notas"][0]
        self.assertEqual(grupo["base"], 96)
        self.assertNotIn("contestaron", grupo["titulo"])

    def test_situaciones_sueltas_no_muestran_el_resto(self):
        grupo = self.resolver(titulo="Situaciones adicionales", columna="", valor="")["notas"][0]
        self.assertEqual((grupo["titulo"], grupo["base"], grupo["otras"]), ("Situaciones adicionales", 96, 0))

    def test_indicadores_se_calculan_en_el_servidor(self):
        r = self.ind.resolver({"indicadores": [
            {"etiqueta": "Contestaron", "columna": "contestó", "valor": True, "cantidad": 999},
            {"etiqueta": "Inventado", "columna": "Contestó", "valor": "quizás"},
        ]})
        self.assertEqual(r["indicadores"], [{"etiqueta": "Contestaron", "cantidad": 24, "pct": 24.0}])

    def test_respuesta_rara_de_la_ia_no_falla(self):
        for valor in (None, "texto", [1, "x", {"temas": "x"}, {"temas": [1, {"notas": 5}]}], {"a": 1}):
            r = self.ind.resolver({"notas": valor, "indicadores": valor})
            self.assertEqual((r["notas"], r["indicadores"]), ([], []))

    def test_marcas_en_el_texto_se_cambian_por_cifras_exactas(self):
        cifras = self.resolver()["cifras"]
        analisis = {"resumen": "[[T1]] no tienen cuenta y [[T9]] piden ayuda", "hallazgos": ["[[ T2 ]] cortan"]}
        self.assertEqual(aplicar_cifras(analisis, cifras), {
            "resumen": "10 (41,7 %) no tienen cuenta y varios piden ayuda", "hallazgos": ["6 (25,0 %) cortan"]})

    def test_formato_pct(self):
        self.assertEqual(formato_pct(41.7), "41,7 %")


if __name__ == "__main__":
    unittest.main()
