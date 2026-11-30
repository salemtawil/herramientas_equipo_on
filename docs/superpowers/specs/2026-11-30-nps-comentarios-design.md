# NPS por sistema: comentarios — diseño corto

**Intención:** no todas las respuestas de NPS traen comentario. El equipo necesita leer solo las que sí lo traen, sistema por sistema. Dirección necesita ver esos comentarios en el informe ejecutivo.

**Enfoque (único razonable):** los comentarios ya llegan en la misma consulta de NPS al multiadmin, así que se leen en vivo con `multiadmin_nps.listar_todos` y no se guarda nada nuevo. La excepción es el informe, que guarda los suyos para quedar fijo.

## 1. Página `/nps-sistemas/comentarios`

- Se llega con un enlace "Ver comentarios" desde NPS por sistema.
- **Periodo:** 4, 8 o 12 semanas, con 8 por defecto. Hay Modo prueba igual que en el resto de la herramienta.
- **Resumen por sistema:** comentarios / respuestas y el % que traen comentario. Si un sistema falla, se avisa solo en él. Al hacer clic en un sistema se filtra por él.
- **Filtros:**
  - Sistema y semana (un lunes del periodo).
  - Tipo: todos, detractores, pasivos o promotores.
  - Texto: una búsqueda que no distingue mayúsculas ni acentos.
- **Tabla:** sistema, puntaje coloreado según el tipo, comentario, usuario (nombre y teléfono) y fecha. Se ordena de la más reciente a la más antigua y se muestran 50 por página.
- **Descargar CSV:** con los mismos filtros. Columnas: sistema, puntaje, tipo, comentario, nombre, teléfono y fecha.

## 2. Anexo en el informe ejecutivo

- **Contenido:** todos los comentarios del periodo del informe, agrupados por sistema.
  - Dentro de cada sistema: detractores, pasivos y promotores, y en cada grupo del más reciente al más antiguo.
  - Sin nombre ni teléfono, y con correos y teléfonos ocultos dentro del texto mediante `anonimizar()`.
- **Tope:** 150 por sistema. Si se supera, se indica cuántos quedaron fuera.
- **Dónde se guarda:** en `datos["anexo_comentarios"]` del informe. La lista está separada de los ≤400 comentarios que se envían a la IA.
- **Encabezado de cada sistema:** comentarios / respuestas del periodo.
- **Impresión:** el anexo empieza en una página nueva.
- **Informes anteriores:** no tienen la llave `anexo_comentarios`, así que no muestran anexo.

## Fuera de alcance

Marcar comentarios como leídos y clasificarlos por tema.
