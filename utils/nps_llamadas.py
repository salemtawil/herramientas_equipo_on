"""Resultado de las llamadas a detractores: lee el CSV de la hoja de llamadas y lo cruza por teléfono.

La hoja es la que crea «Crear lista en Google Sheets» (Usuarios a Sheets), con las columnas Telefono,
Agente, Contesto, SMS, Nota y COLUMNA_COMENTARIOS (lo que dijo el usuario en la llamada). Se descarga desde Google Sheets con Archivo → Descargar → CSV.
"""

import csv
import io
import re
import unicodedata
from datetime import date, timedelta

MAX_BYTES = 2 * 1024 * 1024
MAX_FILAS = 5000
# Orden del seguimiento: una importación solo hace avanzar un caso, nunca lo devuelve atrás.
RANGO_ESTADO = {"pendiente": 0, "no_contesto": 1, "contactado": 2, "resuelto": 3}
VERDADERO = {"true", "verdadero", "si", "sí", "x", "1", "yes", "y", "✓", "✔"}
# «NPS 1/10 · Paripe · 03/11: comentario» (la Nota que escribe «Crear lista en Google Sheets»).
NOTA_NPS = re.compile(r"NPS\s+\d+(?:[.,]\d+)?/10\s*·\s*(?P<sistema>[^·]+?)\s*·\s*(?P<fecha>\d{1,2}/\d{1,2})")


# Columna de la hoja donde el agente escribe lo que dijo el usuario. Al leer el CSV también se acepta
# cualquier columna que empiece por «Respuesta» o «Comentario» (hojas armadas a mano).
COLUMNA_COMENTARIOS = "Comentarios y recomendaciones del usuario"
PREFIJOS_COMENTARIOS = ("respuesta", "comentario")
# Notas que pone la importación cuando la hoja no traía texto: se pueden reemplazar por lo que dijo el usuario.
NOTAS_GENERICAS = {"", "Contestó la llamada.", "No contestó.", "No contestó. (se envió SMS)"}

# Si la hoja no trae fechas en la Nota, se buscan los detractores de este número de días hacia atrás.
DIAS_SIN_FECHAS = 120


class LlamadasError(ValueError):
    pass


def _clave(texto):
    descompuesto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in descompuesto if c.isalnum() and not unicodedata.combining(c)).casefold()


def telefono_clave(telefono):
    """Últimos 10 dígitos: «+1 (303) 356-2743» y «13033562743» son el mismo número."""
    digitos = re.sub(r"\D", "", str(telefono or ""))
    return digitos[-10:] if len(digitos) >= 7 else ""


def _si(valor):
    return _clave(valor) in {_clave(v) for v in VERDADERO}


def leer_csv(contenido):
    """Filas de la hoja de llamadas. Lanza LlamadasError con un mensaje legible si el archivo no sirve."""
    if not contenido:
        raise LlamadasError("Elige el archivo CSV de la hoja de llamadas.")
    if len(contenido) > MAX_BYTES:
        raise LlamadasError("El archivo pesa más de 2 MB. Descarga solo la hoja de llamadas como CSV.")
    try:
        texto = contenido.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = contenido.decode("latin-1")
    primera = texto.split("\n", 1)[0]
    separador = ";" if primera.count(";") > primera.count(",") else ","
    lector = csv.reader(io.StringIO(texto), delimiter=separador)
    try:
        cabecera = next(lector)
    except StopIteration:
        raise LlamadasError("El archivo está vacío.") from None
    columnas = {}
    for i, c in enumerate(cabecera):
        columnas.setdefault(_clave(c), i)
    comentarios = [i for c, i in columnas.items() if c.startswith(PREFIJOS_COMENTARIOS)]
    if comentarios:
        columnas.setdefault("respuesta", min(comentarios))
    if "telefono" not in columnas:
        raise LlamadasError("El CSV no tiene la columna «Telefono». Descarga la hoja de llamadas como CSV (Archivo → Descargar → CSV).")

    def celda(fila, nombre):
        i = columnas.get(nombre)
        return fila[i].strip() if i is not None and i < len(fila) else ""

    filas = []
    for fila in lector:
        if len(filas) >= MAX_FILAS:
            raise LlamadasError(f"El CSV tiene más de {MAX_FILAS} filas.")
        telefono = celda(fila, "telefono")
        if not telefono:
            continue
        nota = NOTA_NPS.search(celda(fila, "nota"))
        filas.append({
            "telefono": telefono,
            "nombre": celda(fila, "nombre"),
            "agente": celda(fila, "agente"),
            "contesto": _si(celda(fila, "contesto")),
            "sms": _si(celda(fila, "sms")),
            "respuesta": celda(fila, "respuesta"),
            "sistema": nota.group("sistema").strip() if nota else "",
            "fecha": nota.group("fecha") if nota else "",
        })
    return filas


