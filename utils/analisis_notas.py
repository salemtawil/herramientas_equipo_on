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

    def _resolver_grupo(self, pedido, cifras):
        temas = [t for t in pedido["temas"] if isinstance(t, dict) and isinstance(t.get("notas"), list)]
        citadas = [self.grupos[n] for t in temas for n in map(str, t["notas"]) if n in self.grupos]
        if not citadas:
            return None
        numero_tabla = citadas[0]["tabla"]
        tabla = self.tablas[numero_tabla]
        titulo = _limpio(pedido.get("titulo"))[:200] or "Notas registradas"
        hallado = None
        if _limpio(pedido.get("columna")):
            hallado = self._buscar(tabla, pedido["columna"], pedido.get("valor"))
            if not hallado:
                titulo = "Notas registradas"  # el título hablaría de un filtro que no se pudo aplicar
        if hallado:
            criterio = f"{hallado[0]}: {hallado[1]}"
            base = {f for f in hallado[2] if f < tabla["leidas"]}
        else:
            criterio = "con nota registrada"
            base = {f for f, nota in enumerate(tabla["notas"][: tabla["leidas"]]) if nota}

        libres = set(base)
        resueltos = []
        for tema in temas:
            filas = set()
            for identificador in map(str, tema["notas"]):
                grupo = self.grupos.get(identificador)
                if grupo and grupo["tabla"] == numero_tabla:
                    filas.update(grupo["filas"])
            filas &= libres
            if not filas:
                continue
            libres -= filas
            pct = round(len(filas) * 100 / len(base), 1)
            cifras.setdefault(_limpio(tema.get("id")), f"{len(filas)} ({formato_pct(pct)})")
            resueltos.append({
                "tema": _limpio(tema.get("tema"))[:200] or "Sin título",
                "detalle": _limpio(tema.get("detalle"))[:1500],
                "cantidad": len(filas),
                "pct": pct,
            })
        if not resueltos:
            return None
        sin_nota = sum(1 for f in libres if not tabla["notas"][f])
        return {
            "titulo": titulo,
            "criterio": criterio,
            "base": len(base),
            "temas": sorted(resueltos, key=lambda t: -t["cantidad"]),
            # En un grupo sin filtro (situaciones sueltas) «el resto» es casi todo el archivo y no informa.
            "otras": len(libres) - sin_nota if _limpio(pedido.get("columna")) else 0,
            "sin_nota": sin_nota,
        }

    def resolver(self, respuesta):
        """Convierte lo que clasificó la IA en cifras. Descarta columnas, valores o notas que no existen."""
        cifras = {}
        pedidos = respuesta.get("notas")
        grupos = [
            self._resolver_grupo(p, cifras)
            for p in (pedidos if isinstance(pedidos, list) else [])
            if isinstance(p, dict) and isinstance(p.get("temas"), list)
        ]
        grupos = [g for g in grupos if g]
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
