"""Notas de texto libre y cruces para Análisis de datos.

La IA lee todas las notas y dice a qué tema pertenece cada una (N1, N2...); las cantidades y los
porcentajes los cuenta el servidor, así son exactos aunque la IA se equivoque sumando.
"""

import json
import re
from collections import Counter
from itertools import combinations

MAX_VALORES_CATEGORIA = 12
MAX_CATEGORIAS = 8
MAX_COLUMNAS_NOTA = 3
MAX_CHARS_NOTA = 600
MAX_INDICADORES = 5
VACIO = "(vacío)"
PATRON_COLUMNA_NOTAS = re.compile(r"nota|observ|coment|feedback|sugeren|recomend", re.IGNORECASE)
# El tema de una nota no depende de quién atendió: sin el nombre se agrupan más y no se señala a nadie.
PATRON_COLUMNA_PERSONA = re.compile(r"agente|asesor|operador|responsable|gestor", re.IGNORECASE)
# Un tema con estos nombres no explica nada: sus notas se tratan como sin clasificar.
PATRON_TEMA_VAGO = re.compile(
    r"^(otr[oa]s?( (notas?|temas?|casos?|motivos?|situaciones|registros))?|varios|general(es)?|miscel[aá]ne[oa]s?|"
    r"sin (clasificar|t[ií]tulo))?$",
    re.IGNORECASE,
)
PATRON_TELEFONO = re.compile(r"\+?\d[\d\s().-]{6,}\d")
PATRON_COLUMNA_TELEFONO = re.compile(
    r"phone|tel[eé]f|\btel\b|celular|whats|\bm[oó]vil(es)?\b|^\s*n[uú]m(ero)?s?\.?\s*$", re.IGNORECASE
)
PATRON_NUMERO_INTERNACIONAL = re.compile(r"^\+\d[\d\s().-]{6,18}$")
MAX_CHARS_PENDIENTES = 20000
MAX_CHARS_DETALLE = 1500

REGLAS_TEMAS = [
    "Cada tema describe UNA sola situación, con un nombre concreto: no juntes en un tema cosas distintas (por ejemplo, "
    "idioma y llamadas cortadas van separados). Prohibidos los temas «Otras notas», «Varios» o «General»: si una nota "
    "no encaja, crea un tema propio aunque tenga un solo registro.",
    "El informe lista los teléfonos de cada tema, así que separa los motivos aunque se parezcan: cuenta de Flex cerrada, "
    "en lista de espera, no usa Flex, usa Flex pero no le interesa el servicio, y sin interés sin decir por qué son temas "
    "distintos. Si una nota da varios motivos, va en el motivo más concreto: «no le interesa porque no trabaja con Flex» "
    "es «No usa Flex».",
    '"detalle" son 2 a 4 frases que explican lo que pasó y lo que dijeron los usuarios: motivos, sugerencias, dudas, '
    "oportunidades y qué falta por hacer. Sin nombres ni teléfonos.",
    "Idioma: cuando la primera llamada no avanzó por el idioma, un agente que lo habla vuelve a llamar y deja una "
    "segunda nota en otra columna. Si el registro ya tiene esa segunda nota, clasifícalo por lo que ella informa, nunca "
    "por el idioma. Si todavía no la tiene, ponlo en un tema propio «Pendiente de segunda llamada en inglés» (o el "
    "idioma que sea) y explica que la gestión sigue abierta y qué información falta obtener. Nunca lo presentes como "
    "barrera del idioma, rechazo ni resultado final.",
]
PATRON_BARRERA_IDIOMA = re.compile(
    r"\bbarrera(s?) (?:idiom[aá]tica|ling[uü][ií]stica|(?:del?|con el|por el|de el) idioma)s?", re.IGNORECASE
)
PATRON_CONTACTO = re.compile(r"contest|atendi|respondi", re.IGNORECASE)
PATRON_CIFRA = re.compile(r"\d+(?:[.,]\d+)*")
SECCIONES_CON_CIFRAS = ("resumen", "conclusion_ejecutiva", "respuesta_pregunta", "hallazgos", "calidad_datos", "conclusiones")
SEGUN_NOTAS = "según las notas"
SITUACIONES = "Situaciones puntuales"
SIN_NOTA = "Sin nota escrita en el archivo"
SIN_DEFINIR = "Notas por revisar"
PARTES_CONTACTO = [("sí", "Usuarios que contestaron"), ("no", "Usuarios con los que no hubo contacto"), ("", SIN_DEFINIR)]

