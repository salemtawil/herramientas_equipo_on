import random
import re
from datetime import date, datetime, timedelta, timezone

from utils import auditoria_chats_motor as motor
from utils.auditoria_chats_store import MemoriaAuditoriaStore
from utils.ia_chat import IARateLimitError

CLAVES = ["saludo", "comprension", "exactitud", "resolucion", "tono", "tiempos", "cierre"]
BASE_TS = int(datetime(2026, 11, 10, 14, 0, tzinfo=timezone.utc).timestamp())
CONFIG_IA = {"base_url": "https://ia.test/v1", "model": "modelo-prueba", "api_key": "k", "activa": True}


def _resultado(nota=4, satisfaccion="satisfecho", confianza="alta"):
    return {
        "criterios": {clave: nota for clave in CLAVES},
        "nota_global": nota,
        "satisfaccion_cliente": satisfaccion,
        "resuelto": "si",
        "resumen": "Bien.",
        "fortalezas": [],
        "mejoras": [],
        "evidencias": [],
        "confianza": confianza,
    }


def _mensajes(con_agente=True):
    mensajes = [{"id": 1, "message_type": 0, "content": "Hola", "created_at": BASE_TS}]
    if con_agente:
        mensajes.append({"id": 2, "message_type": 1, "content": "Buenos días", "created_at": BASE_TS + 60})
    return mensajes


class ChatwootFalso:
    def __init__(self, conversaciones, sin_agente=()):
        self.conversaciones = conversaciones  # {agente_id: [conversation_id, ...]}
        self.sin_agente = set(sin_agente)
        self.lecturas = []

    def conversaciones_de_agente(self, agente_id, since, until, page=1):
        ids = self.conversaciones.get(agente_id, [])
        pagina = ids[(page - 1) * 25 : page * 25]
        return [{"id": cid, "created_at": BASE_TS + i} for i, cid in enumerate(pagina)]

    def mensajes_de_conversacion(self, conversation_id, max_paginas=5):
        self.lecturas.append(conversation_id)
        return _mensajes(con_agente=conversation_id not in self.sin_agente)

    def url_conversacion(self, conversation_id):
        return f"https://chat.test/c/{conversation_id}"


AGENTES = [{"id": 1, "nombre": "Ana Pérez", "turno": "Mañana"}, {"id": 2, "nombre": "Luis Gómez", "turno": "Tarde"}]


def _crear(store, chats_por_agente=3, agentes=AGENTES, pauta_version="1"):
    return motor.crear_lote(
        store,
        pauta_version=pauta_version,
        since=date(2026, 11, 9),
        until=date(2026, 11, 15),
        alcance="todos",
        detalle={},
        chats_por_agente=chats_por_agente,
        agentes=agentes,
        config_ia=CONFIG_IA,
    )


def _ia_ok(monkeypatch, resultado=None):
    monkeypatch.setattr(motor, "completar_json", lambda mensajes, config, **k: resultado or _resultado())


def _correr(store, lote_id, chatwoot, rng=None, maximo=200):
    pasos = []
    for _ in range(maximo):
        paso = motor.ejecutar_paso(store, lote_id, chatwoot, CONFIG_IA, rng=rng or random.Random(0))
        pasos.append(paso)
        if paso["accion"] in ("fin", "espera", "configuracion") or paso["estado"] == "limite_diario":
            break
    return pasos


def test_rango_semana_anterior():
    assert motor.rango_semana_anterior(date(2026, 11, 19), "America/Caracas") == (date(2026, 11, 9), date(2026, 11, 15))
    assert motor.rango_semana_anterior(date(2026, 11, 16), "America/Caracas") == (date(2026, 11, 9), date(2026, 11, 15))


def test_resolver_agentes_por_turno_y_aviso_sin_cruce():
    agentes_chatwoot = [{"id": 1, "name": "Ana Perez"}, {"id": 2, "name": "Luis Gómez"}, {"id": 3, "name": "Eva"}]
    turnos = {"Mañana": ["Ana Pérez", "Nadie Existe"], "Tarde": ["Luis Gómez"]}
    agentes, avisos = motor.resolver_agentes("turno", {"turno": "Mañana"}, agentes_chatwoot, turnos)
    assert agentes == [{"id": 1, "nombre": "Ana Perez", "turno": "Mañana"}]
    assert avisos == ["Nadie Existe"]

    todos, _ = motor.resolver_agentes("todos", {}, agentes_chatwoot, turnos)
    assert [a["id"] for a in todos] == [1, 2, 3]
    assert todos[2]["turno"] is None

    elegidos, _ = motor.resolver_agentes("agentes", {"agentes": ["2"]}, agentes_chatwoot, turnos)
    assert elegidos == [{"id": 2, "nombre": "Luis Gómez", "turno": "Tarde"}]


def test_crear_lote_limita_chats_y_guarda_datos():
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=5000)
    assert lote["chats_por_agente"] == motor.TOPE_TODOS_LOS_CHATS
    assert lote["estado"] == "muestreando"
    assert lote["modelo"] == "modelo-prueba"
    assert lote["pauta_version"] == "1"
    assert lote["since"] < lote["until"]


def test_lote_completo_dos_agentes(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store)
    chatwoot = ChatwootFalso({1: [11, 12, 13, 14], 2: [21, 22, 23, 24]})
    pasos = _correr(store, lote["id"], chatwoot)

    assert pasos[-1]["accion"] == "fin"
    chats = store.listar_chats(lote["id"])
    assert len(chats) == 6
    assert all(c["estado"] == "auditado" for c in chats)
    assert all(not c.get("transcripcion_tmp") for c in chats)
    assert store.obtener_lote(lote["id"])["estado"] == "completado"
    assert pasos[-1]["progreso"] == {"total": 6, "auditados": 6, "errores": 0, "pendientes": 0}


def test_muestreo_excluye_ya_auditados_y_sin_mensajes_de_agente(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    previo = _crear(store, agentes=AGENTES[:1])
    store.insertar_chats([{"batch_id": previo["id"], "conversation_id": 11, "agente_id": 1, "estado": "auditado"}])
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1])
    chatwoot = ChatwootFalso({1: [11, 12, 13, 14]}, sin_agente={12})
    _correr(store, lote["id"], chatwoot)

    chats = store.listar_chats(lote["id"])
    auditados = sorted(c["conversation_id"] for c in chats if c["estado"] == "auditado")
    assert auditados == [13, 14]
    assert 11 not in [c["conversation_id"] for c in chats]
    assert [c["estado"] for c in chats if c["conversation_id"] == 12] == ["descartado"]


def test_agente_con_menos_chats_que_n(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=5)
    pasos = _correr(store, lote["id"], ChatwootFalso({1: [11], 2: []}))
    assert pasos[-1]["accion"] == "fin"
    assert pasos[-1]["progreso"]["total"] == 1
    muestreados = store.obtener_lote(lote["id"])["agentes_muestreados"]
    assert {m["id"]: m["elegidos"] for m in muestreados} == {1: 1, 2: 0}


def test_json_invalido_reintenta_una_vez_y_luego_error(monkeypatch):
    llamadas = []

    def ia_mala(mensajes, config, **k):
        llamadas.append(1)
        return {"nota_global": 9}

    monkeypatch.setattr(motor, "completar_json", ia_mala)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    pasos = _correr(store, lote["id"], ChatwootFalso({1: [11]}))

    chat = store.listar_chats(lote["id"])[0]
    assert len(llamadas) == 2
    assert chat["estado"] == "error"
    assert chat["por_revisar"] is True
    assert chat["ia_error"]
    assert not chat.get("transcripcion_tmp")
    assert store.obtener_lote(lote["id"])["estado"] == "con_errores"
    assert pasos[-1]["progreso"]["errores"] == 1


def test_429_minuto_devuelve_espera_y_no_pierde_fila(monkeypatch):
    def ia_limitada(mensajes, config, **k):
        raise IARateLimitError("minuto", esperar_segundos=9, diario=False)

    monkeypatch.setattr(motor, "completar_json", ia_limitada)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    pasos = _correr(store, lote["id"], ChatwootFalso({1: [11]}))

    assert pasos[-1]["accion"] == "espera"
    assert pasos[-1]["esperar_segundos"] == 9
    chat = store.listar_chats(lote["id"])[0]
    assert chat["estado"] == "leido"
    assert chat["transcripcion_tmp"]


def test_429_diario_pone_lote_en_limite_diario_y_se_retoma(monkeypatch):
    def ia_sin_cupo(mensajes, config, **k):
        raise IARateLimitError("día", esperar_segundos=3600, diario=True)

    monkeypatch.setattr(motor, "completar_json", ia_sin_cupo)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    chatwoot = ChatwootFalso({1: [11]})
    pasos = _correr(store, lote["id"], chatwoot)
    assert pasos[-1]["estado"] == "limite_diario"
    assert pasos[-1]["esperar_segundos"] == 0

    _ia_ok(monkeypatch)
    pasos = _correr(store, lote["id"], chatwoot)
    assert pasos[-1]["accion"] == "fin"
    assert store.listar_chats(lote["id"])[0]["estado"] == "auditado"


def test_ia_desactivada_no_toca_filas_leidas():
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    chatwoot = ChatwootFalso({1: [11]})
    sin_ia = dict(CONFIG_IA, api_key="", activa=False)
    paso = None
    for _ in range(10):
        paso = motor.ejecutar_paso(store, lote["id"], chatwoot, sin_ia, rng=random.Random(0))
        if paso["accion"] == "configuracion":
            break
    assert paso["accion"] == "configuracion"
    assert "AUDITORIA_CHATS_AI_API_KEY" in paso["mensaje"]
    assert store.listar_chats(lote["id"])[0]["estado"] == "leido"


def test_muestra_control_10_por_ciento_minimo_uno(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=5)
    _correr(store, lote["id"], ChatwootFalso({1: list(range(100, 110)), 2: list(range(200, 210))}), rng=random.Random(1))
    chats = store.listar_chats(lote["id"])
    control = [c for c in chats if c.get("motivo_revision") == "control"]
    assert len(chats) == 10
    assert len(control) == 1
    assert all(c["por_revisar"] for c in control)


def test_marcados_no_entran_en_control(monkeypatch):
    _ia_ok(monkeypatch, _resultado(nota=2, satisfaccion="insatisfecho"))
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1])
    _correr(store, lote["id"], ChatwootFalso({1: [11, 12]}))
    motivos = [c.get("motivo_revision") for c in store.listar_chats(lote["id"])]
    assert motivos == ["marcado", "marcado"]


def test_fila_procesando_abandonada_se_recupera(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    chatwoot = ChatwootFalso({1: [11]})
    motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))  # muestreo
    chat = store.listar_chats(lote["id"])[0]
    hace_5_min = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    store.chats[chat["id"]].update(estado="procesando", updated_at=hace_5_min)

    pasos = _correr(store, lote["id"], chatwoot)
    assert pasos[-1]["accion"] == "fin"
    assert store.obtener_chat(chat["id"])["estado"] == "auditado"


