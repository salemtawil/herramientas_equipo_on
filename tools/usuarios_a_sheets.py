import io
import os
import re
import json
import logging
import unicodedata

import pandas as pd
import requests
from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, url_for

from utils.archivos import _leer_csv_desde_bytes
from utils.archivos import leer_bytes_archivo_csv
from utils.errores import mensaje_error_publico
from utils.estado_temporal import cargar_estado_temporal
from utils.estado_temporal import guardar_estado_temporal
from utils.estado_temporal import limpiar_estados_temporales_expirados
from utils import regiones_timezone
from utils.regiones_timezone import completar_regiones_desconocidas
from utils.turnos import cargar_turnos_fijos

usuarios_a_sheets_bp = Blueprint("usuarios_a_sheets", __name__)
logger = logging.getLogger(__name__)

FORM_KEY_PAYLOAD = "usuarios_a_sheets_payload"
FORM_KEY_SISTEMA = "sistema"
STATE_NAMESPACE = "usuarios_a_sheets"
STATE_TTL_HOURS = 24

# Perfiles en el multiadmin: admin.compi.sh/<sistema>/users/%2B<dígitos>.
# El "+" va codificado como %2B y el teléfono pegado, solo dígitos.
# El segmento de la URL es el nombre visible en minúsculas.
MULTIADMIN_PERFIL_URL = "https://admin.compi.sh/{}/users/%2B{{}}"
SISTEMAS_PERFIL = {
    label.lower(): {"label": label, "base_url": MULTIADMIN_PERFIL_URL.format(label.lower())}
    for label in (
        "Compinche",
        "Paripe",
        "Ready4Drive",
        "Complice",
        "Camarada",
        "Secuaz",
        "Chispita",
        "OffersFlow",
    )
}

SISTEMA_DEFAULT = "compinche"

COLUMNAS_FINALES = [
    "Nombre",
    "Telefono",
    "Referido",
    "Perfil",
    "Region",
    "TZ",
    "Agente",
    "Contesto",
    "SMS",
    "Ticket",
    "Nota",
]

ALIAS_COLUMNAS = {
    "usuario": [
        "usuario",
        "user",
        "username",
        "nombre",
        "name",
        "full name",
        "nombre completo",
        "customer name",
        "client name",
        "nombre del usuario",
        "user name",
    ],
    "telefono": [
        "telefono",
        "teléfono",
        "phone",
        "phone number",
        "telefono principal",
        "teléfono principal",
        "mobile",
        "mobile phone",
        "celular",
        "numero",
        "número",
        "numero de telefono",
        "número de teléfono",
    ],
    "numero_preferencial": [
        "numero preferencial",
        "número preferencial",
        "preferred number",
        "preferred phone",
        "preferred phone number",
        "telefono preferencial",
        "teléfono preferencial",
        "telefono secundario",
        "teléfono secundario",
        "alternate phone",
        "secondary phone",
        "other phone",
    ],
    "region": [
        "region",
        "región",
        "area",
        "área",
        "market",
        "zona",
        "state",
        "estado",
        "country region",
        "region name",
    ],
}

# Palabras clave para reconocer columnas cuyo encabezado no coincide exacto
# con ALIAS_COLUMNAS. Se comparan como prefijo contra cada palabra del
# encabezado, así "Preferred Phone Number" o "Teléfono del cliente" se
# reconocen sin listar cada variante.
PALABRAS_TELEFONO = ("phone", "telefono", "telephone", "tel", "cel", "mobile", "movil", "whatsapp")
PALABRAS_NUMERO = ("number", "numero", "num")
PALABRAS_PREFERENCIAL = ("prefer", "altern", "secund", "secondary", "other", "otro")
PALABRAS_REGION = ("region", "area", "market", "zona", "city", "ciudad", "state")
PALABRAS_USUARIO = ("name", "nombre", "usuario", "user", "customer", "cliente", "client")

# Solo el teléfono es imprescindible: sin preferido o región la fila sigue
# siendo llamable (la TZ queda "Sin asignar").
REQUIRED_MIN = ["telefono"]

# Quién refirió al usuario (columna "Referral" del export: todemo, compinche, JC2...).
ALIAS_REFERIDO = ["referral", "referido", "referred by", "referido por", "referrer", "referente"]
PALABRAS_REFERIDO = ("referral", "referid", "referr", "referent")

