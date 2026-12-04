"""Manual de procedimientos para la auditoría de chats: corte por secciones y selección por chat.

El texto del manual es de uso interno: se guarda en Supabase y solo lo lee el backend.
"""

import os
import re

from utils.auditoria_chats_rubrica import PROCEDIMIENTOS, SECCIONES_GENERALES

VERSION_MANUAL_DEFAULT = "3.0"
TOPE_MANUAL = 30000
DEPARTAMENTOS_AUDITABLES = ("1", "4")  # Customer Service y Finanzas

_RE_ENTRADA_INDICE = re.compile(
    r"(\d+(?:\.\d+)+)\.?\s+(.+?)\s+(\d{1,3})(?=\s+\d+(?:\.\d+)+\.?\s|\s*$)"
)
_RE_CORTE_TITULO = re.compile(r"\s\d{1,3}\s+(?=\d+\.|[A-ZÁÉÍÓÚÑ¿])")
_RE_FIN_BLOQUE = re.compile(r"\s\d\.\s+Departamento\s+de\s|\sRecursos\s+Audiovisuales\b")
MIN_ENTRADAS_INDICE = 3


def version_manual():
    return (os.getenv("AUDITORIA_CHATS_MANUAL_VERSION") or "").strip() or VERSION_MANUAL_DEFAULT


def version_activa(store):
    """Versión que usan los lotes nuevos: la activada en el Panel de auditorías o, si no hay, la de respaldo."""
    try:
        activa = store.version_manual_activa()
    except Exception:
        activa = None
    return activa or version_manual()


def leer_paginas_pdf(origen):
    """Texto de cada página de un PDF (ruta o archivo abierto)."""
    from pypdf import PdfReader

    return [pagina.extract_text() or "" for pagina in PdfReader(origen).pages]


def codigos_faltantes(codigos_manual, referenciados):
    """Códigos que usan las auditorías y que el manual no trae (ni como sección ni con subsecciones)."""
    return [c for c in referenciados if not expandir_codigos([c], codigos_manual)]


def _normalizar(texto):
    return " ".join(str(texto or "").split())


def _entradas_indice(texto):
    entradas = []
    for codigo, titulo, _ in _RE_ENTRADA_INDICE.findall(_normalizar(texto)):
        titulo = _RE_CORTE_TITULO.split(titulo)[0].strip()
        entradas.append((codigo, titulo))
    return entradas


def _paginas_indice(paginas):
    inicio = next((i for i, p in enumerate(paginas) if "ÍNDICE" in str(p).upper()), None)
    if inicio is None:
        return []
    indices = [inicio]
    for i in range(inicio + 1, len(paginas)):
        if len(_entradas_indice(paginas[i])) < MIN_ENTRADAS_INDICE:
            break
        indices.append(i)
    return indices


def cortar_manual(paginas):
    """Divide el texto (una cadena por página) en secciones {codigo, titulo, texto, orden}.

    Los títulos salen del índice; en el cuerpo cada encabezado se busca en orden, después del
    anterior, para no confundirlo con referencias cruzadas. Solo se conservan Customer Service
    y Finanzas.
    """
    indices = _paginas_indice(paginas)
    if not indices:
        raise ValueError("No se encontró el índice del manual.")
    entradas = []
    for i in indices:
        entradas.extend(_entradas_indice(paginas[i]))
    entradas = [(c, t) for c, t in entradas if c.split(".")[0] in DEPARTAMENTOS_AUDITABLES]
    cuerpo = " " + _normalizar(" ".join(str(p) for p in paginas[indices[-1] + 1 :])) + " "

    encontrados, posicion = [], 0
    for codigo, titulo in entradas:
        exige_punto = titulo.endswith(".")
        patron = re.escape(codigo) + r"\.?\s+" + re.escape(titulo.rstrip(".")) + (r"\." if exige_punto else r"\.?")
        coincidencia = re.compile(patron, re.IGNORECASE).search(cuerpo, posicion)
        if not coincidencia:
            continue
        encontrados.append((codigo, titulo.rstrip("."), coincidencia.start(), coincidencia.end()))
        posicion = coincidencia.end()

    secciones = []
    for orden, (codigo, titulo, _, fin_titulo) in enumerate(encontrados):
        fin = encontrados[orden + 1][2] if orden + 1 < len(encontrados) else len(cuerpo)
        corte = _RE_FIN_BLOQUE.search(cuerpo, fin_titulo, fin)
        if corte:
            fin = corte.start()
        secciones.append({"codigo": codigo, "titulo": titulo, "texto": cuerpo[fin_titulo:fin].strip(), "orden": orden})
    return secciones


# Manual en texto (TXT o Markdown): las secciones empiezan en una línea con su número y título,
# por ejemplo «1.1.1 Atención por chat» o «### 1.1.1 Atención por chat».
_RE_TITULO_LINEA = re.compile(r"^\s*(#{1,6}\s*)?(\d+(?:\.\d+)*)\.?\s+([A-ZÁÉÍÓÚÑ¿¡\"«(].{0,118})$")
_RE_DEPARTAMENTO_LINEA = re.compile(r"^\s*(#{1,6}\s*)?\d+\.?\s+(Departamento\s+de\s|Recursos\s+Audiovisuales\b)", re.IGNORECASE)
_RE_INDICE_LINEA = re.compile(r"^\s*(#{1,6}\s*)?[ÍI]NDICE\s*:?\s*$", re.IGNORECASE)
_RE_PAGINA_FINAL = re.compile(r"[\s.·…_-]+\d{1,3}$")
FORMATOS_MANUAL = (".pdf", ".txt", ".md")


def _clave_codigo(codigo):
    return tuple(int(p) for p in codigo.split("."))


