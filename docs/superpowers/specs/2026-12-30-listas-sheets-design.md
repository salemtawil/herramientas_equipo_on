# Listas en Sheets — diseño

**Estado:** aprobado por el usuario el 2026-12-30: sin clave, links pegados a mano, visibles para todos y sin guardado automático.

## Para qué
Tener en un solo lugar los links de los Google Sheets de listas que usa el equipo, con responsable y estado, para que no se pierdan.

## Qué hace
- Herramienta `/listas-sheets`, grupo Equipo.
- **Agregar / editar:** link (obligatorio), nombre (obligatorio), responsable, estado y nota. Solo links de Google Sheets.
  Si el Sheet ya está guardado, no se duplica: avisa con qué nombre y en qué estado está.
- **Estados:** Pendiente, En uso, Terminada y Archivada. El estado se cambia desde la fila. No hay borrado: se archiva y se recupera.
- **Lista:** buscador (nombre, responsable y nota, sin distinguir acentos) y filtro por estado. Por defecto muestra todas menos las archivadas.
- **Por fila:** Abrir (pestaña nueva), Copiar link y Editar.
- **Olvidadas:** se marcan las Pendientes o En uso con más de 7 días sin cambios en la consola.

## Fuera de alcance
Clave de acceso, guardado automático de los Sheets que crea la consola, leer el contenido o el avance de los Sheets, borrar.

## Decisiones propias
- La identidad es el Sheet, no la pestaña: dos links a pestañas del mismo archivo cuentan como el mismo.
- El link se reconstruye a partir de su ID (se conservan la pestaña `gid` y `resourcekey`), así nunca se guarda otra dirección.
- El formulario recuerda que la página es pública y que no conviene pegar listas con teléfonos abiertas a cualquiera con el enlace.
- Sin Supabase o sin la tabla, la página abre con un aviso y no guarda nada.

## Enfoques
1. **Tabla en Supabase con seguimiento a mano (elegido):** simple y sin permisos nuevos de Google.
2. Leer el avance de cada Sheet: exige dar acceso a la consola a cada archivo; se puede sumar después.
3. Clave de equipo y guardado automático: propuesto y descartado por el usuario.
