"""SLA de Chatwoot por agente: consulta en vivo y descarga en Excel."""

import io
import math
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


MAX_DIAS = 31
CONSULTAS_EN_PARALELO = 5
SIN_AGENTE = "Chats sin agente asignado"
TODOS = ""

_OBJETIVO_POR_TRAMO = 15  # Chatwoot devuelve 25 como máximo; el margen evita volver a partir.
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


def _partir(rango, cantidad):
    """Tramos seguidos que comparten el segundo del borde, para no perder nada entre uno y otro."""
    segundos = rango.until - rango.since
    partes = min(max(2, math.ceil(cantidad / _OBJETIVO_POR_TRAMO)), segundos)
    if partes < 2:
        raise RuntimeError("Chatwoot devolvió la lista de incumplidos incompleta. Vuelve a consultar.")
    bordes = [rango.since + segundos * i // partes for i in range(partes + 1)]
    return [replace(rango, since=desde, until=hasta) for desde, hasta in zip(bordes, bordes[1:])]


def _incumplidos_crudos(cliente, rango, ejecutor):
    # Chatwoot no ordena esta lista: al paginar repite unas filas y omite otras. En vez de
    # pedir páginas, el período se parte hasta que cada tramo cabe entero en una respuesta.
    unicos = {}
    esperados = None
    tramos = [rango]
    while tramos:
        pendientes = []
        for tramo, respuesta in zip(tramos, ejecutor.map(cliente.sla_incumplidos, tramos)):
            filas = _normalizar_lista_respuesta(respuesta)
            cantidad = (respuesta.get("meta") or {}).get("count") or 0
            if esperados is None:
                esperados = cantidad
            unicos.update((fila["applied_sla"]["id"], fila) for fila in filas)
            if cantidad > len(filas):
                pendientes.extend(_partir(tramo, cantidad))
        tramos = pendientes
    if len(unicos) < esperados:
        raise RuntimeError("Chatwoot devolvió la lista de incumplidos incompleta. Vuelve a consultar.")
    return sorted(unicos.values(), key=lambda fila: (fila["applied_sla"]["created_at"], fila["applied_sla"]["id"]))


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
    zona = _obtener_timezone(rango.timezone)

    with ThreadPoolExecutor(CONSULTAS_EN_PARALELO) as ejecutor:
        crudos = _incumplidos_crudos(cliente, rango, ejecutor)
        nombres = _indice_agentes(_normalizar_lista_respuesta(cliente.listar_agentes()))
        for fila in crudos:
            asignado = fila["conversation"].get("assignee")
            if asignado:
                agente_id = int(asignado["id"])
                nombres.setdefault(agente_id, asignado.get("name") or f"Agente {agente_id}")

        turnos = {agente_id: obtener_turno(nombre, turnos_config) for agente_id, nombre in nombres.items()}
        elegidos = [agente_id for agente_id in nombres if turno in (TODOS, turnos[agente_id])]
        totales_agente = dict(
            zip(
                elegidos,
                ejecutor.map(
                    lambda agente_id: cliente.metricas_sla(rango, agente_id=agente_id)["total_applied_slas"],
                    elegidos,
                ),
            )
        )

    promedios = {
        int(item["id"]): item.get("avg_first_response_time")
        for item in _normalizar_lista_respuesta(cliente.resumen_por_agente(rango))
    }

    incumplidos = []
    por_agente = {}
    for fila in crudos:
        conversacion = fila["conversation"]
        asignado = conversacion.get("assignee")
        agente_id = int(asignado["id"]) if asignado else None
        if turno != TODOS and agente_id not in totales_agente:
            continue
        eventos = {evento.get("event_type") for evento in fila.get("sla_events") or []}
        item = {
            "conversacion": conversacion["id"],
            "url": cliente.url_conversacion(conversacion["id"]),
            "agente": nombres[agente_id] if asignado else SIN_AGENTE,
            "turno": turnos[agente_id] if asignado else "",
            "fecha": datetime.fromtimestamp(fila["applied_sla"]["created_at"], zona),
            **{tipo: tipo in eventos for tipo in _TIPOS},
        }
        incumplidos.append(item)
        por_agente.setdefault(agente_id, []).append(item)

    filas = [
        _fila(nombres[agente_id], turnos[agente_id], total, por_agente.get(agente_id, []), promedios.get(agente_id))
        for agente_id, total in totales_agente.items()
        if total or agente_id in por_agente
    ]
    filas.sort(key=lambda fila: (-fila["incumplidos"], fila["agente"].casefold()))

    if turno == TODOS:
        # Lo que la cuenta tiene de más respecto a la suma de agentes son chats sin asignar.
        resto = cliente.metricas_sla(rango)["total_applied_slas"] - sum(totales_agente.values())
        sin_agente = _fila(SIN_AGENTE, "", max(resto, 0), por_agente.get(None, []))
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


def _escribir(hoja, valores):
    hoja.append(valores)
    for celda in hoja[hoja.max_row]:
        # openpyxl convierte en fórmula los textos que empiezan por «=».
        if isinstance(celda.value, str):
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
    _escribir(resumen, [f"Período: {rango.inicio_local} a {rango.fin_local} ({rango.timezone})"])
    _escribir(resumen, [f"Turno: {_nombre_turno(turno) or 'Todos los turnos'}"])
    resumen.append([])
    _escribir(
        resumen,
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
    for fila in resultado["filas"]:
        _escribir(resumen, _fila_excel(fila["agente"], _nombre_turno(fila["turno"]), fila))
    _escribir(resumen, _fila_excel("TOTAL", None, resultado["totales"]))
    for celdas in resumen.iter_rows(min_row=5):
        celdas[4].number_format = "0.0%"
        celdas[8].number_format = "[h]:mm:ss"
    _dar_formato(resumen, 4, (32, 14, 15, 13, 10, 15, 22, 13, 24))

    detalle = libro.create_sheet("Chats incumplidos")
    _escribir(
        detalle,
        ["Chat", "Agente", "Turno", "Fecha", "1.ª respuesta", "Siguientes respuestas", "Resolución", "Enlace"],
    )
    for item in resultado["incumplidos"]:
        _escribir(
            detalle,
            [
                item["conversacion"],
                item["agente"],
                _nombre_turno(item["turno"]),
                item["fecha"].replace(tzinfo=None),
                *("Sí" if item[tipo] else "No" for tipo in _TIPOS),
                item["url"],
            ],
        )
        detalle.cell(detalle.max_row, 4).number_format = "yyyy-mm-dd hh:mm"
        enlace = detalle.cell(detalle.max_row, 8)
        enlace.hyperlink = item["url"]
        enlace.style = "Hyperlink"
    _dar_formato(detalle, 1, (10, 32, 14, 18, 15, 22, 13, 60))

    salida = io.BytesIO()
    libro.save(salida)
    salida.seek(0)
    return salida
