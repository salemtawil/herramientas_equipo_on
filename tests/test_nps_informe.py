from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from utils import nps_ia, nps_informe

NY = ZoneInfo("America/New_York")
NOMBRES = {"compinche": "Compinche", "paripe": "Paripe"}


def _ms(y, m, d, h=12):
    return int(datetime(y, m, d, h, tzinfo=NY).timestamp() * 1000)


def _r(puntaje, ms, comentario=""):
    return {"id": str(ms) + str(puntaje), "puntaje": puntaje, "creado_ms": ms, "comentario": comentario}


# ---------------------------------------------------------------------------
# Periodos
# ---------------------------------------------------------------------------


def test_periodos_semanales_empiezan_en_la_ultima_semana_completa():
    ahora = datetime(2026, 11, 30, 10, tzinfo=NY)  # lunes
    periodos = nps_informe.periodos_disponibles("semanal", ahora)
    assert len(periodos) == 12
    assert (periodos[0]["inicio"], periodos[0]["fin"]) == (date(2026, 11, 23), date(2026, 11, 29))


def test_periodos_mensuales_y_anterior_de_enero():
    ahora = datetime(2026, 11, 30, 10, tzinfo=NY)
    periodos = nps_informe.periodos_disponibles("mensual", ahora)
    assert len(periodos) == 6
    assert (periodos[0]["inicio"], periodos[0]["fin"]) == (date(2026, 10, 1), date(2026, 10, 31))
    assert periodos[0]["etiqueta"] == "Octubre 2026"
    assert nps_informe.periodo_anterior("mensual", date(2026, 1, 1)) == (date(2025, 12, 1), date(2025, 12, 31))


def test_rango_de_un_mes_en_hora_de_nueva_york():
    desde, hasta = nps_informe.rango_ms(date(2026, 11, 1), date(2026, 11, 30))
    assert desde == _ms(2026, 11, 1, 0)
    assert hasta == int(datetime(2026, 12, 1, tzinfo=NY).timestamp() * 1000) - 1


def test_tendencia_incluye_el_periodo_actual_al_final():
    serie = nps_informe.serie_tendencia("mensual", date(2026, 10, 1))
    assert len(serie) == 6
    assert serie[-1][0] == date(2026, 10, 1) and serie[0][0] == date(2026, 5, 1)


def test_construir_datos_calcula_actual_anterior_y_variacion():
    por_sistema = {
        "compinche": {"respuestas": [_r(10, _ms(2026, 10, 5)), _r(2, _ms(2026, 9, 5)), _r(10, _ms(2026, 9, 6))],
                      "error": ""},
        "paripe": {"respuestas": [], "error": "Multiadmin respondió 500 al pedir el NPS."},
    }
    datos = nps_informe.construir_datos("mensual", date(2026, 10, 1), por_sistema, NOMBRES)
    compinche = datos["sistemas"][0]
    assert compinche["actual"]["nps"] == 100
    assert compinche["anterior"]["nps"] == 0
    assert compinche["variacion"] == 100
    assert compinche["tendencia"][-2:] == [0, 100]
    assert datos["sistemas"][1]["error"].startswith("Multiadmin")
    assert datos["periodo"]["etiqueta"] == "Octubre 2026"


# ---------------------------------------------------------------------------
# Comentarios y prompt
# ---------------------------------------------------------------------------


def test_comentarios_priorizan_detractores_anonimizan_y_respetan_tope(monkeypatch):
    monkeypatch.setattr(nps_informe, "MAX_COMENTARIOS", 2)
    ms = _ms(2026, 10, 5)
    por_sistema = {"compinche": {"respuestas": [
        _r(10, ms, "excelente"),
        _r(8, ms, "bien"),
        _r(3, ms, "me cobraron doble, llamen al +1 305 555 1234"),
        _r(5, ms, ""),
    ]}}
    comentarios = nps_informe.seleccionar_comentarios(por_sistema, ms - 1, ms + 1, NOMBRES)
    assert [c["categoria"] for c in comentarios] == ["detractor", "pasivo"]
    assert "555" not in comentarios[0]["texto"] and "[teléfono]" in comentarios[0]["texto"]