REGION_TIMEZONE_MAP = {
    # East / ET
    "new york": "ET",
    "brooklyn": "ET",
    "queens": "ET",
    "bronx": "ET",
    "manhattan": "ET",
    "staten island": "ET",
    "newark": "ET",
    "jersey city": "ET",
    "wilmington": "ET",
    "wilmington, de": "ET",
    "philadelphia": "ET",
    "pittsburgh": "ET",
    "baltimore": "ET",
    "greater washington d.c. area": "ET",
    "washington d.c.": "ET",
    "washington dc": "ET",
    "dc": "ET",
    "miami": "ET",
    "orlando": "ET",
    "tampa": "ET",
    "jacksonville": "ET",
    "atlanta": "ET",
    "charlotte": "ET",
    "raleigh": "ET",
    "detroit": "ET",
    "indianapolis": "ET",
    "columbus": "ET",
    "cleveland": "ET",
    "cincinnati": "ET",
    "louisville": "ET",
    "richmond": "ET",
    "norfolk": "ET",
    "virginia beach": "ET",
    "boston": "ET",
    "hartford": "ET",
    "buffalo": "ET",
    "rochester": "ET",
    "albany": "ET",
    "grand rapids-kalamazoo": "ET",
    "akron": "ET",
    "trenton & freehold township": "ET",
    "trenton and freehold township": "ET",
    "savannah": "ET",
    "new jersey": "ET",
    "myrtle beach": "ET",
    "lakeland-winter haven": "ET",
    "charleston": "ET",
    "yonkers/white plains": "ET",
    "yonkers white plains": "ET",
    "greenville-spartanburg": "ET",
    "altamont": "CT",
    "asheville": "ET",
    "bad axe-croswell": "ET",
    "bath-corning": "ET",
    "bristol-kingsport": "ET",
    "brunswick": "ET",
    "burlington": "ET",
    "dayton": "ET",
    "fayetteville-lumberton": "ET",
    "florence": "ET",
    "fort myers": "ET",
    "gainesville": "ET",
    "glens falls-granville": "ET",
    "greater west palm beach area": "ET",
    "west palm beach": "ET",
    "greensboro": "ET",
    "hamilton": "ET",
    "kentucky": "ET",
    "lima-findlay": "ET",
    "melbourne": "ET",
    "mount pleasant-midland": "ET",
    "pennsylvania": "ET",
    "poughkeepsie-middletown": "ET",
    "providence": "ET",
    "saginaw": "ET",
    "salisbury-seaford": "ET",
    "sterling": "ET",
    "syracuse": "ET",
    "terre haute": "ET",
    "toronto": "ET",
    "utica-rome": "ET",
    "warsaw-kilmarnock": "ET",
    "waterloo/kitchener/cambridge": "ET",
    "waterloo kitchener cambridge": "ET",
    "wilkes-barre/scranton": "ET",
    "wilkes barre scranton": "ET",
    "scranton": "ET",
    "williamsport-montgomery": "ET",
    "white plains": "ET",

    # Central / CT
    "chicago": "CT",
    "houston": "CT",
    "dallas": "CT",
    "dallas-ft. worth": "CT",
    "dallas-fort worth": "CT",
    "fort worth": "CT",
    "austin": "CT",
    "san antonio": "CT",
    "st. louis": "CT",
    "saint louis": "CT",
    "nashville": "CT",
    "memphis": "CT",
    "birmingham": "CT",
    "new orleans": "CT",
    "baton rouge": "CT",
    "omaha": "CT",
    "des moines": "CT",
    "kansas city": "CT",
    "milwaukee": "CT",
    "madison": "CT",
    "minneapolis": "CT",
    "saint paul": "CT",
    "st paul": "CT",
    "little rock": "CT",
    "oklahoma city": "CT",
    "tulsa": "CT",
    "wichita": "CT",
    "waco": "CT",
    "peoria": "CT",
    "champaign-urbana": "CT",
    "churchill": "CT",
    "columbia-jefferson city": "CT",
    "corpus christi": "CT",
    "eau claire": "CT",
    "fargo": "CT",
    "fayetteville-springdale": "CT",
    "fergus falls-alexandria": "CT",
    "lafayette-flora": "CT",
    "lubbock": "CT",
    "nacogdoches": "CT",
    "odessa-midland": "CT",
    "midland": "CT",
    "paris": "CT",
    "pensacola": "CT",
    "prairie du chien": "CT",
    "sioux falls": "CT",
    "st. cloud": "CT",
    "saint cloud": "CT",
    "waterloo-cedar falls": "CT",
    "wausau-weston": "CT",
    # Región de Amazon Flex en Illinois, no Ottawa (Canadá).
    "ottawa": "CT",

    # Mountain / MT
    "denver": "MT",
    "colorado springs": "MT",
    "salt lake city": "MT",
    "albuquerque": "MT",
    "las cruces": "MT",
    "boise": "MT",
    "el paso": "MT",
    "cheyenne": "MT",
    "provo-orem": "MT",
    "utah": "MT",
    "st. george": "MT",
    "new mexico": "MT",
    "grand junction": "MT",
    "idaho falls": "MT",
    "ogden ut": "MT",
    "ogden": "MT",
    "richfield": "MT",
    "calgary": "MT",
    "edmonton": "MT",

    # Arizona / AZ
    "phoenix": "AZ",
    "tucson": "AZ",
    "mesa": "AZ",
    "scottsdale": "AZ",
    "tempe": "AZ",
    "prescott valley": "AZ",

    # Pacific / PT
    "greater seattle area": "PT",
    "seattle": "PT",
    "tacoma": "PT",
    "bellevue": "PT",
    "spokane": "PT",
    "portland": "PT",
    "eugene": "PT",
    "san diego": "PT",
    "los angeles": "PT",
    "orange county": "PT",
    "anaheim": "PT",
    "riverside": "PT",
    "san bernardino": "PT",
    "san francisco": "PT",
    "oakland": "PT",
    "san jose": "PT",
    "sacramento": "PT",
    "fresno": "PT",
    "las vegas": "PT",
    "vancouver": "PT",
    "grants pass-medford": "PT",
    "union gap-yakima": "PT",
    "wenatchee": "PT",
    "kitsap": "PT",
    "bellingham": "PT",
    "kennewick-richland": "PT",
    "palmdale & lancaster": "PT",
    "palmdale and lancaster": "PT",
    "stockton": "PT",
    "temecula-hemet": "PT",

    # Hawaii / HT
    "honolulu hi": "HT",
    "honolulu": "HT",

    # Alaska / AKT
    "anchorage": "AKT",
    "fairbanks": "AKT",
}

