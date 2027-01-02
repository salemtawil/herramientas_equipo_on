"""SLA de Chatwoot por agente: consulta en vivo y descarga en Excel."""

import io
import time
from calendar import monthrange
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta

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


MAX_DIAS = 185  # Seis meses de fecha a fecha, contando ambos extremos.
CONSULTAS_EN_PARALELO = 5  # Con 8 Chatwoot tarda más.
SEGUNDOS_MAXIMOS = 45  # vercel.json corta a los 60 s: pasado este tiempo no se inician más consultas.
SEGUNDOS_EN_MEMORIA = 600
# Únicos turnos que cuentan: fuera quedan los demás, los agentes sin turno y los chats sin agente.
TURNOS = ("Mañana", "Tarde", "Noche", "Shift Leaders")
# (% SLA mínimo, nota), de mayor a menor. Por debajo del último mínimo la nota es NOTA_MINIMA.
ESCALA = ((97.5, 5), (95, 4.5), (92.5, 4), (90, 3.5), (87.5, 3), (85, 2.5), (82.5, 2), (80, 1.5))
NOTA_MINIMA = 1
MOTIVOS = {"frt": "1.ª respuesta tardía", "nrt": "Respuestas siguientes tardías", "rt": "Resolución tardía"}
MAX_CASOS = 15  # Por agente en pantalla; el Excel los trae todos.
TODOS = ""

_DIA = 86400
_MAX_DIAS_POR_DIA = 31
_TIPOS = ("frt", "nrt", "rt")
_ZONA = "America/Caracas"
# {(since, until): (momento, filas)}. Seis meses rozan el límite de tiempo: así el Excel y los reintentos
# no vuelven a leer los tramos que ya llegaron. Vive en el proceso: si Vercel abre otro, se lee de nuevo.
_MEMORIA = {}


def _hoy():
    return datetime.now(_obtener_timezone(_ZONA)).date()


def _seis_meses_antes(dia):
    anio, mes = (dia.year, dia.month - 6) if dia.month > 6 else (dia.year - 1, dia.month + 6)
    return date(anio, mes, min(dia.day, monthrange(anio, mes)[1]))


def resolver_rango(periodo, fecha_inicio, fecha_fin):
    if periodo == "6meses":
        hoy = _hoy()
        fecha_inicio, fecha_fin = _seis_meses_antes(hoy).isoformat(), hoy.isoformat()
    else:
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
    if inicio > _hoy():
        raise ValueError("La fecha de inicio no puede ser futura.")
    if (fin - inicio).days + 1 > MAX_DIAS:
        raise ValueError(f"El período no puede superar los 6 meses ({MAX_DIAS} días).")

    return construir_rango_chatwoot_fechas(fecha_inicio, fecha_fin)


def ponderar(cumplimiento):
    """Nota de 1 a 5 según `ESCALA`, con el % redondeado como se ve en pantalla."""
    if cumplimiento is None:
        return None
    visible = float(f"{cumplimiento:.1f}")
    return next((nota for minimo, nota in ESCALA if visible >= minimo), NOTA_MINIMA)


def _dias_por_tramo(rango):
    """La descarga no trae fechas: día por día se conoce la de cada chat, pero en períodos largos es muy lento."""
    return 1 if rango.until - rango.since <= _MAX_DIAS_POR_DIA * _DIA else 7


def _leer_con_memoria(cliente, memoria):
    ahora = time.monotonic()
    for clave, (momento, _) in list(memoria.items()):
        if ahora - momento > SEGUNDOS_EN_MEMORIA:
            memoria.pop(clave, None)

    def leer(tramo):
        clave = (tramo.since, tramo.until)
        guardado = memoria.get(clave)
        if guardado is None:
            guardado = memoria[clave] = (time.monotonic(), cliente.sla_incumplidos(tramo))
        return guardado[1]

    return leer


def _incumplidos_por_tramo(leer, rango, mapear):
    """{chat: fila con la fecha en que empieza su tramo}."""
    # Los tramos comparten el segundo del borde para no perder nada entre uno y otro.
    paso = _dias_por_tramo(rango) * _DIA
    inicios = range(rango.since, rango.until, paso)
    tramos = [replace(rango, since=inicio, until=min(inicio + paso, rango.until)) for inicio in inicios]
    zona = _obtener_timezone(rango.timezone)
    chats = {}
    for tramo, filas in zip(tramos, mapear(leer, tramos)):
        fecha = datetime.fromtimestamp(tramo.since, zona).date()
        for fila in filas:
            chats.setdefault(fila["conversacion"], {**fila, "fecha": fecha})
    return chats


def _cumplimiento(total, incumplidos):
    return (total - incumplidos) / total * 100 if total else None


