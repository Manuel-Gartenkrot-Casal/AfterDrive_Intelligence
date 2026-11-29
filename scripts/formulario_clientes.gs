/**
 * Formulario de clientes: lo crea y manda cada respuesta a la carpeta del cliente
 * en la app (afterdrive/formulario.py).
 *
 * 1. Pegar este archivo en un proyecto nuevo (https://script.new).
 * 2. Configuración del proyecto > Propiedades de secuencia de comandos:
 *    agregar FORM_TOKEN con el mismo valor que en Render.
 * 3. Ejecutar `instalar` una vez y autorizar. El registro muestra FORM_LINK.
 * Los envíos que fallan (app caída o dormida) se reintentan solos cada hora.
 */

var APP = 'https://afterdrive-intelligence.onrender.com/api/formulario';
var TITULO = 'Contanos tu historia / Tell us your story';
var DESCRIPCION = 'Con estas respuestas preparamos contenido sobre tu empresa para AfterDrive by Alephee. ' +
  'Completá en el idioma que prefieras. Si no tenés un dato, dejalo en blanco.\n' +
  'We use your answers to write about your company for AfterDrive by Alephee. ' +
  'Answer in Spanish or English. Leave blank anything you don\'t know.';
var CODIGO = 'Código de tu empresa (no lo modifiques)';

var AUTORIZA = '¿Autorizan publicar estas respuestas, las citas, las cifras y las fotos?';
var SI = 'Sí / Yes';

// [sección ES, sección EN, [[título en la carpeta, pregunta ES, pregunta EN, párrafo, obligatoria]]]
var SECCIONES = [
  ['La empresa', 'The company', [
    ['Trayectoria y lugar', 'Años de trayectoria y ciudad o país donde operan', 'Years in business and where you operate', false, true],
    ['Qué venden', '¿Qué venden y a quién? Marcas o líneas principales', 'What do you sell, and to whom? Main brands or lines', true, true],
    ['Sitio web', 'Sitio web', 'Website', false, false]
  ]],
  ['La persona entrevistada', 'Interviewee', [
    ['Entrevistado', 'Nombre y cargo de quien responde', 'Your name and role', false, true],
    ['Desafío (cita)', '¿Cuál era el desafío antes de empezar? Contalo con tus palabras (puede citarse textual)', 'What was the challenge before you started? In your own words (may be quoted)', true, true],
    ['Qué cambió (cita)', '¿Qué cambió en el día a día? (puede citarse textual)', 'What changed day to day? (may be quoted)', true, true],
    ['Recomendación (cita)', '¿Qué le dirías a otra empresa que lo está evaluando? (puede citarse textual)', 'What would you tell a company considering it? (may be quoted)', true, false]
  ]],
  ['El trabajo con Alephee', 'Working with Alephee', [
    ['Desde cuándo con Alephee', '¿Desde cuándo trabajan con Alephee?', 'Since when have you worked with Alephee?', false, true],
    ['Soluciones e implementación', '¿Qué soluciones usan y cómo fue la implementación, paso a paso?', 'Which solutions do you use and how was the rollout, step by step?', true, true]
  ]],
  ['Resultados', 'Results', [
    ['Antes y ahora en números', 'Antes y ahora en números (ventas, pedidos, productos publicados, clientes). Indicá fechas, moneda y si las cifras son de tu empresa o de tus clientes',
      'Before and now in numbers (sales, orders, listed products, customers). Include dates, currency, and whether the figures are yours or your customers\'', true, true],
    ['Otros logros', 'Otros logros que quieran destacar', 'Other achievements you want to highlight', true, false]
  ]],
  ['Lo que viene y material', 'What\'s next and material', [
    ['Planes', 'Planes y metas para el próximo año', 'Plans and goals for next year', true, false],
    ['Fotos y logo', 'Link a fotos (portada, persona entrevistada) y logo, en Drive o similar', 'Link to photos (cover, interviewee) and logo, on Drive or similar', false, false],
    ['Autoriza', 'Nombre de quien autoriza la publicación', 'Name of the person authorizing publication', false, true]
  ]]
];

