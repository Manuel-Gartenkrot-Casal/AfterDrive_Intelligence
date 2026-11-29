/* carpetas.js — Carpeta de cada cliente: datos del cliente y eventos.
   Parte del dashboard (index.html): scripts clásicos que comparten el ámbito
   global y se cargan en orden; ver el final de index.html.

   Las carpetas son los clientes de /api/fase2/clientes. Lo que se sube va a
   /api/carpetas/<slug>/(datos|eventos). Lo que llega por el formulario trae
   respuesta_id y se muestra agrupado, una hoja por respuesta. */

var _clientesCarpetas = [];   // los de /api/fase2/clientes: de acá sale la web de cada uno
var _slugElegido = '';

function _slugCarpeta() { return _slugElegido; }

// El color de cada cliente sale de su slug: siempre el mismo, sin guardarlo.
// Seis tonos bien distintos: con el ángulo libre, clientes vecinos salían casi iguales.
var _TONOS_CLIENTE = [348, 262, 174, 212, 28, 140];
function _tono(slug) {
  var n = 0;
  for (var i = 0; i < slug.length; i++) n = (n * 31 + slug.charCodeAt(i)) % 9973;
  return _TONOS_CLIENTE[n % _TONOS_CLIENTE.length];
}

function _sigla(nombre) {
  var p = nombre.trim().split(/\s+/);
  return (p.length > 1 ? p[0][0] + p[1][0] : nombre.slice(0, 2)).toUpperCase();
}

async function cargarClientesCarpetas(elegir) {
  _opcionesGenerar();
  try {
    var d = await pedir('/api/fase2/clientes');
    _clientesCarpetas = (d.clientes || []).slice().sort(function(a, b) { return a.nombre.localeCompare(b.nombre); });
    var quiero = elegir || _slugElegido;
    _slugElegido = _clientesCarpetas.some(function(c) { return c.slug === quiero; }) ? quiero : '';
  } catch (e) {
    showToast('No se pudieron cargar los clientes: ' + e.message, 'error');
  }
  pintarClientes();
  await cargarCarpeta();
}

function pintarClientes() {
  var busco = $('carpeta-buscar').value.trim().toLowerCase();
  var lista = _clientesCarpetas.filter(function(c) { return c.nombre.toLowerCase().indexOf(busco) >= 0; });
  $('carpeta-lista').innerHTML = lista.length ? lista.map(function(c) {
    var web = (c.url || '').replace(/^https?:\/\/(www\.)?/i, '').replace(/\/$/, '');
    return '<li><button type="button" class="carpeta-cliente" data-slug="' + escHtml(c.slug) + '" aria-current="' + (c.slug === _slugElegido) + '"'
      + ' style="--tono:' + _tono(c.slug) + '" onclick="elegirCliente(this.dataset.slug)">'
      + '<span class="carpeta-sigla" aria-hidden="true" translate="no">' + escHtml(_sigla(c.nombre)) + '</span>'
      + '<span><strong translate="no">' + escHtml(c.nombre) + '</strong>'
      + (web ? '<small translate="no">' + escHtml(web) + '</small>' : '<small>Sin web cargada</small>')
      + '</span></button></li>';
  }).join('') : '<li class="carpeta-nadie">' + (_clientesCarpetas.length ? 'Ningún cliente coincide.' : 'Todavía no hay clientes. Creá el primero abajo.') + '</li>';
}

function elegirCliente(slug) {
  _slugElegido = slug;
  $('carpeta-fb-generar').textContent = '';
  $('carpeta-fb-generar').className = 'feedback';
  $('carpeta-lista').querySelectorAll('.carpeta-cliente').forEach(function(b) { b.setAttribute('aria-current', b.dataset.slug === slug); });
  cargarCarpeta();
  // En pantallas angostas la carpeta queda debajo de la lista: se la trae a la vista.
  if (window.matchMedia('(max-width: 900px)').matches) $('carpeta-hoja').scrollIntoView({block: 'start'});
}

function verPestanaCarpeta(cual) {
  ['datos', 'eventos'].forEach(function(t) {
    var activa = t === cual;
    $('carpeta-tab-' + t).setAttribute('aria-selected', activa);
    $('carpeta-tab-' + t).tabIndex = activa ? 0 : -1;
    $('carpeta-panel-' + t).hidden = !activa;
  });
}

