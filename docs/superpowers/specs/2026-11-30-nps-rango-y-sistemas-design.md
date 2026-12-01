# NPS: rango de fechas y selección de sistemas — diseño corto

**Intención:** elegir exactamente qué periodo (desde/hasta) y qué sistemas (uno, varios o todos) se ven en NPS por sistema, en Comentarios y en el informe ejecutivo.

**Enfoque (único razonable):** un mismo selector en las tres pantallas, hecho con formularios GET normales (sin JS):

- **Fechas:** campos `desde` y `hasta` con calendario.
- **Sistemas:** casillas `sistemas` (varias).
- **Atajos:** «Últimas 4 / 8 / 12 semanas», «Este mes» y «Mes anterior».

## Reglas

- **Por defecto:** las últimas 8 semanas, es decir, desde el lunes de hace 7 semanas hasta hoy (hora de Nueva York).
- **Límites del rango:**
  - `hasta` no puede pasar de hoy.
  - `desde` no puede ir después de `hasta`; si viene así, se intercambian.
  - El rango máximo es de 180 días. Si se pide más, `desde` se ajusta y se avisa.
- **Sistemas:**
  - Sin ninguna casilla marcada equivale a todos.
  - Las claves desconocidas se ignoran.
  - Solo se consultan al multiadmin los sistemas elegidos.
- **Compatibilidad con enlaces viejos:** `semanas=N` sigue funcionando como atajo y `sistema=X` como un solo sistema.
- **Tabla de NPS:** las columnas son las semanas, de lunes a domingo, que tocan el rango. Si una semana queda cortada por el rango, se marca «parcial». El total y los KPI usan solo los sistemas elegidos.
- **Detractores:** respetan el rango y los sistemas elegidos. Se mantienen los filtros de semana y estado. El selector de un solo sistema se reemplaza por el selector global.
- **Lista a Google Sheets y guardado de seguimiento:** usan los mismos filtros, enviados como campos ocultos.
- **Comentarios:** usan el mismo selector. Al hacer clic en un sistema del resumen, se ve solo ese sistema.

## Informe

- **Tipos:** Semanal, Mensual y **Personalizado** (desde/hasta, con un máximo de 180 días).
- **Sistemas:** al generar el informe se eligen con casillas (por defecto, todos). Solo se calculan, se envían a la IA y se muestran los elegidos. La lista se guarda en `datos.sistemas_elegidos`.
- **Personalizado:**
  - Se compara con el periodo anterior de la misma duración.
  - La tendencia se muestra por semanas dentro del rango, recortadas a sus bordes, con un máximo de 26.
- **Base de datos:** la tabla `nps_ai_reports` debe aceptar `tipo = 'personalizado'`. Hay que actualizar su check con el SQL incluido.
