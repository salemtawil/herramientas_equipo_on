from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from utils import multiadmin_nps, nps_comentarios

NY = ZoneInfo("America/New_York")
NOMBRES = {"compinche": "Compinche", "paripe": "Paripe"}


def _ms(y, m, d, h=12):
    return int(datetime(y, m, d, h, tzinfo=NY).timestamp() * 1000)


def _r(puntaje, ms, comentario="", nombre="Ana", telefono="+15550001111"):
    return {"id": f"{ms}-{puntaje}", "puntaje": puntaje, "creado_ms": ms, "comentario": comentario,
            "nombre": nombre, "telefono": telefono}


POR_SISTEMA = {
    "compinche": {"respuestas": [
        _r(10.0, _ms(2026, 11, 24), "Excelente servicio"),
        _r(3.0, _ms(2026, 11, 25), "Me Cobró doble"),
        _r(9.0, _ms(2026, 11, 26), "   "),
        _r(8.0, _ms(2026, 11, 26)),
    ], "error": ""},
    "paripe": {"respuestas": [], "error": "Multiadmin respondió 500 al pedir el NPS."},
}


def test_solo_respuestas_con_texto_y_de_la_mas_reciente():
    filas = nps_comentarios.con_comentario(POR_SISTEMA, NOMBRES)
    assert [f["comentario"] for f in filas] == ["Me Cobró doble", "Excelente servicio"]
    assert filas[0]["categoria"] == "detractor"


def test_resumen_por_sistema_cuenta_comentarios_y_error():
    compinche, paripe = nps_comentarios.resumen_por_sistema(POR_SISTEMA, NOMBRES)
    assert (compinche["respuestas"], compinche["comentarios"], compinche["pct"]) == (4, 2, 50)
    assert paripe["error"].startswith("Multiadmin") and paripe["pct"] is None


def test_busqueda_sin_mayusculas_ni_acentos_y_filtros():
    filas = nps_comentarios.con_comentario(POR_SISTEMA, NOMBRES)
    assert len(nps_comentarios.filtrar(filas, texto="COBRO")) == 1
    assert len(nps_comentarios.filtrar(filas, categoria="promotor")) == 1
    assert nps_comentarios.filtrar(filas, sistema="paripe") == []
    assert len(nps_comentarios.filtrar(filas, semana=date(2026, 11, 23))) == 2
    assert nps_comentarios.filtrar(filas, semana=date(2026, 11, 30)) == []


@pytest.mark.parametrize("pedida, esperada", [("999", 3), ("abc", 1), ("0", 1), ("2", 2)])
def test_paginar_corrige_paginas_fuera_de_rango(pedida, esperada):
    filas, pagina, total = nps_comentarios.paginar(list(range(120)), pedida)
    assert (pagina, total) == (esperada, 3)
    assert len(filas) == (20 if esperada == 3 else 50)


def test_anexo_por_sistema_separa_0_7_y_8_10_y_agrupa_sin_comentario():
    ms = _ms(2026, 10, 5)
    por_sistema = {"compinche": {"respuestas": [
        _r(10.0, ms + 1, "genial"),
        _r(8.0, ms + 4, "bien"),
        _r(7.0, ms + 2, "regular"),
        _r(2.0, ms, "llamen al +1 305 555 1234"),
        _r(0.0, ms + 5, "horrible"),
        _r(10.0, ms + 6, telefono="+1999"),
        _r(10.0, ms + 7, "   ", telefono="+1888"),
        _r(3.0, ms + 8, telefono="+1777"),
        _r(5.0, _ms(2026, 9, 5), "fuera del periodo"),
    ]}, "paripe": {"respuestas": [], "error": "500"}}
    sistemas = nps_comentarios.anexo_por_sistema(por_sistema, _ms(2026, 10, 1, 0), _ms(2026, 10, 31, 23), NOMBRES)
    assert [s["clave"] for s in sistemas] == ["compinche"]  # sin respuestas en el periodo, no aparece
    s = sistemas[0]
    assert (s["respuestas"], s["con_comentario"], s["sin_comentario"]) == (8, 5, 3)
    assert (s["promotores"], s["pasivos"], s["detractores"]) == (3, 2, 3)
    bajo, alto = s["grupos"]
    assert (bajo["titulo"], alto["titulo"]) == ("Puntaje bajo (0–7)", "Puntaje alto (8–10)")
    assert [f["puntaje"] for f in bajo["filas"]] == [0, 2, 7]  # los más bajos primero
    assert [f["puntaje"] for f in alto["filas"]] == [8, 10]  # el 8 va con los altos
    assert set(bajo["filas"][0]) == {"puntaje", "categoria", "telefono", "texto", "fecha"}  # sin nombre
    assert "555" not in bajo["filas"][1]["texto"]  # el teléfono escrito en el comentario se oculta
    assert s["sin_comentario_por_puntaje"] == [
        {"puntaje": 3, "categoria": "detractor", "cantidad": 1, "telefonos": ["+1777"]},
        {"puntaje": 10, "categoria": "promotor", "cantidad": 2, "telefonos": ["+1999", "+1888"]},
    ]


