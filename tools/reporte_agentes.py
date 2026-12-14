import json
import logging
import math
import pandas as pd
from flask import Blueprint, render_template, request

from utils.archivos import leer_csv_subido
from utils.errores import mensaje_error_publico
from utils.chatwoot_reportes import obtener_dataframe_reporte_chatwoot
from utils.config_ranking import obtener_pesos_turno
from utils.transformaciones import (
    COLUMNAS_VISIBLES,
    TRADUCCIONES,
    convertir_a_numero,
    convertir_worktime_a_segundos,
    limpiar_texto,
    segundos_a_minutos,
    validar_columnas,
)
from utils.turnos import cargar_turnos_fijos, detectar_repetidos, obtener_turno

reporte_agentes_bp = Blueprint("reporte_agentes", __name__)
logger = logging.getLogger(__name__)
MAX_FILAS_VISTA_PREVIA = 500

# Nombres que se muestran en pantalla y en las descargas. Las claves internas
# (usadas en cálculos, ranking y tests) no cambian.
ETIQUETAS_COLUMNAS = {
    "Llamadas": "Llamadas entrantes",
    "Salientes": "Llamadas salientes",
    "Perdidas": "Llamadas perdidas",
    "Mins llamadas": "Minutos entrantes",
    "Mins salientes": "Minutos salientes",
}


def etiqueta_columna(nombre):
    return ETIQUETAS_COLUMNAS.get(nombre, nombre)

TURNOS_EXCLUIDOS_RANKING = [
    "Admin",
    "Otros",
]


def filtrar_agentes_con_horas_reales(df):
    trabajo_por_agente = df.groupby("Agente", dropna=False)["Worktime seconds"].sum()
    agentes_validos = trabajo_por_agente[trabajo_por_agente > 0].index
    return df[df["Agente"].isin(agentes_validos)].copy()


def preparar_dataframe(df, turnos_config):
    df = df.copy()
    df = validar_columnas(df)

    df["First Name"] = df["First Name"].apply(limpiar_texto)
    df["Last Name"] = df["Last Name"].apply(limpiar_texto)
    df["Agente"] = (df["First Name"] + " " + df["Last Name"]).str.strip()

    if "Worktime" not in df.columns:
        raise ValueError("Falta la columna Worktime en el CSV.")

    for col in ["Calls", "Outgoing calls", "Missed calls", "Call seconds", "Outgoing call seconds"]:
        df[col] = convertir_a_numero(df[col])

    df["Worktime seconds"] = convertir_worktime_a_segundos(df["Worktime"])
    df = filtrar_agentes_con_horas_reales(df)
    df["Call minutes"] = df["Call seconds"].apply(segundos_a_minutos)
    df["Outgoing call minutes"] = df["Outgoing call seconds"].apply(segundos_a_minutos)
    df["Turno"] = df["Agente"].apply(lambda nombre: obtener_turno(nombre, turnos_config))

    df_final = df[
        [
            "Turno",
            "First Name",
            "Calls",
            "Outgoing calls",
            "Missed calls",
            "Call minutes",
            "Outgoing call minutes",
            "Agente",
        ]
    ].copy()

    df_final = df_final.rename(columns=TRADUCCIONES)

    columnas_metricas = ["Llamadas", "Salientes", "Perdidas", "Mins llamadas", "Mins salientes"]
    df_final = (
        df_final.groupby(["Agente", "Turno"], dropna=False, as_index=False)
        .agg(
            Nombre=("Nombre", "first"),
            **{columna: (columna, "sum") for columna in columnas_metricas},
        )
    )

    return df_final[["Turno", "Nombre", *columnas_metricas, "Agente"]]


def html_tabla(df):
    if df.empty:
        return None
    return df.head(MAX_FILAS_VISTA_PREVIA).to_dict(orient="records")


