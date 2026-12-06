import pytest

from utils import nps_sugerencias
from utils.nps_sugerencias import MemoriaNpsSugerenciasStore


@pytest.mark.parametrize("texto", [
    "Deberían poder retirar más rápido",
    "Sería bueno que la app avise cuando llega el pago",
    "ME GUSTARÍA una opción para cambiar la cuenta",
    "ojalá agreguen pagos por Zelle",
    "Faltaría una forma de ver el historial",
    "Excelente servicio, pero podrían poner más ofertas",
])
def test_detecta_sugerencias(texto):
    assert nps_sugerencias.es_sugerencia(texto)


@pytest.mark.parametrize("texto", [
    "Excelente servicio",
    "me cobraron doble",
    "Genial ✅🙏🏻",
    "el pago llegó dos días tarde",
    "",
])
def test_no_marca_comentarios_comunes(texto):
    assert not nps_sugerencias.es_sugerencia(texto)


def test_frase_detectada():
    assert nps_sugerencias.frase_detectada("Sería bueno que avisen") == "seria bueno que"


def test_store_escalar_cambia_estado_y_fecha_y_se_conserva():
    store = MemoriaNpsSugerenciasStore()
    fila = store.guardar("paripe", "a", {"estado": "revisada", "escalar_dev": True, "resumen": "Retiros más rápidos"})
    assert fila["estado"] == "escalada" and fila["escalado_en"]
    primera = fila["escalado_en"]
    fila = store.guardar("paripe", "a", {"estado": "escalada", "escalar_dev": True, "escalar_gerencia": True})
    assert fila["escalado_en"] == primera  # la fecha de escalado es la primera
    assert store.escaladas("gerencia", "2000-01-01", "2999-01-01")[0]["respuesta_id"] == "a"
    assert store.escaladas("dev", "2000-01-01", "2999-01-01")[0]["resumen"] == "Retiros más rápidos"


def test_store_sin_destino_no_aparece_en_escaladas():
    store = MemoriaNpsSugerenciasStore()
    store.guardar("paripe", "b", {"estado": "descartada"})
    assert store.escaladas("dev", "2000-01-01", "2999-01-01") == []
    assert nps_sugerencias.estado_de(store.sugerencias([("paripe", "b")])[("paripe", "b")]) == "descartada"
    assert nps_sugerencias.estado_de(None) == "nueva"


# ---------------------------------------------------------------------------
# Rutas
# ---------------------------------------------------------------------------

import csv  # noqa: E402
import io  # noqa: E402
from datetime import datetime  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

from tools import nps_sistemas  # noqa: E402
from utils import multiadmin_nps, nps_informe  # noqa: E402

NY = ZoneInfo("America/New_York")


def _todos():
    ms = int(datetime.now(NY).timestamp() * 1000) - 3600_000
    todos = {c: {"respuestas": [], "error": ""} for c, _ in multiadmin_nps.SISTEMAS}
    todos["paripe"]["respuestas"] = [
        {"id": "s1", "puntaje": 9.0, "creado_ms": ms, "comentario": "Muy bien, pero deberían pagar más rápido",
         "nombre": "Ana", "telefono": "+13055550000"},
        {"id": "c1", "puntaje": 3.0, "creado_ms": ms - 1000, "comentario": "me cobraron doble",
         "nombre": "Luis", "telefono": "+13055551111"},
        {"id": "x1", "puntaje": 10.0, "creado_ms": ms - 2000, "comentario": "La app es lenta para cargar",
         "nombre": "Eva", "telefono": "+13055552222"},
    ]
    return todos


@pytest.fixture
def cliente(monkeypatch):
    import app as app_module

    store = MemoriaNpsSugerenciasStore()
    monkeypatch.setattr(nps_sistemas.multiadmin_nps, "listar_todos", lambda d, h, claves=None: _todos())
    monkeypatch.setattr(nps_sistemas.nps_sugerencias, "obtener_store", lambda: store)
    return app_module.app.test_client(), store


def _form(respuesta_id="s1", comentario="Muy bien, pero deberían pagar más rápido", **extra):
    return dict({"sistema": "paripe", "respuesta_id": respuesta_id, "nombre": "Ana", "telefono": "+13055550000",
                 "puntaje": "9", "comentario": comentario, "respondido_ms": "1764500000000",
                 "volver": "/nps-sistemas/comentarios?tipo=sugerencia"}, **extra)


def test_pestana_sugerencias_muestra_las_detectadas(cliente):
    client, _ = cliente
    html = client.get("/nps-sistemas/comentarios?tipo=sugerencia").get_data(as_text=True)
    assert "deberían pagar más rápido" in html
    assert "me cobraron doble" not in html and "La app es lenta" not in html
    assert "Escalar a" in html