INSTRUCCIONES_NOTAS = [
    "Clasifica por tema las notas de un archivo de gestión con usuarios, para un informe de gerencia. Responde en español.",
    "Las notas son lo que anotó quien atendió a cada usuario. Cada línea es: identificador ×cantidad de registros "
    "[datos del registro] nota.",
    'Responde SOLO un objeto JSON con las claves "notas" e "inconsistencias".',
    '"notas": lista de grupos {"titulo", "columna", "valor", "temas"}. Reparte los registros por UNA sola columna, la '
    "que diga si el usuario contestó o en qué quedó, con un grupo por cada valor (nombre de columna y valor exactos); "
    "el primero, los que sí contestaron. Si ninguna columna lo dice, un solo grupo con columna y valor vacíos. Nunca "
    "repartas por agente. No hagas un grupo aparte de situaciones adicionales: números inexistentes, errores de "
    "mensajería y similares son temas dentro del grupo de esos registros.",
    'Cada tema es {"id": "T1", "tema", "detalle", "contesto", "notas": ["N1", "N7"]}, con id único. "contesto" es "sí" '
    'si el usuario llegó a atender (aunque cortara, no le interesara o hablara otro idioma) y "no" si no hubo contacto '
    "(no contestó, buzón, llamada que no conecta, número inválido); nunca mezcles ambos casos en un tema.",
    "Usa los temas que hagan falta y pon TODAS las notas del grupo, cada una en un solo tema; antes de responder revisa "
    "que ningún identificador quede fuera. No cuentes las notas ni escribas cantidades: las calcula la app.",
    *REGLAS_TEMAS,
    "En los que no contestaron distingue lo que dicen las notas: no atendió, buzón de voz, número inexistente, llamada "
    "que no conecta, error de mensajería. No les atribuyas motivos que sus notas no digan.",
    '"inconsistencias": lista de {"tema", "detalle", "notas"} con las notas que contradicen los datos de su registro '
    "(por ejemplo, marcado como no contestó pero la nota cuenta una conversación); vacía si no hay.",
]

def formato_pct(valor):
    return f"{valor:.1f} %".replace(".", ",")


def cuidar_idioma(texto):
    """El idioma es una gestión pendiente, no una barrera: se corrige aunque la IA lo escriba así."""
    def cambiar(m):
        palabra = "diferencias" if m.group(1) else "diferencia"
        return (palabra.capitalize() if m.group(0)[0].isupper() else palabra) + " de idioma"

    return PATRON_BARRERA_IDIOMA.sub(cambiar, texto)


def _nombre_tema(valor):
    nombre = _limpio(valor)[:200]
    return "Pendiente de segunda llamada por idioma" if PATRON_BARRERA_IDIOMA.fullmatch(nombre) else cuidar_idioma(nombre)


def _numeros(texto):
    """Cada cifra como número; «1.234» y «1,234» pueden ser miles o decimales, así que cuentan las dos lecturas."""
    for cifra in PATRON_CIFRA.findall(texto):
        lecturas = set()
        for candidata in (cifra.replace(",", "."), re.sub(r"[.,]", "", cifra)):
            try:
                lecturas.add(round(float(candidata), 1))
            except ValueError:
                pass
        yield lecturas


def cifras_sin_respaldo(analisis, prompt):
    """Frases del análisis con una cifra que no está en los datos que recibió la IA para redactar."""
    datos = prompt[prompt.find("\n## ") :] if "\n## " in prompt else ""
    conocidas = set().union(*_numeros(datos))
    frases = []
    for clave in SECCIONES_CON_CIFRAS:
        valor = analisis.get(clave) or ""
        for texto in valor if isinstance(valor, list) else [valor]:
            for frase in re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡])", texto):
                if any(not lecturas & conocidas for lecturas in _numeros(frase)) and frase not in frases:
                    frases.append(frase)
    return frases