def construir_fila_totales(df, columnas, etiqueta="TOTAL"):
    fila_total = {}

    if df is None or df.empty:
        for i, col in enumerate(columnas):
            fila_total[col] = etiqueta if i == 0 else ""
        return fila_total

    for i, col in enumerate(columnas):
        if i == 0:
            fila_total[col] = etiqueta
        elif col in df.columns and pd.api.types.is_numeric_dtype(df[col]):
            total = df[col].fillna(0).sum()
            fila_total[col] = int(total) if float(total).is_integer() else round(total, 2)
        else:
            fila_total[col] = ""

    return fila_total


def construir_resumen_turnos(df_final):
    resumen_turnos = (
        df_final.groupby("Turno", dropna=False)
        .agg(
            Agentes=("Agente", "nunique"),
            Llamadas=("Llamadas", "sum"),
            Salientes=("Salientes", "sum"),
            Perdidas=("Perdidas", "sum"),
            **{
                "Mins llamadas": ("Mins llamadas", "sum"),
                "Mins salientes": ("Mins salientes", "sum"),
            }
        )
        .reset_index()
    )

    orden_turnos = list(cargar_turnos_fijos().keys()) + ["Sin asignar"]
    resumen_turnos["orden_turno"] = resumen_turnos["Turno"].apply(
        lambda x: orden_turnos.index(x) if x in orden_turnos else 999
    )
    resumen_turnos = resumen_turnos.sort_values(by="orden_turno").drop(columns=["orden_turno"])

    return resumen_turnos


def normalizar_serie_0_100(serie):
    serie = serie.fillna(0).astype(float)
    minimo = serie.min()
    maximo = serie.max()

    if maximo == minimo:
        return pd.Series([50.0] * len(serie), index=serie.index)

    return ((serie - minimo) / (maximo - minimo)) * 100


def calcular_score_por_turno(fila):
    pesos = obtener_pesos_turno(fila["Turno"])

    score = (
        fila["score_llamadas"] * pesos["llamadas"]
        + fila["score_salientes"] * pesos["salientes"]
        + fila["score_mins_llamadas"] * pesos["mins_llamadas"]
        + fila["score_mins_salientes"] * pesos["mins_salientes"]
        - fila["score_perdidas"] * pesos["perdidas"]
    )

    return round(score, 2)


def construir_ranking_agentes(df_final):
    columnas_base = [
        "Agente",
        "Turno",
        "Llamadas",
        "Salientes",
        "Perdidas",
        "Mins llamadas",
        "Mins salientes",
    ]

    df_ranking = df_final[columnas_base].copy()
    df_ranking = df_ranking[~df_ranking["Turno"].isin(TURNOS_EXCLUIDOS_RANKING)]

    if df_ranking.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    agrupado = (
        df_ranking.groupby(["Agente", "Turno"], dropna=False)
        .agg(
            Llamadas=("Llamadas", "sum"),
            Salientes=("Salientes", "sum"),
            Perdidas=("Perdidas", "sum"),
            **{
                "Mins llamadas": ("Mins llamadas", "sum"),
                "Mins salientes": ("Mins salientes", "sum"),
            }
        )
        .reset_index()
    )

    agrupado = agrupado[
        ~(
            (agrupado["Llamadas"] == 0)
            & (agrupado["Salientes"] == 0)
            & (agrupado["Perdidas"] == 0)
            & (agrupado["Mins llamadas"] == 0)
            & (agrupado["Mins salientes"] == 0)
        )
    ].copy()

    if agrupado.empty:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    agrupado["score_llamadas"] = normalizar_serie_0_100(agrupado["Llamadas"])
    agrupado["score_salientes"] = normalizar_serie_0_100(agrupado["Salientes"])
    agrupado["score_mins_llamadas"] = normalizar_serie_0_100(agrupado["Mins llamadas"])
    agrupado["score_mins_salientes"] = normalizar_serie_0_100(agrupado["Mins salientes"])
    agrupado["score_perdidas"] = normalizar_serie_0_100(agrupado["Perdidas"])

    agrupado["Score"] = agrupado.apply(calcular_score_por_turno, axis=1)

    columnas_salida = [
        "Agente",
        "Turno",
        "Llamadas",
        "Salientes",
        "Perdidas",
        "Mins llamadas",
        "Mins salientes",
        "Score",
    ]

    ranking = agrupado[columnas_salida].sort_values(
        by=["Score", "Llamadas", "Salientes"],
        ascending=[False, False, False],
    ).reset_index(drop=True)

    top_5_mejores = ranking.head(5).copy()
    top_5_peores = ranking.sort_values(
        by=["Score", "Perdidas"],
        ascending=[True, False],
    ).head(5).copy()

    return ranking, top_5_mejores, top_5_peores