def test_nota_efectiva_y_resumen():
    assert motor.nota_efectiva({"ia_nota": 3, "nota_final": None}) == 3
    assert motor.nota_efectiva({"ia_nota": 3, "nota_final": 5}) == 5
    chats = [
        {"agente_id": 1, "agente_nombre": "Ana", "estado": "revisado", "ia_nota": 2, "nota_final": 4,
         "ia_satisfaccion": "insatisfecho", "satisfaccion_final": "satisfecho", "por_revisar": True},
        {"agente_id": 1, "agente_nombre": "Ana", "estado": "auditado", "ia_nota": 4, "nota_final": None,
         "ia_satisfaccion": "neutral", "por_revisar": False},
        {"agente_id": 1, "agente_nombre": "Ana", "estado": "descartado"},
    ]
    resumen = motor.resumen_por_agente(chats)
    assert resumen == [
        {"agente_id": 1, "agente_nombre": "Ana", "chats": 2, "nota_ia_media": 3.0, "nota_efectiva_media": 4.0,
         "pct_satisfechos": 50.0, "por_revisar": 0, "revisados": 1, "errores": 0,
         "qa_media": None, "estados": {"aprobado": 0, "necesita_mejorar": 0, "no_aprobado": 0, "pendiente": 0}}
    ]


def test_historial_semanal():
    chats = [
        {"agente_id": 1, "agente_nombre": "Ana", "estado": "auditado", "ia_nota": 4,
         "conversacion_fecha": "2026-11-10T14:00:00+00:00"},
        {"agente_id": 1, "agente_nombre": "Ana", "estado": "revisado", "ia_nota": 2, "nota_final": 3,
         "conversacion_fecha": "2026-11-12T14:00:00+00:00"},
        {"agente_id": 1, "agente_nombre": "Ana", "estado": "auditado", "ia_nota": 5,
         "conversacion_fecha": "2026-11-17T14:00:00+00:00"},
    ]
    filas = motor.historial_semanal(chats, "America/Caracas")
    assert filas == [
        {"agente_id": 1, "agente_nombre": "Ana", "semana": "2026-11-09", "chats": 2,
         "nota_efectiva_media": 3.5, "pct_revisado": 50.0, "qa_media": None},
        {"agente_id": 1, "agente_nombre": "Ana", "semana": "2026-11-16", "chats": 1,
         "nota_efectiva_media": 5.0, "pct_revisado": 0.0, "qa_media": None},
    ]


def test_filas_csv():
    lote = {"id": "l1"}
    chats = [
        {"conversation_id": 11, "agente_nombre": "Ana", "turno": "Mañana", "conversacion_fecha": "2026-11-10T14:00:00+00:00",
         "estado": "auditado", "ia_nota": 4, "ia_satisfaccion": "satisfecho",
         "ia_resultado": dict(_resultado(), resumen="Bien hecho"), "nota_final": None},
        {"conversation_id": 12, "estado": "descartado"},
    ]
    columnas, filas = motor.filas_csv(lote, chats, url_conversacion=lambda cid: f"https://c/{cid}")
    assert columnas[:3] == ["Conversación", "Enlace", "Agente"]
    assert len(filas) == 1
    assert filas[0][0] == 11 and filas[0][1] == "https://c/11"
    assert "Bien hecho" in filas[0]


# ---------------------------------------------------------------------------
# Correcciones de la revisión final
# ---------------------------------------------------------------------------


class StoreConCarrera(MemoriaAuditoriaStore):
    """Simula que otra pestaña se lleva la fila 'leido' justo antes de tomarla."""

    def __init__(self):
        super().__init__()
        self.robar_leido = False

    def tomar_siguiente(self, lote_id, estados, nuevo_estado):
        if self.robar_leido and estados == ("leido",):
            self.robar_leido = False
            for chat in self.chats.values():
                if chat.get("batch_id") == lote_id and chat.get("estado") == "leido":
                    chat["estado"] = "procesando"
            return None
        return super().tomar_siguiente(lote_id, estados, nuevo_estado)


def test_paso_no_devuelve_none_si_otra_pestana_tomo_el_leido(monkeypatch):
    _ia_ok(monkeypatch)
    store = StoreConCarrera()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    chatwoot = ChatwootFalso({1: [11]})
    motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))  # muestreo
    motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))  # lectura
    store.robar_leido = True
    paso = motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))
    assert isinstance(paso, dict)
    assert paso["accion"] == "espera"


def test_muestreo_no_repite_agente_ya_muestreado_por_otra_pestana():
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1])
    foto_vieja = store.obtener_lote(lote["id"])
    chatwoot = ChatwootFalso({1: [11, 12, 13, 14, 15, 16]})
    motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))
    motor._muestrear_agente(store, foto_vieja, AGENTES[0], chatwoot, random.Random(5))
    assert len(store.listar_chats(lote["id"])) == 2


class ChatwootConBordes(ChatwootFalso):
    """Página 1 solo con chats fuera del rango; página 2 con chats dentro."""

    def conversaciones_de_agente(self, agente_id, since, until, page=1):
        if page == 1:
            return [{"id": 900 + i, "created_at": since - 3600} for i in range(3)]
        if page == 2:
            return [{"id": 11, "created_at": since + 60}, {"id": 12, "created_at": until + 60}]
        return []


def test_muestreo_filtra_rango_y_sigue_paginando(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=5, agentes=AGENTES[:1])
    motor.ejecutar_paso(store, lote["id"], ChatwootConBordes({}), CONFIG_IA, rng=random.Random(0))
    assert [c["conversation_id"] for c in store.listar_chats(lote["id"])] == [11]


def test_control_no_se_duplica_tras_reintentar(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=5)
    chatwoot = ChatwootFalso({1: list(range(100, 110)), 2: list(range(200, 210))})
    _correr(store, lote["id"], chatwoot, rng=random.Random(1))
    sin_control = [c for c in store.listar_chats(lote["id"]) if c.get("motivo_revision") != "control"]
    store.actualizar_chat(sin_control[0]["id"], {"estado": "pendiente", "intentos": 0})
    store.actualizar_lote(lote["id"], {"estado": "auditando"})
    _correr(store, lote["id"], chatwoot, rng=random.Random(2))
    control = [c for c in store.listar_chats(lote["id"]) if c.get("motivo_revision") == "control"]
    assert len(control) == 1


def test_filas_csv_neutraliza_formulas():
    chats = [
        {"conversation_id": 11, "agente_nombre": "=cmd", "estado": "revisado", "comentario_revisor": "+SUMA(A1)",
         "ia_resultado": {"resumen": "@HYPERLINK(\"x\")", "criterios": {}}, "revisor": "-1"},
    ]
    _, filas = motor.filas_csv({}, chats)
    fila = filas[0]
    assert "'=cmd" in fila
    assert "'+SUMA(A1)" in fila
    assert "'@HYPERLINK(\"x\")" in fila
    assert "'-1" in fila
    assert fila[0] == 11


def test_error_de_configuracion_no_gasta_los_chats(monkeypatch):
    from utils.ia_chat import IAConfigError

    def ia_sin_modelo(mensajes, config, **k):
        raise IAConfigError("El modelo no existe.")

    monkeypatch.setattr(motor, "completar_json", ia_sin_modelo)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1])
    pasos = _correr(store, lote["id"], ChatwootFalso({1: [11, 12]}))
    assert pasos[-1]["accion"] == "configuracion"
    assert "El modelo no existe." in pasos[-1]["mensaje"]
    assert all(c["estado"] in ("leido", "pendiente") for c in store.listar_chats(lote["id"]))
    assert all(int(c.get("intentos") or 0) == 0 for c in store.listar_chats(lote["id"]))


class ChatwootConBandejas(ChatwootFalso):
    def __init__(self):
        super().__init__({})
        self.inbox_ids = []

    def conversaciones_de_agente(self, agente_id, since, until, page=1, inbox_ids=None):
        self.inbox_ids.append(inbox_ids)
        if page > 1:
            return []
        return [
            {"id": 11, "created_at": BASE_TS, "inbox_id": 3},
            {"id": 12, "created_at": BASE_TS, "inbox_id": 9},  # bandeja de llamadas
        ]


def test_muestreo_usa_solo_las_bandejas_del_lote(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = motor.crear_lote(
        store, since=date(2026, 11, 9), until=date(2026, 11, 15), alcance="agentes",
        detalle={"agentes": ["1"], "bandejas": [3]}, chats_por_agente=5, agentes=AGENTES[:1], config_ia=CONFIG_IA,
    )
    chatwoot = ChatwootConBandejas()
    motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))
    assert chatwoot.inbox_ids[0] == [3]
    assert [c["conversation_id"] for c in store.listar_chats(lote["id"])] == [11]


def test_error_temporal_espera_sin_gastar_intentos(monkeypatch):
    from utils.ia_chat import IATemporalError

    def ia_saturada(mensajes, config, **k):
        raise IATemporalError("Alta demanda.", esperar_segundos=30)

    monkeypatch.setattr(motor, "completar_json", ia_saturada)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    pasos = _correr(store, lote["id"], ChatwootFalso({1: [11]}))
    chat = store.listar_chats(lote["id"])[0]
    assert pasos[-1]["accion"] == "espera" and pasos[-1]["esperar_segundos"] == 30
    assert chat["estado"] == "leido" and int(chat.get("intentos") or 0) == 0


# ---------------------------------------------------------------------------
# Modelo de respaldo
# ---------------------------------------------------------------------------

CONFIG_CON_RESPALDO = dict(CONFIG_IA, model="principal", model_respaldo="respaldo")


def _ia_por_modelo(monkeypatch, comportamiento):
    """comportamiento: {modelo: excepción o None (=responde bien)}."""
    llamados = []

    def ia(mensajes, config, **k):
        llamados.append(config["model"])
        error = comportamiento.get(config["model"])
        if error:
            raise error
        return _resultado()

    monkeypatch.setattr(motor, "completar_json", ia)
    return llamados


def _auditar_un_chat(config):
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    chatwoot = ChatwootFalso({1: [11]})
    pasos = [motor.ejecutar_paso(store, lote["id"], chatwoot, config, rng=random.Random(0)) for _ in range(3)]
    return store, lote, pasos


def test_respaldo_audita_si_el_principal_esta_saturado(monkeypatch):
    from utils.ia_chat import IATemporalError

    llamados = _ia_por_modelo(monkeypatch, {"principal": IATemporalError("503")})
    store, lote, pasos = _auditar_un_chat(CONFIG_CON_RESPALDO)
    chat = store.listar_chats(lote["id"])[0]
    assert llamados == ["principal", "respaldo"]
    assert chat["estado"] == "auditado"
    assert chat["ia_resultado"]["modelo"] == "respaldo"


def test_respaldo_suma_cupo_cuando_el_principal_agoto_el_dia(monkeypatch):
    llamados = _ia_por_modelo(monkeypatch, {"principal": IARateLimitError("día", diario=True)})
    store, lote, _ = _auditar_un_chat(CONFIG_CON_RESPALDO)
    assert llamados == ["principal", "respaldo"]
    assert store.listar_chats(lote["id"])[0]["estado"] == "auditado"