def test_anexo_por_sistema_no_tiene_tope():
    ms = _ms(2026, 10, 5)
    muchos = [_r(3.0, ms + i, f"comentario {i}") for i in range(400)]
    sistemas = nps_comentarios.anexo_por_sistema({"paripe": {"respuestas": muchos}}, ms - 1, ms + 1000, NOMBRES)
    assert len(sistemas[0]["grupos"][0]["filas"]) == 400


def test_grupo_de():
    assert [nps_comentarios.grupo_de(p) for p in (0, 7, 8, 10, None)] == ["bajo", "bajo", "alto", "alto", None]


def test_conteo_por_grupo():
    filas = nps_comentarios.con_comentario(POR_SISTEMA, NOMBRES)
    assert nps_comentarios.conteo_por_grupo(filas) == {"bajo": 1, "alto": 1}


# ---------------------------------------------------------------------------
# Rutas
# ---------------------------------------------------------------------------

import csv  # noqa: E402
import io  # noqa: E402

from tools import nps_sistemas  # noqa: E402
from utils import nps_informe  # noqa: E402
from utils.nps_informe_store import MemoriaNpsInformeStore  # noqa: E402


def _todos_reciente():
    ms = int(datetime.now(NY).timestamp() * 1000) - 3600_000
    todos = {c: {"respuestas": [], "error": ""} for c, _ in multiadmin_nps.SISTEMAS}
    todos["compinche"]["respuestas"] = [
        _r(2.0, ms, 'Me cobró "doble", otra vez\nsegunda línea', nombre="Erick", telefono="+13170000000"),
        _r(10.0, ms - 1000, "Excelente"),
        _r(9.0, ms - 2000, ""),
    ]
    todos["paripe"]["error"] = "Multiadmin respondió 500 al pedir el NPS."
    return todos


@pytest.fixture
def cliente(monkeypatch):
    import app as app_module

    monkeypatch.setattr(nps_sistemas.multiadmin_nps, "listar_todos", lambda d, h, claves=None: _todos_reciente())
    return app_module.app.test_client()


def test_pagina_abre_en_puntaje_bajo_con_pestanas_y_aviso_por_sistema(cliente):
    html = cliente.get("/nps-sistemas/comentarios").get_data(as_text=True)
    assert "Erick" in html and "Excelente" not in html  # abre en puntaje bajo
    assert "Puntaje bajo (0–7)" in html and "Puntaje alto (8–10)" in html
    html_alto = cliente.get("/nps-sistemas/comentarios?tipo=alto").get_data(as_text=True)
    assert "Excelente" in html_alto and "Erick" not in html_alto
    assert "2 de 3" in html  # Compinche: 2 comentarios de 3 respuestas
    assert "no se pudo consultar" in html
    assert "Sin comentario" not in html


def test_busqueda_y_tipo_invalido(cliente):
    html = cliente.get("/nps-sistemas/comentarios?q=COBRO").get_data(as_text=True)
    assert "Erick" in html
    html = cliente.get("/nps-sistemas/comentarios?q=excelente&tipo=alto").get_data(as_text=True)
    assert "Excelente" in html
    html = cliente.get("/nps-sistemas/comentarios?tipo=todos").get_data(as_text=True)
    assert "Erick" in html and "Excelente" not in html  # un tipo inválido vuelve a puntaje bajo


def test_csv_escapa_comas_comillas_y_saltos(cliente):
    r = cliente.get("/nps-sistemas/comentarios.csv?tipo=bajo")
    assert r.mimetype == "text/csv"
    filas = list(csv.reader(io.StringIO(r.get_data(as_text=True).lstrip("\ufeff"))))
    assert filas[0][0] == "Sistema"
    assert filas[1][3] == 'Me cobró "doble", otra vez\nsegunda línea'
    assert filas[1][:3] == ["Compinche", "2", "Detractor"]
    assert len(filas) == 2