def _valor_exportable(valor):
    """Convierte valores de pandas/numpy a tipos JSON simples."""
    if valor is None:
        return ""
    if hasattr(valor, "item"):
        valor = valor.item()
    if isinstance(valor, float):
        if math.isnan(valor):
            return ""
        return int(valor) if valor.is_integer() else round(valor, 2)
    return valor


def _tabla_exportable(df, columnas, total):
    return {
        "columnas": [etiqueta_columna(c) for c in columnas],
        "filas": [[_valor_exportable(v) for v in fila] for fila in df[columnas].itertuples(index=False)],
        "total": [_valor_exportable(total.get(c, "")) for c in columnas] if total else [],
    }


def construir_datos_exportacion(df_final, resumen, df_resumen_turnos, totales_resumen_turnos, turnos_config):
    """Datos completos (sin el recorte de la vista previa) para descargar el reporte."""
    columnas_resumen = list(df_resumen_turnos.columns)
    columnas_turno = [c for c in COLUMNAS_VISIBLES if c != "Turno"]
    turnos = []
    for turno in list(turnos_config.keys()) + ["Sin asignar"]:
        bloque = df_final[df_final["Turno"] == turno][columnas_turno]
        if bloque.empty:
            continue
        turnos.append({
            "nombre": turno,
            **_tabla_exportable(bloque, columnas_turno, construir_fila_totales(bloque, columnas_turno)),
        })
    return {
        "resumen": [[etiqueta_columna(nombre), _valor_exportable(valor)] for nombre, valor in resumen.items()],
        "resumen_turnos": _tabla_exportable(df_resumen_turnos, columnas_resumen, totales_resumen_turnos),
        "turnos": turnos,
    }


