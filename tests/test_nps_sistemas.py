from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from utils import multiadmin_nps, nps_calculo, nps_llamadas

NY = ZoneInfo("America/New_York")


def _ms(y, m, d, h=12, minuto=0):
    return int(datetime(y, m, d, h, minuto, tzinfo=NY).timestamp() * 1000)


# ---------------------------------------------------------------------------
# Cálculo
# ---------------------------------------------------------------------------


def test_categoria_respeta_escala_del_multiadmin():
    assert nps_calculo.categoria(6) == "detractor"
    assert nps_calculo.categoria(7) == "pasivo"
    assert nps_calculo.categoria(8) == "pasivo"
    assert nps_calculo.categoria(9) == "promotor"
    assert nps_calculo.categoria(None) is None


def test_resumen_ignora_respuestas_sin_puntaje():
    respuestas = [{"puntaje": 10}, {"puntaje": 9}, {"puntaje": 3}, {"puntaje": 7}, {"puntaje": None}]
    r = nps_calculo.resumen(respuestas)
    assert r["respuestas"] == 5
    assert r["con_puntaje"] == 4
    assert (r["promotores"], r["pasivos"], r["detractores"]) == (2, 1, 1)
    assert r["nps"] == 25


def test_resumen_nps_con_dos_decimales_como_mixpanel():
    # 5 promotores, 1 pasivo, 1 detractor: (5 - 1) / 7 = 57.142857...
    respuestas = [{"puntaje": 10}] * 5 + [{"puntaje": 8}, {"puntaje": 2}]
    r = nps_calculo.resumen(respuestas)
    assert r["nps_decimal"] == 57.14 and r["nps"] == 57
    assert nps_calculo.resumen([])["nps_decimal"] is None


def test_resumen_vacio_no_tiene_nps():
    assert nps_calculo.resumen([])["nps"] is None


def test_domingo_noche_en_nueva_york_cuenta_en_su_semana():
    # Domingo 29/11/2026 23:30 NY ya es lunes en UTC.
    assert nps_calculo.lunes_de(_ms(2026, 11, 29, 23, 30)) == date(2026, 11, 23)
    assert nps_calculo.lunes_de(_ms(2026, 11, 30, 0, 30)) == date(2026, 11, 30)


def test_semanas_devuelve_lunes_en_orden():
    ahora = datetime(2026, 11, 30, 10, tzinfo=NY)
    assert nps_calculo.semanas(3, ahora) == [date(2026, 11, 16), date(2026, 11, 23), date(2026, 11, 30)]


def test_tabla_por_sistema_y_total():
    lunes = [date(2026, 11, 23), date(2026, 11, 30)]
    por_sistema = {
        "compinche": {"respuestas": [
            {"puntaje": 10, "creado_ms": _ms(2026, 11, 24)},
            {"puntaje": 2, "creado_ms": _ms(2026, 11, 30)},
        ], "error": ""},
        "paripe": {"respuestas": [], "error": "Multiadmin respondió 500"},
    }
    t = nps_calculo.tabla(por_sistema, lunes, nombres={"compinche": "Compinche", "paripe": "Paripe"})
    compinche, paripe = t["filas"]
    assert [c["nps"] for c in compinche["celdas"]] == [100, -100]
    assert compinche["rango"]["nps"] == 0
    assert paripe["error"] == "Multiadmin respondió 500"
    assert t["total"]["rango"]["respuestas"] == 2


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------


def test_normalizar_fechas_en_segundos_y_id_de_respaldo():
    item = {"phoneNumber": "+1555", "name": "Ana", "score": "6", "comment": "lento", "createdAt": 1764500000}
    r = multiadmin_nps.normalizar(item)
    assert r["creado_ms"] == 1764500000000
    assert r["puntaje"] == 6
    assert r["id"] == "+1555-1764500000"
    assert multiadmin_nps.normalizar({"npsId": "x1", "createdAt": 1764500000000})["id"] == "x1"
    assert multiadmin_nps.normalizar({"score": ""})["puntaje"] is None