def _titulos_en_lineas(lineas):
    """(posición, código, título, es_markdown) de cada línea que parece título de sección."""
    titulos = []
    for i, linea in enumerate(lineas):
        coincidencia = _RE_TITULO_LINEA.match(linea.rstrip())
        # Un capítulo sin punto («## 7 Rúbricas») solo cuenta como título si viene en Markdown.
        if coincidencia and ("." in coincidencia.group(2) or coincidencia.group(1)):
            titulo = _RE_PAGINA_FINAL.sub("", coincidencia.group(3)).strip().rstrip(".").strip()
            titulos.append((i, coincidencia.group(2), titulo, bool(coincidencia.group(1))))
    return titulos


def _inicio_cuerpo(lineas, titulos):
    """Línea donde empieza el cuerpo: después del ÍNDICE, cuando su primera sección vuelve a aparecer."""
    indice = next((i for i, linea in enumerate(lineas) if _RE_INDICE_LINEA.match(linea)), None)
    if indice is None:
        return 0
    despues = [t for t in titulos if t[0] > indice]
    if not despues:
        return 0
    primero = despues[0][1]
    repetido = next((t for t in despues[1:] if t[1] == primero), None)
    return repetido[0] if repetido else 0


def cortar_manual_texto(texto):
    """Divide un manual en TXT o Markdown en secciones {codigo, titulo, texto, orden}.

    Conserva saltos de línea, listas y tablas. Si el archivo trae títulos Markdown (#) con número, solo se
    usan esos, y ahí también cuentan los capítulos sin punto («## 7 Rúbricas»). Los números deben ir en orden: una
    línea del cuerpo que empiece con un número menor que la sección actual no se toma como título. Si el manual
    está dividido por departamentos, solo se conservan Customer Service y Finanzas; si no, se conserva todo.
    """
    lineas = str(texto or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    titulos = _titulos_en_lineas(lineas)
    if any(t[3] for t in titulos):
        titulos = [t for t in titulos if t[3]]
    inicio = _inicio_cuerpo(lineas, titulos)

    aceptados, ultimo = [], ()
    for posicion, codigo, titulo, _ in titulos:
        if posicion < inicio or _clave_codigo(codigo) <= ultimo:
            continue
        aceptados.append((posicion, codigo, titulo))
        ultimo = _clave_codigo(codigo)
    cortes = [i for i, linea in enumerate(lineas) if i >= inicio and _RE_DEPARTAMENTO_LINEA.match(linea)]

    secciones = []
    for n, (posicion, codigo, titulo) in enumerate(aceptados):
        fin = aceptados[n + 1][0] if n + 1 < len(aceptados) else len(lineas)
        fin = min([c for c in cortes if posicion < c < fin] + [fin])
        if cortes and codigo.split(".")[0] not in DEPARTAMENTOS_AUDITABLES:
            continue
        cuerpo = "\n".join(lineas[posicion + 1 : fin]).strip()
        cuerpo = re.sub(r"\n{3,}", "\n\n", cuerpo)
        secciones.append({"codigo": codigo, "titulo": titulo, "texto": cuerpo, "orden": len(secciones)})
    return secciones


def _decodificar(contenido):
    for codificacion in ("utf-8-sig", "cp1252"):
        try:
            return contenido.decode(codificacion)
        except UnicodeDecodeError:
            continue
    return contenido.decode("latin-1")


def secciones_desde_archivo(nombre, contenido):
    """Secciones del manual a partir del archivo subido (PDF, TXT o Markdown) y sus bytes."""
    extension = os.path.splitext(str(nombre or "").lower())[1]
    if extension not in FORMATOS_MANUAL:
        raise ValueError("El manual tiene que ser PDF, TXT o Markdown (.md).")
    if extension == ".pdf":
        import io

        return cortar_manual(leer_paginas_pdf(io.BytesIO(contenido)))
    return cortar_manual_texto(_decodificar(contenido))


def expandir_codigos(codigos, disponibles):
    """Un código padre («1.7») trae también sus subsecciones, en el orden del manual."""
    salida = []
    for codigo in codigos:
        for disponible in disponibles:
            if (disponible == codigo or disponible.startswith(codigo + ".")) and disponible not in salida:
                salida.append(disponible)
    return salida


def codigos_para(clasificacion, disponibles):
    """Códigos agrupados por prioridad: generales, procedimientos y extra (sin repetir)."""
    generales = expandir_codigos(SECCIONES_GENERALES, disponibles)
    procedimientos = []
    for codigo in (clasificacion or {}).get("procedimientos") or []:
        procedimientos.extend(PROCEDIMIENTOS.get(codigo, ("", []))[1])
    procedimientos = [c for c in expandir_codigos(procedimientos, disponibles) if c not in generales]
    extra = [
        c
        for c in expandir_codigos((clasificacion or {}).get("secciones_extra") or [], disponibles)
        if c not in generales and c not in procedimientos
    ]
    return generales, procedimientos, extra


def seleccionar_secciones(clasificacion, secciones, tope=TOPE_MANUAL):
    """Secciones a enviar a la IA dentro del tope: se recortan primero las extra, luego los
    procedimientos desde el final; las generales nunca."""
    por_codigo = {s["codigo"]: s for s in secciones}
    generales, procedimientos, extra = codigos_para(clasificacion, [s["codigo"] for s in secciones])

    def largo(codigos):
        return sum(len(por_codigo[c].get("texto") or "") for c in codigos)

    while extra and largo(generales + procedimientos + extra) > tope:
        extra.pop()
    while procedimientos and largo(generales + procedimientos) > tope:
        procedimientos.pop()
    return [por_codigo[c] for c in generales + procedimientos + extra]
