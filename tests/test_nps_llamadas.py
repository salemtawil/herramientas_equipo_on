import io
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tools import nps_sistemas
from utils import multiadmin_nps, nps_llamadas
from utils.nps_seguimiento_store import MemoriaNpsStore

NY = ZoneInfo("America/New_York")
NOMBRES = {"compinche": "Compinche", "paripe": "Paripe"}

CSV_HOJA = (
    "Nombre,Telefono,Preferido,Perfil,Region,TZ,Agente,Contesto,SMS,Ticket,Nota,Respuesta,\r\n"
    "Ana,+13033562743,,,,Sin asignar,Angel Luis,TRUE,FALSE,,NPS 1/10 · Paripe · 03/11: sin comentario,"
    "\"indica que le bloquearon la cuenta, no dejó sugerencias\",\r\n"
    "Beto,+16155128438,,,,Sin asignar,LuisM,FALSE,TRUE,,NPS 2/10 · Paripe · 07/11: sin comentario,se deja mensaje y buzon,\r\n"
    "Caro,+17736107188,,,,Sin asignar,,FALSE,FALSE,,NPS 3/10 · Compinche · 10/11: lento,,\r\n"
    "Dani,+19999999999,,,,Sin asignar,Minerva,TRUE,FALSE,,,contestó,\r\n"
).encode("utf-8-sig")


def _d(sistema, id_, telefono, estado="pendiente", fecha="03/11/2026 10:00"):
    return {"sistema": sistema, "id": id_, "telefono": telefono, "estado": estado, "fecha": fecha}


def test_leer_csv_de_la_hoja_de_llamadas():
    filas = nps_llamadas.leer_csv(CSV_HOJA)
    assert len(filas) == 4
    ana = filas[0]
    assert (ana["telefono"], ana["agente"], ana["contesto"], ana["sms"]) == ("+13033562743", "Angel Luis", True, False)
    assert ana["respuesta"] == "indica que le bloquearon la cuenta, no dejó sugerencias"
    assert (ana["sistema"], ana["fecha"]) == ("Paripe", "03/11")
    assert filas[1]["sms"] is True and filas[1]["contesto"] is False


@pytest.mark.parametrize("contenido, texto", [
    (b"", "Elige el archivo"),
    (b"Nombre,Correo\nAna,a@b.c\n", "columna «Telefono»"),
])
def test_leer_csv_errores_legibles(contenido, texto):
    with pytest.raises(nps_llamadas.LlamadasError, match=texto):
        nps_llamadas.leer_csv(contenido)


def test_cruzar_marca_contactado_y_sin_respuesta_por_telefono():
    detractores = [
        _d("paripe", "a", "+1 (303) 356-2743"),
        _d("paripe", "b", "16155128438", fecha="07/11/2026 09:00"),
        _d("compinche", "c", "+17736107188"),
    ]
    r = nps_llamadas.cruzar(nps_llamadas.leer_csv(CSV_HOJA), detractores, NOMBRES)
    cambios = {d["id"]: datos for d, datos in r["cambios"]}
    assert cambios["a"] == {"estado": "contactado", "nota": "indica que le bloquearon la cuenta, no dejó sugerencias",
                            "atendido_por": "Angel Luis"}
    assert cambios["b"] == {"estado": "no_contesto", "nota": "se deja mensaje y buzon (se envió SMS)", "atendido_por": "LuisM"}
    assert "c" not in cambios  # Caro aún no fue llamada
    assert r["sin_llamar"] == 1
    assert r["no_encontrados"] == ["+19999999999"]


def test_cruzar_nunca_devuelve_un_caso_atras():
    detractores = [_d("paripe", "a", "+13033562743", estado="resuelto"), _d("paripe", "b", "+16155128438", estado="contactado")]
    r = nps_llamadas.cruzar(nps_llamadas.leer_csv(CSV_HOJA), detractores, NOMBRES)
    # «a» sigue Resuelto: solo se le completa la nota vacía con lo que dijo el usuario. «b» no vuelve a «Sin respuesta».
    assert [(d["id"], c["estado"]) for d, c in r["cambios"]] == [("a", "resuelto")]
    assert r["cambios"][0][1]["nota"].startswith("indica que le bloquearon") and r["solo_nota"] == {("paripe", "a")}
    assert r["ya_estaban"] == 1
    # Una nota escrita a mano nunca se pisa.
    detractores[0]["nota"] = "lo llamé yo"
    r = nps_llamadas.cruzar(nps_llamadas.leer_csv(CSV_HOJA), detractores, NOMBRES)
    assert r["cambios"] == [] and r["ya_estaban"] == 2