def test_limite_diario_solo_si_ambos_modelos_lo_agotaron(monkeypatch):
    from utils.ia_chat import IATemporalError

    _ia_por_modelo(monkeypatch, {"principal": IARateLimitError("día", diario=True), "respaldo": IATemporalError("503")})
    store, lote, pasos = _auditar_un_chat(CONFIG_CON_RESPALDO)
    assert pasos[-1]["accion"] == "espera"
    assert store.obtener_lote(lote["id"])["estado"] != "limite_diario"

    _ia_por_modelo(monkeypatch, {"principal": IARateLimitError("día", diario=True), "respaldo": IARateLimitError("día", diario=True)})
    store, lote, pasos = _auditar_un_chat(CONFIG_CON_RESPALDO)
    assert store.obtener_lote(lote["id"])["estado"] == "limite_diario"


def test_error_de_configuracion_no_usa_respaldo(monkeypatch):
    from utils.ia_chat import IAConfigError

    llamados = _ia_por_modelo(monkeypatch, {"principal": IAConfigError("no existe")})
    _, _, pasos = _auditar_un_chat(CONFIG_CON_RESPALDO)
    assert llamados == ["principal"]
    assert pasos[-1]["accion"] == "configuracion"


def test_sin_respaldo_guarda_el_modelo_principal(monkeypatch):
    _ia_por_modelo(monkeypatch, {})
    store, lote, _ = _auditar_un_chat(dict(CONFIG_IA, model="principal"))
    assert store.listar_chats(lote["id"])[0]["ia_resultado"]["modelo"] == "principal"


# ---------------------------------------------------------------------------
# Llamadas, motivo de descarte y forma del chat
# ---------------------------------------------------------------------------


class ChatwootConLlamada(ChatwootFalso):
    def __init__(self, conversaciones, llamadas=(), sin_agente=()):
        super().__init__(conversaciones, sin_agente=sin_agente)
        self.llamadas = set(llamadas)

    def conversaciones_de_agente(self, agente_id, since, until, page=1, inbox_ids=None):
        return [dict(c, inbox_id=7) for c in super().conversaciones_de_agente(agente_id, since, until, page)]

    def mensajes_de_conversacion(self, conversation_id, max_paginas=5):
        if conversation_id in self.llamadas:
            return _mensajes() + [{"id": 3, "message_type": 2, "content_type": "voice_call", "created_at": BASE_TS + 90}]
        return super().mensajes_de_conversacion(conversation_id, max_paginas)


def test_llamada_se_descarta_y_se_reemplaza(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1])
    # 3 conversaciones, 2 llamadas: siempre queda al menos una llamada elegida y la reserva la reemplaza.
    chatwoot = ChatwootConLlamada({1: [11, 12, 13]}, llamadas={11, 12})
    _correr(store, lote["id"], chatwoot, rng=random.Random(3))
    chats = store.listar_chats(lote["id"])
    descartados = [c for c in chats if c["estado"] == "descartado"]
    assert descartados and all(c["detalle"]["motivo_descarte"] == "llamada" for c in descartados)
    assert [c["conversation_id"] for c in chats if c["estado"] == "auditado"] == [13]