STATE_TIMEZONE_MAP = {
    "al": "CT", "ak": "AKT", "az": "AZ", "ar": "CT", "ca": "PT",
    "co": "MT", "ct": "ET", "de": "ET", "fl": "ET", "ga": "ET",
    "hi": "HT", "ia": "CT", "id": "MT", "il": "CT", "in": "ET",
    "ks": "CT", "ky": "ET", "la": "CT", "ma": "ET", "md": "ET",
    "me": "ET", "mi": "ET", "mn": "CT", "mo": "CT", "ms": "CT",
    "mt": "MT", "nc": "ET", "nd": "CT", "ne": "CT", "nh": "ET",
    "nj": "ET", "nm": "MT", "nv": "PT", "ny": "ET", "oh": "ET",
    "ok": "CT", "or": "PT", "pa": "ET", "ri": "ET", "sc": "ET",
    "sd": "CT", "tn": "CT", "tx": "CT", "ut": "MT", "va": "ET",
    "vt": "ET", "wa": "PT", "wi": "CT", "wv": "ET", "wy": "MT",
    "dc": "ET",
}


def leer_csv_generico(archivo):
    if not archivo:
        raise ValueError("No se recibió ningún archivo.")

    contenido = leer_bytes_archivo_csv(archivo)
    # dtype=str evita que pandas convierta teléfonos a float cuando la columna
    # tiene celdas vacías ("+15614679953" -> 15614679953.0 -> "156146799530").
    return _leer_csv_desde_bytes(contenido, dtype=str)


def normalizar_texto(texto):
    texto = str(texto or "").strip()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return texto.lower().strip()


def limpiar_valor(valor):
    if pd.isna(valor):
        return ""
    return str(valor).strip()


def solo_digitos(valor):
    return re.sub(r"\D+", "", limpiar_valor(valor))


def nombre_columna_normalizado(columna):
    columna = normalizar_texto(columna)
    columna = re.sub(r"\s+", " ", columna)
    return columna


def palabras_encabezado(columna):
    return [p for p in re.split(r"[^a-z0-9]+", nombre_columna_normalizado(columna)) if p]


def encabezado_tiene(palabras, claves):
    return any(p.startswith(clave) for p in palabras for clave in claves)


def es_columna_telefono(palabras):
    return encabezado_tiene(palabras, PALABRAS_TELEFONO) or encabezado_tiene(palabras, PALABRAS_NUMERO)