def test_columna_de_comentarios_de_la_hoja_real():
    """La hoja de los agentes trae «COMENTARIOS Y/O RECOMENDACIONES DEL USER» en lugar de «Respuesta»."""
    contenido = (
        "Nombre,Telefono,Preferido,Perfil,Region,TZ,Agente,Contesto,SMS,Ticket,Nota,COMENTARIOS Y/O RECOMENDACIONES DEL USER\r\n"
        "Ana,13033562743,,,,AZ,Andreina,TRUE,FALSE,,NPS 1/10 · Paripe · 03/11: sin comentario,\"Todo bien, pocas capturas\"\r\n"
        "Beto,16155128438,,,,AZ,Andreina,FALSE,FALSE,,NPS 2/10 · Paripe · 07/11: sin comentario,Cuenta en pausa\r\n"
    ).encode("utf-8")
    filas = nps_llamadas.leer_csv(contenido)
    assert [f["respuesta"] for f in filas] == ["Todo bien, pocas capturas", "Cuenta en pausa"]
    detractores = [_d("paripe", "a", "+13033562743", estado="contactado"), _d("paripe", "b", "+16155128438")]
    detractores[0]["nota"] = "Contestó la llamada."  # carga anterior sin la columna
    r = nps_llamadas.cruzar(filas, detractores, NOMBRES)
    assert {d["id"]: (c["estado"], c["nota"]) for d, c in r["cambios"]} == {
        "a": ("contactado", "Todo bien, pocas capturas"), "b": ("no_contesto", "Cuenta en pausa")}


def test_cruzar_usa_sistema_y_fecha_de_la_nota_si_el_telefono_se_repite():
    detractores = [
        _d("compinche", "x", "+13033562743"),
        _d("paripe", "viejo", "+13033562743", fecha="20/10/2026 10:00"),
        _d("paripe", "a", "+13033562743", fecha="03/11/2026 10:00"),
    ]
    r = nps_llamadas.cruzar(nps_llamadas.leer_csv(CSV_HOJA), detractores, NOMBRES)
    assert [d["id"] for d, _ in r["cambios"]] == ["a"]


# ---------------------------------------------------------------------------
# Ruta
# ---------------------------------------------------------------------------


@pytest.fixture
def cliente(monkeypatch):
    import app as app_module

    ms = int(datetime.now(NY).timestamp() * 1000) - 3600_000
    todos = {c: {"respuestas": [], "error": ""} for c, _ in multiadmin_nps.SISTEMAS}
    todos["paripe"]["respuestas"] = [
        {"id": "a", "telefono": "+13033562743", "nombre": "Ana", "puntaje": 1.0, "comentario": "", "creado_ms": ms},
        {"id": "b", "telefono": "+16155128438", "nombre": "Beto", "puntaje": 2.0, "comentario": "", "creado_ms": ms},
    ]
    monkeypatch.setattr(multiadmin_nps, "listar_todos", lambda desde, hasta, claves=None: todos)
    store = MemoriaNpsStore()
    monkeypatch.setattr(nps_sistemas, "obtener_store", lambda: store)
    return app_module.app.test_client(), store


def _subir(client, contenido, **extra):
    datos = dict({"f_semanas": "8", "f_estado": "pendiente", "archivo": (io.BytesIO(contenido), "llamadas.csv")}, **extra)
    return client.post("/nps-sistemas/detractores/llamadas", data=datos, content_type="multipart/form-data",
                       follow_redirects=True)


def test_cargar_csv_pasa_los_llamados_a_contactado_o_sin_respuesta(cliente):
    client, store = cliente
    # La Nota de la hoja dice otras fechas: igual se cruzan por teléfono y sistema.
    html = _subir(client, CSV_HOJA).get_data(as_text=True)
    filas = store.seguimientos([("paripe", "a"), ("paripe", "b")])
    assert (filas[("paripe", "a")]["estado"], filas[("paripe", "a")]["atendido_por"]) == ("contactado", "Angel Luis")
    assert filas[("paripe", "b")]["estado"] == "no_contesto"
    assert "Llamadas importadas: 1 contactado, 1 sin respuesta" in html
    assert "+19999999999" in html  # no está entre los detractores del periodo
    assert "se deja mensaje y buzon" in client.get("/nps-sistemas/detractores?estado=no_contesto").get_data(as_text=True)


def test_cargar_csv_invalido_avisa(cliente):
    client, store = cliente
    html = _subir(client, b"Nombre\nAna\n").get_data(as_text=True)
    assert "columna «Telefono»" in html and store.filas == {}


def test_guardar_en_linea_devuelve_json_y_no_recarga(cliente):
    client, store = cliente
    r = client.post("/nps-sistemas/seguimiento", headers={"X-Requested-With": "fetch"}, data={
        "sistema": "paripe", "respuesta_id": "a", "estado": "contactado", "nota": "hablé", "f_estado": "pendiente"})
    datos = r.get_json()
    assert r.status_code == 200 and datos["ok"] and datos["estado_texto"] == "Contactado"
    assert datos["sigue_en_lista"] is False  # ya no es «Por contactar»
    r = client.post("/nps-sistemas/seguimiento", headers={"X-Requested-With": "fetch"},
                    data={"sistema": "paripe", "respuesta_id": "a", "estado": "borrar"})
    assert r.status_code == 400 and r.get_json()["ok"] is False


