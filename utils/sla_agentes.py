"""SLA de Chatwoot por agente: consulta en vivo y descarga en Excel."""

import io
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from utils.chatwoot_reportes import (
    ChatwootClient,
    _indice_agentes,
    _normalizar_lista_respuesta,
    _obtener_timezone,
    construir_rango_chatwoot_fechas,
    resolver_fechas_periodo,
)
from utils.turnos import cargar_turnos_fijos, obtener_turno


MAX_DIAS = 92
CONSULTAS_EN_PARALELO = 5
SEGUNDOS_MAXIMOS = 45  # vercel.json corta a los 60 s: pasado este tiempo no se inician más consultas.
SIN_AGENTE = "Chats sin agente asignado"
TODOS = ""

_DIA = 86400
_MAX_DIAS_POR_DIA = 31
_TIPOS = ("frt", "nrt", "rt")
_ZONA = "America/Caracas"


def resolver_rango(periodo, fecha_inicio, fecha_fin):
    fecha_inicio, fecha_fin = resolver_fechas_periodo(periodo, fecha_inicio, fecha_fin)
    if not fecha_inicio or not fecha_fin:
        raise ValueError("Indica la fecha de inicio y la fecha fin.")
    try:
        inicio = datetime.strptime(fecha_inicio, "%Y-%m-%d").date()
        fin = datetime.strptime(fecha_fin, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("Las fechas deben tener formato AAAA-MM-DD.") from exc

    if fin < inicio:
        raise ValueError("La fecha fin debe ser igual o posterior a la fecha inicio.")
    if inicio > datetime.now(_obtener_timezone(_ZONA)).date():
        raise ValueError("La fecha de inicio no puede ser futura.")
    if (fin - inicio).days + 1 > MAX_DIAS:
        raise ValueError(f"El período no puede superar los {MAX_DIAS} días.")

    return construir_rango_chatwoot_fechas(fecha_inicio, fecha_fin)


def turnos_disponibles(turnos_config=None):
    if turnos_config is None:
        turnos_config = cargar_turnos_fijos()
    return [*turnos_config, "Sin asignar"]


def _dias_por_tramo(rango):
    """La descarga no trae fechas: día por día se conoce la de cada chat, pero en períodos largos es muy lento."""
    return 1 if rango.until - rango.since <= _MAX_DIAS_POR_DIA * _DIA else 7


def _incumplidos_por_tramo(cliente, rango, mapear):
    """{chat: fila con la fecha en que empieza su tramo}."""
    # Los tramos comparten el segundo del borde para no perder nada entre uno y otro.
    paso = _dias_por_tramo(rango) * _DIA
    inicios = range(rango.since, rango.until, paso)
    tramos = [replace(rango, since=inicio, until=min(inicio + paso, rango.until)) for inicio in inicios]
    zona = _obtener_timezone(rango.timezone)
    chats = {}
    for tramo, filas in zip(tramos, mapear(cliente.sla_incumplidos, tramos)):
        fecha = datetime.fromtimestamp(tramo.since, zona).date()
        for fila in filas:
            chats.setdefault(fila["conversacion"], {**fila, "fecha": fecha})
    return chats


def _cumplimiento(total, incumplidos):
    return (total - incumplidos) / total * 100 if total else None


def _fila(agente, turno, total, incumplidos, promedio_frt=None):
    cantidad = len(incumplidos)
    total = max(total, cantidad)
    return {
        "agente": agente,
        "turno": turno,
        "total": total,
        "incumplidos": cantidad,
        "cumplimiento": _cumplimiento(total, cantidad),
        **{tipo: sum(item[tipo] for item in incumplidos) for tipo in _TIPOS},
        "promedio_frt": promedio_frt,
    }


def obtener_sla(rango, turno=TODOS, cliente=None, turnos_config=None):
    if turnos_config is None:
        turnos_config = cargar_turnos_fijos()
    cliente = cliente or ChatwootClient()
    limite = time.monotonic() + SEGUNDOS_MAXIMOS

    cuenta = cliente.metricas_sla(rango)
    agentes = _indice_agentes(_normalizar_lista_respuesta(cliente.listar_agentes()))
    turnos = {nombre: obtener_turno(nombre, turnos_config) for nombre in agentes.values()}
    elegidos = [agente_id for agente_id, nombre in agentes.items() if turno in (TODOS, turnos[nombre])]

    with ThreadPoolExecutor(CONSULTAS_EN_PARALELO) as ejecutor:

        def mapear(funcion, elementos):
            def a_tiempo(elemento):
                if time.monotonic() > limite:
                    raise RuntimeError("Chatwoot está respondiendo lento. Inténtalo de nuevo o elige un período más corto.")
                return funcion(elemento)

            return ejecutor.map(a_tiempo, elementos)

        chats = _incumplidos_por_tramo(cliente, rango, mapear)
        metricas = list(mapear(lambda agente_id: cliente.metricas_sla(rango, agente_id=agente_id), elegidos))
    if len(chats) < cuenta["number_of_sla_misses"]:
        raise RuntimeError("Chatwoot devolvió la lista de incumplidos incompleta. Vuelve a consultar.")

    # La descarga identifica al agente por su nombre.
    totales_agente = {}
    for agente_id, metrica in zip(elegidos, metricas):
        nombre = agentes[agente_id]
        totales_agente[nombre] = totales_agente.get(nombre, 0) + metrica["total_applied_slas"]
    promedios = {
        agentes.get(int(item["id"])): item.get("avg_first_response_time")
        for item in _normalizar_lista_respuesta(cliente.resumen_por_agente(rango))
    }

    incumplidos = []
    por_agente = {}
    for chat in chats.values():
        nombre = chat["agente"]
        if nombre and nombre not in turnos:
            turnos[nombre] = obtener_turno(nombre, turnos_config)
        turno_chat = turnos[nombre] if nombre else ""
        if turno not in (TODOS, turno_chat):
            continue
        item = {
            "conversacion": chat["conversacion"],
            "url": cliente.url_conversacion(chat["conversacion"]),
            "agente": nombre or SIN_AGENTE,
            "turno": turno_chat,
            "fecha": chat["fecha"],
            **{tipo: tipo in chat["eventos"] for tipo in _TIPOS},
        }
        incumplidos.append(item)
        por_agente.setdefault(nombre, []).append(item)
    incumplidos.sort(key=lambda item: (item["fecha"], item["conversacion"]))

    # Un agente que ya no está en Chatwoot no tiene total propio: cuenta al menos sus incumplidos.
    for nombre, items in por_agente.items():
        if nombre:
            totales_agente.setdefault(nombre, len(items))
    filas = [
        _fila(nombre, turnos[nombre], total, por_agente.get(nombre, []), promedios.get(nombre))
        for nombre, total in totales_agente.items()
        if total or nombre in por_agente
    ]
    filas.sort(key=lambda fila: (-fila["incumplidos"], fila["agente"].casefold()))

    if turno == TODOS:
        # Lo que la cuenta tiene de más respecto a la suma de agentes son chats sin asignar.
        resto = cuenta["total_applied_slas"] - sum(totales_agente.values())
        sin_agente = _fila(SIN_AGENTE, "", max(resto, 0), por_agente.get("", []))
        if sin_agente["total"]:
            filas.append(sin_agente)

    totales = {clave: sum(fila[clave] for fila in filas) for clave in ("total", "incumplidos", *_TIPOS)}
    totales["cumplimiento"] = _cumplimiento(totales["total"], totales["incumplidos"])
    return {"filas": filas, "totales": totales, "incumplidos": incumplidos}


def formatear_duracion(segundos):
    if segundos is None:
        return "—"
    segundos = int(round(float(segundos)))
    if segundos < 60:
        return f"{segundos} s"
    minutos, segundos = divmod(segundos, 60)
    if minutos < 60:
        return f"{minutos} min {segundos} s"
    horas, minutos = divmod(minutos, 60)
    return f"{horas} h {minutos} min"


def _nombre_turno(turno):
    return "Sin turno" if turno == "Sin asignar" else turno


def _escribir(hoja, fila, valores):
    # La fila se recibe hecha: `max_row` recorre toda la hoja y con miles de chats tarda medio minuto.
    for columna, valor in enumerate(valores, start=1):
        celda = hoja.cell(fila, columna, valor)
        # openpyxl convierte en fórmula los textos que empiezan por «=».
        if isinstance(valor, str):
            celda.data_type = "s"


def _fila_excel(agente, turno, datos):
    cumplimiento = datos["cumplimiento"]
    promedio = datos.get("promedio_frt")
    return [
        agente,
        turno,
        datos["total"],
        datos["incumplidos"],
        "—" if cumplimiento is None else cumplimiento / 100,
        *(datos[tipo] for tipo in _TIPOS),
        None if promedio is None else timedelta(seconds=round(float(promedio))),
    ]


def _dar_formato(hoja, fila_cabecera, anchos):
    for celda in hoja[fila_cabecera]:
        celda.font = Font(bold=True)
    hoja.freeze_panes = f"A{fila_cabecera + 1}"
    for columna, ancho in enumerate(anchos, start=1):
        hoja.column_dimensions[get_column_letter(columna)].width = ancho


def crear_excel(resultado, rango, turno):
    libro = Workbook()

    resumen = libro.active
    resumen.title = "SLA por agente"
    _escribir(resumen, 1, [f"Período: {rango.inicio_local} a {rango.fin_local} ({rango.timezone})"])
    _escribir(resumen, 2, [f"Turno: {_nombre_turno(turno) or 'Todos los turnos'}"])
    _escribir(
        resumen,
        4,
        [
            "Agente",
            "Turno",
            "Chats con SLA",
            "Incumplidos",
            "% SLA",
            "1.ª respuesta",
            "Siguientes respuestas",
            "Resolución",
            "Promedio 1.ª respuesta",
        ],
    )
    for numero, fila in enumerate(resultado["filas"], start=5):
        _escribir(resumen, numero, _fila_excel(fila["agente"], _nombre_turno(fila["turno"]), fila))
    _escribir(resumen, 5 + len(resultado["filas"]), _fila_excel("TOTAL", None, resultado["totales"]))
    for celdas in resumen.iter_rows(min_row=5):
        celdas[4].number_format = "0.0%"
        celdas[8].number_format = "[h]:mm:ss"
    _dar_formato(resumen, 4, (32, 14, 15, 13, 10, 15, 22, 13, 24))

    detalle = libro.create_sheet("Chats incumplidos")
    _escribir(
        detalle,
        1,
        ["Chat", "Agente", "Turno", "Fecha" if _dias_por_tramo(rango) == 1 else "Semana desde", "1.ª respuesta", "Siguientes respuestas", "Resolución", "Enlace"],
    )
    for numero, item in enumerate(resultado["incumplidos"], start=2):
        _escribir(
            detalle,
            numero,
            [
                item["conversacion"],
                item["agente"],
                _nombre_turno(item["turno"]),
                item["fecha"],
                *("Sí" if item[tipo] else "No" for tipo in _TIPOS),
                item["url"],
            ],
        )
        detalle.cell(numero, 4).number_format = "yyyy-mm-dd"
        enlace = detalle.cell(numero, 8)
        enlace.hyperlink = item["url"]
        enlace.style = "Hyperlink"
    _dar_formato(detalle, 1, (10, 32, 14, 18, 15, 22, 13, 60))

    salida = io.BytesIO()
    libro.save(salida)
    salida.seek(0)
    return salida