def test_normalizar_toma_la_region():
    assert multiadmin_nps.normalizar({"region": " Houston, TX "})["region"] == "Houston, TX"
    assert multiadmin_nps.normalizar({"humanRegion": "Miami"})["region"] == "Miami"
    assert multiadmin_nps.normalizar({})["region"] == ""


def test_normalizar_usa_timestamp_antes_que_created_at():
    r = multiadmin_nps.normalizar({"phoneNumber": "+1", "timestamp": 1764500000000, "createdAt": 1})
    assert r["creado_ms"] == 1764500000000
    assert r["id"] == "+1-1764500000000"


class _Resp:
    def __init__(self, status, data):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._data = data

    def json(self):
        return self._data


class _Sesion:
    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = []

    def get(self, url, headers=None, params=None, timeout=None):
        self.llamadas.append({"url": url, "params": params})
        return self.respuestas.pop(0)


@pytest.fixture(autouse=True)
def _token_falso(monkeypatch):
    monkeypatch.setattr(multiadmin_nps, "_token", lambda forzar=False: "nuevo" if forzar else "viejo")


def test_listar_nps_envia_fechas_y_lee_items():
    sesion = _Sesion([_Resp(200, {"Items": [{"id": "a", "score": 9, "createdAt": 1764500000000}]})])
    r = multiadmin_nps.listar_nps("compinche", 1, 2, sesion=sesion)
    assert sesion.llamadas[0]["url"].endswith("/projects/compinche/nps")
    assert sesion.llamadas[0]["params"] == {"startDate": 1, "endDate": 2}
    assert [x["id"] for x in r] == ["a"]


def test_complice_no_envia_fechas_y_filtra_localmente():
    sesion = _Sesion([_Resp(200, [
        {"id": "dentro", "createdAt": 1500},
        {"id": "fuera", "createdAt": 5000},
    ])])
    # createdAt < 1e12 se toma como segundos: 1500 s = 1_500_000 ms.
    r = multiadmin_nps.listar_nps("veho", 1_000_000, 2_000_000, sesion=sesion)
    assert sesion.llamadas[0]["params"] is None
    assert [x["id"] for x in r] == ["dentro"]


def test_reintenta_con_token_nuevo_ante_401():
    sesion = _Sesion([_Resp(401, {}), _Resp(200, [])])
    assert multiadmin_nps.listar_nps("paripe", 1, 2, sesion=sesion) == []
    assert len(sesion.llamadas) == 2


def test_error_de_api_lanza_error_legible():
    sesion = _Sesion([_Resp(500, {})])
    with pytest.raises(multiadmin_nps.MultiadminNpsError, match="500"):
        multiadmin_nps.listar_nps("paripe", 1, 2, sesion=sesion)


def test_listar_todos_aisla_el_error_de_un_sistema(monkeypatch):
    def falso(clave, desde, hasta, sesion=None):
        if clave == "paripe":
            raise multiadmin_nps.MultiadminNpsError("Multiadmin respondió 500 al pedir el NPS.")
        return [{"id": clave}]

    monkeypatch.setattr(multiadmin_nps, "listar_nps", falso)
    todos = multiadmin_nps.listar_todos(1, 2)
    assert set(todos) == {c for c, _ in multiadmin_nps.SISTEMAS}
    assert todos["paripe"]["error"].startswith("Multiadmin respondió 500")
    assert todos["compinche"] == {"respuestas": [{"id": "compinche"}], "error": ""}


# ---------------------------------------------------------------------------
# Almacén y rutas
# ---------------------------------------------------------------------------

from utils.nps_seguimiento_store import MemoriaNpsStore, NpsConfigError  # noqa: E402
from tools import nps_sistemas  # noqa: E402


def test_store_en_memoria_guarda_y_sobrescribe():
    store = MemoriaNpsStore()
    store.guardar("compinche", "a", {"estado": "contactado", "nota": "llamé"})
    store.guardar("compinche", "a", {"estado": "resuelto", "nota": "listo"})
    filas = store.seguimientos([("compinche", "a"), ("paripe", "a")])
    assert list(filas) == [("compinche", "a")]
    assert filas[("compinche", "a")]["estado"] == "resuelto"


