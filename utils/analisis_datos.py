"""Análisis de datos con IA: lectura de archivos, perfil exacto de tablas, prompt y parseo.

El servidor calcula las cifras con pandas y la IA solo las interpreta, así los números
son exactos y el prompt queda chico aunque el CSV sea grande.
"""

import io
import logging
import warnings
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


def _a_numero(serie):
    """Convierte a número aceptando coma decimal («4,5») cuando el valor no trae punto."""
    if pd.api.types.is_numeric_dtype(serie):
        return pd.to_numeric(serie, errors="coerce")
    texto = serie.astype(str).str.strip().str.replace(r"\s", "", regex=True)
    sin_punto = ~texto.str.contains(".", regex=False)
    texto = texto.where(~sin_punto, texto.str.replace(",", ".", regex=False))
    return pd.to_numeric(texto, errors="coerce")


def _a_fecha(serie):
    if pd.api.types.is_datetime64_any_dtype(serie):
        return serie
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.to_datetime(serie.astype(str), errors="coerce", dayfirst=True)


def _redondear(valor):
    if valor is None or pd.isna(valor):
        return None
    return round(float(valor), 2)


def _perfil_columna(nombre, serie):
    no_vacios = serie.dropna()
    if serie.dtype == object:
        no_vacios = no_vacios[no_vacios.astype(str).str.strip() != ""]
    total = len(serie)
    vacios = total - len(no_vacios)
    col = {
        "nombre": str(nombre),
        "tipo": "vacía",
        "vacios": int(vacios),
        "vacios_pct": round(vacios * 100 / total, 1) if total else 0.0,
        "unicos": int(no_vacios.astype(str).nunique()),
        "min": None,
        "max": None,
        "promedio": None,
        "mediana": None,
        "suma": None,
        "top": [],
    }
    if no_vacios.empty:
        return col

    col["top"] = [[str(valor), int(cantidad)] for valor, cantidad in no_vacios.astype(str).value_counts().head(5).items()]
    numeros = _a_numero(no_vacios).dropna()
    if len(numeros) >= 0.9 * len(no_vacios):
        col.update(
            tipo="número",
            min=_redondear(numeros.min()),
            max=_redondear(numeros.max()),
            promedio=_redondear(numeros.mean()),
            mediana=_redondear(numeros.median()),
            suma=_redondear(numeros.sum()),
        )
        return col
    fechas = _a_fecha(no_vacios).dropna()
    if len(fechas) >= 0.9 * len(no_vacios):
        col.update(tipo="fecha", min=fechas.min().strftime("%Y-%m-%d"), max=fechas.max().strftime("%Y-%m-%d"))
        return col
    col["tipo"] = "texto"
    return col


def perfilar_tabla(nombre, df):
    """Perfil exacto y serializable a JSON (sin NaN ni tipos numpy) de una tabla."""
    return {
        "nombre": nombre,
        "filas": int(len(df)),
        "columnas": int(len(df.columns)),
        "duplicados": int(df.astype(str).duplicated().sum()) if len(df) else 0,
        "detalle": [_perfil_columna(col, df.iloc[:, i]) for i, col in enumerate(df.columns)],
    }


def muestra_texto(df, max_filas=MAX_FILAS_MUESTRA):
    """Primeras filas como CSV, con celdas recortadas a 200 caracteres."""
    muestra = df.head(max_filas).astype(str).apply(lambda s: s.str.slice(0, 200))
    return muestra.to_csv(index=False)