def _limpio(valor):
    texto = " ".join(str(valor if valor is not None else "").split())
    return "" if texto.lower() in ("nan", "none", "nat", "<na>") else texto


def _clave(valor):
    """Clave para comparar valores: TRUE, Sí y si son lo mismo; 1.0 y 1 también."""
    texto = re.sub(r"\.0$", "", _limpio(valor).casefold())
    if texto in ("true", "verdadero", "sí", "si"):
        return "sí"
    if texto in ("false", "falso", "no"):
        return "no"
    return texto


def _es_categoria(col, filas):
    con_dato = filas - col["vacios"]
    unicos = col["unicos"]
    if col["tipo"] not in ("texto", "sí/no") and not (col["tipo"] == "número" and unicos <= 2):
        return False
    if not 1 <= unicos <= MAX_VALORES_CATEGORIA or (unicos == 1 and not col["vacios"]):
        return False
    return unicos <= 3 or unicos * 2 <= con_dato


def _parece_texto_libre(serie, col, filas):
    valores = [v for v in map(_limpio, serie) if v]
    palabras = sum(len(v.split()) for v in valores) / max(len(valores), 1)
    return palabras >= 4 and col["unicos"] > MAX_VALORES_CATEGORIA * 0.5 and col["unicos"] >= 0.3 * len(valores)


def _columnas_nota(df, perfil):
    texto = [i for i, c in enumerate(perfil["detalle"]) if c["tipo"] == "texto"]
    por_nombre = [i for i in texto if PATRON_COLUMNA_NOTAS.search(perfil["detalle"][i]["nombre"])]
    if por_nombre:
        return por_nombre[:MAX_COLUMNAS_NOTA]
    libres = [i for i in texto if _parece_texto_libre(df.iloc[:, i], perfil["detalle"][i], perfil["filas"])]
    return libres[:MAX_COLUMNAS_NOTA]


def _numeros_telefono(df, perfil):
    """(columna, [teléfono de cada fila o ""]), tal como están en el archivo. Se busca por el nombre de la
    columna y, si ninguna lo dice, por valores con formato internacional (+61...)."""
    def valores(i):
        return [re.sub(r"\.0$", "", _limpio(v))[:40] for v in df.iloc[:, i]]

    for i, col in enumerate(perfil["detalle"]):
        if PATRON_COLUMNA_TELEFONO.search(col["nombre"]):
            numeros = [v if len(re.sub(r"\D", "", v)) >= 5 else "" for v in valores(i)]
            if sum(map(bool, numeros)) * 2 >= max(perfil["filas"] - col["vacios"], 1):
                return col["nombre"], numeros
    for i, col in enumerate(perfil["detalle"]):
        numeros = [v if PATRON_NUMERO_INTERNACIONAL.search(v) else "" for v in valores(i)]
        if any(numeros) and sum(map(bool, numeros)) >= 0.8 * (perfil["filas"] - col["vacios"]):
            return col["nombre"], numeros
    return "", [""] * perfil["filas"]


def _valores_categoria(serie):
    """Unifica mayúsculas y TRUE/Sí: se muestra la forma más usada de cada valor."""
    limpios = [_limpio(v)[:60] for v in serie]
    formas = {}
    for valor in limpios:
        formas.setdefault(_clave(valor), Counter())[valor] += 1
    visibles = {clave: usos.most_common(1)[0][0] for clave, usos in formas.items()}
    visibles.update({"": VACIO, "sí": "Sí", "no": "No"})
    return [visibles[_clave(valor)] for valor in limpios]


