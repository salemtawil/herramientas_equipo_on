"""Análisis de datos con IA: lectura de archivos, perfil exacto de tablas, prompt y parseo.

El servidor calcula las cifras con pandas y la IA solo las interpreta, así los números
son exactos y el prompt queda chico aunque el CSV sea grande.
"""

import csv
import io
import json
import logging
import re
import warnings
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

from tools.informe_semanal_cs import decodificar_texto, extract_text_from_pdf
from utils.analisis_notas import (
    PATRON_COLUMNA_PERSONA,
    PATRON_COLUMNA_TELEFONO,
    PATRON_NUMERO_INTERNACIONAL,
    cuidar_idioma,
    formato_pct,
)
from utils.errores import mensaje_error_publico
from utils.ia_chat import IARespuestaError, _parsear_contenido

logger = logging.getLogger(__name__)

MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_ARCHIVOS = 5
MAX_FILAS_MUESTRA = 30
MAX_PROMPT_CHARS = 60000
MUESTRA_TIPO = 200
MAX_DESCOMPRIMIDO_BYTES = 50 * 1024 * 1024
SEPARADORES = ",;\t|"
PATRON_DURACION = re.compile(r"^\d{1,3}:\d{2}(:\d{2})?$")

EXT_TABLA_TEXTO = {".csv", ".tsv"}
EXT_EXCEL = {".xlsx"}
EXT_TEXTO = {".txt", ".md", ".json", ".log"}
SECCIONES = [
    ("resumen", "Resumen"),
    ("conclusion_ejecutiva", "Conclusión ejecutiva"),
    ("respuesta_pregunta", "Respuesta a tu pregunta"),
    ("hallazgos", "Hallazgos clave"),
    ("calidad_datos", "Calidad de los datos"),
    ("conclusiones", "Conclusiones"),
    ("recomendaciones", "Recomendaciones"),
]
SECCIONES_TEXTO = {"resumen", "conclusion_ejecutiva", "respuesta_pregunta"}
NS_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _validar_zip(contenido):
    """Un .docx/.xlsx es un zip: se rechaza si descomprimido supera MAX_DESCOMPRIMIDO_BYTES,
    para que un archivo chico no llene la memoria del servidor."""
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as zf:
            descomprimido = sum(info.file_size for info in zf.infolist())
    except zipfile.BadZipFile as exc:
        raise ValueError("el archivo está dañado o no es del formato esperado.") from exc
    if descomprimido > MAX_DESCOMPRIMIDO_BYTES:
        raise ValueError("el archivo descomprimido es demasiado grande para analizarlo.")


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


def _leer_csv(contenido):
    """Lee un CSV detectando solo separadores reales (, ; tab |). Sin separador es una sola columna:
    el detector genérico de pandas parte «agente» en «ag» y «nt» usando la letra «e»."""
    texto = decodificar_texto(contenido)
    muestra = texto[:20000]
    try:
        separador = csv.Sniffer().sniff(muestra, delimiters=SEPARADORES).delimiter
    except csv.Error:
        primera = muestra.splitlines()[0] if muestra.strip() else ""
        separador = next((s for s in SEPARADORES if s in primera), None)
    if separador is None:
        lineas = [linea for linea in texto.splitlines()]
        while lineas and not lineas[-1].strip():
            lineas.pop()
        if not lineas:
            raise ValueError("El archivo está vacío.")
        return pd.DataFrame({lineas[0].strip(): lineas[1:]})
    # Los teléfonos se leen como texto: como número perderían el «+» y los ceros iniciales.
    inicio = pd.read_csv(io.StringIO(texto), sep=separador, engine="python", dtype=str, nrows=50)
    telefonos = {
        col: str for col in inicio.columns
        if PATRON_COLUMNA_TELEFONO.search(str(col).strip())
        or inicio[col].dropna().str.strip().str.match(PATRON_NUMERO_INTERNACIONAL).any()
    }
    df = pd.read_csv(io.StringIO(texto), sep=separador, engine="python", dtype=telefonos)
    df.columns = [str(col).strip() for col in df.columns]
    return df