def test_sin_respuesta_escrita_tiene_motivo(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    _correr(store, lote["id"], ChatwootConLlamada({1: [11]}, sin_agente={11}))
    chat = store.listar_chats(lote["id"])[0]
    assert chat["estado"] == "descartado"
    assert chat["detalle"]["motivo_descarte"] == "sin_respuesta_escrita"


def test_chat_auditado_guarda_bandeja_y_forma(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    _correr(store, lote["id"], ChatwootConLlamada({1: [11]}))
    chat = store.listar_chats(lote["id"])[0]
    assert chat["estado"] == "auditado"
    assert chat["detalle"]["bandeja_id"] == 7
    assert [m["tipo"] for m in chat["detalle"]["forma"]] == [0, 1]


def test_valoracion_segun_nota_efectiva():
    assert motor.valoracion({"ia_nota": 5}) == "buena"
    assert motor.valoracion({"ia_nota": 4}) == "buena"
    assert motor.valoracion({"ia_nota": 3}) == "regular"
    assert motor.valoracion({"ia_nota": 2}) == "mala"
    assert motor.valoracion({"ia_nota": 2, "nota_final": 4}) == "buena"
    assert motor.valoracion({"estado": "error"}) is None


def _chat_feedback(nota, criterios, fortalezas=(), mejoras=(), **extra):
    chat = {
        "agente_id": 7, "agente_nombre": "LuisM", "estado": "auditado", "ia_nota": nota,
        "ia_resultado": {"criterios": criterios, "fortalezas": list(fortalezas), "mejoras": list(mejoras)},
    }
    chat.update(extra)
    return chat


def test_feedback_por_agente_agrupa_valoraciones_criterios_y_textos():
    base = {"saludo": 5, "comprension": 4, "exactitud": 4, "resolucion": 4, "tono": 5, "tiempos": 3, "cierre": 2}
    chats = [
        _chat_feedback(5, base, fortalezas=["Saluda con cordialidad"], mejoras=["Despedirse"]),
        _chat_feedback(3, dict(base, cierre=1), fortalezas=["saluda con cordialidad"], mejoras=["Confirmar si queda algo"]),
        _chat_feedback(2, dict(base, resolucion=2), estado="revisado", nota_final=2, comentario_revisor="Faltó dar el paso siguiente"),
        {"agente_id": 7, "agente_nombre": "LuisM", "estado": "descartado"},
        {"agente_id": 7, "agente_nombre": "LuisM", "estado": "error", "ia_error": "x"},
    ]
    [fila] = motor.feedback_por_agente(chats)
    assert fila["agente_nombre"] == "LuisM"
    assert fila["auditados"] == 3
    assert fila["valoraciones"] == {"buena": 1, "regular": 1, "mala": 1}
    assert fila["nota_media"] == 3.3
    assert [c["clave"] for c in fila["puntos_fuertes"]] == ["saludo", "tono", "comprension"]
    assert [c["clave"] for c in fila["areas_mejora"]] == ["cierre", "tiempos", "resolucion"]
    assert fila["areas_mejora"][0]["media"] == 1.7
    assert fila["fortalezas"] == ["Saluda con cordialidad"]
    assert fila["mejoras"] == ["Despedirse", "Confirmar si queda algo"]
    assert fila["comentarios"] == ["Faltó dar el paso siguiente"]


# --- Flujo QA-1.1: lectura, clasificación y evaluación ---

import pytest  # noqa: E402

from utils.auditoria_chats_rubrica import CRITERIOS_QA, PAUTA_VERSION_QA  # noqa: E402
from utils.auditoria_chats_store import AuditoriaChatsError  # noqa: E402

MANUAL = [
    {"codigo": c, "titulo": f"Sección {c}", "texto": f"Texto {c}", "orden": i}
    for i, c in enumerate(["1.1.1", "1.1.3", "1.1.8", "1.2.5", "1.4.1", "1.1.5"])
]


def _evaluacion_qa(resultado="cumple", fallas=()):
    return {
        "criterios": {c: {"resultado": resultado, "evidencias": ["m2"], "comentario": "ok"} for c, _, _ in CRITERIOS_QA},
        "fallas_criticas": [{"codigo": f, "evidencias": ["m2"], "descripcion": "x"} for f in fallas],
        "cumplimientos": ["Saluda"],
        "incumplimientos": [],
        "recomendaciones": ["Despedirse"],
        "estado_resolucion": "resuelto",
        "responsabilidad": "agente",
        "satisfaccion_cliente": "satisfecho",
        "resumen": "Bien.",
        "confianza": "alta",
    }


class IAFalsaQA:
    def __init__(self, evaluacion=None):
        self.llamadas = []
        self.evaluacion = evaluacion or _evaluacion_qa()

    def __call__(self, mensajes, config, **kwargs):
        if "FEEDBACK DE CHATS POR AGENTE" in mensajes[0]["content"]:
            self.llamadas.append("resumen_chats")
            chats = [int(n) for n in re.findall(r"^#(\d+)", mensajes[1]["content"], re.M)]
            return {"resumen": "Atiende bien.", "puntos_fuertes": [{"texto": "Cordial", "chats": chats[:1]}],
                    "areas_mejora": [{"texto": "Validar identidad", "chats": chats[-1:]}],
                    "recomendaciones": [{"texto": "Pedir el correo antes de gestionar", "chats": []}]}
        es_evaluacion = "INSTRUCCIONES DE RESPUESTA" in mensajes[0]["content"]
        self.llamadas.append("evaluacion" if es_evaluacion else "clasificacion")
        if es_evaluacion:
            return self.evaluacion
        return _por_tanda(mensajes, {"motivo_principal": "Pausa", "procedimientos": ["P03"], "secciones_extra": ["1.1.5"],
                                     "servicio": "Compinche"})


def _por_tanda(mensajes, clasificacion):
    """La misma clasificación para cada chat si el mensaje trae una tanda de chats."""
    claves = re.findall(r'<chat id="(\d+)">', mensajes[1]["content"])
    return {"chats": {c: clasificacion for c in claves}} if claves else clasificacion


def _store_qa():
    store = MemoriaAuditoriaStore()
    store.guardar_manual("3.0", MANUAL)
    return store


def _correr_contando(store, lote_id, chatwoot, ia, maximo=100):
    for _ in range(maximo):
        antes = len(ia.llamadas)
        paso = motor.ejecutar_paso(store, lote_id, chatwoot, CONFIG_IA, rng=random.Random(0))
        assert len(ia.llamadas) - antes <= 1
        if paso["accion"] in ("fin", "espera", "configuracion") or paso["estado"] == "limite_diario":
            return paso
    raise AssertionError("El lote no terminó")


def test_crear_lote_qa_sin_manual_lanza(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    with pytest.raises(AuditoriaChatsError):
        _crear(MemoriaAuditoriaStore(), pauta_version=PAUTA_VERSION_QA)


def test_lote_qa_completo_clasifica_y_evalua(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    store = _store_qa()
    ia = IAFalsaQA()
    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    assert lote["pauta_version"] == PAUTA_VERSION_QA
    assert lote["alcance_detalle"]["manual_version"] == "3.0"
    paso = _correr_contando(store, lote["id"], ChatwootFalso({1: [101, 102]}), ia)
    assert paso["accion"] == "fin"
    # Los 2 chats se clasifican en una llamada; al final, un resumen del agente.
    assert ia.llamadas == ["clasificacion", "evaluacion", "evaluacion", "resumen_chats"]
    chats = store.listar_chats(lote["id"])
    for chat in chats:
        assert chat["estado"] == "auditado"
        assert chat["ia_qa"] == 100.0 and chat["ia_estado"] == "aprobado" and chat["ia_nota"] is None
        assert chat["ia_resultado"]["pauta_version"] == PAUTA_VERSION_QA
        assert chat["ia_resultado"]["criterios"]["A1"]["evidencias"] == ["m2"]
        assert chat["detalle"]["clasificacion"]["procedimientos"] == ["P03"]
        assert chat["detalle"]["periodo"] == {"desde": None, "hasta": None, "inferido": False}  # mensajes sin remitente
        assert chat["detalle"]["ids"] == ["m1", "m2"]
        assert "primera_respuesta" in chat["detalle"]["metricas"]
        assert chat["transcripcion_tmp"] is None


def test_lote_qa_envia_solo_las_secciones_aplicables(monkeypatch):
    store = _store_qa()
    vistos = []

    def ia(mensajes, config, **kwargs):
        if "INSTRUCCIONES DE RESPUESTA" in mensajes[0]["content"]:
            vistos.append(mensajes[1]["content"])
            return _evaluacion_qa()
        return {"motivo_principal": "Pausa", "procedimientos": ["P03"], "secciones_extra": [], "servicio": "Compinche"}

    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    _correr(store, lote["id"], ChatwootFalso({1: [101]}))
    assert "Texto 1.4.1" in vistos[0] and "Texto 1.1.1" in vistos[0] and "Texto 1.1.5" not in vistos[0]


def test_lote_qa_falla_sospechosa_queda_pendiente_y_por_revisar(monkeypatch):
    store = _store_qa()
    monkeypatch.setattr(motor, "completar_json", IAFalsaQA(_evaluacion_qa(fallas=["CR04"])))
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    _correr(store, lote["id"], ChatwootFalso({1: [101]}))
    [chat] = store.listar_chats(lote["id"])
    assert chat["ia_estado"] == "pendiente" and chat["por_revisar"] is True
    assert chat["ia_resultado"]["fallas_criticas"][0]["estado"] == "sospechosa"


def test_lote_qa_limite_diario_en_clasificacion_no_pierde_fila(monkeypatch):
    store = _store_qa()

    def ia(mensajes, config, **kwargs):
        raise IARateLimitError("Sin cupo diario", diario=True)

    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    pasos = _correr(store, lote["id"], ChatwootFalso({1: [101]}))
    assert pasos[-1]["estado"] == "limite_diario"
    [chat] = store.listar_chats(lote["id"])
    assert chat["estado"] == "leido" and chat["transcripcion_tmp"]


def test_lote_qa_json_invalido_en_evaluacion_reintenta_y_luego_error(monkeypatch):
    store = _store_qa()
    monkeypatch.setattr(motor, "completar_json", IAFalsaQA({"criterios": {}}))
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    _correr(store, lote["id"], ChatwootFalso({1: [101]}))
    [chat] = store.listar_chats(lote["id"])
    assert chat["estado"] == "error" and chat["intentos"] == motor.MAX_INTENTOS_IA


def test_abandonado_con_clasificacion_vuelve_a_clasificado():
    store = _store_qa()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    store.insertar_chats([{"batch_id": lote["id"], "conversation_id": 5, "agente_id": 1, "estado": "procesando"}])
    [chat] = store.listar_chats(lote["id"])
    viejo = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()
    store.chats[chat["id"]].update(
        transcripcion_tmp="[m1 10:00:00] Cliente: hola", detalle={"clasificacion": {"motivo_principal": "x"}}, updated_at=viejo
    )
    motor._recuperar_abandonados(store, store.listar_chats(lote["id"]))
    assert store.obtener_chat(chat["id"])["estado"] == "clasificado"


# --- Resúmenes y exportes QA-1.1 ---


def _chat_qa(qa, ia_estado, criterios=None, **extra):
    criterios = criterios or {c: "cumple" for c, _, _ in CRITERIOS_QA}
    chat = {
        "agente_id": 7, "agente_nombre": "LuisM", "estado": "auditado", "conversation_id": extra.pop("cid", 1),
        "ia_qa": qa, "ia_estado": ia_estado, "ia_satisfaccion": "satisfecho",
        "ia_resultado": {
            "pauta_version": PAUTA_VERSION_QA,
            "criterios": {c: {"resultado": r, "evidencias": [], "comentario": "c"} for c, r in criterios.items()},
            "fallas_criticas": [], "cumplimientos": ["Saluda bien"], "incumplimientos": ["No documenta"],
            "recomendaciones": ["Dejar nota"], "resumen": "R", "estado_resolucion": "resuelto",
        },
        "detalle": {"clasificacion": {"motivo_principal": "Pausa", "procedimientos": ["P03"]}},
    }
    chat.update(extra)
    return chat


def test_qa_y_estado_efectivos():
    assert motor.qa_efectivo({"ia_qa": 80.0}) == 80.0
    assert motor.qa_efectivo({"ia_qa": 80.0, "qa_final": 90.0}) == 90.0
    assert motor.estado_efectivo({"ia_estado": "pendiente", "estado_final": "aprobado"}) == "aprobado"
    assert motor.estado_efectivo({"ia_estado": "necesita_mejorar"}) == "necesita_mejorar"


def test_feedback_por_agente_qa_usa_criterios_corregidos():
    base = {c: "cumple" for c, _, _ in CRITERIOS_QA}
    chats = [
        _chat_qa(100.0, "aprobado", dict(base, F2="no_cumple", E2="parcial")),
        _chat_qa(75.0, "necesita_mejorar", dict(base, F2="no_cumple", B1="no_verificable", E2="no_cumple")),
        _chat_qa(60.0, "pendiente", dict(base, F2="no_cumple", E2="no_cumple"), estado="revisado",
                 qa_final=90.0, estado_final="aprobado", comentario_revisor="Bien resuelto",
                 revision={"criterios": {"E2": "cumple"}, "fallas": {"CR04": "confirmada"}}),
        {"agente_id": 7, "agente_nombre": "LuisM", "estado": "descartado"},
    ]
    [fila] = motor.feedback_por_agente_qa(chats)
    assert fila["auditados"] == 3
    assert fila["qa_media"] == 88.3
    assert fila["estados"] == {"aprobado": 2, "necesita_mejorar": 1, "no_aprobado": 0, "pendiente": 0}
    assert fila["fallas_confirmadas"] == 1
    assert [c["codigo"] for c in fila["areas_mejora"]] == ["F2", "E2"]
    assert fila["areas_mejora"][0]["pct"] == 0.0 and fila["areas_mejora"][1]["pct"] == 50.0
    assert [c["codigo"] for c in fila["puntos_fuertes"]] == ["A1", "A2", "B1"]
    assert [t["texto"] for t in fila["cumplimientos"]] == ["Saluda bien"]
    assert [t["texto"] for t in fila["recomendaciones"]] == ["Dejar nota"]
    assert fila["comentarios"] == ["Bien resuelto"]


def test_feedback_qa_referencia_los_chats_de_cada_area_de_mejora():
    base = {c: "cumple" for c, _, _ in CRITERIOS_QA}
    chats = [
        _chat_qa(90.0, "aprobado", dict(base, E2="parcial"), id="a", cid=101),
        _chat_qa(70.0, "necesita_mejorar", dict(base, E2="no_cumple"), id="b", cid=102),
        _chat_qa(100.0, "aprobado", base, id="c", cid=103),
    ]
    chats[2]["ia_resultado"]["incumplimientos"] = ["no documenta", "Tarda en responder"]
    [fila] = motor.feedback_por_agente_qa(chats)
    [e2] = [c for c in fila["areas_mejora"] if c["codigo"] == "E2"]
    assert e2["chats"] == [{"id": "a", "conversation_id": 101}, {"id": "b", "conversation_id": 102}]
    assert fila["incumplimientos"] == [
        {"texto": "No documenta", "chats": [
            {"id": "a", "conversation_id": 101}, {"id": "b", "conversation_id": 102}, {"id": "c", "conversation_id": 103}]},
        {"texto": "Tarda en responder", "chats": [{"id": "c", "conversation_id": 103}]},
    ]


def test_resumen_e_historial_incluyen_qa():
    chats = [
        _chat_qa(80.0, "necesita_mejorar", conversacion_fecha="2026-11-10T14:00:00+00:00"),
        _chat_qa(90.0, "aprobado", conversacion_fecha="2026-11-11T14:00:00+00:00"),
    ]
    [fila] = motor.resumen_por_agente(chats)
    assert fila["qa_media"] == 85.0 and fila["estados"]["aprobado"] == 1
    [semana] = motor.historial_semanal(chats, "America/Caracas")
    assert semana["qa_media"] == 85.0 and semana["chats"] == 2


def test_filas_csv_qa():
    lote = {"pauta_version": PAUTA_VERSION_QA}
    chat = _chat_qa(80.0, "necesita_mejorar", comentario_revisor="=HYPERLINK(1)")
    columnas, filas = motor.filas_csv(lote, [chat])
    assert "QA IA" in columnas and "Estado IA" in columnas and "A1 Identificación del problema" in columnas
    fila = dict(zip(columnas, filas[0]))
    assert fila["QA IA"] == 80.0 and fila["Estado IA"] == "NECESITA MEJORAR"
    assert fila["Motivo"] == "Pausa" and fila["Procedimientos"] == "P03"
    assert fila["A1 Identificación del problema"] == "Cumple"
    assert fila["Comentario"] == "'=HYPERLINK(1)"


# --- Llamadas de Multiadmin en lotes QA ---

from utils.multiadmin_llamadas import MultiadminLlamadasError  # noqa: E402


def _llamada_ma(record, agente, ticket, puntaje=80.0, ts=BASE_TS, buzon=False):
    return {
        "callId": "compinche1", "recordKey": record, "ticketId": str(ticket), "agentNumber": agente,
        "customerNumber": "+15550001111", "createdAt": ts * 1000, "durationSec": 120,
        "metadata": {"callType": "inbound", "isVoicemail": buzon}, "analytics": {"issueType": "Consulta"},
        "scores": {"overall": puntaje}, "sentiment": {"agent": "positivo", "customer": "neutral"},
    }


class MultiadminFalso:
    def __init__(self, por_dia, falla=False):
        self.por_dia = por_dia  # lista de listas, una por día
        self.falla = falla
        self.dias_pedidos = []
        self.detalles = 0

    def listar_llamadas(self, desde_ms, hasta_ms):
        if self.falla:
            raise MultiadminLlamadasError("Multiadmin respondió 500 al pedir las llamadas.")
        self.dias_pedidos.append((desde_ms, hasta_ms))
        indice = len(self.dias_pedidos) - 1
        return self.por_dia[indice] if indice < len(self.por_dia) else []

    def detalle_llamada(self, call_id, record_key):
        self.detalles += 1
        return {"rubric": {"items": [{"name": "Empatia", "percentScore": 50, "weightPct": 10, "notes": "n"}]},
                "coaching": {"topWins": ["Cordial"], "topImprovements": ["Pasos"], "nextActions": ["Confirmar"]},
                "keyPoints": [], "analytics": {}}


class IAFalsaLlamadas(IAFalsaQA):
    def __call__(self, mensajes, config, **kwargs):
        if "coach de calidad" in mensajes[0]["content"]:
            self.llamadas.append("resumen_llamadas")
            return {"puntos_fuertes": [{"texto": "Cordial", "tickets": [501, 999]}], "areas_mejora": [],
                    "recomendaciones": [], "buzon_voz": None, "resumen": "Bien."}
        return super().__call__(mensajes, config, **kwargs)


def _crear_qa_dos_dias(store):
    return motor.crear_lote(
        store, since=date(2026, 11, 9), until=date(2026, 11, 10), alcance="agentes", detalle={},
        chats_por_agente=1, agentes=AGENTES[:1], config_ia=CONFIG_IA, pauta_version=PAUTA_VERSION_QA,
    )


def _correr_con(store, lote_id, chatwoot, multiadmin, maximo=100):
    pasos = []
    for _ in range(maximo):
        paso = motor.ejecutar_paso(store, lote_id, chatwoot, CONFIG_IA, rng=random.Random(0), multiadmin=multiadmin)
        pasos.append(paso)
        if paso["accion"] in ("fin", "espera", "configuracion"):
            break
    return pasos


def test_lote_qa_trae_llamadas_solo_de_sus_agentes_y_las_resume(monkeypatch):
    store = _store_qa()
    ia = IAFalsaLlamadas()
    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear_qa_dos_dias(store)
    multiadmin = MultiadminFalso([
        [_llamada_ma("r1", "Ana Pérez", 501), _llamada_ma("r2", "Otro Agente", 502)],
        [_llamada_ma("r3", "Ana Pérez", 503, buzon=True)],
    ])
    pasos = _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), multiadmin)
    assert pasos[-1]["accion"] == "fin"
    assert len(multiadmin.dias_pedidos) == 2
    llamadas = store.listar_llamadas(lote["id"])
    assert sorted(l["record_key"] for l in llamadas) == ["r1", "r3"]
    assert all(l["agente_id"] == 1 and l["detalle_ok"] for l in llamadas)
    assert [l["sin_conversacion"] for l in sorted(llamadas, key=lambda l: l["record_key"])] == [False, True]
    final = store.obtener_lote(lote["id"])
    assert final["llamadas_estado"] == "listo"
    assert final["llamadas_sin_emparejar"] == {"Otro Agente": 1}
    assert final["feedback_llamadas"]["1"]["puntos_fuertes"] == [{"texto": "Cordial", "tickets": [501]}]
    assert ia.llamadas.count("resumen_llamadas") == 1
    assert ia.llamadas.index("resumen_llamadas") == len(ia.llamadas) - 1  # el resumen va después de los chats


def test_error_de_multiadmin_no_bloquea_los_chats(monkeypatch):
    store = _store_qa()
    monkeypatch.setattr(motor, "completar_json", IAFalsaLlamadas())
    lote = _crear_qa_dos_dias(store)
    pasos = _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), MultiadminFalso([], falla=True))
    assert pasos[-1]["accion"] == "fin"
    final = store.obtener_lote(lote["id"])
    assert final["llamadas_estado"] == "error" and "500" in final["llamadas_error"]
    assert all(c["estado"] == "auditado" for c in store.listar_chats(lote["id"]))


