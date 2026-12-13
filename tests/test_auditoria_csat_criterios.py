"""Criterios del equipo que usa la IA para auditar negativos de CSAT."""
import json

import tools.auditoria_csat as csat
from utils import auditoria_csat_criterios as criterios


def test_rubrica_suma_100():
    assert len(criterios.RUBRICA) == 12
    assert sum(peso for _, peso in criterios.RUBRICA) == 100


def test_definiciones_cubren_todos_los_motivos():
    assert set(criterios.DEFINICIONES_MOTIVOS) == set(csat.MOTIVOS_INCONFORMIDAD)
    assert all(texto.strip() for texto in criterios.DEFINICIONES_MOTIVOS.values())


def test_instrucciones_contienen_reglas_clave():
    texto = criterios.construir_instrucciones()
    for clave in ("5 min", "3 min", "15 min", "70%", "PMF", "ladesk", "crisp", "TAL VEZ", "metricas_tiempo"):
        assert clave in texto, clave
    assert csat.construir_instrucciones_auditoria_ia() == texto


def test_payload_incluye_definiciones():
    payload = csat.construir_payload_lote_auditoria_ia([])
    datos = json.loads(payload.split("Casos:\n", 1)[1])
    assert datos["definiciones_motivos"] == criterios.DEFINICIONES_MOTIVOS


def test_esquema_pide_puntaje_y_reglas():
    esquema = csat.esquema_auditoria_ia()
    assert {"puntaje", "reglas_incumplidas"} <= set(esquema["required"])
    assert esquema["properties"]["reglas_incumplidas"]["type"] == "array"


def _fila():
    return {"row_id": "1", "tipo_rating": "Negativo", "justificable": "", "transcripcion_conversacion": ""}


def test_aplicar_resultado_normaliza_puntaje_y_reglas():
    base = {"justificable": "NO", "motivo_inconformidad": "OTRO", "confianza": 0.5}
    fila = _fila()
    csat.aplicar_resultado_ia(fila, dict(base, puntaje=135, reglas_incumplidas=["a"] * 7), "m")
    assert fila["ia_puntaje"] == 100 and len(fila["ia_reglas"]) == 5

    fila = _fila()
    csat.aplicar_resultado_ia(fila, dict(base, puntaje="abc", reglas_incumplidas="no es lista"), "m")
    assert fila["ia_puntaje"] == "" and fila["ia_reglas"] == []

    fila = _fila()
    csat.aplicar_resultado_ia(fila, dict(base, puntaje=58.6, reglas_incumplidas=["x" * 300, "", "primera respuesta de 7 min"]), "m")
    assert fila["ia_puntaje"] == 59
    assert fila["ia_reglas"] == ["x" * 160, "primera respuesta de 7 min"]


def test_filas_nuevas_inician_sin_puntaje():
    import pandas as pd

    df = pd.DataFrame([{"Nombre del agente": "A", "Calificación": "1", "Comentario de opinión": "mal",
                        "Enlace a la conversación": "", "Fecha registrada": "2025-11-10"}])
    fila = csat.construir_estado_inicial(df, "x.csv")["rows"][0]
    assert fila["ia_puntaje"] == "" and fila["ia_reglas"] == []


def test_instrucciones_dicen_que_tiempo_usar_para_el_agente():
    texto = criterios.construir_instrucciones()
    assert "primera_respuesta_agente" in texto and "esperas_largas_oficiales" in texto


def test_bandas_de_rubrica_sin_solaparse():
    texto = criterios.construir_instrucciones()
    assert "menos de 60%" in texto and "entre 60% y 69%" in texto and "70% o más" in texto
    assert "menos de 70%" not in texto


# --- Incidencias del sistema ---------------------------------------------------------------------------------------

INCIDENCIAS = [
    {"id": "a", "fecha_inicio": "2026-12-03", "fecha_fin": "2026-12-03", "hora_inicio": "10:00", "hora_fin": "14:00",
     "sistema": "He llegado", "descripcion": "No se podía marcar la llegada."},
    {"id": "b", "fecha_inicio": "2026-12-05", "fecha_fin": "2026-12-05", "hora_inicio": None, "hora_fin": None,
     "sistema": "Captcha", "descripcion": "x"},
]