def resolver_columnas(df):
    columnas_originales = list(df.columns)
    columnas_normalizadas = {
        nombre_columna_normalizado(col): col for col in columnas_originales
    }

    resultado = {canonica: None for canonica in ALIAS_COLUMNAS}
    usadas = set()

    # 1) Coincidencia exacta con los alias conocidos.
    for canonica, alias_list in ALIAS_COLUMNAS.items():
        for alias in alias_list:
            col = columnas_normalizadas.get(nombre_columna_normalizado(alias))
            if col is not None and col not in usadas:
                resultado[canonica] = col
                usadas.add(col)
                break

    # 2) Por palabras clave, en un orden que evita que "Preferred Phone
    #    Number" se tome como teléfono principal o "Region name" como nombre.
    reglas = [
        ("numero_preferencial", lambda p: encabezado_tiene(p, PALABRAS_PREFERENCIAL) and es_columna_telefono(p)),
        ("telefono", lambda p: encabezado_tiene(p, PALABRAS_TELEFONO) and not encabezado_tiene(p, PALABRAS_PREFERENCIAL)),
        ("telefono", lambda p: es_columna_telefono(p) and not encabezado_tiene(p, PALABRAS_PREFERENCIAL)),
        ("region", lambda p: encabezado_tiene(p, PALABRAS_REGION)),
        ("usuario", lambda p: encabezado_tiene(p, PALABRAS_USUARIO)),
    ]
    for canonica, coincide in reglas:
        if resultado.get(canonica):
            continue
        for col in columnas_originales:
            if col in usadas:
                continue
            if coincide(palabras_encabezado(col)):
                resultado[canonica] = col
                usadas.add(col)
                break

    # Referido: aparte de ALIAS_COLUMNAS para no cambiar la detección de las demás.
    resultado["referido"] = None
    for alias in ALIAS_REFERIDO:
        col = columnas_normalizadas.get(nombre_columna_normalizado(alias))
        if col is not None and col not in usadas:
            resultado["referido"] = col
            break
    if not resultado["referido"]:
        for col in columnas_originales:
            if col not in usadas and encabezado_tiene(palabras_encabezado(col), PALABRAS_REFERIDO):
                resultado["referido"] = col
                break
    if resultado["referido"]:
        usadas.add(resultado["referido"])

    faltantes = [c for c in REQUIRED_MIN if not resultado.get(c)]
    return resultado, faltantes


def extraer_estado_desde_region(region):
    region_limpia = limpiar_valor(region)
    partes = [p.strip() for p in region_limpia.split(",") if p.strip()]

    if len(partes) >= 2:
        posible_estado = partes[-1].strip().lower()
        posible_estado = re.sub(r"[^a-z]", "", posible_estado)
        if len(posible_estado) == 2 and posible_estado in STATE_TIMEZONE_MAP:
            return posible_estado

    return ""


# Estados con más de una zona horaria: para estos la ciudad manda sobre el
# estado (p. ej. "Pensacola, FL" es CT y "El Paso, TX" es MT).
ESTADOS_CON_VARIAS_TZ = {"ak", "fl", "id", "in", "ks", "ky", "mi", "nd", "ne", "or", "sd", "tn", "tx"}


def normalizar_region(region):
    texto = normalizar_texto(region)
    texto = texto.replace("–", "-").replace("—", "-")
    texto = texto.replace("&", " and ")
    texto = texto.replace("/", " / ")
    return re.sub(r"\s+", " ", texto).strip()


def _construir_regiones_normalizadas():
    regiones = {}
    for clave, tz in REGION_TIMEZONE_MAP.items():
        regiones.setdefault(normalizar_region(clave), tz)
    # Más largas primero: "greater west palm beach area" antes que "west palm beach".
    patrones = [
        (re.compile(r"(?<![a-z0-9])" + re.escape(clave) + r"(?![a-z0-9])"), tz)
        for clave, tz in sorted(regiones.items(), key=lambda item: -len(item[0]))
    ]
    return regiones, patrones


REGIONES_NORMALIZADAS, PATRONES_REGION = _construir_regiones_normalizadas()


def timezone_desde_region(region):
    region_limpia = normalizar_region(region)

    if not region_limpia:
        return "Sin asignar"

    # 1) Región exacta.
    if region_limpia in REGIONES_NORMALIZADAS:
        return REGIONES_NORMALIZADAS[region_limpia]

    # 2) Si trae sigla de estado ("Portland, ME"), el estado manda, salvo en
    #    estados con varias zonas, donde primero se mira la ciudad.
    estado = extraer_estado_desde_region(region_limpia)
    if estado:
        if estado in ESTADOS_CON_VARIAS_TZ:
            ciudad = region_limpia.rsplit(",", 1)[0].strip()
            if ciudad in REGIONES_NORMALIZADAS:
                return REGIONES_NORMALIZADAS[ciudad]
        return STATE_TIMEZONE_MAP[estado]

    # 3) Una región conocida contenida como palabras completas ("Greater
    #    Miami Area" -> miami). Ya no se buscan pedazos sueltos de texto,
    #    que hacían que "LA" coincidiera con "atlanta".
    for patron, tz in PATRONES_REGION:
        if patron.search(region_limpia):
            return tz

    return "Sin asignar"


def resolver_sistema_perfil(sistema):
    sistema_limpio = limpiar_valor(sistema).lower()
    if sistema_limpio in SISTEMAS_PERFIL:
        return sistema_limpio
    return SISTEMA_DEFAULT


def construir_link_perfil(identificador, sistema=SISTEMA_DEFAULT):
    sistema_resuelto = resolver_sistema_perfil(sistema)
    identificador_final = solo_digitos(identificador)

    if not identificador_final:
        return ""

    return SISTEMAS_PERFIL[sistema_resuelto]["base_url"].format(identificador_final)