def _leer_uno(nombre, extension, contenido, resultado):
    if extension in EXT_TABLA_TEXTO:
        resultado["tablas"].append({"nombre": nombre, "df": _leer_csv(contenido)})
    elif extension in EXT_EXCEL:
        _validar_zip(contenido)
        hojas = pd.read_excel(io.BytesIO(contenido), sheet_name=None)
        for hoja, df in hojas.items():
            if df.empty and not len(df.columns):
                continue
            df.columns = [str(col).strip() for col in df.columns]
            resultado["tablas"].append({"nombre": f"{nombre} · {hoja}", "df": df})
    elif extension == ".docx":
        _validar_zip(contenido)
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
    usados = {}
    for indice, archivo in enumerate(archivos):
        nombre = Path(archivo.filename).name
        usados[nombre] = usados.get(nombre, 0) + 1
        if usados[nombre] > 1:
            nombre = f"{nombre} ({usados[nombre]})"
        if indice >= MAX_ARCHIVOS:
            resultado["avisos"].append(f"{nombre}: se omitió porque el máximo es {MAX_ARCHIVOS} archivos.")
            continue
        contenido = archivo.read()
        if total + len(contenido) > MAX_TOTAL_BYTES:
            resultado["avisos"].append(f"{nombre}: se omitió porque se superó el límite de 4 MB en total.")
            continue
        total += len(contenido)
        if not contenido:
            resultado["avisos"].append(f"{nombre}: el archivo está vacío.")
            continue
        try:
            _leer_uno(nombre, Path(archivo.filename).suffix.lower(), contenido, resultado)
        except Exception as exc:
            logger.warning("No se pudo leer %s", nombre, exc_info=True)
            resultado["avisos"].append(mensaje_error_publico(exc, f"{nombre}: no se pudo leer"))
    return resultado


MILES_COMA = r"^-?\d{1,3}(,\d{3})+$"
MILES_PUNTO = r"^-?\d{1,3}(\.\d{3}){2,}$"


def _a_numero(serie):
    """Convierte a número entendiendo los formatos habituales:
    «4,5» (coma decimal), «1.234,50» y «1,234.50» (el último separador es el decimal),
    «1,234» cuando todos los valores con coma tienen grupos de 3 (miles) y «1.234.567»."""
    if pd.api.types.is_numeric_dtype(serie):
        return pd.to_numeric(serie, errors="coerce")
    texto = serie.astype(str).str.strip().str.replace(r"\s", "", regex=True)
    con_coma = texto.str.contains(",", regex=False)
    con_punto = texto.str.contains(".", regex=False)
    ambos = con_coma & con_punto
    coma_decimal = ambos & (texto.str.rfind(",") > texto.str.rfind("."))
    punto_decimal = ambos & ~coma_decimal
    solo_coma = con_coma & ~con_punto
    coma_es_miles = solo_coma.any() and texto[solo_coma].str.match(MILES_COMA).all()

    resultado = texto.copy()
    resultado = resultado.where(~coma_decimal, texto.str.replace(".", "", regex=False).str.replace(",", ".", regex=False))
    resultado = resultado.where(~punto_decimal, texto.str.replace(",", "", regex=False))
    if coma_es_miles:
        resultado = resultado.where(~solo_coma, texto.str.replace(",", "", regex=False))
    else:
        resultado = resultado.where(~solo_coma, texto.str.replace(",", ".", regex=False))
    miles_punto = con_punto & ~con_coma & texto.str.match(MILES_PUNTO)
    resultado = resultado.where(~miles_punto, texto.str.replace(".", "", regex=False))
    return pd.to_numeric(resultado, errors="coerce")


def _a_fecha(serie):
    if pd.api.types.is_datetime64_any_dtype(serie):
        return serie
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.to_datetime(serie.astype(str), errors="coerce", dayfirst=True)