def _fila(agente, turno, total, incumplidos, promedio_frt=None):
    cantidad = len(incumplidos)
    total = max(total, cantidad)
    cumplimiento = _cumplimiento(total, cantidad)
    return {
        "agente": agente,
        "turno": turno,
        "total": total,
        "incumplidos": cantidad,
        "cumplimiento": cumplimiento,
        "ponderacion": ponderar(cumplimiento),
        **{tipo: sum(item[tipo] for item in incumplidos) for tipo in _TIPOS},
        "promedio_frt": promedio_frt,
    }


def _contar(valores, total, maximo=5):
    """Los más repetidos, con el % que suponen sobre los chats incumplidos."""
    orden = sorted(Counter(valores).items(), key=lambda par: (-par[1], par[0]))
    return [{"nombre": n, "chats": c, "porcentaje": c / total * 100} for n, c in orden[:maximo]]


def _causas(incumplidos):
    total = len(incumplidos)
    return {
        "motivos": _contar((MOTIVOS[tipo] for item in incumplidos for tipo in _TIPOS if item[tipo]), total),
        "bandejas": _contar((item["bandeja"] or "Sin bandeja" for item in incumplidos), total),
        "fechas": _contar((item["fecha"].isoformat() for item in incumplidos), total),
    }


def _para_subir(total, incumplidos):
    """(nota siguiente, chats que debieron salir a tiempo para alcanzarla)."""
    actual = ponderar(_cumplimiento(total, incumplidos))
    for faltan in range(1, incumplidos + 1):
        nota = ponderar(_cumplimiento(total, incumplidos - faltan))
        if nota > actual:
            return nota, faltan
    return None, 0


def _explicar_agente(fila, incumplidos):
    siguiente_nota, faltan = _para_subir(fila["total"], fila["incumplidos"])
    # Primero los que fallaron en más límites.
    casos = sorted(incumplidos, key=lambda item: -sum(item[tipo] for tipo in _TIPOS))[:MAX_CASOS]
    return {
        **{clave: fila[clave] for clave in ("agente", "turno", "total", "incumplidos", "cumplimiento", "ponderacion")},
        "siguiente_nota": siguiente_nota,
        "faltan": faltan,
        "causas": _causas(incumplidos),
        "casos": [
            {
                **{clave: item[clave] for clave in ("conversacion", "url", "fecha", "bandeja")},
                "motivos": [MOTIVOS[tipo] for tipo in _TIPOS if item[tipo]],
            }
            for item in casos
        ],
    }


