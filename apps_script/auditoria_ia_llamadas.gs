/**
 * Webhook de la herramienta «Auditoría IA de llamadas».
 *
 * Recibe la muestra de llamadas que arma la app Flask y crea un Google Sheet nuevo para que los shift
 * leaders y managers auditen a la IA: una fila por ticket con la nota de la IA y la valoración del revisor.
 *
 * Pestañas: «Auditoría» (una fila por ticket), «Resumen» (conteos, gráfica y rangos editables),
 * «Detalle IA» (criterios de la rúbrica, solo consulta) y «Coaching IA».
 *
 * Propiedades del script (Configuración del proyecto → Propiedades del script):
 *   WEBHOOK_TOKEN  (obligatoria) igual a AUDITORIA_IA_LLAMADAS_WEBHOOK_TOKEN de la app.
 *   CARPETA_ID     (opcional)   ID de la carpeta de Drive donde guardar los Sheets.
 *
 * Publicación: Implementar → Nueva implementación → App web → Ejecutar como «Yo» →
 * Quién tiene acceso «Cualquier usuario». La URL terminada en /exec va en
 * AUDITORIA_IA_LLAMADAS_WEBHOOK_URL.
 */

var OPCIONES = [['Bien', '#d9ead3'], ['Neutral', '#fff2cc'], ['Mal', '#f4cccc']];
// Columnas que completa el revisor (desde la primera hasta el final).
var PRIMERA_COLUMNA_REVISOR = 'Valoración revisor';
var COLUMNAS_VALORACION = [
  ['Valoración revisor', 'Tu valoración de la llamada: Bien, Neutral o Mal (rangos en la pestaña «Resumen»).'],
  ['¿La IA auditó bien?', '¿La nota de la IA coincide con lo que pasó en la llamada? Bien, Neutral o Mal.']
];
// Rangos por defecto si la app no los manda (la app manda los suyos en «thresholds»).
var BIEN_DESDE = 85;
var NEUTRAL_DESDE = 75;
// Celdas de «Resumen» donde quedan los rangos editables (filas 9 y 10, columna B).
var CELDA_BIEN = '$B$9';
var CELDA_NEUTRAL = '$B$10';
var COLOR_ENCABEZADO = '#1f3a5f';
var COLOR_REVISOR = '#fff4d6';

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
    var rangos = datos.thresholds || {};
    var bienDesde = Number(rangos.bien_desde) || BIEN_DESDE;
    var neutralDesde = Number(rangos.neutral_desde) || NEUTRAL_DESDE;

    var nombre = String(datos.sheet_name || 'Auditoría IA llamadas');
    var libro = SpreadsheetApp.create(nombre);
    var hoja = libro.getSheets()[0];
    hoja.setName('Auditoría');
    // «Resumen» va antes que las fórmulas de «Auditoría», que leen sus rangos.
    var resumen = libro.insertSheet('Resumen');
    escribirAuditoria_(hoja, encabezados, filas, datos.reviewer_options || []);
    escribirResumen_(resumen, encabezados, filas.length, datos.reviewer_options || [], bienDesde, neutralDesde);

    var encabezadosDetalle = datos.detail_headers || [];
    var filasDetalle = datos.detail_rows || [];
    if (encabezadosDetalle.length && filasDetalle.length) {
      escribirSoloLectura_(libro.insertSheet('Detalle IA'), encabezadosDetalle, filasDetalle,
        'Desglose de la IA de Multiadmin', ['Justificación IA']);
    }
    var encabezadosCoaching = datos.coaching_headers || [];
    var filasCoaching = datos.coaching_rows || [];
    if (encabezadosCoaching.length && filasCoaching.length) {
      escribirSoloLectura_(libro.insertSheet('Coaching IA'), encabezadosCoaching, filasCoaching,
        'Coaching de la IA de Multiadmin', ['Aciertos IA', 'Mejoras IA', 'Próximas acciones IA']);
    }

    libro.setActiveSheet(hoja);
    moverACarpeta_(libro);
    return responder_({ ok: true, spreadsheet_url: libro.getUrl(), spreadsheet_name: nombre });
  } catch (error) {
    return responder_({ ok: false, error: 'Apps Script no pudo crear el Google Sheet: ' + error.message });
  }
}