def _segundos_duracion(serie):
    """«01:00:00» o «7:45» (h:mm) a segundos; None si algún valor no es una duración."""
    texto = serie.astype(str).str.strip()
    if not texto.str.match(PATRON_DURACION).all():
        return None
    texto = texto.where(texto.str.count(":") == 2, texto + ":00")
    partes = texto.str.split(":", expand=True).astype(int)
    return partes[0] * 3600 + partes[1] * 60 + partes[2]


def _formato_duracion(segundos):
    segundos = int(round(float(segundos)))
    return f"{segundos // 3600}:{segundos % 3600 // 60:02d}:{segundos % 60:02d}"


VALORES_SI_NO = {"true", "false", "verdadero", "falso", "sí", "si", "no"}


def texto_normalizado(serie):
    return serie.astype(str).str.strip().str.lower()


def _redondear(valor):
    if valor is None or pd.isna(valor):
        return None
    return round(float(valor), 2)


def _perfil_columna(nombre, serie):
    no_vacios = serie.dropna()
    if serie.dtype == object or pd.api.types.is_string_dtype(serie):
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

    col["top"] = [[str(valor)[:80], int(cantidad)] for valor, cantidad in no_vacios.astype(str).value_counts().head(5).items()]
    if pd.api.types.is_bool_dtype(no_vacios) or set(texto_normalizado(no_vacios)) <= VALORES_SI_NO:
        col["tipo"] = "sí/no"
        return col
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
    texto = no_vacios.astype(str).str.strip()
    if texto.head(MUESTRA_TIPO).str.match(PATRON_DURACION).mean() >= 0.9:
        segundos = _segundos_duracion(no_vacios[texto.str.match(PATRON_DURACION)])
        if segundos is not None and len(segundos) >= 0.9 * len(no_vacios):
            col.update(
                tipo="duración",
                min=_formato_duracion(segundos.min()),
                max=_formato_duracion(segundos.max()),
                promedio=_formato_duracion(segundos.mean()),
                mediana=_formato_duracion(segundos.median()),
                suma=_formato_duracion(segundos.sum()),
            )
            return col
    # Convertir fechas es lento en columnas de texto largas: primero se prueba una muestra.
    muestra_fechas = _a_fecha(no_vacios.head(MUESTRA_TIPO)).dropna()
    if len(muestra_fechas) >= 0.9 * min(len(no_vacios), MUESTRA_TIPO):
        fechas = muestra_fechas if len(no_vacios) <= MUESTRA_TIPO else _a_fecha(no_vacios).dropna()
    else:
        fechas = muestra_fechas.iloc[:0]
    if len(fechas) and len(fechas) >= 0.9 * len(no_vacios):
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
    muestra = df.dropna(axis=1, how="all").head(max_filas).astype(str).apply(lambda s: s.str.slice(0, 200))
    return muestra.to_csv(index=False)


def _recortar(texto, limite):
    if len(texto) <= limite:
        return texto
    return texto[: max(limite - 40, 0)] + "\n[Texto truncado por límite operativo]"


def _perfil_para_prompt(perfil, cupo, avisos):
    """Perfil compacto (sin sangría, top 3) y sin las columnas vacías. Si aun así no entra en el cupo, las últimas columnas
    van solo con su nombre y se avisa."""
    detalle = [dict(c, top=c["top"][:3]) for c in perfil["detalle"] if c["tipo"] != "vacía"]
    compacto = dict(perfil, columnas=len(detalle), detalle=detalle)
    texto = json.dumps(compacto, ensure_ascii=False)
    if len(texto) <= cupo:
        return texto
    detalle = []
    for col in compacto["detalle"]:
        prueba = json.dumps(dict(compacto, detalle=detalle + [col]), ensure_ascii=False)
        if len(prueba) + 40 * (len(compacto["detalle"]) - len(detalle)) > cupo:
            break
        detalle.append(col)
    resto = [c["nombre"] for c in compacto["detalle"][len(detalle):]]
    avisos.append(
        f"{perfil['nombre']}: el perfil se recortó para la IA; {len(resto)} columnas van solo con su nombre."
    )
    return json.dumps(dict(compacto, detalle=detalle, columnas_solo_nombre=resto), ensure_ascii=False)[:cupo]