def _resultado(fila):
    """Estado y nota que deja la llamada; None si en la fila todavía no se llamó.

    Contesto marcado → contactado. Sin Contesto pero con Respuesta o con SMS (se dejó un SMS porque no
    atendió) → sin respuesta. Sin nada de eso, la fila aún no se llamó.
    """
    if fila["contesto"]:
        estado = "contactado"
        nota = fila["respuesta"] or "Contestó la llamada."
    elif fila["respuesta"] or fila["sms"]:
        estado = "no_contesto"
        nota = fila["respuesta"] or "No contestó."
    else:
        return None
    if fila["sms"] and not fila["contesto"]:
        nota += " (se envió SMS)"
    return estado, nota


def _fecha_nota(texto, hoy):
    """«dd/mm» de la Nota como fecha: la más reciente que no sea futura (la Nota no trae el año)."""
    try:
        dia, mes = (int(p) for p in texto.split("/"))
        fecha = date(hoy.year, mes, dia)
        return fecha if fecha <= hoy else date(hoy.year - 1, mes, dia)
    except ValueError:
        return None


def rango_busqueda(filas, hoy, max_dias):
    """(desde, hasta) donde buscar los detractores de la hoja, sin depender del periodo que se ve en pantalla.

    Va desde la fecha más antigua de las Notas (un día antes, por la zona horaria) hasta hoy, con un
    máximo de `max_dias`. Si ninguna fila trae fecha, los últimos DIAS_SIN_FECHAS días.
    """
    fechas = [f for f in (_fecha_nota(fila["fecha"], hoy) for fila in filas if fila["fecha"]) if f]
    desde = min(fechas) - timedelta(days=1) if fechas else hoy - timedelta(days=DIAS_SIN_FECHAS - 1)
    return max(desde, hoy - timedelta(days=max_dias - 1)), hoy


def _candidatos(fila, por_telefono, nombres):
    candidatos = por_telefono.get(telefono_clave(fila["telefono"])) or []
    if fila["sistema"]:  # si la Nota dice el sistema y la fecha, se usa para no marcar otra respuesta
        buscado = _clave(fila["sistema"])
        mismo = [d for d in candidatos if _clave(nombres.get(d["sistema"], d["sistema"])) == buscado]
        candidatos = mismo or candidatos
        if fila["fecha"]:
            dia, mes = (int(p) for p in fila["fecha"].split("/"))
            misma_fecha = [d for d in candidatos if d.get("fecha", "")[:5] == f"{dia:02d}/{mes:02d}"]
            candidatos = misma_fecha or candidatos
    return candidatos


def cruzar(filas, detractores, nombres, max_nota=500, max_por=80):
    """Qué hacer con cada detractor según la hoja de llamadas.

    `detractores` trae `sistema`, `id`, `telefono`, `estado` y `fecha` («dd/mm/aaaa hh:mm»).
    Devuelve {"cambios": [(detractor, datos)], "solo_nota": {(sistema, id)}, "ya_estaban", "sin_llamar",
    "no_encontrados": [teléfonos]}. `solo_nota` son casos que no cambian de estado: solo se les completa la
    nota genérica de una carga anterior con lo que dijo el usuario.
    """
    por_telefono = {}
    for d in detractores:
        clave = telefono_clave(d.get("telefono"))
        if clave:
            por_telefono.setdefault(clave, []).append(d)
    cambios, vistos, solo_nota = {}, set(), set()
    resumen = {"ya_estaban": 0, "sin_llamar": 0, "no_encontrados": []}
    for fila in filas:
        resultado = _resultado(fila)
        if not resultado:
            resumen["sin_llamar"] += 1
            continue
        estado, nota = resultado
        candidatos = _candidatos(fila, por_telefono, nombres)
        if not candidatos:
            resumen["no_encontrados"].append(fila["telefono"])
            continue
        for d in candidatos:
            clave = (d["sistema"], d["id"])
            actual = cambios.get(clave, (None, {"estado": d["estado"]}))[1]["estado"]
            vistos.add(clave)
            datos = {"estado": estado, "nota": nota[:max_nota], "atendido_por": fila["agente"][:max_por]}
            if RANGO_ESTADO[estado] > RANGO_ESTADO.get(actual, 0):
                cambios[clave] = (d, datos)
                solo_nota.discard(clave)
            elif (clave not in cambios and fila["respuesta"] and (d.get("nota") or "").strip() in NOTAS_GENERICAS
                  and (estado == "contactado" or estado == actual)):
                # El caso ya estaba en ese estado (o más adelante) pero sin lo que dijo el usuario: solo se
                # completa la nota, sin mover el estado.
                cambios[clave] = (d, dict(datos, estado=actual, atendido_por=datos["atendido_por"] or d.get("atendido_por") or ""))
                solo_nota.add(clave)
    resumen["ya_estaban"] = len(vistos - set(cambios))
    resumen["cambios"] = list(cambios.values())
    resumen["solo_nota"] = solo_nota
    return resumen