document.querySelector('.carpeta-pestanas').addEventListener('keydown', function(ev) {
  if (ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight') return;
  var otra = $('carpeta-tab-datos').getAttribute('aria-selected') === 'true' ? 'eventos' : 'datos';
  verPestanaCarpeta(otra);
  $('carpeta-tab-' + otra).focus();
});

async function crearCarpeta(ev) {
  ev.preventDefault();
  var campo = $('carpeta-nueva');
  try {
    var d = await pedir('/api/fase2/clientes', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({nombre: campo.value.trim()})
    });
    campo.value = '';
    $('carpeta-buscar').value = '';
    showToast('Carpeta creada', 'success');
    await cargarClientesCarpetas(d.cliente.slug);
  } catch (e) {
    showToast('No se pudo crear la carpeta: ' + e.message, 'error');
  }
}

async function cargarCarpeta(mantenerAviso) {
  var slug = _slugCarpeta();
  var cliente = _clientesCarpetas.find(function(c) { return c.slug === slug; });
  $('carpeta-paneles').disabled = !slug;
  $('carpeta-sin-elegir').hidden = !!slug;
  if (mantenerAviso !== true) ['datos', 'eventos'].forEach(function(t) {
    $('carpeta-fb-' + t).textContent = '';
    $('carpeta-agregar-' + t).open = false;
  });
  $('carpeta-hoja').style.setProperty('--tono', slug ? _tono(slug) : 260);
  $('carpeta-nombre').textContent = cliente ? cliente.nombre : '';
  $('carpeta-sigla').textContent = cliente ? _sigla(cliente.nombre) : '';
  $('carpeta-web').value = (cliente && cliente.url) || '';
  if (!slug) { _pintarCarpeta({datos: [], eventos: []}); return; }
  try {
    var d = await pedir('/api/carpetas/' + encodeURIComponent(slug));
    if (slug === _slugCarpeta()) _pintarCarpeta(d);   // se eligió otro mientras cargaba
  } catch (e) {
    showToast('No se pudo abrir la carpeta: ' + e.message, 'error');
  }
}

function _pintarCarpeta(d) {
  _titulosAutorizados = d.datos.filter(function(x) { return x.autorizado !== false; }).map(function(x) { return x.titulo; });
  $('carpeta-n-datos').textContent = d.datos.length;
  $('carpeta-n-eventos').textContent = d.eventos.length;

  var respuestas = new Map(), sueltos = [];
  d.datos.forEach(function(x) {
    if (!x.respuesta_id) { sueltos.push(x); return; }
    if (!respuestas.has(x.respuesta_id)) respuestas.set(x.respuesta_id, []);
    respuestas.get(x.respuesta_id).push(x);
  });
  var hojas = Array.from(respuestas.values()).map(_hojaRespuesta).join('')
    + sueltos.map(function(x) { return '<article class="carpeta-bloque">' + _filaCarpeta(x, x.titulo, x.contenido, _cargado(x), true) + '</article>'; }).join('');
  $('carpeta-datos').innerHTML = hojas || '<p class="carpeta-vacio">Todavía no hay datos de este cliente.</p>';

  $('carpeta-eventos').innerHTML = d.eventos.map(function(x) {
    var fecha = new Date(x.fecha + 'T00:00:00Z').toLocaleDateString(localeUI(), {timeZone: 'UTC'});
    var meta = '<span translate="no">' + fecha + (x.lugar ? ' · ' + escHtml(x.lugar) : '') + '</span>';
    return '<article class="carpeta-bloque">' + _filaCarpeta(x, x.nombre, x.descripcion, meta, true) + '</article>';
  }).join('') || '<p class="carpeta-vacio">Todavía no hay eventos de este cliente.</p>';
  contarElegidas();
}

function _cargado(x) {
  return '<span>Cargado el</span> <span translate="no">' + new Date(x.creado_en).toLocaleDateString(localeUI()) + '</span>';
}