INSTRUCCIONES_TONO = [
    "El informe lo lee una gerencia exigente: cada afirmación lleva su cifra y explica qué significa y qué implica.",
    "Cuida el tono con el equipo. Los agentes sí hacen la gestión: si un usuario no contesta, corta o no responde, "
    "descríbelo como baja receptividad o disponibilidad de los usuarios, nunca como baja efectividad, bajo desempeño "
    "o falla de los agentes. No señales ni califiques a agentes por su nombre; si comparas, hazlo de forma neutral. "
    "Orienta las recomendaciones al proceso (horarios, canales, mensajes, datos), no a corregir personas.",
]
INSTRUCCIONES_INDICADORES = (
    '"indicadores": lista de 3 a 5 objetos {"etiqueta", "columna", "valor"} con los conteos más útiles para gerencia, '
    "por ejemplo cuántos contestaron. Usa el nombre exacto de una columna y uno de sus valores; la app calcula la cifra. "
    "La etiqueta describe solo ese valor, nunca el total. No uses columnas de agentes; si ninguna sirve, lista vacía."
)
INSTRUCCIONES_RESULTADO = [
    "Los resultados de las notas ya están clasificados y contados: son la parte más importante del informe. Usa "
    "exactamente esas cantidades y porcentajes, y di sobre qué grupo es cada porcentaje. No sumes temas, no calcules "
    "cifras nuevas ni des un total distinto del de su tema.",
    "No atribuyas motivos (falta de interés, cuenta cerrada) a los usuarios con los que no hubo contacto. Si hay casos "
    "pendientes por idioma, preséntalos como una segunda llamada por hacer, nunca como barrera ni rechazo.",
    "Si hay inconsistencias entre las notas y las casillas, explícalas en calidad_datos.",
]


def _resultado_para_prompt(resultado):
    grupos = [
        {
            "grupo": g["titulo"],
            "registros": g["base"],
            "criterio": g["criterio"],
            "temas": [
                {"tema": t["tema"], "registros": t["cantidad"], "porcentaje": formato_pct(t["pct"]), "detalle": t["detalle"][:600]}
                for t in g["temas"]
            ],
        }
        for g in resultado["notas"]
    ]
    datos = {"grupos": grupos, "inconsistencias": resultado["inconsistencias"]}
    return json.dumps(datos, ensure_ascii=False) + (f"\n{resultado['alcance_notas']}" if resultado["alcance_notas"] else "")


def sin_valores(perfil, tabla, personas):
    """Sin los valores frecuentes de las notas: una frase repetida («No contestó») no es el total de su tema.
    De los teléfonos tampoco van valores ni sumas: no dicen nada y son datos personales."""
    def limpiar(col):
        if col["nombre"] == tabla["columna_telefono"]:
            return dict(col, top=[], min=None, max=None, promedio=None, mediana=None, suma=None)
        if col["nombre"] in tabla["columnas_nota"] or (not personas and PATRON_COLUMNA_PERSONA.search(col["nombre"])):
            return dict(col, top=[])
        return col

    return dict(perfil, detalle=[limpiar(c) for c in perfil["detalle"]])