def test_marcar_a_mano_y_escalar(cliente):
    client, store = cliente
    r = client.post("/nps-sistemas/sugerencias", data=_form("x1", "La app es lenta para cargar", accion="marcar"))
    assert r.status_code == 302 and r.headers["Location"].startswith("/nps-sistemas/comentarios")
    assert store.filas[("paripe", "x1")]["manual"] is True
    html = client.get("/nps-sistemas/comentarios?tipo=sugerencia").get_data(as_text=True)
    assert "La app es lenta para cargar" in html

    client.post("/nps-sistemas/sugerencias", data=_form(estado="revisada", escalar_dev="1",
                                                       resumen="Retiros más rápidos", revisado_por="Salem"))
    fila = store.filas[("paripe", "s1")]
    assert fila["estado"] == "escalada" and fila["escalar_dev"] and not fila["escalar_gerencia"]
    nuevas = client.get("/nps-sistemas/comentarios?tipo=sugerencia").get_data(as_text=True)
    assert "Sugerencia guardada como «Escalada» a Dev" in nuevas  # el mensaje de confirmación se ve
    assert "deberían pagar más rápido" not in nuevas  # ya no está entre las nuevas
    escaladas = client.get("/nps-sistemas/comentarios?tipo=sugerencia&sug_estado=escalada").get_data(as_text=True)
    assert "deberían pagar más rápido" in escaladas


def test_escalar_sin_destino_no_guarda_y_volver_es_seguro(cliente):
    client, store = cliente
    r = client.post("/nps-sistemas/sugerencias", data=_form(estado="escalada", volver="https://otro.sitio/x"),
                    follow_redirects=False)
    assert store.filas == {}
    assert r.headers["Location"].startswith("/nps-sistemas/comentarios")


def test_pagina_escaladas_gerencia_sin_telefono_y_dev_con_telefono(cliente):
    client, store = cliente
    client.post("/nps-sistemas/sugerencias", data=_form(
        estado="escalada", escalar_gerencia="1", escalar_dev="1", resumen="Retiros más rápidos",
        comentario="deberían pagar más rápido, llamen al +1 305 555 0000"))
    gerencia = client.get("/nps-sistemas/sugerencias/escaladas?destino=gerencia").get_data(as_text=True)
    assert "Retiros más rápidos" in gerencia and "Sugerencias de los usuarios para Gerencia" in gerencia
    assert "+13055550000" not in gerencia and "555 0000" not in gerencia
    dev = client.get("/nps-sistemas/sugerencias/escaladas?destino=dev").get_data(as_text=True)
    assert "+13055550000" in dev

    r = client.get("/nps-sistemas/sugerencias/escaladas.csv?destino=dev")
    filas = list(csv.reader(io.StringIO(r.get_data(as_text=True).lstrip("\ufeff"))))
    assert filas[0][:5] == ["Sistema", "Resumen", "Puntaje", "Comentario", "Teléfono"]
    assert filas[1][0] == "Paripe" and filas[1][1] == "Retiros más rápidos"
    assert filas[1][-1] == "Dev, Gerencia"


def test_agrupa_resumenes_iguales():
    filas = [
        {"sistema": "paripe", "respuesta_id": str(i), "resumen": r, "comentario": "c", "puntaje": 9,
         "escalado_en": "2026-12-01T10:00:00+00:00", "escalar_dev": True}
        for i, r in enumerate(["Retiros más rápidos", "retiros mas rapidos", "Modo oscuro"])
    ]
    grupos = nps_sistemas._agrupar_escaladas(filas, "dev")[0]["grupos"]
    assert [len(g["citas"]) for g in grupos] == [2, 1]


def test_informe_prioriza_sugerencias_y_valida_seccion():
    ms = 1764500000000
    por_sistema = {"paripe": {"respuestas": [
        {"puntaje": 2.0, "creado_ms": ms, "comentario": "pésimo"},
        {"puntaje": 10.0, "creado_ms": ms, "comentario": "sería bueno tener modo oscuro"},
    ]}}
    comentarios = nps_informe.seleccionar_comentarios(por_sistema, ms - 1, ms + 1, {"paripe": "Paripe"})
    assert comentarios[0]["texto"] == "sería bueno tener modo oscuro" and comentarios[0]["sugerencia"]
    analisis = nps_informe.validar_analisis(
        {"sugerencias": [{"tema": "Modo oscuro", "menciones": 3, "sistemas": ["paripe", "otro"], "ejemplo": "x"}]},
        {"paripe"},
    )
    assert analisis["sugerencias"] == [{"tema": "Modo oscuro", "menciones": 3, "sistemas": ["paripe"], "ejemplo": "x"}]