def telefono_llamable(row):
    telefono = row["telefono_limpio"]
    preferencial = row["preferencial_limpio"]

    if telefono:
        return telefono
    if preferencial:
        return preferencial
    return ""


def construir_clave_duplicado(row):
    principal = row["llamable"]
    if principal:
        return f"tel:{principal}"

    nombre = normalizar_texto(row["Nombre"])
    region = normalizar_texto(row["Region"])
    return f"sin_tel:{nombre}|{region}"


def obtener_agentes_configurados():
    turnos_config = cargar_turnos_fijos()
    agentes = []
    turnos_excluidos = {"Admin", "Otros"}

    for turno, lista_agentes in turnos_config.items():
        if str(turno).strip() in turnos_excluidos:
            continue

        for agente in lista_agentes:
            nombre = str(agente or "").strip()
            if nombre:
                agentes.append(nombre)

    return [""] + sorted(set(agentes), key=lambda x: x.lower())


def extraer_columnas_base(df, nombre_archivo=""):
    columnas_resueltas, faltantes = resolver_columnas(df)

    if faltantes:
        origen = f" «{nombre_archivo}»" if nombre_archivo else ""
        raise ValueError(
            f"No se encontró una columna de teléfono en el CSV{origen}. "
            f"Columnas del archivo: {', '.join(str(c) for c in df.columns)}"
        )

    def columna(canonica):
        col = columnas_resueltas.get(canonica)
        if not col:
            return pd.Series([""] * len(df), index=df.index, dtype=object)
        return df[col].apply(limpiar_valor)

    return pd.DataFrame(
        {
            "Nombre": columna("usuario"),
            "Telefono": columna("telefono"),
            "Preferido": columna("numero_preferencial"),
            "Referido": columna("referido"),
            "Region": columna("region"),
        }
    )


def aplicar_regiones_aprendidas(regiones, tzs, resolver_regiones):
    """Completa las TZ "Sin asignar" con `resolver_regiones` (regiones aprendidas / IA).

    Devuelve (lista de TZ actualizada, cantidad de regiones distintas resueltas).
    """
    tzs = list(tzs)
    desconocidas = sorted({limpiar_valor(r) for r, tz in zip(regiones, tzs) if tz == "Sin asignar" and limpiar_valor(r)})
    if not desconocidas or resolver_regiones is None:
        return tzs, 0
    aprendidas = resolver_regiones(desconocidas) or {}
    tzs = [aprendidas.get(limpiar_valor(r), tz) if tz == "Sin asignar" else tz for r, tz in zip(regiones, tzs)]
    return tzs, len(aprendidas)


def preparar_dataframe_usuarios(df, sistema=SISTEMA_DEFAULT, nombres_archivos=None, resolver_regiones=None):
    """Acepta un DataFrame o una lista de DataFrames (varios CSV) y los unifica.

    `resolver_regiones(regiones) -> {region: tz}` completa las regiones que la lista fija no
    reconoce (regiones aprendidas en Supabase o IA). Sin él solo se usa la lista fija.
    """
    dfs = list(df) if isinstance(df, (list, tuple)) else [df]
    nombres = list(nombres_archivos or [])
    nombres += [""] * (len(dfs) - len(nombres))

    df_salida = pd.concat(
        [extraer_columnas_base(d, nombre) for d, nombre in zip(dfs, nombres)],
        ignore_index=True,
    )
    filas_originales = sum(len(d) for d in dfs)

    df_salida = df_salida[
        ~(
            (df_salida["Nombre"] == "")
            & (df_salida["Telefono"] == "")
            & (df_salida["Preferido"] == "")
            & (df_salida["Region"] == "")
        )
    ].copy()

    df_salida["telefono_limpio"] = df_salida["Telefono"].apply(solo_digitos)
    df_salida["preferencial_limpio"] = df_salida["Preferido"].apply(solo_digitos)
    df_salida["llamable"] = df_salida.apply(telefono_llamable, axis=1)

    filas_utiles = len(df_salida)
    filas_sin_nombre = int((df_salida["Nombre"] == "").sum())
    filas_sin_telefono = int((df_salida["llamable"] == "").sum())

    sistema_resuelto = resolver_sistema_perfil(sistema)
    # El Sheet ya no lleva "Preferido": si falta el teléfono principal se usa el
    # preferido como Telefono, así no se pierde el número.
    df_salida["Telefono"] = df_salida["llamable"]
    df_salida["Perfil"] = df_salida["Telefono"].apply(
        lambda telefono: construir_link_perfil(telefono, sistema=sistema_resuelto)
    )
    df_salida["TZ"], regiones_aprendidas = aplicar_regiones_aprendidas(
        list(df_salida["Region"]),
        df_salida["Region"].apply(timezone_desde_region),
        resolver_regiones,
    )
    df_salida["Agente"] = ""
    df_salida["Contesto"] = False
    df_salida["SMS"] = False
    df_salida["Ticket"] = ""
    df_salida["Nota"] = ""

    regiones_sin_tz = sorted(
        {
            limpiar_valor(region)
            for region, tz in zip(df_salida["Region"], df_salida["TZ"])
            if tz == "Sin asignar" and limpiar_valor(region)
        }
    )

    df_salida["clave_duplicado"] = df_salida.apply(construir_clave_duplicado, axis=1)
    df_dedup = df_salida.drop_duplicates(subset=["clave_duplicado"], keep="first").copy()

    duplicados_eliminados = filas_utiles - len(df_dedup)
    usuarios_unicos_llamables = int(df_dedup["llamable"].ne("").sum())

    df_final = df_dedup[COLUMNAS_FINALES].reset_index(drop=True)

    resumen = {
        "Archivos procesados": int(len(dfs)),
        "Filas originales": int(filas_originales),
        "Filas utiles": int(filas_utiles),
        "Usuarios unicos llamables": int(usuarios_unicos_llamables),
        "Filas sin nombre": int(filas_sin_nombre),
        "Filas sin telefono": int(filas_sin_telefono),
        "Duplicados eliminados": int(duplicados_eliminados),
        "Regiones sin timezone": int(len(regiones_sin_tz)),
        "Columnas finales": int(len(df_final.columns)),
    }
    if resolver_regiones is not None:
        resumen["Regiones aprendidas"] = int(regiones_aprendidas)

    return df_final, resumen, regiones_sin_tz


