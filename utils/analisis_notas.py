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
MAX_CHARS_PENDIENTES = 20000
MAX_CHARS_DETALLE = 1500

REGLAS_TEMAS = [
    "Cada tema describe UNA sola situación, con un nombre concreto: no juntes en un tema cosas distintas (por ejemplo, "
    "idioma y llamadas cortadas van separados). Prohibidos los temas «Otras notas», «Varios» o «General»: si una nota "
    "no encaja, crea un tema propio aunque tenga un solo registro.",
    '"detalle" son 2 a 4 frases que explican lo que pasó y lo que dijeron los usuarios: motivos, sugerencias, dudas, '
    "oportunidades y qué falta por hacer. Sin nombres ni teléfonos.",
    "Idioma: cuando la primera llamada no avanzó por el idioma, un agente que lo habla vuelve a llamar y deja una "
    "segunda nota en otra columna. Si el registro ya tiene esa segunda nota, clasifícalo por lo que ella informa, nunca "
    "por el idioma. Si todavía no la tiene, ponlo en un tema propio «Pendiente de segunda llamada en inglés» (o el "
    "idioma que sea) y explica que la gestión sigue abierta y qué información falta obtener. Nunca lo presentes como "
    "barrera del idioma, rechazo ni resultado final.",
]
PATRON_MARCA = re.compile(r"\[\[\s*(\w+)\s*\]\]")


def formato_pct(valor):
    return f"{valor:.1f} %".replace(".", ",")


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
            self.tablas.append({
                "nombre": tabla["nombre"],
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

    def bloque_cruces(self, cupo):
        """Conteos exactos por pareja de categorías, hasta donde alcance el cupo."""
        lineas = []
        for tabla in self.tablas:
            for (a, valores_a), (b, valores_b) in combinations(tabla["categorias"].items(), 2):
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
            if _clave(nombre) != _clave(columna):
                continue
            buscado = "" if _limpio(valor) == VACIO else _clave(valor)
            for visible in dict.fromkeys(valores):
                if ("" if visible == VACIO else _clave(visible)) == buscado:
                    return nombre, visible, [i for i, v in enumerate(valores) if v == visible]
        return None

    def _resolver_indicadores(self, pedidos):
        indicadores = []
        for pedido in pedidos if isinstance(pedidos, list) else []:
            if not isinstance(pedido, dict) or not _limpio(pedido.get("etiqueta")):
                continue
            for tabla in self.tablas:
                hallado = self._buscar(tabla, pedido.get("columna"), pedido.get("valor"))
                if hallado:
                    cantidad = len(hallado[2])
                    indicadores.append({
                        "etiqueta": _limpio(pedido["etiqueta"])[:80],
                        "cantidad": cantidad,
                        "pct": round(cantidad * 100 / tabla["filas"], 1),
                    })
                    break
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
                    "tema": _limpio(t.get("tema"))[:200],
                    "detalle": _limpio(t.get("detalle"))[:MAX_CHARS_DETALLE],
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
                    "temas": [dict(t, propio=True) for t in temas],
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
                    plan["temas"] += [dict(t, notas=list(t["notas"]), propio=False) for t in entrada["sueltos"]]
                planes += [p for p in filtrados if p["base"]]
            else:
                planes.append({
                    "tabla": numero,
                    "titulo": entrada["titulo"] or "Notas registradas",
                    "criterio": "con nota registrada",
                    "filtro": None,
                    "base": {f for f, nota in enumerate(tabla["notas"][: tabla["leidas"]]) if nota},
                    "temas": [dict(t, propio=True) for t in entrada["sueltos"]],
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
            identificador, nombre = _limpio(tema.get("id")), _limpio(tema.get("tema"))[:200]
            existente = next((t for t in plan["temas"] if identificador and t["id"] == identificador), None)
            if existente:
                existente["notas"] += tema["notas"]
            elif not PATRON_TEMA_VAGO.match(nombre):
                plan["temas"].append({
                    "id": "", "tema": nombre, "detalle": _limpio(tema.get("detalle"))[:MAX_CHARS_DETALLE],
                    "notas": tema["notas"], "propio": True,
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
            'Responde SOLO un objeto JSON {"temas": [{"grupo", "id", "tema", "detalle", "notas"}]}. "grupo" es el número '
            'del grupo y "notas" la lista de identificadores (N1, N2...).',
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

    def resolver(self, respuesta, extra=None):
        """Convierte lo que clasificó la IA (más la segunda pasada, `extra`) en cifras. Los temas de cada
        grupo suman siempre la base: lo que la IA no clasificó se cita y lo que no tiene nota se explica."""
        cifras, ajenas, grupos = {}, {}, []
        for plan in self._planes(respuesta, extra):
            notas, total = self.tablas[plan["tabla"]]["notas"], len(plan["base"])
            asignados, libres = self._asignar(plan)

            def fila_tema(tema, detalle, cantidad):
                return {"tema": tema, "detalle": detalle, "cantidad": cantidad, "pct": round(cantidad * 100 / total, 1)}

            temas = []
            for tema, filas in asignados:
                resuelto = fila_tema(tema["tema"], tema["detalle"], len(filas))
                temas.append(resuelto)
                if tema["id"] and tema["propio"]:
                    cifras.setdefault(tema["id"], f"{len(filas)} ({formato_pct(resuelto['pct'])})")
                elif tema["id"]:
                    ajenas.setdefault(tema["id"], []).append((len(filas), resuelto["pct"]))
            sin_nota = {f for f in libres if not notas[f]}
            if libres - sin_nota:
                temas.append(fila_tema("Situaciones puntuales", self._citar(plan, libres - sin_nota), len(libres - sin_nota)))
            temas.sort(key=lambda t: -t["cantidad"])
            if sin_nota:
                temas.append(fila_tema("Sin nota escrita en el archivo", self._explicar_sin_nota(plan, sin_nota), len(sin_nota)))
            grupos.append({"titulo": plan["titulo"], "criterio": plan["criterio"], "base": total, "temas": temas})

        for identificador, partes in ajenas.items():
            # Repartido entre varios grupos no hay un porcentaje único: se cita solo la cantidad.
            cantidad = sum(n for n, _ in partes)
            texto = f"{cantidad} ({formato_pct(partes[0][1])})" if len(partes) == 1 else str(cantidad)
            cifras.setdefault(identificador, texto)
        alcance = []
        for tabla in self.tablas if grupos else []:
            if tabla["leidas"] < tabla["filas"]:
                alcance.append(
                    f"{tabla['nombre']}: los porcentajes de las notas son sobre las primeras {tabla['leidas']} "
                    f"filas de {tabla['filas']}, las que alcanzó a leer la IA."
                )
        return {
            "notas": grupos,
            "indicadores": self._resolver_indicadores(respuesta.get("indicadores")),
            "alcance_notas": " ".join(alcance),
            "cifras": cifras,
        }


def aplicar_cifras(analisis, cifras):
    """Cambia las marcas [[T1]] del texto por la cifra exacta del tema."""
    def cambiar(texto):
        return PATRON_MARCA.sub(lambda m: cifras.get(m.group(1), "varios"), texto)

    return {
        clave: [cambiar(x) for x in valor] if isinstance(valor, list) else cambiar(valor)
        for clave, valor in analisis.items()
    }
