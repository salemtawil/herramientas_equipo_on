/**
 * Webhook de la herramienta «Usuarios a Sheets» (también lo usa «Crear lista en Google Sheets» de NPS).
 *
 * Recibe las filas que arma la app Flask y crea un Google Sheet nuevo para que los agentes llamen.
 * Todo se ubica por el NOMBRE de la columna, no por su posición: si la app manda columnas de más
 * (p. ej. «Comentarios y recomendaciones del usuario» en la lista de detractores de NPS), se agregan
 * al final sin romper nada.
 *
 * Lo que manda la app (POST JSON):
 *   sheet_name     nombre del Google Sheet
 *   headers        columnas, en orden
 *   rows           filas (listas del mismo largo que headers)
 *   agent_options  nombres para el desplegable de «Agente»
 *   webhook_token  igual a APPS_SCRIPT_WEBHOOK_TOKEN de la app
 * Lo que responde: { ok, spreadsheet_url, spreadsheet_name } o { ok: false, error }.
 *
 * La hoja queda compartida: cualquiera con el link puede editarla (los agentes no necesitan pedir acceso).
 * Si la cuenta de Google no permite compartir fuera de su organización, queda «cualquiera de la
 * organización con el link» y la hoja se crea igual.
 *
 * Propiedades del script (Configuración del proyecto → Propiedades del script):
 *   WEBHOOK_TOKEN  (obligatoria) igual a APPS_SCRIPT_WEBHOOK_TOKEN de la app.
 *   CARPETA_ID     (opcional)   ID de la carpeta de Drive donde guardar los Sheets.
 *
 * Publicación: Implementar → Gestionar implementaciones → editar (lápiz) → Versión: «Nueva versión»
 * → Implementar. Así la URL /exec no cambia y no hay que tocar APPS_SCRIPT_WEBHOOK_URL.
 */

var COLOR_ENCABEZADO = '#1f3a5f';
var COLOR_COMPLETAR = '#fff4d6'; // columnas que completa el agente
var COLOR_CONTESTO = '#e6f4ea'; // fila de alguien que contestó
// Columnas que completa el agente durante la llamada (se pintan para que se vean).
var COLUMNAS_AGENTE = ['Agente', 'Contesto', 'SMS', 'Ticket', 'Comentarios y recomendaciones del usuario'];
var COLUMNAS_CASILLA = ['Contesto', 'SMS'];
var COLUMNAS_TEXTO_LARGO = ['Nota', 'Comentarios y recomendaciones del usuario'];
var ANCHOS = { Nombre: 200, Telefono: 120, Perfil: 220, Region: 160, TZ: 90, Agente: 140, Ticket: 220 };

function doPost(e) {
  try {
    var datos = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    var token = PropertiesService.getScriptProperties().getProperty('WEBHOOK_TOKEN');
    if (!token || datos.webhook_token !== token) {
      return responder_({ ok: false, error: 'Token del webhook inválido. Revisa APPS_SCRIPT_WEBHOOK_TOKEN.' });
    }
    var encabezados = (datos.headers || []).map(String);
    var filas = datos.rows || [];
    if (!encabezados.length || !filas.length) {
      return responder_({ ok: false, error: 'No llegaron filas para crear el Google Sheet.' });
    }

    var nombre = String(datos.sheet_name || 'Usuarios limpiados');
    var libro = SpreadsheetApp.create(nombre);
    var hoja = libro.getSheets()[0];
    hoja.setName('Usuarios');
    escribir_(hoja, encabezados, filas, datos.agent_options || []);
    moverACarpeta_(libro);
    compartirConLink_(libro);

    return responder_({ ok: true, spreadsheet_url: libro.getUrl(), spreadsheet_name: libro.getName() });
  } catch (error) {
    return responder_({ ok: false, error: 'No se pudo crear el Google Sheet: ' + error.message });
  }
}

