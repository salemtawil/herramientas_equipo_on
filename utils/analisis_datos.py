"""Análisis de datos con IA: lectura de archivos, perfil exacto de tablas, prompt y parseo.

El servidor calcula las cifras con pandas y la IA solo las interpreta, así los números
son exactos y el prompt queda chico aunque el CSV sea grande.
"""

import io
import logging
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

from tools.informe_semanal_cs import decodificar_texto, extract_text_from_pdf
from utils.archivos import _leer_csv_desde_bytes
from utils.errores import mensaje_error_publico

logger = logging.getLogger(__name__)

MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_ARCHIVOS = 5
MAX_FILAS_MUESTRA = 30
MAX_PROMPT_CHARS = 60000

EXT_TABLA_TEXTO = {".csv", ".tsv"}
EXT_EXCEL = {".xlsx"}
EXT_TEXTO = {".txt", ".md", ".json", ".log"}
NS_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _texto_docx(contenido):
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as zf:
            xml = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ValueError("no es un .docx válido.") from exc
    raiz = ElementTree.fromstring(xml)
    parrafos = []
    for parrafo in raiz.iter(f"{NS_WORD}p"):
        texto = "".join(t.text or "" for t in parrafo.iter(f"{NS_WORD}t")).strip()
        if texto:
            parrafos.append(texto)
    return "\n".join(parrafos)


def _leer_uno(nombre, extension, contenido, resultado):
    if extension in EXT_TABLA_TEXTO:
        resultado["tablas"].append({"nombre": nombre, "df": _leer_csv_desde_bytes(contenido)})
    elif extension in EXT_EXCEL:
        hojas = pd.read_excel(io.BytesIO(contenido), sheet_name=None)
        for hoja, df in hojas.items():
            if df.empty and not len(df.columns):
                continue
            df.columns = [str(col).strip() for col in df.columns]
            resultado["tablas"].append({"nombre": f"{nombre} · {hoja}", "df": df})
    elif extension == ".docx":
        texto = _texto_docx(contenido)
        if texto:
            resultado["textos"].append({"nombre": nombre, "texto": texto})
        else:
            resultado["avisos"].append(f"{nombre}: el documento no tiene texto.")
    elif extension == ".pdf":
        texto, aviso = extract_text_from_pdf(contenido, nombre)
        if texto:
            resultado["textos"].append({"nombre": nombre, "texto": texto})
        if aviso:
            resultado["avisos"].append(aviso)
    elif extension in EXT_TEXTO:
        resultado["textos"].append({"nombre": nombre, "texto": decodificar_texto(contenido)})
    elif extension == ".doc":
        resultado["avisos"].append(f"{nombre}: formato .doc antiguo; guárdalo como .docx y vuelve a subirlo.")
    else:
        resultado["avisos"].append(f"{nombre}: tipo de archivo no soportado.")


def leer_archivos(files):
    """Lee los archivos subidos y separa tablas (DataFrame) de textos. Nunca falla por un archivo:
    cada problema queda como aviso. Lanza ValueError si no llegó ningún archivo."""
    archivos = [f for f in (files or []) if f and getattr(f, "filename", "")]
    if not archivos:
        raise ValueError("Sube al menos un archivo.")

    resultado = {"tablas": [], "textos": [], "avisos": []}
    total = 0
    for indice, archivo in enumerate(archivos):
        nombre = Path(archivo.filename).name
        if indice >= MAX_ARCHIVOS:
            resultado["avisos"].append(f"{nombre}: se omitió porque el máximo es {MAX_ARCHIVOS} archivos.")
            continue
        contenido = archivo.read()
        total += len(contenido)
        if total > MAX_TOTAL_BYTES:
            resultado["avisos"].append(f"{nombre}: se omitió porque se superó el límite de 4 MB en total.")
            continue
        if not contenido:
            resultado["avisos"].append(f"{nombre}: el archivo está vacío.")
            continue
        try:
            _leer_uno(nombre, Path(nombre).suffix.lower(), contenido, resultado)
        except Exception as exc:
            logger.warning("No se pudo leer %s", nombre, exc_info=True)
            resultado["avisos"].append(mensaje_error_publico(exc, f"{nombre}: no se pudo leer"))
    return resultado