function instalar() {
  var props = PropertiesService.getScriptProperties();
  if (!props.getProperty('FORM_TOKEN')) throw new Error('Falta la propiedad FORM_TOKEN.');
  if (props.getProperty('FORM_ID')) throw new Error('Ya está instalado (para rehacerlo, borrá FORM_ID y los activadores).');
  var form = FormApp.create(TITULO);
  form.setDescription(DESCRIPCION);
  var codigo = form.addTextItem().setTitle(CODIGO).setHelpText('Your company code (do not change it)').setRequired(true);
  SECCIONES.forEach(function (s, i) {
    var titulo = s[0] + ' / ' + s[1];
    if (i) form.addPageBreakItem().setTitle(titulo); else form.addSectionHeaderItem().setTitle(titulo);
    s[2].forEach(function (p) {
      var item = p[3] ? form.addParagraphTextItem() : form.addTextItem();
      item.setTitle(p[1]).setHelpText(p[2]).setRequired(p[4]);
    });
  });
  form.addMultipleChoiceItem().setTitle(AUTORIZA).setHelpText('Do you authorize publishing these answers, quotes, figures and photos?')
    .setChoiceValues([SI, 'No']).setRequired(true);
  if (form.supportsAdvancedResponderPermissions()) form.setPublished(true);
  ScriptApp.newTrigger('alEnviar').forForm(form).onFormSubmit().create();
  ScriptApp.newTrigger('reenviarPendientes').timeBased().everyHours(1).create();
  props.setProperty('FORM_ID', form.getId());
  console.log('FORM_LINK=' + form.createResponse().withItemResponse(codigo.createResponse('CODIGO')).toPrefilledUrl());
  console.log('Editar: ' + form.getEditUrl());
}

// Cada respuesta queda anotada como pendiente hasta que la app confirma que la guardó.
function alEnviar(e) {
  var props = PropertiesService.getScriptProperties();
  var clave = 'PENDIENTE_' + e.response.getId();
  props.setProperty(clave, e.response.getId());
  if (enviar(cuerpoDe(e.response))) props.deleteProperty(clave);
}

function cuerpoDe(respuesta) {
  var valores = {}, codigo = '';
  respuesta.getItemResponses().forEach(function (r) {
    var titulo = r.getItem().getTitle();
    if (titulo === CODIGO) codigo = r.getResponse();
    else valores[titulo] = String(r.getResponse()).trim();
  });
  var lista = [];
  SECCIONES.forEach(function (s) {
    s[2].forEach(function (p) {
      if (valores[p[1]]) lista.push({titulo: 'Formulario: ' + p[0], contenido: p[1] + '\n' + valores[p[1]]});
    });
  });
  return {codigo: codigo, respuesta_id: respuesta.getId(), autorizado: valores[AUTORIZA] === SI, respuestas: lista};
}

// true: guardada. false: queda pendiente (app dormida o caída). Con un código o
// token inválido lanza error, para que Google avise por mail.
function enviar(cuerpo) {
  var token = PropertiesService.getScriptProperties().getProperty('FORM_TOKEN');
  for (var i = 0; i < 3; i++) {
    if (i) Utilities.sleep(30000);
    var estado = 0;
    try {
      estado = UrlFetchApp.fetch(APP, {
        method: 'post', contentType: 'application/json', muteHttpExceptions: true,
        headers: {Authorization: 'Bearer ' + token}, payload: JSON.stringify(cuerpo)
      }).getResponseCode();
    } catch (err) {
      console.log(String(err));
    }
    if (estado === 200) return true;
    if (estado >= 400 && estado < 500 && estado !== 408 && estado !== 429) {
      throw new Error('La app rechazó la respuesta ' + cuerpo.respuesta_id + ': ' + estado);
    }
  }
  return false;
}

function reenviarPendientes() {
  var inicio = Date.now(), props = PropertiesService.getScriptProperties();
  var todas = props.getProperties();
  Object.keys(todas).forEach(function (clave) {
    if (clave.indexOf('PENDIENTE_') !== 0 || Date.now() - inicio > 240000) return;  // Google corta a los 6 min
    var form = FormApp.openById(props.getProperty('FORM_ID'));
    try {
      if (enviar(cuerpoDe(form.getResponse(todas[clave])))) props.deleteProperty(clave);
    } catch (err) {
      console.log(err.message);
    }
  });
}
