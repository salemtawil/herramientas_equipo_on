# NPS: detractores a Google Sheets con Usuarios a Sheets — diseño corto

**Intención:** darles a los agentes un listado de detractores para que los contacten, con el comentario de cada usuario a la vista. Para eso se reutiliza Usuarios a Sheets, que ya crea hojas de llamadas con la lista de agentes y las casillas.

## Enfoques considerados

1. **El comentario va en la columna Nota (elegido).** Se usan las mismas 11 columnas de Usuarios a Sheets, así que no se toca el Apps Script.
2. **Columnas propias para Sistema, Puntaje y Comentario.** Habría que modificar el Apps Script, que no está en el repo y podría romper las hojas actuales. Se descartó.

## Diseño

- **Botón "Crear lista en Google Sheets"** en la sección Detractores de NPS por sistema. Toma los filtros actuales: periodo, sistema, semana y estado (por defecto, pendientes).
- **Ruta nueva `POST /nps-sistemas/detractores/sheets`.** Arma la tabla con `COLUMNAS_FINALES` de Usuarios a Sheets:

  | Columna | Contenido |
  |---|---|
  | Nombre | nombre del detractor |
  | Telefono | solo dígitos |
  | Preferido | vacío |
  | Perfil | `construir_link_perfil` del sistema de esa fila |
  | Region | región del multiadmin (`region` o `humanRegion`; hoy viene en Compinche y OffersFlow) |
  | TZ | `timezone_desde_region` |
  | Agente, Contesto, SMS, Ticket | vacíos o `False` |
  | Nota | `NPS 3/10 · Paripe · 29/10: «comentario»` (o «sin comentario») |

- **Filas:** sin duplicados por sistema y teléfono, de la más reciente a la más antigua.
- **Respuesta:** muestra la vista previa de Usuarios a Sheets (su plantilla y su estado temporal, con el mismo payload). Desde ahí se crea la hoja o se descarga el CSV como siempre.
- **Cambios en Usuarios a Sheets** (mínimos, sin tocar el webhook):
  - El render pasa a un helper para poder reutilizarlo.
  - Los formularios apuntan explícitamente a `/usuarios-a-sheets`.
  - La vista previa puede mostrar una etiqueta de sistema propia, por ejemplo «Varios sistemas (NPS)», y un nombre de hoja sugerido.
- **Seguimiento:** se lleva en la hoja. Crear la lista no cambia el estado de los detractores en la app.
- **Si no hay detractores con esos filtros:** se vuelve a NPS con un aviso.