def test_lote_v1_no_toca_llamadas(monkeypatch):
    store = MemoriaAuditoriaStore()
    _ia_ok(monkeypatch)
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    multiadmin = MultiadminFalso([[_llamada_ma("r1", "Ana Pérez", 501)]])
    _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), multiadmin)
    assert multiadmin.dias_pedidos == [] and store.listar_llamadas(lote["id"]) == []


def test_reiniciar_llamadas_de_un_agente_y_retomar_lote_terminado(monkeypatch):
    store = _store_qa()
    monkeypatch.setattr(motor, "completar_json", IAFalsaLlamadas())
    lote = _crear_qa_dos_dias(store)
    multiadmin = MultiadminFalso([[_llamada_ma("r1", "Ana Pérez", 501)], []])
    _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), multiadmin)
    motor.reiniciar_llamadas(store, lote["id"], agente_id=1)
    reiniciado = store.obtener_lote(lote["id"])
    assert reiniciado["llamadas_estado"] == "trayendo" and "1" not in reiniciado["feedback_llamadas"]
    assert store.listar_llamadas(lote["id"]) == []
    multiadmin.dias_pedidos.clear()
    multiadmin.por_dia = [[_llamada_ma("r1", "Ana Pérez", 501)], []]
    pasos = _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), multiadmin)
    assert pasos[-1]["accion"] == "fin"
    assert store.obtener_lote(lote["id"])["llamadas_estado"] == "listo"
    assert len(store.listar_llamadas(lote["id"])) == 1


def test_emparejamiento_automatico_se_mantiene_entre_dias(monkeypatch):
    store = _store_qa()
    monkeypatch.setattr(motor, "completar_json", IAFalsaLlamadas())
    lote = motor.crear_lote(
        store, since=date(2026, 11, 9), until=date(2026, 11, 10), alcance="agentes", detalle={},
        chats_por_agente=1, agentes=[{"id": 1, "nombre": "Juan", "turno": "Mañana"}], config_ia=CONFIG_IA,
        pauta_version=PAUTA_VERSION_QA,
    )
    multiadmin = MultiadminFalso([
        [_llamada_ma("r1", "Juan Pérez", 501)],
        [_llamada_ma("r2", "Juan Pérez", 502), _llamada_ma("r3", "Juan López", 503)],
    ])
    _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), multiadmin)
    assert sorted(l["record_key"] for l in store.listar_llamadas(lote["id"])) == ["r1", "r2"]
    assert store.emparejamientos()["Juan Pérez"] == {"chatwoot_agente_id": 1, "manual": False}


class MultiadminConDetalleRoto(MultiadminFalso):
    def __init__(self, por_dia, codigo):
        super().__init__(por_dia)
        self.codigo = codigo

    def detalle_llamada(self, call_id, record_key):
        if record_key == "roto":
            raise MultiadminLlamadasError("Multiadmin respondió con error.", status=self.codigo)
        return super().detalle_llamada(call_id, record_key)


def test_detalle_inexistente_de_una_llamada_no_bloquea_las_demas(monkeypatch):
    store = _store_qa()
    monkeypatch.setattr(motor, "completar_json", IAFalsaLlamadas())
    lote = _crear_qa_dos_dias(store)
    multiadmin = MultiadminConDetalleRoto([[_llamada_ma("roto", "Ana Pérez", 501), _llamada_ma("r2", "Ana Pérez", 502)], []], 404)
    pasos = _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), multiadmin)
    assert pasos[-1]["accion"] == "fin"
    assert store.obtener_lote(lote["id"])["llamadas_estado"] == "listo"
    rotas = [l for l in store.listar_llamadas(lote["id"]) if l["record_key"] == "roto"]
    assert rotas[0]["detalle_ok"] is True and rotas[0]["detalle_error"]


def test_reanudar_tras_error_conserva_lo_traido(monkeypatch):
    store = _store_qa()
    monkeypatch.setattr(motor, "completar_json", IAFalsaLlamadas())
    lote = _crear_qa_dos_dias(store)
    multiadmin = MultiadminConDetalleRoto([[_llamada_ma("roto", "Ana Pérez", 501)], []], 503)
    _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), multiadmin)
    assert store.obtener_lote(lote["id"])["llamadas_estado"] == "error"
    pedidos = len(multiadmin.dias_pedidos)
    motor.reanudar_llamadas(store, lote["id"])
    assert store.obtener_lote(lote["id"])["llamadas_estado"] == "detallando"
    multiadmin.codigo = 404
    _correr_con(store, lote["id"], ChatwootFalso({1: [101]}), multiadmin)
    assert len(multiadmin.dias_pedidos) == pedidos  # no vuelve a traer los días
    assert store.obtener_lote(lote["id"])["llamadas_estado"] == "listo"


def test_emparejar_a_mano_mueve_las_llamadas_del_dueno_anterior(monkeypatch):
    store = _store_qa()
    monkeypatch.setattr(motor, "completar_json", IAFalsaLlamadas())
    lote = motor.crear_lote(
        store, since=date(2026, 11, 9), until=date(2026, 11, 9), alcance="agentes", detalle={},
        chats_por_agente=1, agentes=[{"id": 1, "nombre": "Juan", "turno": "M"}, {"id": 2, "nombre": "Pedro", "turno": "M"}],
        config_ia=CONFIG_IA, pauta_version=PAUTA_VERSION_QA,
    )
    multiadmin = MultiadminFalso([[_llamada_ma("r1", "Juan Pérez", 501)]])
    _correr_con(store, lote["id"], ChatwootFalso({1: [101], 2: [102]}), multiadmin)
    assert store.listar_llamadas(lote["id"])[0]["agente_id"] == 1
    motor.emparejar_a_mano(store, lote["id"], "Juan Pérez", 2)
    assert store.listar_llamadas(lote["id"]) == []
    feedback = store.obtener_lote(lote["id"])["feedback_llamadas"]
    assert "1" not in feedback and "2" not in feedback
    multiadmin.dias_pedidos.clear()
    _correr_con(store, lote["id"], ChatwootFalso({1: [101], 2: [102]}), multiadmin)
    assert store.listar_llamadas(lote["id"])[0]["agente_id"] == 2


# --- Respaldo de la IA dentro del tiempo máximo de Vercel ---

from utils.ia_chat import IATemporalError  # noqa: E402

CONFIG_RESPALDO = dict(CONFIG_IA, model="principal", model_respaldo="respaldo")


def test_llamar_ia_reparte_el_tiempo_para_que_entre_el_respaldo(monkeypatch):
    llamadas = []

    def ia(mensajes, config, timeout=60):
        llamadas.append((config["model"], timeout))
        if config["model"] == "principal":
            raise IATemporalError("El proveedor de IA está saturado o con fallos (503).")
        return {"ok": True}

    monkeypatch.setattr(motor, "completar_json", ia)
    datos, modelo = motor._llamar_ia([], CONFIG_RESPALDO)
    assert modelo == "respaldo" and datos == {"ok": True}
    assert [m for m, _ in llamadas] == ["principal", "respaldo"]
    assert sum(t for _, t in llamadas) <= motor.PRESUPUESTO_IA_SEGUNDOS < 60


def test_sin_respaldo_usa_todo_el_presupuesto(monkeypatch):
    tiempos = []
    monkeypatch.setattr(motor, "completar_json", lambda m, c, timeout=60: tiempos.append(timeout) or {"ok": 1})
    motor._llamar_ia([], CONFIG_IA)
    assert tiempos == [motor.PRESUPUESTO_IA_SEGUNDOS]


def test_si_fallan_ambos_el_mensaje_nombra_los_dos_modelos(monkeypatch):
    def ia(mensajes, config, timeout=60):
        if config["model"] == "principal":
            raise IATemporalError("El proveedor de IA está saturado o con fallos (503); se reintentará en 30 s.")
        raise IARateLimitError("Límite diario de la IA alcanzado; retoma mañana.", diario=True)

    monkeypatch.setattr(motor, "completar_json", ia)
    try:
        motor._llamar_ia([], CONFIG_RESPALDO)
    except IARateLimitError as exc:
        assert not exc.diario
        assert "principal" in str(exc) and "respaldo" in str(exc) and "503" in str(exc)
    else:
        raise AssertionError("Debía fallar")


# --- Lotes con la rúbrica del manual activo ---

from test_auditoria_pauta import MANUAL_MD  # noqa: E402

from utils import auditoria_pauta as pautas  # noqa: E402
from utils.auditoria_chats_manual import secciones_desde_archivo  # noqa: E402


def _store_manual():
    pautas._CACHE_RUBRICAS.clear()
    store = MemoriaAuditoriaStore()
    store.guardar_manual("v9", secciones_desde_archivo("m.md", MANUAL_MD.encode("utf-8")))
    store.registrar_version_manual("v9", "m.md", 20, 2000)
    store.activar_version_manual("v9")
    return store


