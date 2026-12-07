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
var COLUMNAS_REVISOR = ['Evaluación revisor', '¿La IA auditó bien?', 'Comentario', 'Revisor'];
// Columnas con lista Bien / Neutral / Mal y su ayuda.
var COLUMNAS_EVALUACION = [
  ['Evaluación revisor', 'Tu evaluación del agente en este criterio: Bien, Neutral o Mal (rangos en la pestaña «Resumen»).'],
  ['¿La IA auditó bien?', '¿La IA evaluó bien este criterio? Bien, Neutral o Mal.']
];
var OPCIONES = [['Bien', '#d9ead3'], ['Neutral', '#fff2cc'], ['Mal', '#f4cccc']];
// Rangos por defecto de la Nota IA %: Bien desde 85, Neutral desde 75, Mal por debajo.
// En cada Sheet se pueden cambiar en la pestaña «Resumen» y todo se recalcula.
var BIEN_DESDE = 85;
var NEUTRAL_DESDE = 75;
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

    var encabezadosAsignacion = datos.assignment_headers || [];
    var filasAsignacion = datos.assignment_rows || [];
    if (encabezadosAsignacion.length && filasAsignacion.length) {
      var hojaAsignacion = libro.insertSheet('Asignación', 0);
      escribirAsignacion_(hojaAsignacion, encabezadosAsignacion, filasAsignacion, datos.reviewer_options || []);
      enlazarRevisor_(hoja, encabezados, filas.length, encabezadosAsignacion);
      libro.setActiveSheet(hojaAsignacion);
    }

    var encabezadosCoaching = datos.coaching_headers || [];
    var filasCoaching = datos.coaching_rows || [];
    if (encabezadosCoaching.length && filasCoaching.length) {
      escribirCoaching_(libro.insertSheet('Coaching IA'), encabezadosCoaching, filasCoaching);
    }

    escribirResumen_(libro.insertSheet('Resumen'), encabezados, filas.length);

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

  var colJustificacion = encabezados.indexOf('Justificación IA') + 1;
  var primeraRevisor = encabezados.indexOf(COLUMNAS_REVISOR[0]) + 1;

  var reglas = [];
  COLUMNAS_EVALUACION.forEach(function (columna) {
    var col = encabezados.indexOf(columna[0]) + 1;
    if (col < 1) return;
    var rango = hoja.getRange(2, col, filas.length, 1);
    rango.setDataValidation(
      SpreadsheetApp.newDataValidation()
        .requireValueInList(OPCIONES.map(function (o) { return o[0]; }), true)
        .setAllowInvalid(false)
        .setHelpText(columna[1])
        .build()
    );
    OPCIONES.forEach(function (o) {
      reglas.push(SpreadsheetApp.newConditionalFormatRule()
        .whenTextEqualTo(o[0]).setBackground(o[1]).setRanges([rango]).build());
    });
    hoja.setColumnWidth(col, 150);
  });
  hoja.setConditionalFormatRules(reglas);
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

// Una fila por llamada: cada shift leader o manager elige su nombre en las llamadas que revisará.
function escribirAsignacion_(hoja, encabezados, filas, revisores) {
  var columnas = encabezados.length;
  hoja.getRange(1, 1, 1, columnas).setValues([encabezados])
    .setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO);
  hoja.getRange(2, 1, filas.length, columnas).setValues(filas);
  hoja.setFrozenRows(1);
  hoja.getRange(1, 1, filas.length + 1, columnas - 1).protect()
    .setDescription('Datos de la muestra').setWarningOnly(true);

  var colRevisor = columnas;
  var rangoRevisor = hoja.getRange(2, colRevisor, filas.length, 1);
  hoja.getRange(1, colRevisor, filas.length + 1, 1).setBackground(COLOR_REVISOR).setFontColor('#1f3a5f');
  hoja.getRange(1, colRevisor).setFontWeight('bold');
  hoja.setColumnWidth(colRevisor, 180);
  if (revisores.length) {
    rangoRevisor.setDataValidation(
      SpreadsheetApp.newDataValidation().requireValueInList(revisores, true).setAllowInvalid(true)
        .setHelpText('Elige tu nombre en las llamadas que vas a revisar.').build()
    );
  }

  // Resumen: cuántas llamadas tiene cada revisor y cuántas faltan por asignar.
  var colResumen = columnas + 2;
  var letraRevisor = columnaLetra_(colRevisor);
  var rangoTexto = letraRevisor + '2:' + letraRevisor + (filas.length + 1);
  var resumen = [['Revisor', 'Llamadas']];
  revisores.forEach(function (nombre) {
    resumen.push([nombre, '=COUNTIF(' + rangoTexto + ',"' + nombre.replace(/"/g, '""') + '")']);
  });
  resumen.push(['Sin asignar', '=COUNTBLANK(' + rangoTexto + ')']);
  hoja.getRange(1, colResumen, resumen.length, 2).setValues(resumen);
  hoja.getRange(1, colResumen, 1, 2).setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO);
  hoja.getRange(resumen.length, colResumen, 1, 2).setFontWeight('bold');
  hoja.setColumnWidth(colResumen, 160);
}