def _respuestas_falsas():
    ahora = datetime.now(NY)
    ms = int(ahora.timestamp() * 1000)
    todos = {c: {"respuestas": [], "error": ""} for c, _ in multiadmin_nps.SISTEMAS}
    todos["compinche"]["respuestas"] = [
        {"id": "p1", "telefono": "+1", "nombre": "Promotor", "puntaje": 10.0, "comentario": "", "creado_ms": ms},
        {"id": "d1", "telefono": "+1317", "nombre": "Erick", "puntaje": 5.0, "comentario": "tardó", "creado_ms": ms},
    ]
    todos["paripe"]["error"] = "Multiadmin respondió 500 al pedir el NPS."
    return todos


@pytest.fixture
def cliente(monkeypatch):
    import app as app_module

    monkeypatch.setattr(multiadmin_nps, "listar_todos", lambda desde, hasta, claves=None: _respuestas_falsas())
    store = MemoriaNpsStore()
    monkeypatch.setattr(nps_sistemas, "obtener_store", lambda: store)
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client(), store


def test_vista_muestra_nps_error_por_sistema_y_detractor_pendiente(cliente):
    client, _ = cliente
    html = client.get("/nps-sistemas/").get_data(as_text=True)
    assert "NPS por sistema" in html
    assert ">0.00<" in html  # NPS general con 2 decimales (1 promotor y 1 detractor)
    assert "No se pudo consultar: Multiadmin respondió 500" in html
    assert "Seguimiento de detractores" in html and "Voz del usuario" in html  # pestañas
    html = client.get("/nps-sistemas/detractores").get_data(as_text=True)
    assert "Erick" in html and "tardó" in html
    assert "Promotor" not in html  # solo detractores en la lista
    assert "Vence en" in html  # respondió hace menos de 48 h


def test_guardar_seguimiento_y_filtrar_por_estado(cliente):
    client, store = cliente
    r = client.post("/nps-sistemas/seguimiento", data={
        "sistema": "compinche", "respuesta_id": "d1", "estado": "contactado", "nota": "Le escribí",
        "atendido_por": "Salem", "nombre": "Erick", "puntaje": "5", "respondido_ms": "1764500000000",
        "f_semanas": "8", "f_estado": "pendiente",
    })
    assert r.status_code == 302
    fila = store.seguimientos([("compinche", "d1")])[("compinche", "d1")]
    assert (fila["estado"], fila["nota"], fila["atendido_por"]) == ("contactado", "Le escribí", "Salem")
    assert r.headers["Location"].startswith("/nps-sistemas/detractores")
    assert "tardó" not in client.get("/nps-sistemas/detractores?estado=pendiente").get_data(as_text=True)
    assert "Le escribí" in client.get("/nps-sistemas/detractores?estado=contactado").get_data(as_text=True)


def test_estado_o_sistema_invalido_no_se_guarda(cliente):
    client, store = cliente
    client.post("/nps-sistemas/seguimiento", data={"sistema": "compinche", "respuesta_id": "d1", "estado": "borrar"})
    client.post("/nps-sistemas/seguimiento", data={"sistema": "otro", "respuesta_id": "d1", "estado": "resuelto"})
    assert store.filas == {}


def test_sin_supabase_muestra_aviso_y_no_guarda(monkeypatch):
    import app as app_module

    monkeypatch.setattr(multiadmin_nps, "listar_todos", lambda desde, hasta, claves=None: _respuestas_falsas())

    def sin_config():
        raise NpsConfigError("Configura SUPABASE_URL y SUPABASE_SERVICE_ROLE_KEY para guardar el seguimiento de detractores.")

    monkeypatch.setattr(nps_sistemas, "obtener_store", sin_config)
    client = app_module.app.test_client()
    assert "supabase_nps_followups.sql" in client.get("/nps-sistemas/").get_data(as_text=True)
    html = client.get("/nps-sistemas/detractores").get_data(as_text=True)
    assert "supabase_nps_followups.sql" in html and "Erick" in html
    r = client.post("/nps-sistemas/seguimiento", data={"sistema": "compinche", "respuesta_id": "d1", "estado": "resuelto"},
                    follow_redirects=True)
    assert "Usa el Modo prueba" in r.get_data(as_text=True)