def _evaluacion_manual(**cambios):
    verificaciones = {c: {"resultado": "cumple", "evidencias": ["m2"], "comentario": "ok"}
                      for c in ("R01.V1", "R01.V2", "R02.V1", "R02.V2", "R02.V3", "R03.V1")}
    for codigo, resultado in cambios.items():
        verificaciones[codigo.replace("_", ".")]["resultado"] = resultado
    return {"verificaciones": verificaciones, "incidentes": [], "falta_evidencia_esencial": False,
            "cumplimientos": ["Saluda"], "incumplimientos": [], "recomendaciones": ["Validar antes"],
            "estado_resolucion": "resuelto", "responsabilidad": "agente", "satisfaccion_cliente": "satisfecho",
            "resumen": "Bien.", "confianza": "alta"}


def test_lote_con_manual_activo_usa_su_rubrica(monkeypatch):
    store = _store_manual()
    vistos = []

    def ia(mensajes, config, **kwargs):
        if "INSTRUCCIONES DE RESPUESTA" in mensajes[0]["content"]:
            vistos.append(mensajes)
            return _evaluacion_manual(R02_V1="parcial")
        vistos.append(mensajes)
        return {"motivo_principal": "Captcha", "secciones_extra": ["6.3", "5.1"], "servicio": "Compinche"}

    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=pautas.PAUTA_MANUAL)
    assert lote["pauta_version"] == pautas.PAUTA_MANUAL
    assert lote["alcance_detalle"]["manual_version"] == "v9"
    assert [c["codigo"] for c in lote["alcance_detalle"]["rubrica"]["criterios"]] == ["R01", "R02", "R03"]
    assert motor.es_lote_qa(lote)

    _correr(store, lote["id"], ChatwootFalso({1: [101]}))
    clasificacion, evaluacion = vistos[:2]  # después viene el resumen del agente
    assert "6.3 CAPTCHA" in clasificacion[0]["content"] and "5.1" not in clasificacion[0]["content"]
    assert "R02.V3" in evaluacion[0]["content"] and "### 6.3 CAPTCHA" in evaluacion[1]["content"]

    chat = store.listar_chats(lote["id"])[0]
    assert chat["detalle"]["clasificacion"]["secciones_extra"] == ["6.3"]
    assert chat["ia_qa"] == 91.67 and chat["ia_estado"] == "excelente"
    assert chat["ia_resultado"]["pauta_version"] == pautas.PAUTA_MANUAL
    assert chat["ia_resultado"]["pct_verificable"] == 100.0
    assert pautas.pauta_de_lote(lote).requiere_revision(chat["ia_resultado"]) is False

    pauta = pautas.pauta_de_lote(lote)
    fila = motor.feedback_por_agente_qa([chat], pauta)[0]
    assert fila["estados"]["excelente"] == 1
    r02 = next(c for c in fila["puntos_fuertes"] if c["codigo"] == "R02")
    assert r02["pct"] == 83.3 and r02["etiqueta"] == "Gestión"
    columnas, filas = motor.filas_csv(lote, [chat])
    assert "Nota IA" in columnas and "R02 V1 · Valida." in columnas
    assert filas[0][columnas.index("R02 V1 · Valida.")] == "Cumple parcialmente"
    assert filas[0][columnas.index("Estado IA")] == "Excelente"


def test_lote_con_manual_sin_rubrica_sigue_con_qa(monkeypatch):
    pautas._CACHE_RUBRICAS.clear()
    lote = _crear(_store_qa(), chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    assert lote["pauta_version"] == PAUTA_VERSION_QA and "rubrica" not in lote["alcance_detalle"]


# ---------------------------------------------------------------------------
# Lotes de chats específicos
# ---------------------------------------------------------------------------


class ChatwootConDetalle(ChatwootFalso):
    def __init__(self, asignados):
        super().__init__({})
        self.asignados = asignados  # {conversation_id: (agente_id, nombre) | None}

    def conversacion(self, conversation_id):
        if conversation_id not in self.asignados:
            raise RuntimeError("Chatwoot respondio 404")
        asignado = self.asignados[conversation_id]
        meta = {"assignee": {"id": asignado[0], "name": asignado[1]}} if asignado else {}
        return {"id": conversation_id, "created_at": BASE_TS + conversation_id, "inbox_id": 7, "meta": meta}


def test_ids_de_conversaciones_acepta_enlaces_numeros_y_almohadilla():
    texto = (
        "https://chat.test/app/accounts/2/conversations/123\n"
        "#456, 789 https://chat.test/app/accounts/2/conversations/123?x=1 hola"
    )
    ids, invalidos = motor.ids_de_conversaciones(texto)
    assert ids == [123, 456, 789]
    assert invalidos == ["hola"]


def test_lote_especifico_audita_solo_los_chats_pedidos(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    store = _store_qa()
    ia = IAFalsaQA()
    monkeypatch.setattr(motor, "completar_json", ia)
    # 300 ya se auditó en otro lote: no se repite.
    store.insertar_chats([{"batch_id": "otro", "conversation_id": 300, "agente_id": 1, "estado": "auditado"}])
    lote = motor.crear_lote_especificos(
        store, conversaciones=[101, 102, 200, 300, 404], config_ia=CONFIG_IA, pauta_version=PAUTA_VERSION_QA,
        en_cola=True, bandejas_nombres={"7": "WhatsApp"},
    )
    assert lote["alcance"] == "especificos" and lote["en_cola"] is True
    assert lote["llamadas_estado"] == "omitido"
    assert lote["etiqueta"] == "Chats específicos · 5 chats"

    chatwoot = ChatwootConDetalle({101: (1, "Ana Pérez"), 102: (2, "Luis Gómez"), 200: None, 300: (1, "Ana Pérez")})
    paso = _correr_contando(store, lote["id"], chatwoot, ia)
    assert paso["accion"] == "fin"

    chats = store.listar_chats(lote["id"])
    assert sorted((c["conversation_id"], c["agente_id"], c["agente_nombre"]) for c in chats) == [
        (101, 1, "Ana Pérez"), (102, 2, "Luis Gómez")
    ]
    assert all(c["estado"] == "auditado" for c in chats)
    lote = store.obtener_lote(lote["id"])
    assert sorted(a["id"] for a in lote["agentes"]) == [1, 2]
    assert lote["since"] == BASE_TS + 101 and lote["until"] == BASE_TS + 102
    omitidos = {o["id"]: o["motivo"] for o in lote["alcance_detalle"]["omitidos"]}
    assert omitidos == {200: "sin agente asignado", 300: "ya se auditó en otro lote", 404: "no se pudo leer en Chatwoot"}


def test_lote_qa_descarta_chats_sin_interaccion_con_el_agente_y_repone(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    store = _store_qa()
    ia = IAFalsaQA()
    monkeypatch.setattr(motor, "completar_json", ia)
    bot = {"id": 2, "name": "Alejandro", "type": "agent_bot"}

    class ChatwootConBot(ChatwootFalso):
        def mensajes_de_conversacion(self, conversation_id, max_paginas=5):
            self.lecturas.append(conversation_id)
            if conversation_id == 101:  # el cliente solo habló con el bot; la agente escribe y nadie responde
                ana = {"id": 1, "name": "Ana Pérez", "type": "user"}
                return [
                    {"id": 1, "message_type": 0, "content": "Hola", "created_at": BASE_TS},
                    {"id": 2, "message_type": 1, "content": "Hola, te ayudo", "created_at": BASE_TS + 5, "sender": bot},
                    {"id": 3, "message_type": 1, "content": "Hola, ¿sigues?", "created_at": BASE_TS + 90, "sender": ana},
                ]
            return _mensajes()

    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    paso = _correr_contando(store, lote["id"], ChatwootConBot({1: [101, 102]}), ia)
    assert paso["accion"] == "fin"
    chats = {c["conversation_id"]: c for c in store.listar_chats(lote["id"])}
    assert chats[101]["estado"] == "descartado"
    assert chats[101]["detalle"]["motivo_descarte"] == "sin_interaccion"
    assert chats[102]["estado"] == "auditado"


def test_lote_todos_los_chats_audita_todo_lo_del_periodo(monkeypatch):
    _ia_ok(monkeypatch)
    monkeypatch.setattr(motor, "PAGINAS_POR_CONTEO", 2)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente="todos", agentes=AGENTES[:1])
    assert lote["chats_por_agente"] == motor.TOPE_TODOS_LOS_CHATS
    assert lote["alcance_detalle"]["todos_los_chats"] is True
    assert "todos los chats" in lote["etiqueta"]

    ids = list(range(1000, 1000 + 25 * 12))  # 12 páginas: se listan en varios pasos de 2 páginas
    chatwoot = ChatwootFalso({1: ids})
    pasos = 0
    while store.obtener_lote(lote["id"])["estado"] == "muestreando":
        motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))
        pasos += 1
    assert pasos == 7  # 6 tramos con chats y uno que confirma que no quedan páginas
    assert sorted(c["conversation_id"] for c in store.listar_chats(lote["id"])) == ids
    assert store.obtener_lote(lote["id"])["agentes_muestreados"][0]["elegidos"] == len(ids)


def test_lote_todos_los_chats_respeta_el_tope(monkeypatch):
    _ia_ok(monkeypatch)
    monkeypatch.setattr(motor, "TOPE_TODOS_LOS_CHATS", 30)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente="todos", agentes=AGENTES[:1])
    motor.ejecutar_paso(store, lote["id"], ChatwootFalso({1: list(range(1000, 1100))}), CONFIG_IA, rng=random.Random(0))
    assert len(store.listar_chats(lote["id"])) == 30
    assert store.obtener_lote(lote["id"])["estado"] == "auditando"


def test_lote_con_cantidad_propia_por_agente(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    agentes = [dict(AGENTES[0], chats=1), dict(AGENTES[1], chats=3)]
    lote = _crear(store, chats_por_agente=2, agentes=agentes)
    chatwoot = ChatwootFalso({1: list(range(1000, 1010)), 2: list(range(2000, 2010))})
    for _ in range(2):
        motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))
    por_agente = {}
    for c in store.listar_chats(lote["id"]):
        por_agente[c["agente_id"]] = por_agente.get(c["agente_id"], 0) + 1
    assert por_agente == {1: 1, 2: 3}


def test_lote_con_cantidad_grande_de_un_agente_lista_todo_el_periodo():
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=2, agentes=[dict(AGENTES[0], chats=motor.CHATS_POR_AGENTE_MAX + 1)])
    assert lote["alcance_detalle"]["periodo_completo"] is True