// La columna Revisor de «Auditoría» se llena sola desde «Asignación» (mismo Ticket).
function enlazarRevisor_(hoja, encabezados, cantidad, encabezadosAsignacion) {
  var colRevisor = encabezados.indexOf('Revisor') + 1;
  var colTicket = encabezados.indexOf('Ticket') + 1;
  if (colRevisor < 1 || colTicket < 1) return;
  var colRevisorAsignacion = encabezadosAsignacion.length;
  hoja.getRange(2, colRevisor, cantidad, 1).setFormulaR1C1(
    "=IFERROR(VLOOKUP(RC" + colTicket + ",'Asignación'!C1:C" + colRevisorAsignacion + "," +
    colRevisorAsignacion + ",FALSE)&\"\",\"\")"
  );
  hoja.getRange(1, colRevisor).setNote('Se completa desde la pestaña «Asignación».');
}

// Cuántos criterios cayeron en Bien / Neutral / Mal según la IA (por Nota IA %) y según el revisor, con gráfica.
// Los rangos viven en celdas editables (B9 y B10) de la misma pestaña.
function escribirResumen_(hoja, encabezados, cantidad) {
  var colNota = encabezados.indexOf('Nota IA %') + 1;
  var colRevisor = encabezados.indexOf('Evaluación revisor') + 1;
  if (colNota < 1 || colRevisor < 1) return;
  var rango = function (col) {
    var letra = columnaLetra_(col);
    return "'Auditoría'!" + letra + '2:' + letra + (cantidad + 1);
  };
  var nota = rango(colNota);
  var revisor = rango(colRevisor);
  var bien = '$B$9';
  var neutral = '$B$10';

  var tabla = [
    ['Franja', 'IA', 'Revisor'],
    ['="Bien (" & ' + bien + ' & "–100 %)"', '=COUNTIF(' + nota + ',">="&' + bien + ')', '=COUNTIF(' + revisor + ',"Bien")'],
    ['="Neutral (" & ' + neutral + ' & "–" & (' + bien + '-1) & " %)"',
      '=COUNTIFS(' + nota + ',">="&' + neutral + ',' + nota + ',"<"&' + bien + ')', '=COUNTIF(' + revisor + ',"Neutral")'],
    ['="Mal (0–" & (' + neutral + '-1) & " %)"', '=COUNTIF(' + nota + ',"<"&' + neutral + ')', '=COUNTIF(' + revisor + ',"Mal")'],
    ['Sin evaluar', '', '=COUNTBLANK(' + revisor + ')']
  ];
  hoja.getRange(1, 1, tabla.length, 3).setValues(tabla);
  hoja.getRange(1, 1, 1, 3).setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO);
  OPCIONES.forEach(function (o, i) { hoja.getRange(i + 2, 1).setBackground(o[1]); });
  hoja.setColumnWidth(1, 190);
  hoja.getRange(6, 1).setValue('Cuenta criterios (una fila de «Auditoría» = un criterio).')
    .setFontStyle('italic').setFontColor('#666666');

  // Rangos configurables.
  hoja.getRange(8, 1, 3, 2).setValues([
    ['Rangos (edítalos)', 'Nota IA %'],
    ['Bien desde', BIEN_DESDE],
    ['Neutral desde', NEUTRAL_DESDE]
  ]);
  hoja.getRange(8, 1, 1, 2).setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO);
  hoja.getRange(9, 2, 2, 1).setBackground(COLOR_REVISOR).setFontWeight('bold').setDataValidation(
    SpreadsheetApp.newDataValidation().requireNumberBetween(0, 100).setAllowInvalid(false)
      .setHelpText('Número entre 0 y 100. «Bien desde» debe ser mayor que «Neutral desde».').build()
  );
  hoja.getRange(11, 1).setValue('Mal: todo lo que esté por debajo de «Neutral desde». La tabla y la gráfica se actualizan solas.')
    .setFontStyle('italic').setFontColor('#666666');

  hoja.insertChart(hoja.newChart()
    .setChartType(Charts.ChartType.COLUMN)
    .addRange(hoja.getRange(1, 1, 4, 3))
    .setNumHeaders(1)
    .setPosition(1, 5, 0, 0)
    .setOption('title', 'Bien / Neutral / Mal: IA vs revisor')
    .setOption('colors', ['#1f3a5f', '#f6b26b'])
    .setOption('legend', { position: 'top' })
    .setOption('width', 620)
    .setOption('height', 360)
    .build());
}

function columnaLetra_(numero) {
  var letra = '';
  while (numero > 0) {
    var resto = (numero - 1) % 26;
    letra = String.fromCharCode(65 + resto) + letra;
    numero = Math.floor((numero - 1) / 26);
  }
  return letra;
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
