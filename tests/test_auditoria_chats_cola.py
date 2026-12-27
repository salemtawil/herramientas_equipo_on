from datetime import datetime, timezone

from utils import auditoria_chats_cola as cola
from utils.auditoria_chats_store import MemoriaAuditoriaStore

# 2 de diciembre de 2026, 15:00 UTC = 07:00 en Los Ángeles (PST, UTC-8).
AHORA = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)


def _lote(store, en_cola=True, estado="auditando"):
    return store.crear_lote({"etiqueta": "x", "estado": estado, "en_cola": en_cola})


def _reloj(valores):
    valores = list(valores)
    return lambda: valores.pop(0) if len(valores) > 1 else valores[0]


def test_reinicio_es_medianoche_del_pacifico_mas_margen():
    assert cola.ultimo_reinicio(AHORA) == datetime(2026, 12, 2, 8, 5, tzinfo=timezone.utc)
    assert cola.proximo_reinicio(AHORA) == datetime(2026, 12, 3, 8, 5, tzinfo=timezone.utc)
    # Antes de las 00:05 del Pacífico el último reinicio fue el día anterior.
    temprano = datetime(2026, 12, 2, 8, 1, tzinfo=timezone.utc)
    assert cola.ultimo_reinicio(temprano) == datetime(2026, 12, 1, 8, 5, tzinfo=timezone.utc)
    # En horario de verano (PDT, UTC-7) el reinicio es una hora antes en UTC.
    verano = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)
    assert cola.ultimo_reinicio(verano) == datetime(2026, 7, 1, 7, 5, tzinfo=timezone.utc)


def test_lotes_en_cola_en_orden_de_creacion():
    store = MemoriaAuditoriaStore()
    primero = _lote(store)
    _lote(store, en_cola=False)
    segundo = _lote(store)
    assert [l["id"] for l in store.lotes_en_cola()] == [primero["id"], segundo["id"]]


def test_procesa_de_uno_en_uno_y_saca_de_la_cola_al_terminar():
    store = MemoriaAuditoriaStore()
    primero = _lote(store)
    segundo = _lote(store)
    llamados = []

    def ejecutar(lote_id):
        llamados.append(lote_id)
        if lote_id == primero["id"] and llamados.count(lote_id) < 3:
            return {"accion": "auditoria", "estado": "auditando"}
        return {"accion": "fin", "estado": "completado"}

    resultado = cola.procesar_cola(store, ejecutar, ahora=lambda: AHORA, reloj=_reloj([0]))
    assert llamados == [primero["id"]] * 3 + [segundo["id"]]
    assert resultado["estado"] == "vacia"
    assert store.lotes_en_cola() == []


def test_no_empieza_otro_paso_si_se_acaba_el_tiempo():
    store = MemoriaAuditoriaStore()
    _lote(store)
    llamados = []
    ejecutar = lambda lote_id: llamados.append(lote_id) or {"accion": "auditoria", "estado": "auditando"}
    resultado = cola.procesar_cola(store, ejecutar, ahora=lambda: AHORA, reloj=_reloj([0, 1, 40]))
    assert len(llamados) == 2
    assert resultado["estado"] == "continua"


def test_limite_diario_detiene_la_cola_hasta_el_reinicio():
    store = MemoriaAuditoriaStore()
    primero = _lote(store)
    segundo = _lote(store)
    llamados = []

    def ejecutar(lote_id):
        llamados.append(lote_id)
        store.actualizar_lote(lote_id, {"estado": "limite_diario"})
        return {"accion": "auditoria", "estado": "limite_diario"}

    resultado = cola.procesar_cola(store, ejecutar, ahora=lambda: AHORA, reloj=_reloj([0]))
    assert llamados == [primero["id"]]
    assert resultado["estado"] == "esperando_reinicio"
    assert resultado["reanuda"] == cola.proximo_reinicio(AHORA).isoformat()

    # Mismo día: ni siquiera se intenta (no gasta llamadas) y el segundo lote sigue esperando.
    store.lotes[primero["id"]]["updated_at"] = AHORA.isoformat()
    resultado = cola.procesar_cola(store, ejecutar, ahora=lambda: AHORA, reloj=_reloj([0]))
    assert llamados == [primero["id"]] and resultado["estado"] == "esperando_reinicio"

    # Tras el reinicio se retoma el mismo lote.
    manana = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
    cola.procesar_cola(store, lambda i: llamados.append(i) or {"accion": "fin"}, ahora=lambda: manana, reloj=_reloj([0]))
    assert llamados[1] == primero["id"] and segundo["id"] in llamados


def test_espera_del_proveedor_termina_el_turno_sin_sacar_el_lote():
    store = MemoriaAuditoriaStore()
    lote = _lote(store)
    resultado = cola.procesar_cola(
        store,
        lambda i: {"accion": "espera", "estado": "auditando", "esperar_segundos": 30},
        ahora=lambda: AHORA,
        reloj=_reloj([0]),
        dormir=lambda s: None,
    )
    assert resultado["estado"] == "espera"
    assert store.obtener_lote(lote["id"])["en_cola"] is True


