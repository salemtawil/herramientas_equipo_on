"""Compara dos auditorías CSAT guardadas del mismo período (p. ej. hechas con criterios distintos)."""
from collections import Counter

from utils.auditoria_csat_vista import ORIGEN_TEXTO, TEXTO_DECISION

SIN_DECIDIR = "Sin decidir"
NO_ESTA = "No está en esta auditoría"
CLASE_DECISION = {"SÍ": "is-si", "NO": "is-no", "TAL VEZ": "is-dudoso"}


def _numero(valor):
    try:
        return round(float(valor), 2)
    except (TypeError, ValueError):
        return 0.0


def _encabezado(periodo):
    manual = periodo.get("manual_version") or ""
    return {
        "id": periodo.get("id"),
        "creada": str(periodo.get("created_at") or "")[:10],
        "criterio": f"Manual {manual}" if manual else "Criterios del equipo",
        "oficial": bool(periodo.get("oficial")),
    }


def _kpis(a, b):
    kpis = []
    # sentido: 1 si subir es bueno, -1 si es malo, 0 si es neutro (solo cambia el color del delta).
    for nombre, campo, sufijo, sentido in (
        ("CSAT real", "csat_real", "%", 1),
        ("CSAT ajustado", "csat_ajustado", "%", 1),
        ("No fue culpa del agente", "negativos_excluidos", "", 0),
        ("Por confirmar", "negativos_pendientes", "", -1),
    ):
        va, vb = _numero(a.get(campo)), _numero(b.get(campo))
        if not sufijo:
            va, vb = int(va), int(vb)
        delta = round(vb - va, 2)
        tono = delta * sentido
        clase = "is-up" if tono > 0 else "is-down" if tono < 0 else "is-igual"
        kpis.append({"nombre": nombre, "a": va, "b": vb, "delta": delta, "sufijo": sufijo, "clase": clase})
    return kpis


def _lado(negativo):
    if negativo is None:
        return {"decision": None, "texto": NO_ESTA, "clase": "", "motivo": "", "origen": ""}
    decision = negativo.get("decision_final") or ""
    return {
        "decision": decision,
        "texto": TEXTO_DECISION.get(decision, SIN_DECIDIR),
        "clase": CLASE_DECISION.get(decision, ""),
        "motivo": negativo.get("motivo_final") or "",
        "origen": ORIGEN_TEXTO.get(negativo.get("origen_decision"), ""),
    }


def _estrellas(valor):
    try:
        return max(0, min(5, int(valor)))
    except (TypeError, ValueError):
        return 0


def comparar_auditorias(periodo_a, negativos_a, periodo_b, negativos_b):
    por_a = {int(n["survey_id"]): n for n in negativos_a or []}
    por_b = {int(n["survey_id"]): n for n in negativos_b or []}
    filas = []
    for survey_id in sorted(set(por_a) | set(por_b)):
        na, nb = por_a.get(survey_id), por_b.get(survey_id)
        base = na or nb
        lado_a, lado_b = _lado(na), _lado(nb)
        cambia_decision = lado_a["texto"] != lado_b["texto"]
        filas.append({
            "survey_id": survey_id,
            "conversation_id": base.get("conversation_id"),
            "agente": base.get("agente_nombre") or "",
            "estrellas": _estrellas(base.get("rating")),
            "comentario": base.get("comentario") or "",
            "a": lado_a,
            "b": lado_b,
            "cambia_decision": cambia_decision,
            "cambia_motivo": not cambia_decision and lado_a["motivo"] != lado_b["motivo"],
        })
    filas.sort(key=lambda f: (not f["cambia_decision"], not f["cambia_motivo"]))
    transiciones = Counter((f["a"]["texto"], f["b"]["texto"]) for f in filas if f["cambia_decision"])
    return {
        "a": _encabezado(periodo_a),
        "b": _encabezado(periodo_b),
        "kpis": _kpis(periodo_a, periodo_b),
        "filas": filas,
        "total": len(filas),
        "cambios_decision": sum(1 for f in filas if f["cambia_decision"]),
        "cambios_motivo": sum(1 for f in filas if f["cambia_motivo"]),
        "transiciones": [{"de": de, "a": a, "n": n} for (de, a), n in transiciones.most_common()],
    }