def construir_contexto_reporte(df, turnos_config):
    turnos_config = cargar_turnos_fijos()
    df_final = preparar_dataframe(df, turnos_config)
    lista_agentes = sorted(df_final["Agente"].dropna().unique().tolist())

    resumen = {
        "Agentes": int(df_final["Agente"].nunique()),
        "Llamadas": int(df_final["Llamadas"].sum()),
        "Salientes": int(df_final["Salientes"].sum()),
        "Perdidas": int(df_final["Perdidas"].sum()),
        "Mins llamadas": int(df_final["Mins llamadas"].sum()),
        "Mins salientes": int(df_final["Mins salientes"].sum()),
    }

    df_tabla_general = df_final[COLUMNAS_VISIBLES].copy()
    tabla_general = html_tabla(df_tabla_general)
    totales_tabla_general = construir_fila_totales(df_tabla_general, COLUMNAS_VISIBLES, etiqueta="TOTAL")

    df_resumen_turnos = construir_resumen_turnos(df_final)
    tabla_resumen_turnos = html_tabla(df_resumen_turnos)

    columnas_resumen_turnos = [
        "Turno",
        "Agentes",
        "Llamadas",
        "Salientes",
        "Perdidas",
        "Mins llamadas",
        "Mins salientes",
    ]
    totales_resumen_turnos = construir_fila_totales(
        df_resumen_turnos,
        columnas_resumen_turnos,
        etiqueta="TOTAL",
    )

    df_ranking, df_top_5_mejores, df_top_5_peores = construir_ranking_agentes(df_final)
    ranking_completo = html_tabla(df_ranking)
    ranking_completo_json = json.dumps(ranking_completo or [], ensure_ascii=False)
    top_5_mejores = html_tabla(df_top_5_mejores)
    top_5_peores = html_tabla(df_top_5_peores)

    turnos_ranking_disponibles = []
    if ranking_completo:
        turnos_ranking_disponibles = sorted({fila["Turno"] for fila in ranking_completo if fila.get("Turno")})

    secciones_turnos = []
    for turno in sorted(turnos_config.keys()):
        columnas_turno = [c for c in COLUMNAS_VISIBLES if c != "Turno"]
        bloque = df_final[df_final["Turno"] == turno][columnas_turno].copy()
        if not bloque.empty:
            secciones_turnos.append(
                {
                    "nombre": turno,
                    "filas": html_tabla(bloque),
                    "totales": construir_fila_totales(bloque, columnas_turno, etiqueta="TOTAL"),
                }
            )

    columnas_turno = [c for c in COLUMNAS_VISIBLES if c != "Turno"]
    bloque_sin = df_final[df_final["Turno"] == "Sin asignar"][columnas_turno].copy()
    if not bloque_sin.empty:
        secciones_turnos.append(
            {
                "nombre": "Sin asignar",
                "filas": html_tabla(bloque_sin),
                "totales": construir_fila_totales(bloque_sin, columnas_turno, etiqueta="TOTAL"),
            }
        )

    agentes_configurados = set()
    for agentes in turnos_config.values():
        for agente in agentes:
            agentes_configurados.add(agente)

    agentes_sin_asignar = [ag for ag in lista_agentes if ag not in agentes_configurados]

    datos_exportacion = construir_datos_exportacion(
        df_final, resumen, df_resumen_turnos, totales_resumen_turnos, turnos_config
    )

    return {
        "datos_exportacion": datos_exportacion,
        "resumen": resumen,
        "tabla_general": tabla_general,
        "secciones_turnos": secciones_turnos,
        "tabla_resumen_turnos": tabla_resumen_turnos,
        "turnos_config": turnos_config,
        "agentes_sin_asignar": agentes_sin_asignar,
        "totales_tabla_general": totales_tabla_general,
        "totales_resumen_turnos": totales_resumen_turnos,
        "top_5_mejores": top_5_mejores,
        "top_5_peores": top_5_peores,
        "ranking_completo": ranking_completo,
        "ranking_completo_json": ranking_completo_json,
        "turnos_ranking_disponibles": turnos_ranking_disponibles,
        "filas_tabla_general": len(df_tabla_general),
    }