def test_lote_todos_los_chats_salta_los_ya_auditados(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    previo = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    store.insertar_chats([{"batch_id": previo["id"], "conversation_id": 1000, "agente_id": 1, "estado": "auditado"}])
    lote = _crear(store, chats_por_agente="todos", agentes=AGENTES[:1])
    motor.ejecutar_paso(store, lote["id"], ChatwootFalso({1: [1000, 1001, 1002]}), CONFIG_IA, rng=random.Random(0))
    assert sorted(c["conversation_id"] for c in store.listar_chats(lote["id"])) == [1001, 1002]


class ChatwootAnalisis(ChatwootFalso):
    """Chats con distintos casos para el análisis de auditables."""

    def __init__(self):
        super().__init__({1: [1, 2, 3, 4]})

    def mensajes_de_conversacion(self, conversation_id, max_paginas=5):
        cliente = {"id": 1, "message_type": 0, "content": "Hola", "created_at": BASE_TS, "sender": {"type": "contact"}}
        humano = {"id": 2, "message_type": 1, "content": "Buenos días", "created_at": BASE_TS + 60,
                  "sender": {"type": "user", "id": 1, "name": "Ana Pérez"}}
        bot = {"id": 2, "message_type": 1, "content": "Soy el bot", "created_at": BASE_TS + 60,
               "sender": {"type": "agent_bot", "id": 2, "name": "Alejandro"}}
        if conversation_id == 4:
            raise RuntimeError("Chatwoot caído")
        return {1: [cliente, humano], 2: [cliente], 3: [cliente, bot]}[conversation_id]


def test_motivo_descarte_aplica_las_reglas_del_lote():
    cliente = {"id": 1, "message_type": 0, "content": "Hola", "created_at": BASE_TS, "sender": {"type": "contact"}}
    humano = {"id": 2, "message_type": 1, "content": "Hola", "created_at": BASE_TS + 60,
              "sender": {"type": "user", "id": 1, "name": "Ana Pérez"}}
    assert motor.motivo_descarte([cliente, humano], 1, "Ana Pérez", es_qa=True)[0] is None
    assert motor.motivo_descarte([cliente], 1, "Ana Pérez", es_qa=True)[0] == "sin_respuesta_escrita"
    assert motor.motivo_descarte([humano], 1, "Ana Pérez", es_qa=True)[0] == "sin_interaccion"
    assert motor.motivo_descarte([humano], 1, "Ana Pérez", es_qa=False)[0] is None


def test_analizar_auditables_cuenta_por_motivo():
    resultado = motor.analizar_auditables(ChatwootAnalisis(), {"id": 1, "nombre": "Ana Pérez"}, [1, 2, 3, 4])
    assert resultado["auditables"] == [1]
    assert resultado["motivos"] == {"sin_respuesta_escrita": 2}
    assert resultado["no_leidos"] == [4]


def test_contar_chats_por_tramos_de_paginas():
    store = MemoriaAuditoriaStore()
    chatwoot = ChatwootFalso({1: list(range(100, 160))})  # 3 páginas
    desde, hasta = BASE_TS - 10, BASE_TS + 1000
    primero = motor.contar_chats_de_agente(store, chatwoot, 1, desde, hasta, desde_pagina=1, paginas=2)
    assert primero["chats"] == 50 and primero["siguiente_pagina"] == 3
    segundo = motor.contar_chats_de_agente(store, chatwoot, 1, desde, hasta, desde_pagina=3, paginas=2)
    assert segundo["chats"] == 10 and segundo["siguiente_pagina"] is None
    assert sorted(primero["ids"] + segundo["ids"]) == list(range(100, 160))


def test_cantidad_mayor_a_la_muestra_rapida_lista_todo_el_periodo(monkeypatch):
    _ia_ok(monkeypatch)
    monkeypatch.setattr(motor, "PAGINAS_POR_CONTEO", 2)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=40, agentes=AGENTES[:1])
    assert lote["chats_por_agente"] == 40
    assert lote["alcance_detalle"]["periodo_completo"] is True
    assert "todos los chats" not in lote["etiqueta"]

    ids = list(range(1000, 1000 + 25 * 12))
    chatwoot = ChatwootFalso({1: ids})
    while store.obtener_lote(lote["id"])["estado"] == "muestreando":
        motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))
    elegidos = [c["conversation_id"] for c in store.listar_chats(lote["id"])]
    reserva = [r["id"] for r in store.obtener_lote(lote["id"], con_reservas=True)["reservas"]["1"]]
    assert len(elegidos) == 40 and len(reserva) == 260
    assert sorted(elegidos + reserva) == ids
    assert max(elegidos) > 1000 + 25 * 6  # al azar en todo el período, no solo los primeros listados


def test_cantidad_especifica_repone_descartados_hasta_completarla(monkeypatch):
    _ia_ok(monkeypatch)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=25, agentes=AGENTES[:1])
    ids = list(range(1000, 1060))
    chatwoot = ChatwootFalso({1: ids}, sin_agente=set(ids[::2]))  # la mitad no cuenta
    _correr(store, lote["id"], chatwoot, maximo=1000)
    auditados = [c for c in store.listar_chats(lote["id"]) if c["estado"] == "auditado"]
    assert len(auditados) == 25


def test_muestra_rapida_sigue_igual():
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=20)
    assert "periodo_completo" not in lote["alcance_detalle"]


class IAFalsaConTokens(IAFalsaQA):
    def __init__(self):
        super().__init__()
        self.clasificaciones_enviadas = []

    def __call__(self, mensajes, config, **kwargs):
        es_evaluacion = "INSTRUCCIONES DE RESPUESTA" in mensajes[0]["content"]
        if es_evaluacion:
            self.clasificaciones_enviadas.append(mensajes[1]["content"])
        if kwargs.get("uso") is not None:
            kwargs["uso"].update(
                {"entrada": 3000, "salida": 900, "razonamiento": 500, "cache": 0, "total": 3900}
                if es_evaluacion else {"entrada": 1000, "salida": 200, "razonamiento": 100, "cache": 0, "total": 1200}
            )
        return super().__call__(mensajes, config, **kwargs)


