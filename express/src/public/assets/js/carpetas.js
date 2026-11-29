/* carpetas.js — Carpeta de cada cliente: datos del cliente y eventos.
   Parte del dashboard (index.html): scripts clásicos que comparten el ámbito
   global y se cargan en orden; ver el final de index.html.

   Las carpetas son los clientes de /api/fase2/clientes. Lo que se sube va a
   /api/carpetas/<slug>/(datos|eventos). */

function _slugCarpeta() { return $('carpeta-cliente').value; }

var _clientesCarpetas = [];   // los de /api/fase2/clientes: de acá sale la web de cada uno

async function cargarClientesCarpetas(elegir) {
  var sel = $('carpeta-cliente');
  var actual = elegir || sel.value;
  _opcionesGenerar();
  try {
    var d = await pedir('/api/fase2/clientes');
    var lista = (d.clientes || []).slice().sort(function(a, b) { return a.nombre.localeCompare(b.nombre); });
    _clientesCarpetas = lista;
    sel.innerHTML = '<option value="">Elegí un cliente</option>' + lista.map(function(c) {
      return '<option value="' + escHtml(c.slug) + '" translate="no">' + escHtml(c.nombre) + '</option>';
    }).join('');
    sel.value = lista.some(function(c) { return c.slug === actual; }) ? actual : '';
  } catch (e) {
    showToast('No se pudieron cargar los clientes: ' + e.message, 'error');
  }
  await cargarCarpeta();
}

async function crearCarpeta(ev) {
  ev.preventDefault();
  var campo = $('carpeta-nueva');
  try {
    var d = await pedir('/api/fase2/clientes', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({nombre: campo.value.trim()})
    });
    campo.value = '';
    showToast('Carpeta creada', 'success');
    await cargarClientesCarpetas(d.cliente.slug);
  } catch (e) {
    showToast('No se pudo crear la carpeta: ' + e.message, 'error');
  }
}

async function cargarCarpeta(mantenerAviso) {
  var slug = _slugCarpeta();
  $('carpeta-paneles').disabled = !slug;
  if (mantenerAviso !== true) ['datos', 'eventos'].forEach(function(t) { $('carpeta-fb-' + t).textContent = ''; });
  var cliente = _clientesCarpetas.find(function(c) { return c.slug === slug; });
  $('carpeta-web').value = (cliente && cliente.url) || '';
  if (!slug) { _pintarCarpeta({datos: [], eventos: []}, true); return; }
  try {
    _pintarCarpeta(await pedir('/api/carpetas/' + encodeURIComponent(slug)));
  } catch (e) {
    showToast('No se pudo abrir la carpeta: ' + e.message, 'error');
  }
}

function _pintarCarpeta(d, sinCliente) {
  var vacio = sinCliente ? 'Elegí un cliente para ver su carpeta.' : null;
  $('carpeta-n-datos').textContent = d.datos.length;
  $('carpeta-n-eventos').textContent = d.eventos.length;
  $('carpeta-datos').innerHTML = d.datos.length ? d.datos.map(function(x) {
    return _filaCarpeta(x, x.titulo, x.contenido,
      '<span>Cargado el</span> <span translate="no">' + new Date(x.creado_en).toLocaleDateString(localeUI()) + '</span>');
  }).join('') : '<div class="fuentes-vacio"><span>' + (vacio || 'Todavía no hay datos de este cliente.') + '</span></div>';
  $('carpeta-eventos').innerHTML = d.eventos.length ? d.eventos.map(function(x) {
    var fecha = new Date(x.fecha + 'T00:00:00Z').toLocaleDateString(localeUI(), {timeZone: 'UTC'});
    return _filaCarpeta(x, x.nombre, x.descripcion,
      '<span translate="no">' + fecha + (x.lugar ? ' · ' + escHtml(x.lugar) : '') + '</span>');
  }).join('') : '<div class="fuentes-vacio"><span>' + (vacio || 'Todavía no hay eventos de este cliente.') + '</span></div>';
}

function _filaCarpeta(x, titulo, texto, meta) {
  return '<div class="fuente-fila carpeta-fila">'
    + '<input type="checkbox" class="carpeta-elegir" value="' + escHtml(x.id) + '" aria-label="Usar en la nota: ' + escHtml(titulo) + '">'
    + '<div class="fuente-info"><div class="fuente-url" translate="no">' + escHtml(titulo) + '</div>'
    + (texto ? '<p class="carpeta-texto" translate="no">' + escHtml(texto) + '</p>' : '')
    + '<div class="fuente-meta">' + meta + '</div></div>'
    + '<button type="button" class="icon-btn" title="Eliminar" aria-label="Eliminar" onclick="borrarDeCarpeta(\'' + encArg(x.id) + '\')">✕</button>'
    + '</div>';
}

async function subirCarpeta(ev, tipo) {
  ev.preventDefault();
  var form = ev.target, fb = $('carpeta-fb-' + tipo), boton = form.querySelector('button[type="submit"]');
  var body = {};
  Array.prototype.forEach.call(form.elements, function(el) { if (el.name) body[el.name] = el.value; });
  boton.disabled = true;
  try {
    await pedir('/api/carpetas/' + encodeURIComponent(_slugCarpeta()) + '/' + tipo, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    });
    form.reset();
    fb.className = 'feedback ok';
    fb.textContent = 'Guardado.';
    cargarCarpeta(true);
  } catch (e) {
    fb.className = 'feedback err';
    fb.textContent = 'No se pudo guardar: ' + e.message;
  } finally {
    boton.disabled = false;
  }
}