def respuesta_csv_desde_df(df, nombre_archivo):
    salida = io.StringIO()
    df.to_csv(salida, index=False, encoding="utf-8-sig")
    csv_texto = salida.getvalue()

    return Response(
        csv_texto,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={nombre_archivo}"},
    )


def columnas_de(df):
    """COLUMNAS_FINALES y, al final, las columnas extra que traiga el DataFrame (p. ej. la de NPS)."""
    return COLUMNAS_FINALES + [c for c in df.columns if c not in COLUMNAS_FINALES]


def enviar_a_apps_script(df, nombre_hoja):
    webhook_url = (os.getenv("APPS_SCRIPT_WEBHOOK_URL") or "").strip()
    webhook_token = (os.getenv("APPS_SCRIPT_WEBHOOK_TOKEN") or "").strip()

    if not webhook_url:
        raise RuntimeError("No está configurada la variable APPS_SCRIPT_WEBHOOK_URL.")

    if not webhook_token:
        raise RuntimeError("No está configurada la variable APPS_SCRIPT_WEBHOOK_TOKEN.")

    payload = {
        "sheet_name": nombre_hoja or "Usuarios limpiados",
        "headers": columnas_de(df),  # el df ya viene en ese orden (COLUMNAS_FINALES y luego las extra)
        "rows": df.fillna("").values.tolist(),
        "agent_options": obtener_agentes_configurados(),
        "webhook_token": webhook_token,
    }

    try:
        respuesta = requests.post(webhook_url, json=payload, timeout=(20, 180))
    except requests.exceptions.ReadTimeout:
        raise RuntimeError(
            "La creación de la hoja tardó demasiado en responder. "
            "Es posible que Google Sheets sí se haya creado en tu carpeta. "
            "Revisa Drive y, si necesitas, vuelve a intentarlo."
        ) from None
    except requests.exceptions.RequestException as e:
        # No se registra str(e): incluye la URL del webhook de Apps Script.
        logger.warning("Fallo de conexión con Apps Script (%s)", type(e).__name__)
        raise RuntimeError(
            "No se pudo conectar con Apps Script. Verifica la configuración del webhook e inténtalo de nuevo."
        ) from None

    # No se muestra respuesta.text: ante errores de acceso Google devuelve una
    # página HTML enorme (con IDs del script) que no le sirve al usuario.
    if respuesta.status_code != 200:
        logger.warning("Apps Script respondió con estado %s", respuesta.status_code)
        if respuesta.status_code in (401, 403):
            raise RuntimeError(
                f"Apps Script rechazó el acceso ({respuesta.status_code}). Revisa que la "
                "implementación de la app web tenga «Quién tiene acceso: Cualquier usuario» "
                "y que APPS_SCRIPT_WEBHOOK_URL sea la URL vigente terminada en /exec."
            )
        if respuesta.status_code == 404:
            raise RuntimeError(
                "Apps Script no encontró el webhook (404). Revisa que APPS_SCRIPT_WEBHOOK_URL "
                "apunte a una implementación activa terminada en /exec."
            )
        raise RuntimeError(
            f"Apps Script respondió con estado {respuesta.status_code}. Inténtalo de nuevo en unos minutos."
        )

    try:
        data = respuesta.json()
    except ValueError:
        logger.warning("Apps Script respondió 200 sin JSON válido")
        raise RuntimeError(
            "Apps Script respondió algo que no es JSON (probablemente una página de inicio "
            "de sesión de Google). Revisa que la implementación tenga acceso para «Cualquier usuario»."
        ) from None

    if not data.get("ok"):
        raise RuntimeError(data.get("error") or "No se pudo crear el Google Sheet.")

    return data.get("spreadsheet_url", ""), data.get("spreadsheet_name", "")