def test_prompt_sin_comentarios_lo_indica_e_incluye_criterio():
    datos = nps_informe.construir_datos("semanal", date(2026, 11, 23), {"compinche": {"respuestas": []}}, NOMBRES)
    prompt = nps_informe.construir_prompt("Mi criterio", datos, [])
    assert "Mi criterio" in prompt and "No hubo comentarios" in prompt


def test_validar_analisis_tolera_campos_faltantes_y_sistemas_desconocidos():
    data = {
        "resumen_ejecutivo": ["Todo bien", "", 5],
        "sistemas": [{"clave": "compinche", "estado": "riesgo"}, {"clave": "inventado", "estado": "estable"}],
        "riesgos": [{"sistema": "x", "nivel": "rarísimo", "descripcion": "Sube el churn"},
                    {"sistema": "compinche", "nivel": "alto", "descripcion": "Cobros"}],
        "temas_detractores": [{"tema": "Cobros", "menciones": "abc"}],
    }
    a = nps_informe.validar_analisis(data, {"compinche"})
    assert a["resumen_ejecutivo"] == ["Todo bien", "5"]
    assert [s["clave"] for s in a["sistemas"]] == ["compinche"]
    assert [r["nivel"] for r in a["riesgos"]] == ["alto", "medio"]
    assert a["riesgos"][1]["sistema"] == "general"
    assert a["temas_detractores"][0]["menciones"] == 0
    assert a["recomendaciones"] == []
    assert nps_informe.validar_analisis(None, set())["sistemas"] == []


# ---------------------------------------------------------------------------
# Conexión con la IA (la misma de las auditorías)
# ---------------------------------------------------------------------------

from utils import ia_chat  # noqa: E402


class _Resp:
    def __init__(self, status, contenido="", texto=""):
        self.status_code = status
        self.text = texto
        self.headers = {}
        self._contenido = contenido

    def json(self):
        return {"choices": [{"message": {"content": self._contenido}}]}