function escribirAuditoria_(hoja, encabezados, filas, revisores) {
  var columnas = encabezados.length;
  var cantidad = filas.length;
  hoja.getRange(1, 1, 1, columnas).setValues([encabezados])
    .setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO).setWrap(true);
  hoja.getRange(2, 1, cantidad, columnas).setValues(filas).setVerticalAlignment('middle');
  hoja.setFrozenRows(1);

  var reglas = [];
  var colorear = function (rango) {
    OPCIONES.forEach(function (o) {
      reglas.push(SpreadsheetApp.newConditionalFormatRule()
        .whenTextEqualTo(o[0]).setBackground(o[1]).setRanges([rango]).build());
    });
  };

  // «Valoración IA» se calcula con la Nota IA % y los rangos editables de «Resumen».
  var colNota = encabezados.indexOf('Nota IA %') + 1;
  var colValoracionIa = encabezados.indexOf('Valoración IA') + 1;
  if (colNota > 0 && colValoracionIa > 0) {
    var rangoIa = hoja.getRange(2, colValoracionIa, cantidad, 1);
    var bien = 'Resumen!' + CELDA_BIEN;
    var neutral = 'Resumen!' + CELDA_NEUTRAL;
    var nota = columnaLetra_(colNota);
    var formulas = [];
    for (var f = 2; f <= cantidad + 1; f++) {
      var celda = nota + f;
      formulas.push(['=IF(' + celda + '="","",IF(' + celda + '>=' + bien + ',"Bien",IF(' + celda + '>=' +
        neutral + ',"Neutral","Mal")))']);
    }
    rangoIa.setFormulas(formulas).setHorizontalAlignment('center');
    colorear(rangoIa);
    hoja.getRange(1, colValoracionIa).setNote('Se calcula sola con la Nota IA % y los rangos de la pestaña «Resumen».');
  }

  COLUMNAS_VALORACION.forEach(function (columna) {
    var col = encabezados.indexOf(columna[0]) + 1;
    if (col < 1) return;
    var rango = hoja.getRange(2, col, cantidad, 1);
    rango.setDataValidation(
      SpreadsheetApp.newDataValidation()
        .requireValueInList(OPCIONES.map(function (o) { return o[0]; }), true)
        .setAllowInvalid(false)
        .setHelpText(columna[1])
        .build()
    ).setHorizontalAlignment('center');
    colorear(rango);
    hoja.setColumnWidth(col, 150);
  });
  hoja.setConditionalFormatRules(reglas);

  var colRevisor = encabezados.indexOf('Revisor') + 1;
  if (colRevisor > 0) {
    hoja.setColumnWidth(colRevisor, 170);
    if (revisores.length) {
      hoja.getRange(2, colRevisor, cantidad, 1).setDataValidation(
        SpreadsheetApp.newDataValidation().requireValueInList(revisores, true).setAllowInvalid(true)
          .setHelpText('Elige tu nombre en las llamadas que vas a revisar.').build()
      );
    }
  }
  var colComentario = encabezados.indexOf('Comentario') + 1;
  if (colComentario > 0) {
    hoja.setColumnWidth(colComentario, 380);
    hoja.getRange(2, colComentario, cantidad, 1).setWrap(true);
  }
  var colMotivo = encabezados.indexOf('Motivo') + 1;
  if (colMotivo > 0) hoja.setColumnWidth(colMotivo, 200);

  var primeraRevisor = encabezados.indexOf(PRIMERA_COLUMNA_REVISOR) + 1;
  if (primeraRevisor > 0) {
    hoja.getRange(1, primeraRevisor, 1, columnas - primeraRevisor + 1)
      .setBackground(COLOR_REVISOR).setFontColor(COLOR_ENCABEZADO);
    // Las columnas automáticas avisan antes de editarlas.
    hoja.getRange(1, 1, cantidad + 1, primeraRevisor - 1).protect()
      .setDescription('Datos de la IA de Multiadmin').setWarningOnly(true);
  }
  hoja.getRange(1, 1, cantidad + 1, columnas).createFilter();
}