class IndiceDatos:
    """Categorías y notas de cada tabla, para armar el prompt y luego contar lo que diga la IA."""

    def __init__(self, tablas, perfiles):
        self.tablas = []
        self.grupos = {}
        self.avisos = []
        for tabla, perfil in zip(tablas, perfiles):
            df, detalle, filas = tabla["df"], perfil["detalle"], perfil["filas"]
            cols_nota = _columnas_nota(df, perfil)
            cols_categoria = [
                i for i, c in enumerate(detalle) if i not in cols_nota and _es_categoria(c, filas)
            ][:MAX_CATEGORIAS]
            notas = [""] * filas
            for i in cols_nota:
                prefijo = f"{detalle[i]['nombre']}: " if len(cols_nota) > 1 else ""
                for fila, valor in enumerate(map(_limpio, df.iloc[:, i])):
                    if valor:
                        notas[fila] = " / ".join(p for p in (notas[fila], prefijo + valor) if p)
            vacia = next((c["nombre"] for c in detalle if c["tipo"] == "vacía" and PATRON_CONTACTO.search(c["nombre"])), "")
            if vacia and any(notas):
                self.avisos.append(
                    f"{tabla['nombre']}: la columna «{vacia}» está vacía, así que quién contestó se deduce de las notas."
                )
            columna_telefono, numeros = _numeros_telefono(df, perfil)
            self.tablas.append({
                "nombre": tabla["nombre"],
                "columna_telefono": columna_telefono,
                "numeros": numeros,
                "columnas_nota": [detalle[i]["nombre"] for i in cols_nota],
                "filas": filas,
                "leidas": filas,
                "categorias": {detalle[i]["nombre"]: _valores_categoria(df.iloc[:, i]) for i in cols_categoria},
                "notas": notas,
            })

    @property
    def tiene_notas(self):
        return any(any(t["notas"]) for t in self.tablas)

    @property
    def tiene_categorias(self):
        return any(t["categorias"] for t in self.tablas)

    def prompt_notas(self, pregunta="", contexto="", avisos=None, max_chars=60000):
        """Prompt del primer paso: la IA solo clasifica las notas; todavía no redacta."""
        cabecera = "\n".join([
            *INSTRUCCIONES_NOTAS,
            f"Contexto del usuario: {(contexto or '(ninguno)')[:500]}",
            f"Pregunta del usuario: {(pregunta or '(ninguna)')[:2000]}",
        ])
        return cabecera + "\n\n" + self.bloque_notas(max_chars - len(cabecera) - 200, avisos if avisos is not None else [])

    def bloque_cruces(self, cupo, personas=True):
        """Conteos exactos por pareja de categorías, hasta donde alcance el cupo."""
        lineas = []
        for tabla in self.tablas:
            categorias = [(c, v) for c, v in tabla["categorias"].items() if personas or not PATRON_COLUMNA_PERSONA.search(c)]
            for (a, valores_a), (b, valores_b) in combinations(categorias, 2):
                conteo = Counter(f"{x} × {y}" for x, y in zip(valores_a, valores_b))
                linea = json.dumps({f"{a} × {b}": dict(conteo.most_common(30))}, ensure_ascii=False, separators=(",", ":"))
                if len(linea) + 1 > cupo:
                    return "\n".join(lineas)
                cupo -= len(linea) + 1
                lineas.append(linea)
        return "\n".join(lineas)

    def bloque_notas(self, cupo, avisos):
        """Todas las notas, una línea por nota distinta. Si no entran, se cortan por orden de fila y
        las cuentas se hacen solo sobre las filas leídas."""
        con_notas = [t for t in self.tablas if any(t["notas"])]
        self.grupos = {}
        partes = []
        recortadas = False
        for numero_tabla, tabla in enumerate(self.tablas):
            if tabla not in con_notas:
                continue
            disponible = cupo // len(con_notas) - len(tabla["nombre"]) - 40
            visibles = {c: v for c, v in tabla["categorias"].items() if not PATRON_COLUMNA_PERSONA.search(c)}
            grupos = {}
            for fila, nota in enumerate(tabla["notas"]):
                if not nota:
                    continue
                rasgos = "; ".join(f"{c}: {v[fila]}" for c, v in visibles.items() if v[fila] != VACIO)
                clave = (rasgos, nota.casefold())
                if clave not in grupos:
                    recortadas = recortadas or len(nota) > MAX_CHARS_NOTA
                    texto = f"[{rasgos}] {nota[:MAX_CHARS_NOTA]}" if rasgos else nota[:MAX_CHARS_NOTA]
                    costo = len(texto) + 14  # «N1234 ×1234 » y salto de línea
                    if costo > disponible:
                        tabla["leidas"] = fila
                        avisos.append(
                            f"{tabla['nombre']}: las notas no entraron completas; la IA leyó las de las primeras "
                            f"{fila} filas de {tabla['filas']}."
                        )
                        break
                    disponible -= costo
                    grupos[clave] = {"tabla": numero_tabla, "filas": [], "texto": texto}
                grupos[clave]["filas"].append(fila)
            lineas = [f"## Notas de «{tabla['nombre']}»"]
            for grupo in grupos.values():
                identificador = f"N{len(self.grupos) + 1}"
                self.grupos[identificador] = grupo
                lineas.append(f"{identificador} ×{len(grupo['filas'])} {grupo['texto']}")
            partes.append("\n".join(lineas))
        if recortadas:
            avisos.append(f"Las notas de más de {MAX_CHARS_NOTA} caracteres se recortaron para la IA.")
        return "\n\n".join(partes)

    def _buscar(self, tabla, columna, valor):
        """(nombre, valor visible, filas) de una categoría citada por la IA, o None si no existe."""
        for nombre, valores in tabla["categorias"].items():
            # Un agente no es un indicador ni un resultado: su carga no se confunde con el total.
            if _clave(nombre) != _clave(columna) or PATRON_COLUMNA_PERSONA.search(nombre):
                continue
            buscado = "" if _limpio(valor) == VACIO else _clave(valor)
            for visible in dict.fromkeys(valores):
                if ("" if visible == VACIO else _clave(visible)) == buscado:
                    return nombre, visible, [i for i, v in enumerate(valores) if v == visible]
        return None

    def indicadores(self, respuesta, grupos):
        """Conteos por columna que pidió la IA, con el criterio a la vista. Si no hay ninguno válido,
        salen de los temas de las notas."""
        pedidos = respuesta.get("indicadores")
        indicadores, usados = [], set()
        for pedido in pedidos if isinstance(pedidos, list) else []:
            if not isinstance(pedido, dict) or not _limpio(pedido.get("etiqueta")):
                continue
            for tabla in self.tablas:
                hallado = self._buscar(tabla, pedido.get("columna"), pedido.get("valor"))
                if hallado and hallado[:2] not in usados:
                    usados.add(hallado[:2])
                    indicadores.append({
                        "etiqueta": f"{_limpio(pedido['etiqueta'])[:80]} ({hallado[0]}: {hallado[1]})",
                        "cantidad": len(hallado[2]),
                        "pct": round(len(hallado[2]) * 100 / tabla["filas"], 1),
                    })
                if hallado:
                    break
        if indicadores or not grupos:
            return indicadores[:MAX_INDICADORES]
        total = sum(t["leidas"] for t in self.tablas if any(t["notas"]))
        for grupo in grupos:
            if grupo["criterio"] == SEGUN_NOTAS and grupo["titulo"] != SIN_DEFINIR:
                indicadores.append({
                    "etiqueta": f"{grupo['titulo']} ({SEGUN_NOTAS})",
                    "cantidad": grupo["base"],
                    "pct": round(grupo["base"] * 100 / total, 1),
                })
        # Sin porcentaje: el de la tabla es sobre el grupo y aquí se leería como sobre el total.
        indicadores += [
            {"etiqueta": t["tema"], "cantidad": t["cantidad"], "pct": None}
            for t in grupos[0]["temas"]
            if t["tema"] not in (SITUACIONES, SIN_NOTA)
        ]
        return indicadores[:MAX_INDICADORES]

    def _filas(self, identificadores, numero_tabla):
        filas = set()
        for identificador in map(str, identificadores):
            grupo = self.grupos.get(identificador)
            if grupo and grupo["tabla"] == numero_tabla:
                filas.update(grupo["filas"])
        return filas

    def _tabla_de(self, pedido, temas):
        for tema in temas:
            for identificador in map(str, tema["notas"]):
                if identificador in self.grupos:
                    return self.grupos[identificador]["tabla"]
        for numero, tabla in enumerate(self.tablas):
            if any(tabla["notas"]) and self._buscar(tabla, pedido.get("columna"), pedido.get("valor")):
                return numero
        return None

    def _planes(self, respuesta, extra=None):
        """Grupos del informe, sin huecos: cada tabla se reparte por los valores de una sola columna y
        los temas que la IA dejó en grupos aparte se ofrecen a todos los grupos de la tabla."""
        tablas = {}
        pedidos = respuesta.get("notas")
        for pedido in pedidos if isinstance(pedidos, list) else []:
            if not isinstance(pedido, dict) or not isinstance(pedido.get("temas"), list):
                continue
            crudos = [t for t in pedido["temas"] if isinstance(t, dict) and isinstance(t.get("notas"), list)]
            numero = self._tabla_de(pedido, crudos)
            if numero is None:
                continue
            temas = [
                {
                    "id": _limpio(t.get("id")),
                    "tema": _nombre_tema(t.get("tema")),
                    "detalle": cuidar_idioma(_limpio(t.get("detalle"))[:MAX_CHARS_DETALLE]),
                    "contesto": _clave(t.get("contesto")),
                    "notas": list(t["notas"]),
                }
                for t in crudos
                if not PATRON_TEMA_VAGO.match(_limpio(t.get("tema")))
            ]
            entrada = tablas.setdefault(numero, {"filtrados": [], "sueltos": [], "titulo": ""})
            titulo = _limpio(pedido.get("titulo"))[:200]
            con_columna = bool(_limpio(pedido.get("columna")))
            hallado = self._buscar(self.tablas[numero], pedido["columna"], pedido.get("valor")) if con_columna else None
            filtrados = entrada["filtrados"]
            if hallado and all(p["filtro"][0] == hallado[0] and p["filtro"][1] != hallado[1] for p in filtrados):
                filtrados.append({
                    "tabla": numero,
                    "titulo": titulo or f"Registros con {hallado[0]}: {hallado[1]}",
                    "criterio": f"{hallado[0]}: {hallado[1]}",
                    "filtro": hallado[:2],
                    "base": {f for f in hallado[2] if f < self.tablas[numero]["leidas"]},
                    "temas": temas,
                })
            else:
                entrada["sueltos"] += temas
                if not con_columna:  # con una columna inventada el título hablaría de un filtro que no existe
                    entrada["titulo"] = entrada["titulo"] or titulo

        planes = []
        for numero, entrada in tablas.items():
            tabla, filtrados = self.tablas[numero], entrada["filtrados"]
            if filtrados:
                columna = filtrados[0]["filtro"][0]
                resto = set(range(tabla["leidas"])).difference(*(p["base"] for p in filtrados))
                if resto:
                    valores = {tabla["categorias"][columna][f] for f in resto}
                    valor = valores.pop() if len(valores) == 1 else "otros valores"
                    filtrados.append({
                        "tabla": numero,
                        "titulo": f"Registros con {columna}: {valor}",
                        "criterio": f"{columna}: {valor}",
                        "filtro": (columna, valor),
                        "base": resto,
                        "temas": [],
                    })
                for plan in filtrados:
                    plan["temas"] += [dict(t, notas=list(t["notas"])) for t in entrada["sueltos"]]
                planes += [p for p in filtrados if p["base"]]
            else:
                planes.append({
                    "tabla": numero,
                    "titulo": entrada["titulo"] or "Notas registradas",
                    "criterio": "con nota registrada",
                    "filtro": None,
                    "base": {f for f, nota in enumerate(tabla["notas"][: tabla["leidas"]]) if nota},
                    "temas": entrada["sueltos"],
                })
        planes = [p for p in planes if p["base"]]
        self._sumar_extra(planes, extra)
        return planes

    @staticmethod
    def _sumar_extra(planes, extra):
        """Agrega la segunda pasada de la IA: notas para un tema que ya existe o temas nuevos."""
        temas = extra.get("temas") if isinstance(extra, dict) else None
        for tema in temas if isinstance(temas, list) else []:
            if not isinstance(tema, dict) or not isinstance(tema.get("notas"), list):
                continue
            grupo = _clave(tema.get("grupo"))
            if not grupo.isdecimal() or not 1 <= int(grupo) <= len(planes):
                continue
            plan = planes[int(grupo) - 1]
            identificador, nombre = _limpio(tema.get("id")), _nombre_tema(tema.get("tema"))
            existente = next((t for t in plan["temas"] if identificador and t["id"] == identificador), None)
            if existente:
                existente["notas"] += tema["notas"]
            elif not PATRON_TEMA_VAGO.match(nombre):
                plan["temas"].append({
                    "id": "", "tema": nombre, "notas": tema["notas"], "contesto": _clave(tema.get("contesto")),
                    "detalle": cuidar_idioma(_limpio(tema.get("detalle"))[:MAX_CHARS_DETALLE]),
                })

    def _asignar(self, plan):
        """([(tema, filas)], filas sin tema). Cada registro cuenta una sola vez: gana el primer tema."""
        libres = set(plan["base"])
        asignados = []
        for tema in plan["temas"]:
            filas = self._filas(tema["notas"], plan["tabla"]) & libres
            if filas:
                libres -= filas
                asignados.append((tema, filas))
        return asignados, libres

    def prompt_pendientes(self, respuesta):
        """Prompt para clasificar las notas que la IA dejó fuera; vacío si no falta ninguna."""
        bloques = []
        cupo = MAX_CHARS_PENDIENTES
        for numero, plan in enumerate(self._planes(respuesta), start=1):
            libres = self._asignar(plan)[1]
            lineas = []
            for identificador, grupo in self.grupos.items():
                if grupo["tabla"] == plan["tabla"] and libres.intersection(grupo["filas"]):
                    linea = f"{identificador} ×{len(grupo['filas'])} {grupo['texto']}"
                    if len(linea) > cupo:
                        break
                    cupo -= len(linea)
                    lineas.append(linea)
            if lineas:
                temas = [f"{t['id']}: {t['tema']}. {t['detalle'][:200]}" for t in plan["temas"] if t["id"]]
                bloques.append("\n".join([
                    f"## Grupo {numero}: {plan['titulo']} ({plan['criterio']})",
                    "Temas que ya existen:", *(temas or ["(ninguno)"]),
                    "Notas por clasificar:", *lineas,
                ]))
        if not bloques:
            return ""
        return "\n".join([
            "En un informe para gerencia quedaron notas sin clasificar. Clasifícalas TODAS, en español.",
            'Responde SOLO un objeto JSON {"temas": [{"grupo", "id", "tema", "detalle", "contesto", "notas"}]}. "grupo" es '
            'el número del grupo, "contesto" es "sí" si el usuario llegó a atender o "no" si no hubo contacto, y "notas" la '
            "lista de identificadores (N1, N2...).",
            'Si una nota encaja de verdad en un tema que ya existe, usa su "id". Si no, crea un tema nuevo con "id" vacío.',
            *REGLAS_TEMAS,
            "",
        ]) + "\n" + "\n\n".join(bloques)

    def _explicar_sin_nota(self, plan, filas):
        """Lo que consta de los registros sin nota según las demás columnas, sin inventar un motivo."""
        tabla, filtro = self.tablas[plan["tabla"]], plan["filtro"]
        partes = []
        for columna, valores in tabla["categorias"].items():
            if (filtro and columna == filtro[0]) or PATRON_COLUMNA_PERSONA.search(columna) or len(set(valores)) > 3:
                continue
            conteo = Counter(valores[f] for f in sorted(filas)).most_common()
            partes.append(f"{columna}: " + " y ".join(
                f"{valor} en {n} ({formato_pct(n * 100 / len(filas))})" for valor, n in conteo
            ))
        texto = f"Figuran como {plan['criterio']}, pero" if filtro else "Estos registros"
        texto += " no tienen nota escrita, así que el archivo no permite conocer el motivo."
        return texto + (f" Lo que sí consta en las demás columnas: {'; '.join(partes)}." if partes else "")

    def _citar(self, plan, filas):
        """Último recurso si la IA no clasificó una nota: se muestra textual, nunca como «otras»."""
        notas = self.tablas[plan["tabla"]]["notas"]
        formas, conteo = {}, Counter()
        for fila in sorted(filas):
            clave = notas[fila].casefold()
            formas.setdefault(clave, PATRON_TELEFONO.sub("[número]", notas[fila])[:300])
            conteo[clave] += 1
        citas, largo = [], 0
        for clave, cantidad in conteo.most_common():
            cita = f"«{formas[clave]}»" + (f" ({cantidad})" if cantidad > 1 else "")
            if largo + len(cita) > MAX_CHARS_DETALLE - 100:
                citas.append(f"y {len(conteo) - len(citas)} notas distintas más")
                break
            largo += len(cita) + 2
            citas.append(cita)
        return "Notas textuales: " + "; ".join(citas) + "."

    def _partes(self, plan):
        """[(titulo, criterio, base, asignados, libres)]. Sin una columna que diga quién contestó, el grupo
        se separa por lo que dicen las notas, para que cada porcentaje sea sobre quienes corresponde."""
        asignados, libres = self._asignar(plan)
        if plan["filtro"] or not any(tema["contesto"] in ("sí", "no") for tema, _ in asignados):
            return [(plan["titulo"], plan["criterio"], len(plan["base"]), asignados, libres)]
        partes = []
        for valor, titulo in PARTES_CONTACTO:
            propios = [(t, f) for t, f in asignados if (t["contesto"] if t["contesto"] in ("sí", "no") else "") == valor]
            sueltas = set() if valor else libres
            base = sum(len(filas) for _, filas in propios) + len(sueltas)
            if base:
                partes.append((titulo, SEGUN_NOTAS, base, propios, sueltas))
        return partes

    def _resolver_inconsistencias(self, pedidos):
        halladas = []
        for pedido in pedidos if isinstance(pedidos, list) else []:
            if not isinstance(pedido, dict) or not isinstance(pedido.get("notas"), list) or not _limpio(pedido.get("tema")):
                continue
            citados = {n for n in map(str, pedido["notas"]) if n in self.grupos}
            if citados:
                halladas.append({
                    "tema": _nombre_tema(pedido["tema"]),
                    "detalle": cuidar_idioma(_limpio(pedido.get("detalle"))[:MAX_CHARS_DETALLE]),
                    "cantidad": sum(len(self.grupos[n]["filas"]) for n in citados),
                })
        return halladas

    def resolver(self, respuesta, extra=None):
        """Convierte lo que clasificó la IA (más la segunda pasada, `extra`) en cifras. Los temas de cada
        grupo suman siempre la base: lo que la IA no clasificó se cita y lo que no tiene nota se explica."""
        grupos = []
        for plan in self._planes(respuesta, extra):
            notas, numeros = self.tablas[plan["tabla"]]["notas"], self.tablas[plan["tabla"]]["numeros"]
            for titulo, criterio, total, asignados, libres in self._partes(plan):
                temas = [(t["tema"], t["detalle"], filas) for t, filas in asignados]
                sin_nota = {f for f in libres if not notas[f]}
                if libres - sin_nota:
                    temas.append((SITUACIONES, self._citar(plan, libres - sin_nota), libres - sin_nota))
                temas.sort(key=lambda t: -len(t[2]))
                if sin_nota:
                    temas.append((SIN_NOTA, self._explicar_sin_nota(plan, sin_nota), sin_nota))
                grupos.append({
                    "titulo": titulo,
                    "criterio": criterio,
                    "base": total,
                    "temas": [
                        {
                            "tema": tema,
                            "detalle": detalle,
                            "cantidad": len(filas),
                            "pct": round(len(filas) * 100 / total, 1),
                            "numeros": [numeros[f] for f in sorted(filas) if numeros[f]],
                        }
                        for tema, detalle, filas in temas
                    ],
                })
        alcance = []
        for tabla in self.tablas if grupos else []:
            if tabla["leidas"] < tabla["filas"]:
                alcance.append(
                    f"{tabla['nombre']}: los porcentajes de las notas son sobre las primeras {tabla['leidas']} "
                    f"filas de {tabla['filas']}, las que alcanzó a leer la IA."
                )
        return {
            "notas": grupos,
            "inconsistencias": self._resolver_inconsistencias(respuesta.get("inconsistencias")),
            "alcance_notas": " ".join(alcance),
        }