def test_modo_prueba_no_toca_supabase(monkeypatch):
    import app as app_module

    monkeypatch.setattr(multiadmin_nps, "listar_todos", lambda desde, hasta, claves=None: _respuestas_falsas())

    def prohibido():
        raise AssertionError("Modo prueba no debe usar Supabase")

    monkeypatch.setattr(nps_sistemas, "obtener_store", prohibido)
    monkeypatch.setattr(nps_sistemas, "STORE_PRUEBA", MemoriaNpsStore())
    client = app_module.app.test_client()
    client.post("/nps-sistemas/seguimiento", data={"sistema": "compinche", "respuesta_id": "d1", "estado": "resuelto",
                                                   "prueba": "1"})
    assert ("compinche", "d1") in nps_sistemas.STORE_PRUEBA.filas
    assert "Modo prueba" in client.get("/nps-sistemas/?prueba=1").get_data(as_text=True)


# ---------------------------------------------------------------------------
# Detractores a Google Sheets (vía Usuarios a Sheets)
# ---------------------------------------------------------------------------

import html as html_lib  # noqa: E402
import re  # noqa: E402


def _form_sheets(**extra):
    return dict({"f_semanas": "8", "f_estado": "pendiente"}, **extra)


def test_detractores_van_a_la_vista_previa_de_usuarios_a_sheets(cliente, monkeypatch):
    client, _ = cliente
    r = client.post("/nps-sistemas/detractores/sheets", data=_form_sheets())
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Erick" in html and "Promotor" not in html
    assert "NPS 5/10 · Compinche" in html and "«tardó»" in html
    assert "admin.compi.sh/compinche/users/%2B1317" in html
    assert 'action="/usuarios-a-sheets"' in html  # las acciones siguen en Usuarios a Sheets
    assert "Detractores NPS · Compinche" in html  # nombre de hoja sugerido

    # Crear la hoja usa el mismo webhook de Usuarios a Sheets, con sus columnas más la de lo que dijo el usuario.
    from tools import usuarios_a_sheets

    payload = html_lib.unescape(re.search(r'name="usuarios_a_sheets_payload" hidden>([^<]*)<', html).group(1))
    enviado = {}

    class _Resp:
        status_code = 200

        def json(self):
            return {"ok": True, "spreadsheet_url": "https://docs.google.com/spreadsheets/d/x", "spreadsheet_name": "Hoja"}

    def post(url, json=None, timeout=None):
        enviado.update(json)
        return _Resp()

    monkeypatch.setenv("APPS_SCRIPT_WEBHOOK_URL", "https://script.google.com/macros/s/x/exec")
    monkeypatch.setenv("APPS_SCRIPT_WEBHOOK_TOKEN", "token-prueba")
    monkeypatch.setattr(usuarios_a_sheets.requests, "post", post)
    monkeypatch.setattr(usuarios_a_sheets, "obtener_agentes_configurados", lambda: ["", "Ana"])
    r = client.post("/usuarios-a-sheets", data={"accion": "crear_sheet", "nombre_hoja": "Detractores",
                                                "usuarios_a_sheets_payload": payload, "sistema": "compinche"})
    assert "Google Sheet creado correctamente" in r.get_data(as_text=True)
    assert enviado["headers"] == usuarios_a_sheets.COLUMNAS_FINALES + [nps_llamadas.COLUMNA_COMENTARIOS]
    fila = dict(zip(enviado["headers"], enviado["rows"][0]))
    assert fila["Telefono"] == "1317" and fila["Agente"] == "" and fila["Contesto"] is False
    assert fila["Nota"].startswith("NPS 5/10 · Compinche")


def test_sin_detractores_vuelve_con_aviso(cliente):
    client, _ = cliente
    r = client.post("/nps-sistemas/detractores/sheets", data=_form_sheets(f_estado="resuelto"), follow_redirects=True)
    assert "No hay detractores con estos filtros" in r.get_data(as_text=True)