def test_guardar_sin_javascript_vuelve_a_la_fila(cliente):
    client, _ = cliente
    base = {"sistema": "paripe", "respuesta_id": "a", "ancla": "seg-paripe-a", "siguiente": "seg-paripe-b"}
    r = client.post("/nps-sistemas/seguimiento", data=dict(base, estado="contactado", f_estado="pendiente"))
    assert r.headers["Location"].endswith("#seg-paripe-b")  # salió del filtro: a la siguiente fila
    r = client.post("/nps-sistemas/seguimiento", data=dict(base, estado="contactado", f_estado="todos"))
    assert r.headers["Location"].endswith("#seg-paripe-a")


def test_vista_muestra_las_llamadas_y_el_estado_sin_respuesta(cliente):
    client, _ = cliente
    html = client.get("/nps-sistemas/detractores").get_data(as_text=True)
    assert "Cargar lo que pasó en las llamadas" in html and "Sin respuesta" in html
    assert 'id="seg-paripe-a"' in html and "nps_seguimiento.js" in html


def _varios(client, seleccion, **extra):
    datos = dict({"f_semanas": "8", "f_estado": "todos", "seleccion": seleccion}, **extra)
    return client.post("/nps-sistemas/seguimiento/varios", data=datos, follow_redirects=True)


def test_cambiar_varios_a_la_vez_aplica_el_estado_y_suma_la_nota(cliente):
    client, store = cliente
    store.guardar("paripe", "a", {"estado": "no_contesto", "nota": "buzón", "atendido_por": "Angel"})
    html = _varios(client, ["paripe|a", "paripe|b", "paripe|zzz"], estado="resuelto",
                   nota="cerrado en lote").get_data(as_text=True)
    filas = store.seguimientos([("paripe", "a"), ("paripe", "b")])
    assert filas[("paripe", "a")]["estado"] == filas[("paripe", "b")]["estado"] == "resuelto"
    assert filas[("paripe", "a")]["nota"] == "buzón\ncerrado en lote"
    assert filas[("paripe", "a")]["atendido_por"] == "Angel"  # sin responsable nuevo, se mantiene
    assert filas[("paripe", "b")]["telefono"] == "+16155128438"  # datos tomados del periodo, no del formulario
    assert "2 casos guardados como «Resuelto»" in html and "1 no está en el periodo" in html


def test_cambiar_varios_sin_estado_o_sin_seleccion_no_guarda(cliente):
    client, store = cliente
    assert "Elige el estado" in _varios(client, ["paripe|a"], estado="").get_data(as_text=True)
    assert "Marca al menos un detractor" in _varios(client, [], estado="resuelto").get_data(as_text=True)
    assert "Marca al menos un detractor" in _varios(client, ["otro|a"], estado="resuelto").get_data(as_text=True)
    assert store.filas == {}


def test_vista_tiene_casillas_para_seleccion_multiple(cliente):
    client, _ = cliente
    html = client.get("/nps-sistemas/detractores").get_data(as_text=True)
    assert 'id="nps-masivo"' in html and "data-nps-todos" in html
    assert 'value="paripe|a" form="nps-masivo"' in html


def test_sms_sin_contestar_cuenta_como_sin_respuesta():
    fila = {"contesto": False, "sms": True, "respuesta": ""}
    assert nps_llamadas._resultado(fila) == ("no_contesto", "No contestó. (se envió SMS)")
    assert nps_llamadas._resultado(dict(fila, sms=False)) is None  # aún no se llamó


def test_rango_busqueda_sale_de_las_fechas_de_la_hoja():
    from datetime import date

    hoy = date(2026, 12, 20)
    filas = [{"fecha": "10/11"}, {"fecha": "03/11"}, {"fecha": ""}]
    assert nps_llamadas.rango_busqueda(filas, hoy, 180) == (date(2026, 11, 2), hoy)
    # Sin año en la Nota: una fecha «futura» es del año anterior, y nunca más atrás que el máximo.
    assert nps_llamadas.rango_busqueda([{"fecha": "25/12"}], hoy, 180) == (hoy - timedelta(days=179), hoy)
    assert nps_llamadas.rango_busqueda([{"fecha": ""}], hoy, 180) == (hoy - timedelta(days=119), hoy)


def test_cargar_csv_no_depende_del_periodo_en_pantalla(cliente, monkeypatch):
    client, store = cliente
    pedidos = []
    original = multiadmin_nps.listar_todos
    monkeypatch.setattr(multiadmin_nps, "listar_todos",
                        lambda desde, hasta, claves=None: pedidos.append((desde, claves)) or original(desde, hasta))
    # En pantalla quedó una semana vieja y solo Compinche: igual encuentra a los de Paripe de la hoja.
    html = _subir(client, CSV_HOJA, f_desde="2026-01-05", f_hasta="2026-01-11", f_sistemas="compinche",
                  f_atajo="").get_data(as_text=True)
    assert store.seguimientos([("paripe", "a")])[("paripe", "a")]["estado"] == "contactado"
    assert "1 contactado, 1 sin respuesta" in html
    desde_ms, claves = pedidos[0]
    assert claves is None  # todos los sistemas
    assert datetime.fromtimestamp(desde_ms / 1000, NY).strftime("%d/%m") == "02/11"
