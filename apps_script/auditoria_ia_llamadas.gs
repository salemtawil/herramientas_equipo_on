/**
 * Webhook de la herramienta «Auditoría IA de llamadas».
 *
 * Recibe la muestra de llamadas que arma la app Flask y crea un Google Sheet nuevo listo para que
 * un shift leader o manager audite a la IA: una fila por criterio de la rúbrica de cada llamada.
 *
 * Propiedades del script (Configuración del proyecto → Propiedades del script):
 *   WEBHOOK_TOKEN  (obligatoria) igual a AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN de la app.
 *   CARPETA_ID     (opcional)   ID de la carpeta de Drive donde guardar los Sheets.
 *
 * Publicación: Implementar → Nueva implementación → App web → Ejecutar como «Yo» →
 * Quién tiene acceso «Cualquier usuario». La URL terminada en /exec va en
 * AUDITORIA_IA_LLAMADAS_WEBHOOK_URL.
 */

// Columnas que completa el revisor (el resto se llena desde Multiadmin).
var COLUMNAS_REVISOR = ['Nota humana %', '¿De acuerdo con la IA?', 'Comentario', 'Revisor'];
var COLOR_ENCABEZADO = '#1f3a5f';
var COLOR_REVISOR = '#fff4d6';
var COLOR_ALTERNO = '#f3f6fa';

function doPost(e) {
  try {
    var datos = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    var token = PropertiesService.getScriptProperties().getProperty('WEBHOOK_TOKEN');
    if (!token || datos.webhook_token !== token) {
      return responder_({ ok: false, error: 'Token del webhook inválido. Revisa AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN.' });
    }
    var encabezados = datos.headers || [];
    var filas = datos.rows || [];
    if (!encabezados.length || !filas.length) {
      return responder_({ ok: false, error: 'No llegaron filas para crear el Google Sheet.' });
    }

    var nombre = String(datos.sheet_name || 'Auditoría IA llamadas');
    var libro = SpreadsheetApp.create(nombre);
    var hoja = libro.getSheets()[0];
    hoja.setName('Auditoría');
    escribirAuditoria_(hoja, encabezados, filas);

    var encabezadosCoaching = datos.coaching_headers || [];
    var filasCoaching = datos.coaching_rows || [];
    if (encabezadosCoaching.length && filasCoaching.length) {
      escribirCoaching_(libro.insertSheet('Coaching IA'), encabezadosCoaching, filasCoaching);
    }

    moverACarpeta_(libro);
    return responder_({ ok: true, spreadsheet_url: libro.getUrl(), spreadsheet_name: nombre });
  } catch (error) {
    return responder_({ ok: false, error: 'Apps Script no pudo crear el Google Sheet: ' + error.message });
  }
}

function escribirAuditoria_(hoja, encabezados, filas) {
  var columnas = encabezados.length;
  hoja.getRange(1, 1, 1, columnas).setValues([encabezados])
    .setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO).setWrap(true);
  hoja.getRange(2, 1, filas.length, columnas).setValues(filas).setVerticalAlignment('top');
  hoja.setFrozenRows(1);

  // Fondo alterno por llamada (cambia cuando cambia el Ticket).
  var colTicket = encabezados.indexOf('Ticket');
  var alterno = false;
  var anterior = null;
  var fondos = filas.map(function (fila) {
    if (fila[colTicket] !== anterior) {
      alterno = !alterno;
      anterior = fila[colTicket];
    }
    return new Array(columnas).fill(alterno ? COLOR_ALTERNO : '#ffffff');
  });
  hoja.getRange(2, 1, filas.length, columnas).setBackgrounds(fondos);

  var colNota = encabezados.indexOf('Nota humana %') + 1;
  var colAcuerdo = encabezados.indexOf('¿De acuerdo con la IA?') + 1;
  var colJustificacion = encabezados.indexOf('Justificación IA') + 1;
  var primeraRevisor = encabezados.indexOf(COLUMNAS_REVISOR[0]) + 1;

  if (colNota > 0) {
    hoja.getRange(2, colNota, filas.length, 1).setDataValidation(
      SpreadsheetApp.newDataValidation().requireNumberBetween(0, 100).setAllowInvalid(false)
        .setHelpText('Nota de 0 a 100 para este criterio.').build()
    );
  }
  if (colAcuerdo > 0) {
    hoja.getRange(2, colAcuerdo, filas.length, 1).setDataValidation(
      SpreadsheetApp.newDataValidation().requireValueInList(['Sí', 'Parcial', 'No'], true)
        .setAllowInvalid(false).build()
    );
  }
  if (primeraRevisor > 0) {
    hoja.getRange(1, primeraRevisor, filas.length + 1, columnas - primeraRevisor + 1)
      .setBackground(COLOR_REVISOR);
    hoja.getRange(1, primeraRevisor, 1, columnas - primeraRevisor + 1)
      .setFontColor('#1f3a5f');
    // Las columnas automáticas avisan antes de editarlas.
    var proteccion = hoja.getRange(1, 1, filas.length + 1, primeraRevisor - 1).protect();
    proteccion.setDescription('Datos de la IA de Multiadmin').setWarningOnly(true);
  }
  if (colJustificacion > 0) {
    hoja.setColumnWidth(colJustificacion, 380);
    hoja.getRange(2, colJustificacion, filas.length, 1).setWrap(true);
  }
  var colComentario = encabezados.indexOf('Comentario') + 1;
  if (colComentario > 0) hoja.setColumnWidth(colComentario, 260);
  hoja.getRange(1, 1, filas.length + 1, columnas).createFilter();
}

function escribirCoaching_(hoja, encabezados, filas) {
  var columnas = encabezados.length;
  hoja.getRange(1, 1, 1, columnas).setValues([encabezados])
    .setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO);
  hoja.getRange(2, 1, filas.length, columnas).setValues(filas).setWrap(true).setVerticalAlignment('top');
  hoja.setFrozenRows(1);
  for (var c = 3; c <= columnas; c++) hoja.setColumnWidth(c, 320);
  hoja.getRange(1, 1, filas.length + 1, columnas).protect()
    .setDescription('Coaching de la IA de Multiadmin').setWarningOnly(true);
}

function moverACarpeta_(libro) {
  var carpetaId = PropertiesService.getScriptProperties().getProperty('CARPETA_ID');
  if (!carpetaId) return;
  DriveApp.getFileById(libro.getId()).moveTo(DriveApp.getFolderById(carpetaId));
}

function responder_(objeto) {
  return ContentService.createTextOutput(JSON.stringify(objeto)).setMimeType(ContentService.MimeType.JSON);
}