// Tickets en Bien / Neutral / Mal según la IA y según el revisor, con gráfica, rangos editables y
// cuántos tickets tiene cada revisor.
function escribirResumen_(hoja, encabezados, cantidad, revisores, bienDesde, neutralDesde) {
  var rango = function (titulo) {
    var col = encabezados.indexOf(titulo) + 1;
    if (col < 1) return '';
    var letra = columnaLetra_(col);
    return "'Auditoría'!" + letra + '2:' + letra + (cantidad + 1);
  };
  var ia = rango('Valoración IA');
  var revisor = rango('Valoración revisor');
  var auditoIa = rango('¿La IA auditó bien?');
  var asignado = rango('Revisor');
  var bien = CELDA_BIEN;
  var neutral = CELDA_NEUTRAL;
  var contar = function (r, valor) { return r ? '=COUNTIF(' + r + ',"' + valor + '")' : ''; };
  var encabezar = function (fila, columna, ancho) {
    hoja.getRange(fila, columna, 1, ancho).setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO);
  };
  var gris = function (fila, texto) {
    hoja.getRange(fila, 1).setValue(texto).setFontStyle('italic').setFontColor('#666666');
  };

  var etiquetas = [
    '="Bien (" & ' + bien + ' & "–100 %)"',
    '="Neutral (" & ' + neutral + ' & "–" & (' + bien + '-1) & " %)"',
    '="Mal (0–" & (' + neutral + '-1) & " %)"'
  ];
  var tabla = [['Valoración', 'IA', 'Revisor']];
  OPCIONES.forEach(function (o, i) { tabla.push([etiquetas[i], contar(ia, o[0]), contar(revisor, o[0])]); });
  tabla.push(['Sin valorar', '', revisor ? '=COUNTBLANK(' + revisor + ')' : '']);
  hoja.getRange(1, 1, tabla.length, 3).setValues(tabla);
  encabezar(1, 1, 3);
  OPCIONES.forEach(function (o, i) { hoja.getRange(i + 2, 1).setBackground(o[1]); });
  hoja.setColumnWidth(1, 190);
  gris(6, 'Cuenta tickets (una fila de «Auditoría» = una llamada).');

  // Rangos editables: «Valoración IA» y esta tabla se recalculan solos.
  hoja.getRange(8, 1, 3, 2).setValues([
    ['Rangos (edítalos)', 'Nota IA %'],
    ['Bien desde', bienDesde],
    ['Neutral desde', neutralDesde]
  ]);
  encabezar(8, 1, 2);
  hoja.getRange(9, 2, 2, 1).setBackground(COLOR_REVISOR).setFontWeight('bold').setDataValidation(
    SpreadsheetApp.newDataValidation().requireNumberBetween(0, 100).setAllowInvalid(false)
      .setHelpText('Número entre 0 y 100. «Bien desde» debe ser mayor que «Neutral desde».').build()
  );
  gris(11, 'Mal: todo lo que esté por debajo de «Neutral desde».');

  var fila = 13;
  var auditoria = [['¿La IA auditó bien?', 'Tickets']];
  OPCIONES.forEach(function (o) { auditoria.push([o[0], contar(auditoIa, o[0])]); });
  hoja.getRange(fila, 1, auditoria.length, 2).setValues(auditoria);
  encabezar(fila, 1, 2);
  OPCIONES.forEach(function (o, i) { hoja.getRange(fila + 1 + i, 1).setBackground(o[1]); });

  fila += auditoria.length + 1;
  var porRevisor = [['Revisor', 'Tickets']];
  revisores.forEach(function (nombre) { porRevisor.push([nombre, contar(asignado, nombre.replace(/"/g, '""'))]); });
  porRevisor.push(['Sin asignar', asignado ? '=COUNTBLANK(' + asignado + ')' : '']);
  hoja.getRange(fila, 1, porRevisor.length, 2).setValues(porRevisor);
  encabezar(fila, 1, 2);
  hoja.getRange(fila + porRevisor.length - 1, 1, 1, 2).setFontWeight('bold');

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

// Pestaña de consulta: encabezado, columnas de texto anchas y protección con aviso.
function escribirSoloLectura_(hoja, encabezados, filas, descripcion, columnasTexto) {
  var columnas = encabezados.length;
  hoja.getRange(1, 1, 1, columnas).setValues([encabezados])
    .setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO);
  hoja.getRange(2, 1, filas.length, columnas).setValues(filas).setVerticalAlignment('top');
  hoja.setFrozenRows(1);
  columnasTexto.forEach(function (titulo) {
    var col = encabezados.indexOf(titulo) + 1;
    if (col < 1) return;
    hoja.setColumnWidth(col, 380);
    hoja.getRange(2, col, filas.length, 1).setWrap(true);
  });
  hoja.getRange(1, 1, filas.length + 1, columnas).protect().setDescription(descripcion).setWarningOnly(true);
  hoja.getRange(1, 1, filas.length + 1, columnas).createFilter();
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

function moverACarpeta_(libro) {
  var carpetaId = PropertiesService.getScriptProperties().getProperty('CARPETA_ID');
  if (!carpetaId) return;
  DriveApp.getFileById(libro.getId()).moveTo(DriveApp.getFolderById(carpetaId));
}

function responder_(objeto) {
  return ContentService.createTextOutput(JSON.stringify(objeto)).setMimeType(ContentService.MimeType.JSON);
}