def test_filas_para_sheets_sin_duplicados_y_con_zona_horaria():
    detractores = [
        {"id": "a", "sistema": "thunder", "sistema_nombre": "OffersFlow", "telefono": "+1 (305) 555-0000",
         "nombre": "Ana", "puntaje": 2.0, "comentario": "", "creado_ms": 1764500000000, "region": "Miami, FL"},
        {"id": "b", "sistema": "thunder", "sistema_nombre": "OffersFlow", "telefono": "13055550000",
         "nombre": "Ana", "puntaje": 4.0, "comentario": "viejo", "creado_ms": 1764400000000, "region": ""},
    ]
    filas, duplicados = nps_sistemas._filas_para_sheets(detractores)
    assert duplicados == 1 and len(filas) == 1
    assert filas[0]["Perfil"].endswith("/offersflow/users/%2B13055550000")
    assert filas[0]["Nota"].endswith("sin comentario")
    assert filas[0]["TZ"] != "Sin asignar"


# ---------------------------------------------------------------------------
# Rango de fechas y sistemas elegidos
# ---------------------------------------------------------------------------


def test_vista_con_rango_y_sistemas_solo_consulta_los_elegidos(monkeypatch):
    import app as app_module

    pedidos = {}

    def falso(desde, hasta, claves=None):
        pedidos.update(desde=desde, hasta=hasta, claves=claves)
        return {c: {"respuestas": [], "error": ""} for c in claves}

    monkeypatch.setattr(multiadmin_nps, "listar_todos", falso)
    monkeypatch.setattr(nps_sistemas, "obtener_store", lambda: MemoriaNpsStore())
    html = app_module.app.test_client().get(
        "/nps-sistemas/?desde=2026-11-03&hasta=2026-11-20&sistemas=paripe&sistemas=chispita"
    ).get_data(as_text=True)
    assert pedidos["claves"] == ["paripe", "chispita"]
    # Una sola consulta que también cubre el periodo anterior (16 oct – 2 nov) para comparar.
    assert pedidos["desde"] == _ms(2026, 10, 16, 0)
    assert "Paripe, Chispita" in html and "3 nov – 20 nov 2026" in html
    assert "<th scope=\"row\">Compinche</th>" not in html
    assert "parcial" in html  # la semana del 2 nov queda cortada por el 3


def test_comentarios_clic_en_sistema_deja_solo_ese(cliente):
    client, _ = cliente
    html = client.get("/nps-sistemas/comentarios").get_data(as_text=True)
    assert "sistemas=compinche" in html


def test_tabla_por_semana_con_decimales_y_grafico():
    from datetime import timedelta

    lunes = [date(2026, 11, 23)]
    ms = _ms(2026, 11, 24)
    respuestas = [{"puntaje": 10, "creado_ms": ms}] * 5 + [{"puntaje": 8, "creado_ms": ms}, {"puntaje": 2, "creado_ms": ms}]
    tabla = nps_calculo.tabla({"compinche": {"respuestas": respuestas, "error": ""},
                               "paripe": {"respuestas": [{"puntaje": 10, "creado_ms": ms}], "error": ""}},
                              lunes, {"compinche": "Compinche", "paripe": "Paripe"})
    assert tabla["filas"][0]["celdas"][0]["nps_decimal"] == 57.14
    grafico = nps_sistemas._grafico_semanas(tabla, ["23 nov"])
    nombres = [l["nombre"] for l in grafico["lineas"]]
    assert nombres == ["Compinche", "Total"]  # Paripe (1 respuesta) no es confiable y se omite
    assert grafico["lineas"][0]["puntos"][0]["valor"] == 57.14