async function borrarDeCarpeta(id) {
  var ok = await confirmar({
    titulo: '¿Eliminar de la carpeta?',
    mensaje: 'Se borra de la carpeta de este cliente y no se puede recuperar.',
    accion: 'Eliminar'
  });
  if (!ok) return;
  try {
    await pedir('/api/carpetas/' + encodeURIComponent(_slugCarpeta()) + '/' + id, {method: 'DELETE'});
    showToast('Eliminado de la carpeta', 'success');
    cargarCarpeta();
  } catch (e) {
    showToast('No se pudo eliminar: ' + e.message, 'error');
  }
}

async function guardarWebCarpeta(ev) {
  ev.preventDefault();
  var slug = _slugCarpeta(), url = $('carpeta-web').value.trim();
  try {
    await pedir('/api/fase2/clientes/' + encodeURIComponent(slug), {
      method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({url: url})
    });
    var c = _clientesCarpetas.find(function(x) { return x.slug === slug; });
    if (c) c.url = url;
    showToast(url ? 'Web guardada' : 'Web borrada', 'success');
  } catch (e) {
    showToast('No se pudo guardar la web: ' + e.message, 'error');
  }
}

// El Google Forms del cliente: sus respuestas llegan solas a esta carpeta.
async function copiarLinkFormulario() {
  try {
    var d = await pedir('/api/carpetas/' + encodeURIComponent(_slugCarpeta()) + '/formulario');
    await navigator.clipboard.writeText(d.link);
    showToast('Link copiado. Mandáselo solo a este cliente.', 'success');
  } catch (e) {
    showToast('No se pudo copiar el link: ' + e.message, 'error');
  }
}

// Tono y largo: las mismas opciones que Crear nota. Categorías: las del blog.
var _opcionesListas = false;
async function _opcionesGenerar() {
  if (_opcionesListas) return;
  _opcionesListas = true;
  $('carpeta-g-persona').innerHTML = $('f2-persona').innerHTML;
  $('carpeta-g-persona').value = 'comercial';
  $('carpeta-g-largo').innerHTML = $('f2-largo').innerHTML;
  $('carpeta-g-largo').value = $('f2-largo').value;
  try {
    var d = await pedir('/api/fase2/categorias');
    var sel = $('carpeta-g-categoria');
    sel.innerHTML = (d.categorias || []).map(function(c) {
      return '<option value="' + escHtml(c.slug) + '">' + escHtml(c.nombre) + '</option>';
    }).join('');
    sel.value = 'casos-de-exito';
  } catch (e) { /* queda Casos de éxito, que viene en el HTML */ }
}

async function generarDesdeCarpeta(ev) {
  ev.preventDefault();
  var entradas = Array.prototype.map.call(document.querySelectorAll('.carpeta-elegir:checked'), function(c) { return c.value; });
  if (!entradas.length) {
    showToast('Tildá al menos un dato o evento para la nota.', 'warn');
    return;
  }
  var btn = $('btn-carpeta-generar'), fb = $('carpeta-fb-generar');
  setBtnLoading(btn, true);
  fb.className = 'feedback info';
  fb.textContent = 'Generando nota...';
  try {
    var salida = '';
    var fin = await correrEnCola('/api/corridas/generacion', {
      categorias: [$('carpeta-g-categoria').value], cliente_solo: _slugCarpeta(), entradas: entradas,
      persona: $('carpeta-g-persona').value, largo: $('carpeta-g-largo').value
    }, function(l) {
      salida += l + '\n';
      var paso = pasoGeneracion(l);
      if (paso) fb.textContent = paso;
      if (l.indexOf('Juicio final') >= 0 || l.indexOf('Corrigiendo la nota (ronda') >= 0) fb.textContent = l.trim();
    });
    if (fin.estado === 'ok' && salida.indexOf('[OK]') >= 0) {
      // Aprobada solo si el juez lo dijo: un juicio con error también queda sin aprobar.
      var sinAprobar = salida.indexOf('Juicio final: pasa') < 0;
      fb.className = sinAprobar ? 'feedback err' : 'feedback ok';
      fb.textContent = sinAprobar ? 'Nota guardada sin aprobar: el editor no la dio por buena. Revisala en Historial.'
                                  : 'Nota generada. Está en Historial.';
      cargarResumenHistorial();
    } else {
      var error = (salida.match(/\[ERROR\][^\n]*/) || [''])[0];
      fb.className = 'feedback err';
      fb.textContent = 'No se generó la nota. ' + error;
    }
  } catch (e) {
    fb.className = 'feedback err';
    fb.textContent = 'No se pudo generar: ' + e.message;
  } finally {
    setBtnLoading(btn, false);
  }
}

document.addEventListener('seccion', function(e) { if (e.detail === 'clientes') cargarClientesCarpetas(); });
