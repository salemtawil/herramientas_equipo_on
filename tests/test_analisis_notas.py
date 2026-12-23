import unittest

import pandas as pd

from utils.analisis_datos import MAX_PROMPT_CHARS, construir_prompt, perfilar_tabla
from utils.analisis_notas import IndiceDatos, cifras_sin_respaldo, cuidar_idioma, formato_pct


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
        prompt = ind.prompt_notas(avisos=avisos)
        for nota in ("lista de espera", "Cortó la llamada", "Olvidó la contraseña", "No contesta"):
            self.assertIn(nota, prompt)
        self.assertEqual(avisos, [])
        # Las repetidas viajan una vez con su cantidad y sin el nombre de quien atendió.
        self.assertIn("×76 [Contestó: No] No contesta", prompt)

    def test_cruces_exactos_entre_categorias(self):
        ind, perfil = indice()
        prompt = construir_prompt([perfil], {}, [], pregunta="¿cómo va cada agente?", indice=ind)
        self.assertIn('"Contestó × Agente"', prompt)
        self.assertIn('"Sí × Ana":12', prompt)

    def test_columnas_vacias_no_van_a_la_ia(self):
        ind, perfil = indice()
        self.assertNotIn("Vacía", construir_prompt([perfil], {}, [], indice=ind))

    def test_pide_tono_que_no_culpe_a_los_agentes(self):
        prompt = construir_prompt([], {}, [])
        self.assertIn("receptividad", prompt)
        self.assertIn("agentes", prompt)

    def test_segunda_nota_viaja_junto_a_la_primera(self):
        df = tabla_contactos()
        df["Nota 2"] = [None] * 99 + ["En inglés explicó que su cuenta fue cerrada"]
        ind, perfil = indice(df)
        prompt = ind.prompt_notas()
        self.assertIn("Notas: No contesta / Nota 2: En inglés explicó que su cuenta fue cerrada", prompt)

    def test_idioma_se_pide_como_segunda_llamada_pendiente(self):
        ind, perfil = indice()
        prompt = ind.prompt_notas()
        self.assertIn("Pendiente de segunda llamada en inglés", prompt)
        self.assertIn("segunda nota", prompt)

    def test_notas_largas_respetan_tope_y_avisan(self):
        df = pd.DataFrame({"Notas": [f"nota número {i} " + "x" * 200 for i in range(2000)]})
        ind, perfil = indice(df)
        avisos = []
        prompt = ind.prompt_notas(avisos=avisos)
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
        self.ind.prompt_notas()

    def resolver(self, **grupo):
        base = {"titulo": "Usuarios que contestaron", "columna": "Contestó", "valor": "TRUE", "temas": [
            {"id": "T2", "tema": "Cortan la llamada", "detalle": "d", "notas": ids_con(self.ind, "Cortó")},
            {"id": "T1", "tema": "Sin cuenta activa", "detalle": "d", "notas": ids_con(self.ind, "espera")},
        ]}
        return self.ind.resolver({"notas": [dict(base, **grupo)]})

    def test_el_servidor_cuenta_y_ordena_los_temas(self):
        grupo = self.resolver()["notas"][0]
        self.assertEqual(grupo["base"], 24)
        self.assertEqual([(t["tema"], t["cantidad"], t["pct"]) for t in grupo["temas"]][:2],
                         [("Sin cuenta activa", 10, 41.7), ("Cortan la llamada", 6, 25.0)])
        self.assertEqual(sum(t["cantidad"] for t in grupo["temas"]), 24)

    def test_una_nota_no_se_cuenta_dos_veces_ni_fuera_de_la_base(self):
        espera, ajenas = ids_con(self.ind, "espera"), ids_con(self.ind, "No contesta")
        grupo = self.resolver(temas=[
            {"id": "T1", "tema": "A", "notas": espera + ajenas + ["N999", None]},
            {"id": "T2", "tema": "B", "notas": espera},
        ])["notas"][0]
        self.assertEqual([(t["tema"], t["cantidad"]) for t in grupo["temas"]][:1], [("A", 10)])
        self.assertNotIn("B", [t["tema"] for t in grupo["temas"]])
        self.assertEqual(sum(t["cantidad"] for t in grupo["temas"]), 24)

    def test_columna_inventada_usa_las_filas_con_nota_y_no_el_titulo(self):
        grupo = self.resolver(columna="No existe")["notas"][0]
        self.assertEqual(grupo["base"], 96)
        self.assertNotIn("contestaron", grupo["titulo"])

    def test_nunca_sale_otras_notas_se_citan_las_que_faltan(self):
        tema = [t for t in self.resolver()["notas"][0]["temas"] if t["tema"] == "Situaciones puntuales"][0]
        self.assertEqual(tema["cantidad"], 4)
        for nota in ("Solo habla inglés", "Pide el enlace de nuevo", "Olvidó la contraseña", "No le interesa"):
            self.assertIn(nota, tema["detalle"])

    def test_tema_con_nombre_vago_no_se_acepta(self):
        grupo = self.resolver(temas=[{"id": "T1", "tema": "Otras notas", "detalle": "d", "notas": ids_con(self.ind, "espera")}])["notas"][0]
        self.assertNotIn("Otras notas", [t["tema"] for t in grupo["temas"]])

    def test_sin_nota_se_explica_con_las_demas_columnas(self):
        df = tabla_contactos().assign(SMS=[True] * 22 + [False] * 78)
        ind, _ = indice(df)
        ind.bloque_notas(50000, [])
        grupo = ind.resolver({"notas": [{"columna": "Contestó", "valor": "Sí", "temas": [
            {"tema": "A", "notas": ids_con(ind, "espera")}]}]})["notas"][0]
        tema = grupo["temas"][-1]
        self.assertEqual((tema["tema"], tema["cantidad"]), ("Sin nota escrita en el archivo", 4))
        self.assertIn("SMS: Sí en 2 (50,0 %) y No en 2 (50,0 %)", tema["detalle"])
        self.assertNotIn("Ana", tema["detalle"])

    def test_temas_de_un_grupo_aparte_pasan_al_grupo_que_corresponde(self):
        """Caso real: los errores de mensajería iban en un grupo aparte y quedaban como «otras notas»."""
        df = tabla_contactos()
        df.loc[90:, "Notas"] = "Número inexistente"
        ind, _ = indice(df)
        ind.bloque_notas(50000, [])
        r = ind.resolver({"notas": [
            {"titulo": "Contestaron", "columna": "Contestó", "valor": "Sí", "temas": [{"id": "T1", "tema": "A", "notas": ids_con(ind, "espera")}]},
            {"titulo": "Sin respuesta", "columna": "Contestó", "valor": "No", "temas": [{"id": "T2", "tema": "No atendió", "notas": ids_con(ind, "No contesta")}]},
            {"titulo": "Situaciones", "columna": "", "valor": "", "temas": [{"id": "T3", "tema": "Número inválido", "notas": ids_con(ind, "inexistente")}]},
        ]})
        self.assertEqual([g["titulo"] for g in r["notas"]], ["Contestaron", "Sin respuesta"])
        self.assertEqual([(t["tema"], t["cantidad"]) for t in r["notas"][1]["temas"]], [("No atendió", 66), ("Número inválido", 10)])

    def test_grupos_cubren_todos_los_registros(self):
        grupos = self.resolver()["notas"]
        self.assertEqual([(g["titulo"], g["base"]) for g in grupos],
                         [("Usuarios que contestaron", 24), ("Registros con Contestó: No", 76)])

    def test_segunda_pasada_clasifica_lo_que_falto(self):
        respuesta = {"notas": [{"titulo": "Contestaron", "columna": "Contestó", "valor": "Sí", "temas": [
            {"id": "T1", "tema": "Sin cuenta", "detalle": "d", "notas": ids_con(self.ind, "espera")}]}]}
        prompt = self.ind.prompt_pendientes(respuesta)
        self.assertIn("Olvidó la contraseña", prompt)
        self.assertIn("Sin cuenta", prompt)  # los temas que ya existen, para reutilizarlos
        self.assertNotIn("Está en lista de espera", prompt)
        extra = {"temas": [
            {"grupo": 1, "id": "", "tema": "Recuperar acceso", "detalle": "x", "notas": ids_con(self.ind, "contraseña") + ids_con(self.ind, "enlace")},
            {"grupo": 1, "id": "T1", "notas": ids_con(self.ind, "interesa")},
            {"grupo": 99, "tema": "Z", "notas": ["N1"]}, "basura"]}
        temas = {t["tema"]: t["cantidad"] for t in self.ind.resolver(respuesta, extra)["notas"][0]["temas"]}
        self.assertEqual((temas["Sin cuenta"], temas["Recuperar acceso"]), (11, 2))

    def test_sin_pendientes_no_hay_segunda_pasada(self):
        todas = [{"id": "T1", "tema": "Todo", "notas": list(self.ind.grupos)}]
        self.assertEqual(self.ind.prompt_pendientes({"notas": [{"titulo": "x", "temas": todas}]}), "")
        self.assertEqual(self.ind.prompt_pendientes({"notas": []}), "")

    def indicadores(self, *pedidos):
        return self.ind.indicadores({"indicadores": list(pedidos)}, [])

    def test_indicadores_se_calculan_en_el_servidor(self):
        self.assertEqual(self.indicadores(
            {"etiqueta": "Contestaron", "columna": "contestó", "valor": True, "cantidad": 999},
            {"etiqueta": "Repetido", "columna": "Contestó", "valor": "Sí"},
            {"etiqueta": "Inventado", "columna": "Contestó", "valor": "quizás"},
        ), [{"etiqueta": "Contestaron (Contestó: Sí)", "cantidad": 24, "pct": 24.0}])

    def test_un_agente_no_es_un_indicador(self):
        """Caso real: «Total de registros gestionados» mostraba los registros de un solo agente."""
        self.assertEqual(self.indicadores({"etiqueta": "Total de registros gestionados", "columna": "Agente", "valor": "Ana"}), [])

    def test_respuesta_rara_de_la_ia_no_falla(self):
        for valor in (None, "texto", [1, "x", {"temas": "x"}, {"temas": [1, {"notas": 5}]}], {"a": 1}):
            r = self.ind.resolver({"notas": valor, "inconsistencias": valor})
            self.assertEqual((r["notas"], r["inconsistencias"]), ([], []))
            self.assertEqual(self.ind.indicadores({"indicadores": valor}, []), [])

    def test_sin_columna_se_separa_segun_las_notas(self):
        """Caso real: la columna «Contesto?» venía vacía y no se sabía quién contestó."""
        df = tabla_contactos().assign(**{"Contestó": None})
        ind, _ = indice(df)
        ind.prompt_notas()
        grupos = ind.resolver({"notas": [{"titulo": "Todos", "columna": "", "valor": "", "temas": [
            {"id": "T1", "tema": "Sin cuenta", "contesto": "sí", "notas": ids_con(ind, "espera")},
            {"id": "T2", "tema": "Cortó", "contesto": True, "notas": ids_con(ind, "Cortó")},
            {"id": "T3", "tema": "No atendió", "contesto": "no", "notas": ids_con(ind, "No contesta")}]}]})["notas"]
        self.assertEqual([(g["titulo"], g["base"]) for g in grupos], [
            ("Usuarios que contestaron", 16), ("Usuarios con los que no hubo contacto", 76), ("Notas por revisar", 4)])
        self.assertEqual(grupos[0]["temas"][0]["pct"], 62.5)
        self.assertEqual(ind.indicadores({}, grupos), [
            {"etiqueta": "Usuarios que contestaron (según las notas)", "cantidad": 16, "pct": 16.0},
            {"etiqueta": "Usuarios con los que no hubo contacto (según las notas)", "cantidad": 76, "pct": 76.0},
            {"etiqueta": "Sin cuenta", "cantidad": 10, "pct": None},
            {"etiqueta": "Cortó", "cantidad": 6, "pct": None}])

    def test_avisa_si_la_columna_de_contacto_esta_vacia(self):
        self.assertIn("Contestó", indice(tabla_contactos().assign(**{"Contestó": None}))[0].avisos[0])
        self.assertEqual(self.ind.avisos, [])

    def test_inconsistencias_las_cuenta_el_servidor(self):
        r = self.ind.resolver({"notas": [], "inconsistencias": [
            {"tema": "Marcado No pero contestó", "detalle": "d", "notas": ids_con(self.ind, "Cortó")}]})
        self.assertEqual(r["inconsistencias"], [{"tema": "Marcado No pero contestó", "detalle": "d", "cantidad": 6}])

    def test_la_redaccion_recibe_los_totales_y_no_frases_sueltas(self):
        """Caso real: el texto decía 27 no contestaron (una sola frase exacta) y la tabla 60."""
        perfil = perfilar_tabla("contactos.csv", tabla_contactos())
        resultado = self.resolver()
        prompt = construir_prompt([perfil], {}, [], indice=self.ind, resultado=resultado)
        self.assertIn('"tema": "Sin cuenta activa"', prompt)
        self.assertIn('"porcentaje": "41,7 %"', prompt)
        self.assertNotIn('["No contesta", 76]', prompt)
        self.assertNotIn('["Ana", 50]', prompt)
        self.assertNotIn("× Agente", prompt)

    def test_cifras_sin_respaldo(self):
        prompt = "Instrucciones: 5 a 24\n\n## Datos\n94 registros, 9 (9,6 %) inválidos, vacíos 98.9"
        analisis = {"conclusion_ejecutiva": "Hubo 94 registros. Son 24 números inválidos. El 9,6 % y el 98,9%.",
                    "hallazgos": ["Son 9 casos"], "recomendaciones": ["Reintentar en 48 horas"]}
        self.assertEqual(cifras_sin_respaldo(analisis, prompt), ["Son 24 números inválidos."])

    def test_no_queda_barrera_idiomatica(self):
        self.assertEqual(cuidar_idioma("superada la barrera idiomática"), "superada la diferencia de idioma")
        self.assertEqual(cuidar_idioma("Las barreras del idioma"), "Las diferencias de idioma")
        grupo = self.resolver(temas=[{"id": "T1", "tema": "Barrera del idioma", "detalle": "Hay barrera de idioma",
                                      "notas": ids_con(self.ind, "inglés")}])["notas"][0]
        tema = next(t for t in grupo["temas"] if t["cantidad"] == 1)
        self.assertEqual((tema["tema"], tema["detalle"]), ("Pendiente de segunda llamada por idioma", "Hay diferencia de idioma"))

    def test_cada_tema_lleva_sus_numeros_y_no_van_a_la_ia(self):
        df = tabla_contactos()
        df["Teléfono"] = [f"+6140000{i:04d}" for i in range(100)]
        df.loc[1, "Teléfono"] = None
        ind, perfil = indice(df)
        clasificar = ind.prompt_notas()
        r = ind.resolver({"notas": [{"titulo": "Contestaron", "columna": "Contestó", "valor": "Sí", "temas": [
            {"id": "T1", "tema": "En espera", "notas": ids_con(ind, "espera")}]}]})
        temas = {t["tema"]: t for t in r["notas"][0]["temas"]}
        self.assertEqual(temas["En espera"]["numeros"], ["+61400000000"] + [f"+6140000{i:04d}" for i in range(2, 10)])
        self.assertEqual(temas["Situaciones puntuales"]["numeros"][0], "+61400000010")
        self.assertEqual(len(temas["Sin nota escrita en el archivo"]["numeros"]), 4)
        redactar = construir_prompt([perfil], {}, [], indice=ind, resultado=r)
        self.assertNotIn("+61400000002", clasificar + redactar)

    def test_columna_de_telefono(self):
        def numeros(**columnas):
            return indice(pd.DataFrame(dict(columnas, Nota=["Cortó la llamada", "No contesta"])))[0].tablas[0]["numeros"]

        self.assertEqual(numeros(Celular=[61400000001.0, None]), ["61400000001", ""])
        self.assertEqual(numeros(**{"Número": ["0412 345-678", "0412 345-679"]}), ["0412 345-678", "0412 345-679"])
        self.assertEqual(numeros(**{"Número de ticket": ["12", "13"]}), ["", ""])
        self.assertEqual(numeros(**{"# Chat": ["1234567890", "1234567891"]}), ["", ""])
        self.assertEqual(numeros(Cliente=["+13050000001", "+13050000002"]), ["+13050000001", "+13050000002"])

    def test_pide_separar_motivos_distintos(self):
        prompt = self.ind.prompt_notas()
        self.assertIn("cuenta de Flex cerrada", prompt)
        self.assertIn("el motivo más concreto", prompt)

    def test_formato_pct(self):
        self.assertEqual(formato_pct(41.7), "41,7 %")


if __name__ == "__main__":
    unittest.main()