def obtener_sla(rango, turno=TODOS, cliente=None, turnos_config=None, memoria=None):
    if turnos_config is None:
        turnos_config = cargar_turnos_fijos()
    if memoria is None:
        memoria = {} if cliente else _MEMORIA
    cliente = cliente or ChatwootClient()
    incluidos = TURNOS if turno == TODOS else (turno,)
    limite = time.monotonic() + SEGUNDOS_MAXIMOS

    cuenta = cliente.metricas_sla(rango)
    agentes = _indice_agentes(_normalizar_lista_respuesta(cliente.listar_agentes()))
    turnos = {nombre: obtener_turno(nombre, turnos_config) for nombre in agentes.values()}
    elegidos = [agente_id for agente_id, nombre in agentes.items() if turnos[nombre] in incluidos]

    with ThreadPoolExecutor(CONSULTAS_EN_PARALELO) as ejecutor:

        def mapear(funcion, elementos):
            def a_tiempo(elemento):
                if time.monotonic() > limite:
                    raise RuntimeError(
                        "Chatwoot está respondiendo lento. Vuelve a consultar: se aprovecha lo que ya se leyó. "
                        "Si se repite, elige un período más corto."
                    )
                return funcion(elemento)

            return ejecutor.map(a_tiempo, elementos)

        metricas = mapear(lambda agente_id: cliente.metricas_sla(rango, agente_id=agente_id), elegidos)
        chats = _incumplidos_por_tramo(_leer_con_memoria(cliente, memoria), rango, mapear)
        metricas = list(metricas)
    if len(chats) < cuenta["number_of_sla_misses"]:
        memoria.clear()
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
        if not nombre or turnos[nombre] not in incluidos:
            continue
        item = {
            "conversacion": chat["conversacion"],
            "url": cliente.url_conversacion(chat["conversacion"]),
            "agente": nombre,
            "turno": turnos[nombre],
            "fecha": chat["fecha"],
            "bandeja": chat["bandeja"],
            **{tipo: tipo in chat["eventos"] for tipo in _TIPOS},
        }
        incumplidos.append(item)
        por_agente.setdefault(nombre, []).append(item)
    for items in (incumplidos, *por_agente.values()):
        items.sort(key=lambda item: (item["fecha"], item["conversacion"]))

    # Un agente que ya no está en Chatwoot no tiene total propio: cuenta al menos sus incumplidos.
    for nombre, items in por_agente.items():
        totales_agente.setdefault(nombre, len(items))
    filas = [
        _fila(nombre, turnos[nombre], total, por_agente.get(nombre, []), promedios.get(nombre))
        for nombre, total in totales_agente.items()
        if total or nombre in por_agente
    ]
    filas.sort(key=lambda fila: (-fila["incumplidos"], fila["agente"].casefold()))

    totales = {clave: sum(fila[clave] for fila in filas) for clave in ("total", "incumplidos", *_TIPOS)}
    totales["cumplimiento"] = _cumplimiento(totales["total"], totales["incumplidos"])
    totales["ponderacion"] = ponderar(totales["cumplimiento"])
    con_incumplidos = sorted((f for f in filas if f["incumplidos"]), key=lambda f: (f["cumplimiento"], f["agente"].casefold()))
    return {
        "filas": filas,
        "totales": totales,
        "incumplidos": incumplidos,
        "por_semana": _dias_por_tramo(rango) > 1,
        "causas": _causas(incumplidos),
        "agentes": [_explicar_agente(fila, por_agente[fila["agente"]]) for fila in con_incumplidos],
    }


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
        "—" if cumplimiento is None else datos["ponderacion"],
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
    _escribir(resumen, 2, [f"Turno: {turno or ', '.join(TURNOS)}"])
    _escribir(
        resumen,
        4,
        [
            "Agente",
            "Turno",
            "Chats con SLA",
            "Incumplidos",
            "% SLA",
            "Ponderación",
            "1.ª respuesta",
            "Siguientes respuestas",
            "Resolución",
            "Promedio 1.ª respuesta",
        ],
    )
    for numero, fila in enumerate(resultado["filas"], start=5):
        _escribir(resumen, numero, _fila_excel(fila["agente"], fila["turno"], fila))
    _escribir(resumen, 5 + len(resultado["filas"]), _fila_excel("TOTAL", None, resultado["totales"]))
    for celdas in resumen.iter_rows(min_row=5):
        celdas[4].number_format = "0.0%"
        celdas[5].number_format = "0.0"
        celdas[9].number_format = "[h]:mm:ss"
    _dar_formato(resumen, 4, (32, 14, 15, 13, 10, 13, 15, 22, 13, 24))

    causas = libro.create_sheet("Causas por agente")
    _escribir(
        causas,
        1,
        [
            "Agente",
            "Turno",
            "Ponderación",
            "Incumplidos",
            "Motivo principal",
            "% de sus incumplidos",
            "Bandeja con más incumplidos",
            "Semana con más incumplidos" if resultado["por_semana"] else "Día con más incumplidos",
            "Siguiente ponderación",
            "Chats que le faltaron",
        ],
    )
    for numero, agente in enumerate(resultado["agentes"], start=2):
        motivo, bandeja, fecha = (agente["causas"][clave][0] for clave in ("motivos", "bandejas", "fechas"))
        _escribir(
            causas,
            numero,
            [
                agente["agente"],
                agente["turno"],
                agente["ponderacion"],
                agente["incumplidos"],
                motivo["nombre"],
                motivo["porcentaje"] / 100,
                bandeja["nombre"],
                fecha["nombre"],
                agente["siguiente_nota"],
                agente["faltan"] or None,
            ],
        )
        for columna, formato in ((3, "0.0"), (6, "0%"), (9, "0.0")):
            causas.cell(numero, columna).number_format = formato
    _dar_formato(causas, 1, (32, 14, 13, 13, 30, 21, 30, 28, 22, 22))

    detalle = libro.create_sheet("Chats incumplidos")
    _escribir(
        detalle,
        1,
        [
            "Chat",
            "Agente",
            "Turno",
            "Fecha" if _dias_por_tramo(rango) == 1 else "Semana desde",
            "1.ª respuesta",
            "Siguientes respuestas",
            "Resolución",
            "Bandeja",
            "Enlace",
        ],
    )
    for numero, item in enumerate(resultado["incumplidos"], start=2):
        _escribir(
            detalle,
            numero,
            [
                item["conversacion"],
                item["agente"],
                item["turno"],
                item["fecha"],
                *("Sí" if item[tipo] else "No" for tipo in _TIPOS),
                item["bandeja"],
                item["url"],
            ],
        )
        detalle.cell(numero, 4).number_format = "yyyy-mm-dd"
        enlace = detalle.cell(numero, 9)
        enlace.hyperlink = item["url"]
        enlace.style = "Hyperlink"
    _dar_formato(detalle, 1, (10, 32, 14, 18, 15, 22, 13, 30, 60))

    salida = io.BytesIO()
    libro.save(salida)
    salida.seek(0)
    return salida