def test_informe_guarda_y_muestra_anexo_sin_datos_personales(monkeypatch):
    import app as app_module

    periodo = nps_informe.periodos_disponibles("semanal")[0]
    ms = nps_informe.rango_ms(periodo["inicio"], periodo["fin"])[0] + 3600_000
    todos = {c: {"respuestas": [], "error": ""} for c, _ in multiadmin_nps.SISTEMAS}
    todos["compinche"]["respuestas"] = [
        _r(2.0, ms, "llámenme al +1 305 555 1234, me cobraron doble", nombre="Erick", telefono="+13170000000"),
        _r(10.0, ms + 1, nombre="Luz", telefono="+13170000001"),
    ]
    store = MemoriaNpsInformeStore()
    monkeypatch.setattr(nps_sistemas, "obtener_store_informes", lambda: store)
    monkeypatch.setattr(nps_sistemas.multiadmin_nps, "listar_todos", lambda d, h, claves=None: todos)
    monkeypatch.setattr(nps_sistemas.nps_ia, "generar_json", lambda p, s: ({"resumen_ejecutivo": ["ok"]}, "modelo"))
    client = app_module.app.test_client()
    r = client.post("/nps-sistemas/informes",
                    data={"tipo": "semanal", "periodo_semanal": periodo["inicio"].isoformat()})
    informe = store.listar_informes()[0]
    anexo = informe["datos"]["anexo_respuestas"]
    assert [(b["clave"], b["respuestas"], b["con_comentario"]) for b in anexo] == [("compinche", 2, 1)]
    html = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "Anexo · Todas las respuestas del periodo" in html
    assert "Comentarios · Puntaje bajo (0–7)" in html and "Comentarios · Puntaje alto (8–10)" in html
    assert "Sin comentarios de puntaje alto (8–10)." in html
    assert "+13170000001" in html  # la respuesta sin comentario aparece agrupada con su teléfono
    assert "me cobraron doble" in html
    assert "555 1234" not in html and "Erick" not in html and "Luz" not in html  # sin nombre; lo escrito en el comentario se oculta
    assert "+13170000000" in html  # el teléfono del usuario sí aparece


def test_informe_con_anexo_del_formato_anterior_se_sigue_viendo(monkeypatch):
    import app as app_module

    store = MemoriaNpsInformeStore()
    datos = nps_informe.construir_datos("semanal", nps_informe.periodos_disponibles("semanal")[0]["inicio"],
                                        {"compinche": {"respuestas": []}}, NOMBRES)
    datos["anexo_comentarios"] = [{"clave": "compinche", "nombre": "Compinche", "respuestas": 3, "comentarios": 1,
                                   "omitidos": 0, "filas": [{"puntaje": 2, "categoria": "detractor",
                                                             "texto": "comentario viejo", "fecha": "01/11"}]}]
    informe = store.guardar_informe({"tipo": "semanal", "etiqueta": "Viejo", "datos": datos, "analisis": {},
                                     "modelo": "m", "criterio_version": None, "created_at": ""})
    monkeypatch.setattr(nps_sistemas, "obtener_store_informes", lambda: store)
    html = app_module.app.test_client().get(f"/nps-sistemas/informes/{informe['id']}").get_data(as_text=True)
    assert "Anexo · Comentarios del periodo" in html and "comentario viejo" in html


def test_informe_viejo_sin_anexo_se_muestra(monkeypatch):
    import app as app_module

    store = MemoriaNpsInformeStore()
    datos = nps_informe.construir_datos("semanal", nps_informe.periodos_disponibles("semanal")[0]["inicio"],
                                        {"compinche": {"respuestas": []}}, NOMBRES)
    informe = store.guardar_informe({"tipo": "semanal", "etiqueta": "Viejo", "datos": datos, "analisis": {},
                                     "modelo": "m", "criterio_version": None, "created_at": ""})
    monkeypatch.setattr(nps_sistemas, "obtener_store_informes", lambda: store)
    r = app_module.app.test_client().get(f"/nps-sistemas/informes/{informe['id']}")
    assert r.status_code == 200
    assert 'id="anexo"' not in r.get_data(as_text=True)


def test_informe_con_anexo_por_puntaje_se_sigue_viendo(monkeypatch):
    import app as app_module

    store = MemoriaNpsInformeStore()
    datos = nps_informe.construir_datos("semanal", nps_informe.periodos_disponibles("semanal")[0]["inicio"],
                                        {"compinche": {"respuestas": []}}, NOMBRES)
    datos["anexo_por_puntaje"] = [
        {"grupo": "bajo", "titulo": "Puntaje bajo (0–7)", "comentarios": 1, "bloques": [
            {"clave": "compinche", "nombre": "Compinche", "comentarios": 1, "filas": [
                {"puntaje": 2, "categoria": "detractor", "telefono": "+1", "texto": "comentario previo", "fecha": "01/11"}]}]},
        {"grupo": "alto", "titulo": "Puntaje alto (8–10)", "comentarios": 0, "bloques": []},
    ]
    informe = store.guardar_informe({"tipo": "semanal", "etiqueta": "Previo", "datos": datos, "analisis": {},
                                     "modelo": "m", "criterio_version": None, "created_at": ""})
    monkeypatch.setattr(nps_sistemas, "obtener_store_informes", lambda: store)
    html = app_module.app.test_client().get(f"/nps-sistemas/informes/{informe['id']}").get_data(as_text=True)
    assert "comentario previo" in html and "No hubo comentarios de puntaje alto" in html
