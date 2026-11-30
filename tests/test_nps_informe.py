from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from utils import nps_gemini, nps_informe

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
# Gemini
# ---------------------------------------------------------------------------


class _Resp:
    def __init__(self, status, data):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._data = data

    def json(self):
        return self._data


class _Sesion:
    def __init__(self, respuesta):
        self.respuesta = respuesta
        self.cuerpo = None

    def post(self, url, headers=None, json=None, timeout=None):
        self.cuerpo = json
        return self.respuesta


def _gemini_texto(texto):
    return {"candidates": [{"content": {"parts": [{"text": texto}]}}]}


def test_gemini_devuelve_json_y_modelo(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "clave-prueba")
    sesion = _Sesion(_Resp(200, _gemini_texto('{"resumen_ejecutivo": ["ok"]}')))
    data, modelo = nps_gemini.generar_json("prompt", "sistema", sesion=sesion)
    assert data == {"resumen_ejecutivo": ["ok"]}
    assert modelo == "gemini-2.5-flash"
    assert sesion.cuerpo["generationConfig"]["responseMimeType"] == "application/json"


def test_gemini_sin_clave(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(nps_gemini.GeminiError, match="GEMINI_API_KEY"):
        nps_gemini.generar_json("p", "s", sesion=_Sesion(_Resp(200, {})))


@pytest.mark.parametrize("respuesta, texto", [
    (_Resp(429, {}), "límite"),
    (_Resp(200, _gemini_texto("esto no es json")), "no es JSON"),
    (_Resp(200, {"candidates": []}), "no devolvió contenido"),
])
def test_gemini_errores_legibles(monkeypatch, respuesta, texto):
    monkeypatch.setenv("GEMINI_API_KEY", "clave-prueba")
    with pytest.raises(nps_gemini.GeminiError, match=texto):
        nps_gemini.generar_json("p", "s", sesion=_Sesion(respuesta))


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
    monkeypatch.setattr(nps_sistemas.multiadmin_nps, "listar_todos", lambda d, h: _todos()[1])
    llamadas = []

    def gemini_falso(prompt, sistema):
        llamadas.append(prompt)
        return ANALISIS_IA, "gemini-2.5-flash"

    monkeypatch.setattr(nps_sistemas.nps_gemini, "generar_json", gemini_falso)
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
        raise nps_sistemas.nps_gemini.GeminiError("Gemini respondió límite de uso o cuota insuficiente. Intenta más tarde.")

    monkeypatch.setattr(nps_sistemas.nps_gemini, "generar_json", falla)
    r = client.post("/nps-sistemas/informes", data=_form(_todos()[0]), follow_redirects=True)
    assert "No se generó el informe" in r.get_data(as_text=True)
    assert store.listar_informes() == []


def test_si_fallan_todos_los_sistemas_no_llama_a_gemini(app_informe, monkeypatch):
    client, store, llamadas = app_informe
    monkeypatch.setattr(nps_sistemas.multiadmin_nps, "listar_todos", lambda d, h: _todos(errores=True)[1])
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