def test_lote_qa_guarda_tokens_por_llamada_y_los_resume(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    monkeypatch.setattr(motor, "CHATS_POR_CLASIFICACION", 1)  # una clasificación por chat: tokens sin repartir
    store = _store_qa()
    ia = IAFalsaConTokens()
    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    assert _correr_contando(store, lote["id"], ChatwootFalso({1: [101, 102]}), ia)["accion"] == "fin"

    chats = store.listar_chats(lote["id"])
    for chat in chats:
        assert chat["ia_resultado"]["tokens"]["clasificacion"]["total"] == 1200
        assert chat["ia_resultado"]["tokens"]["evaluacion"]["total"] == 3900
    # Los tokens no se le reenvían a la IA dentro de la clasificación.
    assert all("3900" not in texto and "tokens" not in texto for texto in ia.clasificaciones_enviadas)

    consumo = motor.consumo_ia(chats)
    assert consumo["chats"] == 2
    assert consumo["total"] == 2 * 5100
    assert consumo["por_chat"] == 5100
    assert consumo["clasificacion"] == {"entrada": 1000, "salida": 200, "razonamiento": 100, "cache": 0, "total": 1200}
    assert consumo["evaluacion"]["razonamiento"] == 500


def test_consumo_ia_sin_datos(monkeypatch):
    assert motor.consumo_ia([{"estado": "auditado", "ia_resultado": {}}]) is None


def test_un_turno_completo_cabe_en_un_lote_grande():
    # Los turnos más grandes tienen 12 agentes: deben poder contarse y auditarse con más de 20 chats cada uno.
    assert motor.MAX_AGENTES_TODOS_LOS_CHATS >= 12


class IAFalsaQAPorTandas(IAFalsaQA):
    """Responde la clasificación de varios chats a la vez, como pide el mensaje por tandas."""

    def __init__(self, omitir=()):
        super().__init__()
        self.omitir = set(omitir)
        self.tandas = []

    def __call__(self, mensajes, config, **kwargs):
        if "INSTRUCCIONES DE RESPUESTA" in mensajes[0]["content"] or "FEEDBACK DE CHATS" in mensajes[0]["content"]:
            return super().__call__(mensajes, config, **kwargs)
        self.llamadas.append("clasificacion")
        claves = re.findall(r'<chat id="(\d+)">', mensajes[1]["content"])
        self.tandas.append(len(claves))
        uno = {"motivo_principal": "Pausa", "procedimientos": ["P03"], "secciones_extra": ["1.1.5"], "servicio": "Compinche"}
        if not claves:
            return uno
        return {"chats": {c: dict(uno, motivo_principal=f"Motivo {c}") for c in claves if c not in self.omitir}}


def test_lote_qa_clasifica_varios_chats_en_una_llamada(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    monkeypatch.setattr(motor, "CHATS_POR_CLASIFICACION", 8)
    store = _store_qa()
    ia = IAFalsaQAPorTandas()
    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=10, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    paso = _correr_contando(store, lote["id"], ChatwootFalso({1: list(range(101, 111))}), ia)
    assert paso["accion"] == "fin"
    assert ia.tandas == [8, 2]  # 10 chats: una tanda de 8 y otra con los 2 que quedan
    assert ia.llamadas.count("evaluacion") == 10
    chats = store.listar_chats(lote["id"])
    assert all(c["estado"] == "auditado" for c in chats)
    assert len({c["detalle"]["clasificacion"]["motivo_principal"] for c in chats}) == 8  # cada chat con su motivo


def test_lote_qa_chat_sin_respuesta_en_la_tanda_se_reintenta(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    monkeypatch.setattr(motor, "CHATS_POR_CLASIFICACION", 8)
    store = _store_qa()
    ia = IAFalsaQAPorTandas(omitir={"2"})
    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=3, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    paso = _correr_contando(store, lote["id"], ChatwootFalso({1: [101, 102, 103]}), ia)
    assert paso["accion"] == "fin"
    assert ia.tandas[0] == 3 and ia.tandas[1] == 0  # el que faltó vuelve solo, con el mensaje de un chat
    assert all(c["estado"] == "auditado" for c in store.listar_chats(lote["id"]))


def test_lote_qa_reparte_los_tokens_de_la_tanda(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    monkeypatch.setattr(motor, "CHATS_POR_CLASIFICACION", 8)
    store = _store_qa()
    ia = IAFalsaQAPorTandas()

    def con_tokens(mensajes, config, **kwargs):
        if kwargs.get("uso") is not None and "INSTRUCCIONES DE RESPUESTA" not in mensajes[0]["content"]:
            kwargs["uso"].update({"entrada": 2000, "salida": 400, "razonamiento": 0, "cache": 0, "total": 2400})
        return ia(mensajes, config, **kwargs)

    monkeypatch.setattr(motor, "completar_json", con_tokens)
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    _correr_contando(store, lote["id"], ChatwootFalso({1: [101, 102]}), ia)
    for chat in store.listar_chats(lote["id"]):
        assert chat["ia_resultado"]["tokens"]["clasificacion"]["total"] == 1200


def test_lote_qa_si_la_tanda_falla_clasifica_de_a_uno(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    monkeypatch.setattr(motor, "CHATS_POR_CLASIFICACION", 8)
    store = _store_qa()
    ia = IAFalsaQAPorTandas()
    sin_formato = IAFalsaQA()  # responde un solo objeto aunque le lleguen varios chats

    def ia_mixta(mensajes, config, **kwargs):
        if '<chat id="' in mensajes[1]["content"]:
            ia.llamadas.append("clasificacion")
            ia.tandas.append(-1)
            return {"motivo_principal": "Pausa"}
        return ia(mensajes, config, **kwargs)

    monkeypatch.setattr(motor, "completar_json", ia_mixta)
    lote = _crear(store, chats_por_agente=3, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    assert _correr_contando(store, lote["id"], ChatwootFalso({1: [101, 102, 103]}), ia)["accion"] == "fin"
    assert ia.tandas == [-1, 0, 0, 0]  # la tanda falló una vez; después, cada chat solo
    assert all(c["estado"] == "auditado" for c in store.listar_chats(lote["id"]))
    assert sin_formato.llamadas == []


def test_lote_qa_acepta_la_tanda_como_lista(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    monkeypatch.setattr(motor, "CHATS_POR_CLASIFICACION", 8)
    store = _store_qa()
    ia = IAFalsaQAPorTandas()

    def como_lista(mensajes, config, **kwargs):
        data = ia(mensajes, config, **kwargs)
        if isinstance(data, dict) and isinstance(data.get("chats"), dict):
            return {"chats": [dict(v, id=k) for k, v in data["chats"].items()]}
        return data

    monkeypatch.setattr(motor, "completar_json", como_lista)
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    assert _correr_contando(store, lote["id"], ChatwootFalso({1: [101, 102]}), ia)["accion"] == "fin"
    assert ia.tandas == [2]
    assert all(c["estado"] == "auditado" for c in store.listar_chats(lote["id"]))



def test_lote_qa_resume_el_feedback_de_cada_agente(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    store = _store_qa()
    ia = IAFalsaQA()
    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=2, agentes=AGENTES, pauta_version=PAUTA_VERSION_QA)
    paso = _correr_contando(store, lote["id"], ChatwootFalso({1: [101, 102], 2: [201]}), ia)
    assert paso["accion"] == "fin"
    assert ia.llamadas.count("resumen_chats") == 2
    resumenes = store.obtener_lote(lote["id"])["alcance_detalle"]["resumen_chats"]
    assert set(resumenes) == {"1", "2"}
    assert resumenes["1"]["resumen"] == "Atiende bien."
    assert resumenes["1"]["areas_mejora"][0]["chats"][0]["conversation_id"] in (101, 102)


def test_lote_qa_si_el_resumen_falla_guarda_el_error_y_termina(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    store = _store_qa()
    ia = IAFalsaQA()

    def sin_resumen(mensajes, config, **kwargs):
        data = ia(mensajes, config, **kwargs)
        return {"nada": True} if "FEEDBACK DE CHATS POR AGENTE" in mensajes[0]["content"] else data

    monkeypatch.setattr(motor, "completar_json", sin_resumen)
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    assert _correr_contando(store, lote["id"], ChatwootFalso({1: [101]}), ia)["accion"] == "fin"
    assert ia.llamadas.count("resumen_chats") == motor.MAX_INTENTOS_IA
    assert "error" in store.obtener_lote(lote["id"])["alcance_detalle"]["resumen_chats"]["1"]


def test_regenerar_resumen_de_chats_vuelve_a_pedirlo(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_MANUAL_VERSION", raising=False)
    store = _store_qa()
    ia = IAFalsaQA()
    monkeypatch.setattr(motor, "completar_json", ia)
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1], pauta_version=PAUTA_VERSION_QA)
    _correr_contando(store, lote["id"], ChatwootFalso({1: [101]}), ia)
    assert motor.regenerar_resumen_chats(store, lote["id"]) is True
    assert store.obtener_lote(lote["id"])["estado"] == "auditando"
    assert _correr_contando(store, lote["id"], ChatwootFalso({1: [101]}), ia)["accion"] == "fin"
    assert ia.llamadas.count("resumen_chats") == 2
    assert store.obtener_lote(lote["id"])["estado"] == "completado"


class StoreQueCuentaLecturas(MemoriaAuditoriaStore):
    """Cuenta las descargas completas de los chats de un lote (las que más consumen de Supabase)."""

    def __init__(self):
        super().__init__()
        self.lecturas_completas = 0

    def listar_chats(self, lote_id):
        self.lecturas_completas += 1
        return super().listar_chats(lote_id)


def test_los_pasos_no_descargan_los_chats_completos(monkeypatch):
    _ia_ok(monkeypatch)
    store = StoreQueCuentaLecturas()
    lote = _crear(store, chats_por_agente=3)
    chatwoot = ChatwootFalso({1: [11, 12, 13], 2: [21, 22, 23]})
    pasos = [motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0)) for _ in range(5)]
    assert pasos[-1]["accion"] != "fin" and pasos[-1]["progreso"]["total"] == 6
    motor.estado_lote(store, lote["id"])
    assert store.lecturas_completas == 0

    pasos = _correr(store, lote["id"], chatwoot)
    assert pasos[-1]["accion"] == "fin"
    assert store.lecturas_completas == 1  # solo al cerrar el lote (muestra de control)


def test_procesando_abandonado_vuelve_a_clasificado_si_ya_tenia_clasificacion():
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente=1, agentes=AGENTES[:1])
    store.actualizar_lote(lote["id"], {"agentes_muestreados": [{"id": 1}], "estado": "auditando"})
    hace_5_min = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    store.insertar_chats([{
        "batch_id": lote["id"], "conversation_id": 11, "agente_id": 1, "estado": "procesando",
        "transcripcion_tmp": "texto", "detalle": {"clasificacion": {"motivo": "x"}},
    }])
    chat = store.listar_chats(lote["id"])[0]
    store.chats[chat["id"]]["updated_at"] = hace_5_min
    motor.ejecutar_paso(store, lote["id"], ChatwootFalso({}), {"activa": False}, rng=random.Random(0))
    assert store.obtener_chat(chat["id"])["estado"] == "clasificado"


def test_muestra_recomendada_segun_el_total():
    assert motor.muestra_recomendada(0) == 0
    assert motor.muestra_recomendada(1) == 1
    assert motor.muestra_recomendada(446) == 80 and motor.muestra_recomendada(700) == 85
    assert motor.muestra_recomendada(100000) == motor.MUESTRA_BASE == 96


def test_lote_con_muestra_recomendada_la_calcula_por_agente(monkeypatch):
    _ia_ok(monkeypatch)
    monkeypatch.setattr(motor, "PAGINAS_POR_CONTEO", 2)
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente="muestra")
    assert lote["alcance_detalle"]["muestra_recomendada"] is True
    assert lote["alcance_detalle"]["periodo_completo"] is True
    assert "muestra recomendada" in lote["etiqueta"]

    chatwoot = ChatwootFalso({1: list(range(1000, 1300)), 2: [21, 22]})
    while store.obtener_lote(lote["id"])["estado"] == "muestreando":
        motor.ejecutar_paso(store, lote["id"], chatwoot, CONFIG_IA, rng=random.Random(0))
    lote = store.obtener_lote(lote["id"], con_reservas=True)
    muestra = motor.muestra_recomendada(300)
    assert lote["agentes_muestreados"] == [
        {"id": 1, "encontrados": 300, "elegidos": muestra}, {"id": 2, "encontrados": 2, "elegidos": 2},
    ]
    assert len(lote["reservas"]["1"]) == 300 - muestra


def test_muestra_recomendada_respeta_la_cantidad_propia_de_un_agente():
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente="muestra", agentes=[dict(AGENTES[0], chats=5)])
    motor.ejecutar_paso(store, lote["id"], ChatwootFalso({1: list(range(1000, 1050))}), CONFIG_IA, rng=random.Random(0))
    assert store.obtener_lote(lote["id"])["agentes_muestreados"] == [{"id": 1, "encontrados": 50, "elegidos": 5}]


def test_auditables_estimados_con_lo_leido():
    assert motor.auditables_estimados(300, 0, 0) == 300  # sin leer nada: todos podrían serlo
    assert motor.auditables_estimados(300, 100, 0) == 300
    assert motor.auditables_estimados(300, 50, 250) == 50  # todo leído: exacto
    assert 60 <= motor.auditables_estimados(300, 20, 80) <= 65
    assert motor.auditables_estimados(300, 0, 80) >= 1  # aún puede haber alguno sin leer


@pytest.mark.parametrize("auditables", [300, 150, 60, 3, 0])
def test_muestra_recomendada_se_ajusta_a_los_auditables(monkeypatch, auditables):
    """Los que no cuentan no llegan a la IA ni inflan la muestra: se audita la que toca según los auditables."""
    llamadas = []
    monkeypatch.setattr(motor, "completar_json", lambda *a, **k: llamadas.append(1) or _resultado())
    store = MemoriaAuditoriaStore()
    lote = _crear(store, chats_por_agente="muestra", agentes=AGENTES[:1])
    ids = list(range(1000, 1300))
    cuentan = set(random.Random(1).sample(ids, auditables))
    pasos = _correr(store, lote["id"], ChatwootFalso({1: ids}, sin_agente=set(ids) - cuentan), maximo=2000)
    assert pasos[-1]["accion"] == "fin"
    auditados = sum(1 for c in store.listar_chats(lote["id"]) if c["estado"] == "auditado")
    esperada = motor.muestra_recomendada(auditables)
    assert auditados == len(llamadas)
    assert esperada * 0.9 <= auditados <= max(esperada * 1.15, esperada + 1)


def _timeouts_ia(monkeypatch, segundos, duracion=0, falla=True):
    """Timeouts con los que se llama a cada modelo cuando quedan `segundos` para el corte."""
    reloj, usados = [1000.0], []

    def completar(mensajes, config, timeout=60, **k):
        usados.append(timeout)
        reloj[0] += duracion
        if falla:
            raise motor.IATemporalError("503")
        return {}

    monkeypatch.setattr(motor, "completar_json", completar)
    monkeypatch.setattr(motor, "monotonic", lambda: reloj[0])
    config = dict(CONFIG_RESPALDO, vence=1000.0 + segundos)
    if falla:
        with pytest.raises(motor.IATemporalError):
            motor._llamar_ia([], config)
    else:
        motor._llamar_ia([], config)
    return usados


def test_llamada_ia_respeta_el_tiempo_que_queda(monkeypatch):
    assert _timeouts_ia(monkeypatch, 52) == [25, 25]
    # Con poco tiempo, el principal recibe lo que suele tardar un chat y el respaldo, lo que de verdad sobra.
    assert _timeouts_ia(monkeypatch, 17, duracion=1) == [15, 15]
    assert _timeouts_ia(monkeypatch, 17, duracion=15) == [15]


def test_llamada_ia_sin_tiempo_no_gasta_cupo(monkeypatch):
    assert _timeouts_ia(monkeypatch, 3) == []


def test_principal_sin_cupo_y_respaldo_sin_tiempo_no_es_limite_diario(monkeypatch):
    """Marcar «límite diario» pararía la cola hasta mañana sin haber probado el respaldo."""
    def sin_cupo(*a, **k):
        raise IARateLimitError("Límite diario", diario=True)

    monkeypatch.setattr(motor, "completar_json", sin_cupo)
    instantes = iter([1000.0, 1004.0])
    monkeypatch.setattr(motor, "monotonic", lambda: next(instantes))
    with pytest.raises(motor.IATemporalError):
        motor._llamar_ia([], dict(CONFIG_RESPALDO, vence=1007.0))