def test_caso_csat_trae_incidencias_de_su_dia():
    caso = csat.construir_caso_auditoria_ia({"row_id": "1", "fecha_iso": "2026-12-03T11:00:00"}, INCIDENCIAS)
    assert [i["sistema"] for i in caso["incidencias_sistema"]] == ["He llegado"]
    otro = csat.construir_caso_auditoria_ia({"row_id": "2", "fecha_iso": "2026-12-04T11:00:00"}, INCIDENCIAS)
    assert "incidencias_sistema" not in otro
    payload = csat.construir_payload_lote_auditoria_ia([{"row_id": "1", "fecha_iso": "2026-12-03T11:00:00"}],
                                                       incidencias=INCIDENCIAS)
    assert '"He llegado"' in payload


def test_instrucciones_csat_explican_incidencias():
    texto = criterios.construir_instrucciones()
    assert "incidencias_sistema" in texto and "no autoriza al agente a confirmar la falla" in texto


def test_proveedor_sigue_si_falla_leer_incidencias(monkeypatch):
    from utils.auditoria_chats_store import AuditoriaChatsConfigError

    def sin_store():
        raise AuditoriaChatsConfigError("sin Supabase")

    enviados = []

    def completar(mensajes, config, timeout=60):
        enviados.append(mensajes)
        return {"resultados": []}

    monkeypatch.setattr(csat, "obtener_store_manual", sin_store)
    monkeypatch.setattr(csat, "completar_json", completar)
    csat.auditar_lote_con_proveedor([{"row_id": "0", "fecha_iso": "2026-12-03T11:00:00"}],
                                    {"model": "m", "api_key": "k"})
    assert enviados and "incidencias_sistema" not in enviados[0][1]["content"].split("Casos:", 1)[1]


def test_proveedor_envia_las_incidencias_del_dia(monkeypatch):
    from utils.auditoria_chats_store import MemoriaAuditoriaStore
    import datetime

    store = MemoriaAuditoriaStore()
    hoy = datetime.date.today().isoformat()
    store.crear_incidencia(dict(INCIDENCIAS[0], fecha_inicio=hoy, fecha_fin=hoy))
    enviados = []
    monkeypatch.setattr(csat, "obtener_store_manual", lambda: store)
    monkeypatch.setattr(csat, "completar_json", lambda m, c, timeout=60: enviados.append(m) or {"resultados": []})
    csat.auditar_lote_con_proveedor([{"row_id": "0", "fecha_iso": f"{hoy}T11:00:00"}], {"model": "m", "api_key": "k"})
    assert '"He llegado"' in enviados[0][1]["content"].split("Casos:", 1)[1]


def test_reglas_que_no_aplican_se_descartan():
    reglas = csat.normalizar_reglas_ia([
        "Primera respuesta de más de 300 segundos (no aplica aquí, pero hubo inactividad)",
        "Cerró sin confirmar si el usuario seguía en línea",
    ])
    assert reglas == ["Cerró sin confirmar si el usuario seguía en línea"]


def test_instrucciones_piden_solo_reglas_rotas_de_verdad():
    assert "solo las reglas que el agente rompió" in criterios.construir_instrucciones()


def test_verificacion_facial_al_llegar_es_he_llegado_no_captcha():
    assert "verificación facial" in criterios.DEFINICIONES_MOTIVOS["HE LLEGADO"]
    assert "no la verificación facial" in criterios.DEFINICIONES_MOTIVOS["CAPTCHA"]


def test_instrucciones_aclaran_que_el_bot_no_es_el_agente():
    # La transcripción marca «Bot (Alejandro)»; el bot puede llamarse igual que un agente humano.
    texto = criterios.construir_instrucciones()
    assert "«Bot (nombre)»" in texto and "no son del agente" in texto