@pytest.fixture
def ia_config(monkeypatch):
    monkeypatch.setenv("AUDITORIA_CHATS_AI_API_KEY", "clave-prueba")
    monkeypatch.setenv("AUDITORIA_CHATS_AI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
    monkeypatch.setenv("AUDITORIA_CHATS_AI_MODEL", "gemini-2.5-flash")
    enviados = []

    def instalar(*respuestas):
        cola = list(respuestas)

        def post(url, headers=None, json=None, timeout=None):
            enviados.append({"url": url, "json": json})
            return cola.pop(0)

        monkeypatch.setattr(ia_chat.requests, "post", post)
        return enviados

    return instalar


def test_usa_la_conexion_de_las_auditorias_y_solo_el_criterio_de_nps(ia_config):
    enviados = ia_config(_Resp(200, '{"resumen_ejecutivo": ["ok"]}'))
    datos = nps_informe.construir_datos("semanal", date(2026, 11, 23), {"compinche": {"respuestas": []}}, NOMBRES)
    prompt = nps_informe.construir_prompt("CRITERIO NPS DEL EQUIPO", datos, [])
    data, modelo = nps_ia.generar_json(prompt, nps_informe.SISTEMA_IA)
    assert data == {"resumen_ejecutivo": ["ok"]} and modelo == "gemini-2.5-flash"
    llamada = enviados[0]
    assert llamada["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    mensajes = llamada["json"]["messages"]
    assert [m["role"] for m in mensajes] == ["system", "user"]
    texto = " ".join(m["content"] for m in mensajes)
    assert "CRITERIO NPS DEL EQUIPO" in texto
    for propio_de_chats in ("QA-1.1", "Manual de procedimientos", "Primera respuesta", "PMF-"):
        assert propio_de_chats not in texto


def test_sin_clave_de_las_auditorias(monkeypatch):
    monkeypatch.delenv("AUDITORIA_CHATS_AI_API_KEY", raising=False)
    with pytest.raises(nps_ia.IAError, match="AUDITORIA_CHATS_AI_API_KEY"):
        nps_ia.generar_json("p", "s")


def test_limite_usa_el_modelo_de_respaldo(ia_config, monkeypatch):
    monkeypatch.setenv("AUDITORIA_CHATS_AI_MODEL_RESPALDO", "gemini-2.5-flash-lite")
    enviados = ia_config(_Resp(429, texto="rate limit"), _Resp(200, '{"recomendaciones": ["x"]}'))
    data, modelo = nps_ia.generar_json("p", "s")
    assert modelo == "gemini-2.5-flash-lite" and data == {"recomendaciones": ["x"]}
    assert [e["json"]["model"] for e in enviados] == ["gemini-2.5-flash", "gemini-2.5-flash-lite"]


@pytest.mark.parametrize("respuesta, texto", [
    (_Resp(429, texto="rate limit"), "Límite"),
    (_Resp(401), "rechazó la clave"),
    (_Resp(200, "esto no es json"), "JSON válido"),
])
def test_errores_legibles(ia_config, respuesta, texto):
    ia_config(respuesta)
    with pytest.raises(nps_ia.IAError, match=texto):
        nps_ia.generar_json("p", "s")


# ---------------------------------------------------------------------------
# Almacén
# ---------------------------------------------------------------------------

from utils.nps_informe_store import MemoriaNpsInformeStore  # noqa: E402


def test_criterios_versionados_con_una_sola_activa():
    store = MemoriaNpsInformeStore()
    assert store.criterio_activo() is None
    store.guardar_criterio("v1", "Ana")
    store.guardar_criterio("v2", "Ana")
    assert store.criterio_activo()["version"] == 2
    store.activar_criterio(1)
    assert store.criterio_activo()["texto"] == "v1"
    assert [c["version"] for c in store.versiones_criterio()] == [2, 1]
    assert sum(c["activo"] for c in store.versiones_criterio()) == 1
    assert store.activar_criterio(9) is None


def test_informes_se_guardan_y_listan_del_mas_nuevo():
    store = MemoriaNpsInformeStore()
    a = store.guardar_informe({"etiqueta": "A"})
    store.guardar_informe({"etiqueta": "B"})
    assert [i["etiqueta"] for i in store.listar_informes()] == ["B", "A"]
    assert store.obtener_informe(a["id"])["etiqueta"] == "A"
    assert store.obtener_informe("no-existe") is None


# ---------------------------------------------------------------------------
# Rutas
# ---------------------------------------------------------------------------

from tools import nps_sistemas  # noqa: E402
from utils import multiadmin_nps  # noqa: E402

ANALISIS_IA = {
    "resumen_ejecutivo": ["Paripe cae fuerte por cobros duplicados."],
    "sistemas": [{"clave": "compinche", "estado": "riesgo", "lectura": "Baja por cobros.", "temas": ["cobros"]}],
    "riesgos": [{"sistema": "compinche", "nivel": "alto", "descripcion": "Cobros duplicados", "evidencia": "3 comentarios",
                 "recomendacion": "Revisar pasarela"}],
    "temas_detractores": [{"tema": "Cobros", "menciones": 3, "sistemas": ["compinche"], "ejemplo": "me cobraron doble"}],
    "recomendaciones": ["Auditar la pasarela de pagos"],
}


def _todos(errores=False):
    periodo = nps_informe.periodos_disponibles("semanal")[0]
    ms = nps_informe.rango_ms(periodo["inicio"], periodo["fin"])[0] + 3600_000
    todos = {c: {"respuestas": [], "error": "Multiadmin respondió 500 al pedir el NPS." if errores else ""}
             for c, _ in multiadmin_nps.SISTEMAS}
    if not errores:
        todos["compinche"]["respuestas"] = [
            {"id": "a", "puntaje": 2.0, "creado_ms": ms, "comentario": "me cobraron doble", "nombre": "X", "telefono": "+1"},
            {"id": "b", "puntaje": 10.0, "creado_ms": ms, "comentario": "", "nombre": "Y", "telefono": "+2"},
        ]
    return periodo, todos


@pytest.fixture
def app_informe(monkeypatch):
    import app as app_module

    store = MemoriaNpsInformeStore()
    monkeypatch.setattr(nps_sistemas, "obtener_store_informes", lambda: store)
    monkeypatch.setattr(nps_sistemas.multiadmin_nps, "listar_todos", lambda d, h, claves=None: _todos()[1])
    llamadas = []

    def gemini_falso(prompt, sistema):
        llamadas.append(prompt)
        return ANALISIS_IA, "gemini-2.5-flash"

    monkeypatch.setattr(nps_sistemas.nps_ia, "generar_json", gemini_falso)
    return app_module.app.test_client(), store, llamadas


def _form(periodo, **extra):
    return dict({"tipo": "semanal", "periodo_semanal": periodo["inicio"].isoformat(), "creado_por": "Salem"}, **extra)


def test_generar_guarda_y_el_informe_muestra_numeros_y_texto(app_informe):
    client, store, llamadas = app_informe
    periodo, _ = _todos()
    r = client.post("/nps-sistemas/informes", data=_form(periodo))
    assert r.status_code == 302 and "/nps-sistemas/informes/" in r.headers["Location"]
    informe = store.listar_informes()[0]
    assert informe["criterio_version"] is None and informe["creado_por"] == "Salem"
    assert informe["datos"]["sistemas"][0]["actual"]["nps"] == 0
    assert "me cobraron doble" in llamadas[0] and "+1" not in llamadas[0].split("COMENTARIOS")[1]
    html = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "Informe ejecutivo de NPS" in html
    assert "Paripe cae fuerte por cobros duplicados." in html
    assert "Auditar la pasarela de pagos" in html
    assert "En riesgo" in html


def test_error_de_gemini_no_guarda(app_informe, monkeypatch):
    client, store, _ = app_informe

    def falla(prompt, sistema):
        raise nps_sistemas.nps_ia.IAError("Gemini respondió límite de uso o cuota insuficiente. Intenta más tarde.")

    monkeypatch.setattr(nps_sistemas.nps_ia, "generar_json", falla)
    r = client.post("/nps-sistemas/informes", data=_form(_todos()[0]), follow_redirects=True)
    assert "No se generó el informe" in r.get_data(as_text=True)
    assert store.listar_informes() == []


def test_si_fallan_todos_los_sistemas_no_llama_a_gemini(app_informe, monkeypatch):
    client, store, llamadas = app_informe
    monkeypatch.setattr(nps_sistemas.multiadmin_nps, "listar_todos", lambda d, h, claves=None: _todos(errores=True)[1])
    r = client.post("/nps-sistemas/informes", data=_form(_todos()[0]), follow_redirects=True)
    assert "No se pudo leer el NPS de ningún sistema" in r.get_data(as_text=True)
    assert llamadas == [] and store.listar_informes() == []


def test_periodo_invalido_y_informe_inexistente(app_informe):
    client, store, llamadas = app_informe
    client.post("/nps-sistemas/informes", data={"tipo": "semanal", "periodo_semanal": "1999-01-04"})
    assert llamadas == []
    assert client.get("/nps-sistemas/informes/no-existe").status_code == 404


def test_criterio_versionado_y_usado_en_el_informe(app_informe):
    client, store, llamadas = app_informe
    assert "criterio base" in client.get("/nps-sistemas/criterio").get_data(as_text=True)
    client.post("/nps-sistemas/criterio", data={"texto": "Criterio uno", "creado_por": "Ana"})
    client.post("/nps-sistemas/criterio", data={"texto": "Criterio dos", "creado_por": "Ana"})
    assert store.criterio_activo()["version"] == 2
    client.post("/nps-sistemas/criterio/1/activar")
    assert store.criterio_activo()["texto"] == "Criterio uno"
    client.post("/nps-sistemas/informes", data=_form(_todos()[0]))
    assert "Criterio uno" in llamadas[-1]
    assert store.listar_informes()[0]["criterio_version"] == 1


def test_criterio_vacio_no_se_guarda(app_informe):
    client, store, _ = app_informe
    client.post("/nps-sistemas/criterio", data={"texto": "   "})
    assert store.versiones_criterio() == []


def test_modo_prueba_no_toca_supabase(app_informe, monkeypatch):
    client, _, _ = app_informe

    def prohibido():
        raise AssertionError("Modo prueba no debe usar Supabase")

    monkeypatch.setattr(nps_sistemas, "obtener_store_informes", prohibido)
    monkeypatch.setattr(nps_sistemas, "STORE_INFORMES_PRUEBA", MemoriaNpsInformeStore())
    r = client.post("/nps-sistemas/informes", data=_form(_todos()[0], prueba="1"))
    assert "prueba=1" in r.headers["Location"]
    assert len(nps_sistemas.STORE_INFORMES_PRUEBA.listar_informes()) == 1
    assert "Modo prueba" in client.get(r.headers["Location"]).get_data(as_text=True)


def test_informe_personalizado_con_sistemas_elegidos(app_informe, monkeypatch):
    client, store, llamadas = app_informe
    pedidos = {}

    def falso(desde, hasta, claves=None):
        pedidos.update(desde=desde, hasta=hasta, claves=claves)
        return {c: v for c, v in _todos()[1].items() if c in claves}

    monkeypatch.setattr(nps_sistemas.multiadmin_nps, "listar_todos", falso)
    hoy = nps_informe._hoy()
    desde = hoy.replace(day=1) if hoy.day > 3 else hoy
    r = client.post("/nps-sistemas/informes", data={
        "tipo": "personalizado", "inf_desde": desde.isoformat(), "inf_hasta": hoy.isoformat(),
        "inf_sistemas": ["compinche", "paripe"],
    })
    assert r.status_code == 302 and "/nps-sistemas/informes/" in r.headers["Location"]
    informe = store.listar_informes()[0]
    assert informe["tipo"] == "personalizado"
    assert pedidos["claves"] == ["compinche", "paripe"]
    assert [s["clave"] for s in informe["datos"]["sistemas"]] == ["compinche", "paripe"]
    assert informe["datos"]["sistemas_elegidos"] == ["compinche", "paripe"]
    # El periodo anterior tiene la misma duración y se pidió al multiadmin.
    dias = (hoy - desde).days + 1
    assert pedidos["desde"] <= nps_informe.rango_ms(desde - timedelta(days=dias), desde)[0]


def test_informe_personalizado_sin_fechas_no_genera(app_informe):
    client, store, llamadas = app_informe
    r = client.post("/nps-sistemas/informes", data={"tipo": "personalizado"}, follow_redirects=True)
    assert "Elige las fechas Desde y Hasta" in r.get_data(as_text=True)
    assert llamadas == [] and store.listar_informes() == []


def test_periodo_personalizado_anterior_y_tendencia():
    inicio, fin = date(2026, 11, 3), date(2026, 11, 20)
    assert nps_informe.periodo_anterior("personalizado", inicio, fin) == (date(2026, 10, 16), date(2026, 11, 2))
    serie = nps_informe.serie_tendencia("personalizado", inicio, fin)
    assert [(i, f) for i, f, _ in serie] == [
        (date(2026, 11, 3), date(2026, 11, 8)),
        (date(2026, 11, 9), date(2026, 11, 15)),
        (date(2026, 11, 16), date(2026, 11, 20)),
    ]
    assert nps_informe.etiqueta("personalizado", inicio, fin) == "3 nov – 20 nov 2026"


def test_informe_muestra_nps_y_variacion_con_decimales(app_informe):
    client, store, _ = app_informe
    periodo, _ = _todos()
    r = client.post("/nps-sistemas/informes", data=_form(periodo))
    datos = store.listar_informes()[0]["datos"]
    assert isinstance(datos["total"]["tendencia"][-1], float)
    html = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "0.00" in html  # 1 promotor y 1 detractor


def test_variacion_con_decimales():
    a = {"nps_decimal": 71.43}
    b = {"nps_decimal": 75.72}
    assert nps_informe._variacion(a, b) == -4.29
