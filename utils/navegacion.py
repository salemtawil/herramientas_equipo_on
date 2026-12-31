"""Catálogo único de herramientas: alimenta la navegación y el panel principal."""

HERRAMIENTAS = [
    {
        "endpoint": "usuarios_activos.index",
        "prefijo": None,
        "grupo": "Monitoreo",
        "titulo": "Usuarios activos",
        "icono": "actividad",
        "descripcion": "Estado consolidado de cada sistema: activos, en ejecución y alertas en un solo tablero.",
    },
    {
        "endpoint": "reporte_agentes.reporte_agentes",
        "prefijo": None,
        "grupo": "Reportes",
        "titulo": "Reporte de agentes",
        "icono": "reporte",
        "descripcion": "Reporte diario desde Chatwoot o CSV con resumen por turno y ranking de agentes.",
    },
    {
        "endpoint": "sla_agentes.index",
        "prefijo": None,
        "grupo": "Reportes",
        "titulo": "SLA de agentes",
        "icono": "medidor",
        "descripcion": "Cumplimiento de SLA de cada agente en Chatwoot por período y turno, con descarga en Excel.",
    },
    {
        "endpoint": "informe_semanal_cs.informe_semanal_cs",
        "prefijo": None,
        "grupo": "Reportes",
        "titulo": "Informe Semanal CS",
        "icono": "documento",
        "descripcion": "Une la bitácora y el contexto de la semana y genera un informe editable.",
    },
    {
        "endpoint": "panel_auditorias.index",
        "prefijo": "panel_auditorias.",
        "grupo": "Calidad",
        "titulo": "Panel de auditorías",
        "icono": "calidad",
        "descripcion": "Resumen de las auditorías y el manual de procedimientos que usa la IA: subir, activar y borrar versiones.",
    },
    {
        "endpoint": "auditoria_csat.auditoria_csat",
        "prefijo": None,
        "grupo": "Calidad",
        "titulo": "Auditoría CSAT",
        "icono": "estrella",
        "descripcion": "Revisa cada valoración, marca justificaciones y exporta el CSV auditado.",
    },
    {
        "endpoint": "auditoria_chats.index",
        "prefijo": "auditoria_chats.",
        "grupo": "Calidad",
        "titulo": "Auditoría de chats",
        "icono": "chat",
        "descripcion": "Audita con IA chats aleatorios de cada agente y deja la revisión final a una persona.",
    },
    {
        "endpoint": "incidencias_chats.index",
        "prefijo": "incidencias_chats.",
        "grupo": "Calidad",
        "titulo": "Incidencias de chats",
        "icono": "bandera",
        "descripcion": "Revisa los chats de un rango de horas y resalta reportes de clientes y mala atención.",
    },
    {
        "endpoint": "auditoria_salientes.auditoria_salientes",
        "prefijo": None,
        "grupo": "Calidad",
        "titulo": "Auditoría de salientes",
        "icono": "llamada",
        "descripcion": "Agrupa llamadas por caso y valida el cumplimiento por agente y turno.",
    },
    {
        "endpoint": "auditoria_ia_llamadas.index",
        "prefijo": "auditoria_ia_llamadas.",
        "grupo": "Calidad",
        "titulo": "Auditoría IA de llamadas",
        "icono": "onda",
        "descripcion": "Saca llamadas al azar analizadas por la IA de Multiadmin y crea un Google Sheet para revisarlas.",
    },
    {
        "endpoint": "nps_sistemas.index",
        "prefijo": "nps_sistemas.",
        "grupo": "Datos",
        "titulo": "NPS por sistema",
        "icono": "medidor",
        "descripcion": "NPS semanal de los 8 sistemas del multiadmin y seguimiento de los detractores.",
    },
    {
        "endpoint": "comparar_csv.comparar_csv",
        "prefijo": None,
        "grupo": "Datos",
        "titulo": "Comparar CSV",
        "icono": "comparar",
        "descripcion": "Compara dos reportes y muestra variaciones por turno y por agente.",
    },
    {
        "endpoint": "analisis_datos.index",
        "prefijo": None,
        "grupo": "Datos",
        "titulo": "Análisis de datos",
        "icono": "reporte",
        "descripcion": "Sube CSV, Excel, Word o PDF y la IA analiza los datos con cifras exactas.",
    },
    {
        "endpoint": "usuarios_a_sheets.usuarios_a_sheets",
        "prefijo": "usuarios_a_sheets.",
        "grupo": "Datos",
        "titulo": "Usuarios a Sheets",
        "icono": "tabla",
        "descripcion": "Limpia una lista de usuarios y la descarga o la crea como Google Sheet.",
    },
    {
        "endpoint": "turnos_trabajo.turnos_trabajo",
        "prefijo": "turnos_trabajo.",
        "grupo": "Equipo",
        "titulo": "Turnos de trabajo",
        "icono": "equipo",
        "descripcion": "Integrantes por turno: importa agentes, muévelos y revisa el historial.",
    },
    {
        "endpoint": "break_admin.break_admin",
        "prefijo": None,
        "grupo": "Equipo",
        "titulo": "Breaks reservables",
        "icono": "reloj",
        "descripcion": "Turnos, horarios, cupos y reservas de breaks compartidos con los agentes.",
    },
    {
        "endpoint": "listas_sheets.index",
        "prefijo": "listas_sheets.",
        "grupo": "Equipo",
        "titulo": "Listas en Sheets",
        "icono": "enlace",
        "descripcion": "Links de los Google Sheets que usa el equipo, con responsable y estado para que no se pierdan.",
    },
]

ORDEN_GRUPOS = ["Monitoreo", "Reportes", "Calidad", "Datos", "Equipo"]


def grupos_de_navegacion():
    """Herramientas agrupadas en el orden de la navegación."""
    return [
        {"nombre": grupo, "items": [h for h in HERRAMIENTAS if h["grupo"] == grupo]}
        for grupo in ORDEN_GRUPOS
    ]


def herramienta_activa(endpoint):
    endpoint = endpoint or ""
    for herramienta in HERRAMIENTAS:
        if endpoint == herramienta["endpoint"]:
            return herramienta
        if herramienta["prefijo"] and endpoint.startswith(herramienta["prefijo"]):
            return herramienta
    return None