def test_vista_muestra_grafico_y_nps_con_decimales(cliente, monkeypatch):
    client, _ = cliente
    ms = int(datetime.now(NY).timestamp() * 1000) - 3600_000
    todos = {c: {"respuestas": [], "error": ""} for c, _ in multiadmin_nps.SISTEMAS}
    todos["compinche"]["respuestas"] = [
        {"id": str(i), "telefono": "", "nombre": "", "puntaje": 10.0 if i < 5 else 2.0, "comentario": "", "creado_ms": ms}
        for i in range(7)
    ]
    monkeypatch.setattr(multiadmin_nps, "listar_todos", lambda d, h, claves=None: todos)
    html = client.get("/nps-sistemas/").get_data(as_text=True)
    assert "42.86" in html  # (5 - 2) / 7
    assert "nps-grafico__svg" in html


# ---------------------------------------------------------------------------
# Pestañas: Resumen con cambio frente al periodo anterior, plazo de detractores e Informes
# ---------------------------------------------------------------------------


def test_periodo_anterior_misma_duracion():
    from utils import nps_periodo

    assert nps_periodo.periodo_anterior(date(2026, 11, 3), date(2026, 11, 20)) == (date(2026, 10, 16), date(2026, 11, 2))
    assert nps_periodo.periodo_anterior(date(2026, 12, 1), date(2026, 12, 1)) == (date(2026, 11, 30), date(2026, 11, 30))


def test_resumen_compara_con_el_periodo_anterior(monkeypatch):
    import app as app_module

    actual, anterior = _ms(2026, 11, 10, 12), _ms(2026, 10, 25, 12)
    todos = {c: {"respuestas": [], "error": ""} for c, _ in multiadmin_nps.SISTEMAS}
    # Periodo: 6 promotores y 2 detractores → 50.00. Anterior: 3 promotores y 3 detractores → 0.00.
    todos["compinche"]["respuestas"] = (
        [{"id": f"a{i}", "puntaje": 10.0 if i < 6 else 2.0, "creado_ms": actual} for i in range(8)]
        + [{"id": f"b{i}", "puntaje": 10.0 if i < 3 else 1.0, "creado_ms": anterior} for i in range(6)]
    )
    todos["paripe"]["respuestas"] = [{"id": "p", "puntaje": 10.0, "creado_ms": actual}]  # 1 respuesta: sin cambio
    monkeypatch.setattr(multiadmin_nps, "listar_todos", lambda d, h, claves=None: todos)
    monkeypatch.setattr(nps_sistemas, "obtener_store", lambda: MemoriaNpsStore())
    html = app_module.app.test_client().get("/nps-sistemas/?desde=2026-11-03&hasta=2026-11-20").get_data(as_text=True)
    assert ">50.00<" in html
    assert "▲ +50.00" in html and "0.00 del 16 oct – 2 nov 2026" in html
    assert "77.8% promotores" in html  # 7 de 9 en el total


def test_plazo_de_contacto():
    hora = 3_600_000
    assert nps_sistemas._plazo(0, 10 * hora) == {"vencido": False, "texto": "Vence en 38 h"}
    assert nps_sistemas._plazo(0, 60 * hora) == {"vencido": True, "texto": "Fuera de plazo · hace 12 h"}
    assert nps_sistemas._plazo(0, 148 * hora)["texto"] == "Fuera de plazo · hace 4 días"


def test_filtro_fuera_de_plazo(cliente, monkeypatch):
    client, _ = cliente
    viejo = int(datetime.now(NY).timestamp() * 1000) - 72 * 3_600_000
    todos = _respuestas_falsas()
    todos["compinche"]["respuestas"].append(
        {"id": "d2", "telefono": "+1999", "nombre": "Olvidado", "puntaje": 3.0, "comentario": "", "creado_ms": viejo}
    )
    monkeypatch.setattr(multiadmin_nps, "listar_todos", lambda d, h, claves=None: todos)
    html = client.get("/nps-sistemas/detractores?estado=fuera_plazo").get_data(as_text=True)
    assert "Olvidado" in html and "Erick" not in html
    assert "Fuera de plazo · hace 24 h" in html


def test_pestana_informes(cliente):
    client, _ = cliente
    html = client.get("/nps-sistemas/informes?prueba=1").get_data(as_text=True)
    assert "Generar informe" in html and "Informes generados" in html
    assert 'aria-current="page"' in html and "Editar criterio" in html
