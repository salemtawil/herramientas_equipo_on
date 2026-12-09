"""Comparación de dos auditorías CSAT del mismo período (p. ej. con criterios distintos)."""
from utils.auditoria_csat_comparar import comparar_auditorias


def _periodo(pid, oficial, **extra):
    datos = {
        "id": pid, "fecha_inicio": "2026-11-16", "fecha_fin": "2026-11-22", "oficial": oficial,
        "created_at": "2026-11-23T10:00:00+00:00", "manual_version": "", "csat_real": 80.0,
        "csat_ajustado": 84.0, "negativos_excluidos": 2, "negativos_pendientes": 0,
    }
    datos.update(extra)
    return datos


def _neg(survey_id, decision, motivo="OTRO", **extra):
    datos = {
        "survey_id": survey_id, "conversation_id": 100 + survey_id, "agente_nombre": "Ana", "rating": 1,
        "comentario": f"comentario {survey_id}", "decision_final": decision, "motivo_final": motivo,
        "origen_decision": "ia_aceptada",
    }
    datos.update(extra)
    return datos


def test_compara_kpis_y_marca_cambios_de_decision_y_motivo():
    a = _periodo("a", True, csat_ajustado=84.0, negativos_excluidos=2)
    b = _periodo("b", False, csat_ajustado=86.5, negativos_excluidos=3, manual_version="v2",
                 created_at="2026-12-08T09:00:00+00:00")
    comparacion = comparar_auditorias(
        a, [_neg(1, "NO"), _neg(2, "SÍ"), _neg(3, "NO", "CAPTCHA")],
        b, [_neg(1, "SÍ"), _neg(2, "SÍ"), _neg(3, "NO", "HE LLEGADO")],
    )
    kpis = {k["nombre"]: k for k in comparacion["kpis"]}
    assert kpis["CSAT ajustado"]["a"] == 84.0 and kpis["CSAT ajustado"]["b"] == 86.5
    assert kpis["CSAT ajustado"]["delta"] == 2.5
    assert kpis["No fue culpa del agente"]["delta"] == 1
    assert comparacion["cambios_decision"] == 1 and comparacion["cambios_motivo"] == 1
    assert comparacion["b"]["criterio"] == "Manual v2" and comparacion["a"]["criterio"] == "Criterios del equipo"
    assert comparacion["b"]["creada"] == "2026-12-08" and comparacion["a"]["oficial"]
    # Primero los que cambian de decisión, luego los que cambian de motivo, luego el resto.
    assert [f["survey_id"] for f in comparacion["filas"]] == [1, 3, 2]
    fila = comparacion["filas"][0]
    assert fila["cambia_decision"] and fila["a"]["texto"] == "Sí fue culpa del agente"
    assert fila["b"]["texto"] == "No fue culpa del agente" and fila["conversation_id"] == 101
    assert comparacion["transiciones"] == [
        {"de": "Sí fue culpa del agente", "a": "No fue culpa del agente", "n": 1}
    ]


def test_negativo_sin_decidir_o_que_falta_en_una_auditoria():
    comparacion = comparar_auditorias(
        _periodo("a", True), [_neg(1, "NO"), _neg(2, "NO")],
        _periodo("b", False), [_neg(1, "")],
    )
    por_id = {f["survey_id"]: f for f in comparacion["filas"]}
    assert por_id[1]["b"]["texto"] == "Sin decidir" and por_id[1]["cambia_decision"]
    assert por_id[2]["b"]["texto"] == "No está en esta auditoría"
    assert comparacion["total"] == 2