def construir_prompt(perfiles, muestras, textos, pregunta="", contexto="", avisos=None, indice=None, resultado=None):
    """Prompt para la IA, nunca más largo que MAX_PROMPT_CHARS. Los perfiles (cifras exactas) tienen
    prioridad hasta el 70 % del tope; con lo que queda van los cruces (de `indice`, un
    IndiceDatos), las notas ya contadas (`resultado`, de IndiceDatos.resolver), las muestras y los textos.
    Cada recorte se agrega a `avisos` para mostrarlo en la página."""
    avisos = avisos if avisos is not None else []
    con_notas = bool(indice and indice.tiene_notas)
    con_categorias = bool(indice and indice.tiene_categorias)
    # La carga de cada agente no aporta a un informe de gestión con usuarios, salvo que se pregunte por ella.
    personas = not con_notas or bool(PATRON_COLUMNA_PERSONA.search(pregunta or ""))
    extras = ["indicadores"] * con_categorias
    claves = ", ".join(f'"{clave}"' for clave in [c for c, _ in SECCIONES] + extras)
    cabecera = [
        "Analiza los datos que subió el usuario y responde en español.",
        f"Responde SOLO un objeto JSON con las claves {claves}.",
        '"resumen", "conclusion_ejecutiva" y "respuesta_pregunta" son textos; las demás son listas de textos.',
        '"conclusion_ejecutiva" son 6 a 9 frases para gerencia, sin tecnicismos: qué se hizo, las cifras clave, '
        "qué las explica, qué oportunidades hay y qué conviene decidir.",
        "Cada elemento de hallazgos (5 a 8), conclusiones (3 a 5) y recomendaciones (4 a 6) empieza con un titular "
        "breve y dos puntos, seguido de 2 o 3 frases desarrolladas: el dato, su explicación y su implicación.",
        "Cada recomendación dice la acción concreta, a qué grupo de usuarios o proceso apunta y qué se espera lograr.",
        *INSTRUCCIONES_TONO,
        "No inventes cifras: usa las del perfil calculado, que son exactas, y cita los números.",
        "En hallazgos busca patrones, comparaciones, extremos y tendencias.",
        "En calidad_datos señala duplicados, valores raros, inconsistencias y vacíos relevantes. No menciones "
        "columnas totalmente vacías.",
        '"respuesta_pregunta" va vacía si no hay pregunta.',
    ]
    if con_categorias:
        cabecera.append(INSTRUCCIONES_INDICADORES)
    if resultado:
        cabecera.extend(INSTRUCCIONES_RESULTADO)
    if contexto:
        cabecera.append(f"Contexto del usuario: {contexto[:500]}")
    cabecera.append(f"Pregunta del usuario: {(pregunta or '(ninguna)')[:2000]}")
    partes = ["\n".join(cabecera)]
    if con_notas:
        perfiles = [sin_valores(p, t, personas) for p, t in zip(perfiles, indice.tablas)]
    if perfiles:
        cupo_perfil = int(MAX_PROMPT_CHARS * 0.7) // len(perfiles)
        bloques = [_perfil_para_prompt(perfil, cupo_perfil, avisos) for perfil in perfiles]
        partes.append("## Perfil calculado de cada tabla (JSON)\n" + "\n".join(bloques))
    if con_categorias:
        cruces = indice.bloque_cruces(int(MAX_PROMPT_CHARS * 0.1), personas)
        if cruces:
            partes.append("## Cruces exactos entre columnas (cantidad de registros)\n" + cruces)
    if resultado:
        partes.insert(1, "## Resultados de las notas (JSON, cifras exactas)\n" + _resultado_para_prompt(resultado))
    base = "\n\n".join(partes)

    disponible = max(MAX_PROMPT_CHARS - len(base) - 200, 0)
    bloques_muestra = [f"## Muestra de «{nombre}»\n{texto}" for nombre, texto in muestras.items()]
    bloques_texto = [f"## Documento «{t['nombre']}»\n{t['texto']}" for t in textos]
    total_muestras = len("\n\n".join(bloques_muestra))
    total_textos = len("\n\n".join(bloques_texto))

    cupo_muestras = min(total_muestras, disponible // 2) if bloques_texto else disponible
    muestras_txt = _recortar("\n\n".join(bloques_muestra), cupo_muestras) if bloques_muestra else ""
    textos_txt = _recortar("\n\n".join(bloques_texto), disponible - len(muestras_txt)) if bloques_texto else ""
    if bloques_muestra and len(muestras_txt) < total_muestras:
        avisos.append("Las filas de muestra se recortaron para la IA; el perfil sigue completo.")
    if bloques_texto and len(textos_txt) < total_textos:
        avisos.append("El texto de los documentos se recortó para la IA por su largo.")

    prompt = "\n\n".join(p for p in (base, muestras_txt, textos_txt) if p)
    return prompt[:MAX_PROMPT_CHARS]


def _frase(valor):
    """La IA a veces devuelve {"titulo": ..., "detalle": ...} en vez de un texto."""
    if isinstance(valor, dict):
        return ": ".join(str(v).strip() for v in valor.values() if isinstance(v, (str, int, float)) and str(v).strip())
    return cuidar_idioma(str(valor).strip())


def parsear_analisis(texto):
    """Normaliza la respuesta de la IA (dict ya parseado o texto) a las secciones de SECCIONES;
    si el texto no es JSON, {"texto_libre": texto}."""
    if isinstance(texto, dict):
        data = texto
    else:
        try:
            data = _parsear_contenido(texto)
        except IARespuestaError:
            return {"texto_libre": str(texto or "").strip()}
    analisis = {}
    for clave, _ in SECCIONES:
        valor = data.get(clave)
        if clave in SECCIONES_TEXTO:
            texto_seccion = "\n".join(map(str, valor)) if isinstance(valor, list) else str(valor or "").strip()
            analisis[clave] = cuidar_idioma(texto_seccion)
        elif isinstance(valor, list):
            analisis[clave] = [x for x in map(_frase, valor) if x]
        else:
            analisis[clave] = [str(valor).strip()] if valor else []
    return analisis


def _celda_md(valor):
    return "" if valor is None else str(valor).replace("|", "\\|")


def texto_indicador(indicador):
    pct = indicador.get("pct")
    return f"{indicador['cantidad']}" + (f" ({formato_pct(pct)})" if pct is not None else "")


def _notas_md(analisis):
    lineas = []
    if analisis.get("indicadores"):
        lineas += ["## Indicadores clave", ""]
        lineas += [f"- {i['etiqueta']}: {texto_indicador(i)}" for i in analisis["indicadores"]]
        lineas.append("")
    if analisis.get("notas"):
        lineas += ["## Principales hallazgos de las notas", ""]
        for grupo in analisis["notas"]:
            lineas += [f"### {grupo['titulo']}", "", f"Base: {grupo['base']} registros ({grupo['criterio']})", ""]
            for tema in grupo["temas"]:
                lineas.append(f"- **{tema['tema']}**: {tema['cantidad']} ({formato_pct(tema['pct'])}). {tema['detalle']}".rstrip())
            lineas.append("")
        if analisis.get("alcance_notas"):
            lineas += [analisis["alcance_notas"], ""]
    return lineas


def analisis_a_markdown(analisis, perfiles):
    lineas = ["# Análisis de datos", ""]
    if analisis and analisis.get("texto_libre"):
        lineas += [analisis["texto_libre"], ""]
    elif analisis:
        for clave, titulo in SECCIONES:
            if clave == "hallazgos":
                lineas += _notas_md(analisis)
            valor = analisis.get(clave)
            if not valor:
                continue
            lineas += [f"## {titulo}", ""]
            lineas += [valor] if isinstance(valor, str) else [f"- {x}" for x in valor]
            lineas.append("")
    if perfiles:
        lineas += ["## Perfil de los datos", ""]
        for perfil in perfiles:
            lineas += [
                f"### {perfil['nombre']}",
                "",
                f"{perfil['filas']} filas · {perfil['columnas']} columnas · {perfil['duplicados']} filas duplicadas",
                "",
                "| Columna | Tipo | Vacíos | Mín | Máx | Promedio |",
                "|---|---|---|---|---|---|",
            ]
            for col in perfil["detalle"]:
                lineas.append(
                    f"| {_celda_md(col['nombre'])} | {col['tipo']} | {col['vacios']} ({col['vacios_pct']}%) "
                    f"| {_celda_md(col['min'])} | {_celda_md(col['max'])} | {_celda_md(col['promedio'])} |"
                )
            lineas.append("")
    return "\n".join(lineas).strip() + "\n"