class _Tiempo:
    """Reloj que solo avanza con lo que tarda cada paso y con las esperas."""

    def __init__(self):
        self.t, self.esperas = 0, []

    def reloj(self):
        return self.t

    def dormir(self, segundos):
        self.esperas.append(segundos)
        self.t += segundos


def _procesar(store, pasos):
    """Corre la cola con pasos (duración, respuesta); el último se repite. Devuelve (resultado, tiempo, inicios)."""
    tiempo, inicios, pasos = _Tiempo(), [], list(pasos)

    def ejecutar(lote_id):
        inicios.append(tiempo.t)
        duracion, respuesta = pasos.pop(0) if len(pasos) > 1 else pasos[0]
        tiempo.t += duracion
        return respuesta

    resultado = cola.procesar_cola(store, ejecutar, ahora=lambda: AHORA, reloj=tiempo.reloj, dormir=tiempo.dormir)
    return resultado, tiempo, inicios


AUDITADO = {"accion": "auditoria", "estado": "auditando"}
SATURADA = {"accion": "espera", "estado": "auditando", "mensaje": "503", "esperar_segundos": 30}


def test_aprovecha_el_minuto_con_varios_chats():
    store = MemoriaAuditoriaStore()
    _lote(store)
    resultado, tiempo, inicios = _procesar(store, [(6, AUDITADO)])
    assert resultado["estado"] == "continua" and len(inicios) >= 5
    assert tiempo.t < cola.SEGUNDOS_MAXIMOS < 60


def test_no_repite_un_paso_lento_que_no_cabe():
    """Listar chats de Chatwoot puede tardar: si otro paso igual no cabe antes del corte de Vercel, espera."""
    store = MemoriaAuditoriaStore()
    _lote(store)
    _, tiempo, inicios = _procesar(store, [(28, {"accion": "muestreo", "estado": "muestreando"})])
    assert inicios == [0] and tiempo.t == 28


def test_ia_saturada_se_reintenta_en_el_mismo_minuto():
    store = MemoriaAuditoriaStore()
    _lote(store)
    resultado, tiempo, inicios = _procesar(store, [(1, SATURADA), (6, AUDITADO)])
    assert resultado["estado"] == "continua" and len(inicios) >= 4
    assert tiempo.esperas == [cola.ESPERA_REINTENTO]


def test_ia_saturada_varias_veces_deja_el_minuto():
    store = MemoriaAuditoriaStore()
    _lote(store)
    resultado, tiempo, inicios = _procesar(store, [(1, SATURADA)])
    assert resultado["estado"] == "espera" and resultado["mensaje"] == "503"
    assert len(inicios) == cola.MAX_REINTENTOS + 1 and tiempo.t < cola.SEGUNDOS_PARA_NUEVO_PASO


def test_no_espera_a_la_ia_si_ya_no_queda_tiempo():
    store = MemoriaAuditoriaStore()
    _lote(store)
    resultado, tiempo, _ = _procesar(store, [(30, SATURADA)])
    assert resultado["estado"] == "espera" and tiempo.esperas == []


def test_error_se_anota_en_el_lote_y_se_limpia_al_avanzar():
    store = MemoriaAuditoriaStore()
    lote = _lote(store)
    resultado = cola.procesar_cola(
        store, lambda i: {"accion": "error", "mensaje": "Chatwoot caído"}, ahora=lambda: AHORA, reloj=_reloj([0])
    )
    assert resultado["estado"] == "error"
    assert store.obtener_lote(lote["id"])["cola_error"] == "Chatwoot caído"
    assert store.obtener_lote(lote["id"])["en_cola"] is True

    def falla(lote_id):
        raise RuntimeError("se cortó")

    cola.procesar_cola(store, falla, ahora=lambda: AHORA, reloj=_reloj([0]))
    assert "se cortó" in store.obtener_lote(lote["id"])["cola_error"]

    cola.procesar_cola(store, lambda i: {"accion": "fin"}, ahora=lambda: AHORA, reloj=_reloj([0]))
    assert store.obtener_lote(lote["id"])["cola_error"] is None


def test_estado_cola_indica_cuando_se_retoma():
    store = MemoriaAuditoriaStore()
    assert cola.estado_cola(store, AHORA) == {"lotes": [], "reanuda": None}
    lote = _lote(store, estado="limite_diario")
    store.lotes[lote["id"]]["updated_at"] = AHORA.isoformat()
    estado = cola.estado_cola(store, AHORA)
    assert [l["id"] for l in estado["lotes"]] == [lote["id"]]
    assert estado["reanuda"] == cola.proximo_reinicio(AHORA)
