# Identidad Compinche

Recursos de marca para el admin, los informes y cualquier exporte.

## Archivos

| Archivo | Uso |
|---|---|
| `compinche-logo.png` | Logo horizontal (isotipo + «ompinche»), fondo transparente. Portadas de informes, cabeceras de PDF. |
| `compinche-isotipo.png` | Solo el isotipo (la «C» con el personaje), cuadrado, fondo transparente. Espacios chicos: sidebar, avatares. |
| `favicon-32.png` | Favicon de la consola. |
| `apple-touch-icon.png` | Ícono 180×180 sobre blanco para accesos directos. |

Desde Jinja: `{{ url_for('static', filename='brand/compinche-logo.png') }}`.

## Reglas de uso

- **Siempre sobre fondo blanco o muy claro.** La cara del personaje y los botones de la camisa son
  el propio fondo: sobre fondos oscuros o de color el personaje se pierde. En modo oscuro o
  sobre color, poner el logo dentro de una placa blanca (ver `.app-brand__mark--logo`).
- No recolorear, estirar ni separar el isotipo del wordmark en el logo horizontal.
- Dejar aire alrededor: al menos la altura de la «o» del wordmark por cada lado.
- Tamaño mínimo: logo horizontal 120 px de ancho; isotipo 24 px.

## Paleta

| Token | Hex | Rol |
|---|---|---|
| Naranja Compinche | `#F7A01F` | Arco de la «C», franjas y detalles cálidos. |
| Rojo Compinche | `#C22133` | Acento principal de informes: títulos de marca, botones, subrayados. |
| Tinta | `#141414` | Wordmark y texto principal. |
| Blanco | `#FFFFFF` | Fondo del logo. |

Tokens CSS: `--brand-naranja`, `--brand-rojo`, `--brand-tinta` en `static/styles.css` y
`--marca-naranja`, `--marca-rojo`, `--marca-tinta` en `static/auditoria_informe.css`.

El rojo de marca no reemplaza a los colores de estado (error, aviso, ok): esos se mantienen.

## Dónde ya está aplicado

- Favicon e isotipo en el sidebar (`templates/base.html`).
- Portada de los informes de auditoría de chats y de NPS (`static/auditoria_informe.css`).
  Se puede reemplazar por otro logo dejando `static/informe-logo.svg` (ver `tools/auditoria_chats.py`).
- PDF del reporte de agentes (`static/reporte_exportar.js` + `static/reporte_impresion.css`).

## Origen

Los PNG se generaron desde la imagen del logo entregada (fondo gris claro quitado, ~980 px de
ancho). Si aparece la versión vectorial oficial (SVG/AI), conviene reemplazar estos archivos por
exportes de ella con los mismos nombres.
