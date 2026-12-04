# Criterio de auditoría desde el manual activo

## Problema

Al activar el manual de auditoría v1.5 solo cambiaba el texto de referencia. La rúbrica QA-1.1, los pesos, el
cálculo, los estados, la decisión de CSAT y los tiempos seguían fijos en el código. Además, el cortador de TXT/MD
descartaba los capítulos que no eran de Customer Service o Finanzas, así que el v1.5 quedaba con 14 secciones.

## Decisión

El manual activo es el criterio. `utils/auditoria_pauta.py` lee la rúbrica del texto del manual:

- criterios y pesos (tabla con códigos `R01`… y columna «Chat»), verificaciones `- V1 …` por criterio;
- resultados permitidos y sus valores, bandas de nota, cobertura mínima;
- clasificaciones de atribución de negativos (→ SI / NO / TAL VEZ en CSAT);
- qué secciones van siempre a la IA (rúbrica, puntuación, instrucciones, decisiones vigentes, reglas de chats),
  cuáles puede elegir según el caso (6.x, contexto) y cuáles nunca (llamadas, ejemplos, anexos, indicadores).

Un manual sin rúbrica reconocible sigue con QA-1.1 (compatibilidad con lotes y manuales anteriores).

## Diseño

- `Pauta`: objeto común para QA-1.1 y la rúbrica del manual (ítems evaluables, grupos, estados, tonos, cálculo,
  criterio de revisión). Lo usan el motor, las vistas, el CSV, el informe y el dashboard.
- Lote nuevo: si el manual activo tiene rúbrica, `pauta_version = "MANUAL"` y la rúbrica se guarda en
  `alcance_detalle.rubrica`. Los lotes existentes no cambian.
- Evaluación: la IA devuelve un resultado por verificación (`R01.V1`…), incidentes candidatos, falta de evidencia
  esencial y textos de feedback. La app calcula nota, cobertura, provisional/sin nota, banda e incumplimiento
  grave (cap. 8 del v1.5). La revisión humana corrige verificaciones y recalcula; el estado final se calcula.
- CSAT: si el manual tiene tabla de atribución, la IA recibe la rúbrica del manual, la sección de atribución y
  las reglas de chats en lugar de la rúbrica fija y los criterios del equipo. Los datos guardados no cambian.
- Cortador TXT/MD: acepta capítulos `## N` en Markdown y solo filtra departamentos si el manual los tiene.
- Panel: muestra si cada versión trae rúbrica propia, el criterio activo completo y aclara «lo usa un lote en
  curso». El dashboard usa las etiquetas de cada lote y la línea de corte del criterio activo.

## Límites conocidos

- Las notas provisionales se muestran y promedian igual que las demás (el manual pide excluirlas de rankings).
- El texto que recibe la IA tiene tope (36.000 caracteres en chats, 14.000 en CSAT); si no entra todo, se
  recortan primero las reglas de chats menos específicas.
