import re

import pytest

from app import app
from tools import auditoria_ia_llamadas as herramienta

LLAMADA = {
    "ticket_id": 1001,
    "agent_number": "Agente 1",
    "fecha": "2026-12-01T04:40:00+00:00",
    "duracion_seg": 300,
    "tipo": "entrante",
    "motivo": "Pago",
    "puntaje": 80,
    "rubrica": [{"nombre": "Saludo", "peso": 50, "pct": 70, "justificacion": "Bien"}],
    "coaching": {"aciertos": [], "mejoras": [], "proximas_acciones": []},
}

FORM = {"desde": "2026-12-01", "hasta": "2026-12-02", "cantidad": "5", "revisor": "María"}


@pytest.fixture
def cliente():
    return app.test_client()


@pytest.fixture(autouse=True)
def turnos(monkeypatch):
    monkeypatch.setattr(herramienta, "cargar_turnos_fijos", lambda: {"Shift Leaders": ["Victoria", "Gaby"]})


@pytest.fixture
def muestra(monkeypatch):
    llamadas = []

    def falsa(desde_ms, hasta_ms, cantidad):
        llamadas.append((desde_ms, hasta_ms, cantidad))
        return {"llamadas": [LLAMADA], "total_rango": 7, "elegibles": 4, "fallidas": 0}

    monkeypatch.setattr(herramienta, "generar_muestra", falsa)
    return llamadas


def test_get_muestra_formulario(cliente):
    respuesta = cliente.get("/auditoria-ia-llamadas")
    assert respuesta.status_code == 200
    assert "Auditoría IA de llamadas" in respuesta.get_data(as_text=True)


def test_post_formulario_invalido_no_llama_a_multiadmin(cliente, muestra):
    respuesta = cliente.post("/auditoria-ia-llamadas/generar", data={**FORM, "cantidad": "500"})
    assert respuesta.status_code == 200
    assert "entre 1 y 100" in respuesta.get_data(as_text=True)
    assert muestra == []


def test_post_sin_webhook_muestra_resultado_y_csv(cliente, muestra, monkeypatch):
    monkeypatch.delenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL", raising=False)
    html = cliente.post("/auditoria-ia-llamadas/generar", data=FORM).get_data(as_text=True)
    assert "1001" in html and "Neutral" in html
    assert 'name="estado"' in html
    assert "AUDITORIA_IA_LLAMADAS_WEBHOOK_URL" in html
    assert muestra[0][2] == 5


def test_post_con_webhook_muestra_enlace(cliente, muestra, monkeypatch):
    monkeypatch.setenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL", "https://script.google.com/x/exec")
    enviados = []

    def enviar(nombre, filas, filas_detalle, filas_coach, revisores):
        enviados.append((nombre, revisores))
        return "https://docs.google.com/fake"

    monkeypatch.setattr(herramienta, "enviar_a_sheets", enviar)
    html = cliente.post("/auditoria-ia-llamadas/generar", data=FORM).get_data(as_text=True)
    assert "https://docs.google.com/fake" in html
    assert enviados == [("Auditoría IA llamadas 01/12–02/12 · María", ["Gaby", "Victoria"])]


def test_post_con_webhook_que_falla_muestra_error_y_csv(cliente, muestra, monkeypatch):
    monkeypatch.setenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL", "https://script.google.com/x/exec")

    def enviar(*args):
        raise RuntimeError("Apps Script respondió con estado 500.")

    monkeypatch.setattr(herramienta, "enviar_a_sheets", enviar)
    html = cliente.post("/auditoria-ia-llamadas/generar", data=FORM).get_data(as_text=True)
    assert "Apps Script respondió con estado 500." in html
    assert 'name="estado"' in html


def test_post_sin_elegibles_avisa(cliente, monkeypatch):
    monkeypatch.setattr(
        herramienta,
        "generar_muestra",
        lambda *a: {"llamadas": [], "total_rango": 2, "elegibles": 0, "fallidas": 0},
    )
    html = cliente.post("/auditoria-ia-llamadas/generar", data=FORM).get_data(as_text=True)
    assert "No hay llamadas con conversación en ese rango" in html
    assert 'name="estado"' not in html


def test_descargar_devuelve_csv(cliente, muestra, monkeypatch):
    monkeypatch.delenv("AUDITORIA_IA_LLAMADAS_WEBHOOK_URL", raising=False)
    html = cliente.post("/auditoria-ia-llamadas/generar", data=FORM).get_data(as_text=True)
    estado = re.search(r'name="estado" value="([^"]+)"', html).group(1)
    respuesta = cliente.post("/auditoria-ia-llamadas/descargar", data={"estado": estado})
    assert respuesta.mimetype == "text/csv"
    assert respuesta.data.startswith("﻿".encode("utf-8"))
    assert "1001" in respuesta.data.decode("utf-8-sig")


def test_descargar_con_estado_vencido_avisa(cliente):
    respuesta = cliente.post("/auditoria-ia-llamadas/descargar", data={"estado": "basura"})
    assert respuesta.status_code == 200
    assert "Vuelve a generar la muestra" in respuesta.get_data(as_text=True)


def test_navegacion_incluye_la_herramienta(cliente):
    assert "/auditoria-ia-llamadas" in cliente.get("/").get_data(as_text=True)


def test_formulario_sugiere_revisores(cliente):
    html = cliente.get("/auditoria-ia-llamadas").get_data(as_text=True)
    assert '<option value="Gaby">' in html


def test_turnos_caidos_no_rompen_la_pagina(cliente, monkeypatch):
    def falla():
        raise RuntimeError("Supabase caído")

    monkeypatch.setattr(herramienta, "cargar_turnos_fijos", falla)
    assert cliente.get("/auditoria-ia-llamadas").status_code == 200
