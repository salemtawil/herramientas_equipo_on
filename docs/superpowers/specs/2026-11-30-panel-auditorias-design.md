# Panel de auditorías y criterio unificado — diseño y plan

Fecha: 2026-11-30

## Problema
La Auditoría de chats (QA-1.1) evalúa con la rúbrica en Python más el Manual de procedimientos guardado en
Supabase. La Auditoría CSAT usa un resumen del procedimiento escrito a mano en `utils/auditoria_csat_criterios.py`.
Los tiempos se contradicen y el manual solo se puede cambiar con un script local.

## Decisiones (aprobadas)
- Tiempos oficiales: los del manual (primera respuesta < 120 s, ≤ 180 s sin actualizar, seguimiento a los 5 min
  y cierre 10 min después: 15 min en total).
- Al subir un manual nuevo queda como borrador; al activarlo, los lotes nuevos lo usan. Las versiones no activas
  se pueden borrar salvo que un lote de chats en curso las use.
- Pantalla: Panel de auditorías nuevo (`/auditorias/`), grupo Calidad.

## Diseño
- `utils/auditoria_criterios_equipo.py`: tiempos oficiales, reglas del equipo compartidas (PMF, ladesk/crisp,
  no confirmar fallas, usuario que cierra antes de 3 min, presentación flexible) y mapa motivo CSAT → secciones
  del manual por palabras clave. Lo usan la rúbrica QA, el prompt CSAT y el panel.
- Tabla `chat_audit_manual_versions` (versión, activo, archivo, secciones, caracteres, cargado_en). La versión
  activa sale de ahí; `AUDITORIA_CHATS_MANUAL_VERSION` queda como respaldo.
- Store de auditoría de chats: listar/registrar/activar/borrar versiones y lotes en curso por versión.
- `tools/panel_auditorias.py` + `templates/panel_auditorias.html`: resumen (último lote de chats, último período
  CSAT), manual (activo, borradores con códigos faltantes, subir PDF, activar, borrar) y reglas del equipo.
- CSAT: el prompt sale del módulo compartido y, fuera de modo prueba, recibe las secciones generales del manual
  activo más las del motivo detectado (tope 12.000 caracteres). El período guarda `manual_version`.

## Plan
1. SQL + migración de la tabla de versiones (registrar 3.0 como activa).
2. Store (Supabase y memoria) + tests.
3. Módulo compartido + tests; rúbrica QA y criterios CSAT lo usan.
4. Versión activa en creación de lotes y en la pantalla de Auditoría de chats.
5. CSAT con secciones del manual.
6. Blueprint, template, navegación y estilos.
7. README / .env.example, suite completa y prueba en el navegador (Modo prueba / store en memoria).

## Riesgos
- Vercel limita el cuerpo a ~4,5 MB: PDFs más grandes se cargan con el script.
- La tabla P01–P14 → secciones vive en código; si el manual cambia la numeración el panel lo avisa.
- CSAT usa más tokens por llamada.