function escribir_(hoja, encabezados, filas, agentes) {
  var ancho = encabezados.length;
  var alto = filas.length;
  // Cada fila del mismo largo que los encabezados (si la app manda de más o de menos, no falla).
  var valores = filas.map(function (fila) {
    var salida = [];
    for (var i = 0; i < ancho; i++) salida.push(fila[i] === null || fila[i] === undefined ? '' : fila[i]);
    return salida;
  });

  var columna = function (nombreColumna) { return encabezados.indexOf(nombreColumna) + 1; };

  // El teléfono como texto: así no se pierde ningún dígito ni se muestra en notación científica.
  if (columna('Telefono')) hoja.getRange(2, columna('Telefono'), alto, 1).setNumberFormat('@');

  hoja.getRange(1, 1, 1, ancho).setValues([encabezados])
    .setFontWeight('bold').setFontColor('#ffffff').setBackground(COLOR_ENCABEZADO).setWrap(true);
  hoja.getRange(2, 1, alto, ancho).setValues(valores).setVerticalAlignment('top');
  hoja.setFrozenRows(1);

  COLUMNAS_CASILLA.forEach(function (nombreColumna) {
    if (columna(nombreColumna)) hoja.getRange(2, columna(nombreColumna), alto, 1).insertCheckboxes();
  });

  var opciones = agentes.map(String).filter(function (a) { return a.trim(); });
  if (columna('Agente') && opciones.length) {
    var regla = SpreadsheetApp.newDataValidation().requireValueInList(opciones, true).setAllowInvalid(true).build();
    hoja.getRange(2, columna('Agente'), alto, 1).setDataValidation(regla);
  }

  COLUMNAS_AGENTE.forEach(function (nombreColumna) {
    if (columna(nombreColumna)) hoja.getRange(1, columna(nombreColumna)).setBackground('#8a5a00');
  });
  COLUMNAS_AGENTE.forEach(function (nombreColumna) {
    if (columna(nombreColumna) && COLUMNAS_CASILLA.indexOf(nombreColumna) < 0) {
      hoja.getRange(2, columna(nombreColumna), alto, 1).setBackground(COLOR_COMPLETAR);
    }
  });

  COLUMNAS_TEXTO_LARGO.forEach(function (nombreColumna) {
    if (!columna(nombreColumna)) return;
    hoja.setColumnWidth(columna(nombreColumna), 360);
    hoja.getRange(2, columna(nombreColumna), alto, 1).setWrap(true);
  });
  Object.keys(ANCHOS).forEach(function (nombreColumna) {
    if (columna(nombreColumna)) hoja.setColumnWidth(columna(nombreColumna), ANCHOS[nombreColumna]);
  });
  var comentarios = columna('Comentarios y recomendaciones del usuario');
  if (comentarios) {
    hoja.getRange(1, comentarios).setNote('Lo que dijo el usuario en la llamada. Al cargar el CSV en NPS por sistema queda como nota del seguimiento.');
  }

  // Fila en verde cuando «Contesto» está marcado.
  if (columna('Contesto')) {
    var letra = columnaLetra_(columna('Contesto'));
    var verde = SpreadsheetApp.newConditionalFormatRule()
      .whenFormulaSatisfied('=$' + letra + '2=TRUE')
      .setBackground(COLOR_CONTESTO)
      .setRanges([hoja.getRange(2, 1, alto, ancho)])
      .build();
    hoja.setConditionalFormatRules([verde]);
  }

  hoja.getRange(1, 1, alto + 1, ancho).createFilter();
}

function moverACarpeta_(libro) {
  var carpetaId = PropertiesService.getScriptProperties().getProperty('CARPETA_ID');
  if (!carpetaId) return;
  DriveApp.getFileById(libro.getId()).moveTo(DriveApp.getFolderById(carpetaId));
}

function compartirConLink_(libro) {
  var archivo = DriveApp.getFileById(libro.getId());
  try {
    archivo.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.EDIT);
  } catch (error) {
    // Cuentas de empresa que bloquean compartir fuera del dominio.
    try {
      archivo.setSharing(DriveApp.Access.DOMAIN_WITH_LINK, DriveApp.Permission.EDIT);
    } catch (otroError) {
      // Sin permiso para compartir: la hoja se crea igual y se comparte a mano.
    }
  }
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

function responder_(objeto) {
  return ContentService.createTextOutput(JSON.stringify(objeto)).setMimeType(ContentService.MimeType.JSON);
}
