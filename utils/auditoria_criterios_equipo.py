"""Criterios del equipo compartidos por la Auditoría de chats (QA-1.1) y la Auditoría CSAT.

Único lugar a editar si cambian los tiempos o las reglas del equipo. Los procedimientos detallados salen
del Manual de procedimientos activo (Supabase), que se gestiona desde el Panel de auditorías.
Tiempos: los del Manual 3.0 (decisión del equipo, 2026-11-30), salvo la primera respuesta, que desde 2026-12-05
cumple con menos de 5 minutos: responder a los 2 o 3 minutos no resta puntos.
"""

import unicodedata

# Tiempos oficiales del manual.
PRIMERA_RESPUESTA_SEG = 300
CONTINUIDAD_SEG = 180
SEGUIMIENTO_INACTIVIDAD_MIN = 5
CIERRE_TRAS_SEGUIMIENTO_MIN = 10
MAXIMO_SIN_RESPUESTA_MIN = SEGUIMIENTO_INACTIVIDAD_MIN + CIERRE_TRAS_SEGUIMIENTO_MIN
CIERRE_USUARIO_SIN_PENALIZAR_MIN = 3

TIEMPOS = [
    f"Primera respuesta: menos de {PRIMERA_RESPUESTA_SEG // 60} minutos ({PRIMERA_RESPUESTA_SEG} segundos). "
    "Responder antes de ese límite no resta puntos.",
    f"Continuidad: en un chat activo no pasan más de {CONTINUIDAD_SEG} segundos sin una actualización pertinente.",
    f"Inactividad del usuario: a los {SEGUIMIENTO_INACTIVIDAD_MIN} min se envía un seguimiento (preguntar si sigue "
    f"en línea); si pasan otros {CIERRE_TRAS_SEGUIMIENTO_MIN} min sin respuesta, se despide y cierra. Nunca más de "
    f"{MAXIMO_SIN_RESPUESTA_MIN} min sin respuesta del usuario ni cerrar sin seguimiento y despedida.",
]

REGLAS = [
    "Presentación (nombre, empresa, saludo reglamentario): es flexible y NO se penaliza.",
    f"Si el usuario cierra la conversación antes de {CIERRE_USUARIO_SIN_PENALIZAR_MIN} min sin recibir respuesta, "
    "no se penaliza al agente.",
    "Si el usuario pidió llamada y hay una nota interna con un código tipo PMF-PTZGH-111, la atención siguió por "
    "llamada (el código es el ticket): no se evalúan los tiempos ni la despedida por chat.",
    "Un enlace tipo https://compinche.ladesk.com/... o https://app.crisp.chat/... indica que la atención siguió por "
    "otra plataforma de chat.",
    "Salvo situación masiva confirmada o autorización de Managers o Shift Leaders, el agente NO debe confirmar "
    "explícitamente una falla del sistema.",
    "Atenuantes: la demora, el tiempo de resolución o no revisar el historial pesan menos si el tono fue empático, "
    "la situación se explicó bien y la despedida fue correcta.",
]


def texto_criterios_equipo():
    tiempos = "\n".join(f"- {t}" for t in TIEMPOS)
    reglas = "\n".join(f"- {r}" for r in REGLAS)
    return f"CRITERIOS DEL EQUIPO (comunes a todas las auditorías)\nTiempos oficiales:\n{tiempos}\nReglas:\n{reglas}\n"


# Secciones del manual que siempre acompañan a una auditoría CSAT (atención por chat, escalación, crisis).
SECCIONES_CSAT_GENERALES = ["1.1.1", "1.1.3", "1.1.7"]
TOPE_MANUAL_CSAT = 12000

# Motivo de CSAT → (palabras clave en el comentario o la transcripción, secciones del manual).
MOTIVOS_SECCIONES = {
    "CAPTCHA": (("captcha",), ["1.1.6", "1.6.3"]),
    "BAJO RENDIMIENTO": (("rendimiento", "no captur", "pocas ofertas", "no agarra", "no toma bloques"), ["1.1.4", "1.6.1"]),
    "SISTEMA NO VISUAL": (("rechaz", "refresc", "no veo", "no aparece"), ["1.6.2", "1.6.4"]),
    "HE LLEGADO": (("he llegado", "llegada"), ["1.7.1"]),
    "CAMBIO DE FOTO Y ...": (("foto", "selfie"), ["1.7.2", "1.7.3", "1.7.4"]),
    "NO PUEDE VINCULAR": (("vincul",), ["1.4.2"]),
    "SOLICITUD NEGADA": (("reembolso", "devoluc", "compensa"), ["1.9.2", "4.3"]),
    "LLAMADA": (("llamada", "llamame", "llamen"), ["1.1.2"]),
}


def _normalizar(texto):
    texto = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in texto if not unicodedata.combining(c))


def secciones_csat(textos):
    """Códigos del manual para un lote CSAT: generales + los de los motivos que aparecen en los textos."""
    texto = _normalizar(" ".join(str(t or "") for t in textos))
    codigos = list(SECCIONES_CSAT_GENERALES)
    for claves, secciones in MOTIVOS_SECCIONES.values():
        if any(_normalizar(clave) in texto for clave in claves):
            codigos.extend(c for c in secciones if c not in codigos)
    return codigos


def codigos_referenciados():
    """Todos los códigos del manual que usan las auditorías, para avisar si un manual nuevo no los trae."""
    from utils.auditoria_chats_rubrica import PROCEDIMIENTOS, SECCIONES_GENERALES

    codigos = list(SECCIONES_GENERALES) + list(SECCIONES_CSAT_GENERALES)
    for _, secciones in PROCEDIMIENTOS.values():
        codigos.extend(secciones)
    for _, secciones in MOTIVOS_SECCIONES.values():
        codigos.extend(secciones)
    return sorted(set(codigos), key=lambda c: [int(p) for p in c.split(".")])
