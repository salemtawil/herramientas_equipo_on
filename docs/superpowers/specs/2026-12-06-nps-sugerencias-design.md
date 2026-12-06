# NPS: sugerencias de los usuarios — diseño corto

**Intención:** detectar en los comentarios de NPS lo que los usuarios proponen o piden, revisarlo y, cuando haga falta, escalarlo a Gerencia y/o Dev con un documento que se entrega a mano (opción A: sin avisos automáticos ni tickets).

## Detección (página Comentarios)

- **Pestaña «Sugerencias»** junto a Puntaje bajo y Puntaje alto. Incluye cualquier puntaje.
- **Regla de frases** en `utils/nps_sugerencias.py`: «deberían», «sería bueno/mejor/genial», «me gustaría», «agreguen», «pongan», «sugiero», «ojalá», «estaría bien», «podrían», «faltaría», etc. Compara sin acentos ni mayúsculas.
- **Botón «Es sugerencia»** en las otras pestañas, para sumar a mano un comentario que la regla no detectó.
- **Filtro por estado dentro de la pestaña:**
  - Nuevas (por defecto): sin revisar o en estado «nueva».
  - Revisadas, Escaladas, Descartadas y Todas.

## Revisión

Cada fila trae un formulario con estos campos:

| Campo | Valores |
|---|---|
| Estado | `nueva`, `revisada`, `escalada`, `descartada` |
| Escalar a | casillas Gerencia y Dev |
| Resumen | una línea |
| Nota | texto libre |
| Revisado por | texto, recordado con cookie |

- Al marcar Gerencia o Dev, el estado pasa a `escalada` y se guarda la fecha `escalado_en`.
- Se guarda en la tabla `nps_suggestions` (`supabase_nps_suggestions.sql`), con clave (sistema, respuesta_id) y una copia del comentario.
- En Modo prueba se guarda en memoria.

## Escalado (página «Sugerencias escaladas»)

- **Ruta:** `/nps-sistemas/sugerencias/escaladas?destino=gerencia|dev&desde&hasta`. El rango se aplica sobre la fecha de escalado; por defecto, los últimos 30 días.
- **Formato:** página imprimible con el estilo del informe (`auditoria_informe.css`), agrupada por sistema.
- **Contenido de cada sugerencia:** resumen, puntaje, cita del usuario, fecha y nota. Dev incluye el teléfono; Gerencia, no.
- **También en CSV:** `/nps-sistemas/sugerencias/escaladas.csv`, con los mismos filtros.

## Informe ejecutivo con IA

- **Sección nueva «Sugerencias de los usuarios»:** la IA devuelve `sugerencias: [{tema, menciones, sistemas, ejemplo}]` y la app la valida igual que `temas_detractores`.
- **Comentarios que lee la IA:** los que parecen sugerencia van primero entre los ≤400 que recibe, así no quedan fuera.