@reporte_agentes_bp.route("/reporte-agentes", methods=["GET", "POST"])
def reporte_agentes():
    mensaje = ""
    advertencia = ""

    resumen = None
    tabla_general = None
    secciones_turnos = []
    tabla_resumen_turnos = None
    agentes_sin_asignar = []
    turnos_config = cargar_turnos_fijos()

    totales_tabla_general = None
    totales_resumen_turnos = None

    top_5_mejores = None
    top_5_peores = None
    ranking_completo = None
    ranking_completo_json = "[]"
    turnos_ranking_disponibles = []
    metadata_fuente = None
    datos_exportacion = None
    fecha_chatwoot = request.form.get("fecha_chatwoot", "")
    fecha_fin_chatwoot = request.form.get("fecha_fin_chatwoot", "")
    hora_inicio_chatwoot = request.form.get("hora_inicio_chatwoot", "")
    hora_fin_chatwoot = request.form.get("hora_fin_chatwoot", "")
    tipo_rango_chatwoot = request.form.get("tipo_rango_chatwoot", "diario")
    periodo_chatwoot = request.form.get("periodo_chatwoot", "hoy")

    if request.method == "POST":
        repetidos = detectar_repetidos(turnos_config)
        if repetidos:
            advertencia = "Estos agentes están repetidos en la configuración de turnos: " + ", ".join(repetidos)

        try:
            accion = request.form.get("accion", "procesar_csv")

            if accion == "buscar_chatwoot":
                if (
                    tipo_rango_chatwoot == "media_noche"
                    and request.form.get("media_noche_fin_confirmado") != "1"
                ):
                    hora_fin_chatwoot = ""
                df, metadata_fuente = obtener_dataframe_reporte_chatwoot(
                    fecha_chatwoot,
                    hora_inicio_chatwoot,
                    hora_fin_chatwoot,
                    tipo_rango=tipo_rango_chatwoot,
                    fecha_fin_texto=fecha_fin_chatwoot,
                    periodo_fechas=periodo_chatwoot,
                )
                fecha_chatwoot = metadata_fuente["fecha"]
                fecha_fin_chatwoot = metadata_fuente["fecha_fin"]
                tipo_rango_chatwoot = metadata_fuente["tipo_rango"]
                periodo_chatwoot = metadata_fuente["periodo_fechas"]
            else:
                archivo = request.files.get("archivo")
                if not archivo or not archivo.filename:
                    raise ValueError("Selecciona un archivo CSV.")
                df = leer_csv_subido(archivo)

            contexto = construir_contexto_reporte(df, turnos_config)
            resumen = contexto["resumen"]
            tabla_general = contexto["tabla_general"]
            secciones_turnos = contexto["secciones_turnos"]
            tabla_resumen_turnos = contexto["tabla_resumen_turnos"]
            turnos_config = contexto["turnos_config"]
            agentes_sin_asignar = contexto["agentes_sin_asignar"]
            totales_tabla_general = contexto["totales_tabla_general"]
            totales_resumen_turnos = contexto["totales_resumen_turnos"]
            top_5_mejores = contexto["top_5_mejores"]
            top_5_peores = contexto["top_5_peores"]
            ranking_completo = contexto["ranking_completo"]
            ranking_completo_json = contexto["ranking_completo_json"]
            turnos_ranking_disponibles = contexto["turnos_ranking_disponibles"]
            datos_exportacion = contexto["datos_exportacion"]

            if accion == "buscar_chatwoot":
                datos_exportacion["periodo"] = (
                    f"{metadata_fuente['inicio_local']} - {metadata_fuente['fin_local']}"
                )
                datos_exportacion["fuente"] = f"Chatwoot ({metadata_fuente.get('timezone', '')})".replace(" ()", "")
                datos_exportacion["fecha_archivo"] = metadata_fuente.get("fecha_fin") or metadata_fuente.get("fecha") or ""
            else:
                datos_exportacion["periodo"] = ""
                datos_exportacion["fuente"] = f"CSV {archivo.filename}"
                datos_exportacion["fecha_archivo"] = ""

            if accion == "buscar_chatwoot":
                mensaje = (
                    "Stats de Chatwoot cargadas para "
                    f"{metadata_fuente['inicio_local']} - {metadata_fuente['fin_local']}."
                )
            else:
                mensaje = "CSV procesado correctamente."
            if contexto["filas_tabla_general"] > MAX_FILAS_VISTA_PREVIA:
                mensaje += f" Mostrando las primeras {MAX_FILAS_VISTA_PREVIA} filas en la vista previa."

        except Exception as e:
            logger.exception("Error procesando reporte_agentes")
            advertencia = mensaje_error_publico(e, "No se pudo procesar el reporte")

    return render_template(
        "reporte_agentes.html",
        etiquetas_columnas=ETIQUETAS_COLUMNAS,
        mensaje=mensaje,
        advertencia=advertencia,
        resumen=resumen,
        tabla_general=tabla_general,
        columnas_visibles=COLUMNAS_VISIBLES,
        secciones_turnos=secciones_turnos,
        turnos_config=turnos_config,
        agentes_sin_asignar=agentes_sin_asignar,
        tabla_resumen_turnos=tabla_resumen_turnos,
        totales_tabla_general=totales_tabla_general,
        totales_resumen_turnos=totales_resumen_turnos,
        top_5_mejores=top_5_mejores,
        top_5_peores=top_5_peores,
        ranking_completo=ranking_completo,
        ranking_completo_json=ranking_completo_json,
        turnos_ranking_disponibles=turnos_ranking_disponibles,
        metadata_fuente=metadata_fuente,
        datos_exportacion=datos_exportacion,
        fecha_chatwoot=fecha_chatwoot,
        fecha_fin_chatwoot=fecha_fin_chatwoot,
        hora_inicio_chatwoot=hora_inicio_chatwoot,
        hora_fin_chatwoot=hora_fin_chatwoot,
        tipo_rango_chatwoot=tipo_rango_chatwoot,
        periodo_chatwoot=periodo_chatwoot,
    )