// Una respuesta del formulario: las preguntas en el orden en que llegaron.
function _hojaRespuesta(filas) {
  filas = filas.slice().sort(function(a, b) { return a.creado_en.localeCompare(b.creado_en); });
  var ok = filas[0].autorizado !== false;
  return '<article class="carpeta-bloque' + (ok ? '' : ' sin-permiso') + '">'
    + '<header class="carpeta-bloque-cab">'
    + (ok ? '<input type="checkbox" class="carpeta-elegir-todo" aria-label="Usar toda la respuesta">' : '')
    + '<h4>Respuesta del formulario</h4><small>' + _cargado(filas[0]) + '</small>'
    + '<span class="carpeta-sello' + (ok ? '">Autorizada' : ' no">Sin autorización') + '</span></header>'
    + (ok ? '' : '<p class="carpeta-nota-permiso">El cliente no autorizó publicarla: no entra en ninguna nota.</p>')
    + filas.map(function(x) {
      var titulo = x.titulo.replace(/^Formulario: /, '').replace(/ \(sin autorización\)$/, '');
      // El contenido empieza con la pregunta completa, salvo en las partes 2 en adelante.
      var sigue = /\((?:[2-9]|\d\d+)\/\d+\)$/.test(titulo);
      var texto = sigue ? x.contenido : x.contenido.slice(x.contenido.indexOf('\n') + 1);
      return _filaCarpeta(x, titulo, texto, '', ok);
    }).join('')
    + '</article>';
}

function _filaCarpeta(x, titulo, texto, meta, elegible) {
  return '<div class="carpeta-fila">'
    + (elegible ? '<input type="checkbox" class="carpeta-elegir" value="' + escHtml(x.id) + '" data-titulo="' + escHtml(x.titulo || '') + '" aria-label="Usar en la nota: ' + escHtml(titulo) + '">' : '<span></span>')
    + '<div><h5 translate="no">' + escHtml(titulo) + '</h5>'
    + (texto ? '<p class="carpeta-texto" translate="no">' + escHtml(texto) + '</p>' : '')
    + (meta ? '<div class="carpeta-meta">' + meta + '</div>' : '') + '</div>'
    + '<button type="button" class="icon-btn" title="Eliminar" aria-label="Eliminar" onclick="borrarDeCarpeta(\'' + encArg(x.id) + '\')">✕</button>'
    + '</div>';
}

// Lo que un caso de éxito publicado trae y solo el formulario asegura que esté.
var _PIEZAS_CASO = [
  [/^Formulario: Entrevistado/, 'Falta: quién habla (nombre y cargo).'],
  [/\(cita\)/, 'Falta: citas textuales.'],
  [/^Formulario: Soluciones/, 'Falta: qué hizo con Alephee.'],
  [/^Formulario: Antes y ahora/, 'Falta: números de antes y después.'],
  [/fotos?\b/i, 'Falta: fotos del cliente (links a las fotos; si no, se usan las de su web).']
];
var _titulosAutorizados = [];

function avisarFaltantes() {
  // Lo tildado es lo que va a la nota; sin nada tildado, todo lo que se puede usar.
  var tildados = Array.prototype.map.call(document.querySelectorAll('.carpeta-elegir:checked'), function(c) {
    return c.dataset.titulo;
  });
  var titulos = tildados.length ? tildados : _titulosAutorizados;
  var faltan = $('carpeta-g-categoria').value !== 'casos-de-exito' ? [] : _PIEZAS_CASO.filter(function(p) {
    return !titulos.some(function(t) { return p[0].test(t); });
  });
  $('carpeta-faltan').innerHTML = faltan.map(function(p) { return '<li>' + p[1] + '</li>'; }).join('');
}

$('carpeta-g-categoria').addEventListener('change', avisarFaltantes);

function contarElegidas() {
  $('carpeta-elegidas').textContent = document.querySelectorAll('.carpeta-elegir:checked').length;
  avisarFaltantes();
}

$('carpeta-hoja').addEventListener('change', function(ev) {
  var c = ev.target;
  if (c.classList.contains('carpeta-elegir-todo')) {
    c.closest('.carpeta-bloque').querySelectorAll('.carpeta-elegir').forEach(function(x) { x.checked = c.checked; });
  }
  if (c.type === 'checkbox') contarElegidas();
});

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
    pintarClientes();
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