def serializar_resultado(df, resumen, regiones_sin_tz, sistema):
    return guardar_estado_temporal(
        {
            "df_json": df.to_json(orient="records", force_ascii=False),
            "resumen": resumen,
            "regiones_sin_tz": regiones_sin_tz,
            "sistema": resolver_sistema_perfil(sistema),
        },
        secret_key=current_app.secret_key,
        salt="usuarios-a-sheets-payload",
        namespace=STATE_NAMESPACE,
        ttl_hours=STATE_TTL_HOURS,
    )


def cargar_desde_payload(payload):
    if not payload:
        return None, None, [], SISTEMA_DEFAULT

    item = cargar_estado_temporal(
        payload,
        secret_key=current_app.secret_key,
        salt="usuarios-a-sheets-payload",
        namespace=STATE_NAMESPACE,
    )

    if not item or "df_json" not in item:
        return None, None, [], SISTEMA_DEFAULT

    df = pd.DataFrame(json.loads(item["df_json"]))
    sistema = resolver_sistema_perfil(item.get("sistema"))
    return df, item["resumen"], item["regiones_sin_tz"], sistema


@usuarios_a_sheets_bp.route("/usuarios-a-sheets", methods=["GET", "POST"])
def usuarios_a_sheets():
    limpiar_estados_temporales_expirados(STATE_NAMESPACE, ttl_hours=STATE_TTL_HOURS)

    mensaje = ""
    advertencia = ""
    tabla_previa = None
    columnas_previa = COLUMNAS_FINALES
    resumen = None
    spreadsheet_url = ""
    spreadsheet_title = ""
    regiones_sin_tz = []
    payload_cache = ""
    sistema_seleccionado = SISTEMA_DEFAULT
    apps_script_configurado = bool((os.getenv("APPS_SCRIPT_WEBHOOK_URL") or "").strip())

    if request.method == "POST":
        accion = (request.form.get("accion") or "").strip()
        sistema_seleccionado = resolver_sistema_perfil(request.form.get(FORM_KEY_SISTEMA))

        try:
            if accion == "analizar_csv":
                archivos = [a for a in request.files.getlist("archivo") if a and a.filename]

                if not archivos:
                    advertencia = "Selecciona al menos un archivo CSV."
                else:
                    dfs = [leer_csv_generico(a) for a in archivos]
                    df_final, resumen, regiones_sin_tz = preparar_dataframe_usuarios(
                        dfs,
                        sistema=sistema_seleccionado,
                        nombres_archivos=[a.filename for a in archivos],
                        resolver_regiones=completar_regiones_desconocidas,
                    )
                    payload_cache = serializar_resultado(
                        df_final,
                        resumen,
                        regiones_sin_tz,
                        sistema=sistema_seleccionado,
                    )
                    tabla_previa = df_final.head(80).to_dict(orient="records")
                    mensaje = (
                        "CSV analizado correctamente."
                        if len(archivos) == 1
                        else f"{len(archivos)} CSV analizados y unificados correctamente."
                    )

            elif accion == "descargar_csv":
                payload_cache = (request.form.get(FORM_KEY_PAYLOAD) or "").strip()
                df_final, resumen, regiones_sin_tz, sistema_seleccionado = cargar_desde_payload(payload_cache)
                if df_final is None:
                    advertencia = "Primero analiza un CSV."
                else:
                    return respuesta_csv_desde_df(df_final, "usuarios_limpiados.csv")

            elif accion == "crear_sheet":
                nombre_hoja = (request.form.get("nombre_hoja") or "").strip()
                payload_cache = (request.form.get(FORM_KEY_PAYLOAD) or "").strip()
                df_final, resumen, regiones_sin_tz, sistema_seleccionado = cargar_desde_payload(payload_cache)

                if df_final is None:
                    advertencia = "Primero analiza un CSV."
                else:
                    spreadsheet_url, spreadsheet_title = enviar_a_apps_script(
                        df_final,
                        nombre_hoja=nombre_hoja or "Usuarios limpiados",
                    )
                    tabla_previa = df_final.head(80).to_dict(orient="records")
                    columnas_previa = columnas_de(df_final)
                    mensaje = "Google Sheet creado correctamente."

            elif accion == "limpiar":
                mensaje = "Se limpió la previsualización actual."

            else:
                payload_cache = (request.form.get(FORM_KEY_PAYLOAD) or "").strip()
                df_final, resumen, regiones_sin_tz, sistema_seleccionado = cargar_desde_payload(payload_cache)
                if df_final is not None:
                    tabla_previa = df_final.head(80).to_dict(orient="records")

        except Exception as e:
            logger.exception("Error procesando usuarios_a_sheets con accion=%s", accion)
            advertencia = mensaje_error_publico(e, "No se pudo procesar el archivo")
            if payload_cache:
                try:
                    df_final, resumen, regiones_sin_tz, sistema_seleccionado = cargar_desde_payload(payload_cache)
                    if df_final is not None:
                        tabla_previa = df_final.head(80).to_dict(orient="records")
                except Exception:
                    pass

    return render_template(
        "usuarios_a_sheets.html",
        mensaje=mensaje,
        advertencia=advertencia,
        tabla_previa=tabla_previa,
        columnas_previa=columnas_previa,
        resumen=resumen,
        spreadsheet_url=spreadsheet_url,
        spreadsheet_title=spreadsheet_title,
        apps_script_configurado=apps_script_configurado,
        regiones_sin_tz=regiones_sin_tz,
        payload_cache=payload_cache,
        sistema_seleccionado=sistema_seleccionado,
        sistemas_perfil=SISTEMAS_PERFIL,
    )


TZ_OPCIONES = list(regiones_timezone.TZ_VALIDAS) + [regiones_timezone.TZ_DESCONOCIDA]


@usuarios_a_sheets_bp.route("/usuarios-a-sheets/regiones", methods=["GET", "POST"])
def regiones_aprendidas():
    """Revisión de las regiones que la app aprendió (IA) o que se corrigieron a mano."""
    filas, error_store, store = [], "", None
    try:
        store = regiones_timezone.obtener_store()
    except regiones_timezone.RegionesError as exc:
        error_store = str(exc)

    if request.method == "POST" and store is not None:
        region = (request.form.get("region") or "").strip()
        tz = (request.form.get("tz") or "").strip()
        if not region or tz not in TZ_OPCIONES:
            flash("Elige una zona horaria válida.", "warning")
        else:
            try:
                if store.actualizar(region, tz, revisada=True):
                    flash(f"Región «{region}» guardada como {tz}.", "success")
                else:
                    flash("Esa región ya no existe.", "warning")
            except regiones_timezone.RegionesError as exc:
                logger.exception("No se pudo guardar la región %s", region)
                flash(mensaje_error_publico(exc, "No se pudo guardar la región"), "warning")
        return redirect(url_for("usuarios_a_sheets.regiones_aprendidas"))

    if store is not None:
        try:
            filas = store.listar()
        except regiones_timezone.RegionesError as exc:
            error_store = str(exc)

    return render_template(
        "usuarios_a_sheets_regiones.html",
        filas=filas,
        pendientes=sum(1 for f in filas if not f.get("revisada")),
        error_store=error_store,
        tz_opciones=TZ_OPCIONES,
    )


def mostrar_vista_previa_externa(df_final, resumen, sistema, mensaje, sistema_etiqueta="", nombre_hoja_sugerido="",
                                 columnas_extra=()):
    """Muestra la vista previa de Usuarios a Sheets con filas armadas por otra herramienta (p. ej. NPS).

    `df_final` debe tener COLUMNAS_FINALES; `columnas_extra` se agregan al final de la hoja (NPS agrega una
    para lo que dijo el usuario en la llamada). Desde ahí el flujo sigue igual: crear el Google Sheet con
    el mismo webhook o descargar el CSV.
    """
    columnas = COLUMNAS_FINALES + [c for c in columnas_extra if c not in COLUMNAS_FINALES]
    df_final = df_final[columnas].reset_index(drop=True)
    return render_template(
        "usuarios_a_sheets.html",
        mensaje=mensaje,
        advertencia="",
        tabla_previa=df_final.head(80).to_dict(orient="records"),
        columnas_previa=columnas,
        resumen=resumen,
        spreadsheet_url="",
        spreadsheet_title="",
        apps_script_configurado=bool((os.getenv("APPS_SCRIPT_WEBHOOK_URL") or "").strip()),
        regiones_sin_tz=[],
        payload_cache=serializar_resultado(df_final, resumen, [], sistema=sistema),
        sistema_seleccionado=resolver_sistema_perfil(sistema),
        sistemas_perfil=SISTEMAS_PERFIL,
        sistema_etiqueta=sistema_etiqueta,
        nombre_hoja_sugerido=nombre_hoja_sugerido,
    )
